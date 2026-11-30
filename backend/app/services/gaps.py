"""Module 6: requirement gap analysis (missing, ambiguous, contradictory, incomplete, no exception handling)."""

import asyncio
import uuid

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.db.keys import allocate_keys
from app.db.models import Document, DocumentSection, Gap, Project, Requirement
from app.services.common import chunk_sections, domain_values, normalise
from app.services.jobs import JobContext
from app.services.llm.prompts import ANALYZE_GAPS
from app.services.llm.schemas import GapAnalysisResult, GeneratedGap


async def analyze_gaps(ctx: JobContext, *, document_id: uuid.UUID) -> dict:
    settings = get_settings()
    async with ctx.session_factory() as s:
        doc = await s.get(Document, document_id)
        if doc is None or doc.project_id != ctx.project_id:
            raise ValueError("Document not found")
        project = await s.get(Project, ctx.project_id)
        assert project is not None
        values = domain_values(project)
        sections = list(
            await s.scalars(
                select(DocumentSection)
                .where(DocumentSection.document_id == document_id)
                .order_by(DocumentSection.order_index)
            )
        )
        reqs = list(
            await s.scalars(
                select(Requirement)
                .where(Requirement.document_id == document_id)
                .order_by(Requirement.req_key)
            )
        )
    req_text = "\n".join(f"{r.req_key} [{r.req_type}] {r.title}: {r.description}" for r in reqs) or "(none)"
    # Leave room for the requirement list in each call.
    budget = max(8_000, settings.llm_max_chunk_chars - len(req_text))
    chunks = chunk_sections([x for x in sections if x.content.strip()], budget)
    sem = asyncio.Semaphore(settings.llm_concurrency)

    async def run(text: str) -> list[GeneratedGap]:
        async with sem:
            out = await ctx.llm.run(
                ANALYZE_GAPS,
                GapAnalysisResult,
                job_id=ctx.job_id,
                record=ctx.record_llm_call,
                requirements=req_text,
                content=text,
                **values,
            )
        return out.gaps

    await ctx.progress(10, f"Analysing {len(chunks)} chunk(s)")
    results = await asyncio.gather(*(run(c.text) for c in chunks))

    seen: set[str] = set()
    gaps: list[GeneratedGap] = []
    for batch in results:
        for g in batch:
            key = normalise(g.question)[:160]
            if key not in seen:
                seen.add(key)
                gaps.append(g)

    valid_keys = {r.req_key for r in reqs}
    async with ctx.session_factory() as s:
        await s.execute(delete(Gap).where(Gap.document_id == document_id, Gap.status == "open"))
        keys = await allocate_keys(s, ctx.project_id, "GAP", len(gaps))
        for key, g in zip(keys, gaps, strict=True):
            s.add(
                Gap(
                    project_id=ctx.project_id,
                    document_id=document_id,
                    gap_key=key,
                    gap_type=g.gap_type,
                    title=g.title[:300],
                    question=g.question,
                    evidence=g.evidence,
                    severity=g.severity,
                    related_requirement_keys=[k for k in g.related_requirement_keys if k in valid_keys],
                )
            )
        await s.commit()

    by_type: dict[str, int] = {}
    for g in gaps:
        by_type[g.gap_type] = by_type.get(g.gap_type, 0) + 1
    return {
        "gaps": len(gaps),
        "by_type": by_type,
        "high_severity": sum(1 for g in gaps if g.severity == "high"),
    }
