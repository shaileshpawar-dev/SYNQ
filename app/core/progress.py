"""
Live progress events (Phase 3, item D).

The pipeline doesn't know about jobs or HTTP. A caller that wants
progress events registers a sink for a run id (run_pipeline does this
when it is given `on_event`), and the graph emits:

  stage_started  {"stage"}                      before each node runs
  stage_finished {"stage", "duration_ms"}       after each node returns
  agent_finished {"agent", "task_id", "success", "evidence_count"}

The API's sink appends them to the job store, and GET
/research/{id}/events streams them from there.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

EventSink = Callable[[str, dict], None]

_SINKS: dict[str, EventSink] = {}
_LOCK = threading.Lock()


def register(run_id: str, sink: EventSink) -> None:
    with _LOCK:
        _SINKS[run_id] = sink


def unregister(run_id: str) -> None:
    with _LOCK:
        _SINKS.pop(run_id, None)


def emit(run_id: str, event_type: str, **data) -> None:
    """Never raises: a broken progress sink must not fail the run."""
    with _LOCK:
        sink = _SINKS.get(run_id)
    if sink is None:
        return
    try:
        sink(event_type, data)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("progress sink failed for %s/%s", run_id, event_type, exc_info=True)
