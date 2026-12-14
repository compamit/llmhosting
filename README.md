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
React UI on loopback. Open [localhost](http://localhost:5173) or
[127.0.0.1](http://127.0.0.1:5173). The first
start creates the server-side `.env` with random credentials for a new local
database. If a local database volume already exists, restore its original
`.env` before starting. The script applies pending evidence and graph migrations.
`stop` preserves database volumes and uploaded evidence.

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

PostgreSQL applies all SQL migrations on first initialization of a new Docker
volume. On an existing volume use `local.ps1 start` to apply pending migrations,
or apply migrations 002 through 005 in order if they are missing.

```powershell
Get-Content -Raw backend/migrations/002_evidence_jobs.sql |
  docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
Get-Content -Raw backend/migrations/003_okf_and_graph.sql |
  docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
Get-Content -Raw backend/migrations/004_knowledge_pipeline.sql |
  docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
Get-Content -Raw backend/migrations/005_model_catalog.sql |
  docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

## Graph storage

PostgreSQL is the default graph backend. For local Neo4j, set
`GRAPH_BACKEND=neo4j` and a strong `NEO4J_PASSWORD` in the server-side `.env`.
Use `NEO4J_USER=neo4j` and `NEO4J_URI=bolt://127.0.0.1:7687` with the
host-run API. Use the hostname `neo4j` for clients on the Compose network.
`local.ps1 start` starts the local Neo4j service when selected.

The local launcher enables Neo4j for a newly generated `.env`. Existing projects
retain their configured backend. The graph store holds a revisioned projection
scoped by workspace and version.
Retrieval ranks lexical matches and supplied embeddings, then expands up to two
hops within the same snapshot. Neo4j performs scoring and traversal in Cypher.
The PostgreSQL provider ranks the scoped snapshot in the application. A fork copies completed evidence, its current
OKF archive when available, and the graph projection. In-flight source jobs stay
with their original scenario. Step 3 can read the immutable OKF snapshot while
graph indexing is pending. Step 5 displays model and placement suggestions for
review before the user saves a deployment candidate.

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
Pass `?version_id={version_id}` to target a specific draft scenario. Readers can
fetch the workspace artifact list, the original attachment from
`/artifacts/{artifact_id}/content`, and source references from
`/artifacts/{artifact_id}/references`, under the same workspace prefix.
`GET /api/v1/jobs/{job_id}/events` replays progress after the browser's
`Last-Event-ID`. Consumers should close the stream after the terminal event.

The intake page also queues public website evidence for the selected scenario.
Use a canonical HTTP or HTTPS URL without query parameters. The crawler honors
robots.txt, checks DNS at each hop, connects to approved public addresses,
and follows up to eight pages on the submitted host.

The worker compiles cited concepts into an OKF v0.3 Markdown and YAML archive.
Step 2 shows the profile and archive download. Use **Rebuild knowledge** to
compile evidence in an existing draft. Default extraction is deterministic
and runs without an LLM key. Set `KNOWLEDGE_LLM_MODEL` and
`KNOWLEDGE_LLM_API_KEY` in the server-side `.env` to enable optional
OpenAI extraction. This sends a bounded sample of evidence excerpts and
tabular statistics to the configured model. Enable it only for data approved
for that provider.

OCR runs offline in the worker for standalone PNG/JPEG, scanned PDF pages,
PDF figures, and DOCX images. The citation inspector shows a reviewable crop,
line highlight, source location, confidence, and surrounding headings, captions,
or text where available. Re-upload older evidence to run the new OCR pipeline.
The `OCR_MAX_REGIONS` setting controls how many visual regions can be read per upload.

To interpret charts, diagrams, or screenshots, configure `VISION_MODEL` and
`VISION_API_KEY` in the worker's `.env`. Interpretations appear separately from
the OCR transcription and require confirmation. They are optional, and an
unreachable vision provider does not discard the local OCR transcription.

The knowledge and vision providers default to OpenAI. Set
`KNOWLEDGE_LLM_BASE_URL` or `VISION_BASE_URL` for an OpenAI-compatible
deployment supporting structured outputs. For a locally hosted unauthenticated
endpoint, set the corresponding `KNOWLEDGE_LLM_AUTH` or `VISION_AUTH` to
`none`. For an Azure OpenAI v1 endpoint, use its `/openai/v1` base and
`api-key` authentication. Use model endpoints approved to process the evidence.
With `LLM_PROVIDER=azure_openai`, the application uses the Azure deployment
configured by `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME`, and
`AZURE_OPENAI_API_KEY` for both enabled pipelines. A pipeline with its own
explicit model configuration uses that configuration.

Workspace administrators can permanently delete a workspace from the Workspaces
hub. This removes its database records, local evidence files, and its projection
in the configured graph backend. A failed cleanup leaves a **Retry deletion**
action in the hub.

Step 2 reports the active graph backend. PostgreSQL remains the default.
To run Neo4j locally, configure `GRAPH_BACKEND=neo4j`,
`NEO4J_URI=bolt://127.0.0.1:7687`, and `NEO4J_PASSWORD` before starting.

New local environments created by `scripts/local.ps1 start` enable Neo4j.
Existing environments retain their configured graph backend. PowerPoint slide
text, tables, and embedded images now join PDF, Word, spreadsheet, and text
sources in the same evidence pipeline. Large table blocks contribute numeric
profiles across all detected rows and representative original source rows for
the model. Original excerpts remain in the audit drawer.

Structured evidence extraction accepts the OpenAI-compatible Chat Completions
API. Set `KNOWLEDGE_LLM_RESPONSE=json_object` for compatible servers that
support JSON mode and require the schema in the prompt. The server validates
both response modes and checks citations against the supplied excerpts.

The deployment comparison uses documented business volume, explicit routing
assumptions, and planning rates or applicable snapshots. Regional availability,
commercial rights, and production throughput require confirmation. GPU hardware
specifications are sourced separately from cloud prices.

Monthly ticket and support-headcount columns on data sheets can seed Step 3.
Cited proposals use matching months, a 22-day and eight-hour working-month
assumption, and one workflow turn per ticket. Token estimates still require
representative workload evidence or user input.

Step 3 also accepts labeled total-ticket bands. Put a total-ticket label under
a metric or volume-dimension header, with either a monthly range cell or separate
monthly low and high columns. Monthly totals retain their cell citations. Step 3
derives average working-day, hourly, and per-second rates using the planning
calendar. Headcount-based inputs need independently supported values. Rebuild
knowledge in an existing draft to apply these rules to saved workbook rows.

## Dark Spatial Glassmorphism workspace

With PostgreSQL, FastAPI, and the evidence worker running, serve the React UI.
For local HTTP, configure `COOKIE_SECURE=false` and
`ALLOWED_ORIGINS=["http://127.0.0.1:5173","http://localhost:5173"]` in the server-side `.env`.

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

Step 2 groups the current evidence into decision cards. Batch confirmation records
an acknowledgement against the current evidence revision for eligible cited facts.
Unconfirmed choices stay in **Needs your input**. Expand **Raw source snippets** to
review original rows and OCR, or open a cited graph node to jump to its evidence.

Step 5's model catalog contains starting candidates and list-price snapshots.
Open-weight memory figures estimate BF16 weights before cache and runtime overhead.
The catalog shows missing region availability and prices for confirmation. Selecting
an entry fills a draft and leaves licensing and residency checks for the reviewer.
The catalog sync route mirrors the curated PostgreSQL seed to Neo4j and does not
perform live provider price discovery.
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

## Right-sizing workbench

- **Demand & service levels** opens the estate composer in Step 3. Add a cited
  business volume as a fixed workload, or configure a per-user workload. Its
  observation window and field-level sources are saved with the scenario.
  A pool assumes its selected models are resident on each node and spreads the
  modeled concurrent KV cache across its active nodes.
- **Models & GPU sizing** opens Steps 5–6. Select the accelerator or provider
  instance, then calculate to see peak weights, KV cache, runtime allocation and
  usable VRAM per replica. The optional bandwidth and prefill fields estimate
  model-kernel limits for comparison with measured results.
- **Benchmark & resilience** opens Step 7. Download the vendor bundle template,
  choose `aiperf`, `genai_perf` or `vllm` per run, paste the report as the
  `artifact` string, and fill measured scope fields from the test records.
  Grade A requires each of the five checks to pass for required scenarios.
  Grade B indicates missing comparable token throughput or goodput evidence
  with all supplied checks passing. Grade C flags a failed check or scenario.
- **Cost & approval** shows the estate capacity step changes, supporting platform,
  regional options and 36-month cloud-versus-kit costs when supplied. Regional
  eligibility uses the submitted reviewed policies. AWS SKUs supply hardware
  specifications. AWS and HPE cost estimates use entered rates or quotations.
  Estate results remain preliminary under the single-deployment approval contract.

## Verification

```powershell
& $projectPython -m pytest backend/tests
```

Set `TEST_DATABASE_URL` to a disposable PostgreSQL 16 database initialized with
all migrations to run the workspace, session, evidence, and PostgreSQL graph tests.
`./scripts/local.ps1 test -TestNeo4j` also starts a disposable Neo4j instance
and runs the browser suite with Neo4j active.

Use `npm.cmd run build` in `frontend` for type-checking and a production bundle.
Run `npm.cmd run test:e2e` against an isolated API, worker, and test database with
port 5173 free. Set `PLAYWRIGHT_CHANNEL=msedge` to use an installed Microsoft
Edge, or install Playwright Chromium before running with the default channel.
