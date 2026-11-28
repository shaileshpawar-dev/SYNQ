"""
Memory store adapter — four-tier memory.

  - Working memory   : the live PipelineState threaded through a single
                        LangGraph run (app/core/models.py). Scoped to one
                        request; not persisted here by design.
  - Episodic memory   : one row per past run (`episodes` table) — "what
                        happened": query, intent, confidence, timestamp.
  - Semantic memory   : (SYNQ Phase 3) structured, reusable KNOWLEDGE
                        distilled from a completed run's fused evidence
                        clusters (`semantic_memories` table) — not a
                        raw session transcript, not chain-of-thought.
                        Each row is a SemanticMemory: a concept, a
                        distilled statement, provenance, confidence, and
                        which past runs reinforced it. Consolidated by
                        `upsert_semantic_memory()` at the end of a run
                        (see graph.py:node_memory) and retrieved
                        selectively by `retrieve_relevant_memories()`
                        during planning (see graph.py:node_plan) — never
                        the whole store at once.
  - Long-term profile : the pre-existing `semantic_facts` table (kept
                        from the original prototype) — a coarser,
                        always-on rollup ("this user's dominant query
                        intent historically") distinct from the
                        concept-level semantic memory above: it's a
                        stable user *preference*, not a piece of
                        research knowledge that could be cited.

Local dev: SQLite file, same schema shape a Postgres table would use.
Production: PostgresMemoryStore implements the identical interface —
call sites in graph.py don't change when swapping backends.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app.core.models import SemanticMemory

_STOPWORDS = {
    "the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with",
    "this", "that", "compare", "recommend", "one", "which", "what", "how",
}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-Z\-]+", text.lower())
            if w not in _STOPWORDS and len(w) > 2}


def _memory_id(user_id: str, concept: str) -> str:
    """Deterministic from (user_id, concept) so the same concept
    re-encountered in a later run merges into the existing record
    instead of creating a duplicate — this IS the dedup mechanism."""
    return hashlib.sha1(f"{user_id}::{concept.lower()}".encode()).hexdigest()[:12]


class MemoryStore:
    def __init__(self, db_path: str = "data/memory.db"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path, timeout=30.0)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS episodes (
                    run_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    primary_intent TEXT,
                    confidence REAL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS semantic_facts (
                    user_id TEXT NOT NULL,
                    fact_key TEXT NOT NULL,
                    fact_value TEXT NOT NULL,
                    support_count INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, fact_key)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS semantic_memories (
                    memory_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    concept TEXT NOT NULL,
                    statement TEXT NOT NULL,
                    domain TEXT,
                    source_run_ids TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    provenance TEXT NOT NULL,
                    related_concepts TEXT NOT NULL,
                    support_count INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (user_id, concept)
                )
                """
            )
            conn.commit()

    def record(self, run_id: str, user_id: str, query: str,
               primary_intent: str, confidence: float) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO episodes "
                "(run_id, user_id, query, primary_intent, confidence, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, user_id, query, primary_intent, confidence,
                 datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()

    def similar_past_queries(self, user_id: str, primary_intent: str, limit: int = 3) -> list[dict]:
        """Exact-intent-match recall — same scope as the original prototype.
        Semantic recall via embeddings is Phase 2 scope."""
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM episodes WHERE user_id = ? AND primary_intent = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (user_id, primary_intent, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def consolidate(self, user_id: str) -> dict:
        """
        Episodic -> long-term-profile consolidation. Real (if simple)
        aggregation over this user's episode history: the dominant
        query intent and how consistently they favor it. Runs cheaply
        (no LLM call) so it can execute after every episode without
        adding latency.
        """
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT primary_intent, COUNT(*) as n FROM episodes WHERE user_id = ? "
                "GROUP BY primary_intent ORDER BY n DESC", (user_id,),
            ).fetchall()
            total = sum(r["n"] for r in rows)
            if not rows or total == 0:
                return {}

            top = rows[0]
            fact_value = f"{top['primary_intent']} ({top['n']}/{total} queries)"
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO semantic_facts (user_id, fact_key, fact_value, support_count, updated_at) "
                "VALUES (?, 'dominant_intent', ?, ?, ?) "
                "ON CONFLICT(user_id, fact_key) DO UPDATE SET "
                "fact_value = excluded.fact_value, support_count = excluded.support_count, "
                "updated_at = excluded.updated_at",
                (user_id, fact_value, top["n"], now),
            )
            conn.commit()
            return {"dominant_intent": fact_value}

    def get_semantic_profile(self, user_id: str) -> dict[str, str]:
        """Long-term profile read path — consolidated facts, not raw episodes."""
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT fact_key, fact_value FROM semantic_facts WHERE user_id = ?", (user_id,),
            ).fetchall()
            return {r["fact_key"]: r["fact_value"] for r in rows}

    def upsert_semantic_memory(self, user_id: str, concept: str, statement: str, domain: str,
                                source_run_id: str, confidence: float,
                                provenance: list[str], related_concepts: list[str]) -> SemanticMemory:
        """
        Consolidation write path (see graph.py:node_memory). Merges into
        an existing memory for this (user_id, concept) if one exists —
        support_count increments, confidence becomes a support-weighted
        running average (real evidence accumulation, not overwritten
        blindly), source_run_ids/provenance/related_concepts are unioned,
        and `statement` is updated to this run's version (the newer
        synthesis, since later runs typically saw more/fresher evidence).
        """
        memory_id = _memory_id(user_id, concept)
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            existing = conn.execute(
                "SELECT * FROM semantic_memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()

            if existing is None:
                mem = SemanticMemory(
                    memory_id=memory_id, user_id=user_id, concept=concept, statement=statement,
                    domain=domain, source_run_ids=[source_run_id], confidence=confidence,
                    provenance=sorted(set(provenance)), related_concepts=sorted(set(related_concepts)),
                    support_count=1, created_at=now, updated_at=now,
                )
            else:
                old_support = existing["support_count"]
                merged_confidence = round(
                    (existing["confidence"] * old_support + confidence) / (old_support + 1), 3)
                mem = SemanticMemory(
                    memory_id=memory_id, user_id=user_id, concept=concept, statement=statement,
                    domain=domain or existing["domain"],
                    source_run_ids=sorted(set(json.loads(existing["source_run_ids"])) | {source_run_id}),
                    confidence=merged_confidence,
                    provenance=sorted(set(json.loads(existing["provenance"])) | set(provenance)),
                    related_concepts=sorted(set(json.loads(existing["related_concepts"])) | set(related_concepts)),
                    support_count=old_support + 1, created_at=existing["created_at"], updated_at=now,
                )

            conn.execute(
                "INSERT INTO semantic_memories (memory_id, user_id, concept, statement, domain, "
                "source_run_ids, confidence, provenance, related_concepts, support_count, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(memory_id) DO UPDATE SET "
                "statement=excluded.statement, domain=excluded.domain, source_run_ids=excluded.source_run_ids, "
                "confidence=excluded.confidence, provenance=excluded.provenance, "
                "related_concepts=excluded.related_concepts, support_count=excluded.support_count, "
                "updated_at=excluded.updated_at",
                (mem.memory_id, mem.user_id, mem.concept, mem.statement, mem.domain,
                 json.dumps(mem.source_run_ids), mem.confidence, json.dumps(mem.provenance),
                 json.dumps(mem.related_concepts), mem.support_count, mem.created_at, mem.updated_at),
            )
            conn.commit()
        return mem

    def retrieve_relevant_memories(self, user_id: str, query: str, limit: int = 3) -> list[SemanticMemory]:
        """Keyword-overlap ranking against (concept + statement) — the
        same lightweight, dependency-free technique used elsewhere in
        this codebase (fusion.py, reranker.py), not a fabricated
        embedding similarity. Only memories with actual overlap are
        returned — an unrelated query gets an empty list, not the whole
        store, matching 'only retrieve relevant memories.'"""
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM semantic_memories WHERE user_id = ?", (user_id,)
            ).fetchall()

        q_tokens = _tokens(query)
        scored = []
        for row in rows:
            overlap = len(q_tokens & _tokens(f"{row['concept']} {row['statement']}"))
            if overlap > 0:
                scored.append((overlap, row))
        scored.sort(key=lambda x: -x[0])

        return [
            SemanticMemory(
                memory_id=r["memory_id"], user_id=r["user_id"], concept=r["concept"],
                statement=r["statement"], domain=r["domain"] or "",
                source_run_ids=json.loads(r["source_run_ids"]), confidence=r["confidence"],
                provenance=json.loads(r["provenance"]), related_concepts=json.loads(r["related_concepts"]),
                support_count=r["support_count"], created_at=r["created_at"], updated_at=r["updated_at"],
            )
            for _, r in scored[:limit]
        ]

    def remove_run(self, run_id: str) -> dict:
        """#14: removes a deleted run's contribution to memory. The run id is
        dropped from every semantic memory's source_run_ids; a memory left
        with no source run is deleted. The run's episode row is removed too."""
        updated = deleted = 0
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT memory_id, source_run_ids FROM semantic_memories").fetchall()
            for memory_id, raw in rows:
                src_ids = json.loads(raw)
                if run_id not in src_ids:
                    continue
                remaining = [r for r in src_ids if r != run_id]
                if remaining:
                    conn.execute(
                        "UPDATE semantic_memories SET source_run_ids = ?, "
                        "support_count = MAX(support_count - 1, 1) WHERE memory_id = ?",
                        (json.dumps(remaining), memory_id),
                    )
                    updated += 1
                else:
                    conn.execute("DELETE FROM semantic_memories WHERE memory_id = ?", (memory_id,))
                    deleted += 1
            conn.execute("DELETE FROM episodes WHERE run_id = ?", (run_id,))
            conn.commit()
        return {"memories_updated": updated, "memories_deleted": deleted}


class PostgresMemoryStore:
    """
    Real Postgres backend for the same episodic/semantic/long-term-profile
    interface as MemoryStore, execution-verified in the original build
    sandbox against an embedded Postgres 16 (via `pgserver`) — see
    tests/test_phase4.py. Same method signatures as MemoryStore so
    graph.py doesn't change when swapping backends.
    """

    def __init__(self, dsn: str):
        import psycopg
        self._conn = psycopg.connect(dsn, autocommit=True)
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS episodes (
                run_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                query TEXT NOT NULL,
                primary_intent TEXT,
                confidence REAL,
                created_at TIMESTAMPTZ NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_facts (
                user_id TEXT NOT NULL,
                fact_key TEXT NOT NULL,
                fact_value TEXT NOT NULL,
                support_count INTEGER NOT NULL DEFAULT 1,
                updated_at TIMESTAMPTZ NOT NULL,
                PRIMARY KEY (user_id, fact_key)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_memories (
                memory_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                concept TEXT NOT NULL,
                statement TEXT NOT NULL,
                domain TEXT,
                source_run_ids JSONB NOT NULL,
                confidence REAL NOT NULL,
                provenance JSONB NOT NULL,
                related_concepts JSONB NOT NULL,
                support_count INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMPTZ NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL,
                UNIQUE (user_id, concept)
            )
            """
        )

    def record(self, run_id: str, user_id: str, query: str,
               primary_intent: str, confidence: float) -> None:
        self._conn.execute(
            "INSERT INTO episodes (run_id, user_id, query, primary_intent, confidence, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (run_id) DO NOTHING",
            (run_id, user_id, query, primary_intent, confidence, datetime.now(timezone.utc)),
        )

    def similar_past_queries(self, user_id: str, primary_intent: str, limit: int = 3) -> list[dict]:
        rows = self._conn.execute(
            "SELECT run_id, user_id, query, primary_intent, confidence, created_at FROM episodes "
            "WHERE user_id = %s AND primary_intent = %s ORDER BY created_at DESC LIMIT %s",
            (user_id, primary_intent, limit),
        ).fetchall()
        cols = ["run_id", "user_id", "query", "primary_intent", "confidence", "created_at"]
        return [dict(zip(cols, r)) for r in rows]

    def consolidate(self, user_id: str) -> dict:
        rows = self._conn.execute(
            "SELECT primary_intent, COUNT(*) as n FROM episodes WHERE user_id = %s "
            "GROUP BY primary_intent ORDER BY n DESC", (user_id,),
        ).fetchall()
        total = sum(r[1] for r in rows)
        if not rows or total == 0:
            return {}
        top_intent, top_n = rows[0]
        fact_value = f"{top_intent} ({top_n}/{total} queries)"
        self._conn.execute(
            "INSERT INTO semantic_facts (user_id, fact_key, fact_value, support_count, updated_at) "
            "VALUES (%s, 'dominant_intent', %s, %s, %s) "
            "ON CONFLICT (user_id, fact_key) DO UPDATE SET "
            "fact_value = EXCLUDED.fact_value, support_count = EXCLUDED.support_count, "
            "updated_at = EXCLUDED.updated_at",
            (user_id, fact_value, top_n, datetime.now(timezone.utc)),
        )
        return {"dominant_intent": fact_value}

    def get_semantic_profile(self, user_id: str) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT fact_key, fact_value FROM semantic_facts WHERE user_id = %s", (user_id,),
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def upsert_semantic_memory(self, user_id: str, concept: str, statement: str, domain: str,
                                source_run_id: str, confidence: float,
                                provenance: list[str], related_concepts: list[str]) -> SemanticMemory:
        memory_id = _memory_id(user_id, concept)
        now = datetime.now(timezone.utc)
        existing = self._conn.execute(
            "SELECT * FROM semantic_memories WHERE memory_id = %s", (memory_id,)
        ).fetchone()

        if existing is None:
            mem = SemanticMemory(
                memory_id=memory_id, user_id=user_id, concept=concept, statement=statement,
                domain=domain, source_run_ids=[source_run_id], confidence=confidence,
                provenance=sorted(set(provenance)), related_concepts=sorted(set(related_concepts)),
                support_count=1, created_at=now.isoformat(), updated_at=now.isoformat(),
            )
        else:
            # psycopg's default row factory returns a plain tuple; unpack by known column order
            (_id, _uid, _concept, _statement, _domain, _src_ids, _conf, _prov, _rel, _support, _created, _updated) = existing
            old_support = _support
            merged_confidence = round((_conf * old_support + confidence) / (old_support + 1), 3)
            mem = SemanticMemory(
                memory_id=memory_id, user_id=user_id, concept=concept, statement=statement,
                domain=domain or _domain, source_run_ids=sorted(set(_src_ids) | {source_run_id}),
                confidence=merged_confidence, provenance=sorted(set(_prov) | set(provenance)),
                related_concepts=sorted(set(_rel) | set(related_concepts)),
                support_count=old_support + 1, created_at=_created.isoformat(), updated_at=now.isoformat(),
            )

        self._conn.execute(
            "INSERT INTO semantic_memories (memory_id, user_id, concept, statement, domain, "
            "source_run_ids, confidence, provenance, related_concepts, support_count, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (memory_id) DO UPDATE SET "
            "statement=EXCLUDED.statement, domain=EXCLUDED.domain, source_run_ids=EXCLUDED.source_run_ids, "
            "confidence=EXCLUDED.confidence, provenance=EXCLUDED.provenance, "
            "related_concepts=EXCLUDED.related_concepts, support_count=EXCLUDED.support_count, "
            "updated_at=EXCLUDED.updated_at",
            (mem.memory_id, mem.user_id, mem.concept, mem.statement, mem.domain,
             json.dumps(mem.source_run_ids), mem.confidence, json.dumps(mem.provenance),
             json.dumps(mem.related_concepts), mem.support_count, mem.created_at, mem.updated_at),
        )
        return mem

    def remove_run(self, run_id: str) -> dict:
        """#14: same contract as MemoryStore.remove_run."""
        with self._conn.transaction():  # all-or-nothing
            updated, deleted = self._remove_run_rows(run_id)
        return {"memories_updated": updated, "memories_deleted": deleted}

    def _remove_run_rows(self, run_id: str) -> tuple[int, int]:
        rows = self._conn.execute(
            "SELECT memory_id, source_run_ids FROM semantic_memories WHERE source_run_ids @> %s::jsonb",
            (json.dumps([run_id]),),
        ).fetchall()
        updated = deleted = 0
        for memory_id, src_ids in rows:
            remaining = [r for r in src_ids if r != run_id]
            if remaining:
                self._conn.execute(
                    "UPDATE semantic_memories SET source_run_ids = %s::jsonb, "
                    "support_count = GREATEST(support_count - 1, 1) WHERE memory_id = %s",
                    (json.dumps(remaining), memory_id),
                )
                updated += 1
            else:
                self._conn.execute("DELETE FROM semantic_memories WHERE memory_id = %s", (memory_id,))
                deleted += 1
        self._conn.execute("DELETE FROM episodes WHERE run_id = %s", (run_id,))
        return updated, deleted

    def retrieve_relevant_memories(self, user_id: str, query: str, limit: int = 3) -> list[SemanticMemory]:
        rows = self._conn.execute(
            "SELECT memory_id, user_id, concept, statement, domain, source_run_ids, confidence, "
            "provenance, related_concepts, support_count, created_at, updated_at "
            "FROM semantic_memories WHERE user_id = %s", (user_id,)
        ).fetchall()

        q_tokens = _tokens(query)
        scored = []
        for r in rows:
            overlap = len(q_tokens & _tokens(f"{r[2]} {r[3]}"))
            if overlap > 0:
                scored.append((overlap, r))
        scored.sort(key=lambda x: -x[0])

        return [
            SemanticMemory(
                memory_id=r[0], user_id=r[1], concept=r[2], statement=r[3], domain=r[4] or "",
                source_run_ids=r[5], confidence=r[6], provenance=r[7], related_concepts=r[8],
                support_count=r[9], created_at=r[10].isoformat(), updated_at=r[11].isoformat(),
            )
            for _, r in scored[:limit]
        ]


def get_memory_store():
    backend = os.environ.get("MEMORY_STORE_BACKEND", "sqlite")
    if backend == "sqlite":
        return MemoryStore()
    if backend == "postgres":
        dsn = os.environ.get("POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("MEMORY_STORE_BACKEND=postgres requires POSTGRES_DSN to be set")
        return PostgresMemoryStore(dsn)
    raise NotImplementedError(f"MEMORY_STORE_BACKEND={backend} not implemented")
