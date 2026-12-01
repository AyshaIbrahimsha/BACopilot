"""Fold a flat block stream into a section hierarchy and classify each section."""

import re

from app.services.parsing.model import Block, ParsedImage, ParsedSection

# Ordered: first match wins. Patterns run against the lower-cased heading title.
SECTION_TYPES: list[tuple[str, re.Pattern[str]]] = [
    (
        "non_functional_requirements",
        re.compile(
            r"non[\s-]?functional|nfr|quality attributes|performance requirements|security requirements|availability"
        ),
    ),
    (
        "functional_requirements",
        re.compile(
            r"functional (requirements|specification)|system requirements|features|use cases?|capabilit"
        ),
    ),
    ("business_requirements", re.compile(r"business requirements|business needs|objectives|business goals")),
    ("business_rules", re.compile(r"business rules?|rules and policies|validation rules|calculation rules")),
    ("regulatory", re.compile(r"regulat|compliance|aml|kyc|sanction|basel|ucp ?600|urdg|isbp|gdpr|pci")),
    ("process_flow", re.compile(r"process (flow|description|map)|workflow|to-be|as-is|journey|sequence")),
    ("assumptions", re.compile(r"assumption")),
    ("dependencies", re.compile(r"dependenc|interfaces?|integration")),
    ("constraints", re.compile(r"constraint|limitation")),
    ("scope", re.compile(r"\bscope\b|in[\s-]scope|out[\s-]of[\s-]scope")),
    ("introduction", re.compile(r"introduction|purpose|overview|background|executive summary")),
    ("glossary", re.compile(r"glossary|definitions|abbreviations|acronyms|terminology")),
    ("data_requirements", re.compile(r"data (requirements|model|dictionary)|fields|reports?")),
    ("revision_history", re.compile(r"revision|version history|document control|approvals?|sign[\s-]?off")),
]


def classify_section(title: str, parent_type: str | None = None) -> str:
    lowered = title.lower()
    for section_type, pattern in SECTION_TYPES:
        if pattern.search(lowered):
            return section_type
    # Sub-sections inherit the parent's semantic type ("3.2 Invoice Upload" under "3. Functional Requirements").
    return parent_type or "other"


def build_sections(blocks: list[Block]) -> list[ParsedSection]:
    sections: list[ParsedSection] = []
    stack: list[int] = []  # indices of open ancestors

    def current() -> ParsedSection:
        if not sections:
            sections.append(ParsedSection(title="Preamble", level=1, section_type="introduction"))
            stack.append(0)
        return sections[stack[-1]] if stack else sections[-1]

    for block in blocks:
        if block.kind == "heading":
            while stack and sections[stack[-1]].level >= block.level:
                stack.pop()
            parent_index = stack[-1] if stack else None
            parent_type = sections[parent_index].section_type if parent_index is not None else None
            section = ParsedSection(
                title=block.text[:500],
                level=block.level,
                number=block.number,
                page_start=block.page,
                page_end=block.page,
                parent_index=parent_index,
                section_type=classify_section(block.text, parent_type),
            )
            sections.append(section)
            stack.append(len(sections) - 1)
            continue

        sec = current()
        if block.kind == "image":
            if block.image or block.image_url:
                sec.images.append(
                    ParsedImage(
                        block.image or b"",
                        block.text,
                        offset=len(sec.content),
                        page=block.page,
                        url=block.image_url,
                    )
                )
            continue
        sec.content_parts.append(block.text)
        if block.kind == "table":
            sec.table_count += 1
        if block.page is not None:
            sec.page_start = sec.page_start or block.page
            sec.page_end = block.page

    # Drop empty leaf headings that carry nothing (e.g. TOC artefacts) but keep structural parents.
    has_child = {s.parent_index for s in sections if s.parent_index is not None}
    keep = [i for i, s in enumerate(sections) if s.content.strip() or s.images or i in has_child]
    remap = {old: new for new, old in enumerate(keep)}
    result = []
    for old in keep:
        s = sections[old]
        s.parent_index = remap.get(s.parent_index) if s.parent_index is not None else None
        result.append(s)
    return result or [ParsedSection(title="Document", level=1)]
