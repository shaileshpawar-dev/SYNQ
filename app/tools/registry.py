"""
ToolRegistry — SYNQ Phase 1.

The single call site agents use to invoke a tool. Owns registration,
lookup, and execution; every execution produces a ToolCallRecord
(observability trace) regardless of success/failure, appended to a
per-run call log rather than a global one, so a run's trace only ever
shows tool calls that actually happened during that run.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from app.core.models import ToolCallRecord
from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{10,}"),
    re.compile(r"AKIA[0-9A-Z]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{10,}"),
]
_MAX_SUMMARY_CHARS = 240


def _sanitize(value: object) -> str:
    """Best-effort redaction + truncation for trace storage. This is a
    heuristic (pattern-matching common secret shapes), not a guarantee —
    tools should not be handed real secrets as tool_input in the first
    place; API keys are read from the environment by the tools that
    need them (web_search, github), never passed through tool_input."""
    text = str(value)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    if len(text) > _MAX_SUMMARY_CHARS:
        text = text[:_MAX_SUMMARY_CHARS] + f"...({len(text)} chars total)"
    return text


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}
        self.call_log: list[ToolCallRecord] = []

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise ToolError(ToolErrorCategory.UNKNOWN_TOOL, f"no tool registered as '{name}'") from None

    def list(self) -> list[dict]:
        """Metadata for every registered tool — what a planner/agent can
        introspect to decide which tool fits a task."""
        return [
            {
                "name": t.name,
                "description": t.description,
                "safety": t.safety.value,
                "timeout_s": t.timeout_s,
                "input_schema": t.input_schema(),
                "output_schema": t.output_schema(),
            }
            for t in self._tools.values()
        ]

    async def execute(self, name: str, raw_input: dict, *, run_id: str, task_id: str, agent: str) -> dict:
        """Runs a tool by name, always recording a ToolCallRecord (success
        or failure) to self.call_log. Returns the tool's Output as a
        plain dict on success; raises ToolError on failure (callers —
        i.e. agents — decide whether/how to degrade gracefully, same
        pattern BaseAgent.run already uses for whole-agent failures)."""
        started = _now()
        start_perf = time.perf_counter()

        try:
            tool = self.get(name)
        except ToolError as e:
            self._record(run_id, task_id, agent, name, raw_input, started, start_perf,
                          success=False, output=None, error=e)
            raise

        try:
            output = await tool.run(raw_input)
        except ToolError as e:
            self._record(run_id, task_id, agent, name, raw_input, started, start_perf,
                          success=False, output=None, error=e)
            raise
        else:
            self._record(run_id, task_id, agent, name, raw_input, started, start_perf,
                          success=True, output=output, error=None)
            return output.model_dump()

    def _record(self, run_id, task_id, agent, tool_name, raw_input, started_at, start_perf,
                *, success: bool, output, error: ToolError | None) -> None:
        latency_ms = int((time.perf_counter() - start_perf) * 1000)
        self.call_log.append(ToolCallRecord(
            run_id=run_id, task_id=task_id, agent=agent, tool_name=tool_name,
            input_summary=_sanitize(raw_input),
            output_summary=_sanitize(output.model_dump()) if output is not None else "",
            started_at=started_at, finished_at=_now(), latency_ms=latency_ms,
            success=success,
            error_category=error.category.value if error else None,
            error_message=error.message if error else None,
        ))


__all__ = ["ToolRegistry", "ToolSafety", "ToolError", "ToolErrorCategory"]
