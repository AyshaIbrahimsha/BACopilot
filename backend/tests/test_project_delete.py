"""Deleting a project erases every row that belongs to it and its stored files, and nothing else."""

from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import (
    AcceptanceCriterion,
    AuditEvent,
    Document,
    DocumentSection,
    Gap,
    Job,
    KeySequence,
    LLMCall,
    Project,
    ProjectMember,
    Requirement,
    StoryReview,
    TestCase,
    UserStory,
    test_case_criteria,
)
from app.db.session import get_session_factory

API = "/api/v1"
SAMPLE = Path(__file__).parent / "fixtures" / "sample_brd.txt"


async def _build_project(client: httpx.AsyncClient, key: str) -> str:
    """A project with every kind of child row: documents, sections, requirements, stories, AC, tests, gaps, reviews."""
    pid = (await client.post(f"{API}/projects", json={"key": key, "name": f"Project {key}"})).json()["id"]
    with SAMPLE.open("rb") as fh:
        r = await client.post(
            f"{API}/projects/{pid}/documents", files={"file": ("brd.txt", fh, "text/plain")}
        )
    doc_id = r.json()["document"]["id"]
    for req in (await client.get(f"{API}/projects/{pid}/requirements")).json():
        if req["req_type"] == "functional":
            await client.patch(f"{API}/projects/{pid}/requirements/{req['id']}", json={"status": "approved"})
    await client.post(f"{API}/projects/{pid}/stories/generate", json={})
    for st in (await client.get(f"{API}/projects/{pid}/stories")).json():
        await client.patch(f"{API}/projects/{pid}/stories/{st['id']}", json={"status": "approved"})
    await client.post(f"{API}/projects/{pid}/test-cases/generate", json={})
    await client.post(f"{API}/projects/{pid}/documents/{doc_id}/gaps")
    await client.post(f"{API}/projects/{pid}/stories/review", json={})
    return pid


async def _counts(pid: str) -> dict[str, int]:
    import uuid

    p = uuid.UUID(pid)
    async with get_session_factory()() as s:
        story_ids = select(UserStory.id).where(UserStory.project_id == p).scalar_subquery()
        tc_ids = select(TestCase.id).where(TestCase.project_id == p).scalar_subquery()
        doc_ids = select(Document.id).where(Document.project_id == p).scalar_subquery()
        job_ids = select(Job.id).where(Job.project_id == p).scalar_subquery()

        async def n(stmt) -> int:  # type: ignore[no-untyped-def]
            return (await s.scalar(stmt)) or 0

        c = select(func.count())
        return {
            "projects": await n(c.select_from(Project).where(Project.id == p)),
            "members": await n(c.select_from(ProjectMember).where(ProjectMember.project_id == p)),
            "key_sequences": await n(c.select_from(KeySequence).where(KeySequence.project_id == p)),
            "documents": await n(c.select_from(Document).where(Document.project_id == p)),
            "sections": await n(
                c.select_from(DocumentSection).where(DocumentSection.document_id.in_(doc_ids))
            ),
            "requirements": await n(c.select_from(Requirement).where(Requirement.project_id == p)),
            "stories": await n(c.select_from(UserStory).where(UserStory.project_id == p)),
            "criteria": await n(
                c.select_from(AcceptanceCriterion).where(AcceptanceCriterion.story_id.in_(story_ids))
            ),
            "test_cases": await n(c.select_from(TestCase).where(TestCase.project_id == p)),
            "tc_links": await n(
                c.select_from(test_case_criteria).where(test_case_criteria.c.test_case_id.in_(tc_ids))
            ),
            "gaps": await n(c.select_from(Gap).where(Gap.project_id == p)),
            "reviews": await n(c.select_from(StoryReview).where(StoryReview.story_id.in_(story_ids))),
            "jobs": await n(c.select_from(Job).where(Job.project_id == p)),
            "llm_calls": await n(c.select_from(LLMCall).where(LLMCall.job_id.in_(job_ids))),
            "audit": await n(c.select_from(AuditEvent).where(AuditEvent.project_id == p)),
        }


async def test_delete_project_erases_everything_and_only_that_project(client: httpx.AsyncClient) -> None:
    doomed = await _build_project(client, "DEL1")
    kept = await _build_project(client, "KEEP1")
    before = await _counts(doomed)
    assert all(v > 0 for v in before.values()), (
        before
    )  # every kind of row exists, so the test proves deletion
    kept_before = await _counts(kept)
    folder = Path(get_settings().local_storage_path) / doomed
    assert folder.is_dir() and any(folder.rglob("*"))

    # Confirmation must be the project key
    r = await client.delete(f"{API}/projects/{doomed}", params={"confirm": "WRONG"})
    assert r.status_code == 400
    assert (await _counts(doomed))["stories"] == before["stories"]

    r = await client.delete(f"{API}/projects/{doomed}", params={"confirm": "del1"})  # case-insensitive
    assert r.status_code == 200, r.text
    summary = r.json()
    assert summary["key"] == "DEL1" and summary["files"] == 1 and summary["files_not_deleted"] == 0
    assert summary["deleted"]["user_stories"] == before["stories"]

    assert all(v == 0 for v in (await _counts(doomed)).values())
    assert not folder.exists()
    assert (await client.get(f"{API}/projects/{doomed}")).status_code == 404
    assert doomed not in [p["id"] for p in (await client.get(f"{API}/projects")).json()]

    # The other project is untouched
    assert await _counts(kept) == kept_before

    # One audit record of the deletion remains, detached from the (now gone) project
    async with get_session_factory()() as s:
        ev = await s.scalar(select(AuditEvent).where(AuditEvent.action == "project.delete"))
    assert ev is not None and ev.project_id is None and ev.details["key"] == "DEL1"

    # The key can be reused
    r = await client.post(f"{API}/projects", json={"key": "DEL1", "name": "Project DEL1 again"})
    assert r.status_code == 201


async def test_delete_blocked_while_a_job_is_running(client: httpx.AsyncClient) -> None:
    import uuid

    pid = (await client.post(f"{API}/projects", json={"key": "BUSY1", "name": "Busy project"})).json()["id"]
    async with get_session_factory()() as s:
        project = await s.get(Project, uuid.UUID(pid))
        assert project is not None
        s.add(
            Job(
                project_id=project.id,
                kind="extract_requirements",
                status="running",
                created_by=project.created_by,
            )
        )
        await s.commit()
    r = await client.delete(f"{API}/projects/{pid}", params={"confirm": "BUSY1"})
    assert r.status_code == 409 and "still running" in r.json()["detail"]
    assert (await client.get(f"{API}/projects/{pid}")).status_code == 200
