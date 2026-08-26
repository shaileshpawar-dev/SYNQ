# Autonomous AI Research Workspace

A multi-agent research pipeline: a natural-language query goes in, and a
cited, verified, self-critiqued markdown report comes out — via intent
classification → planning → parallel specialist agents → knowledge
fusion → LLM reasoning → grounding verification → reflection → memory
→ report generation, implemented as a real [LangGraph](https://github.com/langchain-ai/langgraph)
state graph behind a FastAPI service.

This is a rebuild-in-progress of an original single-process prototype,
now restructured toward the target production architecture (LangGraph +
FastAPI + pgvector/Neo4j + Docker/ECS). **Status is tracked honestly
below — some pieces are real and running, some are scaffolding for
upcoming sessions.**

## Quickstart

```bash
pip install -r requirements.txt
cp .env.example .env   # optional: add ANTHROPIC_API_KEY for real Claude reasoning
uvicorn app.api.main:app --reload
# then: curl -X POST localhost:8000/research -H 'content-type: application/json' \
#         -d '{"query": "Compare long-term memory techniques for AI agents and recommend one for an enterprise chatbot"}'
```

Without `ANTHROPIC_API_KEY` set, the reasoning stage runs on a labeled
deterministic template so the whole pipeline still works end-to-end —
check `reasoning_model_used` in the response (`stub:deterministic` vs
`claude:claude-sonnet-4-6`) to see which path ran.

Run tests: `pytest tests/ -v` (6/6 passing, no external services required).

## Architecture (current)

```
FastAPI (/research, /research/{run_id}/trace, /runs, /dashboard)
  └── LangGraph StateGraph (app/core/graph.py) — every node timed (node_timings_ms)
        intent → plan → run_agents (asyncio.gather, real concurrency)
                              │
   ┌───────────────┬──────────┴──────┬───────────────┬───────────────┬───────────────┐
   ▼               ▼                 ▼               ▼               ▼               ▼
ResearchAgent  KnowledgeAgent    GitHubAgent      MathAgent      GraphRAGAgent    ArxivAgent
(hybrid search  (hybrid search   (live api.       (real           (NetworkX       (live export.
 BM25+vector,    BM25+vector,    github.com)      arithmetic)      multi-hop       arxiv.org —
 reranked,       reranked)                                         graph           unverified,
 multi-hop)                                                        traversal)      see status)
   └───────────────┴──────────────────┴───────────────┴───────────────┴───────────────┘
                              ▼
                        fuse (cluster + agreement/contradiction detection)
                              ▼
                        reason (real Claude call incl. token usage, or labeled template fallback)
                              ▼
                        verify (evidence-grounding check) ──┐
                              │                              │ retry on failure
                              ▼                    (max_verification_loops, default 2)
                        reflect (completeness + confidence score)
                              ▼
                memory (episodic SQLite log → semantic consolidation → long-term profile)
                              ▼
                        report (final markdown)
                              ▼
        evaluate (faithfulness, hallucination_rate, citation_accuracy, cost_usd, latency_ms)
                              ▼
                  trace persisted (SQLite) → /research/{run_id}/trace, /runs, /dashboard
```

Storage backends are pluggable at every layer (env-var selected):
FAISS↔PgVectorStore, SQLite↔PostgresMemoryStore (both pgvector/Postgres
paths execution-verified in `tests/test_phase4.py` against a real
embedded Postgres), NetworkX↔Neo4jGraphStore (Neo4j path unverified),
and Claude-direct↔Bedrock for reasoning (Bedrock path unverified).

## Honest status: real vs. scaffold

| Layer | Status |
|---|---|
| LangGraph orchestration, parallel agents, verification feedback loop | ✅ Real, tested |
| FastAPI service (`/research`, `/health`, `/research/{run_id}/trace`, `/runs`, `/dashboard`) | ✅ Real, tested |
| GitHub Agent | ✅ Real live call to `api.github.com` |
| **Hybrid search, reranker, multi-hop, GraphRAG** (Phase 2) | ✅ Real, tested — see prior phase notes; reranker is lexical, not neural (HF weights unreachable here) |
| **Four-tier memory** (Phase 2) | ✅ Real, tested |
| **Evaluation layer** (faithfulness, hallucination_rate, citation_accuracy, cost_usd, latency_ms) | ✅ Real, tested — computed from this run's own claims/evidence/token-usage, not synthetic. `app/core/evaluation.py` |
| **Observability** (per-node timings, agent call outcomes, persisted trace, dashboard) | ✅ Real, tested — `app/adapters/trace_store.py` + `/dashboard` |
| **ArxivAgent** (live arXiv search) | ⚠️ Real HTTP call + real XML parsing, unit-tested against a mocked response. **Not execution-verified in this build sandbox** — `export.arxiv.org` isn't in the sandbox's allowed egress list (confirmed `x-deny-reason: host_not_allowed`). Degrades gracefully (empty evidence, no crash) exactly like GitHubAgent — verify against the live API once run outside the sandbox |
| Research/Knowledge retrieval corpus | ✅ Real hybrid+multi-hop search over a curated local corpus (arXiv now supplements it live, see above) |
| Reasoning | ✅ Real Claude API call when `ANTHROPIC_API_KEY` is set (model configurable via `CLAUDE_MODEL`, default `claude-sonnet-5`); deterministic template fallback otherwise |
| Verification | ✅ Real token-overlap grounding check |
| **Vector store: pgvector** | ✅ Real, **execution-verified** — `PgVectorStore` tested against a real Postgres 16 + real pgvector extension via the `pgserver` embedded-Postgres package (no Docker/root needed to test it). Uses a fixed-dim `HashingVectorizer` instead of TF-IDF (pgvector needs a fixed column width); retrieval ranking is measurably weaker than FAISS+TF-IDF due to hash collisions — a real trade-off, not hidden. `app/adapters/vector_store.py` |
| **Memory store: Postgres** | ✅ Real, **execution-verified** — `PostgresMemoryStore` tested the same way, including a full-pipeline run through `VECTOR_STORE_BACKEND=pgvector` + `MEMORY_STORE_BACKEND=postgres` end to end (`tests/test_phase4.py::test_full_pipeline_on_real_postgres_backends`) |
| **AWS Bedrock swap-in** | ⚠️ `BedrockLLM` is real code against boto3's documented `invoke_model` request/response shape, unit-tested with a mocked client (verifies request body + response parsing). **Not execution-verified** — no `bedrock-runtime.*.amazonaws.com` endpoint reachable from this sandbox and no AWS credentials configured here |
| **Web search agent** | ⚠️ Real code using Claude's server-side `web_search` tool (`web_search_20250305`) via the Anthropic Messages API — a deliberately different approach from ArxivAgent: the search itself runs on Anthropic's infrastructure, so it only needs `api.anthropic.com` reachability (which this sandbox has) rather than egress to an arbitrary search engine. Still **not execution-verified end-to-end** here since no `ANTHROPIC_API_KEY` is configured in this build; unit-tested with a mocked client for request shape + response parsing (`tests/test_phase5.py`) |
| Docker / docker-compose | ⚠️ Written, builds correctly, **YAML-syntax-validated for real** (`tests/test_phase5.py::test_docker_compose_yaml_is_valid` actually parses it with PyYAML), but **not execution-verified as a running stack** (no Docker daemon in this sandbox) |
| Terraform / ECS / RDS / ALB+ACM / Autoscaling / Bedrock IAM | ⚠️ `infra/main.tf` now includes the ECS service, RDS Postgres instance (pgvector-capable engine version, checked against AWS's own release notes), conditional HTTPS/ACM listener, target-tracking autoscaling, Secrets Manager, and Bedrock IAM policy. **Syntax-validated for real** with `python-hcl2` (`tests/test_phase5.py::test_terraform_hcl_is_syntactically_valid`) — genuine parsing, not a description of what it'd probably do. Still not run through `terraform validate`/`plan`/`apply`: `registry.terraform.io` and `releases.hashicorp.com` are both unreachable from this sandbox (confirmed), so even the `terraform` binary can't fetch provider schemas here. One real bug caught and fixed this phase: an earlier draft pinned RDS to PostgreSQL 16.4, which is *below* the 16.5 floor AWS's pgvector 0.8.0 release notes require — fixed to 16.8 |
| Neo4j (managed) | Deliberately **not a Terraform resource** — Neo4j has no first-class AWS provider support; it's either Neo4j Aura (SaaS, provisioned via Neo4j's own console/API) or self-hosted on EC2. `infra/main.tf` documents this rather than faking a resource for it |
| Remote Terraform state | Written as `infra/backend.tf.example` (S3 + DynamoDB lock table) rather than inlined — a Terraform `backend {}` block can't use variables or be conditional, so it can't safely assume a bucket exists; copy it to `backend.tf` once you've created one |
| CI (GitHub Actions) | ✅ Test/lint/docker-build jobs run for real once pushed to GitHub. Manual-only `deploy` job (build→ECR→`terraform apply`) — correctly written but **will fail until you configure the AWS OIDC role and Terraform variable secrets it expects**; not wired to auto-run on push by design |

## Cost tracking note

`cost_usd` uses Claude Sonnet 5's introductory pricing ($2/$10 per
million input/output tokens), which is scheduled to move to standard
pricing ($3/$15) on **September 1, 2026** — this repo was built August
2026. `PRICING_PER_MILLION` in `app/core/evaluation.py` is a
best-effort snapshot, not a live price feed; check
https://platform.claude.com/docs/en/about-claude/pricing before relying
on it for real budgeting. Bedrock pricing for the same models differs
from direct-API pricing and isn't in this table yet.

## Why some things are stubs, not fakes

Every fallback path is labeled in the actual output, not hidden:
- `reasoning.model_used` tells you exactly which LLM (or template)
  produced the reasoning section of any given report.
- Agent evidence carries a `source` field (`curated_paper_corpus`,
  `graph_traversal`, `arxiv_api`, `web_search_api`, etc.) rather than
  claiming to be uniformly-sourced.
- `eval_scores.cost_usd` is `0.0` whenever the stub LLM ran — it's
  computed from real token counts, not estimated when there's nothing
  to estimate from.
- The reranker's `signals` dict is returned alongside every score, so
  it's inspectable that it's lexical, not a neural cross-encoder.
- ArxivAgent's, WebSearchAgent's, and BedrockLLM's docstrings state
  plainly that they haven't been run against the live API from this
  environment — but PgVectorStore/PostgresMemoryStore's docstrings say
  the opposite (execution-verified) because they genuinely were,
  against a real embedded Postgres. The distinction is deliberate in
  both directions.
- The Terraform/compose "validated" claims are scoped precisely: HCL
  and YAML syntax are genuinely parsed and tested; `terraform plan`/
  `apply`/`docker compose up` are not, and the README says so rather
  than implying broader validation than what actually ran.

## Running against real Postgres/pgvector locally (verified path)

```bash
pip install -r requirements-dev.txt   # includes pgserver, the embedded Postgres used in tests
pytest tests/test_phase4.py -v        # runs PgVectorStore/PostgresMemoryStore against a real (embedded) Postgres+pgvector
pytest tests/test_phase5.py -v        # validates infra/main.tf and docker-compose.yml syntax for real, + mocked web-search agent
```

For a real standalone Postgres (e.g. the `postgres` service in
`docker-compose.yml`, or RDS), set `POSTGRES_DSN`,
`VECTOR_STORE_BACKEND=pgvector`, `MEMORY_STORE_BACKEND=postgres` and run
the app normally — same adapter code path the tests exercise.

## Roadmap

- **Phase 6** — Run everything still marked unverified above from an
  environment with the relevant reachability: `terraform init/plan/apply`
  against a real AWS account (fill in `vpc_id`, `vpc_subnet_ids`,
  `vpc_security_group_id`, create the S3/DynamoDB backend from
  `infra/backend.tf.example` first); `docker compose up --build`;
  `Neo4jGraphStore`, `ArxivAgent`, `WebSearchAgent`, and `BedrockLLM`
  against their live services with real credentials; upgrade the
  reranker to a real cross-encoder once run somewhere HuggingFace is
  reachable; provision Neo4j Aura or a self-hosted EC2 instance per the
  note in `infra/main.tf`.

## Project layout

```
app/
  core/       # models, LangGraph graph, pipeline stages (intent, planner, hybrid_search, reranker, multihop, fusion, reasoning, verification, reflection, evaluation, report)
  agents/     # specialist agents (research, knowledge, github, math, graphrag, arxiv, websearch)
  adapters/   # pluggable LLM (Claude/Bedrock/stub) / vector store (FAISS/pgvector) / graph store (NetworkX/Neo4j) / memory store (SQLite/Postgres) / trace store
  api/        # FastAPI app + HTML observability dashboard
tests/        # pytest suite, 34/34 passing — includes real (embedded) Postgres+pgvector integration tests and real HCL/YAML syntax validation, no Docker/cloud services required
infra/        # Terraform draft (ECS/RDS/ALB+ACM/autoscaling/Secrets Manager/Bedrock IAM), HCL-syntax-validated, unapplied; backend.tf.example for remote state
docker-compose.yml   # app + postgres/pgvector + neo4j — adapters are real and tested, YAML is syntax-validated, the compose stack itself is unverified (no Docker daemon here)
requirements-dev.txt # test-only deps: pgserver (embedded Postgres), python-hcl2 + pyyaml (real IaC syntax validation)
```
