"""Jira import bundle: CSV + each story's screens + README, as one ZIP."""

import csv
import io
import uuid
import zipfile

import httpx
from sqlalchemy import select

from app.db.models import DocumentSection, Requirement
from app.db.session import get_session_factory
from tests.test_images import SCREEN_B, SCREEN_C, _fsd, _wait_job

API = "/api/v1"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def test_bundle_has_csv_screens_per_story_and_readme(client: httpx.AsyncClient) -> None:
    pid = (await client.post(f"{API}/projects", json={"key": "JIRAZ", "name": "Jira bundle"})).json()["id"]
    r = await client.post(f"{API}/projects/{pid}/documents", files={"file": ("fsd.docx", _fsd(), DOCX)})
    await _wait_job(client, pid, r.json()["job_id"])

    # One requirement points at scenario 2 of the splash section (screens B and C); the fake LLM's text is generic.
    async with get_session_factory()() as s:
        splash = await s.scalar(select(DocumentSection).where(DocumentSection.title == "Splash screen"))
        reqs = list(
            await s.scalars(
                select(Requirement)
                .where(Requirement.project_id == uuid.UUID(pid), Requirement.req_type == "functional")
                .order_by(Requirement.req_key)
            )
        )
        assert splash is not None and len(reqs) == 2
        reqs[0].section_id, reqs[0].status = splash.id, "approved"
        reqs[0].source_quote = "If initialisation fails the app shows a retry message"
        # A story without screens: its requirement points at the heading section, which has no pictures.
        heading = await s.scalar(
            select(DocumentSection).where(DocumentSection.title == "Functional Requirements")
        )
        assert heading is not None
        reqs[1].section_id, reqs[1].status = heading.id, "approved"
        await s.commit()
    r = await client.post(f"{API}/projects/{pid}/stories/generate", json={})
    await _wait_job(client, pid, r.json()["job_id"])
    stories = {s["story_key"]: s for s in (await client.get(f"{API}/projects/{pid}/stories")).json()}
    with_screens = next(k for k, s in stories.items() if s["requirement_id"] == str(reqs[0].id))

    r = await client.get(f"{API}/projects/{pid}/jira/export-bundle")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert 'filename="JIRAZ-jira-import-with-screens.zip"' in r.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(zf.namelist()) == sorted(
        [
            "JIRAZ-jira-import.csv",
            "README.txt",
            f"screens/{with_screens}/01-screen.png",
            f"screens/{with_screens}/02-screen.png",
        ]
    )
    assert zf.read(f"screens/{with_screens}/01-screen.png") == SCREEN_B  # the story's own scenario, in order
    assert zf.read(f"screens/{with_screens}/02-screen.png") == SCREEN_C

    rows = list(csv.DictReader(io.StringIO(zf.read("JIRAZ-jira-import.csv").decode("utf-8-sig"))))
    by_label = {row["Labels"].split()[1]: row for row in rows if row["Issue Type"] == "Story"}
    described = by_label[with_screens.lower()]["Description"]
    assert (
        f"h3. Screens\n2 screens to attach from the export ZIP, folder screens/{with_screens}/:" in described
    )
    assert "* 01-screen.png\n* 02-screen.png" in described
    other = next(row for label, row in by_label.items() if label != with_screens.lower())
    assert "h3. Screens" not in other["Description"]

    readme = zf.read("README.txt").decode()
    assert "HOW TO IMPORT" in readme and f"{with_screens}" in readme and "2 screens" in readme
    assert "client-confidential" in readme

    # The plain CSV export is unchanged: no screens section without the ZIP
    plain = (await client.get(f"{API}/projects/{pid}/jira/export")).content.decode("utf-8-sig")
    assert "h3. Screens" not in plain


async def test_bundle_without_screens_still_has_csv_and_readme(client: httpx.AsyncClient) -> None:
    pid = (await client.post(f"{API}/projects", json={"key": "JIRAE", "name": "Empty bundle"})).json()["id"]
    zf = zipfile.ZipFile(io.BytesIO((await client.get(f"{API}/projects/{pid}/jira/export-bundle")).content))
    assert sorted(zf.namelist()) == ["JIRAE-jira-import.csv", "README.txt"]
    assert "(none - no story in this project has screens)" in zf.read("README.txt").decode()
