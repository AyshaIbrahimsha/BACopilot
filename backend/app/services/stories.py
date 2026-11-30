"""Modules 3+4: user stories with Gherkin acceptance criteria (positive / negative / boundary / validation)."""

import asyncio
import uuid

from sqlalchemy import delete, or_, select

from app.core.config import get_settings
from app.db.keys import allocate_keys
from app.db.models import AcceptanceCriterion, Project, Requirement, UserStory
from app.services.common import domain_values, normalise_benefit, normalise_goal, snap_fibonacci
from app.services.jobs import JobContext
from app.services.llm.prompts import GENERATE_STORIES
from app.services.llm.schemas import StoryGenerationResult

CONTEXT_TYPES = ("business_rule", "non_functional", "constraint", "regulatory")
MAX_CONTEXT_ITEMS = 25


async def _related_context(s, req: Requirement) -> str:  # type: ignore[no-untyped-def]
    conditions = [Requirement.req_type == "regulatory"]
    if req.section_id:
        conditions.append(Requirement.section_id == req.section_id)
    if req.parent_id:
        conditions.append(Requirement.parent_id == req.parent_id)
    rows = list(
        await s.scalars(
            select(Requirement)
            .where(
                Requirement.project_id == req.project_id,
                Requirement.req_type.in_(CONTEXT_TYPES),
                Requirement.status != "rejected",
                or_(*conditions),
            )
            .order_by(Requirement.req_key)
            .limit(MAX_CONTEXT_ITEMS)
        )
    )
    if not rows:
        return "(none)"
    return "\n".join(f"- {r.req_key} [{r.req_type}] {r.title}: {r.description}" for r in rows)


async def generate_stories(
    ctx: JobContext,
    *,
    requirement_ids: list[uuid.UUID] | None = None,
    req_types: tuple[str, ...] = ("functional",),
    regenerate: bool = False,
) -> dict:
    settings = get_settings()
    async with ctx.session_factory() as s:
        project = await s.get(Project, ctx.project_id)
        assert project is not None
        values = domain_values(project)
        scope = select(Requirement).where(Requirement.project_id == ctx.project_id)
        if requirement_ids:
            scope = scope.where(Requirement.id.in_(requirement_ids))
        else:
            scope = scope.where(Requirement.req_type.in_(req_types))
        in_scope = list(await s.scalars(scope))
        # Stories are written only from requirements a BA has approved; drafts may still change.
        skipped_not_approved = sum(1 for r in in_scope if r.status != "approved")
        requirements = [r for r in sorted(in_scope, key=lambda r: r.req_key) if r.status == "approved"]
        if not requirements:
            return {
                "stories": 0,
                "requirements": 0,
                "skipped": 0,
                "skipped_not_approved": skipped_not_approved,
                "message": "No approved requirements - approve requirements before generating stories",
            }

        existing = set(
            await s.scalars(
                select(UserStory.requirement_id).where(
                    UserStory.project_id == ctx.project_id, UserStory.requirement_id.is_not(None)
                )
            )
        )
        if regenerate:
            ids = [r.id for r in requirements]
            await s.execute(
                delete(UserStory).where(UserStory.requirement_id.in_(ids), UserStory.status == "draft")
            )
            await s.commit()
            existing -= set(ids)
        targets = [r for r in requirements if r.id not in existing]
        contexts = {r.id: await _related_context(s, r) for r in targets}

    if not targets:
        return {
            "stories": 0,
            "requirements": 0,
            "skipped": len(requirements),
            "skipped_not_approved": skipped_not_approved,
        }

    sem = asyncio.Semaphore(settings.llm_concurrency)
    done = 0

    async def run(req: Requirement) -> tuple[Requirement, StoryGenerationResult]:
        nonlocal done
        async with sem:
            result = await ctx.llm.run(
                GENERATE_STORIES,
                StoryGenerationResult,
                job_id=ctx.job_id,
                record=ctx.record_llm_call,
                req_key=req.req_key,
                req_type=req.req_type,
                priority=req.priority,
                title=req.title,
                description=req.description,
                source_quote=req.source_quote or "-",
                related=contexts[req.id],
                **values,
            )
        done += 1
        await ctx.progress(
            int(90 * done / len(targets)), f"Generated stories for {done}/{len(targets)} requirements"
        )
        return req, result

    outputs = await asyncio.gather(*(run(r) for r in targets))

    total = sum(len(out.stories) for _, out in outputs)
    criteria_counts: dict[str, int] = {"positive": 0, "negative": 0, "boundary": 0, "validation": 0}
    async with ctx.session_factory() as s:
        keys = iter(await allocate_keys(s, ctx.project_id, "US", total))
        for req, out in outputs:
            for gen in out.stories:
                story_key = next(keys)
                story = UserStory(
                    project_id=ctx.project_id,
                    requirement_id=req.id,
                    story_key=story_key,
                    title=gen.title[:300],
                    persona=gen.persona[:200],
                    goal=normalise_goal(gen.goal),
                    benefit=normalise_benefit(gen.benefit),
                    description=gen.description,
                    business_value=gen.business_value,
                    story_points=snap_fibonacci(gen.story_points),
                    priority=gen.priority,
                    definition_of_done=gen.definition_of_done,
                )
                story.criteria = [
                    AcceptanceCriterion(
                        ac_key=f"{story_key}.AC{i}",
                        category=ac.category,
                        given=ac.given,
                        when=ac.when,
                        then=ac.then,
                        order_index=i,
                    )
                    for i, ac in enumerate(gen.acceptance_criteria, start=1)
                ]
                for ac in gen.acceptance_criteria:
                    criteria_counts[ac.category] += 1
                s.add(story)
        await s.commit()

    return {
        "stories": total,
        "requirements": len(targets),
        "skipped": len(requirements) - len(targets),
        "skipped_not_approved": skipped_not_approved,
        "acceptance_criteria": criteria_counts,
    }
