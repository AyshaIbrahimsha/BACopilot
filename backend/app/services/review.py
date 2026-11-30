"""Module 12: AI requirements review assistant.

The model scores INVEST/quality dimensions and writes findings, stakeholder clarification questions and
recommendations. Everything that decides an outcome is computed here, deterministically, so it is comparable
across runs and providers: the overall 0-100 score, rule-based findings (missing acceptance criteria, missing
negative/validation scenarios, vague wording) and the readiness status."""

import re
import uuid
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.models import Project, Requirement, StoryReview, UserStory
from app.services.common import clamp, domain_values
from app.services.jobs import JobContext
from app.services.llm.prompts import REVIEW_STORIES
from app.services.llm.schemas import ReviewResult, StoryReviewItem

BATCH = 6  # findings + questions per story make the output large; keep batches small
DUPLICATE_PENALTY = 10
CONTEXT_TYPES = ("business_rule", "regulatory", "non_functional", "constraint")
MAX_CONTEXT_ITEMS = 40
MAX_FINDINGS = 6
MAX_QUESTIONS = 8
MAX_RECOMMENDATIONS = 5

Readiness = Literal["ready", "needs_clarification", "high_risk"]
READINESS_LABEL: dict[str, str] = {
    "ready": "Ready for Development",
    "needs_clarification": "Needs Clarification",
    "high_risk": "High Risk",
}
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
HIGH_RISK_MIN_CONFIDENCE = 60  # a high-severity AI finding below this only needs clarification
RED_MAX_SCORE = 4  # any dimension at or below -> high risk
AMBER_MAX_SCORE = 6  # any dimension at or below -> needs clarification
RED_OVERALL_BELOW = 60

DIMENSIONS = (
    ("independent", "Independent"),
    ("negotiable", "Negotiable"),
    ("valuable", "Valuable"),
    ("estimable", "Estimable"),
    ("small", "Small"),
    ("testable", "Testable"),
    ("completeness", "Completeness"),
    ("clarity", "Clarity"),
    ("testability", "Testability"),
    ("consistency", "Consistency"),
)

# Words that make an acceptance criterion impossible to verify objectively.
VAGUE_TERMS = (
    "etc",
    "and/or",
    "appropriate",
    "appropriately",
    "as needed",
    "as required",
    "if necessary",
    "where applicable",
    "user-friendly",
    "user friendly",
    "intuitive",
    "quickly",
    "fast",
    "timely",
    "efficiently",
    "adequate",
    "sufficient",
    "relevant",
    "various",
    "tbd",
    "tbc",
    "to be confirmed",
    "approximately",
    "seamless",
    "seamlessly",
    "robust",
    "easily",
    "properly",
    "reasonable",
    "optimal",
    "and so on",
)
_VAGUE_RE = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(t) for t in VAGUE_TERMS) + r")(?![\w-])", re.IGNORECASE
)


def overall_score(item: StoryReviewItem) -> int:
    inv = item.invest
    invest = [inv.independent, inv.negotiable, inv.valuable, inv.estimable, inv.small, inv.testable]
    invest_avg = sum(clamp(v, 0, 10) for v in invest) / len(invest)  # 0..10
    quality = [item.completeness, item.clarity, item.testability, item.consistency]
    score = invest_avg * 4 + sum(clamp(v, 0, 10) for v in quality) * 1.5  # 40 + 60 = 100
    if item.duplicate_of:
        score -= DUPLICATE_PENALTY
    return round(clamp(score, 0, 100))


def render_story(st: UserStory, requirement: Requirement | None = None) -> str:
    ac = "\n".join(
        f"  - {c.ac_key} [{c.category}] Given {c.given} When {c.when} Then {c.then}" for c in st.criteria
    )
    dod = "; ".join(st.definition_of_done)
    req = (
        f"Requirement: {requirement.req_key} {requirement.title}: {requirement.description}\n"
        if requirement
        else ""
    )
    return (
        f"[{st.story_key}] {st.title} ({st.story_points} pts, {st.priority})\n{req}"
        f"As a {st.persona}, I want {st.goal}, so that {st.benefit}.\n"
        f"Description: {st.description}\nAcceptance criteria:\n{ac or '  (none)'}\nDoD: {dod or '(none)'}"
    )


async def project_context(s, project_id: uuid.UUID) -> str:  # type: ignore[no-untyped-def]
    rows = list(
        await s.scalars(
            select(Requirement)
            .where(
                Requirement.project_id == project_id,
                Requirement.req_type.in_(CONTEXT_TYPES),
                Requirement.status != "rejected",
            )
            .order_by(Requirement.req_key)
            .limit(MAX_CONTEXT_ITEMS)
        )
    )
    if not rows:
        return "(none)"
    return "\n".join(f"- {r.req_key} [{r.req_type}] {r.title}: {r.description[:200]}" for r in rows)


def _clean_item(item: StoryReviewItem, known_keys: set[str]) -> dict[str, Any]:
    """Normalise one model review into storable JSON: clamp numbers, drop invented keys, cap list sizes."""
    findings: list[dict[str, Any]] = [
        {
            "type": f.finding_type,
            "severity": f.severity,
            "title": f.title.strip(),
            "description": f.description.strip(),
            "confidence": int(clamp(f.confidence, 0, 100)),
            "related_keys": [k for k in f.related_keys if k in known_keys][:5],
            "source": "ai",
        }
        for f in item.findings
        if f.title.strip()
    ]
    findings.sort(key=lambda f: (SEVERITY_RANK[f["severity"]], -f["confidence"]))
    questions = [
        {"category": q.category, "question": q.question.strip(), "why_it_matters": q.why_it_matters.strip()}
        for q in item.clarification_questions
        if q.question.strip()
    ]
    recommendations = [
        f"{r.addresses.strip()}: {r.action.strip()}" if r.addresses.strip() else r.action.strip()
        for r in item.recommendations
        if r.action.strip()
    ]
    return {
        "findings": findings[:MAX_FINDINGS],
        "clarification_questions": questions[:MAX_QUESTIONS],
        "suggestions": recommendations[:MAX_RECOMMENDATIONS],
    }


async def review_stories(ctx: JobContext, *, story_ids: list[uuid.UUID] | None = None) -> dict:
    async with ctx.session_factory() as s:
        project = await s.get(Project, ctx.project_id)
        assert project is not None
        values = domain_values(project)
        q = (
            select(UserStory)
            .options(selectinload(UserStory.criteria))
            .where(UserStory.project_id == ctx.project_id, UserStory.status != "rejected")
        )
        if story_ids:
            q = q.where(UserStory.id.in_(story_ids))
        stories = list(await s.scalars(q.order_by(UserStory.story_key)))
        if not stories:
            return {"reviewed": 0}
        requirements = {
            r.id: r
            for r in await s.scalars(select(Requirement).where(Requirement.project_id == ctx.project_id))
        }
        all_story_keys = set(
            await s.scalars(select(UserStory.story_key).where(UserStory.project_id == ctx.project_id))
        )
        context = await project_context(s, ctx.project_id)

    known_keys = all_story_keys | {r.req_key for r in requirements.values()}
    by_key = {st.story_key: st for st in stories}
    items: list[StoryReviewItem] = []
    batches = [stories[i : i + BATCH] for i in range(0, len(stories), BATCH)]
    for n, batch in enumerate(batches, start=1):
        out = await ctx.llm.run(
            REVIEW_STORIES,
            ReviewResult,
            job_id=ctx.job_id,
            record=ctx.record_llm_call,
            domain_name=values["domain_name"],
            domain_primer=values["domain_primer"],
            context=context,
            stories="\n\n".join(
                render_story(st, requirements.get(st.requirement_id) if st.requirement_id else None)
                for st in batch
            ),
        )
        items.extend(r for r in out.reviews if r.story_key in by_key)
        await ctx.progress(int(90 * n / len(batches)), f"Reviewed batch {n}/{len(batches)}")

    scores: list[int] = []
    async with ctx.session_factory() as s:
        for item in items:
            story = await s.get(UserStory, by_key[item.story_key].id)
            if story is None:
                continue
            duplicate_of = item.duplicate_of if item.duplicate_of in all_story_keys else None
            if duplicate_of == story.story_key:
                duplicate_of = None
            item.duplicate_of = duplicate_of
            score = overall_score(item)
            scores.append(score)
            story.review_score = score
            cleaned = _clean_item(item, known_keys)
            s.add(
                StoryReview(
                    story_id=story.id,
                    job_id=ctx.job_id,
                    invest=item.invest.model_dump(),
                    completeness=int(clamp(item.completeness, 0, 10)),
                    clarity=int(clamp(item.clarity, 0, 10)),
                    testability=int(clamp(item.testability, 0, 10)),
                    consistency=int(clamp(item.consistency, 0, 10)),
                    overall_score=score,
                    duplicate_of=duplicate_of,
                    issues=[f["title"] for f in cleaned["findings"]][:5],
                    suggestions=cleaned["suggestions"],
                    findings=cleaned["findings"],
                    clarification_questions=cleaned["clarification_questions"],
                )
            )
        await s.commit()
    return {
        "reviewed": len(items),
        "average_score": round(sum(scores) / len(scores)) if scores else None,
        "below_70": sum(1 for x in scores if x < 70),
    }


# ------------------------------------------------------------------ readiness (computed on read)


def _scores(review: StoryReview) -> dict[str, int]:
    values = {k: int(clamp(int(v), 0, 10)) for k, v in (review.invest or {}).items()}
    values.update(
        completeness=review.completeness,
        clarity=review.clarity,
        testability=review.testability,
        consistency=review.consistency,
    )
    return values


def rule_findings(
    story: UserStory, review: StoryReview, ai_findings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Checks that need no model: they always reflect the story as it is now."""
    out: list[dict[str, Any]] = []

    def add(kind: str, severity: str, title: str, description: str, keys: list[str] | None = None) -> None:
        out.append(
            {
                "type": kind,
                "severity": severity,
                "title": title,
                "description": description,
                "confidence": None,
                "related_keys": keys or [],
                "source": "rule",
            }
        )

    if review.duplicate_of and not any(f["type"] == "duplicate" for f in ai_findings):
        add(
            "duplicate",
            "medium",
            f"Possible duplicate of {review.duplicate_of}",
            f"The reviewer found this story covers substantially the same capability as {review.duplicate_of}. "
            "Merge the stories or define clear boundaries to avoid building it twice.",
            [review.duplicate_of],
        )
    criteria = list(story.criteria)
    if not criteria:
        add("risk", "high", "No acceptance criteria", "The story cannot be tested or accepted without them.")
        return out
    present = {c.category for c in criteria}
    missing = [c for c in ("negative", "validation") if c not in present]
    if missing:
        add(
            "missing_validation",
            "medium",
            f"No {' or '.join(missing)} acceptance criteria",
            "Add scenarios for invalid input and rule violations so error handling is specified and testable.",
        )
    vague: list[str] = []
    for c in criteria:
        for term in _VAGUE_RE.findall(f"{c.given} {c.when} {c.then}"):
            label = f"'{term.lower()}' ({c.ac_key})"
            if label not in vague:
                vague.append(label)
    if vague:
        shown = ", ".join(vague[:4]) + (f" and {len(vague) - 4} more" if len(vague) > 4 else "")
        add(
            "ambiguity",
            "medium",
            "Vague wording in acceptance criteria",
            f"Replace with measurable values: {shown}.",
        )
    return out


def assess_readiness(review: StoryReview, findings: list[dict[str, Any]]) -> dict[str, Any]:
    scores = _scores(review)
    names = dict(DIMENSIONS)
    red: list[str] = []
    amber: list[str] = []

    def blocking(f: dict[str, Any]) -> bool:
        conf = f["confidence"]
        sure = conf is None or conf >= HIGH_RISK_MIN_CONFIDENCE
        return f["severity"] == "high" and f["type"] != "duplicate" and sure

    for f in findings:
        title: str = f["title"]
        if blocking(f):
            red.append(f"High-severity finding: {title}")
        elif f["type"] == "duplicate":
            amber.append(title if title.lower().startswith("possible") else f"Potential duplicate: {title}")
        elif f["severity"] in ("high", "medium"):
            amber.append(f["title"])

    very_low = [f"{names.get(k, k.title())} {v}/10" for k, v in scores.items() if v <= RED_MAX_SCORE]
    weak = [
        f"{names.get(k, k.title())} {v}/10" for k, v in scores.items() if RED_MAX_SCORE < v <= AMBER_MAX_SCORE
    ]
    if very_low:
        red.append("Very low scores: " + ", ".join(very_low))
    if review.overall_score < RED_OVERALL_BELOW:
        red.append(f"Overall review score {review.overall_score}/100 is below {RED_OVERALL_BELOW}")
    if weak:
        amber.append("Weak scores: " + ", ".join(weak))

    status: Readiness = "high_risk" if red else "needs_clarification" if amber else "ready"
    reasons = red + amber
    if status == "ready":
        reasons = [
            "All INVEST and quality scores are 7/10 or higher",
            "No open high- or medium-severity findings",
        ]
    return {"status": status, "label": READINESS_LABEL[status], "reasons": reasons}


def review_payload(review: StoryReview, story: UserStory) -> dict[str, Any]:
    """API view of a review: stored AI output plus rule findings and readiness for the story as it is now."""
    ai = [dict(f, source=f.get("source", "ai")) for f in (review.findings or [])]
    findings = ai + rule_findings(story, review, ai)
    findings.sort(
        key=lambda f: (
            SEVERITY_RANK.get(f["severity"], 3),
            -(100 if f["confidence"] is None else f["confidence"]),
        )
    )
    return {
        "id": review.id,
        "story_id": review.story_id,
        "invest": review.invest,
        "completeness": review.completeness,
        "clarity": review.clarity,
        "testability": review.testability,
        "consistency": review.consistency,
        "overall_score": review.overall_score,
        "duplicate_of": review.duplicate_of,
        "issues": review.issues,
        "suggestions": review.suggestions,
        "findings": findings,
        "clarification_questions": review.clarification_questions or [],
        "assistant": review.findings is not None,  # False for reviews made before the assistant existed
        "readiness": assess_readiness(review, findings),
        "created_at": review.created_at,
    }
