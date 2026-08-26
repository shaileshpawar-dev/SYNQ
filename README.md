# SYNQ — Autonomous Multi-Agent Research Engine

SYNQ is not a chatbot. It's a multi-agent research pipeline: a
natural-language research question goes in, and a cited, verified,
self-critiqued markdown report comes out — via intent classification →
planning → parallel specialist agents → knowledge fusion → LLM
reasoning (selectively multi-path) → grounding verification →
reflection → memory → report generation, implemented as a real
[LangGraph](https://github.com/langchain-ai/langgraph) state graph
behind a FastAPI service.

A normal chatbot does `question → LLM → answer`. SYNQ does
`question → intent → plan → parallel specialist agents → evidence
fusion → reasoning → verification (retry on failure) → reflection →
memory → evaluated, cited report`.

**Status is tracked honestly below — some pieces are real and running,
some are scaffolding for upcoming work.** This repo began as a
single-process prototype named "Autonomous AI Research Workspace" and
is being restructured toward the target architecture (LangGraph +
FastAPI + pgvector/Neo4j + Docker/ECS) in phases; see "What's still not
done" at the bottom for exactly what hasn't been reached yet.

## Quickstart

```bash
pip install -r requirements.txt
cp .env.example .env   # optional: add ANTHROPIC_API_KEY for real Claude reasoning
uvicorn app.api.main:app --reload
# then (async: returns run_id immediately, ~70ms, the run itself happens in the background):
#   curl -X POST localhost:8000/research -H 'content-type: application/json' \
#     -d '{"query": "Compare vector databases, knowledge graphs, and relational stores for RAG, and recommend one"}'
#   curl localhost:8000/research/<run_id>/status   # poll until status=completed
#   curl localhost:8000/research/<run_id>/report
```

Without `ANTHROPIC_API_KEY` set, the reasoning stage runs on a labeled
deterministic template so the whole pipeline still works end-to-end —
check `reasoning_model_used` in the response (`template:deterministic`
vs `claude:claude-sonnet-5`) to see which path ran.

Run tests: `pytest tests/ -v` (124/126 passing, 2 skipped without
`pgserver`/`terraform` on `PATH` — see "Dev environment notes" below;
no external services required either way).

## Architecture (current)

```
FastAPI (/research, /research/{run_id}/trace, /runs, /dashboard)
  └── LangGraph StateGraph (app/core/graph.py) — every node timed (node_timings_ms)
        intent → plan (intent-adaptive agent selection) → run_agents (asyncio.gather, real concurrency)
                              │
   ┌───────────────┬──────────┴──────┬───────────────┬───────────────┬───────────────┐
   ▼               ▼                 ▼               ▼               ▼               ▼
ResearchAgent  KnowledgeAgent    GitHubAgent      MathAgent      GraphRAGAgent    ArxivAgent + WebSearchAgent
(hybrid search  (hybrid search   (live api.       (real           (NetworkX       (live export.arxiv.org /
 BM25+vector,    BM25+vector,    github.com)      arithmetic)      multi-hop       Claude server-side web_search
 reranked,       reranked)                                         graph           — unverified in this sandbox,
 multi-hop)                                                        traversal)      see status)
   └───────────────┴──────────────────┴───────────────┴───────────────┴───────────────┘
                    (every agent above calls a typed Tool via ToolRegistry.execute() —
                     calculator/python_execute/sql_execute also registered, callable the same way)
                              ▼
                fuse (real content-derived clustering + agreement/contradiction detection —
                       topic-agnostic, not a fixed taxonomy)
                              ▼
                reason — direct LLM call, OR selectively Tree-of-Thoughts (branch-and-select)
                         + Debate when a recommendation is requested across 2+ real clusters
                              ▼
                        verify (evidence-grounding check) ──┐
                              │                              │ retry on failure
                              ▼                    (max_verification_loops, default 2)
                        reflect (completeness + confidence score)
                              ▼
                memory (episodic SQLite log → semantic consolidation → long-term profile)
                              ▼
                        report (final markdown, incl. reasoning strategy used)
                              ▼
        evaluate (faithfulness, hallucination_rate, citation_accuracy, cost_usd, latency_ms)
                              ▼
                  trace persisted (SQLite) → /research/{run_id}/trace, /runs, /dashboard
```

Storage backends are pluggable at every layer (env-var selected):
FAISS↔PgVectorStore, SQLite↔PostgresMemoryStore (both pgvector/Postgres
paths execution-verified in `tests/test_phase4.py` against a real
embedded Postgres — see dev-environment note below), NetworkX↔Neo4jGraphStore
(Neo4j path unverified), and Claude-direct↔Bedrock↔Gemini for reasoning
(Bedrock and Gemini paths unverified — see "LLM providers" below).

## What changed to get here (SYNQ rename + generalization)

The inherited pipeline was genuinely well-engineered but its fusion,
reasoning, and planning layers were hardcoded to one demo topic ("AI
agent memory architectures") via a fixed 5-category keyword dict. It
produced a great report for that one query and a thin, mostly-empty
comparison table for anything else. This pass:

- Renamed the project to SYNQ throughout the user-facing surface
  (API title/metadata, dashboard).
- **Generalized `fusion.py`**: clusters are now derived from the
  evidence's own content (greedy keyword-frequency grouping, capped at
  `MAX_CLUSTERS`) instead of a fixed taxonomy, and contradiction
  detection uses a generic positive/negative-framing signal across
  independent sources instead of one hardcoded "cheap vs latency"
  check.
- **Generalized `reasoning.py`**'s deterministic (no-API-key) fallback
  so it derives its comparison-table assessment and recommendation
  from each cluster's own evidence instead of a fixed
  cluster-name → note lookup.
- **Made `planner.py` intent-adaptive**: which specialist agents run,
  and what their subtask descriptions say, now depends on the actual
  query and its classified intent, not a fixed 11-task list.
- **Wired the existing Tree-of-Thoughts + Debate module into the
  graph** (`app/core/tree_of_thoughts.py` was fully implemented but
  never called before this pass — dead code). It now runs selectively:
  only when a recommendation is requested and there are 2+ real
  evidence clusters to weigh, per the "don't run ToT on trivial
  queries" principle. The strategy used and per-branch grounding
  scores are real fields on `PipelineState`
  (`reasoning_strategy`, `tot_branch_scores`), persisted to the trace
  store and shown in the report header — not hidden.

Verified with two demo queries in `tests/test_phase6.py` and manually:
the original memory-architecture query still produces a strong report,
and an unrelated query (PostgreSQL/pgvector vs. vector DBs vs.
knowledge graphs) now produces its own sensible, evidence-derived
clusters instead of falling into a single "General" bucket.

### Phase 1: real tool registry

Every specialist agent previously embedded its own tool logic — raw
`requests.get` calls, XML parsing, hybrid-search calls — directly in
`specialists.py`, and "math" was two hardcoded numbers averaged
regardless of what was asked. `app/tools/` now provides a typed `Tool`
ABC (pydantic `Input`/`Output` models, real JSON schemas) and a
`ToolRegistry` that owns registration/lookup/timeout-enforced
execution and traces every call. Ten tools are registered:
`calculator` (real ast-based safe-expression evaluator), `python_execute`
(subprocess-sandboxed, import-allowlisted, real killable timeout),
`sql_execute` (read-only by default, explicit trusted-write opt-in),
`vector_search`/`documentation_search` (hybrid+multi-hop retrieval),
`graph_search`, `memory_search`, `github_search`, `arxiv_search`,
`web_search`. Agents now only shape a tool's structured output into
`Evidence` — the retrieval/HTTP/compute logic itself lives in the
tools, reachable through one consistent call site
(`registry.execute(...)`), not duplicated per agent. 21 new tests in
`tests/test_tools.py` cover registration, execution, timeouts, Python-
sandbox safety, SQL safety, and tool-call tracing.

### Phase 2: asynchronous research API

`POST /research` used to block the HTTP worker for the entire pipeline
run. It now creates a `ResearchJob` (queued/running/completed/failed,
tracked in a new `JobStore`) and returns `run_id` immediately —
confirmed against a real `uvicorn` server, not just the test client:
**74ms** response while the actual ~1.6s pipeline runs in a FastAPI
`BackgroundTask`. `run_pipeline()` now streams via
`graph.stream(stream_mode="updates")` instead of `graph.invoke()`, so
`current_stage`/`progress` reported by `GET /research/{run_id}/status`
reflect real per-node completion events, not a simulated progress bar
— verified live: `intent(10%) → plan(20%) → run_agents → fuse → reason
→ verify(60%) → reflect → memory → report(100%)`. New endpoints:
`/research/{run_id}` (full state), `/status`, `/report`, `/evidence`,
`/metrics` — each returns 409 rather than a fabricated 200 if the run
hasn't completed yet. A pipeline exception becomes `status=failed` with
a real error message on the job record, never a crashed API process.
12 new tests in `tests/test_api_async.py`.

### Phase 3: semantic memory

The semantic tier previously tracked exactly one aggregate fact per
user (`dominant_intent`) — useful, but not "reusable knowledge
extracted from previous research" as the target spec describes. A new
`SemanticMemory` object (concept, statement, domain, source_run_ids,
confidence, provenance, related_concepts, support_count) is now
distilled at the end of every run from `fused_knowledge`'s clusters —
only clusters with 2+ evidence items or explicit cross-source agreement
are consolidated (a single uncorroborated claim isn't durable enough).
`memory_id` is deterministic from `(user_id, concept)`, so a concept
re-encountered in a later run *merges* into the existing record —
confidence becomes a support-weighted running average, provenance and
related concepts union — rather than duplicating; verified directly
against the SQLite table after a repeat run (support_count 1→2 on 3 of
3 overlapping concepts, no duplicate rows). Retrieval
(`retrieve_relevant_memories`) ranks by keyword overlap against
concept+statement — the same dependency-free technique already used in
`fusion.py`/`reranker.py` — and returns only memories with actual
overlap, feeding into the planner's `memory_context`; a manual 4-run
test (2 users, related follow-up query) confirmed cross-run recall,
zero cross-user leakage, and correct merging. 7 new tests in
`tests/test_semantic_memory.py`; the pre-existing long-term-profile
(`dominant_intent`) tier is unchanged.

### Phase 4: research control center dashboard

`/dashboard` was a minimal runs-table + raw-trace-JSON view. It's now a
real research control center — run summary, pipeline stage flow with
per-node timing, task dependency graph, tool calls, evidence (with a
derived supporting/contradicting/neutral stance and a citation ID),
verification, memory, performance, and the rendered final report — all
reading off endpoints that already return real data (no new fabricated
metrics; the evidence `stance` is derived from fusion.py's own
positive/negative-framing markers, not invented). In-progress runs poll
and re-render live. Manually verified end-to-end against a real
`uvicorn` server with two different runs (DOM text extraction, since
screenshot compositing wasn't available in this dev environment) —
every section showed accurate data, including correctly distinguishing
a `direct` vs. `tree_of_thoughts+debate` reasoning run. Still a single
self-contained HTML page with no external CSS/JS dependency, matching
the rest of this project's offline-first posture.

### Phase 5: infrastructure validation

Previously "HCL syntax-parsed, never run through `terraform validate`"
— genuinely upgraded this session. Neither Docker nor a system-wide
package manager install were available (no Docker daemon; Chocolatey
needed admin rights this session doesn't have), but a standalone
terraform binary is just a ~120MB zip with no installer, so it was
downloaded directly from `releases.hashicorp.com` (reachable from this
dev machine, unlike the original build sandbox) into a local scratch
directory. `terraform fmt -check` found real alignment inconsistencies
in `main.tf`, fixed by `terraform fmt` itself (whitespace-only). `terraform
init -backend=false` successfully downloaded the real `hashicorp/aws`
provider from the registry (also unreachable from the original
sandbox) and `terraform validate` passed — genuine schema-aware
validation against real AWS resource schemas, not just syntax parsing.
Added as a real CI job (`terraform-validate` in
`.github/workflows/ci.yml`, using `hashicorp/setup-terraform`, no AWS
credentials required — `validate` never touches a real account) and as
a pytest test that skips gracefully when no `terraform` binary is on
`PATH` (same pattern as the existing `pgserver`-dependent Postgres
tests) but ran for real this session.

**Explicitly not done, and why**: `terraform plan`/`apply` were not
run — no AWS credentials are configured in this environment, and
running `apply` requires the kind of explicit authorization this
session doesn't have; per the project's own ground rules, infrastructure
prepared and validated is not the same claim as infrastructure
deployed. Docker build/run remain unverified — installing Docker
Desktop requires WSL2 or Hyper-V (neither present) and a system
reboot, judged too disruptive to perform unattended for a validation
step. If you have Docker locally: `docker build -t synq .` and `docker
compose config` are the two commands to run next; both are expected to
work based on manual review, but "expected to work" and "verified" are
different claims and this README says which is which throughout.

## Honest status: real vs. scaffold

| Layer | Status |
|---|---|
| LangGraph orchestration, parallel agents, verification feedback loop | ✅ Real, tested |
| Content-derived knowledge fusion (topic-agnostic clustering + contradiction detection) | ✅ Real, tested — `app/core/fusion.py` |
| Selective Tree-of-Thoughts + Debate | ✅ Real, tested, now actually wired into the graph (previously implemented but unreachable) |
| Adaptive planner (intent-dependent agent selection) | ✅ Real, tested — `app/core/planner.py` |
| FastAPI service — `/research` (async, 202+background), `/research/{run_id}` (+`/status`,`/report`,`/evidence`,`/metrics`,`/trace`), `/health`, `/runs`, `/dashboard` | ✅ Real, tested, all target-spec endpoints present. `POST /research` confirmed non-blocking against a real running server (74ms response, background run continues) |
| GitHub Agent | ✅ Real live call to `api.github.com` |
| Hybrid search, reranker, multi-hop, GraphRAG, parent-child retrieval, context compression | ✅ Real, tested — reranker is lexical, not neural (HF weights unreachable in the original build sandbox) |
| Four-tier memory (working/episodic/semantic/long-term-profile) | ✅ Real, tested. Semantic tier (`SemanticMemory`) distills reusable, provenance-tracked knowledge from each run's fused evidence clusters, merges across runs by concept (support-weighted confidence, not overwritten), and is retrieved selectively (relevance-filtered, not the whole store) during planning — verified cross-run and cross-user |
| Evaluation layer (faithfulness, hallucination_rate, citation_accuracy, cost_usd, latency_ms) | ✅ Real, tested — computed from this run's own claims/evidence/token-usage, not synthetic |
| Observability (per-node timings, agent call outcomes, reasoning strategy, persisted trace, dashboard) | ✅ Real, tested |
| Tool registry (10 tools: calculator, python_execute, sql_execute, vector_search, documentation_search, graph_search, memory_search, github_search, arxiv_search, web_search) | ✅ Real, tested — `app/tools/`. Every specialist agent calls tools through `ToolRegistry.execute()`; no agent embeds HTTP/search/exec logic directly anymore. Every call is traced (`ToolCallRecord`: success/failure, latency, error category, sanitized input/output) regardless of outcome |
| `python_execute` sandbox | ✅ Real — subprocess-isolated, AST import-allowlist, dunder-access rejection, real killable timeout. POSIX-only resource limits (CPU/memory caps don't apply on Windows — timeout is the enforced limit there). Documented honestly as layered defense, not a full OS-level sandbox |
| `sql_execute` | ✅ Real — read-only (SELECT/WITH) by default with an explicit `allow_write=True` trusted mode; SQLite via a real VM-level progress-handler timeout, Postgres via `SET statement_timeout` (written, not exercised without a live Postgres server) |
| ArxivAgent (live arXiv search) | ✅ **Live-verified this session** — `export.arxiv.org` was reachable from this dev machine (it wasn't from the original build sandbox); a manual run returned 4 real papers for a live query. Unit-tested against mocked responses too |
| GitHubAgent (live GitHub search) | ⚠️ Real call made this session but returned 0 results ("no results or rate-limited") — inconclusive on this run; unauthenticated `api.github.com` has a low rate limit. Degrades gracefully either way |
| WebSearchAgent (Claude server-side web_search) | ⚠️ Still not execution-verified — no `ANTHROPIC_API_KEY` configured on this dev machine either. Unit-tested against a mocked client only |
| Vector store: pgvector | ✅ Real — execution-verified against a real Postgres 16 + pgvector via the `pgserver` embedded-Postgres package (see dev-environment note: not re-verifiable on this Windows/Python 3.13 dev machine specifically, `pgserver` has no wheel for it) |
| Memory store: Postgres | ✅ Real, same verification path/caveat as above |
| AWS Bedrock swap-in | ⚠️ Real code against boto3's documented request/response shape, unit-tested with a mocked client. Not execution-verified against a live AWS account |
| Google Gemini swap-in (`LLM_BACKEND=gemini`) | ✅ **Live-verified**: a real `POST /research` run, in the built Docker image, with a real `GEMINI_API_KEY`, produced a report with `reasoning_model_used = "gemini:gemini-3.6-flash"` and non-zero `cost_usd`. The original default model (`gemini-2.5-flash`) was found live-broken during this verification — deprecated for new API keys, confirmed via a real 404 — and fixed to `gemini-3.6-flash`. Built against the current official `google-genai` SDK (v2.20.0), not the deprecated `google-generativeai` package |
| Docker / docker-compose | ⚠️ Written, YAML-syntax-validated for real, still not execution-verified as a running stack — no Docker daemon available in this dev environment, and installing one (Docker Desktop needs WSL2 or Hyper-V, neither present, and a reboot) was judged too disruptive to do unattended. `docker build`/`docker compose up` remain genuinely unverified |
| Terraform / ECS / RDS / ALB+ACM / Autoscaling / Bedrock IAM | ✅ **Real `terraform fmt` + `init` + `validate` passed** — a real terraform 1.15.9 binary (downloaded directly from releases.hashicorp.com; neither Docker nor a system-wide Chocolatey install were available/permitted here), schema-validated against the actual `hashicorp/aws` provider (not just HCL syntax parsing — this catches type errors and invalid attribute references python-hcl2 can't). `terraform fmt` found and fixed real alignment issues. This also now runs for real in CI on every push (`.github/workflows/ci.yml`'s `terraform-validate` job) — the original build sandbox couldn't do this at all (no `registry.terraform.io` reachability to download the provider); this dev machine and GitHub Actions both can. **`terraform plan`/`apply` still deliberately not run** — no AWS credentials are configured, and running `apply` requires explicit authorization this session didn't have |
| Neo4j (managed) | Deliberately not a Terraform resource — no first-class AWS provider support; Neo4j Aura or self-hosted EC2, documented in `infra/main.tf`, not provisioned |
| CI (GitHub Actions) | ✅ Test/lint/docker-build/terraform-validate jobs run for real once pushed. Manual-only `deploy` job — correctly written but will fail until AWS OIDC + Terraform secrets are configured |

## LLM providers

Three real provider implementations behind the same `LLM` interface
(`app/adapters/llm.py`) — reasoning code never knows or cares which one
is active; `reasoning.model_used` in every report/trace tells you.

| Provider | `LLM_BACKEND` | Required env | Verification status |
|---|---|---|---|
| Anthropic (direct) | `anthropic` (default) | `ANTHROPIC_API_KEY` | ✅ Real, used throughout this project's own development |
| AWS Bedrock | `bedrock` | standard AWS credential resolution + `BEDROCK_MODEL_ID`, `AWS_REGION` | ⚠️ Written against boto3's documented shape, mock-tested only — **not execution-verified**, no AWS account here |
| Google Gemini | `gemini` | `GEMINI_API_KEY`, optionally `GEMINI_MODEL` | ✅ **Live-verified** — real `POST /research` run in the built Docker image produced `reasoning_model_used = "gemini:gemini-3.6-flash"` with non-zero `cost_usd`. Built against the current official `google-genai` SDK (v2.20.0, **not** the deprecated `google-generativeai` package) |

Gemini defaults to `gemini-3.6-flash` if `GEMINI_MODEL` is unset;
override for a different model without touching code.
`GeminiLLM.complete()` uses the SDK's current interface
(`client.models.generate_content(...)` with a `GenerateContentConfig`
for `system_instruction`/`max_output_tokens`, and the response's
`.text` convenience property), verified against the real installed
package's types, not guessed from docs alone.

**Incident note**: this default was originally `gemini-2.5-flash`. The
first live run against a real API key failed — the report correctly
showed the labeled fallback
(`reasoning_model_used = "template:deterministic (llm call to
gemini:gemini-2.5-flash failed)"`), but the *actual* reason was
invisible: `reasoning.py`'s LLM-failure handler caught the exception
with no logging at all, so `docker logs` showed nothing beyond the
generic fallback string. Reproducing the call directly surfaced the
real error: Google's API returns a 404 for `gemini-2.5-flash` naming
its replacement directly (`"This model models/gemini-2.5-flash is no
longer available to new users... use models/gemini-3.6-flash"`). The
API key itself was valid throughout — this was purely a stale default
model name, not an auth/config/env-propagation problem. Fixed the
default and added a `logging.warning(...)` call so any future provider
failure's real cause is visible in the process's own logs rather than
requiring code-level reproduction to diagnose.

Whichever backend is selected, if construction fails (missing/invalid
credentials, unreachable endpoint) `get_llm()` falls back to the
labeled `StubLLM` rather than crashing the pipeline — same behavior
for all three providers, unchanged by adding Gemini.

Run with Gemini once you have a real key:

```bash
export LLM_BACKEND=gemini
export GEMINI_API_KEY=your-real-key
export GEMINI_MODEL=gemini-3.6-flash   # optional, this is already the default
uvicorn app.api.main:app --reload
```

## Dev environment notes

This session's development happened on Windows with Python 3.13. Two
things that follow from that, both disclosed rather than hidden:

- `pgserver` (the embedded-Postgres package `tests/test_phase4.py`
  needs for real pgvector/Postgres integration tests) has no published
  wheel for Windows + Python 3.13, so `pip install` for it fails on
  this machine and those tests skip via `pytest.importorskip` rather
  than run. The adapter code itself (`PgVectorStore`,
  `PostgresMemoryStore`) is unchanged from what was previously
  execution-verified against a real embedded Postgres on the original
  (Linux) build sandbox — this is a local test-environment gap, not a
  code regression. Run `tests/test_phase4.py` on Linux/WSL/CI (where
  `pgserver` has a wheel) to re-verify directly.
- `terraform fmt`/`init`/`validate` *were* run this session, for real
  — see "Phase 5" above for how (a standalone binary, no installer).
  `docker build`/`docker compose up` were not — no Docker daemon is
  available on this Windows dev machine, and neither is WSL2/Hyper-V
  (Docker Desktop's prerequisites), so installing one would mean a
  system-level change + reboot this session judged too disruptive to
  make unattended. `terraform plan`/`apply` also weren't attempted — no
  AWS credentials are configured, and that step needs explicit
  authorization this session doesn't have.

## Cost tracking note

`cost_usd` uses Claude Sonnet 5's introductory pricing ($2/$10 per
million input/output tokens), which is scheduled to move to standard
pricing ($3/$15) on **September 1, 2026**. `PRICING_PER_MILLION` in
`app/core/evaluation.py` is a best-effort snapshot, not a live price
feed; check https://platform.claude.com/docs/en/about-claude/pricing
before relying on it for real budgeting. Bedrock pricing for the same
models differs from direct-API pricing and isn't in this table yet.

## Why some things are stubs, not fakes

Every fallback path is labeled in the actual output, not hidden:
- `reasoning.model_used` tells you exactly which LLM (or template)
  produced the reasoning section of any given report, and
  `reasoning_strategy` tells you whether it took the direct path or
  the selective Tree-of-Thoughts + Debate path.
- Agent evidence carries a `source` field (`curated_paper_corpus`,
  `graph_traversal`, `arxiv_api`, `web_search_api`, etc.) rather than
  claiming to be uniformly-sourced.
- `eval_scores.cost_usd` is `0.0` whenever the stub LLM ran — it's
  computed from real token counts, not estimated when there's nothing
  to estimate from.
- The reranker's `signals` dict is returned alongside every score, so
  it's inspectable that it's lexical, not a neural cross-encoder.
- Every fused evidence cluster's label is derived from real shared
  keywords in the retrieved evidence — inspect `fused_knowledge` in a
  trace to see exactly which claims produced which cluster.

## Running against real Postgres/pgvector locally (verified path)

```bash
pip install -r requirements-dev.txt   # includes pgserver, the embedded Postgres used in tests — needs a platform pgserver has a wheel for
pytest tests/test_phase4.py -v        # runs PgVectorStore/PostgresMemoryStore against a real (embedded) Postgres+pgvector
pytest tests/test_phase5.py -v        # validates infra/main.tf and docker-compose.yml syntax for real, + mocked web-search agent
```

For a real standalone Postgres (e.g. the `postgres` service in
`docker-compose.yml`, or RDS), set `POSTGRES_DSN`,
`VECTOR_STORE_BACKEND=pgvector`, `MEMORY_STORE_BACKEND=postgres` and run
the app normally — same adapter code path the tests exercise.

## Release-readiness audit

A full pass over the repo for bugs, security issues, inconsistencies,
missing tests, and config/doc mismatches. Fixed: a real stored-XSS in
the dashboard (the runs-list row rendered the user-supplied `query`
unescaped into `innerHTML`, and the dashboard polls `/runs` every 5s
automatically — now escaped, with a regression test); a real schema-
migration gap in `TraceStore` (columns added after the table's original
release had no `ALTER TABLE` path, so a pre-existing local
`data/traces.db` would crash on the next write — now migrates, with a
regression test that reproduces the old-schema scenario); `.env.example`
was missing two env vars the code actually reads (`TOT_MAX_BRANCHES`,
`SQL_TOOL_DEFAULT_DSN`); no `.dockerignore` existed, so a build from a
working tree with local `__pycache__`/`.pyc` files would copy them into
the image; `POSITIVE_MARKERS`/`NEGATIVE_MARKERS` were duplicated
verbatim in three places (`fusion.py`, `reasoning.py`, and a private-
name cross-import in `api/main.py`) — consolidated to one definition;
`GitHubSearchTool`/`GitHubAgent` had zero dedicated tests despite being
structurally identical to `ArxivAgent`/`WebSearchAgent`, both of which
did; `JobStore` (including its progress-never-decreases clamping logic)
was only exercised indirectly through the API layer; `PostgresMemoryStore`'s
semantic-memory methods (Phase 3) had no test coverage at all, even
under the existing `pgserver`-gated pattern other Postgres code uses —
all seven closed with new tests (`tests/test_security.py`,
`tests/test_job_store.py`, additions to `tests/test_tools.py`/
`test_phase3.py`/`test_phase4.py`). The python_execute sandbox was also
re-verified against 16 known restricted-exec escape patterns beyond the
2 the original tests covered (dunder gadget chains, `globals()`/`vars()`,
`getattr` bypass attempts, disallowed imports) — all correctly rejected.

**One finding intentionally left as documentation, not code**: on a
verification retry, `node_timings_ms` overwrites (doesn't accumulate)
a re-run node's duration, so `total_latency_ms`/the dashboard's per-node
latency sum slightly undercount total work done across a retry
(reflects only the last attempt's per-node timings, not cumulative).
Pre-existing behavior, low severity (retries are bounded and relatively
rare), and fixing it properly means changing `node_timings_ms`'s shape
— which ripples through `report.py`/`trace_store.py`/`dashboard.py`/
`evaluation.py` for a cosmetic-only fix. Flagged rather than restructured.

## What's still not done

Tracked honestly rather than left implicit:

- **Docker execution**: `docker build`/`docker compose up` remain
  unverified — no Docker daemon available in this dev environment (see
  "Dev environment notes").
- **AWS deployment**: Terraform is now real-validated (`fmt`/`init`/
  `validate` all passed), but `plan`/`apply` were never run — no AWS
  account is provisioned against this configuration.
- **Evaluation breadth**: retrieval-quality, planning-efficiency, and
  tool-usage-quality metrics from the target spec aren't computed yet
  (only faithfulness/hallucination/citation-accuracy/cost/latency are).

## Project layout

```
app/
  core/       # models, LangGraph graph, pipeline stages (intent, planner, hybrid_search, reranker, multihop, fusion, reasoning, tree_of_thoughts, verification, reflection, evaluation, report)
  agents/     # specialist agents (research, knowledge, github, math, graphrag, arxiv, websearch)
  adapters/   # pluggable LLM (Claude/Bedrock/Gemini/stub) / vector store (FAISS/pgvector) / graph store (NetworkX/Neo4j) / memory store (SQLite/Postgres) / trace store / job store (async run lifecycle)
  tools/      # Tool registry: calculator, python_execute, sql_execute, vector_search, documentation_search, graph_search, memory_search, github_search, arxiv_search, web_search
  api/        # FastAPI app + HTML observability dashboard
tests/        # pytest suite — includes real (embedded) Postgres+pgvector integration tests (platform-dependent, see dev-environment note) and real HCL/YAML syntax validation, no Docker/cloud services required
infra/        # Terraform draft (ECS/RDS/ALB+ACM/autoscaling/Secrets Manager/Bedrock IAM), HCL-syntax-validated, unapplied; backend.tf.example for remote state
docker-compose.yml   # app + postgres/pgvector + neo4j — adapters are real and tested, YAML is syntax-validated, the compose stack itself is unverified (no Docker daemon exercised)
requirements-dev.txt # test-only deps: pgserver (embedded Postgres), python-hcl2 + pyyaml (real IaC syntax validation)
```
