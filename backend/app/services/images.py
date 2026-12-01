"""Pictures embedded in source documents (Figma screens, mock-ups, diagrams).

Parsing yields the raw bytes per section; here they are filtered, normalised to a browser-safe raster format,
stored once per document, and recorded in document_images with the section and text position they appear at.
A user story shows the screens of the section its requirement was extracted from."""

import hashlib
import io
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, DocumentImage, DocumentSection, Requirement
from app.services.jobs import JobContext
from app.services.parsing import parse_document
from app.services.parsing.model import ParsedSection
from app.services.storage import get_storage
from app.services.url_import import fetch_images

log = logging.getLogger(__name__)

MIN_SIDE = 80  # px; smaller pictures are icons, bullets and logos, not screens
MAX_IMAGES_PER_DOCUMENT = 1000
MAX_PIXELS = 50_000_000  # decompression-bomb guard
SAFE_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


@dataclass
class NormalisedImage:
    data: bytes
    content_type: str
    width: int
    height: int


def normalise(data: bytes) -> NormalisedImage | None:
    """Browser-safe raster or None (unreadable, vector/WMF/EMF, too small, or absurdly large). PNG, JPEG, GIF and
    WebP are kept byte-for-byte; other rasters (BMP, TIFF...) are converted to PNG. SVG is never served."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            if fmt in ("WMF", "EMF") or width < MIN_SIDE or height < MIN_SIDE or width * height > MAX_PIXELS:
                return None
            if fmt in SAFE_FORMATS:
                return NormalisedImage(data, SAFE_FORMATS[fmt], width, height)
            out = io.BytesIO()
            img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB").save(out, format="PNG")
            return NormalisedImage(out.getvalue(), "image/png", width, height)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None


async def store_images(
    session: AsyncSession,
    document: Document,
    placed: Sequence[tuple[uuid.UUID | None, ParsedSection]],
) -> int:
    """Replace the document's images with those of the parsed sections. `placed` pairs each parsed section with
    the id of the stored section it belongs to. Each distinct picture is stored once per document."""
    storage = get_storage()
    prefix = f"{document.project_id}/{document.id}/images/"
    await session.execute(delete(DocumentImage).where(DocumentImage.document_id == document.id))
    try:
        await storage.delete_prefix(prefix)
    except Exception:  # noqa: BLE001 - stale files are harmless; new ones are written under content hashes
        log.warning("Could not clear old images of document %s", document.id, exc_info=True)

    stored: dict[str, str] = {}  # sha256 -> storage uri
    order = 0
    for section_id, section in placed:
        for parsed in section.images:
            if order >= MAX_IMAGES_PER_DOCUMENT:
                break
            img = normalise(parsed.data)
            if img is None:
                continue
            sha = hashlib.sha256(img.data).hexdigest()
            if sha not in stored:
                stored[sha] = await storage.put(
                    f"{prefix}{sha[:40]}.{EXTENSIONS[img.content_type]}", img.data, img.content_type
                )
            session.add(
                DocumentImage(
                    document_id=document.id,
                    section_id=section_id,
                    order_index=order,
                    offset=parsed.offset,
                    page=parsed.page,
                    content_type=img.content_type,
                    width=img.width,
                    height=img.height,
                    size_bytes=len(img.data),
                    sha256=sha,
                    storage_uri=stored[sha],
                    alt_text=parsed.alt[:500],
                )
            )
            order += 1
    document.image_count = order
    return order


MAX_LINKED_IMAGES = 60  # per web page; pages can link hundreds of icons and thumbnails


async def download_linked_images(sections: Sequence[ParsedSection], page_url: str | None) -> tuple[int, int]:
    """Fill in the bytes of pictures a web page only links to (<img src="...">). Only for documents imported
    from a link: the page address resolves relative links, and the user asked BA Copilot to read that page.
    Uploaded HTML files keep only pictures embedded in them. Returns (linked, downloaded)."""
    pending = [img for sec in sections for img in sec.images if img.url and not img.data]
    if not pending or not page_url:
        return len(pending), 0
    absolute: dict[int, str] = {}
    for i, img in enumerate(pending):
        url = urljoin(page_url, img.url or "")
        if urlsplit(url).scheme in ("http", "https"):
            absolute[i] = url
    wanted = list(dict.fromkeys(absolute.values()))[:MAX_LINKED_IMAGES]
    fetched = await fetch_images(wanted) if wanted else {}
    for i, img in enumerate(pending):
        img.data = fetched.get(absolute.get(i, ""), b"")
    return len(pending), len(fetched)


def align_sections(
    parsed: Sequence[ParsedSection], existing: Sequence[DocumentSection]
) -> list[tuple[uuid.UUID | None, ParsedSection]]:
    """Map a fresh parse onto the sections already stored (so requirements keep their section links). Sections are
    matched in order by title; a parsed section with no stored counterpart (e.g. one holding only pictures, which
    older versions dropped) gives its pictures to the last matched section before it."""
    rows = sorted(existing, key=lambda s: s.order_index)
    out: list[tuple[uuid.UUID | None, ParsedSection]] = []
    j = 0
    last: uuid.UUID | None = None
    for sec in parsed:
        k = j
        while k < len(rows) and rows[k].title != sec.title[:500]:
            k += 1
        if k < len(rows):
            last, j = rows[k].id, k + 1
        out.append((last, sec))
    return out


async def extract_document_images(ctx: JobContext, *, document_id: uuid.UUID) -> dict:
    """Backfill job for documents parsed before images were extracted: re-reads the file and attaches its pictures
    to the existing sections, without touching sections, requirements or stories."""
    async with ctx.session_factory() as s:
        doc = await s.get(Document, document_id)
        if doc is None:
            raise ValueError("Document not found")
        storage_uri, filename, source_url = doc.storage_uri, doc.filename, doc.source_url
    await ctx.progress(10, "Reading document")
    data = await get_storage().get(storage_uri)
    await ctx.progress(30, "Extracting screens and images")
    parsed = await parse_document(data, filename)
    linked, _ = await download_linked_images(parsed.sections, source_url)
    if linked:
        await ctx.progress(60, f"Downloaded images linked from the page ({linked} found)")
    async with ctx.session_factory() as s:
        doc = await s.get(Document, document_id)
        assert doc is not None
        existing = list(
            await s.scalars(select(DocumentSection).where(DocumentSection.document_id == document_id))
        )
        count = await store_images(s, doc, align_sections(parsed.sections, existing))
        await s.commit()
    return {"images": count, "message": f"{count} screens/images extracted from {filename}"}


# ------------------------------------------------------------------ story -> screens

# Lines that open a new scenario/flow inside one requirement section: screens after such a line belong to it.
_SCENARIO = re.compile(
    r"^[ \t]*(?:-\s*)?(?:scenario|use case|alternate flow|alternative flow|exception flow|error scenario)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_position(content: str, quote: str) -> int | None:
    """Where the requirement's source quote sits in the section text (whitespace-insensitive), if found."""
    if not quote.strip():
        return None
    probe = _norm(quote)[:80]
    flat, index_map = [], []
    prev_space = False
    for i, ch in enumerate(content):
        if ch.isspace():
            if prev_space:
                continue
            flat.append(" ")
            prev_space = True
        else:
            flat.append(ch.lower())
            prev_space = False
        index_map.append(i)
    pos = "".join(flat).find(probe)
    return index_map[pos] if pos >= 0 else None


async def resolve_section(session: AsyncSession, req: Requirement) -> DocumentSection | None:
    if req.section_id:
        section = await session.get(DocumentSection, req.section_id)
        if section is not None:
            return section
    if not req.document_id:
        return None
    sections = list(
        await session.scalars(select(DocumentSection).where(DocumentSection.document_id == req.document_id))
    )
    probe = _norm(req.source_quote)[:80]
    if probe:
        for sec in sections:
            if probe in _norm(sec.content):
                return sec
    ref = _norm(req.source_ref)
    return next(
        (s for s in sections if ref and (_norm(s.title) == ref or s.number == req.source_ref.strip())), None
    )


def split_by_scenario(
    images: Sequence[DocumentImage], content: str, quote_at: int | None
) -> tuple[list[DocumentImage], list[DocumentImage]]:
    """(screens for the requirement's own scenario, the section's other screens). Without scenario markers, or when
    the quote cannot be placed, every screen in the section is relevant."""
    starts = [m.start() for m in _SCENARIO.finditer(content)]
    if quote_at is None or not starts:
        return list(images), []
    start = max((p for p in starts if p <= quote_at), default=0)
    end = min((p for p in starts if p > quote_at), default=len(content) + 1)
    primary = [img for img in images if start <= img.offset < end]
    if not primary:
        return list(images), []
    return primary, [img for img in images if img not in primary]
