"""
Postgres job and trace stores — review item #6.

Same interfaces as the SQLite JobStore / TraceStore, so run history can
live in RDS Postgres and survive redeploys (the SQLite files sit on
ephemeral Fargate storage). Selected with JOB_STORE_BACKEND /
TRACE_STORE_BACKEND = postgres and POSTGRES_DSN. The schema is created
idempotently on first use. Timestamps are stored as ISO-8601 text, exactly
like the SQLite stores, so ordering and the API payloads are identical.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

from app.core.models import JobStatus, PipelineState, ResearchJob

_CONNECTIONS: dict[str, object] = {}
_SCHEMA_READY: set[tuple[str, str]] = set()
_LOCK = threading.Lock()


def _ensure_schema(conn, dsn: str, name: str, statements: list[str]) -> None:
    """Runs the idempotent DDL once per (DSN, store) per process, not on
    every get_job_store()/get_trace_store() call."""
    with _LOCK:
        if (dsn, name) in _SCHEMA_READY:
            return
    for sql in statements:
        conn.execute(sql)
    with _LOCK:
        _SCHEMA_READY.add((dsn, name))


def _connection(dsn: str):
    """One shared autocommit connection per DSN (psycopg connections are
    thread-safe; statements are serialized)."""
    import psycopg
    with _LOCK:
        conn = _CONNECTIONS.get(dsn)
        if conn is None or conn.closed or conn.broken:
            conn = psycopg.connect(dsn, autocommit=True)
            _CONNECTIONS[dsn] = conn
        return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PostgresJobStore:
    def __init__(self, dsn: str):
        self._conn = _connection(dsn)
        _ensure_schema(self._conn, dsn, "jobs", [
            """
            CREATE TABLE IF NOT EXISTS jobs (
                seq BIGSERIAL,
                run_id TEXT PRIMARY KEY,
                query TEXT NOT NULL,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                current_stage TEXT,
                progress DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                error TEXT,
                result_json TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS jobs_user_created ON jobs (user_id, created_at DESC)",
            # Phase 3 (D): progress events streamed by GET /research/{id}/events.
            """
            CREATE TABLE IF NOT EXISTS job_events (
                seq BIGSERIAL PRIMARY KEY,
                run_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                type TEXT NOT NULL,
                data_json TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS job_events_run ON job_events (run_id, seq)",
        ])

    _COLS = ("run_id", "query", "user_id", "status", "created_at", "started_at", "completed_at",
             "current_stage", "progress", "error", "result_json")

    def _row_to_job(self, row) -> ResearchJob:
        d = dict(zip(self._COLS, row))
        d["result"] = json.loads(d.pop("result_json")) if d.get("result_json") else None
        return ResearchJob.model_validate(d)

    def create(self, run_id: str, query: str, user_id: str, status: JobStatus = JobStatus.QUEUED,
               result: dict | None = None) -> ResearchJob:
        job = ResearchJob(run_id=run_id, query=query, user_id=user_id, status=status, result=result)
        self._conn.execute(
            "INSERT INTO jobs (run_id, query, user_id, status, created_at, progress, result_json) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (job.run_id, job.query, job.user_id, job.status.value, job.created_at, job.progress,
             json.dumps(result) if result is not None else None),
        )
        return job

    def approve(self, run_id: str, result: dict) -> bool:
        return self._conn.execute(
            "UPDATE jobs SET status = %s, created_at = %s, result_json = %s WHERE run_id = %s AND status = %s",
            (JobStatus.QUEUED.value, _now(), json.dumps(result), run_id, JobStatus.AWAITING_APPROVAL.value),
        ).rowcount == 1

    def mark_running(self, run_id: str) -> None:
        self._conn.execute("UPDATE jobs SET status = %s, started_at = %s WHERE run_id = %s",
                           (JobStatus.RUNNING.value, _now(), run_id))

    def update_stage(self, run_id: str, stage: str) -> None:
        from app.adapters.job_store import _STAGE_ORDER
        try:
            progress = min((_STAGE_ORDER.index(stage) + 1) / len(_STAGE_ORDER), 1.0)
        except ValueError:
            progress = 0.0
        self._conn.execute(
            "UPDATE jobs SET current_stage = %s, progress = GREATEST(progress, %s) WHERE run_id = %s",
            (stage, progress, run_id),
        )

    def mark_completed(self, run_id: str, result: dict, error: str | None = None) -> None:
        self._conn.execute(
            "UPDATE jobs SET status = %s, completed_at = %s, progress = 1.0, result_json = %s, error = %s "
            "WHERE run_id = %s",
            (JobStatus.COMPLETED.value, _now(), json.dumps(result), error, run_id),
        )

    def mark_failed(self, run_id: str, error: str) -> None:
        self._conn.execute("UPDATE jobs SET status = %s, completed_at = %s, error = %s WHERE run_id = %s",
                           (JobStatus.FAILED.value, _now(), error, run_id))

    def add_event(self, run_id: str, event_type: str, data: dict) -> None:
        self._conn.execute(
            "INSERT INTO job_events (run_id, created_at, type, data_json) VALUES (%s, %s, %s, %s)",
            (run_id, _now(), event_type, json.dumps(data)),
        )

    def list_events(self, run_id: str, after_seq: int = 0) -> list[dict]:
        rows = self._conn.execute(
            "SELECT seq, created_at, type, data_json FROM job_events WHERE run_id = %s AND seq > %s ORDER BY seq",
            (run_id, after_seq),
        ).fetchall()
        return [{"seq": r[0], "at": r[1], "type": r[2], "data": json.loads(r[3])} for r in rows]

    def get(self, run_id: str) -> ResearchJob | None:
        row = self._conn.execute(f"SELECT {', '.join(self._COLS)} FROM jobs WHERE run_id = %s", (run_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def delete(self, run_id: str) -> bool:
        self._conn.execute("DELETE FROM job_events WHERE run_id = %s", (run_id,))
        return self._conn.execute("DELETE FROM jobs WHERE run_id = %s", (run_id,)).rowcount > 0

    def count_active(self, max_age_minutes: float | None = None) -> int:
        sql = "SELECT COUNT(*) FROM jobs WHERE status IN (%s, %s)"
        params: list = [JobStatus.QUEUED.value, JobStatus.RUNNING.value]
        if max_age_minutes is not None:
            sql += " AND created_at >= %s"
            params.append((datetime.now(timezone.utc) - timedelta(minutes=max_age_minutes)).isoformat())
        return int(self._conn.execute(sql, params).fetchone()[0])

    def recover_stale(self, older_than_minutes: float) -> int:
        from app.adapters.job_store import (
            PLAN_EXPIRED_ERROR,
            STALE_JOB_ERROR,
            plan_expiry_cutoff,
        )
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)).isoformat()
        stale = self._conn.execute(
            "UPDATE jobs SET status = %s, completed_at = %s, error = %s "
            "WHERE status IN (%s, %s) AND created_at < %s",
            (JobStatus.FAILED.value, _now(), STALE_JOB_ERROR,
             JobStatus.QUEUED.value, JobStatus.RUNNING.value, cutoff),
        ).rowcount
        expired = self._conn.execute(
            "UPDATE jobs SET status = %s, completed_at = %s, error = %s WHERE status = %s AND created_at < %s",
            (JobStatus.FAILED.value, _now(), PLAN_EXPIRED_ERROR, JobStatus.AWAITING_APPROVAL.value,
             plan_expiry_cutoff()),
        ).rowcount
        return stale + expired

    def list_recent(self, limit: int = 20, user_id: str | None = None) -> list[ResearchJob]:
        where, params = ("WHERE user_id = %s ", [user_id]) if user_id is not None else ("", [])
        rows = self._conn.execute(
            f"SELECT {', '.join(self._COLS)} FROM jobs {where}ORDER BY created_at DESC, seq DESC LIMIT %s",
            [*params, limit],
        ).fetchall()
        return [self._row_to_job(r) for r in rows]


class PostgresTraceStore:
    def __init__(self, dsn: str):
        self._conn = _connection(dsn)
        _ensure_schema(self._conn, dsn, "traces", [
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
                faithfulness DOUBLE PRECISION,
                hallucination_rate DOUBLE PRECISION,
                citation_accuracy DOUBLE PRECISION,
                confidence DOUBLE PRECISION,
                cost_usd DOUBLE PRECISION,
                total_latency_ms INTEGER,
                relevance TEXT,
                verification_method TEXT
            )
            """,
            "ALTER TABLE traces ADD COLUMN IF NOT EXISTS verification_method TEXT",
        ])

    _COLS = ("run_id", "query", "started_at", "finished_at", "node_timings_ms", "agent_calls", "tool_calls",
             "tool_call_count", "verification_loops", "reasoning_model_used", "reasoning_strategy",
             "faithfulness", "hallucination_rate", "citation_accuracy", "confidence", "cost_usd",
             "total_latency_ms", "relevance", "verification_method")

    def record(self, state: PipelineState) -> None:
        from app.adapters.trace_store import trace_row
        row = trace_row(state)
        cols = ", ".join(self._COLS)
        placeholders = ", ".join(["%s"] * len(self._COLS))
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in self._COLS if c != "run_id")
        self._conn.execute(
            f"INSERT INTO traces ({cols}) VALUES ({placeholders}) ON CONFLICT (run_id) DO UPDATE SET {updates}",
            row,
        )

    def get(self, run_id: str) -> dict | None:
        row = self._conn.execute(f"SELECT {', '.join(self._COLS)} FROM traces WHERE run_id = %s",
                                 (run_id,)).fetchone()
        if not row:
            return None
        d = dict(zip(self._COLS, row))
        for key in ("node_timings_ms", "agent_calls", "tool_calls"):
            d[key] = json.loads(d[key])
        d["relevance"] = json.loads(d["relevance"]) if d.get("relevance") else None
        return d

    def delete(self, run_id: str) -> None:
        self._conn.execute("DELETE FROM traces WHERE run_id = %s", (run_id,))

    def list_recent(self, limit: int = 20) -> list[dict]:
        cols = ("run_id", "query", "started_at", "finished_at", "verification_loops", "reasoning_model_used",
                "reasoning_strategy", "faithfulness", "confidence", "cost_usd", "total_latency_ms",
                "tool_call_count")
        rows = self._conn.execute(
            f"SELECT {', '.join(cols)} FROM traces ORDER BY started_at DESC LIMIT %s", (limit,)
        ).fetchall()
        return [dict(zip(cols, r)) for r in rows]
