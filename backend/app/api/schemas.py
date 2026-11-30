import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Domain = Literal[
    "trade_finance",
    "payments",
    "corporate_banking",
    "treasury",
    "digital_channels",
    "retail_banking",
    "other",
]
DocType = Literal["brd", "frd", "srs", "process", "manual", "spec", "change_request", "other"]
Priority = Literal["critical", "high", "medium", "low"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ projects
PROJECT_KEY_PATTERN = r"^[A-Z0-9]{2,8}$"


class ProjectCreate(BaseModel):
    key: str = Field(
        pattern=PROJECT_KEY_PATTERN,
        examples=["ONB01"],
        description="Project code: 2-8 letters and/or digits (stored upper-case), e.g. ONB01",
    )

    @field_validator("key", mode="before")
    @classmethod
    def _normalise_key(cls, value: object) -> object:
        # Accept 'onb01' or ' ONB01 ' from clients; the stored key is always upper-case.
        return value.strip().upper() if isinstance(value, str) else value

    name: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=4000)
    domain: Domain = "corporate_banking"
    default_persona: str = Field(default="Corporate Banking User", max_length=120)


class ProjectOut(ORM):
    id: uuid.UUID
    key: str
    name: str
    description: str
    domain: str
    default_persona: str
    created_at: datetime


class ProjectStats(BaseModel):
    documents: int
    requirements: dict[str, int]
    stories: int
    acceptance_criteria: int
    test_cases: int
    open_gaps: int
    average_review_score: float | None


# ------------------------------------------------------------------ documents
class DocumentOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    doc_type: str
    status: str
    error: str | None
    page_count: int | None
    image_count: int | None = None  # None: images not extracted yet (document parsed before screens existed)
    source_url: str | None = None
    created_at: datetime


class ImportUrlRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048, examples=["https://example.com/requirements.pdf"])
    doc_type: DocType = "brd"
    auto_extract: bool = True


class SectionOut(ORM):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    order_index: int
    number: str | None
    title: str
    level: int
    section_type: str
    content: str
    page_start: int | None
    page_end: int | None
    table_count: int


class UploadResponse(BaseModel):
    document: DocumentOut
    job_id: uuid.UUID


# ------------------------------------------------------------------ jobs
class JobOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    kind: str
    status: str
    progress: int
    message: str
    error: str | None
    result: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobAccepted(BaseModel):
    job_id: uuid.UUID
    status: str = "queued"


# ------------------------------------------------------------------ requirements
class RequirementOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID | None
    section_id: uuid.UUID | None
    parent_id: uuid.UUID | None
    req_key: str
    req_type: str
    title: str
    description: str
    priority: str
    rationale: str
    source_ref: str
    source_quote: str
    confidence: float
    status: str
    updated_at: datetime


class RequirementUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = None
    priority: Priority | None = None
    status: Literal["draft", "approved", "rejected"] | None = None
    parent_id: uuid.UUID | None = None


# ------------------------------------------------------------------ stories
class CriterionOut(ORM):
    id: uuid.UUID
    ac_key: str
    category: str
    given: str
    when: str
    then: str


class StoryOut(ORM):
    id: uuid.UUID
    requirement_id: uuid.UUID | None
    story_key: str
    title: str
    persona: str
    goal: str
    benefit: str
    narrative: str
    description: str
    business_value: str
    story_points: int
    priority: str
    definition_of_done: list[str]
    status: str
    review_score: int | None
    criteria: list[CriterionOut]
    created_at: datetime
    updated_at: datetime


class StoryUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    persona: str | None = Field(default=None, max_length=200)
    goal: str | None = None
    benefit: str | None = None
    description: str | None = None
    story_points: Literal[1, 2, 3, 5, 8, 13, 21] | None = None
    priority: Priority | None = None
    status: Literal["draft", "ready", "approved", "rejected"] | None = None
    definition_of_done: list[str] | None = None


class ScreenOut(ORM):
    id: uuid.UUID
    width: int
    height: int
    page: int | None
    alt_text: str


class StoryScreensOut(BaseModel):
    """Screens from the document section the story's requirement came from. `primary` are those placed with the
    requirement's own scenario; `other` are the rest of that section's screens."""

    document_id: uuid.UUID | None = None
    document_name: str | None = None
    section_title: str | None = None
    primary: list[ScreenOut] = []
    other: list[ScreenOut] = []
    pending: bool = False  # the source document's images have not been extracted yet


class GenerateStoriesRequest(BaseModel):
    requirement_ids: list[uuid.UUID] | None = None
    include_non_functional: bool = False
    regenerate: bool = False


class GenerateTestsRequest(BaseModel):
    story_ids: list[uuid.UUID] | None = None
    regenerate: bool = False


class ReviewRequest(BaseModel):
    story_ids: list[uuid.UUID] | None = None


class RefineStoryRequest(BaseModel):
    """Review recommendations to build into the story (as shown in the review), plus an optional instruction."""

    recommendations: list[str] = Field(default_factory=list, max_length=10)
    instruction: str = Field(default="", max_length=2000)


class ReviewFindingOut(BaseModel):
    type: str  # duplicate | ambiguity | risk | missing_validation | missing_exception_handling | ...
    severity: Literal["high", "medium", "low"]
    title: str
    description: str
    confidence: int | None  # 0-100; None for deterministic rule checks
    related_keys: list[str] = []
    source: Literal["ai", "rule"] = "ai"


class ClarificationQuestionOut(BaseModel):
    category: str
    question: str
    why_it_matters: str = ""


class ReadinessOut(BaseModel):
    status: Literal["ready", "needs_clarification", "high_risk"]
    label: str
    reasons: list[str]


class StoryReviewOut(BaseModel):
    id: uuid.UUID
    story_id: uuid.UUID
    invest: dict[str, int]
    completeness: int
    clarity: int
    testability: int
    consistency: int
    overall_score: int
    duplicate_of: str | None
    issues: list[str]
    suggestions: list[str]  # recommendations, "<what it addresses>: <action>"
    findings: list[ReviewFindingOut]
    clarification_questions: list[ClarificationQuestionOut]
    assistant: bool  # False for reviews created before findings/questions existed
    readiness: ReadinessOut
    created_at: datetime


# ------------------------------------------------------------------ tests & gaps
class TestCaseOut(ORM):
    __test__ = False
    id: uuid.UUID
    story_id: uuid.UUID
    tc_key: str
    test_type: str
    scenario: str
    precondition: str
    steps: list[str]
    expected_result: str
    priority: str
    status: str
    criteria_keys: list[str] = []


class TestCaseUpdate(BaseModel):
    __test__ = False
    status: Literal["not_run", "passed", "failed", "blocked"]


class GapOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID | None
    gap_key: str
    gap_type: str
    title: str
    question: str
    evidence: str
    severity: str
    related_requirement_keys: list[str]
    status: str


class GapUpdate(BaseModel):
    status: Literal["open", "resolved", "dismissed"]


# ------------------------------------------------------------------ exports
class RtmRowOut(BaseModel):
    business_requirement: str
    functional_requirement: str
    requirement_type: str
    user_story: str
    acceptance_criterion: str
    ac_category: str
    test_case: str
    test_type: str
    status: str


class RtmOut(BaseModel):
    summary: dict[str, float | int]
    rows: list[RtmRowOut]


class DiagramOut(BaseModel):
    kind: str
    mermaid: str
