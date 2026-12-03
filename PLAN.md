# AgentBlackBox — Implementation Plan

> Status: **DRAFT, awaiting approval.** No application code is written until this plan is approved.
> Date: 2026-12-03

AgentBlackBox is an open-source flight recorder and debugger for LLM agents. It records runs,
replays them deterministically, branches "what-if" runs, clusters failures, exports failures as
regression tests, and calibrates an LLM judge against human labels. Everything runs locally with
`docker compose up` and a free/local LLM (Ollama).

---

## 1. Goals and non-goals

**Goals**
- Low-friction instrumentation: one decorator / context manager, plus adapters for OpenAI- and
  Anthropic-compatible clients and LangGraph.
- Traces are OpenTelemetry GenAI-shaped, so they can be exported to or imported from other
  OTel tooling later.
- Replay, branching and regression tests rest on a single mechanism: a **cassette** (recorded
  LLM and tool I/O) consumed by the SDK in replay mode.
- Fully local by default: Postgres + pgvector, Ollama for LLM/judge, local ONNX embeddings.
  Paid providers are optional and configured only through `.env`.

**Non-goals (v1)**
- Multi-tenant SaaS, user accounts, SSO, RBAC. v1 is single-user with project API keys.
- Hosting or sandboxing users' agent code on the server. Agent code always runs in a
  user-controlled **runner** process (see §3.3).
- Full OTLP/protobuf ingest. v1 accepts OTel-GenAI-shaped JSON; an OTLP/HTTP-JSON endpoint is a
  stretch goal in M10.
- Languages other than Python for the SDK.

---

## 2. Architecture

```mermaid
flowchart LR
  subgraph User["User environment"]
    A[Agent code] -->|"@abb.trace / adapters"| SDK[agentblackbox SDK]
    R[abb runner<br/>replay + branch executor] --> A
  end

  SDK -->|POST /v1/traces batched| API
  R -->|poll jobs / fetch cassettes| API

  subgraph Server["docker compose"]
    API[FastAPI API] --> PG[(Postgres + pgvector)]
    W[Worker<br/>embeddings, clustering,<br/>judge, calibration] --> PG
    WEB[Next.js UI] -->|REST| API
    OLL[Ollama<br/>optional profile] 
    W --> OLL
  end

  MCP[MCP server<br/>abb mcp] -->|REST| API
  OtherAgent[Other agents / IDEs] --> MCP
  GHA[GitHub Action] -->|pytest + abb plugin| Tests[exported regression tests]
```

### Components
| Component | Tech | Responsibility |
|---|---|---|
| `sdk/` (`agentblackbox`) | Python ≥3.10, httpx, pydantic | Instrumentation, batching exporter, cassette record/replay, runner, pytest plugin, CLI (`abb`), MCP server (extra) |
| `server/` (`abb_server`) | Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic | REST API, ingest, replay/branch job orchestration, diffing, test export |
| worker (same package) | Postgres-backed job queue | Embeddings, clustering, cluster naming, judge scoring, calibration |
| `web/` | Next.js (App Router), TS, Tailwind, shadcn/ui, Recharts, TanStack Query | All UI pages |
| `demo/` | Python | Research agent, offline search corpus, task set, benchmark scripts |
| `action/` | GitHub composite action | Runs exported tests on PRs, comments the pass/fail delta |

### Key architectural decisions
1. **Postgres-backed job queue (`SELECT … FOR UPDATE SKIP LOCKED`)** rather than Redis/Celery.
   It means one fewer service, jobs are transactional with the data, and it is fast enough for
   this workload.
2. **The runner executes agent code; the server never does.** Replay and branch jobs are queued by
   the API/UI and picked up by `abb runner --entrypoint my_pkg.agent:run`, which the user runs
   next to their code. The demo agent ships with its own runner container, so the UI's
   "Branch" button works out of the box.
3. **The cassette is the core abstraction.** Recorded LLM calls and tool calls, keyed
   deterministically. Replay, branching and regression tests all reduce to "run the agent with a
   cassette plus a set of overrides".
4. **Local-first ML.** `fastembed` (ONNX, `BAAI/bge-small-en-v1.5`, 384-d, no torch) for
   embeddings. `sklearn.cluster.HDBSCAN` with a k-means fallback for small n. Ollama (OpenAI-
   compatible endpoint) for the judge and cluster naming. Any OpenAI-compatible base URL can be
   swapped in.
5. **A deterministic fake LLM** (`abb.testing.ScriptedLLM`) is used for unit tests and CI, so
   tests never need network access or a model.
6. **The OpenAPI schema is the contract.** TypeScript types are generated with
   `openapi-typescript`, so the frontend and API cannot drift silently.
7. **OTel GenAI semconv is still evolving.** All attribute names live in one mapping module
   (`agentblackbox/semconv.py`, mirrored server-side), pinned to a specific semconv version.

---

## 3. Core mechanisms

### 3.1 Trace model (OTel GenAI-aligned)
- **Run** = one OTel trace (`trace_id`). **Step** = one span (`span_id`, `parent_span_id`).
- Step kinds map to `gen_ai.operation.name`: `invoke_agent`, `chat` (LLM call),
  `execute_tool`, plus `mcp_call` (tool span with `abb.mcp.server`) and `custom`.
- Attributes captured: `gen_ai.provider.name`, `gen_ai.request.model`,
  `gen_ai.response.model`, `gen_ai.request.temperature/top_p/max_tokens/seed`,
  `gen_ai.usage.input_tokens/output_tokens`, `gen_ai.response.finish_reasons`,
  `gen_ai.tool.name`, `gen_ai.tool.call.id`, plus messages and tool args/results stored as
  structured JSON (`gen_ai.input.messages`, `gen_ai.output.messages`, tool arguments/result).
- AgentBlackBox extensions are namespaced `abb.*`: `abb.cost_usd`, `abb.seq` (step order),
  `abb.cache_key`, `abb.branch_id`, `abb.error.type`.
- Cost comes from a local, editable price table (`server/abb_server/pricing.yaml`). Local models
  cost $0.

### 3.2 Ingest
- `POST /v1/traces` accepts `{ "resource": {...}, "spans": [...] }` with up to 500 spans per batch.
- **Idempotent**: `span_id` is unique per project. Inserts use `ON CONFLICT DO NOTHING`, so a
  retried batch is a no-op. An optional `Idempotency-Key` header short-circuits whole-batch replays.
- Runs are upserted from spans (the root span or the `abb.run.*` attributes). Run status and
  aggregates (tokens, cost, latency, step count) are recomputed when the root span ends.
- SDK exporter: background thread with a bounded queue, flush on size or interval or exit,
  exponential backoff, and drop-with-warning instead of blocking the agent.

### 3.3 Deterministic replay
- **Recording**: every `chat` and `execute_tool` step stores its request and response. A step's
  **cache key** is `(kind, name, sha256(canonical_json(normalized_args)), occurrence_index)`.
  `occurrence_index` disambiguates identical calls made multiple times. Users can register an
  args normalizer per tool (for example, to strip timestamps).
- **Replay modes**:
  - `tools` (default): the LLM is called live, and tools are served from the cassette. This
    answers "given an identical environment, does the model behave the same?"
  - `full`: the LLM is also served from the cassette. Fully deterministic; used to test changes
    to the agent code itself.
- **Cache-miss policy**: `strict` (stop and report divergence), `live` (execute the real tool and
  mark it), or `error`.
- **Divergence report**: the first divergent step index, the divergence type (`different_tool`,
  `different_args`, `extra_step`, `missing_step`, `different_final_output`), a per-step
  alignment, and text similarity of the outputs. Alignment uses a sequence alignment
  (difflib / Needleman-Wunsch) over step signatures.
- **Flow**: UI/API → `replay_job` → runner fetches the cassette → re-executes with
  `abb.replay(cassette)` → the new run is ingested with `replay_of=<run_id>` → the server computes
  the divergence → the UI shows it.

### 3.4 What-if branching
- A branch = `(parent_run_id, fork_step_seq, overrides)`. Overrides can be:
  `model`, `system_prompt`, `params`, `tool_result[step_seq]`.
- Execution: steps before the fork are served from the cassette in `full` mode. The override is
  applied at the fork step. After the fork, the run goes **live** (LLM live; tools live or cached,
  as the user chooses).
- **Diff**: aligned step-by-step comparison (inputs/outputs text diff, tool calls, tokens, cost,
  latency, final outcome and label). The diff is computed server-side and rendered side by side.

### 3.5 Failure labeling and clustering
- A label source is one of `assertion` (SDK `abb.assert_*` or a run-level check),
  `human`, or `judge`. Precedence: human > assertion > judge. All sources are stored.
- **Failure signature text**: a compact serialization of a failed run (task, tool-call sequence
  with truncated args, errors, loop indicators, final answer, failure reason), embedded with
  fastembed and stored in a `pgvector` column.
- **Clustering**: UMAP is skipped (too heavy). HDBSCAN runs on normalized embeddings, with
  k-means (silhouette-selected k) when n < 20 or HDBSCAN finds only noise. Heuristic features
  (repeated-tool loop, error type) are appended as one-hot dimensions.
- **Naming**: an LLM gets 5 representative runs per cluster (closest to the centroid) and returns
  `{name, description}` via JSON mode. There is a deterministic fallback name (top TF-IDF terms)
  if no LLM is available.
- **Trends**: each clustering job is a snapshot. Daily counts per cluster are tracked, and
  clusters are matched across snapshots by centroid cosine similarity so trend lines stay stable.

### 3.6 Failure → regression test
- Export produces a self-contained folder:
  `tests/abb_regressions/test_<slug>.py` and `cassettes/<run_id>.json`.
- The generated test uses the SDK pytest plugin:
  ```python
  @abb.regression(cassette="cassettes/run_123.json", mode="tools")
  def test_capital_lookup_wrong_args(abb_replay):
      result = abb_replay(my_agent.run)
      assert_final_answer_contains(result, "Canberra")
      assert_no_tool_loop(result, max_repeats=3)
  ```
- Pass conditions come from the run's failing assertion, a user-specified expected output, or a
  judge rubric (opt-in, because it needs an LLM in CI).
- **GitHub Action** (`action/`): runs pytest with JUnit output on the PR head and on the base
  branch (cached by base SHA), computes newly passing, newly failing and still failing tests, and
  posts or updates a single PR comment.
- An LLM is needed in CI for `tools` mode. The default action config starts an Ollama service
  container with a small model. `full`-mode tests need no LLM.

### 3.7 Judge calibration
- Calibration set: 30–50 runs, hand-labeled pass/fail in the UI (keyboard-driven labeling
  queue).
- The judge (a configurable rubric prompt and model) scores the same runs.
- Metrics: Cohen's κ, accuracy, precision/recall/F1 (fail = positive class), confusion matrix,
  and bootstrap 95% CIs.
- The judge is flagged **unreliable** if κ < 0.6, if n < 30, or if the CI lower bound is < 0.4.
  The UI lists every disagreement with the judge's rationale next to the human label.
- Rubric and model versions are stored with every score, so calibration reports are
  reproducible and comparable.

### 3.8 MCP server
- Implemented with the official `mcp` Python SDK (FastMCP), shipped as `agentblackbox[mcp]`,
  launched with `abb mcp` (stdio) or `abb mcp --http`.
- Tools: `search_runs(query, status, model, limit)`, `get_run(run_id, include_steps)`,
  `find_similar_failures(run_id | text, k)` (pgvector cosine), and
  `get_cluster_summary(cluster_id?)`.
- It is a thin client over the REST API, so it works against any AgentBlackBox server.

---

## 4. Data model (Postgres)

```
projects(id, name, slug, created_at)
api_keys(id, project_id→, name, prefix, hashed_key, created_at, last_used_at, revoked_at)

runs(id uuid, project_id→, trace_id unique, name, status[running|ok|error],
     outcome[pass|fail|unknown], outcome_source, model_primary, input jsonb, output jsonb,
     started_at, ended_at, latency_ms, input_tokens, output_tokens, cost_usd, step_count,
     tags text[], metadata jsonb,
     replay_of→runs nullable, branch_id→branches nullable)
     idx: (project_id, started_at desc), (project_id, outcome), gin(tags)

steps(id uuid, run_id→, span_id unique per project, parent_span_id, seq int,
      kind[invoke_agent|chat|execute_tool|mcp_call|custom], name,
      model, provider, params jsonb, input jsonb, output jsonb,
      tool_call_id, input_tokens, output_tokens, cost_usd,
      started_at, ended_at, latency_ms, error jsonb, cache_key, attributes jsonb)
      idx: (run_id, seq), (cache_key)

branches(id, parent_run_id→, fork_step_seq, overrides jsonb, tool_mode,
         status[queued|running|done|failed], child_run_id→runs, created_at)

jobs(id, project_id, type[replay|branch|embed|cluster|judge|calibrate|name_clusters],
     payload jsonb, status, attempts, locked_by, locked_at, run_after, error, created_at)

divergence_reports(id, original_run_id→, replay_run_id→, first_divergence_seq,
                   kind, alignment jsonb, summary jsonb)

labels(id, run_id→, source[human|assertion|judge], value[pass|fail], reason,
       judge_config_id→ nullable, created_by, created_at)
      unique(run_id, source, judge_config_id)

failure_embeddings(run_id→ pk, signature_text, embedding vector(384), model, created_at)
      idx: hnsw (embedding vector_cosine_ops)

clustering_snapshots(id, project_id, algorithm, params jsonb, created_at)
clusters(id, snapshot_id→, stable_key, name, description, size, centroid vector(384))
cluster_members(cluster_id→, run_id→, distance, is_exemplar)

judge_configs(id, project_id, name, model, rubric, version, created_at)
calibration_sets(id, project_id, name, run_ids uuid[])
calibration_reports(id, set_id→, judge_config_id→, n, kappa, precision, recall, f1,
                    accuracy, ci jsonb, confusion jsonb, reliable bool, created_at)

regression_exports(id, run_id→, path, assertion_spec jsonb, created_at)
```

Retention, partitioning and blob offloading for very large payloads are deferred. Large message
bodies stay in `jsonb` for v1, with a configurable per-field truncation limit in the SDK.

---

## 5. Folder structure

```
agentblackbox/
├── PLAN.md  CLAUDE.md  README.md  BENCHMARK.md  LICENSE (Apache-2.0)
├── docker-compose.yml          # postgres, api, worker, web, demo-runner; profile "ollama"
├── .env.example
├── Makefile                    # make up / test / lint / seed / bench (+ PowerShell equivalents documented)
├── .github/workflows/ci.yml    # lint, typecheck, tests (pg service), web build, coverage gate
├── sdk/
│   ├── pyproject.toml          # package: agentblackbox; extras: [openai, anthropic, langgraph, mcp]
│   ├── src/agentblackbox/
│   │   ├── __init__.py         # trace, step, tool, run context manager, assert_*
│   │   ├── semconv.py          # OTel GenAI attribute mapping
│   │   ├── context.py          # contextvars: current run/step
│   │   ├── exporter.py         # batching HTTP exporter
│   │   ├── cassette.py         # record / lookup / cache keys / normalizers
│   │   ├── replay.py           # replay + branch execution modes
│   │   ├── adapters/{openai.py, anthropic.py, langgraph.py}
│   │   ├── runner.py           # `abb runner` job poller
│   │   ├── testing/            # ScriptedLLM, pytest plugin, assertions
│   │   ├── mcp_server.py
│   │   └── cli.py              # abb runner | replay | export | mcp
│   └── tests/
├── server/
│   ├── pyproject.toml
│   ├── alembic/ + alembic.ini
│   ├── abb_server/
│   │   ├── main.py  config.py  db.py  auth.py  pricing.yaml
│   │   ├── models/             # SQLAlchemy ORM
│   │   ├── schemas/            # Pydantic I/O
│   │   ├── api/                # routers: traces, runs, steps, branches, replay, labels,
│   │   │                       #          clusters, judge, calibration, exports, projects, keys
│   │   ├── services/           # ingest, replay_diff, branching, clustering, embeddings,
│   │   │                       # judge, calibration, export, llm_client
│   │   └── worker/             # job queue + handlers
│   └── tests/                  # unit + API tests against real Postgres
├── web/
│   ├── app/                    # runs/, runs/[id]/, runs/[id]/branch/[bid]/, clusters/,
│   │                           # calibration/, settings/
│   ├── components/ (ui/ = shadcn)  lib/api/ (generated types + client)
│   └── tests/                  # vitest component tests + Playwright smoke test
├── demo/
│   ├── research_agent/         # agent, tools (search over offline corpus, calculator), prompts
│   ├── corpus/                 # small bundled document set + BM25 index
│   ├── tasks.jsonl             # ≥60 tasks with expected answers
│   ├── failure_modes.py        # seeded fault injection
│   ├── run_benchmark.py        # 200+ runs
│   ├── apply_fixes.py          # applies fixes found via ABB, re-runs, writes BENCHMARK.md + chart
│   └── seed.py                 # loads demo data so the UI is populated in one command
├── action/action.yml           # GitHub Action for regression tests
└── docs/                       # sdk.md, replay.md, deployment.md, mcp.md
```

---

## 6. Demo agent and benchmark

- **Research agent**: answers factual and numeric questions using `web_search` (BM25 over a
  bundled **offline** corpus, so no paid search API and it is deterministic) and `calculator`.
- **Task set**: about 60 tasks × several seeds/variants → 200+ runs. Each task has a checkable
  expected answer (assertion-based labels).
- **Seeded failure modes** (each toggled by a flag that also represents the "bug" to fix):
  1. Wrong tool arguments (unit or format mismatch passed to the calculator)
  2. Infinite or near-infinite search loop (no stop criterion)
  3. Ignoring tool results / hallucinated answer
  4. Tool error not handled (calculator raises on `^`)
  5. Context truncation dropping the key fact
  6. Answer-format violation
- **Benchmark flow**: `run_benchmark.py` records everything → clustering surfaces the modes →
  `apply_fixes.py` applies the corresponding fixes (prompt and tool-wrapper patches, each
  linked to the cluster that revealed it), re-runs the same task/seed matrix, and writes
  before/after failure rates per cluster to `BENCHMARK.md` with a matplotlib PNG chart.
- `BENCHMARK.md` states honestly which LLM backend was used and which failures were injected.

---

## 7. Testing and quality strategy

- **Backend**: pytest, pytest-asyncio, httpx `AsyncClient`. Tests run against real Postgres with
  pgvector (CI service container; locally via compose). Coverage target is ≥70% overall on
  `services/` (replay diff, branching, clustering, calibration). CI enforces it with
  `--cov-fail-under`.
- **SDK**: unit tests with `ScriptedLLM` and fake tools; cassette round-trips; property tests
  (hypothesis) for cache-key canonicalization.
- **ML logic**: clustering tested on synthetic, well-separated embeddings; calibration metrics
  checked against sklearn reference values and hand-computed κ examples.
- **Frontend**: ESLint and `tsc --noEmit`; vitest for diff/timeline components; one Playwright
  smoke test against seeded data in CI.
- **Lint and types**: `ruff check` + `ruff format --check`, `mypy --strict` on `sdk/` and
  `server/`.
- **Python tooling**: `uv` for env and dependency management (it also installs Python 3.12).

---

## 8. Milestones and acceptance criteria

| # | Milestone | Deliverables | Done when |
|---|---|---|---|
| **M1** | Scaffold, Compose, DB schema, CI | Monorepo layout, `docker-compose.yml` (postgres+pgvector, api, worker, web), Alembic migration with full schema, FastAPI `/healthz`, Next.js shell with shadcn, CI workflow (ruff, mypy, pytest, eslint, tsc, build), CLAUDE.md, `.env.example` | `docker compose up` gives a healthy API and web shell; migration up/down test passes; CI green |
| **M2** | SDK + ingest + runs UI | `@abb.trace`, `abb.run()` ctx manager, `@abb.tool`, OpenAI/Anthropic adapters, LangGraph callback adapter, batching exporter; `POST /v1/traces` (idempotent), runs/steps API with filters; Runs list + Run detail (timeline, expandable tool calls, token/cost bars); project + API key settings | Instrumented example script shows up in the UI; ingest idempotency and adapter tests pass |
| **M3** | Deterministic replay | Cassette record/lookup, normalizers, `tools`/`full` modes, miss policies, `abb runner`, replay jobs, divergence alignment + report, UI "Replay" button + divergence panel | A replayed demo run with an unchanged model shows no divergence (full mode); a changed model reports the correct first divergent step; core coverage ≥70% |
| **M4** | Branching + diff | Branch API + jobs, overrides (model/system prompt/params/tool result), fork-from-step in timeline, side-by-side diff view (steps, outputs, cost, latency, outcome) | Branching from step N replays steps < N exactly and diverges at N; diff tests pass |
| **M5** | Labeling + clustering + dashboard | Assertion labels from SDK, human labeling UI, judge labels, signature builder, fastembed embeddings, HDBSCAN/k-means, LLM naming with fallback, snapshot matching, clusters dashboard (sizes, trends, examples) | Synthetic seeded failures cluster into their modes (adjusted Rand ≥ 0.7 in a test fixture) |
| **M6** | Regression export + GitHub Action | Export endpoint + UI button, pytest plugin, generated test + cassette, `action/` with base/head delta comment, example workflow | An exported test fails on the buggy agent and passes after the fix; action tested with `act` or a fixture repo |
| **M7** | Judge calibration | Judge configs, labeling queue, judge scoring jobs, κ/P/R/F1/CI, disagreement view, reliability warnings | Metric tests match sklearn; the UI warns on a fixture with κ < 0.6 |
| **M8** | MCP server | `abb mcp` with the 4 tools, stdio + HTTP, docs with a Claude Desktop / IDE config snippet | MCP tool tests via the in-memory client pass |
| **M9** | Demo agent, benchmark, seed | Research agent, corpus, tasks, failure injection, `run_benchmark.py` (200+ runs), `apply_fixes.py`, `BENCHMARK.md` + chart, `make seed` | A single command populates the UI with runs, clusters, a calibration report and branches; BENCHMARK.md is generated |
| **M10** | Polish + docs | README (pitch, Mermaid diagram, quickstart, SDK snippet, screenshot placeholders, design decisions & tradeoffs), docs/deployment.md, UX polish, optional OTLP JSON ingest | Fresh clone → `docker compose up` → `make seed` works per README; all checks green |

After each milestone: run all tests, fix failures, commit with a clear message, and post a summary
of what works and what comes next.

---

## 9. Environment notes and risks

- **This machine currently has no Docker** (`docker: command not found`) and Python 3.10.5
  (Node 24 is present). Plan: use `uv` to provision Python 3.12 locally. Docker Desktop is needed
  to run Compose and the Postgres-backed tests. Until then, I can write and unit-test pure logic,
  but DB/integration tests and `docker compose up` cannot be verified locally (CI will verify
  them).
- **Local LLM speed**: 200+ agent runs on a CPU-only Ollama 7B model could take hours. See
  decision D2.
- **Replay fidelity** depends on agents routing all non-determinism through instrumented tools.
  This will be documented clearly; un-instrumented side effects (time, randomness, direct HTTP)
  break determinism. Helpers `abb.now()` and `abb.random()` are cached too.
- **LangGraph API churn**: the adapter targets the callback interface and is pinned to a minor
  version range.
- **OTel GenAI semconv** is still in development status; the mapping layer isolates changes.

---

## 10. Decisions needed before M1

| # | Question | My recommendation |
|---|---|---|
| D1 | **Default local LLM**: Ollama in an optional compose profile (`--profile ollama`), with model `qwen2.5:7b-instruct` (judge, naming, demo) and a fallback of `qwen2.5:1.5b` for CI/low-RAM machines? | Yes |
| D2 | **Benchmark LLM backend**: support both a real LLM (Ollama/any OpenAI-compatible) **and** a fast `scripted` policy mode (deterministic simulated agent policy with injected failures) used for `make seed`, CI, and a quick benchmark. BENCHMARK.md reports which mode was used and includes a real-LLM run if feasible. | Yes; otherwise seeding takes hours |
| D3 | **No user accounts in v1** (single-user, project API keys only). | Yes |
| D4 | **Offline search corpus** for the demo `web_search` tool (no paid or online search API). | Yes |
| D5 | **Embeddings via fastembed (ONNX)** instead of sentence-transformers/torch, to keep images small. | Yes |
| D6 | **Postgres job queue** instead of Redis/Celery. | Yes |
| D7 | **License**: Apache-2.0. | Yes |
| D8 | **Install Docker Desktop** on this machine (needed to verify Compose and DB tests locally), and allow `uv` to install Python 3.12. | Needed from you |
