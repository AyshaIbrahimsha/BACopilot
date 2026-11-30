import uuid
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import ProjectContext
from app.db.models import AuditEvent, Job
from app.db.session import get_session_factory
from app.services.jobs import JobContext, JobFn, run_job
from app.services.llm.router import LLMRouter, get_llm_router


class Dispatcher:
    """Creates a job row and schedules execution. Swap for a Service Bus publisher in Phase 7."""

    def __init__(
        self, background: BackgroundTasks, factory: async_sessionmaker[AsyncSession], llm: LLMRouter
    ):
        self._background = background
        self._factory = factory
        self._llm = llm

    async def submit(
        self,
        session: AsyncSession,
        pctx: ProjectContext,
        kind: str,
        fn: JobFn,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Job:
        job = Job(
            id=uuid.uuid4(),
            project_id=pctx.project.id,
            kind=kind,
            params=params or {},
            created_by=pctx.user.id,
        )
        session.add(job)
        session.add(
            AuditEvent(
                user_id=pctx.user.id,
                project_id=pctx.project.id,
                action=f"job.{kind}",
                entity_type="job",
                entity_id=str(job.id),
                details=params or {},
            )
        )
        await session.commit()
        ctx = JobContext(
            job_id=job.id, project_id=pctx.project.id, session_factory=self._factory, llm=self._llm
        )
        self._background.add_task(run_job, ctx, fn, **kwargs)
        return job


def get_dispatcher(
    background: BackgroundTasks,
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    llm: Annotated[LLMRouter, Depends(get_llm_router)],
) -> Dispatcher:
    return Dispatcher(background, factory, llm)


DispatcherDep = Annotated[Dispatcher, Depends(get_dispatcher)]


async def audit(
    session: AsyncSession,
    pctx: ProjectContext,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | str,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditEvent(
            user_id=pctx.user.id,
            project_id=pctx.project.id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details or {},
        )
    )
