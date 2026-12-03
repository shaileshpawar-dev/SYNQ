"""Phase 4 A7: app/assets/fonts/LICENSE-DejaVu.txt carries the DejaVu
licence verbatim. Compared with the copy matplotlib 3.10.9 installs
(mpl-data/fonts/ttf/LICENSE_DEJAVU). Our short preface sits above a
separator line; everything after it must be the upstream text exactly."""

from __future__ import annotations

import hashlib
from pathlib import Path

LICENCE = Path(__file__).resolve().parent.parent / "app" / "assets" / "fonts" / "LICENSE-DejaVu.txt"
SEPARATOR = "-" * 72 + "\n"
# SHA-256 of matplotlib 3.10.9's LICENSE_DEJAVU with line endings normalised to LF.
UPSTREAM_SHA256 = "d75938dec098f06f0ac3c00853065d94f020be1c3c62ef1dc2975ba15b4d9b0e"


def _upstream_part() -> str:
    text = LICENCE.read_bytes().decode("utf-8").replace("\r\n", "\n")
    assert SEPARATOR in text, "the preface must be separated from the upstream text"
    return text.split(SEPARATOR, 1)[1]


def test_licence_text_is_the_upstream_text_verbatim():
    body = _upstream_part()
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() == UPSTREAM_SHA256
    assert body.rstrip().endswith("$Id: LICENSE 2133 2007-11-28 02:46:28Z lechimp $")

