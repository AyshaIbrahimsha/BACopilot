# BA Copilot

AI copilot that turns BRDs, FRDs, SRS, process documents, user manuals and change requests into Agile artifacts for banking teams (Trade Finance, Payments, Corporate Banking, Treasury, Digital Channels).

**Implemented (Phases 1–4):** document upload & structure extraction · requirement extraction (8 types, grounded) · user stories with Gherkin AC (positive / negative / boundary / validation) and DoD · test cases (functional, integration, negative, regression, UAT) · gap analysis · AI reviewer (INVEST score /100) · RTM with Excel export · Jira import CSV · Mermaid diagrams.

Architecture, schema, API, security, CI/CD and roadmap: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run locally

### One click (Windows, no database server needed)

1. Get a free Gemini API key at https://aistudio.google.com/apikey and put it in `backend\.env` → `GEMINI_API_KEY=...` (the file is created on first run).
2. Double-click **`dev.cmd`** (or run `.\dev.ps1`).

> **Free tier and confidential data:** on the Gemini free tier Google may use submitted content to improve its products. Use sample or anonymised BRDs locally; use a paid tier (Gemini paid, Claude or Azure OpenAI) for real bank documents.

The script creates the Python venv / installs packages if missing, creates `backend\.env` and `frontend\.env.local` from the examples (never overwrites them), prepares a local SQLite database, disables the Azure OpenAI fallback if it isn't configured, opens the API and web app in two windows and launches http://localhost:3000. Close the two windows to stop.

| Option | Effect |
|---|---|
| `.\dev.ps1 -Postgres` | use `BAC_DATABASE_URL` from `backend\.env` and run Alembic migrations |
| `.\dev.ps1 -ResetDb` | wipe the local SQLite database first |
| `.\dev.ps1 -NoLaunch` | set everything up without starting servers |

SQLite is for local use only; staging/prod use PostgreSQL.

### Docker

Prerequisites: Docker Desktop.

```bash
cp backend/.env.example backend/.env   # set GEMINI_API_KEY (or switch provider, see below)
docker compose up --build
```

Web: http://localhost:3000 · API docs: http://localhost:8000/docs

### Without Docker

```bash
cd backend
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env                               # edit DB URL + GEMINI_API_KEY
alembic upgrade head
uvicorn app.main:app --reload
```

```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

## Tests

```bash
cd backend && pytest -q
```

The suite runs offline: SQLite + a fake LLM provider exercise the full pipeline (upload → parse → extract → link → stories → test cases → gaps → review → RTM → Jira CSV → diagrams), plus parser tests for PDF/DOCX/PPTX/XLSX/TXT.

```bash
cd frontend && npm run typecheck && npm run build
```

## LLM configuration

| Variable | Default | Notes |
|---|---|---|
| `BAC_LLM_PRIMARY` | `gemini` | `gemini`, `claude` or `azure_openai` (Azure deployments pin `claude`) |
| `BAC_LLM_FALLBACK` | `none` | tried on refusal, truncation, schema failure, API error |
| `GEMINI_API_KEY` | — | free key from Google AI Studio (`GOOGLE_API_KEY` also accepted) |
| `BAC_GEMINI_MODEL` | `gemini-3.5-flash-lite` | any Gemini model with structured output |
| `BAC_GEMINI_RPM` | `10` | client-side throttle for free-tier limits; 429s are retried, daily-quota exhaustion is reported immediately |
| `BAC_ANTHROPIC_MODEL` | `claude-opus-5-5` | with `ANTHROPIC_API_KEY` |
| `BAC_AZURE_OPENAI_*` | — | endpoint, deployment, API version; empty key ⇒ managed identity |
| `BAC_LLM_CONCURRENCY` | `4` | parallel LLM calls per job |
| `BAC_LLM_MAX_CHUNK_CHARS` | `40000` | section-packed chunk size for extraction / gap analysis |

## Workflow

1. Create a project and choose its banking domain (drives domain vocabulary and default persona).
2. Upload a document → parsing + requirement extraction run as one background job.
3. Review requirements (approve / reject, check source quotes and confidence).
4. Generate stories → generate test cases → run AI review → run gap analysis.
5. Export RTM (Excel) and Jira CSV (Jira → System → External system import → CSV).
