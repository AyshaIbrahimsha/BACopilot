import os
import re
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="bac-test-"))
os.environ.update(
    {
        "BAC_ENV": "test",
        "BAC_AUTH_DISABLED": "true",
        "BAC_DATABASE_URL": f"sqlite+aiosqlite:///{(_TMP / 'test.db').as_posix()}",
        "BAC_STORAGE_BACKEND": "local",
        "BAC_LOCAL_STORAGE_PATH": str(_TMP / "uploads"),
        "BAC_LLM_CONCURRENCY": "2",
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.db.models import Base  # noqa: E402
from app.db.session import get_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services.llm.base import LLMResult  # noqa: E402
from app.services.llm.router import LLMRouter, get_llm_router  # noqa: E402
from app.services.llm.schemas import (  # noqa: E402
    ClarificationQuestion,
    ExtractedRequirement,
    ExtractionResult,
    GapAnalysisResult,
    GeneratedCriterion,
    GeneratedGap,
    GeneratedStory,
    GeneratedTestCase,
    InvestScores,
    LinkingResult,
    RefinedCriterion,
    RefinedStory,
    RequirementLink,
    ReviewFinding,
    ReviewRecommendation,
    ReviewResult,
    StoryGenerationResult,
    StoryReviewItem,
    TestCaseGenerationResult,
)


def _extraction(user: str) -> ExtractionResult:
    def req(t: str, title: str, desc: str, prio: str = "high") -> ExtractedRequirement:
        return ExtractedRequirement(
            req_type=t,
            title=title,
            description=desc,
            priority=prio,  # type: ignore[arg-type]
            rationale="Stated in BRD",
            source_section="3.1",
            source_quote=desc[:60],
            confidence=0.92,
        )

    return ExtractionResult(
        requirements=[
            req("business", "Faster invoice financing", "Reduce financing turnaround to one business day"),
            req(
                "functional", "Upload invoices", "System shall allow invoice upload in PDF format up to 20MB"
            ),
            req("functional", "Upload invoices", "duplicate that must be de-duplicated"),
            req("functional", "Track financing request status", "Customer can view status of each request"),
            req("business_rule", "Financing cap", "Financing is limited to 80% of invoice value", "critical"),
        ]
    )


def _linking(user: str) -> LinkingResult:
    br = re.findall(r"\bBR-\d+", user)
    children = sorted(set(re.findall(r"\b(?:FR|RUL)-\d+", user)))
    return LinkingResult(
        links=[RequirementLink(child_key=c, parent_key=br[0]) for c in children] if br else []
    )


def _stories(user: str) -> StoryGenerationResult:
    title = re.search(r"Title: (.+)", user).group(1)  # type: ignore[union-attr]
    return StoryGenerationResult(
        stories=[
            GeneratedStory(
                title=title,
                persona="Corporate Banking Maker",
                goal="to upload invoices",
                benefit="I can initiate invoice financing",
                description="Upload flow",
                business_value="Faster funding",
                story_points=4,
                priority="high",
                acceptance_criteria=[
                    GeneratedCriterion(
                        category="positive",
                        given="a valid 5MB PDF",
                        when="I upload it",
                        then="it is accepted",
                    ),
                    GeneratedCriterion(
                        category="negative",
                        given="a DOCX file",
                        when="I upload it",
                        then="I see a format error",
                    ),
                    GeneratedCriterion(
                        category="boundary",
                        given="a 20.1MB PDF",
                        when="I upload it",
                        then="I see a size error",
                    ),
                    GeneratedCriterion(
                        category="validation",
                        given="an empty file",
                        when="I upload it",
                        then="it is rejected",
                    ),
                ],
                definition_of_done=["Code reviewed", "AC automated"],
            )
        ]
    )


def _tests(user: str) -> TestCaseGenerationResult:
    keys = re.findall(r"US-\d+\.AC\d+", user)
    return TestCaseGenerationResult(
        test_cases=[
            GeneratedTestCase(
                test_type="negative" if i % 2 else "functional",
                scenario=f"Verify {k}",
                precondition="User logged in",
                steps=["Open upload", "Select file", "Submit"],
                expected_result="As per AC",
                priority="high",
                covers_criteria=[k],
            )
            for i, k in enumerate(keys[:3])
        ]
    )  # leave one AC uncovered on purpose


def _gaps(user: str) -> GapAnalysisResult:
    return GapAnalysisResult(
        gaps=[
            GeneratedGap(
                gap_type="missing_exception_handling",
                title="Upload processing failure",
                question="How should the system behave when uploaded document processing fails?",
                evidence="No requirement found",
                severity="high",
                related_requirement_keys=["FR-001", "FR-999"],
            )
        ]
    )


def _review(user: str) -> ReviewResult:
    return ReviewResult(
        reviews=[
            StoryReviewItem(
                story_key=k,
                invest=InvestScores(
                    independent=8, negotiable=8, valuable=9, estimable=8, small=7, testable=9
                ),
                completeness=8,
                clarity=7,
                testability=9,
                consistency=8,
                duplicate_of="US-001" if k == "US-002" else None,
                findings=[
                    ReviewFinding(
                        finding_type="missing_exception_handling",
                        severity="medium",
                        title="Upload failure not handled",
                        description="No behaviour defined when virus scanning is unavailable",
                        confidence=140,  # clamped to 100
                        related_keys=["FR-001", "FR-999"],  # FR-999 does not exist and is dropped
                    ),
                    ReviewFinding(
                        finding_type="ambiguity",
                        severity="low",
                        title="Persona could be more specific",
                        description="Name the maker role",
                        confidence=60,
                        related_keys=[],
                    ),
                ],
                clarification_questions=[
                    ClarificationQuestion(
                        category="error_handling",
                        question="What happens when the virus scanner is unavailable?",
                        why_it_matters="Uploads may be blocked or unsafe files accepted",
                    ),
                    ClarificationQuestion(
                        category="validation", question="  ", why_it_matters="blank questions are dropped"
                    ),
                ],
                recommendations=[
                    ReviewRecommendation(
                        addresses="Small 7/10", action="Split bulk upload into its own story"
                    ),
                ],
            )
            for k in re.findall(r"\[(US-\d+)\]", user)
        ]
    )


def _refine(user: str) -> RefinedStory:
    """Revises AC1, keeps the middle ones, drops the last and adds one new criterion."""
    keys = re.findall(r"\b(US-\d+\.AC\d+)\b", user.split("<recommendations>")[0])
    criteria = [
        RefinedCriterion(
            existing_key=keys[0],
            category="positive",
            given="a valid 5MB PDF",
            when="I upload it",
            then="it is accepted within 3 seconds",
        )
    ]
    criteria += [
        RefinedCriterion(
            existing_key=k, category="negative", given="a DOCX file", when="I upload it", then="error"
        )
        for k in keys[1:-1]
    ]
    criteria.append(
        RefinedCriterion(
            existing_key=None,
            category="validation",
            given="a password-protected PDF",
            when="I upload it",
            then="I see 'Protected files are not supported'",
        )
    )
    return RefinedStory(
        title="Upload invoices (refined)",
        persona="Corporate Banking Maker",
        goal="I want to upload invoices.",
        benefit="So that I can initiate invoice financing.",
        description="Upload flow.\nOpen question: confirm the virus-scan timeout.",
        business_value="Faster funding",
        story_points=4,
        priority="high",
        acceptance_criteria=criteria,
        definition_of_done=["Code reviewed", "AC automated"],
        change_summary=["Made AC1 measurable (Clarity)", "Added protected-PDF validation"],
    )


FIXTURES = {
    ExtractionResult: _extraction,
    LinkingResult: _linking,
    StoryGenerationResult: _stories,
    TestCaseGenerationResult: _tests,
    GapAnalysisResult: _gaps,
    ReviewResult: _review,
    RefinedStory: _refine,
}


class FakeProvider:
    name = "fake"

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def generate_structured(self, *, system: str, user: str, schema):  # type: ignore[no-untyped-def]
        assert "untrusted" in system  # every prompt carries the injection guardrail
        self.calls.append(schema.__name__)
        return LLMResult(
            parsed=FIXTURES[schema](user),
            provider="fake",
            model="fake-1",
            input_tokens=100,
            output_tokens=50,
            latency_ms=5,
        )


@pytest.fixture
def fake_llm() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
async def client(fake_llm: FakeProvider) -> AsyncIterator[httpx.AsyncClient]:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)  # idempotent (checkfirst)
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter([fake_llm])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    # Pooled aiosqlite connections are bound to this test's event loop.
    await engine.dispose()
