"""Async job execution. In-process (FastAPI BackgroundTasks) for Phases 1-4; Phase 7 swaps the dispatcher for an
Azure Service Bus queue consumed by a separate worker Container App - job functions are unchanged."""

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Job, LLMCall, utcnow
from app.services.llm.router import LLMRouter

log = logging.getLogger(__name__)


@dataclass
class JobContext:
    job_id: uuid.UUID
    project_id: uuid.UUID
    session_factory: async_sessionmaker[AsyncSession]
    llm: LLMRouter

    async def progress(self, pct: int, message: str = "") -> None:
        async with self.session_factory() as s:
            await s.execute(
                update(Job)
                .where(Job.id == self.job_id)
                .values(progress=max(0, min(100, pct)), message=message)
            )
            await s.commit()

    async def record_llm_call(self, data: dict) -> None:
        async with self.session_factory() as s:
            s.add(LLMCall(**data))
            await s.commit()


JobFn = Callable[..., Awaitable[dict[str, Any] | None]]


async def run_job(ctx: JobContext, fn: JobFn, **kwargs: Any) -> None:
    async with ctx.session_factory() as s:
        await s.execute(update(Job).where(Job.id == ctx.job_id).values(status="running", started_at=utcnow()))
        await s.commit()
    try:
        result = await fn(ctx, **kwargs) or {}
    except Exception as exc:  # noqa: BLE001 - job boundary: persist the failure, never crash the worker
        log.exception("Job failed", extra={"job_id": str(ctx.job_id)})
        async with ctx.session_factory() as s:
            await s.execute(
                update(Job)
                .where(Job.id == ctx.job_id)
                .values(status="failed", error=f"{type(exc).__name__}: {exc}"[:4000], finished_at=utcnow())
            )
            await s.commit()
        return
    async with ctx.session_factory() as s:
        await s.execute(
            update(Job)
            .where(Job.id == ctx.job_id)
            .values(status="succeeded", progress=100, result=result, finished_at=utcnow())
        )
        await s.commit()


async def fail_orphaned_jobs(
    session_factory: async_sessionmaker[AsyncSession], stale_minutes: int = 60
) -> int:
    """On startup: in-process jobs that were running when a replica died will never finish. The age threshold
    keeps one replica from failing jobs that another healthy replica is still executing."""
    cutoff = utcnow() - timedelta(minutes=stale_minutes)
    async with session_factory() as s:
        res = await s.execute(
            update(Job)
            .where(Job.status.in_(["queued", "running"]), Job.created_at < cutoff)
            .values(
                status="failed", error="Interrupted by service restart; please retry", finished_at=utcnow()
            )
        )
        await s.commit()
        return int(getattr(res, "rowcount", 0) or 0)
