"""Module 1: parse an uploaded document into a persisted section hierarchy."""

import uuid

from sqlalchemy import delete

from app.db.models import Document, DocumentSection
from app.services.images import download_linked_images, store_images
from app.services.jobs import JobContext
from app.services.parsing import parse_document
from app.services.storage import get_storage

MIN_TEXT_CHARS = 40  # below this there is nothing to extract requirements from
NO_TEXT_MESSAGE = (
    "No readable text was found in this document. If it is a scanned PDF, upload a text-based version. "
    "If it was imported from a link, the site may have returned a viewer or sign-in page instead of the file - "
    "download the file and upload it."
)


async def process_document(ctx: JobContext, *, document_id: uuid.UUID) -> dict:
    async with ctx.session_factory() as s:
        doc = await s.get(Document, document_id)
        if doc is None:
            raise ValueError("Document not found")
        doc.status, doc.error = "parsing", None
        await s.commit()
        storage_uri, filename, source_url = doc.storage_uri, doc.filename, doc.source_url

    await ctx.progress(10, "Downloading")
    data = await get_storage().get(storage_uri)
    await ctx.progress(30, "Parsing structure, tables and headings")
    try:
        parsed = await parse_document(data, filename)
        text_chars = sum(len(sec.content.strip()) for sec in parsed.sections)
        if text_chars < MIN_TEXT_CHARS:
            raise ValueError(NO_TEXT_MESSAGE)
    except Exception as exc:
        async with ctx.session_factory() as s:
            doc = await s.get(Document, document_id)
            assert doc is not None
            doc.status, doc.error = "failed", str(exc)[:2000]
            await s.commit()
        raise

    # Web pages only link their pictures; fetch them (safely) before the database transaction opens.
    linked, _ = await download_linked_images(parsed.sections, source_url)
    if linked:
        await ctx.progress(60, f"Downloaded images linked from the page ({linked} found)")
    n_images = sum(len(sec.images) for sec in parsed.sections)
    await ctx.progress(80, f"Saving {len(parsed.sections)} sections and {n_images} images")
    async with ctx.session_factory() as s:
        await s.execute(delete(DocumentSection).where(DocumentSection.document_id == document_id))
        ids = [uuid.uuid4() for _ in parsed.sections]
        for idx, (sec_id, sec) in enumerate(zip(ids, parsed.sections, strict=True)):
            s.add(
                DocumentSection(
                    id=sec_id,
                    document_id=document_id,
                    parent_id=ids[sec.parent_index] if sec.parent_index is not None else None,
                    order_index=idx,
                    number=sec.number,
                    title=sec.title,
                    level=sec.level,
                    section_type=sec.section_type,
                    content=sec.content,
                    page_start=sec.page_start,
                    page_end=sec.page_end,
                    table_count=sec.table_count,
                )
            )
        doc = await s.get(Document, document_id)
        assert doc is not None
        doc.status, doc.page_count = "parsed", parsed.page_count
        await s.flush()  # sections must exist before images reference them
        images = await store_images(s, doc, list(zip(ids, parsed.sections, strict=True)))
        await s.commit()

    by_type: dict[str, int] = {}
    for sec in parsed.sections:
        by_type[sec.section_type] = by_type.get(sec.section_type, 0) + 1
    return {
        "sections": len(parsed.sections),
        "tables": sum(x.table_count for x in parsed.sections),
        "section_types": by_type,
        "page_count": parsed.page_count,
        "images": images,
    }
