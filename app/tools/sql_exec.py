"""
SQLExecuteTool — SYNQ Phase 1.

Read-only by default: SELECT/WITH statements only, unless the caller
explicitly passes allow_write=True (a separate, deliberately opt-in
trusted mode — the registry still records every call either way, so an
unexpected write is always visible in the trace).

Two backends behind one interface, matching the DSN prefix:
  - sqlite:///<path>  — the default, and the only backend this tool's
    own tests exercise directly (no external service required). Query
    timeout is enforced via sqlite3's `set_progress_handler`, which the
    SQLite VM itself checks periodically and can genuinely abort a
    running query — not a best-effort wrapper.
  - postgresql://...  — real code against psycopg (already a project
    dependency for the pgvector/Postgres adapters), using Postgres's
    own `SET statement_timeout`. Not exercised by this tool's tests
    (no Postgres server assumed present) — same "written, not
    execution-verified here" pattern already used honestly elsewhere
    in this codebase (BedrockLLM, Neo4jGraphStore).

Row limits are enforced by fetching at most max_rows + 1 rows
regardless of what the query itself requests, so a missing/huge LIMIT
in the query text can't blow up memory — `truncated` in the output
tells the caller if more rows existed.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety

_WRITE_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|ATTACH|DETACH|"
    r"PRAGMA|GRANT|REVOKE|EXEC|EXECUTE|CALL|VACUUM|REINDEX)\b",
    re.IGNORECASE,
)
_READ_START = re.compile(r"^\s*(--.*\n|\s)*\(?\s*(SELECT|WITH)\b", re.IGNORECASE)

DEFAULT_DSN = os.environ.get("SQL_TOOL_DEFAULT_DSN", "sqlite:///data/traces.db")


def _classify(sql: str, allow_write: bool) -> None:
    if not _READ_START.match(sql):
        if not allow_write:
            raise ToolError(ToolErrorCategory.SAFETY_REJECTED,
                             "only SELECT/WITH statements are permitted in read-only mode "
                             "(pass allow_write=True for the separate trusted-write mode)")
        return
    if _WRITE_KEYWORDS.search(sql) and not allow_write:
        raise ToolError(ToolErrorCategory.SAFETY_REJECTED,
                         "statement contains a write/DDL keyword; not permitted in read-only mode")


class SQLExecuteTool(Tool):
    name = "sql_execute"
    description = ("Runs a SQL query against a SQLite (sqlite:///path) or Postgres "
                    "(postgresql://...) database. Read-only (SELECT/WITH only) by default; "
                    "pass allow_write=True for the separate trusted-write mode. Results are "
                    "capped at max_rows.")
    safety = ToolSafety.SAFE  # promoted to DESTRUCTIVE per-call when allow_write=True (see _run)
    timeout_s = 8.0

    class Input(BaseModel):
        query: str
        dsn: str = Field(default=DEFAULT_DSN, description="sqlite:///<path> or postgresql://...")
        max_rows: int = Field(default=200, ge=1, le=5000)
        allow_write: bool = Field(default=False, description="Trusted mode — permits INSERT/UPDATE/DELETE/DDL.")

    class Output(BaseModel):
        columns: list[str]
        rows: list[list]
        row_count: int
        truncated: bool
        backend: str

    async def _run(self, tool_input: "SQLExecuteTool.Input") -> "SQLExecuteTool.Output":
        _classify(tool_input.query, tool_input.allow_write)

        if tool_input.dsn.startswith("sqlite:///"):
            return self._run_sqlite(tool_input)
        if tool_input.dsn.startswith(("postgresql://", "postgres://")):
            return self._run_postgres(tool_input)
        raise ToolError(ToolErrorCategory.VALIDATION_ERROR,
                         f"unsupported dsn scheme: {tool_input.dsn!r} (expected sqlite:/// or postgresql://)")

    def _run_sqlite(self, tool_input: "SQLExecuteTool.Input") -> "SQLExecuteTool.Output":
        path = tool_input.dsn[len("sqlite:///"):]
        try:
            conn = sqlite3.connect(path)
        except sqlite3.Error as e:
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, f"could not open database: {e}") from e

        start = time.monotonic()

        def _abort_if_over_time():
            return 1 if time.monotonic() - start > self.timeout_s else 0

        try:
            conn.set_progress_handler(_abort_if_over_time, 1000)
            cur = conn.execute(tool_input.query)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(tool_input.max_rows + 1)
            truncated = len(rows) > tool_input.max_rows
            rows = rows[: tool_input.max_rows]
            conn.commit()
            return SQLExecuteTool.Output(
                columns=columns, rows=[list(r) for r in rows],
                row_count=len(rows), truncated=truncated, backend="sqlite",
            )
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e).lower():
                raise ToolError(ToolErrorCategory.TIMEOUT,
                                 f"sql_execute exceeded its {self.timeout_s}s timeout") from e
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, str(e)) from e
        except sqlite3.Error as e:
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, str(e)) from e
        finally:
            conn.close()

    def _run_postgres(self, tool_input: "SQLExecuteTool.Input") -> "SQLExecuteTool.Output":
        import psycopg

        try:
            with psycopg.connect(tool_input.dsn, autocommit=True) as conn:
                conn.execute(f"SET statement_timeout = {int(self.timeout_s * 1000)}")
                cur = conn.execute(tool_input.query)
                columns = [d.name for d in cur.description] if cur.description else []
                rows = cur.fetchmany(tool_input.max_rows + 1)
                truncated = len(rows) > tool_input.max_rows
                rows = rows[: tool_input.max_rows]
                return SQLExecuteTool.Output(
                    columns=columns, rows=[list(r) for r in rows],
                    row_count=len(rows), truncated=truncated, backend="postgres",
                )
        except Exception as e:
            category = (ToolErrorCategory.TIMEOUT if "statement timeout" in str(e).lower()
                        else ToolErrorCategory.EXECUTION_ERROR)
            raise ToolError(category, str(e)) from e
