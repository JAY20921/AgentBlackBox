# AgentBlackBox: working notes for agents and contributors

An open-source flight recorder and debugger for LLM agents. The design and milestones are in
[PLAN.md](PLAN.md).

## Status
- M1 (scaffold), M2 (SDK, ingest API, runs UI) and M3 (deterministic replay, job queue,
  `abb runner`, divergence reports) are done. Next: **M4** (what-if branching + diff view).
- **Docker is not installed on the dev machine yet.** Dockerfiles and Compose are written but
  have not been run locally. Do not run `docker` commands until the user says so. CI builds the
  images.

## Layout
```
sdk/       agentblackbox Python SDK (src layout, supports Python >= 3.10)
           tracing.py (run/step/trace/tool), exporter.py, semconv.py, messages.py,
           cassette.py (keys, normalizers), replay.py (modes, miss policies), runner.py + cli.py
           (`abb runner`), adapters/{openai,anthropic,langgraph}.py, testing.py (ScriptedLLM)
server/    abb_server: FastAPI API (api/), services/ (ingest, runs, projects, jobs, replay,
           divergence), models/, schemas/ (the API contract), Alembic migrations (Python 3.12)
web/       Next.js 16 UI (App Router, Tailwind 4, shadcn/ui base-nova, TanStack Query, vitest)
           lib/api/{openapi.json,schema.d.ts} are GENERATED: never edit them by hand
examples/  quickstart.py: a tool-using agent, offline LLM by default
scripts/   local_pg.py (embedded Postgres without Docker), export_openapi.py
demo/ action/ docs/   filled in later milestones
```
uv workspace: the root `pyproject.toml` holds the shared ruff, mypy, pytest and coverage config,
plus the dev dependency group. There is a single `uv.lock`. The server depends on the SDK
package and reuses `agentblackbox.semconv`.

## Commands
`uv` was installed with pip, so on this machine call it as `python -m uv` (or `uv` if it is on
PATH). Run everything from the repo root.

| Task | Command |
|---|---|
| Install | `uv sync` and `cd web && npm ci` |
| Python tests | `uv run pytest` (add `--cov` for coverage) |
| Lint / format | `uv run ruff check .` and `uv run ruff format .` |
| Types | `uv run mypy sdk/src server/abb_server server/tests sdk/tests scripts examples` |
| Web checks | `cd web && npm run lint && npm run typecheck && npm test && npm run build` |
| After API changes | `uv run python scripts/export_openapi.py` then `cd web && npm run gen:api` (CI fails if stale) |
| Local Postgres (no Docker) | `uv run python scripts/local_pg.py` prints the asyncpg URL; `--stop` stops it |
| Migrate | `ABB_DATABASE_URL=... uv run python -m abb_server.migrations` |
| New migration | `cd server && ABB_DATABASE_URL=... uv run alembic revision --autogenerate -m "msg"`, then **review it** |
| API dev server | `ABB_DATABASE_URL=... ABB_BOOTSTRAP_API_KEY=abb_dev_local_key uv run uvicorn abb_server.main:app --reload` |
| Example runs | `ABB_API_KEY=abb_dev_local_key uv run python examples/quickstart.py` |
| Replay runner | `ABB_API_KEY=abb_dev_local_key uv run abb runner --entrypoint examples/quickstart.py:agent` (`--once` for one job) |
| Full stack | `docker compose up --build` (add `--profile ollama` for a local LLM) |

Local end-to-end without Docker: start `local_pg.py`, migrate, run the API (above), run
`cd web && npm run dev`, then run the quickstart. On Windows, stopping a background `npm` or
`uv run` task can leave the `node`/`python` child running. Free the port before restarting
(`Get-NetTCPConnection -LocalPort 3000`). Run `npm test` from PowerShell, not Git Bash: under Git Bash
the working directory has a lower-case drive letter, and vitest then fails with "Cannot read
properties of undefined (reading 'config')".

## Tests
- Server tests use a **real Postgres + pgvector**. They use `ABB_TEST_DATABASE_URL` if it is set
  (CI); otherwise they start an embedded Postgres via `pgserver`, which works on Windows with no
  Docker. Each session creates throwaway databases. API tests share one database, so each test
  gets a fresh project from the `project` fixture.
- Shared server-test helpers live in `server/tests/abb_test_helpers.py`. It is on pytest's
  `pythonpath`; tests can't import `conftest`.
- SDK tests: `agentblackbox.testing.capture_spans()` (the `exporter` fixture) collects spans in
  memory. Adapter tests drive the **real** OpenAI/Anthropic SDKs through `httpx2.MockTransport`.
  Both SDKs are now built on `httpx2`, not `httpx`.
- `test_models_match_migrations` fails if the models change without a migration.
- Web: vitest for pure logic in `web/tests/` (format, filters, timeline layout). Never mark a
  milestone done with failing tests.

## Conventions
- Python: type hints everywhere, `mypy --strict`, ruff (line length 100). `from __future__ import
  annotations` in every module. Do not enable ruff `TC` rules: SQLAlchemy and FastAPI resolve
  annotations at runtime. SQLAlchemy is 2.1: use `result.all()`, not the deprecated `.tuples()`.
- Trace wire format (`POST /v1/traces`): OTel-GenAI-shaped spans. Attribute names come only
  from `agentblackbox.semconv`. Messages are normalized to `{role, parts[]}` (`messages.py`).
  `abb.llm.request` and `abb.llm.response` hold the raw provider payloads, untruncated, for M3
  replay. Ingest stores them but the run-detail API hides them.
- Ingest is idempotent on `(project_id, span_id)` (first write wins). Spans may arrive in any
  order; the root span completes the run. Run aggregates are recomputed in SQL after each batch.
- Replay (M3): every chat/tool span gets `abb.cache_key` = `kind:name:digest:occurrence`
  (`cassette.py`; the digest covers the normalized arguments only). Tool arguments and results
  are stored untruncated because replay serves them. Modes: `tools` (LLM live) and `full`.
  Miss policies: `strict` raises `CassetteMiss`, a `BaseException` on purpose, so agent
  catch-alls cannot hide it. `error` and `live` are the alternatives. Recorded errors are
  raised again as their original type when it is already imported. Otherwise they become
  `RecordedError`. The server never runs agent code: `abb runner` claims jobs through
  `/v1/jobs/claim` (API key), fetches `/v1/runs/{id}/cassette`, replays, flushes, then
  completes the job. Completing it computes the divergence report, and
  `GET /v1/runs/{id}/divergence` computes one on demand if it is missing.
- Job queue (`services/jobs.py`): claims use `FOR UPDATE SKIP LOCKED`. `run_after` is the retry
  time for queued jobs and the lease deadline for running ones. Expired leases are reclaimed
  at claim time (no reaper process). Jobs are stamped with `clock_timestamp()` so jobs created
  in one transaction stay FIFO.
- Tests that need an LLM use `agentblackbox.testing.ScriptedLLM` (a policy function behind a
  real OpenAI client). The quickstart's offline mode uses it too.
- The SDK exports a span when it ends (children before the root). LLM and tool calls outside a
  run are not recorded. Adapters detect async clients from the return value (SDKs hide coroutine
  functions behind sync decorators).
- DB: enums are `Text` + CHECK constraints (`enum_check`), not native PG enums. Constraint names
  come from the naming convention in `models/base.py`. `Run.meta` maps to the column
  `metadata`. The `runs.branch_id -> branches` foreign key is added with `ALTER` in the migration.
- Config comes only from `ABB_*` env vars (`abb_server/config.py`). Do not hardcode secrets.
- Cost estimates come from `server/abb_server/pricing.py` (USD per 1M tokens, longest-prefix
  match; local models cost $0).
- Web: Next.js 16 with `cacheComponents`. Data is fetched on the client with TanStack Query
  through the typed `api` client (`lib/api/client.ts`). Components that read the URL
  (`useSearchParams`, `usePathname`) or dynamic `params` render inside `<Suspense>`. Filters
  use native `<select>`. The selected project lives in localStorage (`lib/project-context.tsx`).
  shadcn components import `cn` from the `cn` package, which is shadcn's own.
- Commits: one per milestone (or logical step), with a clear message. Run all checks before
  committing.

## Decisions
Approved defaults from PLAN.md §10:
- Local LLM: Ollama via an OpenAI-compatible API (`qwen2.5:7b-instruct`). Paid providers are
  optional, through env vars only.
- Benchmark: a real LLM plus a fast `scripted` policy mode for seeding and CI. BENCHMARK.md says
  which one was used.
- No user accounts in v1: projects plus API keys only.
- The demo search tool uses an offline bundled corpus. Embeddings use fastembed (ONNX). The job
  queue is in Postgres (no Redis). License: Apache-2.0.

Made during implementation:
- Only ingest (`/v1/traces`) requires an API key. Read and admin endpoints are open, because v1
  is single-user and local. The deployment guide (M10) must say to put auth in front before
  exposing the API.
- `ABB_BOOTSTRAP_API_KEY` registers a known key for the `default` project at startup. Compose
  and `.env.example` use `abb_dev_local_key` for zero-click local setup.
- API keys are stored as SHA-256 hashes plus a 12-character display prefix. The plaintext key is
  returned once.
- Migrations run in a one-shot `migrate` Compose service before `api` starts.
- The Postgres job queue shipped in M3. Replay jobs run in `abb runner`, next to the agent
  code. The server-side worker service is deferred to M5, when the first server-side job
  types arrive (embeddings and clustering).
- Ask the user before any change in scope or any paid service.
