"""
Tool abstraction — SYNQ Phase 1.

Every capability an agent invokes (search, retrieval, computation) is a
Tool: a typed unit with a pydantic Input/Output model (real, inspectable
JSON schemas via .model_json_schema(), not a loose dict contract), an
explicit safety classification, and a timeout. Tools don't know about
agents or the pipeline; agents call them through the ToolRegistry
(registry.py), never by importing tool internals directly.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from enum import Enum
from typing import ClassVar, Generic, TypeVar

from pydantic import BaseModel

from app.core.models import ToolCallRecord

__all__ = ["ToolSafety", "ToolErrorCategory", "ToolError", "Tool", "ToolCallRecord"]


class ToolSafety(str, Enum):
    """Permission/safety classification, checked by the registry before
    execution — not just documentation."""
    SAFE = "safe"              # read-only, no external side effects (search, calculator)
    NETWORK = "network"        # makes an outbound network call (web/arXiv/GitHub search)
    RESTRICTED = "restricted"  # runs arbitrary-ish user input under a sandbox (python_execute)
    DESTRUCTIVE = "destructive"  # capable of mutating external state (sql_execute in write mode)


class ToolErrorCategory(str, Enum):
    VALIDATION_ERROR = "validation_error"      # bad input, caught before execution
    TIMEOUT = "timeout"
    SAFETY_REJECTED = "safety_rejected"        # e.g. disallowed import, destructive SQL without allow_write
    EXECUTION_ERROR = "execution_error"        # the tool ran and raised
    UNKNOWN_TOOL = "unknown_tool"               # registry couldn't find the tool


class ToolError(Exception):
    def __init__(self, category: ToolErrorCategory, message: str):
        self.category = category
        self.message = message
        super().__init__(message)


TIn = TypeVar("TIn", bound=BaseModel)
TOut = TypeVar("TOut", bound=BaseModel)


class Tool(ABC, Generic[TIn, TOut]):
    """
    Subclasses set `name`, `description`, `safety`, `timeout_s`, and the
    `Input`/`Output` pydantic model classes, then implement `_run`. The
    registry (not the tool itself) enforces the timeout and turns
    exceptions into a structured ToolError — tool authors just write the
    happy path plus whatever domain-specific errors they want to raise.
    """

    name: ClassVar[str]
    description: ClassVar[str]
    safety: ClassVar[ToolSafety] = ToolSafety.SAFE
    timeout_s: ClassVar[float] = 10.0

    Input: ClassVar[type[BaseModel]]
    Output: ClassVar[type[BaseModel]]

    @abstractmethod
    async def _run(self, tool_input: TIn) -> TOut:
        """Do the actual work. Raise ToolError for domain-specific
        failures (e.g. disallowed SQL statement) or let other exceptions
        propagate — the registry wraps them as EXECUTION_ERROR."""
        ...

    def input_schema(self) -> dict:
        return self.Input.model_json_schema()

    def output_schema(self) -> dict:
        return self.Output.model_json_schema()

    async def run(self, raw_input: dict) -> TOut:
        """Validate raw_input against Input, enforce timeout, return the
        typed Output or raise ToolError. Called by the registry, not
        directly by agents — see registry.py:ToolRegistry.execute."""
        try:
            validated = self.Input.model_validate(raw_input)
        except Exception as e:
            raise ToolError(ToolErrorCategory.VALIDATION_ERROR, str(e)) from e

        try:
            return await asyncio.wait_for(self._run(validated), timeout=self.timeout_s)
        except asyncio.TimeoutError as e:
            raise ToolError(ToolErrorCategory.TIMEOUT,
                             f"{self.name} exceeded its {self.timeout_s}s timeout") from e
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, f"{type(e).__name__}: {e}") from e
