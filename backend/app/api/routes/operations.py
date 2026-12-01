"""Jobs, RTM, Jira export and diagrams."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from app.api.deps import DbSession, ProjectReader
from app.api.dispatch import audit
from app.api.schemas import DiagramOut, JobOut, RtmOut, RtmRowOut
from app.db.models import Job
from app.services import exports, jira_bundle

router = APIRouter(prefix="/projects/{project_id}", tags=["operations"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(
    ctx: ProjectReader, session: DbSession, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[Job]:
    return list(
        await session.scalars(
            select(Job).where(Job.project_id == ctx.project.id).order_by(Job.created_at.desc()).limit(limit)
        )
    )


@router.get("/jobs/{job_id}", response_model=JobOut)
async def get_job(job_id: uuid.UUID, ctx: ProjectReader, session: DbSession) -> Job:
    job = await session.get(Job, job_id)
    if job is None or job.project_id != ctx.project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job


@router.get("/rtm", response_model=RtmOut)
async def rtm(ctx: ProjectReader, session: DbSession) -> RtmOut:
    graph = await exports.load_graph(session, ctx.project.id)
    rows = exports.build_rtm(graph)
    return RtmOut(summary=exports.rtm_summary(rows, graph), rows=[RtmRowOut(**r.__dict__) for r in rows])


@router.get("/rtm/export", response_class=Response)
async def rtm_export(ctx: ProjectReader, session: DbSession) -> Response:
    graph = await exports.load_graph(session, ctx.project.id)
    rows = exports.build_rtm(graph)
    data = exports.rtm_to_xlsx(rows, ctx.project.name, graph)
    await audit(session, ctx, "export.rtm", "project", ctx.project.id, {"rows": len(rows)})
    await session.commit()
    return Response(
        data,
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{ctx.project.key}-RTM.xlsx"'},
    )


@router.get("/jira/export", response_class=Response)
async def jira_export(
    ctx: ProjectReader,
    session: DbSession,
    include_test_cases: bool = True,
    include_bugs: bool = True,
) -> Response:
    graph = await exports.load_graph(session, ctx.project.id)
    opts = exports.JiraOptions(
        include_test_cases=include_test_cases,
        include_bugs=include_bugs,
        project_label=f"bac-{ctx.project.key.lower()}",
    )
    data = exports.jira_csv(graph, opts)
    await audit(session, ctx, "export.jira", "project", ctx.project.id, {"stories": len(graph.stories)})
    await session.commit()
    return Response(
        data.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{ctx.project.key}-jira-import.csv"'},
    )


@router.get("/jira/export-bundle", response_class=Response)
async def jira_export_bundle(
    ctx: ProjectReader,
    session: DbSession,
    include_test_cases: bool = True,
    include_bugs: bool = True,
) -> Response:
    """ZIP: the Jira CSV, each story's screens in screens/<story key>/, and a README with import steps."""
    graph = await exports.load_graph(session, ctx.project.id)
    opts = exports.JiraOptions(
        include_test_cases=include_test_cases,
        include_bugs=include_bugs,
        project_label=f"bac-{ctx.project.key.lower()}",
    )
    data, summary = await jira_bundle.build_bundle(session, ctx.project, graph, opts)
    await audit(session, ctx, "export.jira_bundle", "project", ctx.project.id, summary)
    await session.commit()
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{ctx.project.key}-jira-import-with-screens.zip"'
        },
    )


TestType = Literal["functional", "integration", "negative", "regression", "uat"]


@router.get("/test-cases/export", response_class=Response)
async def test_cases_export(
    ctx: ProjectReader,
    session: DbSession,
    format: Literal["csv", "xlsx"] = "xlsx",  # noqa: A002 - public query parameter name
    test_type: TestType | None = None,
) -> Response:
    """Download test cases (optionally one type) with their user story id and title."""
    rows = exports.test_case_rows(await exports.load_graph(session, ctx.project.id), test_type)
    suffix = f"-{test_type}" if test_type else ""
    await audit(
        session, ctx, "export.test_cases", "project", ctx.project.id, {"rows": len(rows), "format": format}
    )
    await session.commit()
    if format == "csv":
        return Response(
            exports.test_cases_to_csv(rows).encode("utf-8-sig"),  # BOM: Excel opens UTF-8 correctly
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{ctx.project.key}-test-cases{suffix}.csv"'
            },
        )
    return Response(
        exports.test_cases_to_xlsx(rows, ctx.project.name),
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{ctx.project.key}-test-cases{suffix}.xlsx"'},
    )


DiagramKind = Literal["requirement-hierarchy", "traceability", "story-breakdown"]


@router.get("/diagrams/{kind}", response_model=DiagramOut)
async def diagram(kind: DiagramKind, ctx: ProjectReader, session: DbSession) -> DiagramOut:
    graph = await exports.load_graph(session, ctx.project.id)
    builders = {
        "requirement-hierarchy": exports.requirement_hierarchy,
        "traceability": exports.traceability_graph,
        "story-breakdown": exports.story_breakdown,
    }
    return DiagramOut(kind=kind, mermaid=builders[kind](graph))
