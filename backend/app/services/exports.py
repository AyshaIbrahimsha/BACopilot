"""Module 8 (RTM + Excel), Module 9 (Jira CSV) and Module 13 (Mermaid) - deterministic, no LLM."""

import csv
import io
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import AcceptanceCriterion, Document, Requirement, TestCase, UserStory
from app.services.test_cases import TESTABLE_STATUSES as TESTABLE_STORY_STATUSES

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
# A criterion with no test case on a draft story is expected (tests are generated after approval);
# only approved stories without tests are real coverage gaps.
STORY_NOT_APPROVED = "Story not approved"


def safe_cell(value: object) -> str:
    """Neutralise CSV/Excel formula injection (OWASP) - requirement text is user-controlled."""
    s = "" if value is None else str(value)
    return "'" + s if s.startswith(FORMULA_PREFIXES) else s


# ------------------------------------------------------------------ data loading


@dataclass
class ProjectGraph:
    requirements: dict[uuid.UUID, Requirement]
    stories: list[UserStory]
    documents: dict[uuid.UUID, Document]


async def load_graph(session: AsyncSession, project_id: uuid.UUID) -> ProjectGraph:
    reqs = await session.scalars(
        select(Requirement).where(Requirement.project_id == project_id).order_by(Requirement.req_key)
    )
    stories = await session.scalars(
        select(UserStory)
        .options(
            selectinload(UserStory.criteria),
            selectinload(UserStory.test_cases).selectinload(TestCase.criteria),
        )
        .where(UserStory.project_id == project_id, UserStory.status != "rejected")
        .order_by(UserStory.story_key)
    )
    docs = await session.scalars(select(Document).where(Document.project_id == project_id))
    return ProjectGraph({r.id: r for r in reqs}, list(stories), {d.id: d for d in docs})


# ------------------------------------------------------------------ RTM


@dataclass
class RtmRow:
    business_requirement: str
    functional_requirement: str
    requirement_type: str
    user_story: str
    acceptance_criterion: str
    ac_category: str
    test_case: str
    test_type: str
    status: str


def _coverage_status(tcs: list[TestCase]) -> str:
    if not tcs:
        return "Not covered"
    statuses = {t.status for t in tcs}
    if "failed" in statuses:
        return "Failed"
    if statuses == {"passed"}:
        return "Verified"
    if "blocked" in statuses:
        return "Blocked"
    return "Covered"


def build_rtm(graph: ProjectGraph) -> list[RtmRow]:
    rows: list[RtmRow] = []
    stories_by_req: dict[uuid.UUID, list[UserStory]] = {}
    for st in graph.stories:
        if st.requirement_id:
            stories_by_req.setdefault(st.requirement_id, []).append(st)

    def label(r: Requirement | None) -> str:
        return f"{r.req_key} {r.title}" if r else ""

    traceable = [
        r for r in graph.requirements.values() if r.req_type != "business" and r.status != "rejected"
    ]
    linked_brs = {r.parent_id for r in traceable if r.parent_id}
    for req in traceable:
        br = graph.requirements.get(req.parent_id) if req.parent_id else None
        stories = stories_by_req.get(req.id, [])
        if not stories:
            if req.req_type == "functional":
                rows.append(RtmRow(label(br), label(req), req.req_type, "", "", "", "", "", "No story"))
            continue
        for st in stories:
            tcs_by_ac: dict[uuid.UUID, list[TestCase]] = {}
            for tc in st.test_cases:
                for c in tc.criteria:
                    tcs_by_ac.setdefault(c.id, []).append(tc)
            criteria: list[AcceptanceCriterion | None] = list(st.criteria) or [None]
            for ac in criteria:
                tcs = tcs_by_ac.get(ac.id, []) if ac else []
                base = dict(
                    business_requirement=label(br),
                    functional_requirement=label(req),
                    requirement_type=req.req_type,
                    user_story=f"{st.story_key} {st.title}",
                    acceptance_criterion=ac.ac_key if ac else "",
                    ac_category=ac.category if ac else "",
                )
                if not tcs:
                    # Distinguish "needs tests" from "tests not due yet": draft stories never get test cases.
                    gap = "Not covered" if st.status in TESTABLE_STORY_STATUSES else STORY_NOT_APPROVED
                    rows.append(RtmRow(**base, test_case="", test_type="", status=gap))
                for tc in tcs:
                    rows.append(
                        RtmRow(
                            **base, test_case=tc.tc_key, test_type=tc.test_type, status=_coverage_status([tc])
                        )
                    )
    # Business requirements with nothing beneath them are gaps in their own right.
    for br in graph.requirements.values():
        if br.req_type == "business" and br.id not in linked_brs:
            rows.append(RtmRow(label(br), "", "business", "", "", "", "", "", "No functional requirement"))
    return rows


def rtm_summary(rows: list[RtmRow], graph: ProjectGraph) -> dict[str, int | float]:
    # AC keys (US-001.AC1) are unique per project, so they identify a criterion on their own.
    acs = {r.acceptance_criterion for r in rows if r.acceptance_criterion}
    covered = {r.acceptance_criterion for r in rows if r.acceptance_criterion and r.test_case}
    approved = {
        c.ac_key for st in graph.stories if st.status in TESTABLE_STORY_STATUSES for c in st.criteria
    } & acs
    return {
        "rows": len(rows),
        "acceptance_criteria": len(acs),
        "covered_criteria": len(covered),
        "coverage_pct": round(100 * len(covered) / len(acs), 1) if acs else 0.0,
        # Coverage that matters today: criteria on approved stories (drafts get tests after approval).
        "approved_criteria": len(approved),
        "approved_coverage_pct": round(100 * len(covered & approved) / len(approved), 1) if approved else 0.0,
        "criteria_awaiting_approval": sum(1 for r in rows if r.status == STORY_NOT_APPROVED),
        "requirements_without_story": sum(1 for r in rows if r.status == "No story"),
    }


RTM_HEADERS = [
    "Business Requirement",
    "Functional Requirement",
    "Type",
    "User Story",
    "Acceptance Criteria",
    "AC Category",
    "Test Case",
    "Test Type",
    "Status",
]
STATUS_FILL = {
    "Verified": "C6EFCE",
    "Covered": "DDEBF7",
    "Not covered": "FFEB9C",
    "Failed": "FFC7CE",
    "No story": "FFC7CE",
    "No functional requirement": "FFC7CE",
    "Blocked": "FCE4D6",
    "Story not approved": "E7E6E6",
}


def rtm_to_xlsx(rows: list[RtmRow], project_name: str, graph: ProjectGraph) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "RTM"
    ws.append(RTM_HEADERS)
    for row in rows:
        ws.append([safe_cell(v) for v in asdict(row).values()])
    header_fill = PatternFill("solid", fgColor="1F3864")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    widths = [40, 45, 14, 45, 18, 12, 12, 12, 16]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    for r in ws.iter_rows(min_row=2):
        for cell in r:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        status_cell = r[-1]
        if status_cell.value in STATUS_FILL:
            status_cell.fill = PatternFill("solid", fgColor=STATUS_FILL[str(status_cell.value)])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    summary = wb.create_sheet("Summary")
    summary.append(["Project", safe_cell(project_name)])
    for k, v in rtm_summary(rows, graph).items():
        summary.append([k.replace("_", " ").title(), v])
    summary.column_dimensions["A"].width = 32
    for cell in summary["A"]:
        cell.font = Font(bold=True)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ Test cases (CSV / Excel)

TEST_CASE_HEADERS = [
    "Test Case ID",
    "User Story",
    "User Story Title",
    "Story Status",
    "Requirement",
    "Test Type",
    "Scenario",
    "Precondition",
    "Steps",
    "Expected Result",
    "Priority",
    "Execution Status",
    "Acceptance Criteria Covered",
]
TEST_STATUS_LABEL = {"not_run": "Not run", "passed": "Passed", "failed": "Failed", "blocked": "Blocked"}
TEST_STATUS_FILL = {"Passed": "C6EFCE", "Failed": "FFC7CE", "Blocked": "FFEB9C"}


def test_case_rows(graph: ProjectGraph, test_type: str | None = None) -> list[list[str]]:
    rows: list[list[str]] = []
    for st in graph.stories:
        req = graph.requirements.get(st.requirement_id) if st.requirement_id else None
        for tc in sorted(st.test_cases, key=lambda t: t.tc_key):
            if test_type and tc.test_type != test_type:
                continue
            rows.append(
                [
                    tc.tc_key,
                    st.story_key,
                    st.title,
                    st.status,
                    f"{req.req_key} {req.title}" if req else "",
                    tc.test_type,
                    tc.scenario,
                    tc.precondition,
                    "\n".join(f"{i}. {step}" for i, step in enumerate(tc.steps, start=1)),
                    tc.expected_result,
                    tc.priority,
                    TEST_STATUS_LABEL.get(tc.status, tc.status),
                    ", ".join(sorted(c.ac_key for c in tc.criteria)),
                ]
            )
    rows.sort(key=lambda r: r[0])
    return rows


def test_cases_to_csv(rows: list[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(TEST_CASE_HEADERS)
    for row in rows:
        writer.writerow([safe_cell(v) for v in row])
    return out.getvalue()


def test_cases_to_xlsx(rows: list[list[str]], project_name: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Test Cases"
    ws.append(TEST_CASE_HEADERS)
    for row in rows:
        ws.append([safe_cell(v) for v in row])
    header_fill = PatternFill("solid", fgColor="1F3864")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    widths = [13, 11, 40, 13, 36, 13, 42, 36, 55, 45, 10, 15, 26]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    status_col = TEST_CASE_HEADERS.index("Execution Status")
    for r in ws.iter_rows(min_row=2):
        for cell in r:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        status = str(r[status_col].value)
        if status in TEST_STATUS_FILL:
            r[status_col].fill = PatternFill("solid", fgColor=TEST_STATUS_FILL[status])
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions

    summary = wb.create_sheet("Summary")
    summary.append(["Project", safe_cell(project_name)])
    summary.append(["Test cases", len(rows)])
    for label in ("functional", "integration", "negative", "regression", "uat"):
        summary.append([f"{label.title()} tests", sum(1 for r in rows if r[5] == label)])
    for label in ("Passed", "Failed", "Blocked", "Not run"):
        summary.append([label, sum(1 for r in rows if r[status_col] == label)])
    summary.column_dimensions["A"].width = 24
    for cell in summary["A"]:
        cell.font = Font(bold=True)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ Jira CSV

JIRA_PRIORITY = {"critical": "Highest", "high": "High", "medium": "Medium", "low": "Low"}
JIRA_HEADERS = ["Issue Type", "Summary", "Description", "Epic Name", "Epic Link", "Priority", "Labels"]
MAX_LABELS = 4
JIRA_SUMMARY_MAX = 250  # Jira limit is 255
JIRA_TEXT_MAX = 32_000  # Jira limit is 32,767 per text field
TC_STATUS_LABEL = {"not_run": "Not run", "passed": "Passed", "failed": "Failed", "blocked": "Blocked"}


@dataclass
class JiraOptions:
    include_test_cases: bool = True  # list the story's test cases in its description
    include_bugs: bool = True  # failed test cases -> Bug, linked to the story's epic
    project_label: str = "ba-copilot"


def _labels(*values: str) -> str:
    """Jira labels cannot contain spaces; several labels go in the one 'Labels' cell, space-separated."""
    return " ".join([v.replace(" ", "-").lower() for v in values if v][:MAX_LABELS])


def _jira_text(text: str) -> str:
    if len(text) <= JIRA_TEXT_MAX:
        return text
    return text[: JIRA_TEXT_MAX - 40].rstrip() + "\n\n(truncated - see BA Copilot)"


def jira_csv(
    graph: ProjectGraph, opts: JiraOptions, screens: Mapping[uuid.UUID, list[str]] | None = None
) -> str:
    """Jira CSV importer format with the standard fields only: Issue Type, Summary, Description, Epic Name,
    Epic Link, Priority, Labels. Epics carry 'Epic Name'; stories and bugs point at it through 'Epic Link'.
    Fields Jira has no standard column for (acceptance criteria, story points, DoD, test cases) are written
    into the description using Jira wiki markup. `screens` (story id -> file names in the export ZIP) adds a
    "Screens" section telling the analyst which files to attach."""
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(JIRA_HEADERS)
    reqs = graph.requirements

    def write(
        issue_type: str,
        summary: str,
        description: str,
        priority: str,
        labels: str,
        epic_name: str = "",
        epic_link: str = "",
    ) -> None:
        row = [
            issue_type,
            summary[:JIRA_SUMMARY_MAX],
            _jira_text(description),
            epic_name,
            epic_link,
            priority,
            labels,
        ]
        writer.writerow([safe_cell(v) for v in row])

    epic_names: dict[str, str] = {}

    def epic_for(story: UserStory) -> str:
        """Writes the story's epic the first time it is needed; returns the Epic Name stories link to."""
        req = reqs.get(story.requirement_id) if story.requirement_id else None
        br = reqs.get(req.parent_id) if req and req.parent_id else None
        if br:
            key, name, desc, prio = br.req_key, f"{br.req_key} {br.title}", br.description, br.priority
        else:
            doc = graph.documents.get(req.document_id) if req and req.document_id else None
            key = f"DOC-{doc.id}" if doc else "UNMAPPED"
            name = f"{doc.filename} - unmapped requirements" if doc else "Unmapped requirements"
            desc, prio = "Stories whose requirements are not linked to a business requirement.", "medium"
        if key not in epic_names:
            name = name[:JIRA_SUMMARY_MAX]
            epic_names[key] = name
            write(
                "Epic", name, desc, JIRA_PRIORITY[prio], _labels(opts.project_label, "epic"), epic_name=name
            )
        return epic_names[key]

    for st in graph.stories:
        epic_name = epic_for(st)
        req = reqs.get(st.requirement_id) if st.requirement_id else None

        ac_text = "\n\n".join(
            f"*{c.ac_key}* ({c.category})\nGiven {c.given}\nWhen {c.when}\nThen {c.then}" for c in st.criteria
        )
        dod = "\n".join(f"* {d}" for d in st.definition_of_done)
        trace = f"Requirement: {req.req_key} - {req.title}" if req else "Requirement: (none)"
        parts = [
            f"*As a* {st.persona},\n*I want* {st.goal.rstrip(' .')},\n*So that* {st.benefit.rstrip(' .')}.",
            st.description,
            f"*Story points:* {st.story_points}",
            f"h3. Acceptance criteria\n{ac_text or '(none)'}",
            f"h3. Business value\n{st.business_value}",
            f"h3. Definition of Done\n{dod}",
        ]
        if opts.include_test_cases and st.test_cases:
            tcs = "\n".join(
                f"* *{tc.tc_key}* ({tc.test_type}, {TC_STATUS_LABEL.get(tc.status, tc.status)}) {tc.scenario}"
                for tc in st.test_cases
            )
            parts.append(f"h3. Test cases\n{tcs}")
        if screens and screens.get(st.id):
            names = screens[st.id]
            listing = "\n".join(f"* {n}" for n in names)
            parts.append(
                f"h3. Screens\n{len(names)} screen{'' if len(names) == 1 else 's'} to attach from the export ZIP, "
                f"folder screens/{st.story_key}/:\n{listing}"
            )
        parts.append(f"h3. Traceability\n{trace} | Story: {st.story_key}")
        write(
            "Story",
            st.title,
            "\n\n".join(p for p in parts if p),
            JIRA_PRIORITY.get(st.priority, "Medium"),
            _labels(opts.project_label, st.story_key, req.req_type if req else ""),
            epic_link=epic_name,
        )

        if opts.include_bugs:
            for tc in st.test_cases:
                if tc.status != "failed":
                    continue
                steps = "\n".join(f"# {s}" for s in tc.steps)
                write(
                    "Bug",
                    f"[{tc.tc_key}] Failed: {tc.scenario}",
                    f"*Story:* {st.story_key} {st.title}\n*Scenario:* {tc.scenario}\n"
                    f"*Precondition:* {tc.precondition}\n\n*Steps:*\n{steps}\n\n*Expected:* {tc.expected_result}"
                    f"\n\nCovers: {', '.join(c.ac_key for c in tc.criteria)}",
                    JIRA_PRIORITY.get(tc.priority, "Medium"),
                    _labels(opts.project_label, "bug", st.story_key),
                    epic_link=epic_name,
                )
    return out.getvalue()


# ------------------------------------------------------------------ Mermaid

MAX_NODES = 300


def _m(text: str, limit: int = 60) -> str:
    text = text if len(text) <= limit else text[: limit - 1] + "…"
    return text.replace('"', "#quot;").replace("\n", " ").replace("[", "(").replace("]", ")")


def _node_id(key: str) -> str:
    return "n_" + "".join(ch if ch.isalnum() else "_" for ch in key)


def requirement_hierarchy(graph: ProjectGraph) -> str:
    lines = [
        "flowchart LR",
        # Avenza dark theme: orange business reqs, outlined functional reqs, green stories.
        "  classDef br fill:#ff7a1f,color:#ffffff,stroke:#ff7a1f",
        "  classDef fr fill:#1f1f23,color:#f2f2f4,stroke:#ff7a1f",
        "  classDef us fill:#12261b,color:#f2f2f4,stroke:#34d399",
    ]
    count = 0
    stories_by_req: dict[uuid.UUID, list[UserStory]] = {}
    for st in graph.stories:
        if st.requirement_id:
            stories_by_req.setdefault(st.requirement_id, []).append(st)
    for r in graph.requirements.values():
        if count > MAX_NODES:
            lines.append('  more["… truncated"]')
            break
        if r.req_type not in ("business", "functional"):
            continue
        cls = "br" if r.req_type == "business" else "fr"
        lines.append(f'  {_node_id(r.req_key)}["{r.req_key}<br/>{_m(r.title)}"]:::{cls}')
        count += 1
        if r.parent_id and r.parent_id in graph.requirements:
            lines.append(f"  {_node_id(graph.requirements[r.parent_id].req_key)} --> {_node_id(r.req_key)}")
        for st in stories_by_req.get(r.id, []):
            lines.append(f'  {_node_id(st.story_key)}["{st.story_key}<br/>{_m(st.title)}"]:::us')
            lines.append(f"  {_node_id(r.req_key)} --> {_node_id(st.story_key)}")
            count += 1
    return "\n".join(lines)


def traceability_graph(graph: ProjectGraph) -> str:
    lines = [
        "flowchart LR",
        "  classDef ok fill:#12261b,color:#f2f2f4,stroke:#34d399",
        "  classDef gap fill:#3b1219,color:#f2f2f4,stroke:#f43f5e",
    ]
    for st in graph.stories[: MAX_NODES // 3]:
        req = graph.requirements.get(st.requirement_id) if st.requirement_id else None
        sid = _node_id(st.story_key)
        lines.append(f'  {sid}["{st.story_key}<br/>{_m(st.title, 40)}"]')
        if req:
            lines.append(f'  {_node_id(req.req_key)}["{req.req_key}"] --> {sid}')
        covered = {c.id for tc in st.test_cases for c in tc.criteria}
        for ac in st.criteria:
            aid = _node_id(ac.ac_key)
            lines.append(
                f'  {aid}(["{ac.ac_key.split(".")[-1]} {ac.category}"]):::{"ok" if ac.id in covered else "gap"}'
            )
            lines.append(f"  {sid} --> {aid}")
        for tc in st.test_cases:
            tid = _node_id(tc.tc_key)
            lines.append(f'  {tid}[/"{tc.tc_key} {tc.test_type}"/]')
            for c in tc.criteria:
                lines.append(f"  {_node_id(c.ac_key)} --> {tid}")
    return "\n".join(lines)


def story_breakdown(graph: ProjectGraph) -> str:
    """Mindmap: requirement → stories → AC categories."""
    lines = ["mindmap", "  root((Backlog))"]
    by_req: dict[str, list[UserStory]] = {}
    for st in graph.stories:
        req = graph.requirements.get(st.requirement_id) if st.requirement_id else None
        by_req.setdefault(f"{req.req_key} {req.title}" if req else "Unlinked", []).append(st)
    for req_label, stories in list(by_req.items())[:60]:
        lines.append(f"    {_m(req_label, 50).replace('(', '').replace(')', '')}")
        for st in stories:
            lines.append(f"      {st.story_key} {_m(st.title, 40).replace('(', '').replace(')', '')}")
            cats: dict[str, int] = {}
            for c in st.criteria:
                cats[c.category] = cats.get(c.category, 0) + 1
            for cat, n in cats.items():
                lines.append(f"        {cat} x{n}")
    return "\n".join(lines)
