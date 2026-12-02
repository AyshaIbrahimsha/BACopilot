import hashlib
import logging
import re
import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from sqlalchemy import delete, select

from app.api.deps import DbSession, ProjectContext, ProjectEditor, ProjectReader
from app.api.dispatch import Dispatcher, DispatcherDep, audit
from app.api.schemas import DocType, DocumentOut, ImportUrlRequest, JobAccepted, SectionOut, UploadResponse
from app.core.config import get_settings
from app.db.models import Document, DocumentImage, DocumentSection
from app.services.document_pipeline import process_document
from app.services.extraction import extract_requirements
from app.services.gaps import analyze_gaps
from app.services.images import extract_document_images
from app.services.jobs import JobContext
from app.services.parsing import UnsupportedDocumentError
from app.services.parsing.registry import detect_type
from app.services.storage import get_storage
from app.services.url_import import UrlImportError, fetch_document

router = APIRouter(prefix="/projects/{project_id}/documents", tags=["documents"])
log = logging.getLogger(__name__)

READ_CHUNK = 1024 * 1024


def _safe_filename(name: str) -> str:
    base = re.sub(r"[^\w.\- ]+", "_", name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]).strip(" .")
    return base[:200] or "document"


async def _parse_then_extract(ctx: JobContext, *, document_id: uuid.UUID) -> dict:
    """Upload pipeline: parse -> extract requirements -> gap analysis (one job)."""
    parsed = await process_document(ctx, document_id=document_id)
    extracted = await extract_requirements(ctx, document_id=document_id)
    result: dict = {"parse": parsed, "extraction": extracted}
    if "message" in extracted:
        result["message"] = extracted["message"]  # surfaced by the UI's job tracker
    # Gaps are found automatically. A failure here must not fail the upload: requirements are already saved,
    # and the analysis can be re-run from the Documents or Gap Analysis page.
    await ctx.progress(92, "Looking for gaps, ambiguities and contradictions")
    try:
        result["gaps"] = await analyze_gaps(ctx, document_id=document_id)
    except Exception as exc:  # noqa: BLE001 - reported in the job result instead
        log.warning("Gap analysis after upload failed for document %s", document_id, exc_info=True)
        result["gaps"] = {"error": str(exc)[:300]}
        result.setdefault(
            "message", "Requirements extracted, but gap analysis failed - run it again from the Gap Analysis page"
        )
    return result


async def _get_document(session: DbSession, project_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    doc = await session.get(Document, document_id)
    if doc is None or doc.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc


@router.post("", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    ctx: ProjectEditor,
    session: DbSession,
    dispatcher: DispatcherDep,
    file: Annotated[UploadFile, File(description="PDF, DOCX, PPTX, XLSX or TXT")],
    doc_type: Annotated[DocType, Form()] = "brd",
    auto_extract: Annotated[bool, Form()] = True,
) -> UploadResponse:
    limit = get_settings().max_upload_bytes
    filename = _safe_filename(file.filename or "document")
    buf = bytearray()
    while chunk := await file.read(READ_CHUNK):
        buf.extend(chunk)
        if len(buf) > limit:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"File exceeds {get_settings().max_upload_mb} MB"
            )
    return await _store_and_process(
        ctx, session, dispatcher, filename, bytes(buf), doc_type, auto_extract, source_url=None
    )


@router.post("/import-url", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def import_from_url(
    body: ImportUrlRequest, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> UploadResponse:
    """Fetch a public web page or a direct link to a PDF/DOCX/PPTX/XLSX/TXT file and process it like an upload."""
    try:
        fetched = await fetch_document(body.url, get_settings().max_upload_bytes)
    except UrlImportError as exc:
        raise HTTPException(422, str(exc)) from exc  # 422: the link was understood but cannot be imported
    return await _store_and_process(
        ctx,
        session,
        dispatcher,
        _safe_filename(fetched.filename),
        fetched.data,
        body.doc_type,
        body.auto_extract,
        source_url=fetched.final_url,
    )


async def _store_and_process(
    ctx: ProjectContext,
    session: DbSession,
    dispatcher: Dispatcher,
    filename: str,
    data: bytes,
    doc_type: str,
    auto_extract: bool,
    source_url: str | None,
) -> UploadResponse:
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
    try:
        _, content_type = detect_type(filename, data[:8192])
    except UnsupportedDocumentError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(exc)) from exc

    sha = hashlib.sha256(data).hexdigest()
    existing = await session.scalar(
        select(Document).where(Document.project_id == ctx.project.id, Document.sha256 == sha)
    )
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"message": "This document was already uploaded", "document_id": str(existing.id)},
        )

    doc_id = uuid.uuid4()
    uri = await get_storage().put(f"{ctx.project.id}/{doc_id}/{filename}", data, content_type)
    doc = Document(
        id=doc_id,
        project_id=ctx.project.id,
        filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        sha256=sha,
        storage_uri=uri,
        source_url=source_url,
        doc_type=doc_type,
        uploaded_by=ctx.user.id,
    )
    session.add(doc)
    details = {"filename": filename, "sha256": sha} | ({"source_url": source_url} if source_url else {})
    await audit(
        session, ctx, "document.import_url" if source_url else "document.upload", "document", doc_id, details
    )
    await session.flush()

    fn, kind = (
        (_parse_then_extract, "parse_and_extract") if auto_extract else (process_document, "parse_document")
    )
    job = await dispatcher.submit(session, ctx, kind, fn, {"document_id": str(doc_id)}, document_id=doc_id)
    return UploadResponse(document=DocumentOut.model_validate(doc), job_id=job.id)


@router.get("", response_model=list[DocumentOut])
async def list_documents(ctx: ProjectReader, session: DbSession) -> list[Document]:
    return list(
        await session.scalars(
            select(Document).where(Document.project_id == ctx.project.id).order_by(Document.created_at.desc())
        )
    )


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, ctx: ProjectReader, session: DbSession) -> Document:
    return await _get_document(session, ctx.project.id, document_id)


@router.get("/{document_id}/sections", response_model=list[SectionOut])
async def get_sections(
    document_id: uuid.UUID, ctx: ProjectReader, session: DbSession
) -> list[DocumentSection]:
    await _get_document(session, ctx.project.id, document_id)
    return list(
        await session.scalars(
            select(DocumentSection)
            .where(DocumentSection.document_id == document_id)
            .order_by(DocumentSection.order_index)
        )
    )


@router.post("/{document_id}/extract", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def extract(
    document_id: uuid.UUID, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> JobAccepted:
    doc = await _get_document(session, ctx.project.id, document_id)
    if doc.status not in ("parsed", "extracted", "failed"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Document is '{doc.status}'")
    job = await dispatcher.submit(
        session,
        ctx,
        "extract_requirements",
        extract_requirements,
        {"document_id": str(document_id)},
        document_id=document_id,
    )
    return JobAccepted(job_id=job.id)


@router.post("/{document_id}/gaps", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def gap_analysis(
    document_id: uuid.UUID, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> JobAccepted:
    doc = await _get_document(session, ctx.project.id, document_id)
    if doc.status not in ("parsed", "extracted"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Parse the document first")
    job = await dispatcher.submit(
        session, ctx, "analyze_gaps", analyze_gaps, {"document_id": str(document_id)}, document_id=document_id
    )
    return JobAccepted(job_id=job.id)


@router.post("/{document_id}/images", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def extract_images(
    document_id: uuid.UUID, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> JobAccepted:
    """Extract embedded screens/images from a document parsed before image support, keeping its sections,
    requirements and stories as they are. New uploads do this automatically."""
    doc = await _get_document(session, ctx.project.id, document_id)
    if doc.status not in ("parsed", "extracted"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Parse the document first")
    job = await dispatcher.submit(
        session,
        ctx,
        "extract_images",
        extract_document_images,
        {"document_id": str(document_id)},
        document_id=document_id,
    )
    return JobAccepted(job_id=job.id)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: uuid.UUID, ctx: ProjectEditor, session: DbSession) -> None:
    doc = await _get_document(session, ctx.project.id, document_id)
    storage = get_storage()
    await storage.delete(doc.storage_uri)
    await storage.delete_prefix(f"{doc.project_id}/{doc.id}/")  # extracted images
    await session.execute(delete(DocumentImage).where(DocumentImage.document_id == doc.id))
    await audit(session, ctx, "document.delete", "document", document_id, {"filename": doc.filename})
    await session.delete(doc)
    await session.commit()
