import re
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.db.models import DocumentSection, Project
from app.services.llm.prompts import DOMAIN_PRIMERS

FIBONACCI = (1, 2, 3, 5, 8, 13, 21)


def domain_values(project: Project) -> dict[str, str]:
    return {
        "domain_name": project.domain.replace("_", " ").title(),
        "domain_primer": DOMAIN_PRIMERS.get(project.domain, DOMAIN_PRIMERS["other"]),
        "default_persona": project.default_persona,
    }


def snap_fibonacci(points: int) -> int:
    return min(FIBONACCI, key=lambda f: (abs(f - points), f))


_GOAL_LEADS = ("to ", "the ", "a ", "an ", "my ", "our ", "all ", "each ", "every ", "visibility", "access")


def _strip_lead(text: str, lead: str) -> str:
    t = text.strip().rstrip(" .")
    if t.lower().startswith(lead):
        t = t[len(lead) :].lstrip(" ,")
    return t


def normalise_goal(goal: str) -> str:
    """'I want upload invoices.' -> 'to upload invoices' so the narrative reads 'I want to upload invoices'."""
    g = _strip_lead(goal, "i want")
    if g and g[0].islower() and not g.lower().startswith(_GOAL_LEADS):
        g = f"to {g}"
    return g


def normalise_benefit(benefit: str) -> str:
    """'So that I can finance invoices.' -> 'I can finance invoices' (the narrative adds 'So that')."""
    return _strip_lead(benefit, "so that")


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


@dataclass
class Chunk:
    sections: list[DocumentSection]
    text: str


def render_section(section: DocumentSection) -> str:
    heading = f"{section.number} {section.title}" if section.number else section.title
    return f"{'#' * min(section.level, 6)} {heading}\n\n{section.content}".strip()


def chunk_sections(sections: list[DocumentSection], max_chars: int) -> list[Chunk]:
    """Pack whole sections into chunks under max_chars; split oversized sections on paragraph boundaries
    (tables are kept intact where possible because the splitter prefers blank-line separators)."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=max_chars, chunk_overlap=min(1000, max_chars // 20), separators=["\n\n", "\n", ". ", " "]
    )
    chunks: list[Chunk] = []
    current: list[DocumentSection] = []
    current_text: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal current, current_text, size
        if current_text:
            chunks.append(Chunk(current, "\n\n".join(current_text)))
        current, current_text, size = [], [], 0

    for section in sections:
        text = render_section(section)
        if len(text) > max_chars:
            flush()
            for part in splitter.split_text(text):
                chunks.append(Chunk([section], part))
            continue
        if size + len(text) > max_chars:
            flush()
        current.append(section)
        current_text.append(text)
        size += len(text) + 2
    flush()
    return chunks
