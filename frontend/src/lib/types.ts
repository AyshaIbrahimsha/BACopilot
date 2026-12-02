export type Domain =
  | "trade_finance"
  | "payments"
  | "corporate_banking"
  | "treasury"
  | "digital_channels"
  | "retail_banking"
  | "other";

export type Priority = "critical" | "high" | "medium" | "low";

export interface Project {
  id: string;
  key: string;
  name: string;
  description: string;
  domain: Domain;
  default_persona: string;
  created_at: string;
}

export interface ProjectStats {
  documents: number;
  requirements: Record<string, number>;
  stories: number;
  acceptance_criteria: number;
  test_cases: number;
  open_gaps: number;
  average_review_score: number | null;
}

export type DocumentStatus = "uploaded" | "parsing" | "parsed" | "extracting" | "extracted" | "failed";

export interface DocumentInfo {
  id: string;
  project_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  doc_type: string;
  status: DocumentStatus;
  error: string | null;
  page_count: number | null;
  image_count: number | null; // null: screens/images not extracted yet
  source_url: string | null;
  created_at: string;
}

export interface Screen {
  id: string;
  width: number;
  height: number;
  page: number | null;
  alt_text: string;
}

export interface StoryScreens {
  document_id: string | null;
  document_name: string | null;
  section_title: string | null;
  primary: Screen[]; // screens placed with the requirement's own scenario
  other: Screen[]; // the rest of that section's screens
  pending: boolean; // the source document's images have not been extracted yet
}

export interface Section {
  id: string;
  parent_id: string | null;
  order_index: number;
  number: string | null;
  title: string;
  level: number;
  section_type: string;
  content: string;
  page_start: number | null;
  page_end: number | null;
  table_count: number;
}

export interface Job {
  id: string;
  project_id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: number;
  message: string;
  error: string | null;
  result: Record<string, unknown>;
  created_at: string;
  finished_at: string | null;
}

export interface Requirement {
  id: string;
  document_id: string | null;
  parent_id: string | null;
  req_key: string;
  req_type: string;
  title: string;
  description: string;
  priority: Priority;
  rationale: string;
  source_ref: string;
  source_quote: string;
  confidence: number;
  status: "draft" | "approved" | "rejected";
}

export interface Criterion {
  id: string;
  ac_key: string;
  category: "positive" | "negative" | "boundary" | "validation";
  given: string;
  when: string;
  then: string;
}

export interface Story {
  id: string;
  requirement_id: string | null;
  story_key: string;
  title: string;
  persona: string;
  goal: string;
  benefit: string;
  narrative: string;
  description: string;
  business_value: string;
  story_points: number;
  priority: Priority;
  definition_of_done: string[];
  status: string;
  review_score: number | null;
  criteria: Criterion[];
  created_at: string;
  updated_at: string;
}

export type Severity = "high" | "medium" | "low";

export interface ReviewFinding {
  type: string; // duplicate | ambiguity | risk | missing_validation | missing_exception_handling | ...
  severity: Severity;
  title: string;
  description: string;
  confidence: number | null; // 0-100; null for deterministic rule checks
  related_keys: string[];
  source: "ai" | "rule";
}

export interface ClarificationQuestion {
  category: string;
  question: string;
  why_it_matters: string;
}

export interface Readiness {
  status: "ready" | "needs_clarification" | "high_risk";
  label: string;
  reasons: string[];
}

export interface StoryReview {
  id: string;
  invest: Record<string, number>;
  completeness: number;
  clarity: number;
  testability: number;
  consistency: number;
  overall_score: number;
  duplicate_of: string | null;
  issues: string[];
  suggestions: string[]; // "<what it addresses>: <action>"
  findings: ReviewFinding[];
  clarification_questions: ClarificationQuestion[];
  assistant: boolean; // false for reviews created before findings/questions existed
  readiness: Readiness;
  created_at: string;
}

export interface TestCase {
  id: string;
  story_id: string;
  tc_key: string;
  test_type: string;
  scenario: string;
  precondition: string;
  steps: string[];
  expected_result: string;
  priority: Priority;
  status: "not_run" | "passed" | "failed" | "blocked";
  criteria_keys: string[];
}

export interface Gap {
  id: string;
  document_id: string | null;
  gap_key: string;
  gap_type: string;
  title: string;
  question: string;
  evidence: string;
  severity: "high" | "medium" | "low";
  related_requirement_keys: string[];
  status: "open" | "resolved" | "dismissed";
}

export interface RtmRow {
  business_requirement: string;
  functional_requirement: string;
  requirement_type: string;
  user_story: string;
  acceptance_criterion: string;
  ac_category: string;
  test_case: string;
  test_type: string;
  status: string;
}

export interface Rtm {
  summary: Record<string, number>;
  rows: RtmRow[];
}
