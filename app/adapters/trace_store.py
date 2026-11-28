"""
Trace store — Phase 3 observability layer.

Persists one row per pipeline run with everything the target spec's
observability dashboard needs: node-by-node latency (the "agent graph"
+ latency), which agents ran and their tool-call outcomes, token usage
and cost, and the reasoning/verification trace. Real data captured
during the actual run — nothing here is synthesized after the fact.

Same local-SQLite-now / Postgres-later pattern as memory_store.py.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from app.core.models import PipelineState


def trace_row(state: PipelineState) -> tuple:
    """One trace row, in column order — shared by the SQLite and Postgres
    trace stores so both persist exactly the same data."""
    agent_calls = [
        {"agent": r.agent_name, "task_id": r.task_id, "success": r.success,
         "evidence_count": len(r.evidence), "latency_ms": r.latency_ms, "error": r.error}
        for r in state.agent_results
    ]
    tool_calls = [
        {"tool_name": t.tool_name, "agent": t.agent, "task_id": t.task_id,
         "latency_ms": t.latency_ms, "success": t.success, "error_category": t.error_category}
        for t in state.tool_calls
    ]
    ev = state.eval_scores
    return (
        state.run_id, state.query, state.started_at, state.finished_at,
        json.dumps(state.node_timings_ms), json.dumps(agent_calls),
        json.dumps(tool_calls), len(tool_calls),
        state.verification_loops,
        state.reasoning.model_used if state.reasoning else None,
        state.reasoning_strategy,
        ev.faithfulness if ev else None,
        ev.hallucination_rate if ev else None,
        ev.citation_accuracy if ev else None,
        state.reflection.final_confidence if state.reflection else None,
        ev.cost_usd if ev else None,
        ev.latency_ms if ev else None,
        json.dumps(state.relevance_stats) if state.relevance_stats is not None else None,
        state.verification.verification_method if state.verification else None,
    )


class TraceStore:
    def __init__(self, db_path: str = "data/traces.db"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._init_schema()

    # Columns added to `traces` after its original release, each with the
    # ADD COLUMN clause needed to backfill an existing table that predates
    # it. CREATE TABLE IF NOT EXISTS is a no-op on a table that already
    # exists with an older shape — without this, a pre-existing local
    # data/traces.db (from before Phase 1/2 added these columns) would
    # hit "no such column" on the next INSERT rather than a fresh CREATE.
    _COLUMN_MIGRATIONS = [
        ("tool_calls", "ALTER TABLE traces ADD COLUMN tool_calls TEXT NOT NULL DEFAULT '[]'"),
        ("tool_call_count", "ALTER TABLE traces ADD COLUMN tool_call_count INTEGER NOT NULL DEFAULT 0"),
        ("reasoning_strategy", "ALTER TABLE traces ADD COLUMN reasoning_strategy TEXT"),
        ("relevance", "ALTER TABLE traces ADD COLUMN relevance TEXT"),
        ("verification_method", "ALTER TABLE traces ADD COLUMN verification_method TEXT"),
    ]

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path, timeout=30.0)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS traces (
                    run_id TEXT PRIMARY KEY,
                    query TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    node_timings_ms TEXT NOT NULL,
                    agent_calls TEXT NOT NULL,
                    tool_calls TEXT NOT NULL DEFAULT '[]',
                    tool_call_count INTEGER NOT NULL DEFAULT 0,
                    verification_loops INTEGER NOT NULL,
                    reasoning_model_used TEXT,
                    reasoning_strategy TEXT,
                    faithfulness REAL,
                    hallucination_rate REAL,
                    citation_accuracy REAL,
                    confidence REAL,
                    cost_usd REAL,
                    total_latency_ms INTEGER,
                    relevance TEXT,
                    verification_method TEXT
                )
                """
            )
            existing_columns = {row[1] for row in conn.execute("PRAGMA table_info(traces)")}
            for column_name, alter_sql in self._COLUMN_MIGRATIONS:
                if column_name not in existing_columns:
                    conn.execute(alter_sql)
            conn.commit()

    def record(self, state: PipelineState) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO traces "
                "(run_id, query, started_at, finished_at, node_timings_ms, agent_calls, "
                "tool_calls, tool_call_count, "
                "verification_loops, reasoning_model_used, reasoning_strategy, faithfulness, hallucination_rate, "
                "citation_accuracy, confidence, cost_usd, total_latency_ms, relevance, "
                "verification_method) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                trace_row(state),
            )
            conn.commit()

    def get(self, run_id: str) -> dict | None:
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM traces WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["node_timings_ms"] = json.loads(d["node_timings_ms"])
            d["agent_calls"] = json.loads(d["agent_calls"])
            d["tool_calls"] = json.loads(d["tool_calls"])
            d["relevance"] = json.loads(d["relevance"]) if d.get("relevance") else None
            return d

    def delete(self, run_id: str) -> None:
        """Best-effort removal of one run's trace — a queued/failed run
        may never have had one recorded, so this doesn't report whether
        a row existed (JobStore.delete is the source of truth for that)."""
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM traces WHERE run_id = ?", (run_id,))
            conn.commit()

    def list_recent(self, limit: int = 20) -> list[dict]:
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT run_id, query, started_at, finished_at, verification_loops, "
                "reasoning_model_used, reasoning_strategy, faithfulness, confidence, cost_usd, total_latency_ms, "
                "tool_call_count "
                "FROM traces ORDER BY started_at DESC LIMIT ?", (limit,),
            ).fetchall()
            return [dict(r) for r in rows]


def get_trace_store():
    """TRACE_STORE_BACKEND: sqlite (default) | postgres (needs POSTGRES_DSN) — #6."""
    backend = os.environ.get("TRACE_STORE_BACKEND", "sqlite")
    if backend == "sqlite":
        return TraceStore()
    if backend == "postgres":
        dsn = os.environ.get("POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("TRACE_STORE_BACKEND=postgres requires POSTGRES_DSN to be set")
        from app.adapters.pg_stores import PostgresTraceStore
        return PostgresTraceStore(dsn)
    raise NotImplementedError(f"TRACE_STORE_BACKEND={backend} not supported")
