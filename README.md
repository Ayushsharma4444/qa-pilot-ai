# TestPilot AI

A production-oriented starter implementation for screen discovery, test-asset ingestion, browser smoke execution, evidence capture, and XLSX reporting. This is a working vertical slice, not a claim that every advanced AI/visual-testing feature in the original specification is complete.

## What works in this build

- React + TypeScript + Vite SaaS dashboard with project CRUD, project tabs, uploads, screen cards, run history, and report download.
- FastAPI REST API, SQLAlchemy persistence, SQLite for quick local startup and PostgreSQL in Docker Compose.
- Screen-specific XLSX/CSV test-case sheets plus unique Confluence page URLs or PDF/DOCX requirement documents, one asset/source set per screen.
- Playwright website discovery (same-host links, bounded depth/page count, screenshots) and manual screen registration API.
- Background test run for uploaded cases: safe navigation smoke checks, console page-error capture, screenshot evidence, explicit PASS/FAIL/BLOCKED states.
- Excel execution report with summary, filters, frozen header, status fills, and evidence paths.
- Docker Compose for frontend, API, and PostgreSQL; health endpoint and API docs.

## Important scope / honesty notes

- The run executor currently performs safe page-navigation smoke checks. It does **not** interpret arbitrary spreadsheet steps as actions, assert arbitrary expected-result prose, submit forms, or perform destructive workflows. An execution PASS means the page loaded on the expected project origin without a captured page exception; it does not mean every business assertion passed.
- Figma API extraction, frame mapping approval, visual regression/SSIM/heatmaps, LangGraph persistent orchestration, Celery/Redis workers, authentication/RBAC, multi-tenant authorization, S3 storage, and the separate defect workbook are not yet implemented. Figma and LLM settings are placeholders, and LLM mode defaults to `mock`.
- The supplied Figma URL alone is not enough to access a private Figma file. A valid server-side token and an implemented Figma sync integration are needed.
- Do not point the browser crawler at production systems without authorization. Use staging/test accounts and synthetic data. SSRF checks reject local/private IP targets, but a hardened deployment should additionally enforce network egress policy at infrastructure level and revalidate DNS at connection time.
- Before public production deployment, add authentication, authorization, audit logs, rate limits, CSRF protections where applicable, secrets management, malware scanning, object storage, migrations, queue workers, observability, retention policies, and security review.

## Local setup (macOS Apple Silicon / Linux)

### 1. Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
cd ..
cp .env.example .env
# For local SQLite, set DATABASE_URL=sqlite:////absolute/path/to/testpilot-ai/storage/testpilot.db
uvicorn app.main:app --app-dir backend --reload --port 8000
```

If using the commands from repository root, keep `--app-dir backend`. API docs: http://localhost:8000/docs . Health: http://localhost:8000/api/health .

### 2. Frontend (second terminal)

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Set `VITE_API_URL` if the API is hosted somewhere other than `http://localhost:8000`.

### 3. Docker Compose

```bash
docker compose up --build
```

Open http://localhost:8080 and API docs at http://localhost:8000/docs. The Compose stack starts PostgreSQL, backend, and frontend. The demo CSV is at `demo-site/sample-test-cases.csv`.

## Demo workflow

1. Serve the demo site from the repository root in another terminal: `cd demo-site && python3 -m http.server 9000`.
2. Create a project using `http://127.0.0.1:9000` **for local demo only**. The API SSRF policy blocks loopback targets, so this sample server cannot be crawled through the normal secure endpoint. For a safe demo, deploy the demo site to an authorized public staging host or deliberately relax the URL policy only in a local isolated development environment. Never relax it in production.
3. Discover or add the application's screens.
4. Open each screen under Screens or Documents and paste that screen's Confluence page URL (or upload an optional PDF/DOCX requirement document) plus its test-case sheet.
5. Start a test run. The executor reads only the test sheets attached to each screen, then downloads the XLSX from the project's Test Runs tab.

Note: Because the default URL policy blocks loopback, local-only demo discovery requires a developer-only allowlist implementation; this repository intentionally does not silently permit localhost browser access.

## Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy database URL | SQLite file under storage |
| `STORAGE_DIR` | Uploads, screenshots, reports | `./storage` |
| `CORS_ORIGINS` | Comma-separated browser origins | localhost:5173 |
| `MAX_UPLOAD_MB` | Maximum upload size | 20 |
| `MAX_CRAWL_PAGES` | Discovery page cap | 30 |
| `FIGMA_ACCESS_TOKEN` | Reserved for server-side Figma integration | empty |
| `LLM_PROVIDER` | AI provider mode | `mock` |
| `GITHUB_TOKEN` | GitHub PAT with access to GitHub Models | empty |
| `GITHUB_CLI_PATH` | GitHub CLI executable | `gh` |
| `GITHUB_CLI_TIMEOUT_SECONDS` | GitHub CLI command timeout | `10` |
| `GITHUB_MODELS_ENDPOINT` | GitHub Models chat-completions endpoint | `https://models.github.ai/inference/chat/completions` |
| `MODEL_NAME` | GitHub Models model identifier | `openai/gpt-4o-mini` |

### GitHub CLI setup

Install GitHub CLI, authenticate once, and set the provider to `github_cli`:

```bash
# macOS
brew install gh

gh auth login
gh auth status
```

```bash
LLM_PROVIDER=github_cli
GITHUB_CLI_PATH=gh
GITHUB_CLI_TIMEOUT_SECONDS=10
GITHUB_MODELS_ENDPOINT=https://models.github.ai/inference/chat/completions
MODEL_NAME=openai/gpt-4o-mini
```

The backend obtains the short-lived token from `gh auth token` rather than storing a PAT in application code. The adapter is available at `POST /api/ai/generate`; CLI status is available at `GET /api/ai/status`.

For Docker, authenticate inside the backend container and persist credentials in the `gh_config` volume:

```bash
# macOS host: Docker Compose must be running
docker compose up -d backend
docker compose exec backend gh auth login
docker compose exec backend gh auth status --hostname github.com
```

## Tests and validation

```bash
cd backend
pip install -r requirements.txt
pytest -q
python -m compileall app
```

Frontend build:

```bash
cd frontend
npm install
npm run build
```

## Project layout

```text
testpilot-ai/
├── backend/app/       # FastAPI, SQLAlchemy models, parsing, browser workflows
├── backend/tests/     # Service tests
├── frontend/src/      # React dashboard
├── demo-site/         # Sample static site and sample test cases
├── storage/           # Runtime uploads, evidence, reports, database
├── docker-compose.yml
└── .env.example
```
