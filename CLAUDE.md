# AgentBlackBox: working notes for agents and contributors

An open-source flight recorder and debugger for LLM agents. The design and milestones are in
[PLAN.md](PLAN.md).

## Status
- M1 (scaffold, Compose, DB schema, CI) is done. Next: **M2** (SDK, ingest API, runs UI).
- **Docker is not installed on the dev machine yet.** Dockerfiles and Compose are written but
  have not been run locally. Do not run `docker` commands until the user says so. CI builds the
  images.

## Layout
```
sdk/       agentblackbox Python SDK (src layout, supports Python >= 3.10)
server/    abb_server: FastAPI API, SQLAlchemy models, Alembic migrations (Python 3.12)
web/       Next.js 16 UI (App Router, Tailwind 4, shadcn/ui base-nova, vitest)
scripts/   dev helpers (local_pg.py = embedded Postgres without Docker)
demo/ action/ docs/   filled in later milestones
```
uv workspace: the root `pyproject.toml` holds the shared ruff, mypy, pytest and coverage config,
plus the dev dependency group. There is a single `uv.lock`.

## Commands
`uv` was installed with pip, so on this machine call it as `python -m uv` (or `uv` if it is on
PATH). Run everything from the repo root.

| Task | Command |
|---|---|
| Install | `uv sync` and `cd web && npm ci` |
| Python tests | `uv run pytest` (add `--cov` for coverage) |
| Lint / format | `uv run ruff check .` and `uv run ruff format .` |
| Types | `uv run mypy sdk/src server/abb_server server/tests sdk/tests scripts` |
| Web checks | `cd web && npm run lint && npm run typecheck && npm test && npm run build` |
| Local Postgres (no Docker) | `uv run python scripts/local_pg.py` prints the asyncpg URL; `--stop` stops it |
| Migrate | `ABB_DATABASE_URL=... uv run python -m abb_server.migrations` |
| New migration | `cd server && ABB_DATABASE_URL=... uv run alembic revision --autogenerate -m "msg"`, then **review it** |
| API dev server | `uv run uvicorn abb_server.main:app --reload` |
| Full stack | `docker compose up --build` (add `--profile ollama` for a local LLM) |

## Tests
- Server tests use a **real Postgres + pgvector**. They use `ABB_TEST_DATABASE_URL` if it is set
  (CI); otherwise they start an embedded Postgres via `pgserver`, which works on Windows with no
  Docker. Each session creates throwaway databases.
- `test_models_match_migrations` fails if the models change without a migration. Always add a
  migration with a model change.
- Web: vitest for logic in `web/tests/`. Never mark a milestone done with failing tests.

## Conventions
- Python: type hints everywhere, `mypy --strict`, ruff (line length 100). `from __future__ import
  annotations` in every module. Do not enable ruff `TC` rules: SQLAlchemy and FastAPI resolve
  annotations at runtime.
- DB: enums are `Text` + CHECK constraints (`enum_check`), not native PG enums. Constraint names
  come from the naming convention in `models/base.py`. UUID primary keys, `timestamptz`
  everywhere. `Run.meta` maps to the column `metadata`, which is a reserved attribute name.
- `runs.branch_id -> branches` is circular, so that foreign key is added with `ALTER` in the
  migration.
- Config comes only from `ABB_*` env vars (`abb_server/config.py`). Do not hardcode secrets.
- Web: Next.js 16 with `cacheComponents`. Client components that use navigation hooks
  (`usePathname` and similar) must render inside `<Suspense>`. The API URL comes from
  `NEXT_PUBLIC_ABB_API_URL`. shadcn components import `cn` from the `cn` package, which is
  shadcn's own.
- Commits: one per milestone (or logical step), with a clear message. Run all checks before
  committing.

## Decisions (approved defaults from PLAN.md §10)
- Local LLM: Ollama via an OpenAI-compatible API (`qwen2.5:7b-instruct`). Paid providers are
  optional, through env vars only.
- Benchmark: a real LLM plus a fast `scripted` policy mode for seeding and CI. BENCHMARK.md says
  which one was used.
- No user accounts in v1: projects plus API keys only.
- The demo search tool uses an offline bundled corpus. Embeddings use fastembed (ONNX). The job
  queue is in Postgres (no Redis). License: Apache-2.0.
- Migrations run in a one-shot `migrate` Compose service before `api` starts.
- The worker service is added to Compose in M3, together with the job queue.
- Ask the user before any change in scope or any paid service.
