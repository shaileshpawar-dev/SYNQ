"""
JobStore — SYNQ Phase 2.

Backs the async research API's run/job lifecycle: a row is inserted the
instant POST /research returns (status=queued), updated in place as the
background pipeline run progresses (running -> current_stage changes as
each LangGraph node completes -> completed/failed), so GET
/research/{run_id}/status is always answerable without touching the
pipeline itself.

Complementary to, not a replacement for, TraceStore: TraceStore is the
detailed node-by-node execution trace of a *completed* run (unchanged
by this phase); JobStore is the run's lifecycle plus its final outputs
(report/evidence/metrics), queryable while the run is still in flight.

Same local-SQLite pattern as memory_store.py/trace_store.py.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.models import JobStatus, ResearchJob

# Canonical node order — used only to estimate progress (index / total),
# not to control execution. A verification retry can revisit run_agents,
# in which case progress is clamped to never move backwards.
_STAGE_ORDER = ["intent", "plan", "run_agents", "fuse", "reason", "verify",
                "bump_loop", "reflect", "memory", "report"]


STALE_JOB_ERROR = "interrupted by server restart"
DEFAULT_STALE_JOB_MINUTES = 30
# Phase 3 (F): a plan-mode run nobody approves expires after this long.
PLAN_APPROVAL_HOURS = 24
PLAN_EXPIRED_ERROR = "plan was not approved within 24 hours"


def stale_job_minutes() -> float:
    import os
    raw = (os.environ.get("STALE_JOB_MINUTES") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_STALE_JOB_MINUTES
        return value if value > 0 else DEFAULT_STALE_JOB_MINUTES
    except ValueError:
        return DEFAULT_STALE_JOB_MINUTES


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def plan_expiry_cutoff() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=PLAN_APPROVAL_HOURS)).isoformat()


class JobStore:
    def __init__(self, db_path: str = "data/jobs.db"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path, timeout=30.0)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    run_id TEXT PRIMARY KEY,
                    query TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    current_stage TEXT,
                    progress REAL NOT NULL DEFAULT 0.0,
                    error TEXT,
                    result_json TEXT
                )
                """
            )
            # Phase 3 (D): the run's progress events, streamed by
            # GET /research/{id}/events. seq orders them within a run.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    type TEXT NOT NULL,
                    data_json TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS job_events_run ON job_events (run_id, seq)")
            conn.commit()

    def create(self, run_id: str, query: str, user_id: str, status: JobStatus = JobStatus.QUEUED,
               result: dict | None = None) -> ResearchJob:
        job = ResearchJob(run_id=run_id, query=query, user_id=user_id, status=status, result=result)
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO jobs (run_id, query, user_id, status, created_at, progress, result_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job.run_id, job.query, job.user_id, job.status.value, job.created_at, job.progress,
                 json.dumps(result) if result is not None else None),
            )
            conn.commit()
        return job

    def approve(self, run_id: str, result: dict) -> bool:
        """Phase 3 (F): awaiting_approval -> queued, atomically (a second
        approval of the same run changes nothing and returns False).
        created_at becomes the approval time: that is when the run enters
        the queue, and the concurrency cap and stale recovery measure from it."""
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, created_at = ?, result_json = ? WHERE run_id = ? AND status = ?",
                (JobStatus.QUEUED.value, _now(), json.dumps(result), run_id, JobStatus.AWAITING_APPROVAL.value),
            )
            conn.commit()
            return cur.rowcount == 1

    def mark_running(self, run_id: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, started_at = ? WHERE run_id = ?",
                (JobStatus.RUNNING.value, _now(), run_id),
            )
            conn.commit()

    def update_stage(self, run_id: str, stage: str) -> None:
        try:
            progress = min((_STAGE_ORDER.index(stage) + 1) / len(_STAGE_ORDER), 1.0)
        except ValueError:
            progress = 0.0
        with closing(self._connect()) as conn:
            # Never let progress move backwards (a verification retry can
            # revisit run_agents/bump_loop after already reaching a later stage).
            row = conn.execute("SELECT progress FROM jobs WHERE run_id = ?", (run_id,)).fetchone()
            current = row[0] if row else 0.0
            conn.execute(
                "UPDATE jobs SET current_stage = ?, progress = ? WHERE run_id = ?",
                (stage, max(progress, current), run_id),
            )
            conn.commit()

    def mark_completed(self, run_id: str, result: dict, error: str | None = None) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, completed_at = ?, progress = 1.0, result_json = ?, error = ? WHERE run_id = ?",
                (JobStatus.COMPLETED.value, _now(), json.dumps(result), error, run_id),
            )
            conn.commit()

    def mark_failed(self, run_id: str, error: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, completed_at = ?, error = ? WHERE run_id = ?",
                (JobStatus.FAILED.value, _now(), error, run_id),
            )
            conn.commit()

    def add_event(self, run_id: str, event_type: str, data: dict) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO job_events (run_id, created_at, type, data_json) VALUES (?, ?, ?, ?)",
                (run_id, _now(), event_type, json.dumps(data)),
            )
            conn.commit()

    def list_events(self, run_id: str, after_seq: int = 0) -> list[dict]:
        """The run's events with seq > after_seq, oldest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT seq, created_at, type, data_json FROM job_events "
                "WHERE run_id = ? AND seq > ? ORDER BY seq",
                (run_id, after_seq),
            ).fetchall()
        return [{"seq": r[0], "at": r[1], "type": r[2], "data": json.loads(r[3])} for r in rows]

    def get(self, run_id: str) -> ResearchJob | None:
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM jobs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            return self._row_to_job(row)

    def delete(self, run_id: str) -> bool:
        """Removes exactly one run by id. Returns whether a row was
        actually deleted, so the API layer can 404 on an unknown id
        rather than silently succeeding."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM jobs WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM job_events WHERE run_id = ?", (run_id,))
            conn.commit()
            return cur.rowcount > 0

    def count_active(self, max_age_minutes: float | None = None) -> int:
        """Number of runs currently queued or running (the concurrency cap).
        With max_age_minutes, rows created longer ago than that are ignored,
        so runs stranded by a crash or redeploy (never marked failed until
        #28's startup recovery exists) can't hold slots forever."""
        sql = "SELECT COUNT(*) FROM jobs WHERE status IN (?, ?)"
        params: list = [JobStatus.QUEUED.value, JobStatus.RUNNING.value]
        if max_age_minutes is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_age_minutes)
            sql += " AND created_at >= ?"
            params.append(cutoff.isoformat())
        with closing(self._connect()) as conn:
            row = conn.execute(sql, params).fetchone()
            return int(row[0]) if row else 0

    def recover_stale(self, older_than_minutes: float) -> int:
        """#28: marks queued/running jobs created more than
        `older_than_minutes` ago as failed — they were interrupted by a
        server restart and nothing will ever finish them. Returns the count."""
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)).isoformat()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, completed_at = ?, error = ? "
                "WHERE status IN (?, ?) AND created_at < ?",
                (JobStatus.FAILED.value, _now(), STALE_JOB_ERROR,
                 JobStatus.QUEUED.value, JobStatus.RUNNING.value, cutoff),
            )
            expired = conn.execute(
                "UPDATE jobs SET status = ?, completed_at = ?, error = ? WHERE status = ? AND created_at < ?",
                (JobStatus.FAILED.value, _now(), PLAN_EXPIRED_ERROR, JobStatus.AWAITING_APPROVAL.value,
                 plan_expiry_cutoff()),
            )
            conn.commit()
            return cur.rowcount + expired.rowcount

    def list_recent(self, limit: int = 20, user_id: str | None = None) -> list[ResearchJob]:
        """Newest first; with user_id, only that caller's runs (#15)."""
        where, params = ("WHERE user_id = ? ", [user_id]) if user_id is not None else ("", [])
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                # rowid breaks created_at ties (Windows' clock resolution is
                # ~15 ms, so consecutive creates often share a timestamp).
                f"SELECT * FROM jobs {where}ORDER BY created_at DESC, rowid DESC LIMIT ?", [*params, limit],
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> ResearchJob:
        d = dict(row)
        d["result"] = json.loads(d.pop("result_json")) if d.get("result_json") else None
        return ResearchJob.model_validate(d)


def get_job_store():
    """JOB_STORE_BACKEND: sqlite (default) | postgres (needs POSTGRES_DSN) — #6."""
    import os
    backend = os.environ.get("JOB_STORE_BACKEND", "sqlite")
    if backend == "sqlite":
        return JobStore()
    if backend == "postgres":
        dsn = os.environ.get("POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("JOB_STORE_BACKEND=postgres requires POSTGRES_DSN to be set")
        from app.adapters.pg_stores import PostgresJobStore
        return PostgresJobStore(dsn)
    raise NotImplementedError(f"JOB_STORE_BACKEND={backend} not supported")
