"""Module 5: test case generation with AC coverage links."""

import asyncio
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.db.keys import allocate_keys
from app.db.models import AcceptanceCriterion, Project, TestCase, UserStory
from app.services.common import domain_values
from app.services.jobs import JobContext
from app.services.llm.prompts import GENERATE_TEST_CASES
from app.services.llm.schemas import TestCaseGenerationResult

# Test design starts only once the PO has approved a story; drafts are still changing.
TESTABLE_STATUSES = ("approved", "exported")


async def generate_test_cases(
    ctx: JobContext, *, story_ids: list[uuid.UUID] | None = None, regenerate: bool = False
) -> dict:
    settings = get_settings()
    async with ctx.session_factory() as s:
        project = await s.get(Project, ctx.project_id)
        assert project is not None
        values = domain_values(project)
        scope = select(UserStory).where(UserStory.project_id == ctx.project_id)
        if story_ids:
            scope = scope.where(UserStory.id.in_(story_ids))
        in_scope = list(await s.scalars(scope))
        skipped_not_approved = sum(1 for st in in_scope if st.status not in TESTABLE_STATUSES)
        query = (
            scope.options(selectinload(UserStory.criteria), selectinload(UserStory.test_cases))
            .where(UserStory.status.in_(TESTABLE_STATUSES))
            .execution_options(populate_existing=True)
        )
        stories = list(await s.scalars(query.order_by(UserStory.story_key)))
        if not stories:
            return {
                "test_cases": 0,
                "stories": 0,
                "skipped_not_approved": skipped_not_approved,
                "message": "No approved stories - approve stories before generating test cases",
            }
        if regenerate:
            await s.execute(delete(TestCase).where(TestCase.story_id.in_([st.id for st in stories])))
            await s.commit()
            targets = stories
        else:
            targets = [st for st in stories if not st.test_cases]

    if not targets:
        return {"test_cases": 0, "stories": 0, "skipped_not_approved": skipped_not_approved}

    sem = asyncio.Semaphore(settings.llm_concurrency)
    done = 0

    async def run(story: UserStory) -> tuple[UserStory, TestCaseGenerationResult]:
        nonlocal done
        criteria = "\n".join(
            f"{c.ac_key} [{c.category}]: Given {c.given} When {c.when} Then {c.then}" for c in story.criteria
        )
        async with sem:
            result = await ctx.llm.run(
                GENERATE_TEST_CASES,
                TestCaseGenerationResult,
                job_id=ctx.job_id,
                record=ctx.record_llm_call,
                story_key=story.story_key,
                story_title=story.title,
                persona=story.persona,
                goal=story.goal,
                benefit=story.benefit,
                criteria=criteria or "(none)",
                **values,
            )
        done += 1
        await ctx.progress(int(90 * done / len(targets)), f"Test cases for {done}/{len(targets)} stories")
        return story, result

    outputs = await asyncio.gather(*(run(st) for st in targets))

    total = sum(len(o.test_cases) for _, o in outputs)
    uncovered: list[str] = []
    by_type: dict[str, int] = {}
    async with ctx.session_factory() as s:
        keys = iter(await allocate_keys(s, ctx.project_id, "TC", total))
        criterion_ids = [c.id for st, _ in outputs for c in st.criteria]
        attached = {
            c.id: c
            for c in await s.scalars(
                select(AcceptanceCriterion).where(AcceptanceCriterion.id.in_(criterion_ids))
            )
        }
        for story, out in outputs:
            ac_by_key = {c.ac_key: attached[c.id] for c in story.criteria if c.id in attached}
            covered: set[str] = set()
            for gen in out.test_cases:
                linked = [ac_by_key[k] for k in gen.covers_criteria if k in ac_by_key]
                covered.update(c.ac_key for c in linked)
                tc = TestCase(
                    project_id=ctx.project_id,
                    story_id=story.id,
                    tc_key=next(keys),
                    test_type=gen.test_type,
                    scenario=gen.scenario,
                    precondition=gen.precondition,
                    steps=gen.steps,
                    expected_result=gen.expected_result,
                    priority=gen.priority,
                )
                tc.criteria = linked
                s.add(tc)
                by_type[gen.test_type] = by_type.get(gen.test_type, 0) + 1
            uncovered.extend(k for k in ac_by_key if k not in covered)
        await s.commit()

    return {
        "test_cases": total,
        "stories": len(targets),
        "skipped_not_approved": skipped_not_approved,
        "by_type": by_type,
        "uncovered_criteria": uncovered,
    }
