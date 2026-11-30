"""Permanently erase a project: every row that belongs to it and every stored source file.

Rows are deleted explicitly, children first, rather than relying on ON DELETE CASCADE: SQLite (local dev)
does not enforce foreign keys unless asked to, and the explicit order behaves the same on PostgreSQL.
The only trace kept is one audit event (project_id NULL) recording who deleted which project and what it held.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, Delete, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AcceptanceCriterion,
    AuditEvent,
    Document,
    DocumentImage,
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
from app.services.storage import get_storage

log = logging.getLogger(__name__)

# A queued/running job newer than this blocks deletion (it would write into rows being deleted). Older ones
# are treated as abandoned, e.g. the server restarted mid-job, so they never block deletion forever.
ACTIVE_JOB_WINDOW = timedelta(minutes=30)


class ProjectBusyError(RuntimeError):
    pass


async def active_jobs(session: AsyncSession, project_id: uuid.UUID) -> int:
    since = datetime.now(UTC) - ACTIVE_JOB_WINDOW
    return (
        await session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.project_id == project_id, Job.status.in_(("queued", "running")), Job.created_at >= since
            )
        )
        or 0
    )


async def delete_project(session: AsyncSession, project: Project, deleted_by: uuid.UUID) -> dict[str, Any]:
    pid = project.id
    busy = await active_jobs(session, pid)
    if busy:
        raise ProjectBusyError(f"{busy} job(s) are still running in this project - wait for them to finish")

    storage_uris = list(await session.scalars(select(Document.storage_uri).where(Document.project_id == pid)))
    story_ids = select(UserStory.id).where(UserStory.project_id == pid).scalar_subquery()
    test_ids = select(TestCase.id).where(TestCase.project_id == pid).scalar_subquery()
    doc_ids = select(Document.id).where(Document.project_id == pid).scalar_subquery()
    job_ids = select(Job.id).where(Job.project_id == pid).scalar_subquery()

    counts: dict[str, int] = {}

    async def wipe(name: str, stmt: Delete) -> None:
        result = cast(CursorResult[Any], await session.execute(stmt))
        counts[name] = result.rowcount or 0

    # Children first.
    await wipe("llm_calls", delete(LLMCall).where(LLMCall.job_id.in_(job_ids)))
    await wipe("story_reviews", delete(StoryReview).where(StoryReview.story_id.in_(story_ids)))
    await wipe(
        "test_case_links", delete(test_case_criteria).where(test_case_criteria.c.test_case_id.in_(test_ids))
    )
    await wipe("test_cases", delete(TestCase).where(TestCase.project_id == pid))
    await wipe(
        "acceptance_criteria", delete(AcceptanceCriterion).where(AcceptanceCriterion.story_id.in_(story_ids))
    )
    await wipe("user_stories", delete(UserStory).where(UserStory.project_id == pid))
    await wipe("gaps", delete(Gap).where(Gap.project_id == pid))
    await wipe("requirements", delete(Requirement).where(Requirement.project_id == pid))
    await wipe("document_images", delete(DocumentImage).where(DocumentImage.document_id.in_(doc_ids)))
    await wipe("document_sections", delete(DocumentSection).where(DocumentSection.document_id.in_(doc_ids)))
    await wipe("documents", delete(Document).where(Document.project_id == pid))
    await wipe("jobs", delete(Job).where(Job.project_id == pid))
    await wipe("key_sequences", delete(KeySequence).where(KeySequence.project_id == pid))
    await wipe("audit_events", delete(AuditEvent).where(AuditEvent.project_id == pid))
    await wipe("project_members", delete(ProjectMember).where(ProjectMember.project_id == pid))
    summary = {
        "key": project.key,
        "name": project.name,
        "project_id": str(pid),
        "deleted": {k: v for k, v in counts.items() if v},
        "files": len(storage_uris),
    }
    await session.execute(delete(Project).where(Project.id == pid))
    session.add(
        AuditEvent(
            user_id=deleted_by,
            project_id=None,  # the project no longer exists; the record of its deletion stays
            action="project.delete",
            entity_type="project",
            entity_id=str(pid),
            details=summary,
        )
    )
    await session.commit()

    # Files go after the commit: if storage fails, the data is already gone and only orphaned blobs remain.
    storage = get_storage()
    failed = 0
    for uri in storage_uris:
        try:
            await storage.delete(uri)
        except Exception:  # noqa: BLE001 - best effort; logged for clean-up
            failed += 1
            log.warning("Could not delete stored file %s of deleted project %s", uri, pid, exc_info=True)
    try:
        await storage.delete_prefix(f"{pid}/")
    except Exception:  # noqa: BLE001
        log.warning("Could not delete storage folder of deleted project %s", pid, exc_info=True)
    summary["files_not_deleted"] = failed
    return summary
