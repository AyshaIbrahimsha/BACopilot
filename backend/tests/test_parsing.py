import io

import pytest

from app.services.parsing import UnsupportedDocumentError, parse_document
from app.services.parsing.model import looks_like_title, split_heading_number, to_markdown_table
from app.services.parsing.sections import classify_section


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3.2.1 Invoice Upload", ("3.2.1", "Invoice Upload")),
        ("4. Non Functional Requirements", ("4", "Non Functional Requirements")),
        ("FR-001 Upload invoices", (None, "FR-001 Upload invoices")),
        ("Introduction", (None, "Introduction")),
    ],
)
def test_split_heading_number(text: str, expected: tuple[str | None, str]) -> None:
    assert split_heading_number(text) == expected


def test_title_heuristic_rejects_list_items() -> None:
    assert looks_like_title("Letter of Credit Issuance")
    assert not looks_like_title("Customer submits the financing request")


@pytest.mark.parametrize(
    ("title", "parent", "expected"),
    [
        ("Non-Functional Requirements", None, "non_functional_requirements"),
        ("Functional Requirements", None, "functional_requirements"),
        ("Business Rules", None, "business_rules"),
        ("UCP 600 Compliance", None, "regulatory"),
        ("Performance Guarantee Issuance", "functional_requirements", "functional_requirements"),
        ("Assumptions", None, "assumptions"),
        ("Glossary of Terms", None, "glossary"),
    ],
)
def test_classify_section(title: str, parent: str | None, expected: str) -> None:
    assert classify_section(title, parent) == expected


def test_markdown_table_escapes_pipes_and_pads() -> None:
    md = to_markdown_table([["Field", "Rule"], ["Amount", "a|b"], ["Currency"]])
    assert md.splitlines()[2] == "| Amount | a\\|b |"
    assert md.splitlines()[3] == "| Currency |  |"


async def test_docx_preserves_headings_and_tables() -> None:
    import docx

    d = docx.Document()
    d.add_heading("Functional Requirements", level=1)
    d.add_heading("Letter of Credit Issuance", level=2)
    d.add_paragraph("The system shall allow issuance of import LCs under UCP 600.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Field", "Format"
    t.cell(1, 0).text, t.cell(1, 1).text = "LC Amount", "Decimal(18,2)"
    buf = io.BytesIO()
    d.save(buf)

    parsed = await parse_document(buf.getvalue(), "brd.docx")
    sub = next(s for s in parsed.sections if s.title == "Letter of Credit Issuance")
    assert sub.level == 2 and sub.section_type == "functional_requirements"
    assert sub.table_count == 1 and "| LC Amount | Decimal(18,2) |" in sub.content


async def test_xlsx_sheet_becomes_section_with_table() -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Requirements"
    ws.append(["ID", "Requirement", "Priority"])
    ws.append(["FR-1", "Upload invoice", "High"])
    buf = io.BytesIO()
    wb.save(buf)
    parsed = await parse_document(buf.getvalue(), "reqs.xlsx")
    assert parsed.sections[0].title == "Requirements"
    assert "| FR-1 | Upload invoice | High |" in parsed.sections[0].content


async def test_pptx_slides_become_sections() -> None:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Payments Scope"
    slide.placeholders[1].text_frame.text = "Support ISO 20022 pacs.008"
    buf = io.BytesIO()
    prs.save(buf)
    parsed = await parse_document(buf.getvalue(), "deck.pptx")
    assert parsed.sections[0].title == "Payments Scope"
    assert "pacs.008" in parsed.sections[0].content


async def test_pdf_text_and_pages() -> None:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "1. Scope", fontsize=18)
    page.insert_text((72, 110), "Bank guarantees are issued under URDG 758.", fontsize=10)
    page.insert_text((72, 130), "The guarantee amount must not exceed the approved limit.", fontsize=10)
    data = doc.tobytes()
    parsed = await parse_document(data, "brd.pdf")
    assert parsed.page_count == 1
    scope = next(s for s in parsed.sections if s.title == "Scope")
    assert scope.section_type == "scope" and "URDG 758" in scope.content


async def test_rejects_unknown_extension() -> None:
    with pytest.raises(UnsupportedDocumentError):
        await parse_document(b"#!/bin/sh", "run.sh")
