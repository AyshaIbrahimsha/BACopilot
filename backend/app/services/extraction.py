"""Module 2: requirement extraction (chunked, concurrent) + BR→child linking pass."""

import asyncio
import uuid

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.db.keys import REQ_PREFIX, allocate_keys
from app.db.models import Document, DocumentSection, Project, Requirement
from app.services.common import Chunk, chunk_sections, clamp, domain_values, normalise
from app.services.jobs import JobContext
from app.services.llm.prompts import EXTRACT_REQUIREMENTS, LINK_REQUIREMENTS
from app.services.llm.schemas import ExtractedRequirement, ExtractionResult, LinkingResult

SKIP_SECTION_TYPES = {"revision_history", "glossary"}
LINK_BATCH = 80


def _match_section(chunk: Chunk, source: str) -> DocumentSection | None:
    src = normalise(source)
    for sec in chunk.sections:
        if sec.number and (source.strip() == sec.number or src.startswith(normalise(sec.number))):
            return sec
    for sec in chunk.sections:
        if normalise(sec.title) and normalise(sec.title) in src:
            return sec
    return chunk.sections[0] if len(chunk.sections) == 1 else None


async def extract_requirements(ctx: JobContext, *, document_id: uuid.UUID) -> dict:
    settings = get_settings()
    async with ctx.session_factory() as s:
        doc = await s.get(Document, document_id)
        if doc is None or doc.status not in ("parsed", "extracted", "failed"):
            raise ValueError("Document must be parsed before extraction")
        project = await s.get(Project, doc.project_id)
        assert project is not None
        sections = list(
            await s.scalars(
                select(DocumentSection)
                .where(DocumentSection.document_id == document_id)
                .order_by(DocumentSection.order_index)
            )
        )
        doc.status = "extracting"
        await s.commit()
        doc_name, doc_type, project_id = doc.filename, doc.doc_type, project.id
        values = domain_values(project)

    relevant = [sec for sec in sections if sec.section_type not in SKIP_SECTION_TYPES and sec.content.strip()]
    chunks = chunk_sections(relevant, settings.llm_max_chunk_chars)
    sem = asyncio.Semaphore(settings.llm_concurrency)
    done = 0

    async def run_chunk(chunk: Chunk) -> list[tuple[ExtractedRequirement, DocumentSection | None]]:
        nonlocal done
        async with sem:
            result = await ctx.llm.run(
                EXTRACT_REQUIREMENTS,
                ExtractionResult,
                job_id=ctx.job_id,
                record=ctx.record_llm_call,
                document_name=doc_name,
                doc_type=doc_type.upper(),
                content=chunk.text,
                **values,
            )
        done += 1
        await ctx.progress(5 + int(75 * done / max(1, len(chunks))), f"Extracted chunk {done}/{len(chunks)}")
        return [(r, _match_section(chunk, r.source_section)) for r in result.requirements]

    try:
        results = await asyncio.gather(*(run_chunk(c) for c in chunks))
    except Exception:
        async with ctx.session_factory() as s:
            doc = await s.get(Document, document_id)
            assert doc is not None
            doc.status, doc.error = "failed", "Requirement extraction failed"
            await s.commit()
        raise

    # De-duplicate across chunk overlaps / repeated statements.
    seen: set[tuple[str, str]] = set()
    items: list[tuple[ExtractedRequirement, DocumentSection | None]] = []
    for batch in results:
        for req, sec in batch:
            dedupe_key = (req.req_type, normalise(req.title))
            if dedupe_key not in seen:
                seen.add(dedupe_key)
                items.append((req, sec))

    async with ctx.session_factory() as s:
        # Re-extraction replaces previous *draft* output for this document; approved items are preserved.
        await s.execute(
            delete(Requirement).where(Requirement.document_id == document_id, Requirement.status == "draft")
        )
        by_type: dict[str, list[tuple[ExtractedRequirement, DocumentSection | None]]] = {}
        for req, sec in items:
            by_type.setdefault(req.req_type, []).append((req, sec))
        created: list[Requirement] = []
        for req_type, group in by_type.items():
            keys = await allocate_keys(s, project_id, REQ_PREFIX[req_type], len(group))
            for key, (req, sec) in zip(keys, group, strict=True):
                row = Requirement(
                    project_id=project_id,
                    document_id=document_id,
                    section_id=sec.id if sec else None,
                    req_key=key,
                    req_type=req_type,
                    title=req.title[:300],
                    description=req.description,
                    priority=req.priority,
                    rationale=req.rationale,
                    source_ref=req.source_section[:80],
                    source_quote=req.source_quote,
                    confidence=clamp(req.confidence, 0.0, 1.0),
                )
                s.add(row)
                created.append(row)
        await s.commit()

    await ctx.progress(85, "Linking functional requirements to business requirements")
    links = await _link_hierarchy(ctx, project_id, created)

    async with ctx.session_factory() as s:
        doc = await s.get(Document, document_id)
        assert doc is not None
        doc.status = "extracted"
        await s.commit()

    counts: dict[str, int] = {}
    for r in created:
        counts[r.req_type] = counts.get(r.req_type, 0) + 1
    result: dict = {"requirements": len(created), "by_type": counts, "links": links, "chunks": len(chunks)}
    if not created:
        result["message"] = (
            "No requirements were found in this document"
            if chunks
            else "No requirement content found - every section is empty or a cover/contents page"
        )
    return result


async def _link_hierarchy(ctx: JobContext, project_id: uuid.UUID, created: list[Requirement]) -> int:
    async with ctx.session_factory() as s:
        business = list(
            await s.scalars(
                select(Requirement).where(
                    Requirement.project_id == project_id, Requirement.req_type == "business"
                )
            )
        )
    children = [
        r for r in created if r.req_type in ("functional", "non_functional", "business_rule", "regulatory")
    ]
    if not business or not children:
        return 0

    def fmt(rows: list[Requirement]) -> str:
        return "\n".join(f"{r.req_key}: {r.title} - {r.description[:240]}" for r in rows)

    valid_parents = {r.req_key: r.id for r in business}
    valid_children = {r.req_key: r.id for r in children}
    mapping: dict[uuid.UUID, uuid.UUID] = {}
    for i in range(0, len(children), LINK_BATCH):
        result = await ctx.llm.run(
            LINK_REQUIREMENTS,
            LinkingResult,
            job_id=ctx.job_id,
            record=ctx.record_llm_call,
            business=fmt(business),
            children=fmt(children[i : i + LINK_BATCH]),
        )
        for link in result.links:
            if link.child_key in valid_children and link.parent_key in valid_parents:
                mapping[valid_children[link.child_key]] = valid_parents[link.parent_key]

    async with ctx.session_factory() as s:
        for child_id, parent_id in mapping.items():
            row = await s.get(Requirement, child_id)
            if row is not None:
                row.parent_id = parent_id
        await s.commit()
    return len(mapping)
