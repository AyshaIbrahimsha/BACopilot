"""Apply AI review recommendations to a user story, then review it again.

The model returns the whole revised story. Code decides what is persisted:
- criteria the model marks as revising an existing key are updated in place, so their test-case links survive;
- new criteria get the next free AC number; criteria the model dropped are deleted with their test links;
- an approved story goes back to draft, because its content changed after approval;
- the previous version is kept in the audit log, so every change is traceable."""

import re
import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from app.db.models import (
    AcceptanceCriterion,
    AuditEvent,
    Job,
    Project,
    Requirement,
    StoryReview,
    UserStory,
    test_case_criteria,
)
from app.services.common import domain_values, normalise_benefit, normalise_goal, snap_fibonacci
from app.services.jobs import JobContext
from app.services.llm.prompts import REFINE_STORY
from app.services.llm.schemas import RefinedStory
from app.services.review import project_context, render_story, review_payload, review_stories

MAX_RECOMMENDATIONS = 10
APPROVED = ("approved", "exported")


def _snapshot(story: UserStory) -> dict[str, Any]:
    return {
        "title": story.title,
        "persona": story.persona,
        "goal": story.goal,
        "benefit": story.benefit,
        "description": story.description,
        "business_value": story.business_value,
        "story_points": story.story_points,
        "priority": story.priority,
        "status": story.status,
        "definition_of_done": list(story.definition_of_done),
        "criteria": [
            {"key": c.ac_key, "category": c.category, "given": c.given, "when": c.when, "then": c.then}
            for c in story.criteria
        ],
    }


def _ac_number(key: str) -> int:
    m = re.search(r"\.AC(\d+)$", key)
    return int(m.group(1)) if m else 0


async def refine_story(
    ctx: JobContext,
    *,
    story_id: uuid.UUID,
    recommendations: list[str],
    instruction: str = "",
    requested_by: uuid.UUID | None = None,
) -> dict:
    recs = [r.strip() for r in recommendations if r.strip()][:MAX_RECOMMENDATIONS]
    if not recs and not instruction.strip():
        raise ValueError("Select at least one recommendation or write an instruction")

    async with ctx.session_factory() as s:
        project = await s.get(Project, ctx.project_id)
        assert project is not None
        values = domain_values(project)
        story = await s.scalar(
            select(UserStory)
            .options(selectinload(UserStory.criteria))
            .where(UserStory.id == story_id, UserStory.project_id == ctx.project_id)
        )
        if story is None:
            raise ValueError("Story not found")
        req = await s.get(Requirement, story.requirement_id) if story.requirement_id else None
        rendered = render_story(story, req)
        context = await project_context(s, ctx.project_id)
        story_key = story.story_key
        previous_score = story.review_score

    await ctx.progress(10, f"Revising {story_key} with {len(recs)} recommendation(s)")
    out: RefinedStory = await ctx.llm.run(
        REFINE_STORY,
        RefinedStory,
        job_id=ctx.job_id,
        record=ctx.record_llm_call,
        domain_name=values["domain_name"],
        domain_primer=values["domain_primer"],
        context=context,
        story=rendered,
        recommendations="\n".join(f"- {r}" for r in recs) or "(none)",
        instruction=instruction.strip() or "(none)",
    )
    if not out.acceptance_criteria:
        raise ValueError("The revision came back without acceptance criteria; nothing was changed")

    async with ctx.session_factory() as s:
        story = await s.scalar(
            select(UserStory).options(selectinload(UserStory.criteria)).where(UserStory.id == story_id)
        )
        assert story is not None
        before = _snapshot(story)

        story.title = out.title[:300] or story.title
        story.persona = out.persona[:200] or story.persona
        story.goal = normalise_goal(out.goal) or story.goal
        story.benefit = normalise_benefit(out.benefit) or story.benefit
        story.description = out.description
        story.business_value = out.business_value
        story.story_points = snap_fibonacci(out.story_points)
        story.priority = out.priority
        story.definition_of_done = [
            d for d in out.definition_of_done if d.strip()
        ] or story.definition_of_done

        existing = {c.ac_key: c for c in story.criteria}
        next_no = max((_ac_number(k) for k in existing), default=0) + 1
        kept: list[AcceptanceCriterion] = []
        added = 0
        reworded: list[str] = []
        for i, rc in enumerate(out.acceptance_criteria, start=1):
            row = existing.get(rc.existing_key or "")
            if row is not None and row not in kept:
                new = (rc.category, rc.given, rc.when, rc.then)
                if (row.category, row.given, row.when, row.then) != new:
                    reworded.append(row.ac_key)
                row.category, row.given, row.when, row.then = new
            else:
                row = AcceptanceCriterion(
                    story_id=story.id,
                    ac_key=f"{story.story_key}.AC{next_no}",
                    category=rc.category,
                    given=rc.given,
                    when=rc.when,
                    then=rc.then,
                )
                next_no += 1
                added += 1
                s.add(row)
            row.order_index = i
            kept.append(row)
        removed = [c for c in existing.values() if c not in kept]
        if removed:
            ids = [c.id for c in removed]
            await s.execute(delete(test_case_criteria).where(test_case_criteria.c.criterion_id.in_(ids)))
            await s.execute(delete(AcceptanceCriterion).where(AcceptanceCriterion.id.in_(ids)))

        added_keys = [c.ac_key for c in kept if c.ac_key not in existing]
        removed_keys = [c.ac_key for c in removed]
        previous_status = story.status
        reset = story.status in APPROVED
        if reset:
            story.status = "draft"
        job = await s.get(Job, ctx.job_id)
        s.add(
            AuditEvent(
                user_id=requested_by or (job.created_by if job else None),
                project_id=ctx.project_id,
                action="story.refine",
                entity_type="story",
                entity_id=str(story.id),
                details={
                    "recommendations": recs,
                    "instruction": instruction.strip(),
                    "change_summary": out.change_summary,
                    "before": before,
                },
            )
        )
        await s.commit()

    await ctx.progress(60, f"Re-running AI review for {story_key}")
    review = await review_stories(ctx, story_ids=[story_id])
    new_score = review.get("average_score")
    readiness = await _latest_readiness(ctx, story_id)

    return {
        "story": story_key,
        "story_title": out.title[:300],
        "recommendations_applied": len(recs),
        "instruction_used": bool(instruction.strip()),
        "changes": [c for c in out.change_summary if c.strip()],
        "criteria": {
            "total": len(kept),
            "reworded": reworded,
            "added": added_keys,
            "removed": removed_keys,
        },
        "previous_score": previous_score,
        "review_score": new_score,
        "readiness": readiness,
        "previous_status": previous_status,
        "status_reset": reset,
        "message": plain_summary(
            story_key, reworded, added_keys, removed_keys, previous_score, new_score, reset
        ),
    }


async def _latest_readiness(ctx: JobContext, story_id: uuid.UUID) -> dict[str, Any] | None:
    async with ctx.session_factory() as s:
        story = await s.scalar(
            select(UserStory).options(selectinload(UserStory.criteria)).where(UserStory.id == story_id)
        )
        latest = await s.scalar(
            select(StoryReview)
            .where(StoryReview.story_id == story_id)
            .order_by(StoryReview.created_at.desc())
        )
        if story is None or latest is None:
            return None
        readiness = review_payload(latest, story)["readiness"]
        return {"status": readiness["status"], "label": readiness["label"]}


def _criteria(count: int) -> str:
    return f"{count} acceptance {'criterion' if count == 1 else 'criteria'}"


def plain_summary(
    story_key: str,
    reworded: list[str],
    added: list[str],
    removed: list[str],
    before: int | None,
    after: int | None,
    reset: bool,
) -> str:
    """One readable sentence for places that show a single line (e.g. the job list)."""
    edits = [
        f"{_criteria(n)} {verb}"
        for n, verb in ((len(reworded), "reworded"), (len(added), "added"), (len(removed), "removed"))
        if n
    ]
    text = f"{story_key} updated" + (
        f": {', '.join(edits)}." if edits else " (story text only; acceptance criteria unchanged)."
    )
    if after is not None:
        if before is None:
            text += f" AI review score: {after}/100."
        elif after > before:
            text += f" AI review score improved from {before} to {after}."
        elif after < before:
            text += f" AI review score went down from {before} to {after}."
        else:
            text += f" AI review score unchanged at {after}."
    if reset:
        text += " Status moved back to Draft - re-approve when you are happy with the changes."
    return text
