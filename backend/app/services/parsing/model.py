"""Format-neutral intermediate representation produced by every parser."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

BlockKind = Literal["heading", "paragraph", "table", "image"]

NUMBERED_HEADING = re.compile(r"^(?P<num>\d{1,2}(?:\.\d{1,3}){0,5})\.?\s+(?P<title>[A-Za-z(].{1,150})$")
REQ_ID_LINE = re.compile(r"^(?:BR|FR|NFR|REQ|BRL|RUL)[-_ ]?\d+", re.IGNORECASE)


@dataclass
class Block:
    kind: BlockKind
    text: str  # images: alt text / description, may be empty
    level: int = 0  # headings only
    number: str | None = None  # "3.2.1"
    page: int | None = None
    image: bytes | None = None  # images only: the raw embedded bytes
    image_url: str | None = None  # images only: where a web page links the picture (downloaded later, safely)


@dataclass
class ParsedImage:
    data: bytes  # empty until downloaded when the picture is only linked (url)
    alt: str
    offset: int  # character position in the section content where the image appears
    page: int | None = None
    url: str | None = None  # linked picture on a web page (may be relative to the page address)


@dataclass
class ParsedSection:
    title: str
    level: int
    number: str | None = None
    content_parts: list[str] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    table_count: int = 0
    section_type: str = "other"
    parent_index: int | None = None
    images: list[ParsedImage] = field(default_factory=list)

    @property
    def content(self) -> str:
        return "\n\n".join(p for p in self.content_parts if p.strip())


@dataclass
class ParsedDocument:
    sections: list[ParsedSection]
    page_count: int | None = None


def split_heading_number(text: str) -> tuple[str | None, str]:
    """'3.2 Functional Requirements' -> ('3.2', 'Functional Requirements')."""
    m = NUMBERED_HEADING.match(text.strip())
    if m and not REQ_ID_LINE.match(text.strip()):
        return m.group("num"), m.group("title").strip()
    return None, text.strip()


_MINOR_WORDS = {"a", "an", "and", "of", "the", "to", "for", "in", "on", "or", "with", "by", "&", "/", "-"}


def looks_like_title(title: str) -> bool:
    """Distinguish '3 Functional Requirements' from list items like '3 Customer submits the form'."""
    words = [w for w in title.split() if w.lower() not in _MINOR_WORDS]
    if not words or len(words) > 12:
        return False
    if title.isupper():
        return True
    capitalised = sum(1 for w in words if w[0].isupper() or w[0].isdigit())
    return capitalised / len(words) >= 0.6


def level_from_number(number: str | None, fallback: int) -> int:
    return number.count(".") + 1 if number else fallback


def to_markdown_table(rows: Sequence[Sequence[object]]) -> str:
    """Render a table as GitHub markdown - preserves structure for the LLM and for display."""

    def cell(v: object) -> str:
        s = "" if v is None else str(v)
        return s.replace("|", "\\|").replace("\r", " ").replace("\n", "<br>").strip()

    rows = [r for r in rows if any(c not in (None, "") for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [[cell(c) for c in r] + [""] * (width - len(r)) for r in rows]
    header, body = norm[0], norm[1:]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)
