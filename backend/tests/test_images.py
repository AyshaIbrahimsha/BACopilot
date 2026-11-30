"""Embedded screens: extraction from DOCX, storage, story -> screens by scenario, serving, backfill, deletion."""

import io
import uuid
from pathlib import Path

import docx
import httpx
from docx.shared import Inches
from PIL import Image
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import Document, DocumentImage, DocumentSection, Requirement
from app.db.session import get_session_factory
from app.services.images import normalise, split_by_scenario

API = "/api/v1"


def _png(color: str, size: tuple[int, int] = (200, 400)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


SCREEN_A, SCREEN_B, SCREEN_C = _png("navy"), _png("orange"), _png("green")


def _fsd() -> bytes:
    """An FSD shaped like the KBZ ones: a story section with scenarios, each followed by its screens."""
    d = docx.Document()
    d.add_heading("Functional Requirements", level=1)
    d.add_heading("3.1 Splash screen", level=2)
    d.add_paragraph(
        "User Story: once the user taps the app icon the splash screen appears with bank branding."
    )
    d.add_paragraph("Scenario 1: <Launch>")
    d.add_paragraph("The app opens and shows the branded splash screen for two seconds.")
    d.add_picture(io.BytesIO(SCREEN_A), width=Inches(1.5))
    d.add_picture(io.BytesIO(_png("red", (20, 20))))  # an icon: too small to be a screen
    d.add_paragraph("Scenario 2: <Initialisation fails>")
    d.add_paragraph("If initialisation fails the app shows a retry message instead of the home screen.")
    d.add_picture(io.BytesIO(SCREEN_B), width=Inches(1.5))
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).paragraphs[0].add_run().add_picture(io.BytesIO(SCREEN_C), width=Inches(1))
    table.cell(0, 1).text = "Retry dialog"
    d.add_heading("3.2 Login", level=2)
    d.add_paragraph("The user signs in with username and password after the splash screen.")
    d.add_picture(io.BytesIO(SCREEN_A), width=Inches(1.5))  # the same picture reused: stored once
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_normalise_filters_and_converts() -> None:
    assert normalise(_png("red", (20, 20))) is None  # icon
    assert normalise(b"not an image") is None
    bmp = io.BytesIO()
    Image.new("RGB", (120, 90), "blue").save(bmp, format="BMP")
    img = normalise(bmp.getvalue())
    assert img is not None and img.content_type == "image/png" and (img.width, img.height) == (120, 90)
    png = normalise(SCREEN_A)
    assert png is not None and png.data == SCREEN_A  # browser formats are kept byte-for-byte


def test_split_without_scenarios_keeps_all_screens() -> None:
    imgs = [DocumentImage(offset=10), DocumentImage(offset=90)]
    assert split_by_scenario(imgs, "plain text without markers " * 5, 5) == (imgs, [])
    assert split_by_scenario(imgs, "Scenario 1: x\nScenario 2: y", None) == (imgs, [])


async def _wait_job(client: httpx.AsyncClient, pid: str, job_id: str) -> dict:
    job = (await client.get(f"{API}/projects/{pid}/jobs/{job_id}")).json()
    assert job["status"] == "succeeded", job
    return job["result"]


async def test_story_shows_screens_of_its_scenario(client: httpx.AsyncClient) -> None:
    pid = (await client.post(f"{API}/projects", json={"key": "SCR1", "name": "Screens"})).json()["id"]
    r = await client.post(
        f"{API}/projects/{pid}/documents",
        files={
            "file": (
                "fsd.docx",
                _fsd(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert r.status_code == 202, r.text
    doc_id = r.json()["document"]["id"]
    result = await _wait_job(client, pid, r.json()["job_id"])
    assert result["parse"]["images"] == 4  # A, B, C, A again; the icon is skipped
    doc = next(d for d in (await client.get(f"{API}/projects/{pid}/documents")).json() if d["id"] == doc_id)
    assert doc["image_count"] == 4
    folder = Path(get_settings().local_storage_path) / pid / doc_id / "images"
    assert len(list(folder.iterdir())) == 3  # distinct pictures stored once

    # Point a functional requirement at scenario 2 of the splash section (the fake LLM extracts generic text)
    async with get_session_factory()() as s:
        splash = await s.scalar(select(DocumentSection).where(DocumentSection.title == "Splash screen"))
        assert splash is not None
        req = await s.scalar(
            select(Requirement).where(
                Requirement.project_id == uuid.UUID(pid), Requirement.req_type == "functional"
            )
        )
        assert req is not None
        req.section_id, req.status = splash.id, "approved"
        req.source_quote = "If initialisation fails the app shows a retry message"
        req_id = req.id
        await s.commit()
    r = await client.post(f"{API}/projects/{pid}/stories/generate", json={"requirement_ids": [str(req_id)]})
    await _wait_job(client, pid, r.json()["job_id"])
    story = (await client.get(f"{API}/projects/{pid}/stories")).json()[0]

    screens = (await client.get(f"{API}/projects/{pid}/stories/{story['id']}/screens")).json()
    assert screens["section_title"] == "Splash screen" and screens["document_name"] == "fsd.docx"
    assert screens["pending"] is False
    assert [(x["width"], x["height"]) for x in screens["primary"]] == [(200, 400), (200, 400)]  # B and C
    assert len(screens["other"]) == 1  # A, from scenario 1

    first = await client.get(f"{API}/projects/{pid}/images/{screens['primary'][0]['id']}")
    assert (
        first.status_code == 200
        and first.headers["content-type"] == "image/png"
        and first.content == SCREEN_B
    )
    assert (await client.get(f"{API}/projects/{pid}/images/{screens['other'][0]['id']}")).content == SCREEN_A

    # Images are scoped to their project
    other = (await client.post(f"{API}/projects", json={"key": "SCR2", "name": "Other"})).json()["id"]
    assert (
        await client.get(f"{API}/projects/{other}/images/{screens['primary'][0]['id']}")
    ).status_code == 404

    # Backfill for documents parsed before screens existed: sections (and requirement links) are kept
    async with get_session_factory()() as s:
        before = sorted(
            str(x)
            for x in await s.scalars(
                select(DocumentSection.id).where(DocumentSection.document_id == uuid.UUID(doc_id))
            )
        )
        await s.execute(
            DocumentImage.__table__.delete().where(DocumentImage.document_id == uuid.UUID(doc_id))
        )
        d = await s.get(Document, uuid.UUID(doc_id))
        assert d is not None
        d.image_count = None
        await s.commit()
    assert (await client.get(f"{API}/projects/{pid}/stories/{story['id']}/screens")).json()["pending"] is True
    r = await client.post(f"{API}/projects/{pid}/documents/{doc_id}/images")
    assert (await _wait_job(client, pid, r.json()["job_id"]))["images"] == 4
    async with get_session_factory()() as s:
        after = sorted(
            str(x)
            for x in await s.scalars(
                select(DocumentSection.id).where(DocumentSection.document_id == uuid.UUID(doc_id))
            )
        )
    assert after == before
    screens = (await client.get(f"{API}/projects/{pid}/stories/{story['id']}/screens")).json()
    assert len(screens["primary"]) == 2 and len(screens["other"]) == 1

    # Deleting the document removes its images and their files
    assert (await client.delete(f"{API}/projects/{pid}/documents/{doc_id}")).status_code == 204
    async with get_session_factory()() as s:
        left = await s.scalar(
            select(func.count())
            .select_from(DocumentImage)
            .where(DocumentImage.document_id == uuid.UUID(doc_id))
        )
    assert left == 0 and not folder.exists()
