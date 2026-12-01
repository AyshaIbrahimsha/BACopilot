"""Per-format extractors. Each returns a flat list of Blocks in reading order, preserving tables as markdown."""

import io
import re
from collections import Counter

from app.services.parsing.model import (
    Block,
    level_from_number,
    looks_like_title,
    split_heading_number,
    to_markdown_table,
)

MAX_SHEET_ROWS = 2000

# ------------------------------------------------------------------ PDF (PyMuPDF)


def parse_pdf(data: bytes) -> tuple[list[Block], int]:
    import pymupdf

    blocks: list[Block] = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        page_count = doc.page_count
        # 1st pass: dominant body font size → heading threshold.
        sizes: Counter[float] = Counter()
        for page in doc:
            for b in page.get_text("dict")["blocks"]:
                for line in b.get("lines", []):
                    for span in line["spans"]:
                        if span["text"].strip():
                            sizes[round(span["size"], 1)] += len(span["text"])
        body_size = sizes.most_common(1)[0][0] if sizes else 10.0
        heading_sizes = sorted({s for s in sizes if s >= body_size * 1.15}, reverse=True)

        for page_no, page in enumerate(doc, start=1):
            table_rects = []
            try:
                for table in page.find_tables().tables:
                    table_rects.append(pymupdf.Rect(table.bbox))
                    md = to_markdown_table(table.extract())
                    if md:
                        blocks.append(Block("table", md, page=page_no))
            except Exception:  # noqa: BLE001 - table detection is best-effort on malformed pages
                table_rects = []

            for b in page.get_text("dict", sort=True)["blocks"]:
                if b.get("type") == 1 and b.get("image"):
                    blocks.append(Block("image", "", page=page_no, image=bytes(b["image"])))
                    continue
                if b.get("type") != 0:
                    continue
                if any(pymupdf.Rect(b["bbox"]).intersects(r) for r in table_rects):
                    continue  # already emitted as a table
                para: list[str] = []
                for line in b["lines"]:
                    text = "".join(s["text"] for s in line["spans"]).strip()
                    if not text:
                        continue
                    span = max(line["spans"], key=lambda s: len(s["text"]))
                    size = round(span["size"], 1)
                    bold = bool(span["flags"] & 16) or "bold" in span["font"].lower()
                    number, title = split_heading_number(text)
                    is_heading = len(text) < 160 and (
                        size in heading_sizes or (bold and number is not None) or (bold and text.isupper())
                    )
                    if is_heading:
                        if para:
                            blocks.append(Block("paragraph", " ".join(para), page=page_no))
                            para = []
                        rank = (
                            heading_sizes.index(size) + 1 if size in heading_sizes else len(heading_sizes) + 1
                        )
                        blocks.append(
                            Block(
                                "heading",
                                title,
                                level=level_from_number(number, rank),
                                number=number,
                                page=page_no,
                            )
                        )
                    else:
                        para.append(text)
                if para:
                    blocks.append(Block("paragraph", " ".join(para), page=page_no))
    return blocks, page_count


# ------------------------------------------------------------------ DOCX (python-docx)


def parse_docx(data: bytes) -> list[Block]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    blocks: list[Block] = []
    heading_re = re.compile(r"^heading\s*(\d)", re.IGNORECASE)

    part = document.part
    for item in document.iter_inner_content():  # body order: paragraphs and tables interleaved
        if isinstance(item, Table):
            md = to_markdown_table([_row_texts(row) for row in item.rows])
            if md:
                blocks.append(Block("table", md))
            blocks.extend(_docx_images(item._tbl, part))  # e.g. screens laid out side by side in a table
            continue
        assert isinstance(item, Paragraph)
        text = item.text.strip()
        if text:
            style = (item.style.name if item.style is not None else "") or ""
            number, title = split_heading_number(text)
            m = heading_re.match(style)
            if m or style.lower() == "title":
                level = int(m.group(1)) if m else 1
                blocks.append(Block("heading", title, level=level_from_number(number, level), number=number))
            elif (
                number
                and len(text) < 120
                and looks_like_title(title)
                and all(r.bold for r in item.runs if r.text.strip())
            ):
                blocks.append(Block("heading", title, level=level_from_number(number, 1), number=number))
            elif style.lower().startswith("list"):
                blocks.append(Block("paragraph", f"- {text}"))
            else:
                blocks.append(Block("paragraph", text))
        blocks.extend(_docx_images(item._p, part))  # pictures anchored in this paragraph, after its text
    return blocks


_W_NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "v": "urn:schemas-microsoft-com:vml",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
}
_A_BLIP = f"{{{_W_NS['a']}}}blip"
_V_IMAGEDATA = f"{{{_W_NS['v']}}}imagedata"
_WP_DOCPR = f"{{{_W_NS['wp']}}}docPr"
_R_EMBED = f"{{{_W_NS['r']}}}embed"
_R_ID = f"{{{_W_NS['r']}}}id"


def _docx_images(element, part) -> list[Block]:  # type: ignore[no-untyped-def]
    """Embedded pictures (DrawingML and legacy VML) inside a body element, in document order. Linked (not
    embedded) pictures have no bytes in the file and are skipped. Alt text comes from the drawing's docPr."""
    blocks: list[Block] = []
    seen: set[str] = set()
    alt = ""
    for node in element.iter():
        if node.tag == _WP_DOCPR:
            alt = (node.get("descr") or node.get("title") or "").strip()
            continue
        if node.tag == _A_BLIP:
            rid = node.get(_R_EMBED)
        elif node.tag == _V_IMAGEDATA:
            rid = node.get(_R_ID)
        else:
            continue
        if not rid or rid in seen:  # mc:AlternateContent repeats the same picture as a fallback
            continue
        seen.add(rid)
        blob = getattr(part.related_parts.get(rid), "blob", None)
        if blob:
            blocks.append(Block("image", alt, image=blob))
        alt = ""
    return blocks


def _row_texts(row) -> list[str]:  # type: ignore[no-untyped-def]
    """python-docx returns the same underlying <w:tc> once per grid column for horizontally merged cells;
    emit each physical cell once (identical text in distinct cells, e.g. 'Yes' | 'Yes', is preserved)."""
    texts: list[str] = []
    previous = None
    for cell in row.cells:
        if cell._tc is previous:
            continue
        previous = cell._tc
        texts.append(cell.text)
    return texts


# ------------------------------------------------------------------ PPTX (python-pptx)


def parse_pptx(data: bytes) -> list[Block]:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    blocks: list[Block] = []
    for idx, slide in enumerate(prs.slides, start=1):
        title_shape = slide.shapes.title
        title = (
            title_shape.text_frame.text.strip()
            if title_shape is not None and title_shape.has_text_frame
            else ""
        )
        blocks.append(Block("heading", title or f"Slide {idx}", level=1, page=idx))
        for shape in slide.shapes:
            if shape == title_shape:
                continue
            if shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                md = to_markdown_table(rows)
                if md:
                    blocks.append(Block("table", md, page=idx))
            elif shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in p.runs).strip()
                    if text:
                        blocks.append(Block("paragraph", ("  " * p.level) + f"- {text}", page=idx))
            else:
                try:
                    blob = shape.image.blob  # Picture and picture placeholders
                except (AttributeError, ValueError, KeyError):
                    continue
                c_nv = shape._element.find(
                    ".//{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr"
                )
                alt = (c_nv.get("descr") or "").strip() if c_nv is not None else ""
                blocks.append(Block("image", alt, page=idx, image=blob))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                blocks.append(Block("paragraph", f"Speaker notes: {notes}", page=idx))
    return blocks


# ------------------------------------------------------------------ XLSX (openpyxl)


def parse_xlsx(data: bytes) -> list[Block]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    blocks: list[Block] = []
    try:
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                if any(v not in (None, "") for v in row):
                    rows.append(list(row))
                if len(rows) >= MAX_SHEET_ROWS:
                    break
            if not rows:
                continue
            blocks.append(Block("heading", ws.title, level=1))
            blocks.append(Block("table", to_markdown_table(rows)))
    finally:
        wb.close()
    return blocks


# ------------------------------------------------------------------ HTML (web pages imported from a link)

HTML_DROP = (
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "iframe",
)
HTML_INLINE = {
    "a",
    "abbr",
    "b",
    "br",
    "code",
    "em",
    "i",
    "kbd",
    "mark",
    "q",
    "s",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "time",
    "u",
    "img",
    "label",
}
HTML_TEXT_BLOCKS = {"p", "pre", "blockquote", "dt", "dd", "figcaption", "caption", "summary"}


def parse_html(data: bytes) -> list[Block]:
    from bs4 import BeautifulSoup, Comment, NavigableString, Tag

    soup = BeautifulSoup(data, "lxml")
    for tag in soup(HTML_DROP):
        tag.decompose()
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    # Prefer the main content area when the page marks one (skips menus and cookie banners).
    root = soup.find("main") or soup.find("article") or soup.select_one('[role="main"]') or soup.body or soup

    blocks: list[Block] = []
    buffer: list[str] = []

    def flush() -> None:
        text = re.sub(r"\s+", " ", " ".join(buffer)).strip()
        buffer.clear()
        if len(text) > 1:
            blocks.append(Block("paragraph", text))

    def text_of(tag: Tag) -> str:
        return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                if str(child).strip():
                    buffer.append(str(child))
                continue
            if not isinstance(child, Tag):
                continue
            name = (child.name or "").lower()
            if re.fullmatch(r"h[1-6]", name):
                flush()
                text = text_of(child)
                if text:
                    number, title = split_heading_number(text)
                    blocks.append(
                        Block(
                            "heading",
                            title[:500],
                            level=level_from_number(number, int(name[1])),
                            number=number,
                        )
                    )
            elif name == "img":
                flush()
                blocks.extend(_html_images(child))
            elif name == "table":
                flush()
                rows = [[text_of(cell) for cell in tr.find_all(["th", "td"])] for tr in child.find_all("tr")]
                md = to_markdown_table([r for r in rows if r])
                if md:
                    blocks.append(Block("table", md))
                blocks.extend(_html_images(child))
            elif name == "li":
                flush()
                text = text_of(child)
                if text:
                    blocks.append(Block("paragraph", f"- {text}"))
                blocks.extend(_html_images(child))
            elif name in HTML_TEXT_BLOCKS:
                flush()
                text = text_of(child)
                if text:
                    blocks.append(Block("paragraph", text))
                blocks.extend(_html_images(child))
            elif name in HTML_INLINE:
                buffer.append(child.get_text(" "))
            else:
                flush()
                walk(child)
        flush()

    # Pages without their own <h1> still get a meaningful first section: the page <title>.
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if page_title and not (isinstance(root, Tag) and root.find("h1")):
        blocks.append(Block("heading", page_title[:500], level=1))

    walk(root)
    return blocks


_SRCSET_ITEM = re.compile(r"\s*([^\s,]+)(?:\s+(\d+(?:\.\d+)?)([wx]))?\s*(?:,|$)")
_DATA_URI = re.compile(r"^data:image/[\w.+-]+;base64,(.+)$", re.IGNORECASE | re.DOTALL)


def _best_src(img) -> str | None:  # type: ignore[no-untyped-def]
    """The largest candidate: srcset/data-srcset (by width or density), then lazy-load data-src, then src."""
    for attr in ("srcset", "data-srcset"):
        srcset = img.get(attr)
        if srcset:
            candidates = [
                (float(m.group(2) or 1), m.group(1)) for m in _SRCSET_ITEM.finditer(srcset) if m.group(1)
            ]
            if candidates:
                return max(candidates)[1]
    for attr in ("data-src", "data-original", "src"):
        value = (img.get(attr) or "").strip()
        if value and not value.startswith(("javascript:", "about:", "blob:")):
            return value
    return None


def _html_images(tag) -> list[Block]:  # type: ignore[no-untyped-def]
    """Pictures in a web page element, in order. Inline data: URIs are decoded here; linked pictures keep their
    address and are downloaded later through the same SSRF-safe fetcher as the page (only for link imports)."""
    import base64
    import binascii

    imgs = [tag] if (tag.name or "").lower() == "img" else tag.find_all("img")
    blocks: list[Block] = []
    for img in imgs:
        src = _best_src(img)
        if not src:
            continue
        alt = re.sub(r"\s+", " ", (img.get("alt") or img.get("title") or "")).strip()[:500]
        m = _DATA_URI.match(src)
        if m:
            try:
                blocks.append(Block("image", alt, image=base64.b64decode(m.group(1), validate=False)))
            except (binascii.Error, ValueError):
                continue
        elif not src.startswith("data:"):
            blocks.append(Block("image", alt, image_url=src))
    return blocks


# ------------------------------------------------------------------ TXT / Markdown

MD_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")


def parse_text(data: bytes) -> list[Block]:
    text = data.decode("utf-8-sig", errors="replace")
    blocks: list[Block] = []
    para: list[str] = []
    table: list[str] = []

    def flush() -> None:
        if para:
            blocks.append(Block("paragraph", " ".join(para)))
            para.clear()
        if table:
            blocks.append(Block("table", "\n".join(table)))
            table.clear()

    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith("|"):
            if para:
                blocks.append(Block("paragraph", " ".join(para)))
                para.clear()
            table.append(stripped)
            continue
        if table:
            flush()
        md = MD_HEADING.match(stripped)
        number, title = split_heading_number(stripped)
        if md:
            flush()
            n, t = split_heading_number(md.group(2))
            blocks.append(Block("heading", t, level=level_from_number(n, len(md.group(1))), number=n))
        elif (
            number
            and len(stripped) < 120
            and not stripped.endswith((".", ";", ",", ":"))
            and ("." in number or looks_like_title(title))
        ):
            flush()
            blocks.append(Block("heading", title, level=level_from_number(number, 1), number=number))
        elif stripped[:2] in ("- ", "* ", "• "):
            flush()
            blocks.append(Block("paragraph", f"- {stripped[2:]}"))
        else:
            para.append(stripped)
    flush()
    return blocks
