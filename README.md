# SYNQ — Autonomous Multi-Agent Research Engine

SYNQ turns a natural-language research question into a cited,
evidence-grounded, self-verified markdown report. It's not a chatbot
wrapper — it's a real multi-stage pipeline: intent classification →
adaptive planning → parallel specialist agents (retrieval, GitHub,
arXiv, web, graph, math) → knowledge fusion → LLM reasoning
(selectively multi-path, with self-critique) → grounding verification
→ reflection → semantic memory → an evaluated, traceable report — built
as a real [LangGraph](https://github.com/langchain-ai/langgraph) state
graph behind a FastAPI service, with a live observability dashboard.

A normal chatbot does `question → LLM → answer`. SYNQ does
`question → intent → plan → parallel specialist agents → evidence
fusion → reasoning → verification (retry on failure) → reflection →
memory → evaluated, cited report`, and every stage's output — including
every LLM call's token usage and every tool call's outcome — is
inspectable via `/trace`, `/metrics`, and `/dashboard`.

**Everything below is labeled by verification status, not aspiration.**
✅ means run for real on this project and confirmed working; ⚠️ means
written and unit-tested but not exercised against a live external
service; nothing here is claimed without saying which is true. See
["Honest status"](#honest-status-real-vs-scaffold) and ["What's still
not done"](#whats-still-not-done) for the full breakdown.

**At a glance:**
[Docker Compose](#quickstart-docker-compose-verified) (app + Postgres/pgvector + Neo4j) verified locally · live [Google Gemini](#llm-providers) reasoning verified in Docker/Compose · [189 tests passing](#verified-locally), 2 skipped, [Ruff](https://docs.astral.sh/ruff/) clean · 8-metric [evaluation layer](#architecture-current) (faithfulness, hallucination rate, citation accuracy, retrieval quality, planning efficiency, tool-usage quality, cost, latency) · deterministic [context-selection optimization](#performance-optimization) cutting reasoning input tokens by 42% · a fixed [stored-XSS](#security) and other release-readiness findings closed with regression tests.

## Quickstart (Docker Compose, verified)

This is the actual verified path — the same commands used to confirm
the stack locally, not an illustrative example.

```bash
cp .env.example .env
# edit .env: set LLM_BACKEND=gemini and GEMINI_API_KEY=your-real-key
# (or leave LLM_BACKEND=anthropic and set ANTHROPIC_API_KEY instead)

docker compose up --build
# starts three services: app (port 8000), postgres/pgvector (5432), neo4j (7474/7687)

curl localhost:8000/health
# {"status": "ok", "active_llm": "gemini:gemini-3.6-flash"}

curl -X POST localhost:8000/research -H 'content-type: application/json' \
  -d '{"query": "Compare vector databases, knowledge graphs, and relational stores for RAG, and recommend one"}'
# returns {"run_id": "...", "status": "queued", ...} in well under a second —
# the pipeline itself runs in the background

curl localhost:8000/research/<run_id>/status   # poll until status=completed
curl localhost:8000/research/<run_id>/report   # final markdown report
open http://localhost:8000/dashboard           # live run inspector
```

`docker compose up --build` was run for real on this project — the app
image builds, all three services pass their healthchecks, and a real
`POST /research` run with `LLM_BACKEND=gemini` produced a genuine
Gemini-generated report (`reasoning_model_used =
"gemini:gemini-3.6-flash"`, non-zero `cost_usd`). See ["Verified
locally"](#verified-locally) for exactly what was confirmed and how.

### Without Docker

```bash
pip install -r requirements.txt
cp .env.example .env   # optional — without any LLM key, reasoning runs on a labeled deterministic template
uvicorn app.api.main:app --reload
```

Without an LLM key set, the reasoning stage runs on a labeled
deterministic template so the whole pipeline still works end-to-end —
check `reasoning_model_used` in the response
(`template:deterministic` vs. `gemini:gemini-3.6-flash` /
`claude:claude-sonnet-5`) to see which path actually ran. Postgres/
Neo4j aren't required this way — the app defaults to local
FAISS/SQLite/NetworkX storage.

Run tests: `pytest tests/ -v` — **189 passed, 2 skipped** (the 2 skip
only on this Windows/Python 3.13 dev machine, where the embedded-
Postgres test dependency has no wheel; see ["Dev environment
notes"](#dev-environment-notes)). No external services required
either way. Lint: `ruff check app tests` — clean.

## Architecture (current)

```mermaid
flowchart TD
    Q["Research query"] --> N1["Intent classification"]
    N1 --> N2["Adaptive planner"]
    N2 --> AG["Specialist agents\n(parallel, asyncio.gather)"]
    AG --> A1["Research"]
    AG --> A2["Knowledge"]
    AG --> A3["GitHub"]
    AG --> A4["GraphRAG"]
    AG --> A5["ArXiv"]
    AG --> A6["Web search"]
    A1 --> FU["Knowledge fusion\n(content-derived clustering)"]
    A2 --> FU
    A3 --> FU
    A4 --> FU
    A5 --> FU
    A6 --> FU
    FU --> CS["Context selection\n(deterministic evidence budgeting)"]
    CS --> RE["Reasoning\ndirect, or Tree-of-Thoughts + Debate"]
    RE --> VE["Verification\n(retry loop)"]
    VE --> RF["Reflection"]
    RF --> ME["Semantic memory"]
    ME --> RP["Report"]
    RP --> EV["Evaluation\n8 metrics"]
    EV --> TR["Trace store\n/trace, /metrics, /dashboard"]
```

Every agent above calls a typed `Tool` through `ToolRegistry.execute()`
(no agent embeds HTTP/search/exec logic directly); `calculator`,
`python_execute`, and `sql_execute` are also registered and callable
the same way. Every node's timing is captured
(`node_timings_ms`), every LLM call is logged
(`PipelineState.llm_calls`, cumulative — see ["Cumulative LLM usage
accounting"](#performance-optimization)), and every tool call is traced
(`ToolCallRecord`, with secrets redacted). The full trace persists to
SQLite and is served by `/research/{run_id}/trace`, `/runs`, and
`/dashboard`.

Two stages worth calling out specifically, since they're the most
recent additions:

- **Context selection** (`app/core/context_selection.py`): a
  deterministic, no-embedding evidence selector that picks a relevant,
  deduplicated, budget-capped *subset* of fused evidence for each
  reasoning LLM call, instead of serializing the entire evidence pool
  every time. It never touches `PipelineState.fused_knowledge` itself —
  verification, reflection, report generation, and evaluation all read
  the full evidence pool directly from pipeline state, so reducing what
  goes into a reasoning *prompt* never reduces what the rest of the
  pipeline can ground against. See ["Performance
  optimization"](#performance-optimization) for real before/after
  numbers.
- **Evaluation** (`app/core/evaluation.py`): eight real, run-derived
  metrics — `faithfulness`, `hallucination_rate`, `citation_accuracy`
  (5-category keyword-overlap claim grounding), `retrieval_quality`
  (explicitly-labeled heuristic), `planning_efficiency` (deterministic,
  from the real plan cross-referenced against actual agent results),
  `tool_usage_quality` (deterministic, from the real tool-call log),
  `cost_usd`/`input_tokens`/`output_tokens` (cumulative across *every*
  LLM call the run made, not just the last one), and `latency_ms`.
  Every `compute_*` function returns its score alongside a breakdown of
  the real intermediate signals that produced it
  (`PipelineState.eval_breakdown`, surfaced to `/metrics` and the
  dashboard) — nothing here is a synthetic placeholder number.

Storage backends are pluggable at every layer (env-var selected):
FAISS↔PgVectorStore, SQLite↔PostgresMemoryStore, NetworkX↔Neo4jGraphStore,
and Claude-direct↔Bedrock↔Gemini for reasoning — see the status table
below for exactly which paths are execution-verified versus written-
and-unit-tested-only.

## Honest status: real vs. scaffold

| Layer | Status |
|---|---|
| LangGraph orchestration, parallel agents, verification feedback loop | ✅ Real, tested |
| Content-derived knowledge fusion (topic-agnostic clustering + contradiction detection) | ✅ Real, tested — `app/core/fusion.py` |
| Context-selection optimization (deterministic evidence budgeting for reasoning calls) | ✅ Real, tested, benchmarked against a live Gemini run — `app/core/context_selection.py` |
| Selective Tree-of-Thoughts + Debate | ✅ Real, tested, branch-specific context selection (each branch scores evidence against its own lead cluster, not a shared full dump) |
| Adaptive planner (intent-dependent agent selection) | ✅ Real, tested — `app/core/planner.py` |
| FastAPI service — `/research` (async, 202+background), `/research/{run_id}` (+`/status`,`/report`,`/evidence`,`/metrics`,`/trace`), `/health`, `/runs`, `/dashboard` | ✅ Real, tested, all target-spec endpoints present |
| GitHub Agent | ✅ Real live call to `api.github.com` — can be rate-limited unauthenticated (see below) |
| Hybrid search, reranker, multi-hop, GraphRAG, parent-child retrieval, context compression | ✅ Real, tested — reranker is lexical, **not neural** (no HF cross-encoder weights fetched; disclosed, not hidden) |
| Four-tier memory (working/episodic/semantic/long-term-profile) | ✅ Real, tested — semantic tier merges across runs by concept (support-weighted confidence), retrieved selectively during planning |
| Evaluation layer — 8 metrics: faithfulness, hallucination_rate, citation_accuracy, retrieval_quality, planning_efficiency, tool_usage_quality, cost_usd, latency_ms | ✅ Real, tested — computed from each run's own claims/evidence/plan/tool-calls/token-usage, never synthetic |
| Cumulative LLM usage accounting (`llm_calls`, cost/tokens across every call in a run) | ✅ Real, tested — previously only the *last* LLM call's usage was tracked; fixed and regression-tested |
| Observability (per-node timings, agent/tool call outcomes, reasoning strategy, context-selection stats, persisted trace, dashboard) | ✅ Real, tested |
| Tool registry (10 tools) | ✅ Real, tested — `app/tools/`. Every call is traced regardless of outcome, with secrets redacted |
| `python_execute` sandbox | ✅ Real — subprocess-isolated, AST import-allowlist, dunder-access rejection, killable timeout; re-verified against 16 known restricted-exec escape patterns |
| `sql_execute` | ✅ Real — read-only by default with explicit trusted-write opt-in, real query timeout |
| ArxivAgent (live arXiv search) | ✅ Live-verified — real papers returned for a live query |
| GitHubAgent (live GitHub search) | ⚠️ Live calls work, but unauthenticated `api.github.com` has a low rate limit — degrades gracefully to "no results" rather than failing the run |
| WebSearchAgent (Claude server-side web_search) | ⚠️ **Not execution-verified** — no live Anthropic API key exercised against it in this environment; unit-tested against a mocked client only |
| Vector store: pgvector / Memory store: Postgres | ✅ Adapter code execution-verified against a real (embedded) Postgres 16 + pgvector via `pgserver` in `tests/test_phase4.py`; the `postgres` service in `docker-compose.yml` starts and passes its healthcheck as part of the verified Compose stack, using the same adapter code path |
| Neo4j | ✅ **Compose service verified running** (starts, passes healthcheck) as part of the verified stack; `Neo4jGraphStore` adapter code itself is written but not yet execution-verified against it (`GRAPH_STORE_BACKEND` defaults to `networkx`) |
| AWS Bedrock swap-in | ⚠️ Real code against boto3's documented request/response shape, unit-tested with a mocked client. **Not execution-verified against a live AWS account** |
| Google Gemini swap-in (`LLM_BACKEND=gemini`) | ✅ **Live-verified in Docker and in Docker Compose** — real `POST /research` runs, in the built image and in the full Compose stack, with a real `GEMINI_API_KEY`, produced reports with `reasoning_model_used = "gemini:gemini-3.6-flash"` and non-zero `cost_usd`. Built against the current official `google-genai` SDK (v2.20.0), not the deprecated `google-generativeai` package |
| Docker build | ✅ **Verified** — `docker build` / the `app` service in `docker compose up --build` complete successfully |
| Docker Compose (app + postgres/pgvector + neo4j) | ✅ **Verified locally** — all three services start and pass their healthchecks; env vars (including `GEMINI_API_KEY`/`GEMINI_MODEL`) are correctly forwarded from `.env` into the `app` container |
| Terraform / ECS / RDS / ALB+ACM / Autoscaling / Bedrock IAM | ✅ `terraform fmt` + `init` + `validate` all pass against the real `hashicorp/aws` provider schema. **`terraform plan`/`apply` were never run — no AWS account is provisioned against this configuration, and actual AWS deployment remains unverified** |
| Neo4j (managed, in Terraform) | Deliberately not a Terraform resource — no first-class AWS provider support; Neo4j Aura or self-hosted EC2, documented in `infra/main.tf`, not provisioned |
| CI (GitHub Actions) | ✅ Test/lint/docker-build/terraform-validate jobs run for real once pushed. Manual-only `deploy` job — correctly written but will fail until AWS OIDC + Terraform secrets are configured |

## Performance optimization

**Problem** (found while auditing LLM context usage): `reason()`
serialized the *entire* fused-evidence pool as pretty-printed JSON into
every reasoning LLM call. Tree-of-Thoughts made this worse — each
branch called the LLM with the identical full evidence set (only
cluster *order* differed, not content), so 3 branches meant paying for
the same ~74k-input-token context three times over.

**Fix**: `app/core/context_selection.py` adds a deterministic, no-
embedding evidence selector (`select_evidence_context`) that scores
each evidence item by query relevance, focus-cluster relevance,
confidence, and stance signal — all derived from data the pipeline
already computes, no extra model calls — then picks a deduplicated,
budget-capped subset per call. It guarantees the focus cluster's own
evidence is included, guarantees at least one supporting and one
contradicting item survive for any disputed cluster, and guarantees
source diversity within budget. Each Tree-of-Thoughts branch now scores
evidence against *its own* lead cluster instead of reordering the same
full dump — branch independence is preserved by construction, not by
accident.

This is a prompt-construction change only.
`PipelineState.fused_knowledge` — what verification, reflection, report
generation, and evaluation all read — is completely untouched; nothing
downstream of reasoning sees less evidence than before.

**Real before/after benchmark**, same query (the long-term memory-
architecture research question used to validate SYNQ's original
generalization), same deployment, live Gemini calls:

| Metric | Before (run `218bcadd06`) | After (run `db48d8760d`) | Change |
|---|---|---|---|
| Input tokens | 6,931 | 3,994 | **−42.4%** |
| Output tokens | 1,557 | 1,750 | +12.4% |
| Total tokens | 8,488 | 5,744 | **−32.3%** |
| Cost (USD) | $0.044148 | $0.038232 | **−13.4%** |

Cost fell by less than the input-token reduction because output tokens
— which this optimization doesn't target, and which vary with what the
model chooses to write — actually grew slightly between runs, and this
project's fallback pricing weights output tokens 5× input ($15/M vs.
$3/M for a model not in the known-pricing table). The optimization's
target was reasoning-context size, not output length, and quality was
checked, not assumed from the token count alone: `tests/test_context_
selection.py` (24 tests) covers relevance scoring, the contradiction-
preservation guarantee, source-diversity guarantee, budget enforcement,
and dedup correctness; the full 189-test suite (including citation-
accuracy, faithfulness, and Tree-of-Thoughts/Debate regression tests)
passes unchanged after the optimization.

Tunable via env vars (documented in `.env.example`):
`TOT_MAX_EVIDENCE_ITEMS` (default 6), `TOT_MAX_CONTEXT_CHARS` (default
4000), `DEBATE_MAX_EVIDENCE_ITEMS` (default 4).

## Security

- **Stored XSS, fixed**: the dashboard's runs-list previously rendered
  the user-supplied `query` unescaped into `innerHTML`, and the
  dashboard polls `/runs` every 5 seconds automatically — a malicious
  query string would have executed in any browser with the dashboard
  open. Fixed with a consistent `esc()` helper used on every piece of
  user- or externally-sourced text rendered into the DOM, with a
  regression test.
- **Sandbox validation**: `python_execute` runs in a separate
  subprocess with an AST-based import allowlist, rejection of dunder-
  based attribute access, and a real killable timeout — re-verified
  this project against 16 known restricted-exec escape patterns (dunder
  gadget chains, `globals()`/`vars()`, `getattr` bypass attempts,
  disallowed imports), all correctly rejected. Documented honestly as
  layered defense (POSIX resource limits don't apply on Windows, where
  the timeout is the enforced boundary), not claimed as a full OS-level
  sandbox. `sql_execute` defaults to read-only (`SELECT`/`WITH`) with
  an explicit `allow_write=True` opt-in, and enforces a query timeout.
- **Untrusted external content**: GitHub repo descriptions are
  attacker-influenceable, unbounded-length external text — a real
  public repo was found during this project's own testing with a
  ~55,000-character description; evidence built from it is now capped
  to 300 characters so one pathological description can't dominate a
  reasoning context budget.
- **Secret handling**: API keys are read from environment variables
  only — never hardcoded, never logged, never returned in any API
  response, and excluded from the Docker build context (`.dockerignore`)
  and from version control (`.gitignore`), both of which list `.env`
  explicitly. `ToolRegistry`'s call tracing sanitizes recorded
  input/output before persisting it. The logging added to the Debate
  and reasoning LLM-failure paths (for diagnosability — see ["LLM
  providers"](#llm-providers)) is deliberately narrow: run ID, model
  name, exception type, and a capped message only — never the prompt,
  never retrieved evidence content, never a credential. `docker compose
  config` output was, at one point during this project's own debugging,
  displayed unredacted and briefly exposed a real key value in a tool
  transcript; the key was flagged for rotation immediately and all
  later verification was redone through a script that reports only
  presence/length, never the value — a concrete reminder of why secret-
  bearing command output should always be redacted before display, not
  just before commit.

## Verified locally

Run for real in this environment, not assumed from code review:

- `docker build` / `docker compose up --build` — the app image builds
  and all three Compose services (`app`, `postgres`, `neo4j`) start and
  pass their healthchecks.
- A real `POST /research` run inside the built Docker image, and
  separately inside the full Compose stack, with `LLM_BACKEND=gemini`
  and a real `GEMINI_API_KEY` — produced a genuine Gemini-generated
  report (`reasoning_model_used = "gemini:gemini-3.6-flash"`, non-zero
  `cost_usd`), not the labeled deterministic fallback.
  `docker-compose.yml`'s `app.environment` forwards `GEMINI_API_KEY`/
  `GEMINI_MODEL` explicitly — a real gap found and fixed this project
  (Compose auto-loads `.env` for variable *substitution*, but each var
  still has to be listed under `app.environment` to actually reach the
  container).
- The context-selection optimization's before/after benchmark above —
  two live Gemini runs, same query, same deployment.
- `pytest tests/ -v` — **189 passed, 2 skipped**.
- `ruff check app tests` — clean.
- `terraform fmt -check` / `terraform init -backend=false` / `terraform
  validate` — all pass against the real `hashicorp/aws` provider
  schema (a standalone terraform binary, no Docker/package-manager
  install needed).

## What's still not done

Tracked honestly rather than left implicit:

- **AWS deployment**: Terraform is real-validated (`fmt`/`init`/
  `validate` all pass), but `plan`/`apply` were never run — no AWS
  account is provisioned against this configuration, so actual AWS
  deployment is unverified.
- **AWS Bedrock**: written against boto3's documented request/response
  shape and unit-tested with a mocked client, but not execution-
  verified against a live AWS account.
- **WebSearchAgent**: not execution-verified with a live Anthropic API
  key — unit-tested against a mocked client only.
- **GitHub search**: real live calls work, but unauthenticated
  `api.github.com` access is rate-limited; the agent degrades
  gracefully (returns no evidence, doesn't fail the run) but results
  can be inconsistent run to run for that reason.
- **Reranking**: still lexical (BM25-style), not a neural cross-
  encoder — disclosed via the reranker's own inspectable `signals`
  dict, not hidden behind a generic score.
- **Neo4j**: the Compose service itself is verified running, but
  `Neo4jGraphStore` (the adapter code that would actually read/write
  it) hasn't been execution-verified against it yet — `GRAPH_STORE_
  BACKEND` defaults to the already-verified local NetworkX path.

## LLM providers

Three real provider implementations behind the same `LLM` interface
(`app/adapters/llm.py`) — reasoning code never knows or cares which one
is active; `reasoning.model_used` in every report/trace tells you.
Cumulative usage across every LLM call a run makes (not just the last
one) is tracked via `PipelineState.llm_calls` and rolled up into
`eval_scores.cost_usd`/`input_tokens`/`output_tokens`/`total_tokens`.

| Provider | `LLM_BACKEND` | Required env | Verification status |
|---|---|---|---|
| Anthropic (direct) | `anthropic` (default) | `ANTHROPIC_API_KEY` | ✅ Real, used throughout this project's own development |
| AWS Bedrock | `bedrock` | standard AWS credential resolution + `BEDROCK_MODEL_ID`, `AWS_REGION` | ⚠️ Written against boto3's documented shape, mock-tested only — not execution-verified against a live AWS account |
| Google Gemini | `gemini` | `GEMINI_API_KEY`, optionally `GEMINI_MODEL` | ✅ **Live-verified in Docker and Docker Compose** — real runs produced `reasoning_model_used = "gemini:gemini-3.6-flash"` with non-zero `cost_usd`. Built against the current official `google-genai` SDK (v2.20.0, not the deprecated `google-generativeai` package) |

Gemini defaults to `gemini-3.6-flash` if `GEMINI_MODEL` is unset.
Whichever backend is selected, if construction fails (missing/invalid
credentials, unreachable endpoint) `get_llm()` falls back to the
labeled `StubLLM` rather than crashing the pipeline — same behavior
for all three providers.

**Two incidents found and fixed while getting Gemini working live**,
both worth keeping visible rather than quietly patched:

1. The original default model, `gemini-2.5-flash`, is deprecated for
   new API keys — Google's API returns a 404 naming its replacement
   directly. The failure was correctly labeled in the report
   (`reasoning_model_used = "template:deterministic (llm call failed)"`)
   but the *actual* reason was invisible, because the LLM-failure
   handler caught the exception with no logging at all. Fixed the
   default to `gemini-3.6-flash` and added scoped `logging.warning(...)`
   calls (in both `reasoning.py` and `tree_of_thoughts.debate()`) so a
   future provider failure is diagnosable from `docker logs` — run ID,
   model, exception type, and a capped message, never the prompt or
   evidence content.
2. Separately, a Compose-only run failed even with the model fixed:
   `docker-compose.yml`'s `app.environment` listed `LLM_BACKEND` but
   not `GEMINI_API_KEY`/`GEMINI_MODEL`, so the key never reached the
   container despite being present in `.env` on the host. Fixed by
   adding both to `app.environment`; verified via a redacted `docker
   compose config` check and a real run afterward. A later Compose run
   that also failed was root-caused to a `429 RESOURCE_EXHAUSTED` —
   free-tier daily quota exhaustion on the Gemini account, not a code
   defect — confirmed by reproducing the call directly and reading the
   real exception from logs; no code was changed for that one.

Run with Gemini directly (outside Docker) once you have a real key:

```bash
export LLM_BACKEND=gemini
export GEMINI_API_KEY=your-real-key
export GEMINI_MODEL=gemini-3.6-flash   # optional, this is already the default
uvicorn app.api.main:app --reload
```

## What changed to get here (SYNQ rename + generalization)

The inherited pipeline was genuinely well-engineered but its fusion,
reasoning, and planning layers were hardcoded to one demo topic ("AI
agent memory architectures") via a fixed 5-category keyword dict. It
produced a great report for that one query and a thin, mostly-empty
comparison table for anything else. This pass:

- Renamed the project to SYNQ throughout the user-facing surface (API
  title/metadata, dashboard).
- **Generalized `fusion.py`**: clusters are now derived from the
  evidence's own content (greedy keyword-frequency grouping, capped at
  `MAX_CLUSTERS`) instead of a fixed taxonomy, and contradiction
  detection uses a generic positive/negative-framing signal across
  independent sources instead of one hardcoded check.
- **Generalized `reasoning.py`**'s deterministic (no-API-key) fallback
  so it derives its comparison-table assessment and recommendation from
  each cluster's own evidence instead of a fixed cluster-name → note
  lookup.
- **Made `planner.py` intent-adaptive**: which specialist agents run,
  and what their subtask descriptions say, now depends on the actual
  query and its classified intent, not a fixed task list.
- **Wired Tree-of-Thoughts + Debate into the graph** — implemented but
  never called before this pass. It runs selectively: only when a
  recommendation is requested and there are 2+ real evidence clusters
  to weigh. The strategy used, per-branch grounding scores, and (as of
  the context-selection optimization) per-branch context-selection
  stats are real fields on `PipelineState`, persisted to the trace
  store and shown in the report header.

### Phase 1: real tool registry

`app/tools/` provides a typed `Tool` ABC (pydantic `Input`/`Output`
models, real JSON schemas) and a `ToolRegistry` that owns registration,
lookup, timeout-enforced execution, and call tracing. Ten tools are
registered: `calculator`, `python_execute`, `sql_execute`,
`vector_search`, `documentation_search`, `graph_search`,
`memory_search`, `github_search`, `arxiv_search`, `web_search`. Agents
only shape a tool's structured output into `Evidence` — retrieval/HTTP/
compute logic lives in the tools, reachable through one call site
(`registry.execute(...)`). 21 tests in `tests/test_tools.py`.

### Phase 2: asynchronous research API

`POST /research` creates a `ResearchJob` (tracked in `JobStore`) and
returns `run_id` immediately instead of blocking the HTTP worker for
the whole pipeline run — confirmed against a real running server: 74ms
response while the actual pipeline runs in a FastAPI `BackgroundTask`.
`current_stage`/`progress` reflect real per-node completion events via
`graph.stream(stream_mode="updates")`, not a simulated progress bar.
New endpoints: `/research/{run_id}` (full state), `/status`, `/report`,
`/evidence`, `/metrics` — each returns 409 rather than a fabricated 200
if the run hasn't completed. A pipeline exception becomes
`status=failed` with a real error message, never a crashed process. 12
tests in `tests/test_api_async.py`.

### Phase 3: semantic memory

A `SemanticMemory` object (concept, statement, domain, source_run_ids,
confidence, provenance, related_concepts, support_count) is distilled
at the end of every run from `fused_knowledge`'s clusters — only
clusters with 2+ evidence items or explicit cross-source agreement are
consolidated. `memory_id` is deterministic from `(user_id, concept)`,
so a re-encountered concept *merges* (support-weighted confidence,
unioned provenance) rather than duplicating — verified directly against
the SQLite table across repeat runs. Retrieval ranks by keyword overlap
and returns only memories with actual overlap. 7 tests in
`tests/test_semantic_memory.py`.

### Phase 4: research control center dashboard

`/dashboard` is a research control center — run summary, pipeline stage
flow with per-node timing, task dependency graph, tool calls, evidence
(with a derived supporting/contradicting/neutral stance and citation
ID), verification, memory, evaluation (all 8 metrics, with hover
tooltips showing each formula), context-efficiency stats, and the
rendered final report — all reading off endpoints that already return
real data. In-progress runs poll and re-render live. A single self-
contained HTML page, no external CSS/JS dependency.

### Phase 5: infrastructure validation

`terraform fmt -check` found and fixed real alignment issues in
`main.tf`; `terraform init -backend=false` downloaded the real
`hashicorp/aws` provider from the registry; `terraform validate` passed
— genuine schema-aware validation against real AWS resource schemas,
not just HCL syntax parsing. Runs as a real CI job
(`terraform-validate` in `.github/workflows/ci.yml`) and as a pytest
test that skips gracefully without a `terraform` binary on `PATH`.
`terraform plan`/`apply` were deliberately not run — no AWS credentials
are configured, and `apply` requires explicit authorization this
project hasn't been given.

## Release-readiness audit

A full pass over the repo for bugs, security issues, inconsistencies,
missing tests, and config/doc mismatches. Fixed: the stored-XSS
described in ["Security"](#security) above; a real schema-migration gap
in `TraceStore` (columns added after the table's original release had
no `ALTER TABLE` path, so a pre-existing local `data/traces.db` would
crash on the next write — now migrates, with a regression test);
`.env.example` was missing env vars the code actually reads
(`TOT_MAX_BRANCHES`, `SQL_TOOL_DEFAULT_DSN`, and later the context-
selection budget vars); no `.dockerignore` existed; `POSITIVE_MARKERS`/
`NEGATIVE_MARKERS` were duplicated verbatim in three places —
consolidated to one definition in `fusion.py`; `GitHubAgent` had zero
dedicated tests despite being structurally identical to agents that
did; `JobStore` and `PostgresMemoryStore`'s semantic-memory methods had
no direct test coverage. All closed with new tests
(`tests/test_security.py`, `tests/test_job_store.py`, and additions to
`tests/test_tools.py`/`test_phase3.py`/`test_phase4.py`). The
`python_execute` sandbox was re-verified against 16 known restricted-
exec escape patterns beyond the 2 the original tests covered — all
correctly rejected.

**One finding intentionally left as documentation, not code**: on a
verification retry, `node_timings_ms` overwrites (doesn't accumulate) a
re-run node's duration, so `total_latency_ms` slightly undercounts total
work done across a retry. Pre-existing, low severity (retries are
bounded and relatively rare), and fixing it properly means changing
`node_timings_ms`'s shape, which ripples through `report.py`/
`trace_store.py`/`dashboard.py`/`evaluation.py` for a cosmetic-only fix.
Flagged rather than restructured.

## Dev environment notes

This project's development happened primarily on Windows with Python
3.13, with Docker available and used for the verification described
above. One thing that follows from the Windows/Python 3.13 combination
specifically:

- `pgserver` (the embedded-Postgres package `tests/test_phase4.py`
  needs for real pgvector/Postgres integration tests) has no published
  wheel for Windows + Python 3.13, so those 2 tests skip via
  `pytest.importorskip` on this machine rather than run — a local
  test-environment gap, not a code regression. Run
  `tests/test_phase4.py` on Linux/WSL/CI (where `pgserver` has a wheel)
  to re-verify directly. The Compose `postgres` service itself runs and
  passes its healthcheck regardless — see ["Verified
  locally"](#verified-locally).

## Cost tracking note

`cost_usd` uses Claude Sonnet 5's introductory pricing ($2/$10 per
million input/output tokens), scheduled to move to standard pricing
($3/$15) on **September 1, 2026**; Gemini and any model not in
`PRICING_PER_MILLION` fall back to a conservative $3/$15-per-million
default. `PRICING_PER_MILLION` in `app/core/evaluation.py` is a best-
effort snapshot, not a live price feed — check each provider's current
pricing page before relying on it for real budgeting.

## Why some things are stubs, not fakes

Every fallback path is labeled in the actual output, not hidden:
- `reasoning.model_used` tells you exactly which LLM (or template)
  produced the reasoning section of any given report, and
  `reasoning_strategy` tells you whether it took the direct path or the
  selective Tree-of-Thoughts + Debate path.
- Agent evidence carries a `source` field (`curated_paper_corpus`,
  `graph_traversal`, `arxiv_api`, `web_search_api`, `github_api`, etc.)
  rather than claiming to be uniformly-sourced.
- `eval_scores.cost_usd` is `0.0` whenever the stub LLM ran — computed
  from real token counts, not estimated when there's nothing to
  estimate from.
- The reranker's `signals` dict is returned alongside every score, so
  it's inspectable that it's lexical, not a neural cross-encoder.
- `context_stats` (in `/metrics` and the dashboard) shows exactly how
  many evidence items were available versus selected for each reasoning
  call, and why — not a hidden truncation.

## Running against real Postgres/pgvector locally (verified path)

```bash
pip install -r requirements-dev.txt   # includes pgserver, the embedded Postgres used in tests
pytest tests/test_phase4.py -v        # runs PgVectorStore/PostgresMemoryStore against a real (embedded) Postgres+pgvector
pytest tests/test_phase5.py -v        # validates infra/main.tf and docker-compose.yml syntax, + mocked web-search agent
```

For a real standalone Postgres (the `postgres` service in
`docker-compose.yml`, or RDS), set `POSTGRES_DSN`,
`VECTOR_STORE_BACKEND=pgvector`, `MEMORY_STORE_BACKEND=postgres` and run
the app normally — same adapter code path the tests exercise.

## Project layout

```
app/
  core/       # models, LangGraph graph, pipeline stages (intent, planner, hybrid_search, reranker,
              # multihop, fusion, context_selection, reasoning, tree_of_thoughts, verification,
              # reflection, evaluation, report)
  agents/     # specialist agents (research, knowledge, github, math, graphrag, arxiv, websearch)
  adapters/   # pluggable LLM (Claude/Bedrock/Gemini/stub) / vector store (FAISS/pgvector) /
              # graph store (NetworkX/Neo4j) / memory store (SQLite/Postgres) / trace store / job store
  tools/      # Tool registry: calculator, python_execute, sql_execute, vector_search,
              # documentation_search, graph_search, memory_search, github_search, arxiv_search, web_search
  api/        # FastAPI app + HTML observability dashboard
tests/        # pytest suite — 189 passed, 2 skipped (Postgres integration tests, platform-dependent —
              # see "Dev environment notes"); no Docker/cloud services required to run it
infra/        # Terraform draft (ECS/RDS/ALB+ACM/autoscaling/Secrets Manager/Bedrock IAM) —
              # fmt/init/validate all pass against the real AWS provider; plan/apply unrun
docker-compose.yml   # app + postgres/pgvector + neo4j — verified locally (see "Verified locally")
requirements-dev.txt # test-only deps: pgserver (embedded Postgres), python-hcl2 + pyyaml (real IaC syntax validation)
```
