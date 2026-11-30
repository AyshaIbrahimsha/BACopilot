from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, ProjectOwner, ProjectReader, get_current_user, get_principal
from app.api.schemas import ProjectCreate, ProjectOut, ProjectStats
from app.core.security import Principal
from app.db.models import (
    AcceptanceCriterion,
    AuditEvent,
    Document,
    Gap,
    Project,
    ProjectMember,
    Requirement,
    TestCase,
    User,
    UserStory,
)
from app.services.project_delete import ProjectBusyError, delete_project

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate,
    session: DbSession,
    user: Annotated[User, Depends(get_current_user)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> Project:
    if not principal.can_write:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Analyst role required")
    project = Project(**body.model_dump(), created_by=user.id)
    project.members = [ProjectMember(user_id=user.id, role="owner")]
    session.add(project)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Project key '{body.key}' already exists") from exc
    session.add(
        AuditEvent(
            user_id=user.id,
            project_id=project.id,
            action="project.create",
            entity_type="project",
            entity_id=str(project.id),
            details={"key": project.key},
        )
    )
    await session.commit()
    return project


@router.get("", response_model=list[ProjectOut])
async def list_projects(
    session: DbSession,
    user: Annotated[User, Depends(get_current_user)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> list[Project]:
    query = select(Project).order_by(Project.updated_at.desc())
    if not principal.is_admin:
        query = query.join(ProjectMember).where(ProjectMember.user_id == user.id)
    return list(await session.scalars(query))


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(ctx: ProjectReader) -> Project:
    return ctx.project


@router.delete("/{project_id}", status_code=status.HTTP_200_OK)
async def delete_project_route(
    ctx: ProjectOwner,
    session: DbSession,
    confirm: Annotated[str, Query(description="The project key, typed by the user to confirm")],
) -> dict[str, Any]:
    """Permanently erase the project with all documents, requirements, stories, tests, gaps, reviews, jobs and
    stored files. Owner (or admin) only. Cannot be undone."""
    if confirm.strip().upper() != ctx.project.key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Type the project key exactly to confirm deletion")
    try:
        return await delete_project(session, ctx.project, deleted_by=ctx.user.id)
    except ProjectBusyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.get("/{project_id}/stats", response_model=ProjectStats)
async def project_stats(ctx: ProjectReader, session: DbSession) -> ProjectStats:
    pid = ctx.project.id
    req_rows = await session.execute(
        select(Requirement.req_type, func.count())
        .where(Requirement.project_id == pid)
        .group_by(Requirement.req_type)
    )
    scalar = session.scalar
    return ProjectStats(
        documents=await scalar(select(func.count()).select_from(Document).where(Document.project_id == pid))
        or 0,
        requirements={t: n for t, n in req_rows.all()},
        stories=await scalar(select(func.count()).select_from(UserStory).where(UserStory.project_id == pid))
        or 0,
        acceptance_criteria=await scalar(
            select(func.count())
            .select_from(AcceptanceCriterion)
            .join(UserStory)
            .where(UserStory.project_id == pid)
        )
        or 0,
        test_cases=await scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == pid))
        or 0,
        open_gaps=await scalar(
            select(func.count()).select_from(Gap).where(Gap.project_id == pid, Gap.status == "open")
        )
        or 0,
        average_review_score=await scalar(
            select(func.avg(UserStory.review_score)).where(UserStory.project_id == pid)
        ),
    )
