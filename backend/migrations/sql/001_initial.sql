-- BA Copilot - initial schema (PostgreSQL 16)
-- Applied by Alembic revision 0001. Keep in sync with app/db/models.py.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ------------------------------------------------------------------ identity & projects
CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entra_oid     varchar(64)  NOT NULL UNIQUE,
    email         varchar(320) NOT NULL,
    display_name  varchar(200) NOT NULL,
    created_at    timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE projects (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Key rule tightened to 2-8 letters/digits in revision 0002.
    key              varchar(10)  NOT NULL UNIQUE CONSTRAINT projects_key_check CHECK (key ~ '^[A-Z][A-Z0-9]{1,9}$'),
    name             varchar(200) NOT NULL,
    description      text         NOT NULL DEFAULT '',
    domain           varchar(40)  NOT NULL DEFAULT 'corporate_banking'
                     CHECK (domain IN ('trade_finance','payments','corporate_banking','treasury',
                                       'digital_channels','retail_banking','other')),
    default_persona  varchar(120) NOT NULL DEFAULT 'Corporate Banking User',
    created_by       uuid NOT NULL REFERENCES users(id),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_projects_updated BEFORE UPDATE ON projects FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE project_members (
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role        varchar(20) NOT NULL DEFAULT 'editor' CHECK (role IN ('viewer','editor','owner')),
    PRIMARY KEY (project_id, user_id)
);
CREATE INDEX ix_project_members_user ON project_members(user_id);

CREATE TABLE key_sequences (
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    prefix      varchar(10) NOT NULL,
    next_value  integer NOT NULL DEFAULT 1,
    PRIMARY KEY (project_id, prefix)
);

-- ------------------------------------------------------------------ operations (jobs first: referenced below)
CREATE TABLE jobs (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id   uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind         varchar(40) NOT NULL,
    status       varchar(20) NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued','running','succeeded','failed')),
    progress     integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    message      text NOT NULL DEFAULT '',
    error        text,
    params       jsonb NOT NULL DEFAULT '{}'::jsonb,
    result       jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by   uuid NOT NULL REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    started_at   timestamptz,
    finished_at  timestamptz
);
CREATE INDEX ix_jobs_project ON jobs(project_id, created_at DESC);
CREATE INDEX ix_jobs_active ON jobs(status) WHERE status IN ('queued','running');

-- ------------------------------------------------------------------ documents
CREATE TABLE documents (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    filename      varchar(255) NOT NULL,
    content_type  varchar(120) NOT NULL,
    size_bytes    integer NOT NULL CHECK (size_bytes > 0),
    sha256        char(64) NOT NULL,
    storage_uri   varchar(1024) NOT NULL,
    doc_type      varchar(20) NOT NULL DEFAULT 'brd'
                  CHECK (doc_type IN ('brd','frd','srs','process','manual','spec','change_request','other')),
    status        varchar(20) NOT NULL DEFAULT 'uploaded'
                  CHECK (status IN ('uploaded','parsing','parsed','extracting','extracted','failed')),
    error         text,
    page_count    integer,
    uploaded_by   uuid NOT NULL REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_documents_project_sha UNIQUE (project_id, sha256)
);
CREATE INDEX ix_documents_project ON documents(project_id);
CREATE TRIGGER trg_documents_updated BEFORE UPDATE ON documents FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE document_sections (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id   uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    parent_id     uuid REFERENCES document_sections(id) ON DELETE CASCADE,
    order_index   integer NOT NULL,
    number        varchar(40),
    title         varchar(500) NOT NULL,
    level         integer NOT NULL DEFAULT 1,
    section_type  varchar(40) NOT NULL DEFAULT 'other',
    content       text NOT NULL DEFAULT '',
    page_start    integer,
    page_end      integer,
    table_count   integer NOT NULL DEFAULT 0
);
CREATE INDEX ix_sections_document ON document_sections(document_id, order_index);

-- ------------------------------------------------------------------ requirements → stories → AC → tests
CREATE TABLE requirements (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    document_id   uuid REFERENCES documents(id) ON DELETE SET NULL,
    section_id    uuid REFERENCES document_sections(id) ON DELETE SET NULL,
    parent_id     uuid REFERENCES requirements(id) ON DELETE SET NULL,
    req_key       varchar(20) NOT NULL,
    req_type      varchar(30) NOT NULL
                  CHECK (req_type IN ('business','functional','non_functional','business_rule',
                                      'dependency','assumption','constraint','regulatory')),
    title         varchar(300) NOT NULL,
    description   text NOT NULL,
    priority      varchar(10) NOT NULL DEFAULT 'medium' CHECK (priority IN ('critical','high','medium','low')),
    rationale     text NOT NULL DEFAULT '',
    source_ref    varchar(80) NOT NULL DEFAULT '',
    source_quote  text NOT NULL DEFAULT '',
    confidence    double precision NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 1),
    status        varchar(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','rejected')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_requirements_key UNIQUE (project_id, req_key)
);
CREATE INDEX ix_requirements_project_type ON requirements(project_id, req_type);
CREATE INDEX ix_requirements_parent ON requirements(parent_id);
CREATE TRIGGER trg_requirements_updated BEFORE UPDATE ON requirements FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE user_stories (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id          uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    requirement_id      uuid REFERENCES requirements(id) ON DELETE SET NULL,
    story_key           varchar(20) NOT NULL,
    title               varchar(300) NOT NULL,
    persona             varchar(200) NOT NULL,
    goal                text NOT NULL,
    benefit             text NOT NULL,
    description         text NOT NULL DEFAULT '',
    business_value      text NOT NULL DEFAULT '',
    story_points        integer NOT NULL DEFAULT 3 CHECK (story_points IN (1,2,3,5,8,13,21)),
    priority            varchar(10) NOT NULL DEFAULT 'medium' CHECK (priority IN ('critical','high','medium','low')),
    definition_of_done  jsonb NOT NULL DEFAULT '[]'::jsonb,
    status              varchar(20) NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft','ready','approved','exported','rejected')),
    review_score        integer CHECK (review_score BETWEEN 0 AND 100),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_stories_key UNIQUE (project_id, story_key)
);
CREATE INDEX ix_stories_project ON user_stories(project_id);
CREATE INDEX ix_stories_requirement ON user_stories(requirement_id);
CREATE TRIGGER trg_stories_updated BEFORE UPDATE ON user_stories FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE acceptance_criteria (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    story_id     uuid NOT NULL REFERENCES user_stories(id) ON DELETE CASCADE,
    ac_key       varchar(30) NOT NULL,
    category     varchar(20) NOT NULL CHECK (category IN ('positive','negative','boundary','validation')),
    given        text NOT NULL,
    "when"       text NOT NULL,
    "then"       text NOT NULL,
    order_index  integer NOT NULL DEFAULT 0
);
CREATE INDEX ix_ac_story ON acceptance_criteria(story_id, order_index);

CREATE TABLE test_cases (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id       uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    story_id         uuid NOT NULL REFERENCES user_stories(id) ON DELETE CASCADE,
    tc_key           varchar(20) NOT NULL,
    test_type        varchar(20) NOT NULL
                     CHECK (test_type IN ('functional','integration','negative','regression','uat')),
    scenario         text NOT NULL,
    precondition     text NOT NULL DEFAULT '',
    steps            jsonb NOT NULL DEFAULT '[]'::jsonb,
    expected_result  text NOT NULL,
    priority         varchar(10) NOT NULL DEFAULT 'medium' CHECK (priority IN ('critical','high','medium','low')),
    status           varchar(20) NOT NULL DEFAULT 'not_run'
                     CHECK (status IN ('not_run','passed','failed','blocked')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_test_cases_key UNIQUE (project_id, tc_key)
);
CREATE INDEX ix_test_cases_story ON test_cases(story_id);
CREATE TRIGGER trg_test_cases_updated BEFORE UPDATE ON test_cases FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE test_case_criteria (
    test_case_id  uuid NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    criterion_id  uuid NOT NULL REFERENCES acceptance_criteria(id) ON DELETE CASCADE,
    PRIMARY KEY (test_case_id, criterion_id)
);
CREATE INDEX ix_tcc_criterion ON test_case_criteria(criterion_id);

-- ------------------------------------------------------------------ analysis
CREATE TABLE gaps (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id                uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    document_id               uuid REFERENCES documents(id) ON DELETE CASCADE,
    gap_key                   varchar(20) NOT NULL,
    gap_type                  varchar(40) NOT NULL
                              CHECK (gap_type IN ('missing_requirement','ambiguity','contradiction',
                                                  'incomplete_workflow','missing_exception_handling')),
    title                     varchar(300) NOT NULL,
    question                  text NOT NULL,
    evidence                  text NOT NULL DEFAULT '',
    severity                  varchar(10) NOT NULL DEFAULT 'medium' CHECK (severity IN ('high','medium','low')),
    related_requirement_keys  jsonb NOT NULL DEFAULT '[]'::jsonb,
    status                    varchar(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
    created_at                timestamptz NOT NULL DEFAULT now(),
    updated_at                timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_gaps_project ON gaps(project_id, status);

CREATE TABLE story_reviews (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    story_id       uuid NOT NULL REFERENCES user_stories(id) ON DELETE CASCADE,
    job_id         uuid REFERENCES jobs(id) ON DELETE SET NULL,
    invest         jsonb NOT NULL DEFAULT '{}'::jsonb,
    completeness   integer NOT NULL,
    clarity        integer NOT NULL,
    testability    integer NOT NULL,
    consistency    integer NOT NULL,
    overall_score  integer NOT NULL CHECK (overall_score BETWEEN 0 AND 100),
    duplicate_of   varchar(20),
    issues         jsonb NOT NULL DEFAULT '[]'::jsonb,
    suggestions    jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_story_reviews_story ON story_reviews(story_id, created_at DESC);

CREATE TABLE llm_calls (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id          uuid REFERENCES jobs(id) ON DELETE SET NULL,
    provider        varchar(30) NOT NULL,
    model           varchar(80) NOT NULL,
    prompt_name     varchar(60) NOT NULL,
    prompt_version  varchar(20) NOT NULL,
    input_tokens    integer NOT NULL DEFAULT 0,
    output_tokens   integer NOT NULL DEFAULT 0,
    latency_ms      integer NOT NULL DEFAULT 0,
    success         boolean NOT NULL DEFAULT true,
    error           text,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_llm_calls_job ON llm_calls(job_id);
CREATE INDEX ix_llm_calls_created ON llm_calls(created_at);

CREATE TABLE audit_events (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid REFERENCES users(id),
    project_id   uuid REFERENCES projects(id) ON DELETE CASCADE,
    action       varchar(60) NOT NULL,
    entity_type  varchar(40) NOT NULL,
    entity_id    varchar(64) NOT NULL,
    details      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_project ON audit_events(project_id, created_at DESC);

-- Audit rows are append-only for the application role.
-- (Run as the migration owner; app connects as bacopilot_app.)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bacopilot_app') THEN
        REVOKE UPDATE, DELETE ON audit_events FROM bacopilot_app;
    END IF;
END $$;
