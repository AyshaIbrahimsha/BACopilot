"""Requirements, stories, acceptance criteria, test cases, gaps and reviews."""

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import DbSession, ProjectEditor, ProjectReader
from app.api.dispatch import DispatcherDep, audit
from app.api.schemas import (
    GapOut,
    GapUpdate,
    GenerateStoriesRequest,
    GenerateTestsRequest,
    JobAccepted,
    RefineStoryRequest,
    RequirementOut,
    RequirementUpdate,
    ReviewRequest,
    ScreenOut,
    StoryOut,
    StoryReviewOut,
    StoryScreensOut,
    StoryUpdate,
    TestCaseOut,
    TestCaseUpdate,
)
from app.db.models import Document, DocumentImage, Gap, Requirement, StoryReview, TestCase, UserStory
from app.services.images import quote_position, resolve_section, split_by_scenario
from app.services.refine import refine_story
from app.services.review import review_payload, review_stories
from app.services.storage import get_storage
from app.services.stories import generate_stories
from app.services.test_cases import generate_test_cases

router = APIRouter(prefix="/projects/{project_id}", tags=["backlog"])


async def _owned[M](session: DbSession, model: type[M], entity_id: uuid.UUID, project_id: uuid.UUID) -> M:
    row = await session.get(model, entity_id)
    if row is None or getattr(row, "project_id", None) != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
    return row


# ------------------------------------------------------------------ requirements
@router.get("/requirements", response_model=list[RequirementOut])
async def list_requirements(
    ctx: ProjectReader,
    session: DbSession,
    req_type: Annotated[list[str] | None, Query()] = None,
    document_id: uuid.UUID | None = None,
    status_: Annotated[str | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> list[Requirement]:
    query = select(Requirement).where(Requirement.project_id == ctx.project.id)
    if req_type:
        query = query.where(Requirement.req_type.in_(req_type))
    if document_id:
        query = query.where(Requirement.document_id == document_id)
    if status_:
        query = query.where(Requirement.status == status_)
    if q:
        like = f"%{q}%"
        query = query.where(
            or_(
                Requirement.title.ilike(like),
                Requirement.description.ilike(like),
                Requirement.req_key.ilike(like),
            )
        )
    return list(await session.scalars(query.order_by(Requirement.req_key)))


@router.patch("/requirements/{requirement_id}", response_model=RequirementOut)
async def update_requirement(
    requirement_id: uuid.UUID, body: RequirementUpdate, ctx: ProjectEditor, session: DbSession
) -> Requirement:
    req = await _owned(session, Requirement, requirement_id, ctx.project.id)
    changes = body.model_dump(exclude_unset=True)
    if "parent_id" in changes and changes["parent_id"] is not None:
        parent = await _owned(session, Requirement, changes["parent_id"], ctx.project.id)
        if parent.req_type != "business" or parent.id == req.id:
            raise HTTPException(422, "Parent must be a business requirement")
    for field, value in changes.items():
        setattr(req, field, value)
    await audit(
        session, ctx, "requirement.update", "requirement", req.id, {k: str(v) for k, v in changes.items()}
    )
    await session.commit()
    await session.refresh(req)
    return req


# ------------------------------------------------------------------ stories
def _story_query(project_id: uuid.UUID):  # type: ignore[no-untyped-def]
    return (
        select(UserStory).options(selectinload(UserStory.criteria)).where(UserStory.project_id == project_id)
    )


@router.post("/stories/generate", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def generate(
    body: GenerateStoriesRequest, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> JobAccepted:
    types = ("functional", "non_functional") if body.include_non_functional else ("functional",)
    job = await dispatcher.submit(
        session,
        ctx,
        "generate_stories",
        generate_stories,
        body.model_dump(mode="json"),
        requirement_ids=body.requirement_ids,
        req_types=types,
        regenerate=body.regenerate,
    )
    return JobAccepted(job_id=job.id)


@router.get("/stories", response_model=list[StoryOut])
async def list_stories(
    ctx: ProjectReader,
    session: DbSession,
    requirement_id: uuid.UUID | None = None,
    status_: Annotated[str | None, Query(alias="status")] = None,
) -> list[UserStory]:
    query = _story_query(ctx.project.id)
    if requirement_id:
        query = query.where(UserStory.requirement_id == requirement_id)
    if status_:
        query = query.where(UserStory.status == status_)
    return list(await session.scalars(query.order_by(UserStory.story_key)))


@router.get("/stories/{story_id}", response_model=StoryOut)
async def get_story(story_id: uuid.UUID, ctx: ProjectReader, session: DbSession) -> UserStory:
    story = await session.scalar(_story_query(ctx.project.id).where(UserStory.id == story_id))
    if story is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Story not found")
    return story


@router.patch("/stories/{story_id}", response_model=StoryOut)
async def update_story(
    story_id: uuid.UUID, body: StoryUpdate, ctx: ProjectEditor, session: DbSession
) -> UserStory:
    story = await _owned(session, UserStory, story_id, ctx.project.id)
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(story, field, value)
    await audit(session, ctx, "story.update", "story", story.id, {"fields": sorted(changes)})
    await session.commit()
    return await get_story(story_id, ctx, session)


@router.post("/stories/review", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def review(
    body: ReviewRequest, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> JobAccepted:
    job = await dispatcher.submit(
        session, ctx, "review_stories", review_stories, body.model_dump(mode="json"), story_ids=body.story_ids
    )
    return JobAccepted(job_id=job.id)


@router.post("/stories/{story_id}/refine", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def refine(
    story_id: uuid.UUID,
    body: RefineStoryRequest,
    ctx: ProjectEditor,
    session: DbSession,
    dispatcher: DispatcherDep,
) -> JobAccepted:
    """Build the selected review recommendations into the story with AI, then re-run the AI review on it (one job).
    An approved story returns to draft; the previous version is kept in the audit log."""
    story = await _owned(session, UserStory, story_id, ctx.project.id)
    if story.status == "rejected":
        raise HTTPException(status.HTTP_409_CONFLICT, "Rejected stories cannot be refined")
    if not any(r.strip() for r in body.recommendations) and not body.instruction.strip():
        raise HTTPException(422, "Select at least one recommendation")
    job = await dispatcher.submit(
        session,
        ctx,
        "refine_story",
        refine_story,
        {"story_id": str(story_id), "recommendations": body.recommendations, "instruction": body.instruction},
        story_id=story_id,
        recommendations=body.recommendations,
        instruction=body.instruction,
        requested_by=ctx.user.id,
    )
    return JobAccepted(job_id=job.id)


@router.get("/stories/{story_id}/screens", response_model=StoryScreensOut)
async def story_screens(story_id: uuid.UUID, ctx: ProjectReader, session: DbSession) -> StoryScreensOut:
    story = await _owned(session, UserStory, story_id, ctx.project.id)
    req = await session.get(Requirement, story.requirement_id) if story.requirement_id else None
    if req is None:
        return StoryScreensOut()
    section = await resolve_section(session, req)
    if section is None:
        return StoryScreensOut()
    doc = await session.get(Document, section.document_id)
    out = StoryScreensOut(
        document_id=section.document_id,
        document_name=doc.filename if doc else None,
        section_title=section.title,
        pending=doc is not None and doc.image_count is None,
    )
    images = list(
        await session.scalars(
            select(DocumentImage)
            .where(DocumentImage.section_id == section.id)
            .order_by(DocumentImage.order_index)
        )
    )
    if images:
        primary, other = split_by_scenario(
            images, section.content, quote_position(section.content, req.source_quote)
        )
        out.primary = [ScreenOut.model_validate(i) for i in primary]
        out.other = [ScreenOut.model_validate(i) for i in other]
    return out


@router.get("/images/{image_id}", response_class=Response)
async def get_image(image_id: uuid.UUID, ctx: ProjectReader, session: DbSession) -> Response:
    """Serve one stored document image. Only raster types are ever stored, and nosniff is set globally."""
    image = await session.get(DocumentImage, image_id)
    doc = await session.get(Document, image.document_id) if image else None
    if image is None or doc is None or doc.project_id != ctx.project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Image not found")
    data = await get_storage().get(image.storage_uri)
    return Response(
        data,
        media_type=image.content_type,
        headers={"Cache-Control": "private, max-age=86400", "Content-Disposition": "inline"},
    )


@router.get("/stories/{story_id}/reviews", response_model=list[StoryReviewOut])
async def story_reviews(story_id: uuid.UUID, ctx: ProjectReader, session: DbSession) -> list[StoryReviewOut]:
    """Newest first. Each review carries readiness and rule findings computed against the story as it is now."""
    story = await session.scalar(
        select(UserStory)
        .options(selectinload(UserStory.criteria))
        .where(UserStory.id == story_id, UserStory.project_id == ctx.project.id)
    )
    if story is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "UserStory not found")
    reviews = await session.scalars(
        select(StoryReview).where(StoryReview.story_id == story_id).order_by(StoryReview.created_at.desc())
    )
    return [StoryReviewOut.model_validate(review_payload(r, story)) for r in reviews]


# ------------------------------------------------------------------ test cases
@router.post("/test-cases/generate", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def generate_tests(
    body: GenerateTestsRequest, ctx: ProjectEditor, session: DbSession, dispatcher: DispatcherDep
) -> JobAccepted:
    job = await dispatcher.submit(
        session,
        ctx,
        "generate_test_cases",
        generate_test_cases,
        body.model_dump(mode="json"),
        story_ids=body.story_ids,
        regenerate=body.regenerate,
    )
    return JobAccepted(job_id=job.id)


def _tc_out(tc: TestCase) -> TestCaseOut:
    out = TestCaseOut.model_validate(tc)
    out.criteria_keys = [c.ac_key for c in tc.criteria]
    return out


@router.get("/test-cases", response_model=list[TestCaseOut])
async def list_test_cases(
    ctx: ProjectReader, session: DbSession, story_id: uuid.UUID | None = None, test_type: str | None = None
) -> list[TestCaseOut]:
    query = (
        select(TestCase).options(selectinload(TestCase.criteria)).where(TestCase.project_id == ctx.project.id)
    )
    if story_id:
        query = query.where(TestCase.story_id == story_id)
    if test_type:
        query = query.where(TestCase.test_type == test_type)
    return [_tc_out(tc) for tc in await session.scalars(query.order_by(TestCase.tc_key))]


@router.patch("/test-cases/{test_case_id}", response_model=TestCaseOut)
async def update_test_case(
    test_case_id: uuid.UUID, body: TestCaseUpdate, ctx: ProjectEditor, session: DbSession
) -> TestCaseOut:
    tc = await _owned(session, TestCase, test_case_id, ctx.project.id)
    tc.status = body.status
    await audit(session, ctx, "test_case.status", "test_case", tc.id, {"status": body.status})
    await session.commit()
    refreshed = await session.scalar(
        select(TestCase).options(selectinload(TestCase.criteria)).where(TestCase.id == test_case_id)
    )
    assert refreshed is not None
    return _tc_out(refreshed)


# ------------------------------------------------------------------ gaps
@router.get("/gaps", response_model=list[GapOut])
async def list_gaps(
    ctx: ProjectReader,
    session: DbSession,
    document_id: uuid.UUID | None = None,
    status_: Annotated[str | None, Query(alias="status")] = None,
) -> list[Gap]:
    query = select(Gap).where(Gap.project_id == ctx.project.id)
    if document_id:
        query = query.where(Gap.document_id == document_id)
    if status_:
        query = query.where(Gap.status == status_)
    return list(await session.scalars(query.order_by(Gap.gap_key)))


@router.patch("/gaps/{gap_id}", response_model=GapOut)
async def update_gap(gap_id: uuid.UUID, body: GapUpdate, ctx: ProjectEditor, session: DbSession) -> Gap:
    gap = await _owned(session, Gap, gap_id, ctx.project.id)
    gap.status = body.status
    await audit(session, ctx, "gap.status", "gap", gap.id, {"status": body.status})
    await session.commit()
    await session.refresh(gap)
    return gap
