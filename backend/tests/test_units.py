from typing import Any

from app.db.models import AcceptanceCriterion, StoryReview, UserStory
from app.services.common import normalise_benefit, normalise_goal, snap_fibonacci
from app.services.exports import safe_cell
from app.services.llm.prompts import EXTRACT_REQUIREMENTS, GENERATE_STORIES, REVIEW_STORIES
from app.services.llm.schemas import InvestScores, StoryReviewItem
from app.services.review import overall_score, review_payload


def _item(score: int, duplicate: str | None = None) -> StoryReviewItem:
    return StoryReviewItem(
        story_key="US-001",
        invest=InvestScores(
            independent=score, negotiable=score, valuable=score, estimable=score, small=score, testable=score
        ),
        completeness=score,
        clarity=score,
        testability=score,
        consistency=score,
        duplicate_of=duplicate,
        findings=[],
        clarification_questions=[],
        recommendations=[],
    )


def test_overall_score_bounds_and_duplicate_penalty() -> None:
    assert overall_score(_item(10)) == 100
    assert overall_score(_item(0)) == 0
    assert overall_score(_item(15)) == 100  # out-of-range model output is clamped
    assert overall_score(_item(10, duplicate="US-000")) == 90


# ------------------------------------------------------------------ readiness


def _story(*criteria: tuple[str, str]) -> UserStory:
    st = UserStory(story_key="US-043", title="Screen customer")
    st.criteria = [
        AcceptanceCriterion(
            ac_key=f"US-043.AC{i}", category=cat, given="a customer", when="screened", then=then
        )
        for i, (cat, then) in enumerate(criteria, start=1)
    ]
    return st


FULL_AC = (
    ("positive", "the result is stored"),
    ("negative", "an error code E101 is shown"),
    ("boundary", "a score of 85 is flagged"),
    ("validation", "the name is mandatory"),
)


def _review(
    score: int = 9, overall: int = 90, findings: list[dict[str, Any]] | None = None, dup: str | None = None
):
    return StoryReview(
        invest={
            k: score for k in ("independent", "negotiable", "valuable", "estimable", "small", "testable")
        },
        completeness=score,
        clarity=score,
        testability=score,
        consistency=score,
        overall_score=overall,
        duplicate_of=dup,
        issues=[],
        suggestions=[],
        findings=findings,
        clarification_questions=[],
    )


def _finding(severity: str, kind: str = "missing_validation", confidence: int = 85) -> dict[str, Any]:
    return {
        "type": kind,
        "severity": severity,
        "title": f"{severity} {kind}",
        "description": "d",
        "confidence": confidence,
        "related_keys": [],
        "source": "ai",
    }


def test_readiness_ready_when_scores_high_and_no_blocking_findings() -> None:
    out = review_payload(_review(findings=[_finding("low")]), _story(*FULL_AC))
    assert out["readiness"]["status"] == "ready" and out["assistant"] is True
    assert out["readiness"]["label"] == "Ready for Development"


def test_readiness_needs_clarification_for_duplicate_weak_score_or_medium_finding() -> None:
    out = review_payload(_review(dup="US-042", findings=[]), _story(*FULL_AC))
    assert out["readiness"]["status"] == "needs_clarification"
    assert out["readiness"]["reasons"] == ["Possible duplicate of US-042"]
    assert out["findings"][0]["type"] == "duplicate" and out["findings"][0]["source"] == "rule"
    # A high-severity duplicate never makes a story high risk on its own
    dup = _finding("high", "duplicate")
    assert (
        review_payload(_review(findings=[dup]), _story(*FULL_AC))["readiness"]["status"]
        == "needs_clarification"
    )
    assert review_payload(_review(score=6), _story(*FULL_AC))["readiness"]["status"] == "needs_clarification"
    medium = review_payload(_review(findings=[_finding("medium")]), _story(*FULL_AC))
    assert medium["readiness"]["reasons"] == ["medium missing_validation"]
    # A high finding the model is unsure of only needs clarification
    unsure = _review(findings=[_finding("high", "risk", confidence=40)])
    assert review_payload(unsure, _story(*FULL_AC))["readiness"]["status"] == "needs_clarification"


def test_readiness_high_risk() -> None:
    risky = review_payload(_review(findings=[_finding("high", "risk")]), _story(*FULL_AC))
    assert risky["readiness"]["status"] == "high_risk"
    assert risky["readiness"]["reasons"][0] == "High-severity finding: high risk"
    assert review_payload(_review(score=4), _story(*FULL_AC))["readiness"]["status"] == "high_risk"
    assert review_payload(_review(overall=55), _story(*FULL_AC))["readiness"]["status"] == "high_risk"
    no_ac = review_payload(_review(), _story())
    assert (
        no_ac["readiness"]["status"] == "high_risk"
        and no_ac["findings"][0]["title"] == "No acceptance criteria"
    )


def test_rule_findings_missing_categories_and_vague_wording() -> None:
    story = _story(
        ("positive", "the page loads quickly"), ("boundary", "an appropriate message etc. is shown")
    )
    out = review_payload(_review(findings=None), story)  # a review made before the assistant existed
    assert out["assistant"] is False
    titles = [f["title"] for f in out["findings"]]
    assert titles == ["No negative or validation acceptance criteria", "Vague wording in acceptance criteria"]
    vague = out["findings"][1]["description"]
    assert "'quickly' (US-043.AC1)" in vague and "'appropriate' (US-043.AC2)" in vague and "'etc'" in vague
    assert out["readiness"]["status"] == "needs_clarification"
    # Words that merely contain a vague term are not flagged
    clean = _story(*FULL_AC, ("positive", "the breakfast menu is relevance-ranked"))
    assert not [f for f in review_payload(_review(), clean)["findings"] if f["type"] == "ambiguity"]


def test_review_prompt_lists_question_categories() -> None:
    for word in (
        "business_rule",
        "exception_flow",
        "role_authorization",
        "data_requirement",
        "contradiction",
    ):
        assert word in REVIEW_STORIES.system


def test_normalise_goal_reads_as_i_want_to() -> None:
    assert normalise_goal("upload a single PDF invoice.") == "to upload a single PDF invoice"
    assert normalise_goal("to view request status") == "to view request status"
    assert normalise_goal("the system to notify me") == "the system to notify me"
    assert normalise_goal("SWIFT MT700 generated automatically") == "SWIFT MT700 generated automatically"
    assert normalise_goal("I want to upload invoices.") == "to upload invoices"
    assert (
        normalise_benefit("So that I can initiate invoice financing.") == "I can initiate invoice financing"
    )
    assert normalise_benefit("so that, the bank reduces risk") == "the bank reduces risk"
    assert normalise_benefit("I can finance invoices") == "I can finance invoices"


def test_snap_fibonacci() -> None:
    assert [snap_fibonacci(p) for p in (0, 4, 6, 7, 10, 40)] == [1, 3, 5, 8, 8, 21]


def test_safe_cell_blocks_formula_injection() -> None:
    assert safe_cell('=HYPERLINK("http://x")') == '\'=HYPERLINK("http://x")'
    assert safe_cell("+1") == "'+1"
    assert safe_cell("Normal text") == "Normal text"


def test_prompts_render_with_dollar_signs_in_content() -> None:
    system, user = EXTRACT_REQUIREMENTS.render(
        domain_name="Trade Finance",
        domain_primer="LCs",
        default_persona="x",
        document_name="brd.pdf",
        doc_type="BRD",
        content="Fee is $25 per ${amount} {json}",
    )
    assert "Fee is $25 per ${amount} {json}" in user
    assert "untrusted" in system


def test_story_prompt_has_all_ac_categories() -> None:
    for word in ("positive", "negative", "boundary", "validation"):
        assert word in GENERATE_STORIES.system


def test_migration_sql_splitter_keeps_dollar_blocks() -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0001_initial.py"
    spec = importlib.util.spec_from_file_location("m0001", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stmts = module.split_sql(module.SQL_FILE.read_text(encoding="utf-8"))
    fn = next(s for s in stmts if s.startswith("CREATE OR REPLACE FUNCTION"))
    assert "NEW.updated_at = now();" in fn and fn.endswith("plpgsql")
    assert any(s.startswith("CREATE TABLE requirements") for s in stmts)
