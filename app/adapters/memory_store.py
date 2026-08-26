"""
Memory store adapter — four-tier memory (Phase 2 upgrade).

  - Working memory   : the live PipelineState threaded through a single
                        LangGraph run (app/core/models.py). Scoped to one
                        request; not persisted here by design.
  - Episodic memory   : one row per past run (`episodes` table) — "what
                        happened", same scope as the original prototype.
  - Semantic memory    : consolidated facts derived FROM the episodic log
                        (`semantic_facts` table) — "what's generally true
                        about this user" (e.g. their most common query
                        intent, recurring entities). Computed by
                        `consolidate()`, not stored redundantly per-episode.
  - Long-term memory   : the semantic_facts table IS the long-term store
                        here — it's what `similar_past_queries` /
                        `get_semantic_profile` read from, and it persists
                        indefinitely across runs (only bounded by explicit
                        deletion), unlike the per-run working memory.

Local dev: SQLite file, same schema shape a Postgres table would use.
Production (Phase 4): swap for a Postgres-backed implementation of the
same interface — call sites in graph.py don't change.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class MemoryStore:
    def __init__(self, db_path: str = "data/memory.db"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(sqlite3.connect(self._db_path)) as conn:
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
            conn.commit()

    def record(self, run_id: str, user_id: str, query: str,
               primary_intent: str, confidence: float) -> None:
        with closing(sqlite3.connect(self._db_path)) as conn:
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
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM episodes WHERE user_id = ? AND primary_intent = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (user_id, primary_intent, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def consolidate(self, user_id: str) -> dict:
        """
        Episodic -> Semantic consolidation. Real (if simple) aggregation
        over this user's episode history: the dominant query intent and
        how consistently they favor it. Runs cheaply (no LLM call) so it
        can execute after every episode without adding latency; an
        LLM-summarized version ("what does this user care about") is a
        drop-in upgrade to this function's body later.
        """
        with closing(sqlite3.connect(self._db_path)) as conn:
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
        """Long-term memory read path — consolidated facts, not raw episodes."""
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT fact_key, fact_value FROM semantic_facts WHERE user_id = ?", (user_id,),
            ).fetchall()
            return {r["fact_key"]: r["fact_value"] for r in rows}


class PostgresMemoryStore:
    """
    Real Postgres backend for the same episodic/semantic interface as
    MemoryStore, execution-verified in this sandbox against an embedded
    Postgres 16 (via `pgserver`) — see tests/test_phase4.py. Same method
    signatures as MemoryStore so graph.py doesn't change when swapping.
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
