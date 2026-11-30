"""Structured-output contracts. Kept constraint-free (no min/max) so every provider's JSON-schema mode accepts
them; numeric ranges are clamped in code after parsing."""

from typing import Literal

from pydantic import BaseModel

ReqType = Literal[
    "business",
    "functional",
    "non_functional",
    "business_rule",
    "dependency",
    "assumption",
    "constraint",
    "regulatory",
]
Priority = Literal["critical", "high", "medium", "low"]


# ---------------------------------------------------------------- Module 2: requirement extraction
class ExtractedRequirement(BaseModel):
    req_type: ReqType
    title: str
    description: str
    priority: Priority
    rationale: str
    source_section: str  # section number or title the requirement came from
    source_quote: str  # verbatim supporting text
    confidence: float  # 0..1


class ExtractionResult(BaseModel):
    requirements: list[ExtractedRequirement]


class RequirementLink(BaseModel):
    child_key: str
    parent_key: str


class LinkingResult(BaseModel):
    links: list[RequirementLink]


# ---------------------------------------------------------------- Modules 3+4: stories & acceptance criteria
class GeneratedCriterion(BaseModel):
    category: Literal["positive", "negative", "boundary", "validation"]
    given: str
    when: str
    then: str


class GeneratedStory(BaseModel):
    title: str
    persona: str
    goal: str
    benefit: str
    description: str
    business_value: str
    story_points: int
    priority: Priority
    acceptance_criteria: list[GeneratedCriterion]
    definition_of_done: list[str]


class StoryGenerationResult(BaseModel):
    stories: list[GeneratedStory]


class RefinedCriterion(BaseModel):
    existing_key: str | None  # AC key this criterion revises or keeps (e.g. "US-001.AC2"); null when new
    category: Literal["positive", "negative", "boundary", "validation"]
    given: str
    when: str
    then: str


class RefinedStory(BaseModel):
    """The whole story after applying review recommendations."""

    title: str
    persona: str
    goal: str
    benefit: str
    description: str
    business_value: str
    story_points: int
    priority: Priority
    acceptance_criteria: list[RefinedCriterion]
    definition_of_done: list[str]
    change_summary: list[str]  # what was changed and which recommendation each change addresses


# ---------------------------------------------------------------- Module 5: test cases
class GeneratedTestCase(BaseModel):
    test_type: Literal["functional", "integration", "negative", "regression", "uat"]
    scenario: str
    precondition: str
    steps: list[str]
    expected_result: str
    priority: Priority
    covers_criteria: list[str]  # AC keys, e.g. "AC-US-001.2"


class TestCaseGenerationResult(BaseModel):
    test_cases: list[GeneratedTestCase]


# ---------------------------------------------------------------- Module 6: gap analysis
class GeneratedGap(BaseModel):
    gap_type: Literal[
        "missing_requirement",
        "ambiguity",
        "contradiction",
        "incomplete_workflow",
        "missing_exception_handling",
    ]
    title: str
    question: str
    evidence: str
    severity: Literal["high", "medium", "low"]
    related_requirement_keys: list[str]


class GapAnalysisResult(BaseModel):
    gaps: list[GeneratedGap]


# ---------------------------------------------------------------- Module 12: AI reviewer
class InvestScores(BaseModel):
    independent: int
    negotiable: int
    valuable: int
    estimable: int
    small: int
    testable: int


FindingType = Literal[
    "duplicate",
    "ambiguity",
    "risk",
    "missing_validation",
    "missing_exception_handling",
    "missing_business_rule",
    "contradiction",
]
QuestionCategory = Literal[
    "business_rule",
    "validation",
    "error_handling",
    "exception_flow",
    "compliance",
    "role_authorization",
    "performance",
    "data_requirement",
]


class ReviewFinding(BaseModel):
    finding_type: FindingType
    severity: Literal["high", "medium", "low"]
    title: str
    description: str
    confidence: int  # 0..100
    related_keys: list[str]  # story or requirement keys, e.g. US-042, RUL-003


class ClarificationQuestion(BaseModel):
    category: QuestionCategory
    question: str
    why_it_matters: str


class ReviewRecommendation(BaseModel):
    addresses: str  # what it fixes: an INVEST/quality dimension, a finding, or a duplicate story
    action: str


class StoryReviewItem(BaseModel):
    story_key: str
    invest: InvestScores
    completeness: int
    clarity: int
    testability: int
    consistency: int
    duplicate_of: str | None
    findings: list[ReviewFinding]
    clarification_questions: list[ClarificationQuestion]
    recommendations: list[ReviewRecommendation]


class ReviewResult(BaseModel):
    reviews: list[StoryReviewItem]
