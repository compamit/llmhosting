# Enterprise LLM Architect

## Local quick start

Open Docker Desktop, then run these commands from this directory in Windows
PowerShell 5.1 or PowerShell 7. The runner uses the project's existing virtual environment at
`Documents/ProjectVenvs/projectllmhosting_venv` by default.

```powershell
./scripts/local.ps1 start
./scripts/local.ps1 test
./scripts/local.ps1 stop
```

Use `start` to launch PostgreSQL, the FastAPI API, the evidence worker, and the
React UI on loopback. Open [the local app](http://127.0.0.1:5173). The first
start creates the server-side `.env` with random credentials for a new local
database. If a local database volume already exists, restore its original
`.env` before starting. The script applies the evidence migration if the
database has only the initial schema. `stop` preserves the database volume
and uploaded evidence.

`test` runs pytest against a disposable PostgreSQL database, builds the frontend,
and runs the Playwright browser workflow against that build. It can run while
the demo is up and cleans up its database afterward. Logs and browser
artifacts are in `.local-run/`. The runner uses installed Microsoft Edge if
available. Otherwise run `npm.cmd exec -- playwright install chromium` from
`frontend` before testing.

Use `-InstallDependencies` to reinstall Python and Node dependencies, `-Python`
to select another virtual environment, or `-ApiPort` and `-UiPort` to change
the demo ports. For a quick walkthrough, create an account and a workspace
with a solution brief that includes `Expected active users: 120` on its own
line. Open Step 3 and choose **Propose from evidence**, apply the cited value,
calculate in Step 6, then export a preliminary proposal in Step 8.

## Manual backend setup

Copy `.env.example` to `.env`. Set `POSTGRES_PASSWORD` and use the same
database password in `DATABASE_URL`, with URL encoding if required. The local
database URL has the form `postgresql+asyncpg://llm_architect:PASSWORD@127.0.0.1:5432/llm_architect`.
Set `JWT_SECRET` to an independently generated random signing key of at least
32 bytes. Configure `ALLOWED_ORIGINS` with the exact browser origins that may
send writes, including the application origin when served from the same origin.
Set `COOKIE_SECURE=false` only for local HTTP development.

Run from the project root in PowerShell with the designated virtual environment.

```powershell
$projectPython = Join-Path $env:USERPROFILE 'Documents/ProjectVenvs/projectllmhosting_venv/Scripts/python.exe'
& $projectPython -m pip install -e './backend[test]'
docker compose up -d postgres
& $projectPython -m uvicorn app.main:create_app --factory --app-dir backend
```

PostgreSQL applies both SQL migrations on first initialization of a new Docker
volume. For an existing Step 1 database, apply the additive evidence migration once.

```powershell
Get-Content -Raw backend/migrations/002_evidence_jobs.sql |
  docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

`GET /readyz` checks database access and the migrated session table.
Register and sign in at `/api/v1/auth/register` and `/api/v1/auth/login`.
Authenticated clients send GraphQL requests to `POST /graphql`, using the session
cookies and an allowed `Origin` header.

```graphql
mutation {
  createWorkspace(input: { desiredSolution: "Assess an internal support assistant" }) {
    id
    name
    role
    latestVersionId
  }
}
```

The initial version is `v1.0`. Local storage keys are scoped by workspace and
artifact UUID. Future API and worker callers must authorize workspace membership
before reading or writing artifacts via the storage adapter. The storage protocol
allows later S3 and Azure Blob implementations.

## Evidence worker

Run the worker separately from FastAPI, with the same database and storage configuration.

```powershell
Push-Location backend
try { & $projectPython -m app.evidence.worker } finally { Pop-Location }
```

An authenticated contributor uploads a multipart `file` to
`POST /api/v1/workspaces/{id}/artifacts` and receives an artifact ID and job ID.
Readers can fetch the workspace artifact list, the original attachment from
`/artifacts/{artifact_id}/content`, and source references from
`/artifacts/{artifact_id}/references`, under the same workspace prefix.
`GET /api/v1/jobs/{job_id}/events` replays progress after the browser's
`Last-Event-ID`. Consumers should close the stream after the terminal event.

The worker extracts text and table references from supported uploads. Images
retain source locations and available metadata for review. Image interpretation,
OCR, public enrichment, and source-backed claim synthesis require later stages.
Use the local worker for trusted development inputs. Production ingestion
requires the isolated parser environment from the architecture plan.

## Dark Spatial Glassmorphism workspace

With PostgreSQL, FastAPI, and the evidence worker running, serve the React UI.
For local HTTP, configure `COOKIE_SECURE=false` and
`ALLOWED_ORIGINS=["http://127.0.0.1:5173"]` in the server-side `.env`.

```powershell
Push-Location frontend
try {
    npm.cmd ci
    npm.cmd run dev
} finally { Pop-Location }
```

Open `http://127.0.0.1:5173`. Vite proxies same-origin API and GraphQL calls
to FastAPI on port 8000. Set `ARCHITECT_API_PROXY` in the development server's
environment if FastAPI is listening elsewhere.

Steps 1 and 2 provide solution intake, evidence uploads and progress, source
navigation, citation excerpts, and scenario-scoped confirmations and overrides.
Forking copies the selected scenario's reviewed values into the new version.
Original source excerpts remain available next to overridden values.

## Sizing, benchmark validation, and approval

1. Use Steps 3–5 to revise the low, expected, and peak demand cases, confirm
   policy constraints, and choose a model and deployment candidate.
   In Step 3, **Propose from evidence** reads the solution brief and extracted
   citations. Named metrics such as `Expected active users: 120` and
   `Peak observation window: 15 minutes` work in text and key/value table rows.
   Statements without a scenario apply to Expected. Conflicting source values
   require a selection. Apply selected values to the draft, edit any values
   as needed, then calculate to save the source links with the scenario.
2. Use Step 6 to calculate the sizing estimate and enter supporting infrastructure
   quantities and planning costs. Fork the scenario and change the placement or
   rates to create a comparison. Changes to reviewed evidence or the solution
   brief invalidate the previous sizing result until recalculated.
3. Use Step 7 to download a benchmark JSON template for the selected deployment.
   Fill it from a real load test and import it. The app checks request shape,
   sustained calls per second, concurrency, latency, and outage capacity. The
   template has blank measurements and cannot pass the readiness gates as-is.
4. In Step 8, record an unexpired vendor quote or provider rate. Azure GPU
   scenarios can fetch an exact USD hourly consumption meter via Azure Retail
   Prices. The planner rounds VM billing to whole instances per replica. Other
   providers use entered quotes or rate snapshots.
5. Assign an active workspace member and operational team. An admin can approve
   only the saved revision that passes compatible benchmark, failure capacity,
   fresh price, and operational ownership checks. The recorded approval is
   append-only. Fork an approved version to propose changes.

The pricing view compares expected monthly cost and three-year cumulative cost.
Markdown, Word, and PDF exports reflect the selected version and optional
comparison. Preliminary exports label estimates and missing prices. Approved
exports cite the pricing and readiness evidence pinned to the approval event.

## Verification

```powershell
& $projectPython -m pytest backend/tests
```

Set `TEST_DATABASE_URL` to a disposable PostgreSQL 16 database initialized with
both migrations to run the workspace, session, and evidence integration tests.
The tests create isolated users and workspaces in that database.

Use `npm.cmd run build` in `frontend` for type-checking and a production bundle.
Run `npm.cmd run test:e2e` against an isolated API, worker, and test database with
port 5173 free. Set `PLAYWRIGHT_CHANNEL=msedge` to use an installed Microsoft
Edge, or install Playwright Chromium before running with the default channel.
