"""
PythonExecuteTool — SYNQ Phase 1.

Controlled Python execution for numerical calculations, data
transformations, statistics, and benchmark analysis — real, structured
computation, not a hardcoded snippet.

Honest about what this sandbox actually guarantees (same disclosure
pattern as this codebase's other environment-dependent adapters):
  - Isolation: user code runs in a fresh `python -I -S` subprocess, not
    the parent process — an exception, infinite loop, or crash in user
    code can't touch the parent's state.
  - Import allowlist: the submitted code is parsed with `ast` inside the
    child *before* execution; only a fixed set of safe stdlib modules
    (math, statistics, json, re, itertools, collections, decimal,
    fractions, random) may be imported, and nothing is pre-imported into
    the code's globals. Every underscore-prefixed attribute access
    (`__class__`, `__globals__`, and single-underscore module internals
    such as `collections._sys`, which reach `os`) is rejected outright,
    as are `.format`/`.format_map` (format strings can traverse
    attributes) and exec/eval/compile/__import__/open/input/getattr.
  - This is not an OS-level sandbox and must not be exposed to untrusted
    input: the checks above are language-level only, and language-level
    Python sandboxes are known to be bypassable. A Phase 1 review found
    working escapes after the underscore fix (`statistics.sys.modules`,
    `re.enum.sys`, a generator `gi_frame.f_back.f_globals` walk); those
    are now blocked too, but more may exist. So the tool is **not
    registered** in build_default_registry (no agent uses it), and the
    child runs with an empty environment so it can't read API keys.
  - No filesystem access: `open` is not in the restricted builtins.
  - No network access: no network-capable module is on the allowlist,
    so user code cannot import one — but this is enforced by import
    allowlisting, not OS-level network isolation (no container/netns).
    A determined attacker with a Python interpreter and no sandbox
    beyond this would need a genuine sandbox escape to reach the
    network; this tool does not claim to defend against a full VM
    escape, only against accidental or casual misuse.
  - Resource limits: CPU time and address-space limits are applied via
    `resource.setrlimit` when available (POSIX only — not on Windows,
    where the wall-clock subprocess timeout is the only limit enforced).
  - Timeout: enforced by the parent via `subprocess.run(..., timeout=)`,
    which can actually kill a hung child — this is real, not best-effort.
"""

from __future__ import annotations

import os
import subprocess
import sys

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety

_RUNNER_SRC = r'''
import ast, builtins, contextlib, io, json, sys

SAFE_MODULES = {"math", "statistics", "json", "re", "itertools", "collections", "decimal", "fractions", "random"}
FORBIDDEN_NAMES = {"exec", "eval", "compile", "__import__", "open", "input",
                    "globals", "locals", "vars", "getattr", "setattr", "delattr", "breakpoint"}
# .format/.format_map traverse attributes from inside a format string;
# sys/os/modules/builtins are re-exported publicly by allowlisted modules
# (statistics.sys, re.enum.sys, fractions.sys); frame/code/traceback
# attributes walk from a generator back to the runner's own globals.
FORBIDDEN_ATTRS = {"format", "format_map", "sys", "os", "modules", "builtins",
                   "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await",
                   "ag_frame", "ag_code", "f_back", "f_globals", "f_locals", "f_builtins",
                   "f_code", "tb_frame", "tb_next", "co_consts"}
ALLOWED_BUILTINS = ["abs", "min", "max", "sum", "len", "range", "round", "sorted", "reversed",
                     "list", "dict", "set", "tuple", "str", "int", "float", "bool", "complex",
                     "enumerate", "zip", "map", "filter", "print", "any", "all", "pow", "divmod",
                     "True", "False", "None", "Exception", "ValueError", "TypeError",
                     "ZeroDivisionError", "IndexError", "KeyError", "StopIteration"]

try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
except ImportError:
    pass  # not available on Windows; the parent's subprocess timeout is the enforced limit there

def _check(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = node.module if isinstance(node, ast.ImportFrom) else None
            names = [mod] if mod else [a.name for a in node.names]
            for n in names:
                top = (n or "").split(".")[0]
                if top not in SAFE_MODULES:
                    raise ValueError(f"import of '{n}' is not permitted in this sandbox")
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            raise ValueError(f"use of '{node.id}' is not permitted in this sandbox")
        if isinstance(node, ast.Attribute):
            # Any underscore-prefixed attribute, not only dunders: module
            # internals such as collections._sys / random._os reach os.
            if node.attr.startswith("_"):
                raise ValueError(f"access to '{node.attr}' is not permitted in this sandbox")
            if node.attr in FORBIDDEN_ATTRS:
                raise ValueError(f"use of '.{node.attr}' is not permitted in this sandbox")

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    top = name.split(".")[0]
    if top not in SAFE_MODULES:
        raise ImportError(f"import of '{name}' is not permitted in this sandbox")
    return builtins.__import__(name, globals, locals, fromlist, level)

code = sys.stdin.read()
out = {"stdout": "", "result": None, "error": None}
try:
    tree = ast.parse(code, mode="exec")
    _check(tree)
    safe_builtins = {name: getattr(builtins, name) for name in ALLOWED_BUILTINS if hasattr(builtins, name)}
    safe_builtins["__import__"] = _safe_import
    # Modules are deliberately NOT pre-injected: code must import them
    # through _safe_import, so only the allowlist is ever reachable.
    g = {"__builtins__": safe_builtins}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(compile(tree, "<synq_python_tool>", "exec"), g, g)
    out["stdout"] = buf.getvalue()
    res = g.get("result")
    try:
        json.dumps(res)
        out["result"] = res
    except TypeError:
        out["result"] = repr(res)
except Exception as e:
    out["error"] = f"{type(e).__name__}: {e}"
print(json.dumps(out))
'''


def _child_env() -> dict[str, str]:
    return {k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}


class PythonExecuteTool(Tool):
    name = "python_execute"
    description = ("Runs Python for numerical/statistical computation in a sandboxed "
                    "subprocess: stdlib-only (math/statistics/json/re/itertools/collections/"
                    "decimal/fractions/random), no filesystem/network/subprocess access, no "
                    "eval/exec/underscore-attribute access; import modules explicitly. Assign "
                    "to a variable named `result` to return a value; anything printed is also "
                    "captured. This is not an OS-level sandbox and must not be exposed to "
                    "untrusted input.")
    safety = ToolSafety.RESTRICTED
    timeout_s = 8.0

    class Input(BaseModel):
        code: str = Field(..., description="Python source. Assign the answer to `result`.")

    class Output(BaseModel):
        stdout: str
        result: object | None = None

    async def _run(self, tool_input: "PythonExecuteTool.Input") -> "PythonExecuteTool.Output":
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-c", _RUNNER_SRC],
                input=tool_input.code, capture_output=True, text=True,
                timeout=self.timeout_s,
                # Never let the child inherit the parent's environment
                # (provider keys, SYNQ_* API keys). Windows needs SYSTEMROOT
                # for the interpreter to start; nothing else is passed.
                env=_child_env(),
            )
        except subprocess.TimeoutExpired as e:
            raise ToolError(ToolErrorCategory.TIMEOUT,
                             f"python_execute exceeded its {self.timeout_s}s timeout") from e

        if proc.returncode != 0 or not proc.stdout.strip():
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR,
                             f"sandbox subprocess failed (exit {proc.returncode}): {proc.stderr[-500:]}")

        import json as _json
        try:
            payload = _json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception as e:
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, f"could not parse sandbox output: {e}") from e

        if payload.get("error"):
            raise ToolError(ToolErrorCategory.SAFETY_REJECTED
                             if "not permitted" in payload["error"] else ToolErrorCategory.EXECUTION_ERROR,
                             payload["error"])

        return PythonExecuteTool.Output(stdout=payload.get("stdout", ""), result=payload.get("result"))
