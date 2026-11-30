"""Applying review recommendations to a story, then re-reviewing it."""

from pathlib import Path

import httpx
from sqlalchemy import select

from app.db.models import AuditEvent
from app.db.session import get_session_factory
from app.services.refine import plain_summary
from tests.conftest import FakeProvider

API = "/api/v1"
SAMPLE = Path(__file__).parent / "fixtures" / "sample_brd.txt"


def test_plain_summary_reads_like_a_sentence() -> None:
    assert plain_summary("US-001", ["US-001.AC2"], [], [], 89, 90, False) == (
        "US-001 updated: 1 acceptance criterion reworded. AI review score improved from 89 to 90."
    )
    assert plain_summary("US-002", [], [], [], 80, 80, True) == (
        "US-002 updated (story text only; acceptance criteria unchanged). AI review score unchanged at 80."
        " Status moved back to Draft - re-approve when you are happy with the changes."
    )
    assert plain_summary("US-003", [], ["US-003.AC7"], [], 90, 85, False).endswith(
        "AI review score went down from 90 to 85."
    )


async def _job(client: httpx.AsyncClient, pid: str, job_id: str) -> dict:
    return (await client.get(f"{API}/projects/{pid}/jobs/{job_id}")).json()


async def test_refine_story_applies_recommendations_and_rereviews(
    client: httpx.AsyncClient, fake_llm: FakeProvider
) -> None:
    pid = (await client.post(f"{API}/projects", json={"key": "REF1", "name": "Refine"})).json()["id"]
    with SAMPLE.open("rb") as fh:
        await client.post(f"{API}/projects/{pid}/documents", files={"file": ("brd.txt", fh, "text/plain")})
    for req in (await client.get(f"{API}/projects/{pid}/requirements")).json():
        if req["req_type"] == "functional":
            await client.patch(f"{API}/projects/{pid}/requirements/{req['id']}", json={"status": "approved"})
    await client.post(f"{API}/projects/{pid}/stories/generate", json={})
    story = next(
        s for s in (await client.get(f"{API}/projects/{pid}/stories")).json() if s["story_key"] == "US-001"
    )
    sid = story["id"]
    await client.patch(f"{API}/projects/{pid}/stories/{sid}", json={"status": "approved"})
    await client.post(f"{API}/projects/{pid}/test-cases/generate", json={"story_ids": [sid]})
    await client.post(f"{API}/projects/{pid}/stories/review", json={"story_ids": [sid]})
    assert [c["ac_key"] for c in story["criteria"]] == [
        "US-001.AC1",
        "US-001.AC2",
        "US-001.AC3",
        "US-001.AC4",
    ]

    # Nothing selected -> rejected up front
    r = await client.post(f"{API}/projects/{pid}/stories/{sid}/refine", json={"recommendations": [" "]})
    assert r.status_code == 422

    recs = ["Clarity 7/10: Make AC1 measurable", "Upload failure not handled: Add a protected-PDF case"]
    r = await client.post(
        f"{API}/projects/{pid}/stories/{sid}/refine",
        json={"recommendations": recs, "instruction": "Keep it short"},
    )
    assert r.status_code == 202, r.text
    job = await _job(client, pid, r.json()["job_id"])
    assert job["status"] == "succeeded", job
    res = job["result"]
    assert res["criteria"] == {
        "total": 4,
        "reworded": ["US-001.AC1", "US-001.AC2", "US-001.AC3"],
        "added": ["US-001.AC5"],
        "removed": ["US-001.AC4"],
    }
    assert res["status_reset"] is True and res["previous_status"] == "approved"
    assert res["changes"][0] == "Made AC1 measurable (Clarity)" and res["review_score"] is not None
    assert res["recommendations_applied"] == 2 and res["instruction_used"] is True
    assert res["readiness"]["label"] in {"Ready for Development", "Needs Clarification", "High Risk"}
    assert res["message"].startswith(
        "US-001 updated: 3 acceptance criteria reworded, 1 acceptance criterion added, 1 acceptance criterion removed."
    )
    assert "Status moved back to Draft" in res["message"]
    assert fake_llm.calls[-2:] == ["RefinedStory", "ReviewResult"]  # revised, then reviewed again

    after = next(s for s in (await client.get(f"{API}/projects/{pid}/stories")).json() if s["id"] == sid)
    assert after["title"] == "Upload invoices (refined)" and after["status"] == "draft"
    assert after["goal"] == "to upload invoices" and after["benefit"] == "I can initiate invoice financing"
    assert after["story_points"] == 3  # snapped to Fibonacci
    assert "Open question" in after["description"]
    # AC1 revised in place, AC2-3 kept, AC4 removed, a new criterion takes the next number
    assert [c["ac_key"] for c in after["criteria"]] == [
        "US-001.AC1",
        "US-001.AC2",
        "US-001.AC3",
        "US-001.AC5",
    ]
    assert after["criteria"][0]["then"] == "it is accepted within 3 seconds"

    # Test cases stay linked to the criteria that were kept
    tcs = [t for t in (await client.get(f"{API}/projects/{pid}/test-cases")).json() if t["story_id"] == sid]
    assert tcs and {k for t in tcs for k in t["criteria_keys"]} <= {"US-001.AC1", "US-001.AC2", "US-001.AC3"}
    assert all(t["criteria_keys"] for t in tcs)

    reviews = (await client.get(f"{API}/projects/{pid}/stories/{sid}/reviews")).json()
    assert len(reviews) == 2  # the original review and the one after refining

    # The previous version is kept in the audit log
    async with get_session_factory()() as s:
        ev = await s.scalar(select(AuditEvent).where(AuditEvent.action == "story.refine"))
    assert ev is not None and ev.details["before"]["title"] == story["title"]
    assert ev.details["recommendations"] == recs and ev.details["before"]["status"] == "approved"

    # Rejected stories are not refined
    await client.patch(f"{API}/projects/{pid}/stories/{sid}", json={"status": "rejected"})
    r = await client.post(f"{API}/projects/{pid}/stories/{sid}/refine", json={"recommendations": recs})
    assert r.status_code == 409
