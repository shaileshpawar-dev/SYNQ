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


def test_description_does_not_claim_os_level_isolation():
    text = PythonExecuteTool.description.lower()
    assert "not an os-level sandbox" in text
