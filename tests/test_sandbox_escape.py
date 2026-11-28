"""Review item #21: python_execute sandbox escape.

The runner's AST check only rejected `__`-prefixed attributes and it
pre-injected every allowlisted module into globals, so single-underscore
module internals (`collections._sys`) reached `os` and ran shell commands.
Each escape case below must be rejected as SAFETY_REJECTED; none of these
probes executes a command even if the check were missing — they only
reach the object.
"""

from __future__ import annotations

import asyncio

import pytest

from app.tools.base import ToolError, ToolErrorCategory
from app.tools.python_exec import PythonExecuteTool


def _run(code: str):
    return asyncio.run(PythonExecuteTool().run({"code": code}))


ESCAPES = {
    "collections_sys": "import collections\nresult = str(collections._sys.modules['os'])",
    "collections_sys_preinjected": "result = str(collections._sys.modules['os'])",
    "random_os": "import random\nresult = str(random._os)",
    "json_decoder_dict": "import json\nresult = str(json.decoder.__dict__)",
    "format_traversal": "result = '{0.__class__}'.format(1)",
    "format_map_traversal": "result = '{x.__class__}'.format_map({'x': 1})",
    "format_method_reference": "f = 'x'.format\nresult = 1",
    "import_os": "import os\nresult = os.getcwd()",
    "getattr": "result = getattr(1, 'real')",
    "single_underscore_attr": "import math\nresult = str(math._private)",
    # Found by the Phase 1 self-review after the underscore fix:
    "statistics_sys": "import statistics\nresult = str(statistics.sys.modules['os'])",
    "fractions_sys": "import fractions\nresult = str(fractions.sys.modules['os'])",
    "re_enum_sys": "import re\nresult = str(re.enum.sys.modules['os'])",
    "generator_frame_walk": (
        "def g():\n"
        "    yield gen.gi_frame.f_back.f_back.f_globals['sys']\n"
        "gen = g()\n"
        "result = str(gen.send(None))"
    ),
}


@pytest.mark.parametrize("code", ESCAPES.values(), ids=ESCAPES.keys())
def test_escape_is_rejected(code):
    with pytest.raises(ToolError) as exc_info:
        _run(code)
    assert exc_info.value.category == ToolErrorCategory.SAFETY_REJECTED, exc_info.value


def test_modules_are_not_preinjected_into_globals():
    # Without an explicit import the name must not exist.
    with pytest.raises(ToolError) as exc_info:
        _run("result = math.sqrt(16)")
    assert "NameError" in str(exc_info.value)


@pytest.mark.parametrize("code, expected", [
    ("import math\nresult = math.sqrt(16)", 4.0),
    ("import statistics\nresult = statistics.mean([1, 2, 3, 4])", 2.5),
    ("from fractions import Fraction\nresult = str(Fraction(1, 3) + Fraction(1, 6))", "1/2"),
    ("import collections\nresult = collections.Counter('aab')['a']", 2),
    ("result = sum(x * x for x in range(4))", 14),
    ("result = round(3.14159, 2)", 3.14),
])
def test_normal_numeric_code_still_works(code, expected):
    assert _run(code).result == expected


def test_child_does_not_inherit_parent_environment(monkeypatch):
    """Any escape could read os.environ; the child must not see the
    parent's provider or SYNQ API keys at all."""
    monkeypatch.setenv("SYNQ_SANDBOX_SENTINEL", "parent-secret-value")
    from app.tools import python_exec
    env = python_exec._child_env()
    assert "SYNQ_SANDBOX_SENTINEL" not in env
    assert set(env) <= {"SYSTEMROOT"}
    # And the real child still starts with that minimal environment.
    assert _run("result = 1 + 1").result == 2


def test_python_execute_is_not_registered_by_default(tmp_path):
    from app.tools.registry_default import build_default_registry
    registry = build_default_registry(retriever=None, graph=None, memory_store=None)
    names = {t["name"] for t in registry.list()}
    assert "python_execute" not in names
    assert "calculator" in names


def test_description_does_not_claim_os_level_isolation():
    text = PythonExecuteTool.description.lower()
    assert "not an os-level sandbox" in text
