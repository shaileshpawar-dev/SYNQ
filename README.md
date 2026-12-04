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
[Docker Compose](#quickstart-docker-compose-verified) (app + Postgres/pgvector; Neo4j optional) verified locally, [runs survive `down` + `up`](#run-locally-5-minutes) · a real [AWS ECS Fargate deployment](#aws-deployment-ecs-fargate) (ECS + RDS Postgres + ALB + CloudWatch, provisioned by Terraform) is live and healthy in `ap-south-1` · live [Google Gemini](#llm-providers) reasoning verified in Docker/Compose · [819 tests passing](#verified-locally), 0 failed (3 browser tests run in their own job; Python 3.12, hermetic: no network, no paid API calls), [Ruff](https://docs.astral.sh/ruff/) clean · [your own documents, live progress, Markdown/Word/PDF export, plan approval and an MCP server](#your-documents-live-progress-export-plan-mode-and-mcp-phase-3) · 8-metric [evaluation layer](#architecture-current) (faithfulness, hallucination rate, citation accuracy, retrieval quality, planning efficiency, tool-usage quality, cost, latency) · deterministic [context-selection optimization](#performance-optimization) cutting reasoning input tokens by 42% · a real, proven [clustering-nondeterminism bug](#release-readiness-audit) plus a stored-XSS and other findings closed with regression tests.

## Run locally (5 minutes)

Every command here was run on Windows 11 on 3 Dec 2026 (PowerShell,
Python 3.12, Docker Desktop 29.7.2). Results, including what failed:
[`reports/local-run-report.md`](reports/local-run-report.md).

**1. Keys.** Copy `.env.example` to `.env` and set `LLM_BACKEND=gemini`,
`GEMINI_API_KEY`, `SYNQ_API_KEYS=yourname:<random>,second:<random>` and a
different `SYNQ_ADMIN_API_KEY`. Check them without showing any value:

```powershell
.venv312\Scripts\python scripts\key_status.py
```

**2a. Native (no Docker).** Needs `.venv312` with `requirements-dev.txt`.
Uses local SQLite/FAISS/NetworkX files under `data\`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-local.ps1
```

It checks the venv and keys, starts uvicorn in the background (logs in
`reports\local-logs\`), waits for `/health` and opens the dashboard. Add
`-Port 8010` if 8000 is taken. Stop it with the `Stop-Process` line it prints.

**2b. Docker Compose, every store on Postgres/pgvector (durable).**

```powershell
Copy-Item .env.compose.example .env.compose
docker compose --env-file .env --env-file .env.compose up --build -d
```

Set `SYNQ_PORT` / `POSTGRES_HOST_PORT` in `.env.compose` if 8000 or 5432
is taken. `docker compose down` keeps the data; `down -v` deletes it.

**3. Smoke test** (10 PASS/FAIL checks; each full run makes up to 3 real
research runs):

```powershell
.venv312\Scripts\python scripts\smoke_local.py --base-url http://127.0.0.1:8000
```

Use `127.0.0.1`, not `localhost`: uvicorn listens on IPv4 only. Gemini's free
tier allows 20 requests a day per model, and a research run makes several,
so a few runs use it up. After that, runs complete on the labelled
`template:deterministic` fallback and checks 3 and 10 fail.

**4. Claude Desktop (MCP).** Add this to
`%APPDATA%\Claude\claude_desktop_config.json` (use your own paths and one
of your `SYNQ_API_KEYS` keys), then fully quit and restart Claude Desktop:

```json
{
  "mcpServers": {
    "synq": {
      "command": "C:\\path\\to\\airw\\.venv312\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\airw\\app\\mcp_server.py"],
      "env": {"SYNQ_API_URL": "http://127.0.0.1:8000", "SYNQ_API_KEY": "<your key>"}
    }
  }
}
```

## Quickstart (Docker Compose, verified)

This is the actual verified path — the same commands used to confirm
the stack locally, not an illustrative example.

```bash
cp .env.example .env
# edit .env: set LLM_BACKEND=gemini and GEMINI_API_KEY=your-real-key
# (or leave LLM_BACKEND=anthropic and set ANTHROPIC_API_KEY instead)
# and set SYNQ_API_KEYS / SYNQ_ADMIN_API_KEY (write routes fail closed without them)

docker compose up --build
# starts two services: app (port 8000) and postgres/pgvector (5432);
# neo4j (7474/7687) starts only with `docker compose --profile graph up`

curl localhost:8000/health
# {"status": "ok", "active_llm": "gemini:gemini-3.6-flash"}

curl -X POST localhost:8000/research -H 'content-type: application/json' \
  -H 'X-API-Key: <one of your SYNQ_API_KEYS>' \
  -d '{"query": "Compare vector databases, knowledge graphs, and relational stores for RAG, and recommend one"}'
# returns {"run_id": "...", "status": "queued", ...} in well under a second —
# the pipeline itself runs in the background

curl -H 'X-API-Key: <your key>' localhost:8000/research/<run_id>/status   # poll until status=completed
curl -H 'X-API-Key: <your key>' localhost:8000/research/<run_id>/report   # final markdown report
open http://localhost:8000/dashboard           # live run inspector
```

`docker compose up --build` was run for real on this project — the app
image builds, all three services (Neo4j is now behind the `graph`
profile) passed their healthchecks, and a real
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

Run tests: `pytest tests -q -rs` — **819 passed, 3 skipped** on Python
3.12 (the 3 skips are the browser smoke test, which runs only with
`pytest -m browser`: 3 passed in headless Chromium; it is CI's separate
`browser-smoke` job) (CI's version; on Python 3.13 the embedded-Postgres tests skip
because `pgserver` has no wheel there — see ["Dev environment
notes"](#dev-environment-notes)). The suite is hermetic:
`tests/conftest.py` clears provider credentials, pins the stub LLM and
blocks outbound network, so it never reads your `.env` or makes a paid
call. Lint: `ruff check app tests` — clean.

## Try it yourself

Three ways to see SYNQ actually run, from least to most setup:

### 1. Local demo script — zero setup, zero API keys

```bash
pip install -r requirements.txt
python scripts/demo.py
python scripts/demo.py "Compare event sourcing and CRUD for an order management system"
```

[`scripts/demo.py`](scripts/demo.py) calls the real pipeline
(`app/core/graph.py:run_pipeline`) directly — no server, no Docker — and
prints every stage as it happens: planning, which agents ran and what
they found, evidence and fusion clusters, verification, **which
inference path actually ran** (it deliberately clears any LLM API key
first, so this is guaranteed to show the labeled deterministic
fallback, never disguised as real Claude/Gemini output), reflection,
the final report, real evaluation metrics, and where the full trace
persisted. It's the fastest way to see the entire architecture work
end-to-end.

### 2. The async HTTP API — the actual documented workflow

Using the real endpoints in [`app/api/main.py`](app/api/main.py), not
an illustrative one:

```
POST /research                    → 202 Accepted, {run_id, status: "queued"}, in well under a second
        │
        ▼
GET /research/{run_id}/status     → poll until status == "completed" (or "failed")
        │
        ▼
GET /research/{run_id}/report     → final_report_markdown, confidence, reasoning_model_used
GET /research/{run_id}/evidence   → every evidence item, cited, with a supporting/contradicting/neutral stance
GET /research/{run_id}/metrics    → the 8-metric evaluation layer + cumulative token/cost usage
GET /research/{run_id}/trace      → full per-node timing + every agent/tool/LLM call this run made
GET /stats                        → cross-run aggregates: completion rate, verification pass rate,
                                     avg confidence/evidence/latency, real-vs-fallback inference rate
```

Concretely (see the [Quickstart](#quickstart-docker-compose-verified)
above for the Docker Compose version of the same sequence):

Write routes need an API key (see ["API keys and rate
limits"](#api-keys-and-rate-limits)); read routes are public. For a
local run, either set keys or use `SYNQ_AUTH_DISABLED=1` (development
only):

```bash
export SYNQ_API_KEYS=dev:dev-user-key SYNQ_ADMIN_API_KEY=dev-admin-key
uvicorn app.api.main:app --reload

curl -X POST localhost:8000/research -H 'content-type: application/json' \
  -H 'X-API-Key: dev-user-key' \
  -d '{"query": "Compare vector databases, knowledge graphs, and relational stores for RAG, and recommend one"}'
# {"run_id": "a1b2c3d4e5", "status": "queued", ...}

curl -H 'X-API-Key: dev-user-key' localhost:8000/research/a1b2c3d4e5/status     # poll until "completed"
curl -H 'X-API-Key: dev-user-key' localhost:8000/research/a1b2c3d4e5/report
curl -H 'X-API-Key: dev-user-key' localhost:8000/research/a1b2c3d4e5/evidence
curl -H 'X-API-Key: dev-user-key' localhost:8000/research/a1b2c3d4e5/metrics
curl -H 'X-API-Key: dev-user-key' localhost:8000/research/a1b2c3d4e5/trace
curl -H 'X-API-Key: dev-user-key' localhost:8000/stats
curl -X DELETE localhost:8000/research/a1b2c3d4e5 -H 'X-API-Key: dev-admin-key'   # admin key only
```

`/research/{run_id}` (no suffix) also returns the complete pipeline
state in one call if you don't need the split-out views, and
`/dashboard` renders all of the above as a live, auto-refreshing page.

### 3. What actually happens when you submit a query

A concrete walkthrough, using real output from `python scripts/demo.py`
for the query *"Compare vector databases, knowledge graphs, and
relational databases for enterprise RAG, and recommend one"* — every
number below came from one real run, not illustrative filler:

1. **Planning** — the query is classified (`comparison` intent,
   recommendation requested), and the planner selects 6 of 7 specialist
   agents relevant to that intent (skipping `math_agent`, which only
   makes sense for quantitative questions).
2. **Agent execution** — all 6 agents run concurrently
   (`asyncio.gather`, not sequentially): the local research/knowledge
   corpus (hybrid BM25+vector search), a live GitHub repository search,
   a graph traversal over the local knowledge graph, and a live arXiv
   paper search all returned real evidence in this run; web search
   returned none (no `ANTHROPIC_API_KEY` configured for that one).
3. **Evidence & fusion** — 13 individual evidence items were gathered
   and clustered into 4 content-derived groups (e.g. "Vector / Index,"
   "Graph / Arxiv") — the cluster labels are computed from the
   evidence's own keywords, not a fixed taxonomy — with cross-source
   agreement detected and cited on every cluster.
4. **Verification** — every claim in the reasoning output was checked
   against the retrieved evidence pool; this run passed with zero
   retry loops.
5. **Reasoning** — no LLM key was configured, so this ran the labeled
   deterministic template (`reasoning_model_used =
   "template:deterministic"`) rather than a live Claude/Gemini call —
   stated plainly in the output, never disguised.
6. **Reflection** — a final confidence score (0.75 in this run) derived
   from real signals: cross-source agreement found, evidence volume,
   and any gaps (e.g. "fewer than 3 architectures compared" if that
   applied).
7. **Report** — a structured markdown report: executive summary,
   comparison table, recommendation rationale, evidence detail,
   verification status, reflection, and references — assembled from
   the real pipeline state, not templated prose with numbers dropped in.
8. **Metrics & trace** — 8 real evaluation scores (faithfulness 1.0,
   citation accuracy, retrieval quality 0.83, planning efficiency 0.9,
   ...) plus per-node latency and a persisted trace queryable by
   `run_id` afterward.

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
(no agent embeds HTTP/search/exec logic directly); `calculator` and
`sql_execute` are also registered and callable the same way
(`python_execute` is not registered — see [Security](#security)). Every node's timing is captured
(`node_timings_ms`), every LLM call is logged
(`PipelineState.llm_calls`, cumulative — see ["Cumulative LLM usage
accounting"](#performance-optimization)), and every tool call is traced
(`ToolCallRecord`, with secrets redacted). The full trace persists to
SQLite and is served by `/research/{run_id}/trace`, `/runs`, and
`/dashboard`; `GET /stats` aggregates across runs (completion rate,
verification pass rate, real-vs-fallback inference rate) from that same
stored data — see ["Try it yourself"](#try-it-yourself).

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

## Project status

Every item from the project review (#1–#30), as of Phase 4 Part A.
**done** means the code and its tests are in this repository and pass.
**needs-human** means the code is done but the last step is one only the
owner can take (an AWS apply, a secret, a token, a push), so it is not
verified yet. **partial** means part of the item is still open. Nothing
here says what is currently running on AWS: that is whatever was last
applied, which this repository can't check.

| # | Item | Status | Evidence / what is left |
| --- | --- | --- | --- |
| 1 | API-key auth on write routes, admin-only delete | done | `tests/test_api_auth.py` |
| 2 | Rate limit and concurrent-job cap | done | `tests/test_api_auth.py` (429 tests) |
| 3 | Leaked GitHub token | needs-human | Revoke and reissue the token |
| 4 | CI triggers on `master` | needs-human | `tests/test_ci_workflow.py`; a green run on `master` after a push |
| 5 | Real inference in production | needs-human | Gemini/Anthropic path in `infra/main.tf`, `tests/test_infra.py`, `tests/test_health.py`; real-inference rate > 0 in production not yet seen |
| 6 | Run history in RDS Postgres | needs-human | `tests/test_pg_stores.py` (real Postgres); surviving a redeploy not yet seen |
| 7 | Relevance scoring before fusion | done | `tests/test_relevance*.py`, `tests/test_phase3_anchor.py`; matches words, not meaning (no embedding model) |
| 8 | Claim-to-evidence verification | done | `tests/test_honest_verification.py`; LLM entailment only with a real model, otherwise labelled heuristic |
| 9 | Fallback recommendation labelled | done | `tests/test_honest_verification.py` |
| 10 | Remote Terraform state (S3 + DynamoDB) | needs-human | `infra/bootstrap/`, `infra/backend.tf`, `tests/test_infra_backend.py`; bootstrap apply + `terraform init -migrate-state` |
| 11 | Drift-free full plan | needs-human | Password via Secrets Manager data source, `ignore_changes`, `tests/test_infra_drift.py`; create `airw/rds-master-password`, then a clean full `terraform plan` |
| 12 | Reviewed, digest-pinned deploys | needs-human | `tests/test_ci_workflow.py`; GitHub environments and secrets |
| 13 | HTTPS | needs-human | `tests/test_infra.py` (listeners); a domain + apply |
| 14 | Deleting a run removes its memories | done | `tests/test_stale_and_cascade.py`, `tests/test_pg_stores.py` |
| 15 | Reads and deletes scoped to the caller | done | `tests/test_api_auth.py` |
| 16 | `.env.example` Bedrock ID | done | `tests/test_env_example.py` |
| 17 | README counts and features | done | Refreshed every phase; `tests/test_ci_workflow.py` and `tests/test_readme_status.py` check the README's settings table and this list |
| 18 | Search providers, GitHub token | needs-human | `tests/test_search_providers*.py` (mocked HTTP); real provider keys not tried |
| 19 | CloudWatch alarms + SNS email | needs-human | `tests/test_infra_alarms.py`; apply, confirm the subscription email, see an alert arrive |
| 20 | Dashboard as static files + browser test | done | `app/static/`, `tests/test_static_dashboard.py`, `tests/test_browser_smoke.py` (Chromium) |
| 21 | `python_execute` sandbox escape | done | Tool unregistered; `tests/test_sandbox_escape.py` |
| 22 | Retries replace results; evidence deduplicated | done | `tests/test_retry_dedup.py` |
| 23 | Math agent's fixed numbers | done | `tests/test_no_fake_signal.py` |
| 24 | GraphRAG meta-text | done | `tests/test_no_fake_signal.py` |
| 25 | Reflection reports failed verification | done | `tests/test_no_fake_signal.py` |
| 26 | `claude-sonnet-5` pricing | done | `tests/test_phase3.py::test_cost_computed_for_real_usage` |
| 27 | Bounded `limit` | done | `tests/test_api_auth.py::test_limit_out_of_range_is_422` |
| 28 | Stale jobs recovered at startup | done | `tests/test_stale_and_cascade.py` |
| 29 | RDS encryption; plaintext secrets on disk | needs-human | `storage_encrypted = true` (`tests/test_infra.py`); applying it replaces the instance; delete the old `infra/*.tfplan` files and, after migration, the local state |
| 30 | Postgres tests run | done | 0 skipped locally on Python 3.12; CI fails if `pgserver` is missing (`tests/test_ci_workflow.py`) |

Benchmark: the script and question set exist ([Benchmark](#benchmark));
no real numbers yet.

## Honest status: real vs. scaffold

| Layer | Status |
|---|---|
| LangGraph orchestration, parallel agents, verification feedback loop | ✅ Real, tested |
| Content-derived knowledge fusion (topic-agnostic clustering + contradiction detection) | ✅ Real, tested — `app/core/fusion.py` |
| Context-selection optimization (deterministic evidence budgeting for reasoning calls) | ✅ Real, tested, benchmarked against a live Gemini run — `app/core/context_selection.py` |
| Selective Tree-of-Thoughts + Debate | ✅ Real, tested, branch-specific context selection (each branch scores evidence against its own lead cluster, not a shared full dump) |
| Adaptive planner (intent-dependent agent selection) | ✅ Real, tested — `app/core/planner.py` |
| FastAPI service — `/research` (async, 202+background), `/research/{run_id}` (+`/status`,`/report`,`/evidence`,`/metrics`,`/trace`), `/health`, `/runs`, `/stats`, `/dashboard` | ✅ Real, tested, all target-spec endpoints present |
| GitHub Agent | ✅ Real live call to `api.github.com` — can be rate-limited unauthenticated (see below) |
| Hybrid search, reranker, multi-hop, GraphRAG | ✅ Real, tested, wired into the live retrieval path — reranker is lexical, **not neural** (no HF cross-encoder weights fetched; disclosed, not hidden) |
| Parent-child retrieval + extractive context compression (`app/core/parent_child.py`) | ⚠️ Real, unit-tested (sentence-level chunking, parent-text lookup, query-relevance scoring all correct) — found during a portfolio audit to be **implemented but never called from the live pipeline**, a documentation mismatch this table previously didn't disclose. Tests added. Phase 3: now live for **uploaded documents** (the Document Agent searches them through it); the built-in corpus path (`HybridRetriever`/`ResearchAgent`) still doesn't use it |
| Four-tier memory (working/episodic/semantic/long-term-profile) | ✅ Real, tested — semantic tier merges across runs by concept (support-weighted confidence), retrieved selectively during planning |
| Evaluation layer — 8 metrics: faithfulness, hallucination_rate, citation_accuracy, retrieval_quality, planning_efficiency, tool_usage_quality, cost_usd, latency_ms | ✅ Real, tested — computed from each run's own claims/evidence/plan/tool-calls/token-usage, never synthetic |
| Cumulative LLM usage accounting (`llm_calls`, cost/tokens across every call in a run) | ✅ Real, tested — previously only the *last* LLM call's usage was tracked; fixed and regression-tested |
| Observability (per-node timings, agent/tool call outcomes, reasoning strategy, context-selection stats, persisted trace, dashboard) | ✅ Real, tested |
| Tool registry (10 tools) | ✅ Real, tested — `app/tools/`. Every call is traced regardless of outcome, with secrets redacted |
| `python_execute` sandbox | ⚠️ Unregistered — subprocess-isolated with language-level checks only, which were shown to be escapable (review #21); known escapes now blocked, but not used by any run until an OS-level sandbox exists |
| `sql_execute` | ✅ Real — read-only by default with explicit trusted-write opt-in, real query timeout |
| ArxivAgent (live arXiv search) | ✅ Live-verified — real papers returned for a live query |
| GitHubAgent (live GitHub search) | ⚠️ Live calls work, but unauthenticated `api.github.com` has a low rate limit — degrades gracefully to "no results" rather than failing the run |
| WebSearchAgent (Claude server-side web_search) | ⚠️ **Not execution-verified** — no live Anthropic API key exercised against it in this environment; unit-tested against a mocked client only |
| Vector store: pgvector / Memory store: Postgres | ✅ Adapter code execution-verified against a real (embedded) Postgres 16 + pgvector via `pgserver` in `tests/test_phase4.py`; the `postgres` service in `docker-compose.yml` starts and passes its healthcheck as part of the verified Compose stack, using the same adapter code path |
| Neo4j | ✅ **Compose service verified running** (starts, passes healthcheck) as part of the verified stack; `Neo4jGraphStore` adapter code itself is written but not yet execution-verified against it (`GRAPH_STORE_BACKEND` defaults to `networkx`) |
| AWS Bedrock swap-in | ⚠️ Deployed for real on ECS (`/health` reports `active_llm = "bedrock:global.anthropic.claude-sonnet-4-6"`), IAM correctly grants both `foundation-model` and `inference-profile` resources, model ID fixed to a real invocable inference profile — **but live inference is currently blocked by this AWS account's Bedrock model access, not by anything in this codebase.** See ["AWS deployment"](#aws-deployment-ecs-fargate) for the full diagnosis |
| Google Gemini swap-in (`LLM_BACKEND=gemini`) | ✅ **Live-verified in Docker and in Docker Compose** — real `POST /research` runs, in the built image and in the full Compose stack, with a real `GEMINI_API_KEY`, produced reports with `reasoning_model_used = "gemini:gemini-3.6-flash"` and non-zero `cost_usd`. Built against the current official `google-genai` SDK (v2.20.0), not the deprecated `google-generativeai` package |
| Docker build | ✅ **Verified** — `docker build` / the `app` service in `docker compose up --build` complete successfully |
| Docker Compose (app + postgres/pgvector + neo4j) | ✅ **Verified locally** — all three services start and pass their healthchecks; env vars (including `GEMINI_API_KEY`/`GEMINI_MODEL`) are correctly forwarded from `.env` into the `app` container |
| Terraform / ECS / RDS / ALB / CloudWatch / Bedrock IAM | ✅ **Fully applied against a real AWS account** (`fmt`/`init`/`validate`/`plan`/`apply` all run for real, `ap-south-1`) — ECS Fargate service running 1/1, RDS PostgreSQL 16.15 available, ALB target healthy, `/ecs/airw-api` CloudWatch log group receiving real logs. See ["AWS deployment"](#aws-deployment-ecs-fargate) |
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
and dedup correctness; the full test suite (including citation-
accuracy, faithfulness, and Tree-of-Thoughts/Debate regression tests)
passes unchanged after the optimization.

Tunable via env vars (documented in `.env.example`):
`TOT_MAX_EVIDENCE_ITEMS` (default 6), `TOT_MAX_CONTEXT_CHARS` (default
4000), `DEBATE_MAX_EVIDENCE_ITEMS` (default 4).

## AWS deployment (ECS Fargate)

SYNQ runs on real AWS infrastructure in `ap-south-1`, provisioned by
`infra/main.tf` and verified against the live account (account ID and
other identifiers intentionally omitted here) — this isn't a
Terraform-validated-but-never-applied scaffold:

**Currently verified:**
- AWS infrastructure (ECS Fargate, RDS PostgreSQL, ALB, CloudWatch, IAM) — deployed and healthy
- The public API — every endpoint (`/health`, `/research`, `/status`, `/report`, `/evidence`, `/metrics`, `/trace`, `/stats`) tested against the live ALB, including a full research run end to end
- The deterministic fallback research pipeline running in production — real evidence, real verification, real report, real evaluation metrics
- Input validation (query/user_id length limits, empty/whitespace rejection) — confirmed active against the live deployment, not just locally

**Pending:**
- Real Claude Sonnet 4.6 inference through Amazon Bedrock — the code, IAM policy, and model ID are all correct and deployed (see below), but this AWS account's Bedrock model access is not yet granted. Blocked on an open AWS Support case, not on anything in this codebase.

The deployed image is traceable to an exact commit: build from
`git rev-parse HEAD`, pushed to ECR by digest (not just the mutable
`latest` tag), and referenced in the ECS task definition by that same
digest — `git log`, `docker images`, `aws ecr describe-images`, and
`aws ecs describe-task-definition` all resolve to the identical SHA256.

- **ECS Fargate**: cluster + service running, desired/running = 1/1.
- **RDS**: PostgreSQL 16.15, `available`.
- **ALB**: target group healthy, `/health` returns `200`.
- **CloudWatch**: `/ecs/airw-api` log group receiving real container logs.
- **Alarms (review item #19, written in Terraform, not yet applied)**: ALB
  5xx above 5% of requests, any unhealthy target, fewer ECS tasks running
  than desired (needs Container Insights, now enabled on the cluster),
  RDS CPU above 80%, RDS free storage below 2 GiB, and an AWS Budget at
  `monthly_budget_usd` (default 25 USD; 80% actual / 100% forecast). All
  notify the `airw-alerts` SNS topic, which emails `alert_email`. AWS
  sends a confirmation email after the apply; nothing arrives until you
  click it. That the emails really arrive is not verified yet.
- **IAM**: task role scoped to `bedrock:InvokeModel`/
  `InvokeModelWithResponseStream` on both the `foundation-model` and
  `inference-profile` resource types (see the Bedrock section below for
  why both are needed); execution role scoped to pulling the image and
  reading exactly one Secrets Manager secret.
- **Terraform**: `fmt`/`init`/`validate`/`plan`/`apply` all run for
  real against this account — not just `validate`.

`GRAPH_STORE_BACKEND=networkx` is a **deliberate choice for this
deployment, not a fallback for a broken Neo4j**: `NetworkXGraphStore` is
seeded once from a fixed local corpus at task startup
(`_ensure_corpus_seeded` in `app/core/graph.py`) and never accumulates
request-time state, so there is nothing that needs to survive an ECS
task restart — an in-memory graph is exactly as durable as this
workload requires. `Neo4jGraphStore` remains real, written, adapter
code (`app/adapters/graph_store.py`) for when a workload actually needs
persisted graph state; deploying a Neo4j server for this one is
unnecessary infrastructure this project deliberately didn't add.

**A real incident, found and fixed on this exact deployment**:
`infra/main.tf` originally hardcoded `GRAPH_STORE_BACKEND = "neo4j"` —
inconsistent with every other backend selector in the same file (which
are all `var.*`-driven with a safe default) — with no Neo4j server
anywhere in the account and no `NEO4J_URI` wired up. The first real
`/research` run failed with `Couldn't connect to localhost:7687`
(`Neo4jGraphStore`'s default when unconfigured). Fixed by making
`graph_store_backend` a proper Terraform variable defaulting to
`"networkx"`, exactly matching the pattern the other backends already
used — the bug was the inconsistency, not the choice of backend.

### Deploying from CI

The manual deploy jobs in `.github/workflows/ci.yml` can't see your local
`terraform.tfvars`. They pass **every** variable in `infra/main.tf`,
because one left out would put production back on its default (for
example SQLite instead of Postgres). There are no fallbacks: if a
required setting is empty, the `plan` job stops before it touches AWS
and names what's missing. Set these to match what production runs today:

| Setting | Kind | Holds |
| --- | --- | --- |
| `AWS_ROLE_ARN` | secret | Role the jobs assume through OIDC |
| `ECR_REPOSITORY` | secret | Full repository URI; the plan adds the image digest to make `container_image` |
| `TFPLAN_PASSPHRASE` | secret | Encrypts the saved plan |
| `TF_VAR_vpc_id` | secret | VPC id |
| `TF_VAR_vpc_subnet_ids` | secret | JSON list, e.g. `["subnet-a","subnet-b"]` |
| `TF_VAR_db_subnet_group_subnet_ids` | secret | JSON list |
| `TF_VAR_anthropic_api_key` | secret | Anthropic key |
| `TF_VAR_synq_api_keys` | secret | Named user keys (`name:key,...`) |
| `TF_VAR_synq_admin_api_key` | secret | Admin key |
| `TF_VAR_gemini_api_key` | secret, optional | Required when `llm_backend` is `gemini` |
| `TF_VAR_postgres_dsn` | secret, optional | Overrides the generated `postgres_dsn` |
| `TF_VAR_llm_backend` | variable | `anthropic`, `gemini` or `bedrock` |
| `TF_VAR_gemini_model` | variable | e.g. `gemini-3.6-flash` |
| `TF_VAR_vector_store_backend` | variable | `faiss` or `pgvector` |
| `TF_VAR_memory_store_backend` | variable | `sqlite` or `postgres` |
| `TF_VAR_graph_store_backend` | variable | `networkx` |
| `TF_VAR_job_store_backend` | variable | `sqlite` or `postgres` |
| `TF_VAR_trace_store_backend` | variable | `sqlite` or `postgres` |
| `TF_VAR_min_capacity` | variable | Minimum ECS tasks (Terraform default 1) |
| `TF_VAR_max_capacity` | variable | Maximum ECS tasks (Terraform default 4) |
| `TF_VAR_alert_email` | secret | `alert_email`: receives alarm and budget emails (confirm the SNS subscription email after the first apply); sensitive, so it stays out of plan logs |
| `TF_VAR_monthly_budget_usd` | variable | `monthly_budget_usd`: monthly cost budget in USD (Terraform default 25) |
| `TF_VAR_domain_name` | variable, optional | HTTPS domain. **If production uses one, leaving `domain_name` blank removes HTTPS** |
| `TF_VAR_route53_zone_id` | variable, optional | Required when `domain_name` is set |
| `TF_VAR_search_providers` | variable, optional | `search_providers`, e.g. `pubmed,semantic_scholar`; blank = none |
| `TF_VAR_searxng_url` | variable, optional | `searxng_url`; required when `searxng` is listed |
| `TF_VAR_github_token` | secret, optional | `github_token` for authenticated GitHub search |
| `TF_VAR_semantic_scholar_api_key` | secret, optional | `semantic_scholar_api_key` (higher rate limit) |
| `TF_VAR_ncbi_api_key` | secret, optional | `ncbi_api_key` for PubMed (higher rate limit) |
| `TF_VAR_tavily_api_key` | secret, optional | `tavily_api_key`; required when `tavily` is listed |
| `TF_VAR_brave_search_api_key` | secret, optional | `brave_search_api_key`; required when `brave` is listed |

A blank optional setting can't be told apart from a forgotten one, so
check the plan for those before you approve it.

The RDS master password is **not** a setting (review item #11). Terraform
reads it from the Secrets Manager secret `airw/rds-master-password`
through a data source, so every plan is a full, drift-free plan. Create
that secret once, holding the password the instance already uses, before
the first plan:

```bash
aws secretsmanager create-secret --region ap-south-1 \
  --name airw/rds-master-password --secret-string file://rds-password.txt
```

(Write the password to that file yourself and delete it afterwards; never
put it on the command line.) The instance has
`lifecycle { ignore_changes = [password] }`, so rotating the password
later does not show up as plan drift; update the secret and
`airw/postgres-dsn` together when you rotate.

Because Terraform no longer sets the password on the existing instance,
a wrong value in `airw/rds-master-password` does **not** show up in the
plan: it only lands in the generated `airw/postgres-dsn`. Earlier scoped
deploys used a placeholder password, so before switching any store to
Postgres, check that the secret really opens the database (for example
with `psql` from inside the VPC, typing the password at the prompt), or
reset the master password in RDS to the secret's value.

- Put the variables on a GitHub environment named `production-plan`, with
  **no** required reviewers. Environment variables only reach jobs that
  name that environment.
- Create a second environment, `production`, **with** required reviewers.
  It gates the `apply` job, after you've read the plan.
- A job that names an environment has the OIDC subject
  `repo:<owner>/<repo>:environment:<name>`. The AWS role's trust policy
  must allow both environments, plus the branch subject that
  `build-push` uses.
- The jobs refuse to run until `infra/backend.tf` exists (remote state,
  below). The OIDC role also needs read/write on the state bucket and the
  lock table.

### Remote Terraform state

State lives in S3 with DynamoDB locking (review item #10).
[`infra/bootstrap/`](infra/bootstrap/main.tf) is a separate small stack
that creates the bucket (`synq-tfstate-aps1-33e44193`: versioned, AES256,
public access blocked, TLS-only policy, `prevent_destroy`) and the lock
table (`synq-terraform-locks`: on-demand, point-in-time recovery).
[`infra/backend.tf`](infra/backend.tf) points the main stack at them
(key `synq/terraform.tfstate`). One-time migration from the old local
state:

```bash
cd infra/bootstrap
terraform init
terraform apply            # creates only the bucket and the lock table
cd ..
terraform init -migrate-state   # copies infra/terraform.tfstate into S3
terraform plan             # should show the same changes as before
```

After the migration, delete the local `infra/terraform.tfstate*` copies
yourself (they hold every attribute in plain text). The bootstrap stack
keeps its own tiny local state (`infra/bootstrap/terraform.tfstate`,
git-ignored, no secrets).

### Bedrock: correctly wired, blocked by account-level access

Getting live Claude-via-Bedrock inference working on this deployment
surfaced two more real, sequential issues — both fixed — and one
that isn't fixable from inside this codebase at all:

1. **Wrong model identifier.** `BedrockLLM`'s default,
   `anthropic.claude-sonnet-4-6-v1:0`, isn't a real invocable Bedrock
   resource in this account — confirmed via
   `aws bedrock get-foundation-model-availability`, whose
   `inferenceTypesSupported` for this model returns `INFERENCE_PROFILE`
   only. Fixed the default to `global.anthropic.claude-sonnet-4-6`, the
   real inference-profile ID (`aws bedrock get-inference-profile`
   confirmed its full ARN).
2. **Missing IAM resource type.** Routing a call through an inference
   profile targets a different IAM resource ARN (`inference-profile/...`)
   than the underlying model it routes to (`foundation-model/...`) —
   the original policy only granted the latter. Fixed by adding the
   `inference-profile` resource to `airw_bedrock_invoke`.
3. **Account-level Bedrock model access is not granted.** After both
   fixes, a direct `aws bedrock-runtime invoke-model` call — run with
   the deployer's own IAM credentials, bypassing the ECS task role
   entirely, to rule out an IAM problem — still returned
   `ValidationException: Operation not allowed`. Diagnosed precisely,
   not guessed at: `aws bedrock get-foundation-model-availability`
   reports `authorizationStatus: NOT_AUTHORIZED` for **every** model
   tested, including Amazon's own first-party `amazon.nova-micro-v1:0`
   — ruling out an Anthropic-specific gate. The official self-service
   API for requesting access
   (`bedrock:PutUseCaseForModelAccess`) was also tried, submitted with
   only truthful project information, and rejected outright:
   `Your account is not authorized to perform this action... create a
   support case`. This is a real AWS account-level restriction that
   only AWS Support can lift — not a code defect, not a Terraform gap,
   and not something a different model ID or IAM policy can route
   around (confirmed by testing Anthropic, Amazon Nova, Cohere, and
   Mistral models — all identically blocked).

Until that's resolved, `/research` on this deployment completes
successfully end-to-end (real evidence, real report, real evaluation
scores) but reasoning correctly falls back to the labeled deterministic
template — `reasoning_model_used` says so explicitly, never disguised
as real Claude output. This project treats "the pipeline degrades
honestly when a dependency is unavailable" as itself a real feature,
not a consolation prize — see ["Why some things are stubs, not
fakes"](#why-some-things-are-stubs-not-fakes).

## Search providers

The web agent can search through pluggable providers
([`app/tools/search_providers.py`](app/tools/search_providers.py)) in
addition to Claude's server-side web search. List the ones you want in
`SEARCH_PROVIDERS`; each result becomes evidence whose `source` is the
provider's name, and it goes through the relevance filter like any other.

| Variable | Needed for | Notes |
| --- | --- | --- |
| `SEARCH_PROVIDERS` | all | Comma-separated: `searxng`, `semantic_scholar`, `pubmed`, `tavily`, `brave`. Empty (default) = none |
| `SEARXNG_URL` | `searxng` | Base URL of a SearXNG instance with JSON output enabled |
| `SEMANTIC_SCHOLAR_API_KEY` | optional | Works without a key, at a lower rate limit |
| `NCBI_API_KEY` | optional | PubMed E-utilities key; works without one |
| `TAVILY_API_KEY` | `tavily` | Paid key |
| `BRAVE_SEARCH_API_KEY` | `brave` | Paid key |
| `GITHUB_TOKEN` | optional | GitHub repository search is authenticated when set (higher rate limit) |

A listed provider with a missing key or URL is skipped with a logged
notice, never an error. `/health` shows which are enabled and which were
skipped, without calling any of them. Every call has a 10 s timeout and
one retry on a 5xx or timeout; a 4xx isn't retried. ⚠️ The adapters are
unit-tested against mocked responses only: no real provider key was used
in this environment.

## Your documents, live progress, export, plan mode and MCP (Phase 3)

All of these need an API key (`X-API-Key`), and every one is scoped to the
caller: you see and act on your own runs and documents only; the admin key
sees all of them.

### Your documents (private knowledge base)

`POST /documents` (multipart field `file`) uploads a `.txt`, `.md`, `.pdf`
or `.docx`; `GET /documents` lists yours; `DELETE /documents/{doc_id}`
removes one (owner or admin). The type comes from the file's bytes, not its
name (anything else is a 415). Limits: 10 MB per file (413), 300 PDF pages,
2 million characters of text (longer text is truncated and flagged);
encrypted PDFs and files with no text are rejected (422). Each user may keep
at most 50 documents and 5 million characters of text (413 beyond that). The text is split
into chunks and indexed with the parent-child chunker
([`app/core/parent_child.py`](app/core/parent_child.py)) in its own vector
store namespace (`data/user_documents.pkl`, or the `user_documents` table
with pgvector), so it never mixes with the built-in corpus. When you have
documents, the planner adds the Document Agent, and its evidence has the
source `user_document` with the file name and chunk. The original file is
never stored. The dashboard has a **Documents** tab. ⚠️ With the default
FAISS backend, uploads live in each server task's local
`data/user_documents.pkl`: on ECS they are not shared between tasks and are
lost on redeploy. **Production should use pgvector**
(`VECTOR_STORE_BACKEND=pgvector`, Terraform variable
`vector_store_backend`). On pgvector (Phase 4): one connection per
process, indexed `user_id`/`doc_id` filters, a document's chunks are
inserted in one transaction (all or nothing), and the quota check and
insert hold a per-user advisory lock, so two ECS tasks can't both pass
the quota. Tested against embedded Postgres 16 + pgvector
(`tests/test_documents_pgvector.py`), not against RDS.

### Live progress (Server-Sent Events)

`GET /research/{id}/events` is a `text/event-stream` with one event per
stage start and finish (`stage_started`, `stage_finished` with
`duration_ms`) and per agent (`agent_finished` with its evidence count), a
`heartbeat` every 15 s when nothing happens, and a final `done` or `failed`
event, after which the stream closes. A plan waiting for approval sends
`awaiting_approval` and closes, and a stream still open after an hour sends
`timeout` and closes (reconnect, or poll `/status`). Events are stored in the job store
(`job_events`), so a reconnecting client can send `Last-Event-ID` to resume.

```bash
curl -N -H "X-API-Key: $KEY" http://localhost:8000/research/$RUN_ID/events
```

The dashboard reads the stream with `fetch()` (the browser's `EventSource`
can't send the `X-API-Key` header) and falls back to polling every 1.2 s if
the stream can't be opened.

### Report export

`GET /research/{id}/export?format=md|docx|pdf` downloads a finished
report (409 until it finishes) as `synq-report-<run id>.<ext>`. Markdown is
the stored report; Word and PDF keep its headings, tables and lists and add
an Evidence table with citation ids. The PDF uses the bundled DejaVu Sans
([`app/assets/fonts`](app/assets/fonts), licence included). Characters it
has no glyph for (Chinese, Japanese, Devanagari, emoji, ...) are replaced
with `?`, and a note at the top of the PDF says how many; the Markdown and
Word exports keep them. The report card in the dashboard has Markdown /
Word / PDF buttons.

### Plan mode: review the plan before anything runs

Send `"mode": "plan"` to `POST /research` (the default stays `"auto"`). The
run stops after planning with status `awaiting_approval`; its `result.plan_review`
holds the plan, the proposed agents and up to three clarifying questions.
The questions come from the LLM when a real one is configured; otherwise a
heuristic asks only when the question is vague (fewer than four content
words, or "best"/"latest" with no time frame or scope). Then:

```bash
curl -X POST -H "X-API-Key: $KEY" -H "content-type: application/json" \
  -d '{"answers": {"q1": "the last 12 months"}, "agents": ["research_agent", "arxiv_agent"]}' \
  http://localhost:8000/research/$RUN_ID/approve
```

Answers are added to the question as context; `agents` must be a
non-empty subset of the proposed ones (default: all). A waiting plan
doesn't count toward `MAX_CONCURRENT_JOBS` until it is approved (creating
it does count toward the per-client rate limit). Plans not approved
within 24 hours expire: the approve call refuses them, and the startup
stale-job recovery marks them failed. In the dashboard, tick **Review plan
first** before starting; the run page then shows the plan, the questions
and an agent checklist.

### MCP server (Claude Desktop, Claude Code, any MCP client)

[`app/mcp_server.py`](app/mcp_server.py) is an MCP server over stdio with
three tools: `research(query, wait_seconds=120)` (starts a run, waits up to
`wait_seconds`, max 900, and returns the cited report, or the run id and
status on timeout), `get_report(run_id)` and `list_runs(limit=10)`. It is a
client of the HTTP API (it never imports the pipeline), so a SYNQ server
must be running and the usual auth, ownership and limits apply. It reads
two variables, set in the MCP client's config, not on the server:

| Variable | Default | Notes |
| --- | --- | --- |
| `SYNQ_API_URL` | `http://localhost:8000` | Where the SYNQ API is |
| `SYNQ_API_KEY` | (none) | One of the keys in `SYNQ_API_KEYS`; runs are created as that user |

Claude Desktop (`claude_desktop_config.json`), with the repo's Python
environment:

```json
{
  "mcpServers": {
    "synq": {
      "command": "C:\\path\\to\\airw\\.venv312\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server"],
      "env": {
        "PYTHONPATH": "C:\\path\\to\\airw",
        "SYNQ_API_URL": "http://localhost:8000",
        "SYNQ_API_KEY": "your-synq-user-key"
      }
    }
  }
}
```

On macOS/Linux use `.venv/bin/python`. ⚠️ The tools are tested against a
mocked HTTP API only; no MCP client (Claude Desktop) was connected to it in
this environment.

## Security

### API keys and rate limits

Every run route is protected ([`app/api/security.py`](app/api/security.py)):
`POST /research`, `GET /research/{id}` and its `/status`, `/report`,
`/evidence`, `/metrics`, `/trace`, plus `/runs` and `/stats`. Only `/health`
and `/dashboard` stay public. Clients send the key in the `X-API-Key`
header. **Keys are named** (`SYNQ_API_KEYS="alice:key1,bob:key2"`): the
name is the caller's `user_id` (any `user_id` in the request body is
ignored) and each user sees only their own runs — another user's run is a
`404`. The admin key sees every run, may set `user_id` explicitly, and is
the only key that can delete. *Breaking change in Phase 2:* run reads
were public before. The
dashboard has an **API key** field on the Research page; the key is kept
only in that browser tab's `sessionStorage` and is never embedded in the
page.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNQ_API_KEYS` | — | Comma-separated named user keys (`name:key`); may start research and read their own runs |
| `SYNQ_ADMIN_API_KEY` | — | Admin key; sees every run and may delete research |
| `SYNQ_AUTH_DISABLED` | `0` | `1` turns auth off for local development (logs a warning) |
| `SYNQ_RATE_LIMIT` | `5/600` | Run creations allowed per client IP per window (`<count>/<seconds>`) |
| `MAX_CONCURRENT_JOBS` | `3` | Queued + running runs allowed at once |

- **Fails closed.** With no key configured, write routes return `503
  auth not configured` (unless `SYNQ_AUTH_DISABLED=1`). A missing key is
  `401`; a wrong key, or a user key on `DELETE`, is `403`. Keys are
  compared with `hmac.compare_digest` and are never logged.
- **Rate limit.** A sliding window per client IP, where the IP is the
  rightmost `X-Forwarded-For` entry (the one the ALB appends — left-hand
  entries are client-controlled and ignored). Over the limit: `429` with
  `Retry-After`. Over `MAX_CONCURRENT_JOBS`: `429`. Both are enforced in
  memory per app process, so with several ECS tasks each task has its own
  window.
  Trusting the rightmost entry is correct only behind the ALB (the ECS
  security group admits traffic from the ALB only). If the app is reached
  directly (e.g. Compose on port 8000), a client can set that header and
  dodge the limit; if a CDN is ever put in front of the ALB, every client
  would share one bucket. Queued/running rows older than 30 minutes don't
  count toward the cap, so runs stranded by a crash can't lock it.
- `/runs` and `/stats` accept `limit` between 1 and 100 (`422` otherwise).
- In AWS, the keys come from Secrets Manager (`airw/synq-api-keys`,
  `airw/synq-admin-api-key`), set from the sensitive Terraform variables
  `synq_api_keys` / `synq_admin_api_key`.

### Findings and fixes

- **Stored XSS, fixed**: the dashboard's runs-list previously rendered
  the user-supplied `query` unescaped into `innerHTML`, and the
  dashboard polls `/runs` every 5 seconds automatically — a malicious
  query string would have executed in any browser with the dashboard
  open. Fixed with a consistent `esc()` helper used on every piece of
  user- or externally-sourced text rendered into the DOM, with a
  regression test.
- **Sandbox escape: tool unregistered.** `python_execute` runs code in a
  separate subprocess with AST-based checks and a real killable timeout,
  but those checks are language-level only, and they were escapable:
  `collections._sys.modules['os']` reached `os` and could run shell
  commands. Blocking `_`-prefixed attributes was not enough — a review
  then found `statistics.sys`, `re.enum.sys` and a generator
  `gi_frame.f_back.f_globals` walk. Those known escapes are now rejected
  (regression tests in `tests/test_sandbox_escape.py`), and the child
  runs with an empty environment so it can't read API keys. Because
  language-level Python sandboxes can't be shown to be safe, the tool is
  **no longer registered** in any pipeline run (no agent used it). Re-enable
  it only behind a real OS-level sandbox. `sql_execute` defaults to read-only (`SELECT`/`WITH`) with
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
- **Terraform state was one `git add -A` away from leaking two real
  secrets.** `infra/terraform.tfstate` stores every resource attribute
  in plaintext regardless of a variable's `sensitive` flag in `.tf` —
  that flag only masks CLI/plan output, not the state file itself. This
  repo's state includes the real Anthropic API key
  (`aws_secretsmanager_secret_version`) and the RDS master password,
  and `*.tfstate` was missing from `.gitignore` entirely. Fixed —
  `.gitignore` now excludes `*.tfstate*` and `.terraform/` from any
  directory.
- **Docker container ran as root.** No `USER` directive existed.
  Added a dedicated non-root user; ownership of everything it needs is
  scoped to it via `chown` before switching.
- **Unbounded API input.** `POST /research`'s `query`/`user_id` had no
  length limit, so a multi-megabyte request body would flow unbounded
  into tokenization, retrieval, and every LLM prompt built downstream.
  Added `max_length` constraints (4000/200 chars, a clean `422` on
  violation), with regression tests for empty, whitespace-only, and
  oversized input.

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
- `pytest tests -q -rs` (Python 3.12) — **819 passed, 3 skipped** (the
  browser test, run separately: `pytest -m browser`, 3 passed), with
  no network access and no provider keys.
- `ruff check app tests` — clean.
- `terraform fmt` / `init` / `validate` / `plan` / `apply` — all run
  for real against a live AWS account in `ap-south-1`, not just
  `validate`. ECS 1/1, RDS `available`, ALB target healthy, `/health`
  returns `200` — see ["AWS deployment"](#aws-deployment-ecs-fargate).
- `docker build` locally with the hardened (non-root) Dockerfile,
  followed by a real container run and a full `/research` request
  polled to completion — report, evidence, and metrics all present,
  `reasoning_model_used = "template:deterministic"` (no LLM key set in
  that check, correctly labeled, not disguised as real inference).

## Benchmark

[`scripts/benchmark.py`](scripts/benchmark.py) runs a fixed question set
through the HTTP API, the way a user would (`POST /research`, poll
`/status`, read the result), and writes `reports/benchmark-<date>.json`
and `.md`:

```bash
SYNQ_BENCHMARK_API_KEY=<a key allowed to start research> \
  python scripts/benchmark.py --base-url http://127.0.0.1:8000
```

- **Questions**: [`benchmarks/simpleqa_50.json`](benchmarks/simpleqa_50.json),
  50 questions from OpenAI's public SimpleQA test set (every 86th row of
  the 4,326, so not hand-picked), with the source URL, the file's SHA-256
  and the MIT licence ([`benchmarks/LICENSE-simpleqa.txt`](benchmarks/LICENSE-simpleqa.txt)).
- **Metrics**: accuracy (over all questions and over completed runs),
  citation rate (completed runs whose report lists at least one source),
  the pipeline's own per-claim citation accuracy (a heuristic), mean
  latency, cost (the runs' own `cost_usd`), and the real-inference rate.
- **Rate limit**: run creation is limited (`SYNQ_RATE_LIMIT`, 5 per 10
  minutes by default). The script waits for each 429's `Retry-After`
  instead of counting it as a wrong answer, so 50 questions take at least
  ~90 minutes at the default limit; raise the limit on the server for a
  benchmark run if you want it faster.
- **Grader**: a lenient string match (the gold answer appears in the
  report text, References excluded). It is **not** SimpleQA's official LLM
  grader and can count a hedged answer as correct; the output says so.

**No benchmark numbers are published yet.** The script has only been run
against the hermetic stub model in tests (`tests/test_benchmark.py`), and
stub numbers say nothing about answer quality. A real run against a real
model is a separate, approved step.

## What's still not done

Tracked honestly rather than left implicit:

- **AWS Bedrock live inference**: the deployment, IAM policy, and model
  ID are all correct (see ["AWS deployment"](#aws-deployment-ecs-fargate)
  for how that was verified) — the sole remaining blocker is this AWS
  account's Bedrock model access, which is not granted and requires an
  AWS Support case to resolve. Not a code, IAM, or Terraform gap.
- **WebSearchAgent**: not execution-verified with a live Anthropic API
  key — unit-tested against a mocked client only.
- **GitHub search**: real live calls work. Without `GITHUB_TOKEN`,
  `api.github.com` access is rate-limited; the agent degrades
  gracefully (returns no evidence, doesn't fail the run) but results
  can be inconsistent run to run for that reason. With the token set,
  requests are authenticated (Phase 3), but no real token was used to
  verify that in this environment.
- **Search providers, MCP server, dashboard (Phase 3)**: the provider
  adapters and the MCP tools are tested against mocked HTTP only (no
  real provider key, no MCP client connected). The dashboard parts
  (documents, live events, export buttons, plan review) are now driven
  in headless Chromium by `tests/test_browser_smoke.py` (Phase 4, run
  with `pytest -m browser`; needs `python -m playwright install
  chromium`), against the app in stub mode only.
- **Reranking**: still lexical (BM25-style), not a neural cross-
  encoder — disclosed via the reranker's own inspectable `signals`
  dict, not hidden behind a generic score.
- **Neo4j**: the Compose service itself is verified running, but
  `Neo4jGraphStore` (the adapter code that would actually read/write
  it) hasn't been execution-verified against it yet — `GRAPH_STORE_
  BACKEND` defaults to the already-verified local NetworkX path.
- **Parent-child retrieval + context compression** (`app/core/
  parent_child.py`): wired in for uploaded documents (Phase 3), but not
  yet into the built-in corpus path (`HybridRetriever`) — see the status
  table above.

## LLM providers

Three real provider implementations behind the same `LLM` interface
(`app/adapters/llm.py`) — reasoning code never knows or cares which one
is active; `reasoning.model_used` in every report/trace tells you.
Cumulative usage across every LLM call a run makes (not just the last
one) is tracked via `PipelineState.llm_calls` and rolled up into
`eval_scores.cost_usd`/`input_tokens`/`output_tokens`/`total_tokens`.

**Defaults and switching.** The default backend is `anthropic` everywhere:
the app (`app/adapters/llm.py`), `docker-compose.yml` and ECS
(`infra/main.tf` → `llm_backend`). To use Gemini:

- Locally or in Compose: `LLM_BACKEND=gemini` and `GEMINI_API_KEY` in `.env`.
- On ECS: `llm_backend = "gemini"` and `gemini_api_key` (sensitive) in
  your tfvars. Terraform then creates the `airw/gemini-api-key` secret and
  injects `GEMINI_API_KEY` (plus `GEMINI_MODEL` from `gemini_model`) into
  the task. With an empty `gemini_api_key`, no secret is created.

`GET /health` reports the configured backend (`llm_backend`,
`active_llm`, `credentials_present`) from configuration alone — it never
builds a provider client or makes a network call. Whether a key actually
works only shows up in a real run's `reasoning_model_used`, the quality
gate, and `/stats`' `real_llm_inference_rate`.

| Provider | `LLM_BACKEND` | Required env | Verification status |
|---|---|---|---|
| Anthropic (direct) | `anthropic` (default) | `ANTHROPIC_API_KEY` | ✅ Real, used throughout this project's own development |
| AWS Bedrock | `bedrock` | standard AWS credential resolution + `BEDROCK_MODEL_ID`, `AWS_REGION` | ⚠️ Deployed for real on ECS, IAM and model ID both fixed and confirmed correct — blocked only by this AWS account's Bedrock model access (AWS Support case required). See ["AWS deployment"](#aws-deployment-ecs-fargate) |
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
lookup, timeout-enforced execution, and call tracing. Nine tools are
registered (`python_execute` was unregistered in the Phase 1 security
fixes): `calculator`, `sql_execute`,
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
`terraform plan`/`apply` were later run for real too, against a live
AWS account — see ["AWS deployment"](#aws-deployment-ecs-fargate) for
the running ECS/RDS/ALB/CloudWatch stack that resulted.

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
`python_execute` sandbox was checked against 16 known restricted-exec
escape patterns at the time; a later review (#21) found escapes those
did not cover, so the tool is now unregistered (see [Security](#security)).

**One finding intentionally left as documentation, not code**: on a
verification retry, `node_timings_ms` overwrites (doesn't accumulate) a
re-run node's duration, so `total_latency_ms` slightly undercounts total
work done across a retry. Pre-existing, low severity (retries are
bounded and relatively rare), and fixing it properly means changing
`node_timings_ms`'s shape, which ripples through `report.py`/
`trace_store.py`/`dashboard.py`/`evaluation.py` for a cosmetic-only fix.
Flagged rather than restructured.

### A later pass: a real nondeterminism bug in evidence clustering

A second hardening pass, prompted by an intermittently failing test
(`test_cross_run_semantic_memory_retrieval_through_real_pipeline`),
found something more interesting than a flaky test. `fusion.py`'s
`_cluster_evidence()` built its "most frequent keyword" tie-break from
a raw Python `set`, and `Counter.most_common()` breaks ties by
insertion order — which for a `set` depends on Python's per-process
hash randomization (`PYTHONHASHSEED`). **Proved it directly**: the
exact same evidence, fed to the exact same function, produced the
cluster label `"Stored / Graph"` under one hash seed and
`"Stored / Triples"` under another — a real reproducibility bug, not a
test artifact, since a re-encountered concept's semantic-memory
retrieval (and, more broadly, any cluster label anywhere downstream)
could legitimately differ across process restarts for byte-identical
input. Fixed by sorting keyword sets before feeding them to
`Counter.update()`; verified deterministic across 5 different hash
seeds afterward, with a subprocess-based regression test
(`tests/test_phase6.py::test_fusion_clustering_is_deterministic_across_process_hash_seeds`)
that actually varies `PYTHONHASHSEED` rather than asserting against a
single process's incidental behavior.

Same pass also closed: `infra/terraform.tfstate` missing from
`.gitignore` (see ["Security"](#security)), the Docker image running
as root, unbounded `POST /research` input, and `app/core/parent_child.py`
being real, working, dead code with a README claim that overstated it
(see the status table above) — the last one closed with tests, not yet
with pipeline wiring.

## Dev environment notes

This project's development happened primarily on Windows, with Docker
available and used for the verification described above. Use Python
3.12, the version CI uses:

- `pgserver` (the embedded-Postgres package `tests/test_phase4.py`
  needs for real pgvector/Postgres integration tests) installs on
  Python 3.12 but has no wheel for Windows + Python 3.13, where those
  tests skip via `pytest.importorskip`. A 3.12 virtualenv runs the
  whole suite with 0 skips:
  `py -3.12 -m venv .venv312` then
  `.venv312\Scripts\python -m pip install -r requirements-dev.txt`.

## Cost tracking note

`cost_usd` uses Claude Sonnet 5's standard pricing ($3/$15 per million
input/output tokens, in effect since **September 1, 2026**, when the
$2/$10 introductory rate ended); Gemini and any model not in
`PRICING_PER_MILLION` fall back to a conservative $3/$15-per-million
default. `PRICING_PER_MILLION` in `app/core/evaluation.py` is a best-
effort snapshot, not a live price feed — check each provider's current
pricing page before relying on it for real budgeting.

## Known limitations after Phase 2

- **Relevance filtering is lexical without a model**
  (`app/core/relevance.py`, threshold `RELEVANCE_MIN_SCORE=0.15`). An item
  must match a *specific* word in the question, not just a generic one
  like "latency". Items from the built-in agent-memory corpus are used
  only when that corpus covers more than half of the question's specific
  words, so "How much memory does Postgres need?" gets none of them. It
  still can't understand meaning:
  - Reworded on-topic questions can lose everything: "How do agents
    remember things across sessions?" keeps 0 of 8 items. The report then
    says "No relevant evidence found" rather than guessing.
  - Off-topic items can still slip through: in a set of 12 off-topic
    questions never used for tuning, one ("How is knowledge passed
    between generations?") kept 1 item. Any question whose specific words
    are all in the corpus (such as "memory" alone) also matches.

  A real LLM adds a batched relevance check on top.
- **Recommendation requests are detected with word patterns.** "X vs Y",
  "should we", "choose" and choice-style "X or Y" count as asking for a
  recommendation, so a factual question that uses those words ("How does
  Raft choose a leader?") is treated as one too.
- **Stale-job recovery has a 30-minute window.** At startup, queued/running
  jobs older than `STALE_JOB_MINUTES` (30) are marked failed. A job that
  was interrupted less than 30 minutes before a restart stays `running`
  until a later restart.
- **Unnamed API keys share one identity.** An entry in `SYNQ_API_KEYS`
  without a `name:` maps to `anonymous`, so every unnamed key sees the
  other unnamed keys' runs. Use named keys for real users. The name
  `admin` is reserved and rejected for user keys.
- **Judge prompts include retrieved text.** The LLM relevance and
  entailment checks pass evidence text (including web/arXiv/GitHub
  content) into the prompt, so hostile content could try to steer a
  verdict. Entailment judges each claim against the whole evidence pool.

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

**Durable run history (#6).** Jobs and traces default to SQLite files,
which are lost whenever a Fargate task is replaced. Set
`JOB_STORE_BACKEND=postgres` and `TRACE_STORE_BACKEND=postgres` (with
`POSTGRES_DSN`) to keep them in Postgres; the schema is created on first
use (`app/adapters/pg_stores.py`). On ECS, set the Terraform variables
`job_store_backend`, `trace_store_backend` (and `memory_store_backend`)
to `postgres`. `POSTGRES_DSN` is injected from the `airw/postgres-dsn`
Secrets Manager secret, which Terraform builds from the RDS endpoint
and the `airw/rds-master-password` secret. Existing SQLite history is not migrated (it is
ephemeral in production anyway). `storage_encrypted = true` is set on
the RDS instance — applying it **replaces** the instance, which is only
acceptable while it holds no real data.

CI sets `SYNQ_REQUIRE_PGSERVER=1`, so if `pgserver` fails to install the
run fails instead of silently skipping the Postgres tests.

## Project layout

```
app/
  core/       # models, LangGraph graph, pipeline stages (intent, planner, hybrid_search, reranker,
              # multihop, fusion, context_selection, reasoning, tree_of_thoughts, verification,
              # reflection, evaluation, report)
  agents/     # specialist agents (research, knowledge, github, math, graphrag, arxiv, websearch)
  adapters/   # pluggable LLM (Claude/Bedrock/Gemini/stub) / vector store (FAISS/pgvector) /
              # graph store (NetworkX/Neo4j) / memory store (SQLite/Postgres) / trace store / job store
  tools/      # Tool registry: calculator, sql_execute, vector_search (python_execute exists but is unregistered — see Security),
              # documentation_search, graph_search, memory_search, github_search, arxiv_search, web_search
  api/        # FastAPI app (dashboard.py serves the page below)
  static/     # the dashboard: index.html, app.css, app.js (served at /dashboard and /static/)
tests/        # pytest suite — 819 passed, 3 skipped (browser, see -m browser) on Python 3.12 (see "Dev environment notes");
              # hermetic: no network, no Docker/cloud services or provider keys required
infra/        # Terraform for ECS/RDS/ALB/CloudWatch/Bedrock IAM — fully applied against a
              # real AWS account (see "AWS deployment"), not just validated
docker-compose.yml   # app + postgres/pgvector + neo4j — verified locally (see "Verified locally")
requirements-dev.txt # test-only deps: pgserver (embedded Postgres), python-hcl2 + pyyaml (real IaC syntax validation)
```
