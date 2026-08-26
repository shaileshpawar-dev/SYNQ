"""
Seed documents loaded into the vector store on first run.

Carried over from the original prototype's knowledge_base.py — original
summaries written for this project, not scraped/quoted from any single
paper. This is still a small curated corpus, not live arXiv/web search
(Phase 2 scope), and that's surfaced honestly via each doc's source_type
rather than hidden.
"""

from __future__ import annotations

SEED_DOCS: list[dict] = [
    {
        "id": "doc_001",
        "title": "Retrieval-Augmented Memory (RAG-style episodic store)",
        "source_type": "paper_summary",
        "text": (
            "Approach: every conversation turn is embedded and stored in a "
            "vector index (e.g. Pinecone, FAISS, pgvector). At inference time "
            "the top-k similar past turns are retrieved and injected into the "
            "prompt. Strength: scales to millions of memories, cheap to "
            "update, works with any LLM. Weakness: retrieval is similarity-"
            "based, not importance- or recency-aware by default, so it can "
            "surface stale or irrelevant memories, and it has no built-in "
            "mechanism for forgetting or consolidating memories over time."
        ),
    },
    {
        "id": "doc_002",
        "title": "Reflective / Generative Agent Memory (Stanford 'Generative Agents' style)",
        "source_type": "paper_summary",
        "text": (
            "Approach: memories are stored as natural-language observations, "
            "each scored on recency, importance, and relevance. Periodically "
            "the agent runs a 'reflection' step that synthesizes higher-level "
            "insights from clusters of raw memories, and stores those "
            "reflections back into memory. Strength: produces coherent "
            "long-horizon behavior and personality consistency. Weakness: "
            "reflection passes add latency and LLM-call cost, and the "
            "importance/recency scoring is heuristic and needs tuning per "
            "domain."
        ),
    },
    {
        "id": "doc_003",
        "title": "Structured / Graph Memory (Knowledge-graph backed agents)",
        "source_type": "paper_summary",
        "text": (
            "Approach: facts extracted from interactions are stored as "
            "subject-predicate-object triples in a knowledge graph rather "
            "than raw text. Retrieval is via graph traversal or query, not "
            "just embedding similarity. Strength: supports precise multi-hop "
            "reasoning ('who reports to whom') and is auditable/editable "
            "fact by fact. Weakness: extraction pipelines are brittle on "
            "unstructured text, and graph maintenance (dedup, conflict "
            "resolution) is real engineering overhead."
        ),
    },
    {
        "id": "doc_004",
        "title": "Hierarchical / Tiered Memory (working + episodic + semantic)",
        "source_type": "paper_summary",
        "text": (
            "Approach: memory is split into tiers -- a small fast 'working "
            "memory' (current context window), a medium-term episodic store "
            "(recent sessions), and a long-term semantic store (consolidated "
            "facts and preferences). A background process periodically "
            "compresses episodic memory into semantic memory. Strength: "
            "mirrors human memory consolidation, keeps prompt size bounded, "
            "and separates 'what happened' from 'what's generally true'. "
            "Weakness: the consolidation policy is a nontrivial design "
            "decision and poor tuning causes either bloated prompts or lost "
            "detail."
        ),
    },
    {
        "id": "doc_005",
        "title": "Parametric / Fine-tuned Memory",
        "source_type": "paper_summary",
        "text": (
            "Approach: instead of an external store, the model itself is "
            "periodically fine-tuned or updated (e.g. via LoRA adapters) on "
            "new user-specific data so memory is baked into weights. "
            "Strength: no retrieval latency at inference time, memory is "
            "implicit and can generalize. Weakness: expensive and slow to "
            "update per-user, risk of catastrophic forgetting, and much "
            "harder to audit/delete a specific memory."
        ),
    },
    {
        "id": "doc_006",
        "title": "Internal Engineering Note: Memory Cost & Latency Benchmarks",
        "source_type": "benchmark",
        "text": (
            "Internal benchmark notes (illustrative): vector-store episodic "
            "retrieval typically adds 20-80ms at p50 for k=5 over a "
            "few-million vector index. Reflection-style summarization passes "
            "add one extra LLM call per consolidation cycle, roughly 1-3s "
            "depending on context size. Knowledge-graph extraction pipelines "
            "add the most engineering time up front but the least per-query "
            "latency once built. Parametric updates are the most expensive "
            "per-update but add zero inference latency."
        ),
    },
    {
        "id": "doc_007",
        "title": "Internal Doc: Enterprise Chatbot Memory Requirements",
        "source_type": "internal_doc",
        "text": (
            "For an enterprise support/chat product, requirements typically "
            "include: per-tenant data isolation, the ability to delete a "
            "specific user's memory on request (compliance), predictable "
            "latency under load, and auditability of what the bot 'knows' "
            "about a user. These constraints tend to favor an external, "
            "structured store (vector DB plus optional graph layer) over "
            "parametric fine-tuning, because external stores can be "
            "inspected, exported, and deleted per-record."
        ),
    },
    {
        "id": "doc_008",
        "title": "GitHub Ecosystem Note: Common OSS Memory Stacks",
        "source_type": "internal_doc",
        "text": (
            "Widely used open-source building blocks for agent memory "
            "include LangChain / LangGraph memory modules, vector stores "
            "such as FAISS, Pinecone, Weaviate and pgvector, and "
            "orchestration frameworks like AutoGen and CrewAI which layer "
            "short-term working memory on top of one of these long-term "
            "stores. Most production agent stacks compose two tiers rather "
            "than picking a single 'pure' architecture."
        ),
    },
]
