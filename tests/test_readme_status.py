"""Phase 4 A7: the README "Project status" checklist covers review items
#1-#30, each marked done, partial or needs-human, with evidence."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_project_status_lists_every_review_item_with_a_status_and_evidence():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme[readme.index("## Project status"):]
    section = section[:section.index("\n## ", 5)]
    rows = re.findall(r"^\| (\d+) \| [^|]+ \| (\w[\w-]*) \| ([^|]+) \|$", section, re.M)
    assert [int(n) for n, _, _ in rows] == list(range(1, 31))
    assert {status for _, status, _ in rows} <= {"done", "partial", "needs-human"}
    assert all(evidence.strip() for _, _, evidence in rows)
    # Every test file named as evidence exists (globs like test_relevance*.py too).
    for path in re.findall(r"`(tests/[\w*]+\.py)", section):
        assert list(ROOT.glob(path)), path
