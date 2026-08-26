"""
CalculatorTool — SYNQ Phase 1.

Replaces the old BenchmarkMathAgent, which didn't actually compute
anything from its input — it always averaged the same two hardcoded
number ranges regardless of what was asked. This evaluates a real
arithmetic expression via Python's `ast` module, walking the parsed
tree and only permitting numeric literals, the basic operators, and a
small allowlisted set of `math` functions — never Python's `eval()`
directly on untrusted input, which would permit arbitrary code
execution via `__import__`/dunder tricks.
"""

from __future__ import annotations

import ast
import math

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety

_ALLOWED_FUNCS = {
    "sqrt": math.sqrt, "log": math.log, "log2": math.log2, "log10": math.log10,
    "exp": math.exp, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "floor": math.floor, "ceil": math.ceil, "abs": abs, "round": round,
    "min": min, "max": max, "mean": lambda *xs: sum(xs) / len(xs),
}
_ALLOWED_CONSTS = {"pi": math.pi, "e": math.e}
_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub)


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ToolError(ToolErrorCategory.SAFETY_REJECTED, f"non-numeric literal: {node.value!r}")
    if isinstance(node, ast.BinOp) and isinstance(node.op, _ALLOWED_BINOPS):
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow):
            return left ** right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.FloorDiv):
            return left // right
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, _ALLOWED_UNARYOPS):
        val = _eval_node(node.operand)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.Name):
        if node.id in _ALLOWED_CONSTS:
            return _ALLOWED_CONSTS[node.id]
        raise ToolError(ToolErrorCategory.SAFETY_REJECTED, f"unknown name: {node.id}")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            raise ToolError(ToolErrorCategory.SAFETY_REJECTED,
                             "only these functions are permitted: " + ", ".join(sorted(_ALLOWED_FUNCS)))
        args = [_eval_node(a) for a in node.args]
        return _ALLOWED_FUNCS[node.func.id](*args)
    raise ToolError(ToolErrorCategory.SAFETY_REJECTED, f"disallowed expression element: {type(node).__name__}")


class CalculatorTool(Tool):
    name = "calculator"
    description = ("Evaluates a real arithmetic expression (numbers, + - * / ** % //, "
                    "and sqrt/log/exp/trig/floor/ceil/min/max/mean) — no code execution, "
                    "no variable assignment, no imports.")
    safety = ToolSafety.SAFE
    timeout_s = 3.0

    class Input(BaseModel):
        expression: str = Field(..., description="e.g. 'sqrt(2*3.5) + log(100, 10)' — see description for allowed functions")

    class Output(BaseModel):
        expression: str
        value: float

    async def _run(self, tool_input: "CalculatorTool.Input") -> "CalculatorTool.Output":
        try:
            tree = ast.parse(tool_input.expression, mode="eval")
        except SyntaxError as e:
            raise ToolError(ToolErrorCategory.VALIDATION_ERROR, f"invalid expression syntax: {e}") from e
        value = _eval_node(tree)
        return CalculatorTool.Output(expression=tool_input.expression, value=float(value))
