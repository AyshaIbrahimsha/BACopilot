"""End-to-end: project → upload → parse+extract → stories → test cases → gaps → review → RTM → Jira CSV."""

import csv
import io
from pathlib import Path

import httpx
import pytest
from openpyxl import load_workbook

from tests.conftest import FakeProvider

API = "/api/v1"
SAMPLE = Path(__file__).parent / "fixtures" / "sample_brd.txt"


async def _job_ok(client: httpx.AsyncClient, pid: str, job_id: str) -> dict:
    job = (await client.get(f"{API}/projects/{pid}/jobs/{job_id}")).json()
    assert job["status"] == "succeeded", job
    return job["result"]


async def test_full_pipeline(client: httpx.AsyncClient, fake_llm: FakeProvider) -> None:
    r = await client.post(
        f"{API}/projects", json={"key": "TFIN", "name": "Trade Finance Portal", "domain": "trade_finance"}
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    # --- Module 1: upload + parse + extract (single chained job)
    with SAMPLE.open("rb") as fh:
        r = await client.post(
            f"{API}/projects/{pid}/documents",
            files={"file": ("sample_brd.txt", fh, "text/plain")},
            data={"doc_type": "brd"},
        )
    assert r.status_code == 202, r.text
    doc_id, job_id = r.json()["document"]["id"], r.json()["job_id"]
    result = await _job_ok(client, pid, job_id)
    assert result["parse"]["sections"] >= 8
    assert result["parse"]["tables"] == 1
    assert result["gaps"]["gaps"] == 1  # gap analysis runs automatically after extraction
    assert len((await client.get(f"{API}/projects/{pid}/gaps")).json()) == 1

    sections = (await client.get(f"{API}/projects/{pid}/documents/{doc_id}/sections")).json()
    by_title = {s["title"]: s for s in sections}
    assert by_title["Functional Requirements"]["section_type"] == "functional_requirements"
    assert by_title["Invoice Upload"]["section_type"] == "functional_requirements"  # inherited from parent
    assert by_title["Invoice Upload"]["parent_id"] == by_title["Functional Requirements"]["id"]
    assert by_title["Non Functional Requirements"]["section_type"] == "non_functional_requirements"
    assert "| Invoice Number |" in by_title["Invoice Upload"]["content"]

    # Duplicate upload is rejected
    with SAMPLE.open("rb") as fh:
        r = await client.post(
            f"{API}/projects/{pid}/documents", files={"file": ("again.txt", fh, "text/plain")}
        )
    assert r.status_code == 409

    # --- Module 2: requirements (deduplicated, keyed, linked)
    reqs = (await client.get(f"{API}/projects/{pid}/requirements")).json()
    keys = {r["req_key"] for r in reqs}
    assert {"BR-001", "FR-001", "FR-002", "RUL-001"} <= keys
    assert len([r for r in reqs if r["req_type"] == "functional"]) == 2
    br = next(r for r in reqs if r["req_key"] == "BR-001")
    assert all(r["parent_id"] == br["id"] for r in reqs if r["req_type"] == "functional")

    # --- Modules 3+4: stories only from APPROVED requirements
    r = await client.post(f"{API}/projects/{pid}/stories/generate", json={})
    res = await _job_ok(client, pid, r.json()["job_id"])
    assert res["stories"] == 0 and res["skipped_not_approved"] == 2  # both functional reqs still draft
    fr_ids = [x["id"] for x in reqs if x["req_type"] == "functional"]
    # Explicitly naming a draft requirement does not bypass the rule
    r = await client.post(f"{API}/projects/{pid}/stories/generate", json={"requirement_ids": fr_ids[:1]})
    assert (await _job_ok(client, pid, r.json()["job_id"]))["stories"] == 0

    for rid in fr_ids:
        await client.patch(f"{API}/projects/{pid}/requirements/{rid}", json={"status": "approved"})
    r = await client.post(f"{API}/projects/{pid}/stories/generate", json={})
    res = await _job_ok(client, pid, r.json()["job_id"])
    assert res["stories"] == 2 and res["acceptance_criteria"]["boundary"] == 2
    assert res["skipped_not_approved"] == 0
    stories = (await client.get(f"{API}/projects/{pid}/stories")).json()
    assert stories[0]["story_points"] == 3  # 4 snapped to Fibonacci
    assert stories[0]["narrative"].startswith("As a Corporate Banking Maker")
    assert [c["ac_key"] for c in stories[0]["criteria"]][0] == "US-001.AC1"
    assert all(s["created_at"] for s in stories)  # used by the UI to list newest stories first

    # Idempotent: second run skips requirements that already have stories
    r = await client.post(f"{API}/projects/{pid}/stories/generate", json={})
    assert (await _job_ok(client, pid, r.json()["job_id"]))["stories"] == 0

    # --- Module 5: test cases only for APPROVED stories
    r = await client.post(f"{API}/projects/{pid}/test-cases/generate", json={})
    res = await _job_ok(client, pid, r.json()["job_id"])
    assert res["test_cases"] == 0 and res["skipped_not_approved"] == 2  # both still draft

    await client.patch(f"{API}/projects/{pid}/stories/{stories[0]['id']}", json={"status": "approved"})
    r = await client.post(f"{API}/projects/{pid}/test-cases/generate", json={})
    res = await _job_ok(client, pid, r.json()["job_id"])
    assert res["stories"] == 1 and res["test_cases"] == 3 and res["skipped_not_approved"] == 1
    # Explicitly naming a draft story still does not generate tests for it
    r = await client.post(f"{API}/projects/{pid}/test-cases/generate", json={"story_ids": [stories[1]["id"]]})
    assert (await _job_ok(client, pid, r.json()["job_id"]))["test_cases"] == 0

    await client.patch(f"{API}/projects/{pid}/stories/{stories[1]['id']}", json={"status": "approved"})
    r = await client.post(f"{API}/projects/{pid}/test-cases/generate", json={})
    res = await _job_ok(client, pid, r.json()["job_id"])
    assert res["test_cases"] == 3 and len(res["uncovered_criteria"]) == 1  # US-001 already had tests
    tcs = (await client.get(f"{API}/projects/{pid}/test-cases")).json()
    assert tcs[0]["criteria_keys"] == ["US-001.AC1"]
    r = await client.patch(f"{API}/projects/{pid}/test-cases/{tcs[1]['id']}", json={"status": "failed"})
    assert r.status_code == 200

    # --- Module 6: gaps (unknown requirement keys are dropped)
    r = await client.post(f"{API}/projects/{pid}/documents/{doc_id}/gaps")
    await _job_ok(client, pid, r.json()["job_id"])
    gaps = (await client.get(f"{API}/projects/{pid}/gaps")).json()
    assert gaps[0]["related_requirement_keys"] == ["FR-001"]

    # --- Module 12: review score computed deterministically
    r = await client.post(f"{API}/projects/{pid}/stories/review", json={})
    res = await _job_ok(client, pid, r.json()["job_id"])
    assert res["reviewed"] == 2 and res["average_score"] == 76  # US-002 duplicates US-001: 81 and 71

    # Review assistant: readiness, findings, clarification questions, recommendations
    rv = (await client.get(f"{API}/projects/{pid}/stories/{stories[0]['id']}/reviews")).json()[0]
    assert rv["assistant"] is True and rv["readiness"]["status"] == "needs_clarification"
    assert rv["readiness"]["reasons"] == ["Upload failure not handled"]
    top = rv["findings"][0]
    assert top["type"] == "missing_exception_handling" and top["confidence"] == 100
    assert top["related_keys"] == ["FR-001"] and top["source"] == "ai"
    assert [q["category"] for q in rv["clarification_questions"]] == ["error_handling"]
    assert rv["suggestions"] == ["Small 7/10: Split bulk upload into its own story"]
    assert rv["issues"] == ["Upload failure not handled", "Persona could be more specific"]
    rv2 = (await client.get(f"{API}/projects/{pid}/stories/{stories[1]['id']}/reviews")).json()[0]
    assert rv2["duplicate_of"] == "US-001" and "Possible duplicate of US-001" in rv2["readiness"]["reasons"]

    # --- Module 8: RTM json + Excel
    rtm = (await client.get(f"{API}/projects/{pid}/rtm")).json()
    assert rtm["summary"]["acceptance_criteria"] == 8 and rtm["summary"]["covered_criteria"] == 6
    assert any(row["status"] == "Failed" for row in rtm["rows"])
    assert (
        rtm["summary"]["approved_coverage_pct"] == 75.0 and rtm["summary"]["criteria_awaiting_approval"] == 0
    )
    assert sum(1 for row in rtm["rows"] if row["status"] == "Not covered") == 2

    # A draft story's untested criteria read "Story not approved", not "Not covered"
    await client.patch(f"{API}/projects/{pid}/stories/{stories[1]['id']}", json={"status": "draft"})
    rtm = (await client.get(f"{API}/projects/{pid}/rtm")).json()
    statuses = [row["status"] for row in rtm["rows"]]
    assert statuses.count("Story not approved") == 1 and statuses.count("Not covered") == 1
    assert rtm["summary"]["criteria_awaiting_approval"] == 1 and rtm["summary"]["approved_criteria"] == 4
    await client.patch(f"{API}/projects/{pid}/stories/{stories[1]['id']}", json={"status": "approved"})
    r = await client.get(f"{API}/projects/{pid}/rtm/export")
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["RTM", "Summary"]
    assert wb["RTM"]["A1"].value == "Business Requirement"

    # --- Test case export (CSV + Excel) with user story id and title, filterable by type
    r = await client.get(f"{API}/projects/{pid}/test-cases/export", params={"format": "csv"})
    assert r.status_code == 200 and 'filename="TFIN-test-cases.csv"' in r.headers["content-disposition"]
    tc_rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert len(tc_rows) == 6
    assert tc_rows[0]["Test Case ID"] == "TC-001" and tc_rows[0]["User Story"] == "US-001"
    assert tc_rows[0]["User Story Title"] == "Upload invoices" and tc_rows[0]["Steps"].startswith("1. ")
    assert tc_rows[1]["Execution Status"] == "Failed"
    r = await client.get(
        f"{API}/projects/{pid}/test-cases/export", params={"format": "xlsx", "test_type": "negative"}
    )
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Test Cases", "Summary"] and wb["Test Cases"]["C1"].value == "User Story Title"
    assert wb["Test Cases"].max_row - 1 == sum(1 for t in tc_rows if t["Test Type"] == "negative")

    # --- Module 9: Jira CSV with the standard Jira fields only
    r = await client.get(f"{API}/projects/{pid}/jira/export")
    reader = csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")))
    rows = list(reader)
    assert reader.fieldnames == [
        "Issue Type",
        "Summary",
        "Description",
        "Epic Name",
        "Epic Link",
        "Priority",
        "Labels",
    ]
    types = [row["Issue Type"] for row in rows]
    assert types == [
        "Epic",
        "Story",
        "Bug",
        "Story",
    ]  # epic first, so stories can link to it; bug after its story
    epic, story, bug = rows[0], rows[1], rows[2]
    assert epic["Epic Name"] == "BR-001 " + br["title"] and epic["Epic Link"] == ""
    assert story["Epic Link"] == epic["Epic Name"] == bug["Epic Link"] and story["Epic Name"] == ""
    assert "Given" in story["Description"] and "*Story points:* 3" in story["Description"]
    assert "h3. Test cases\n* *TC-001*" in story["Description"]
    assert story["Labels"] == "bac-tfin us-001 functional" and story["Priority"] in {
        "Highest",
        "High",
        "Medium",
        "Low",
    }
    r = await client.get(
        f"{API}/projects/{pid}/jira/export", params={"include_test_cases": False, "include_bugs": False}
    )
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert [row["Issue Type"] for row in rows] == ["Epic", "Story", "Story"]
    assert "h3. Test cases" not in rows[1]["Description"]

    # --- Module 13: diagrams
    d = (await client.get(f"{API}/projects/{pid}/diagrams/requirement-hierarchy")).json()
    assert d["mermaid"].startswith("flowchart LR") and "n_BR_001 --> n_FR_001" in d["mermaid"]

    stats = (await client.get(f"{API}/projects/{pid}/stats")).json()
    assert stats["stories"] == 2 and stats["test_cases"] == 6 and stats["open_gaps"] == 1
    assert "ExtractionResult" in fake_llm.calls and "LinkingResult" in fake_llm.calls


async def test_gap_analysis_failure_does_not_fail_the_upload(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routes import documents

    async def broken(ctx, *, document_id):  # type: ignore[no-untyped-def]
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(documents, "analyze_gaps", broken)
    pid = (await client.post(f"{API}/projects", json={"key": "GAPF", "name": "Gap failure"})).json()["id"]
    with SAMPLE.open("rb") as fh:
        r = await client.post(
            f"{API}/projects/{pid}/documents", files={"file": ("brd.txt", fh, "text/plain")}
        )
    result = await _job_ok(client, pid, r.json()["job_id"])  # the job still succeeds
    assert result["extraction"]["requirements"] > 0 and "model unavailable" in result["gaps"]["error"]
    assert "gap analysis failed" in result["message"]


async def test_rejects_spoofed_extension(client: httpx.AsyncClient) -> None:
    r = await client.post(f"{API}/projects", json={"key": "SPOOF", "name": "Spoof test"})
    pid = r.json()["id"]
    r = await client.post(
        f"{API}/projects/{pid}/documents",
        files={"file": ("evil.pdf", b"MZ\x90\x00 not a pdf", "application/pdf")},
    )
    assert r.status_code == 415


async def test_project_key_rule(client: httpx.AsyncClient) -> None:
    """Key: 2-8 letters and/or digits; lower-case input is accepted and stored upper-case."""
    for key, expected in (("onb01", "ONB01"), (" 2025 ", "2025"), ("AB", "AB"), ("CUST2025", "CUST2025")):
        r = await client.post(f"{API}/projects", json={"key": key, "name": f"Key test {key}"})
        assert r.status_code == 201, (key, r.text)
        assert r.json()["key"] == expected
    for bad in ("A", "TOOLONGKEY", "ON-B", "ON B", "ÖNB", ""):
        r = await client.post(f"{API}/projects", json={"key": bad, "name": "Invalid key"})
        assert r.status_code == 422, bad
    r = await client.post(f"{API}/projects", json={"key": "onb01", "name": "Duplicate"})
    assert r.status_code == 409


async def test_unknown_project_is_404(client: httpx.AsyncClient) -> None:
    r = await client.get(f"{API}/projects/00000000-0000-0000-0000-00000000dead/requirements")
    assert r.status_code == 404
