import logging
from pathlib import PurePath

import anyio

from app.services.parsing import parsers
from app.services.parsing.model import Block, ParsedDocument
from app.services.parsing.sections import build_sections

log = logging.getLogger(__name__)

ZIP_MAGIC = b"PK\x03\x04"

# extension -> (content type, magic-bytes check)
SUPPORTED_EXTENSIONS: dict[str, tuple[str, bytes | None]] = {
    ".pdf": ("application/pdf", b"%PDF"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ZIP_MAGIC),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ZIP_MAGIC),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ZIP_MAGIC),
    ".txt": ("text/plain", None),
    ".md": ("text/markdown", None),
    ".html": ("text/html", None),  # web pages imported from a link
    ".htm": ("text/html", None),
}
# Legacy binary formats - only via the optional Unstructured extra (LibreOffice in the image).
LEGACY_EXTENSIONS = {".ppt": "application/vnd.ms-powerpoint", ".doc": "application/msword"}


class UnsupportedDocumentError(ValueError):
    pass


def detect_type(filename: str, head: bytes) -> tuple[str, str]:
    ext = PurePath(filename).suffix.lower()
    if ext in SUPPORTED_EXTENSIONS:
        content_type, magic = SUPPORTED_EXTENSIONS[ext]
        if magic is not None and not head.startswith(magic):
            raise UnsupportedDocumentError(f"File content does not match its {ext} extension")
        if magic is None and b"\x00" in head[:4096]:
            raise UnsupportedDocumentError("Binary content in a text file")
        return ext, content_type
    if ext in LEGACY_EXTENSIONS and _unstructured_available():
        return ext, LEGACY_EXTENSIONS[ext]
    allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
    raise UnsupportedDocumentError(f"Unsupported file type '{ext}'. Allowed: {allowed}")


def _unstructured_available() -> bool:
    try:
        import unstructured  # noqa: F401
    except ImportError:
        return False
    return True


def _parse_with_unstructured(data: bytes, filename: str) -> list[Block]:
    """Fallback for scanned PDFs (OCR) and legacy Office formats."""
    import io

    from unstructured.partition.auto import partition

    blocks: list[Block] = []
    for el in partition(file=io.BytesIO(data), metadata_filename=filename, strategy="hi_res"):
        page = getattr(el.metadata, "page_number", None)
        category = el.category
        if category == "Title":
            depth = getattr(el.metadata, "category_depth", 0) or 0
            blocks.append(Block("heading", el.text, level=depth + 1, page=page))
        elif category == "Table" and getattr(el.metadata, "text_as_html", None):
            blocks.append(Block("table", el.metadata.text_as_html, page=page))
        elif el.text.strip():
            blocks.append(Block("paragraph", el.text, page=page))
    return blocks


def _parse_sync(data: bytes, ext: str, filename: str) -> ParsedDocument:
    page_count: int | None = None
    if ext == ".pdf":
        blocks, page_count = parsers.parse_pdf(data)
        text_chars = sum(len(b.text) for b in blocks)
        if page_count and text_chars / page_count < 50 and _unstructured_available():
            log.info("PDF looks scanned; falling back to Unstructured OCR")
            blocks = _parse_with_unstructured(data, filename)
    elif ext == ".docx":
        blocks = parsers.parse_docx(data)
    elif ext == ".pptx":
        blocks = parsers.parse_pptx(data)
    elif ext == ".xlsx":
        blocks = parsers.parse_xlsx(data)
    elif ext in (".txt", ".md"):
        blocks = parsers.parse_text(data)
    elif ext in (".html", ".htm"):
        blocks = parsers.parse_html(data)
    else:
        blocks = _parse_with_unstructured(data, filename)

    if not any(b.text.strip() for b in blocks):
        raise UnsupportedDocumentError("No extractable text found (scanned document without OCR support?)")
    return ParsedDocument(sections=build_sections(blocks), page_count=page_count)


async def parse_document(data: bytes, filename: str) -> ParsedDocument:
    ext, _ = detect_type(filename, data[:8192])
    # CPU-bound: keep it off the event loop.
    return await anyio.to_thread.run_sync(_parse_sync, data, ext, filename)
