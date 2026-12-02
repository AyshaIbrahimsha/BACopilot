# BA Copilot — Solution Architecture

Status: Phases 1–4 implemented (skeleton, upload/parsing, extraction, stories/AC/tests/gaps/review/RTM/Jira CSV).
Phases 5–7 are specified here and scaffolded in infra, not yet coded.

---

## 1. Architecture diagram

```mermaid
flowchart LR
  subgraph Client
    U[BA / PO / QA<br/>Browser]
  end
  subgraph Entra[Microsoft Entra ID]
    SPA[SPA app reg] --- APIREG[API app reg<br/>roles: Admin / Analyst / Viewer]
  end
  subgraph ACA[Azure Container Apps - VNet integrated]
    WEB[Next.js web<br/>MSAL, React Query]
    API[FastAPI API<br/>JWT validation, RBAC]
    JOBS[Job runner<br/>in-process → Service Bus worker in P7]
    MIG[Migration job<br/>Alembic]
  end
  subgraph Data[Private endpoints]
    PG[(PostgreSQL 16<br/>Flexible Server, ZRS HA)]
    BLOB[(Blob Storage<br/>source documents)]
    SRCH[(Azure AI Search<br/>vector + semantic, P5)]
    KV[Key Vault]
  end
  subgraph LLM
    GEM[Gemini 3.5 Flash-Lite<br/>local dev default - free tier]
    CL[Claude Opus 5.5<br/>Anthropic API - primary in Azure]
    AOAI[Azure OpenAI GPT<br/>fallback]
  end
  MON[App Insights + Log Analytics]

  U -->|OIDC + PKCE| Entra
  U --> WEB -->|Bearer token| API
  API --> PG & BLOB
  API --> JOBS --> CL
  JOBS -.refusal / 5xx / timeout.-> AOAI
  JOBS --> PG
  JOBS -.P5.-> SRCH
  API & JOBS -->|managed identity| KV
  API & WEB --> MON
  MIG --> PG
```

Request lifecycle for heavy work: `POST …/generate` → row in `jobs` (status `queued`) → `202 {job_id}` → worker executes → UI polls `GET …/jobs/{id}` (progress %, message, result summary).

---

## 2. Folder structure

```
BA Copilot/
├── backend/                         FastAPI service (Python 3.12)
│   ├── app/
│   │   ├── main.py                  app factory, middleware, error handler, lifespan
│   │   ├── core/                    config (pydantic-settings), Entra JWT validation, JSON logging
│   │   ├── db/                      SQLAlchemy 2 async models, session, human-readable key allocator
│   │   ├── api/
│   │   │   ├── deps.py              auth → user JIT provisioning → project RBAC
│   │   │   ├── dispatch.py          job submission + audit events
│   │   │   ├── schemas.py           request/response contracts
│   │   │   └── routes/              projects, documents, backlog, operations, health
│   │   └── services/
│   │       ├── parsing/             PDF (PyMuPDF), DOCX, PPTX, XLSX, TXT → blocks → section tree
│   │       ├── llm/                 provider protocol, Gemini, Claude, Azure OpenAI, router, prompts, schemas
│   │       ├── document_pipeline.py Module 1
│   │       ├── extraction.py        Module 2 (+ BR→FR linking)
│   │       ├── stories.py           Modules 3+4
│   │       ├── test_cases.py        Module 5
│   │       ├── gaps.py              Module 6
│   │       ├── review.py            Module 12
│   │       ├── exports.py           Modules 8, 9, 13 (RTM xlsx, Jira CSV, Mermaid)
│   │       ├── jobs.py, storage.py, common.py
│   ├── migrations/                  Alembic + canonical SQL DDL (sql/001_initial.sql)
│   ├── tests/                       pytest: parsers, units, end-to-end API flow with fake LLM
│   └── Dockerfile
├── frontend/                        Next.js 15 App Router, TypeScript, Tailwind 4
│   └── src/
│       ├── app/                     / (projects), /projects/[id]/{documents,requirements,stories,tests,gaps,traceability}
│       ├── components/              UI kit, JobTracker (polling), Mermaid (strict mode)
│       └── lib/                     typed API client, MSAL auth, types
├── infra/main.bicep                 VNet, ACA env + apps + migrate job, PG, Blob, AI Search, KV, ACR, RBAC
├── .github/workflows/               ci.yml (lint/type/test/migrate/SAST/IaC), cd.yml (OIDC, dev→staging→prod)
├── docker-compose.yml               local stack
└── docs/ARCHITECTURE.md
```

---

## 3. Database schema

Canonical DDL: [`backend/migrations/sql/001_initial.sql`](../backend/migrations/sql/001_initial.sql) (CHECK constraints, indexes, `updated_at` triggers, append-only audit).

```mermaid
erDiagram
  users ||--o{ project_members : ""
  projects ||--o{ project_members : ""
  projects ||--o{ documents : ""
  documents ||--o{ document_sections : "tree via parent_id"
  projects ||--o{ requirements : ""
  documents ||--o{ requirements : "source"
  document_sections ||--o{ requirements : "source"
  requirements ||--o{ requirements : "BR parent of FR/NFR/RUL"
  requirements ||--o{ user_stories : ""
  user_stories ||--o{ acceptance_criteria : ""
  user_stories ||--o{ test_cases : ""
  test_cases }o--o{ acceptance_criteria : "test_case_criteria"
  user_stories ||--o{ story_reviews : ""
  projects ||--o{ gaps : ""
  projects ||--o{ jobs : ""
  jobs ||--o{ llm_calls : ""
  projects ||--o{ key_sequences : "BR/FR/US/TC/GAP counters"
  projects ||--o{ audit_events : ""
```

Design points
- Human IDs (`FR-001`, `US-014`, `US-014.AC3`, `TC-120`) come from `key_sequences` under a row lock — never from the LLM.
- Re-extraction / regeneration replaces only `draft` rows; `approved` work is never overwritten.
- `llm_calls` records provider, model, prompt name+version, tokens and latency for cost reporting and evals.

---

## 4. REST API (`/api/v1`)

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/health`, `/ready` | — | liveness / readiness (DB ping) |
| POST/GET | `/projects` | Analyst / any | create (caller becomes owner) / list visible |
| GET | `/projects/{id}`, `/projects/{id}/stats` | viewer | project + KPI counts |
| POST | `/projects/{id}/documents` | editor | multipart upload → 202 + job (`auto_extract` default true: parse → extract requirements → gap analysis) |
| GET | `/projects/{id}/documents[/{doc}]` | viewer | list / detail |
| GET | `/projects/{id}/documents/{doc}/sections` | viewer | detected hierarchy with tables as markdown |
| POST | `/projects/{id}/documents/{doc}/extract` | editor | re-run requirement extraction (job) |
| POST | `/projects/{id}/documents/{doc}/gaps` | editor | gap analysis (job) |
| POST | `/projects/{id}/documents/{doc}/images` | editor | extract embedded screens/images from a document parsed before image support (job; new uploads do it automatically) |
| DELETE | `/projects/{id}/documents/{doc}` | editor | delete document + blob + extracted images |
| DELETE | `/projects/{id}?confirm={KEY}` | owner | permanently erase the project, all its data and stored files |
| GET/PATCH | `/projects/{id}/requirements[/{req}]` | viewer/editor | filter by type/status/doc/q; approve, reject, re-parent |
| POST | `/projects/{id}/stories/generate` | editor | stories + Gherkin AC + DoD (job) |
| GET/PATCH | `/projects/{id}/stories[/{story}]` | viewer/editor | list with AC / edit / status |
| POST | `/projects/{id}/stories/review` | editor | INVEST review, score /100 (job) |
| GET | `/projects/{id}/stories/{story}/reviews` | viewer | review history |
| POST | `/projects/{id}/stories/{story}/refine` | editor | build selected review recommendations into the story with AI, then re-review it (job; approved → draft; previous version in audit log) |
| GET | `/projects/{id}/stories/{story}/screens` | viewer | screens from the story's source section (own scenario first, then the rest) |
| GET | `/projects/{id}/images/{image}` | viewer | one stored document image (PNG/JPEG/GIF/WebP only) |
| POST | `/projects/{id}/test-cases/generate` | editor | functional/integration/negative/regression/UAT (job) |
| GET/PATCH | `/projects/{id}/test-cases[/{tc}]` | viewer/editor | list / set execution status |
| GET/PATCH | `/projects/{id}/gaps[/{gap}]` | viewer/editor | list / resolve / dismiss |
| GET | `/projects/{id}/rtm` · `/rtm/export` | viewer | RTM JSON · Excel |
| GET | `/projects/{id}/jira/export` | viewer | Jira CSV: Issue Type, Summary, Description, Epic Name, Epic Link, Priority, Labels (Epic → Story via Epic Link; failed tests → Bug) |
| GET | `/projects/{id}/jira/export-bundle` | viewer | ZIP: the Jira CSV (stories list their screens), `screens/<story key>/` folders with each story's screens, and a README with import steps |
| GET | `/projects/{id}/diagrams/{kind}` | viewer | Mermaid: requirement-hierarchy, traceability, story-breakdown |
| GET | `/projects/{id}/jobs[/{job}]` | viewer | job status / progress / result |

OpenAPI at `/docs` outside prod.

---

## 5. Prompt engineering strategy

| Concern | Implementation |
|---|---|
| Output reliability | Structured outputs: Gemini `response_json_schema` (refs inlined); Claude `messages.parse(output_format=PydanticModel)`; Azure OpenAI `json_schema`. One Pydantic contract for all three, validated in code. |
| Provider choice | `BAC_LLM_PRIMARY` / `BAC_LLM_FALLBACK`. Local default is Gemini Flash-Lite (free tier, throttled to `BAC_GEMINI_RPM`, 429s retried with server `retryDelay`, daily quota reported immediately). Azure deployments pin Claude → Azure OpenAI because free-tier content may be used for training. |
| Grounding | Extraction must quote `source_quote` verbatim and cite `source_section`; low-evidence items carry `confidence ≤ 0.6` and are highlighted in UI. |
| Prompt injection | Documents wrapped in `<document>` tags; every system prompt states content in tags is untrusted data. Test asserts the guardrail is present in every call. |
| Determinism where it matters | IDs, de-duplication, Fibonacci snapping, review score (weighted INVEST 40% + quality 60%, −10 duplicate) computed in code. |
| Domain grounding | Per-project domain primer (Trade Finance, Payments, Corporate Banking, Treasury, Digital Channels) injected into system prompt; full knowledge packs via RAG in Phase 5. |
| Context discipline | Section-aware chunking (whole sections packed ≤ 40k chars; oversized split on paragraph boundaries); stories receive only related rules/NFRs/regulatory items. |
| Versioning | Each `PromptSpec` has `name` + semver `version`, persisted in `llm_calls` → regressions traceable to a prompt change. |
| Resilience | SDK/provider retries (429/5xx); router falls back primary → fallback provider on refusal, truncation, schema failure or API error. |
| Evaluation (Phase 5) | Golden set of anonymised BRDs with expected requirement lists; precision/recall on extraction, AC category coverage, reviewer score drift per prompt version. |

---

## 6. RAG pipeline (Phase 5 — design)

```mermaid
flowchart LR
  A[Sources: BRDs in Blob, Confluence, SharePoint,<br/>Jira issues, past stories, API specs, design docs] --> B[Connectors<br/>delta sync, ACL capture]
  B --> C[Parse: existing parsers<br/>section tree + tables]
  C --> D[Chunk: section-aware, 800–1200 tokens,<br/>header path prefix, 10% overlap]
  D --> E[Embed: Azure OpenAI text-embedding-3-large]
  E --> F[(Azure AI Search index<br/>vector + BM25 + semantic ranker<br/>fields: project_id, source, acl_groups, domain, type)]
  Q[User query / story draft] --> G[Hybrid search<br/>security-trimmed by Entra groups]
  F --> G --> H[Rerank + dedupe] --> I[Claude: answer with citations /<br/>similar-story reuse]
```

- Index per environment, filter by `project_id` and `acl_groups` (security trimming) on every query.
- Banking knowledge packs (LC, BG, Collections, Payments, KYC, AML, SWIFT MT, ISO 20022) are curated documents indexed with `scope=global`.
- Uses: semantic requirement search, similar-story retrieval before generation (reuse instead of re-invent), impact analysis (Module 7) by retrieving dependent stories/APIs for a change request.

---

## 7. Security design

| Control | Implementation |
|---|---|
| Identity | Entra ID; SPA uses MSAL auth-code + PKCE, tokens in `sessionStorage`. API validates RS256 signature via JWKS, `aud`, `iss`, `exp`, `oid`. |
| Authorisation | App roles (`BACopilot.Admin/Analyst/Viewer`) + per-project membership (`viewer/editor/owner`). Non-members get 404 (no existence leak). |
| Secrets | No keys in code or images. Managed identity for Blob, Key Vault, Azure OpenAI, AI Search, ACR. Anthropic key + DB URL from Key Vault references. |
| Network | VNet-integrated Container Apps; PostgreSQL delegated subnet (no public endpoint); Blob and Search behind private endpoints. |
| Data | TLS 1.2+, encryption at rest, blob versioning + soft delete, PG geo-redundant backups (prod). Shared-key access disabled on storage. |
| Upload hardening | Extension allow-list + magic-byte check, size cap streamed, SHA-256 dedupe, filename sanitisation, path traversal guard. Add Defender for Storage malware scanning. |
| Output hardening | CSV/Excel formula-injection neutralised; Mermaid rendered with `securityLevel: strict`; CSP, HSTS, nosniff, frame-deny headers. |
| LLM | Prompt-injection guardrail; no tools/actions exposed to the model; outputs schema-validated; data sent only to approved providers. |
| Audit | `audit_events` (append-only for app role) for uploads, edits, jobs, exports; `llm_calls` for every model invocation. |
| Pipeline | OIDC federation (no stored cloud creds), gitleaks, bandit, pip-audit, npm audit, Trivy (IaC + images), prod approval gate. |

---

## 8. CI/CD

- **CI** (`ci.yml`, every PR): ruff, mypy, pytest (SQLite + fake LLM), Alembic up/down/up on real PostgreSQL 16, Next.js typecheck + build, secret/SAST/dependency/IaC scans.
- **CD** (`cd.yml`, main): ACR build with SHA tag → Trivy image gate → per environment: Bicep `what-if` then deploy → migration job → readiness smoke test. `prod` environment requires reviewers. Container Apps runs `Multiple` revision mode for blue/green traffic shifting.

---

## 9. Deployment architecture

| Component | dev | prod |
|---|---|---|
| API (ACA) | 1–3 replicas, 1 vCPU/2 GiB | 2–10 replicas, zone-redundant, HTTP autoscale at 50 concurrent |
| Web (ACA) | 1–2 | 2–6 |
| PostgreSQL | Burstable B2ms | GP D4ds_v5, zone-redundant HA, 35-day PITR, geo backup |
| Storage | LRS | ZRS, versioning, soft delete 30 d |
| AI Search | Basic | Standard, 2 replicas, semantic ranker |
| Observability | Log Analytics 30 d | 365 d, App Insights |

Region pairing for DR: primary + paired region with geo-restore of PG and RA-GRS storage (Phase 7).

---

## 10. Development roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 Skeleton | Monorepo, FastAPI, Next.js, PostgreSQL schema, Entra auth, RBAC, audit, jobs, CI/CD, Bicep | **Done** |
| 2 Document upload | PDF/DOCX/PPTX/XLSX/TXT, tables → markdown, heading hierarchy, section classification, OCR fallback hook | **Done** |
| 3 Requirement extraction | 8 requirement types, grounding quotes, confidence, dedupe, BR→FR linking, review/approve UI | **Done** |
| 4 Story generation | Stories, Gherkin AC (positive/negative/boundary/validation), DoD, test cases, gaps, INVEST reviewer, RTM Excel, Jira CSV, Mermaid | **Done** |
| 5 RAG assistant | AI Search index, embeddings, connectors (SharePoint/Confluence/Jira), semantic + similar-story search, knowledge packs, chat with citations, impact analysis (Module 7), eval harness | Next |
| 6 Jira integration | Jira Cloud REST (OAuth 2.0 3LO): push Epics/Stories/Sub-tasks, field mapping per project, two-way status sync into RTM, webhooks | Planned |
| 7 Production | Service Bus job queue + worker app, PG Entra auth, private endpoints for KV/ACR, WAF (Front Door), DR runbook, load test, pen test, cost dashboards | Planned |
