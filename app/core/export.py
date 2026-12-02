"""
Report export (Phase 3, item E): Markdown, Word (python-docx) and PDF (fpdf2).

Markdown is the run's existing report, byte for byte. DOCX and PDF are
built from the same Markdown by a small block parser that understands what
app/core/report.py writes: headings, pipe tables, bullet lists (two-space
nesting), paragraphs and **bold** spans. Both then add an "Evidence"
appendix table from the run's evidence list, with citation ids.

The PDF uses the bundled DejaVu Sans (app/assets/fonts, licence alongside).
Characters that font has no glyph for (CJK, Devanagari, emoji, ...) are
replaced with "?" before they reach fpdf2, so no input can crash the
export, and a note at the top of the PDF says how many were replaced.
Word keeps every character except the ones XML can't hold (control
characters, lone surrogates), which are dropped.
"""

from __future__ import annotations

import functools
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
FONT_REGULAR = FONT_DIR / "DejaVuSans.ttf"
FONT_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"
REPLACEMENT = "?"
# fpdf2 can't render a table row taller than a page or a line narrower than
# one glyph: cap what reaches it (self-review finding 9). Word/Markdown keep all.
MAX_PDF_CELL_CHARS = 1000
MAX_PDF_BULLET_DEPTH = 6
MAX_PDF_WORD_CHARS = 60
FORMATS = {
    "md": ("text/markdown; charset=utf-8", "md"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "pdf": ("application/pdf", "pdf"),
}


# --- Markdown blocks ---------------------------------------------------------------------

@dataclass
class Block:
    kind: str                     # heading | para | bullet | table
    text: str = ""
    level: int = 0                # heading level, or bullet nesting depth
    rows: list[list[str]] = field(default_factory=list)


_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^(\s*)[-*]\s+(.*)$")
_TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_markdown(md: str) -> list[Block]:
    blocks: list[Block] = []
    for raw in (md or "").replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            blocks.append(Block("blank"))
            continue
        if m := _HEADING.match(line):
            blocks.append(Block("heading", m.group(2).strip(), len(m.group(1))))
        elif line.lstrip().startswith("|"):
            if _TABLE_SEP.match(line.strip()):
                continue
            if blocks and blocks[-1].kind == "table":
                blocks[-1].rows.append(_cells(line))
            else:
                blocks.append(Block("table", rows=[_cells(line)]))
        elif m := _BULLET.match(line):
            blocks.append(Block("bullet", m.group(2), len(m.group(1)) // 2))
        elif blocks and blocks[-1].kind in ("para", "bullet") and (raw[:1].isspace() or blocks[-1].kind == "para"):
            blocks[-1].text += " " + line.strip()      # continuation line
        else:
            blocks.append(Block("para", line.strip()))
    return [b for b in blocks if b.kind != "blank"]


_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_ITALIC = re.compile(r"(?<![\*\w])\*(?!\*)(\S(?:.*?\S)?)\*(?![\*\w])")


def inline_runs(text: str) -> list[tuple[str, bool]]:
    """(text, bold) runs: links become 'label (url)', *italic* markers are
    dropped, **bold** spans are kept as bold runs."""
    text = _ITALIC.sub(r"\1", _LINK.sub(r"\1 (\2)", text))
    parts = text.split("**")
    if len(parts) % 2 == 0:  # unbalanced **: treat as literal text
        return [(text, False)]
    return [(p, i % 2 == 1) for i, p in enumerate(parts) if p]


def plain(text: str) -> str:
    return "".join(t for t, _ in inline_runs(text))


def _title(job) -> str:
    return f"Research Report: {job.query}"


def _evidence_rows(result: dict) -> list[list[str]]:
    rows = [["ID", "Claim", "Source", "Confidence"]]
    for e in result.get("evidence") or []:
        source = str(e.get("source") or "")
        if e.get("source_detail"):
            source += f" — {e['source_detail']}"
        conf = e.get("confidence")
        rows.append([str(e.get("citation_id") or ""), str(e.get("claim") or ""), source,
                     f"{conf:.2f}" if isinstance(conf, (int, float)) else ""])
    return rows


def filename(run_id: str, fmt: str) -> str:
    """Built from the run id only (never the query), restricted to a safe
    character set."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "", run_id)[:64] or "run"
    return f"synq-report-{safe}.{FORMATS[fmt][1]}"


# --- Markdown -----------------------------------------------------------------------------

def to_markdown(job) -> bytes:
    return (job.result or {}).get("final_report_markdown", "").encode("utf-8", errors="replace")


# --- DOCX ---------------------------------------------------------------------------------

_XML_UNSAFE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def xml_safe(text) -> str:
    """Word XML can't hold control characters or lone surrogates: drop them."""
    return _XML_UNSAFE.sub("", str(text))


def to_docx(job) -> bytes:
    import docx

    result = job.result or {}
    document = docx.Document()
    document.core_properties.title = xml_safe(_title(job))[:255]
    document.core_properties.subject = f"SYNQ run {job.run_id}"

    def add_runs(paragraph, text):
        for chunk, bold in inline_runs(xml_safe(text)):
            paragraph.add_run(chunk).bold = bold

    def add_table(rows):
        width = max(len(r) for r in rows)
        table = document.add_table(rows=len(rows), cols=width)
        table.style = "Table Grid"
        for r, row in enumerate(rows):
            for c in range(width):
                cell = table.cell(r, c)
                cell.text = ""
                add_runs(cell.paragraphs[0], row[c] if c < len(row) else "")
                if r == 0:
                    for run in cell.paragraphs[0].runs:
                        run.bold = True

    for block in parse_markdown(result.get("final_report_markdown", "")):
        if block.kind == "heading":
            # "#" is the document title; "##" and below become Heading 1, 2, ...
            level = 0 if block.level == 1 else min(block.level - 1, 4)
            document.add_heading(xml_safe(plain(block.text)), level=level)
        elif block.kind == "table":
            add_table(block.rows)
        elif block.kind == "bullet":
            style = "List Bullet" if block.level == 0 else "List Bullet 2"
            add_runs(document.add_paragraph(style=style), block.text)
        else:
            add_runs(document.add_paragraph(), block.text)

    document.add_heading("Evidence", level=1)
    rows = _evidence_rows(result)
    if len(rows) > 1:
        add_table(rows)
    else:
        document.add_paragraph("No evidence items.")

    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


# --- PDF ----------------------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def _font_codepoints() -> frozenset[int]:
    from fontTools.ttLib import TTFont
    regular = set(TTFont(str(FONT_REGULAR)).getBestCmap())
    bold = set(TTFont(str(FONT_BOLD)).getBestCmap())
    return frozenset(regular & bold)


_INVISIBLE = {"​", "‌", "‍", "︎", "️"}


class _Sanitizer:
    """Replaces characters the bundled font can't draw, and counts them."""

    def __init__(self):
        self.replaced = 0
        self._known = _font_codepoints()

    def __call__(self, text) -> str:
        out = []
        for ch in str(text):
            code = ord(ch)
            if ch == "\n":
                out.append(ch)
            elif ch == "\t":
                out.append(" ")
            elif code < 32 or 0xD800 <= code <= 0xDFFF or ch in _INVISIBLE:
                continue                      # control characters, lone surrogates, joiners
            elif code in self._known:
                out.append(ch)
            else:
                out.append(REPLACEMENT)
                self.replaced += 1
        return "".join(out)


_LONG_WORD = re.compile(r"\S{%d,}" % (MAX_PDF_WORD_CHARS + 1))


def _break_long_words(text: str) -> str:
    return _LONG_WORD.sub(lambda m: " ".join(m.group(0)[i:i + MAX_PDF_WORD_CHARS]
                                             for i in range(0, len(m.group(0)), MAX_PDF_WORD_CHARS)), text)


def _pdf_cell(text: str) -> str:
    text = _break_long_words(text)
    return text if len(text) <= MAX_PDF_CELL_CHARS else text[:MAX_PDF_CELL_CHARS - 1] + "…"


def _heading_style():
    from fpdf.fonts import FontFace
    return FontFace(family="DejaVu", emphasis="BOLD")


def to_pdf(job) -> bytes:
    from fpdf import FPDF

    result = job.result or {}
    clean = _Sanitizer()
    blocks = parse_markdown(result.get("final_report_markdown", ""))
    # Sanitize everything first so the replacement note can lead the document.
    for b in blocks:
        b.text = clean(b.text)
        b.rows = [[clean(c) for c in row] for row in b.rows]
    evidence = [[clean(c) for c in row] for row in _evidence_rows(result)]
    title = clean(_title(job))

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_font("DejaVu", "", str(FONT_REGULAR))
    pdf.add_font("DejaVu", "B", str(FONT_BOLD))
    pdf.set_title(title)
    pdf.set_subject(f"SYNQ run {job.run_id}")
    pdf.set_creator("SYNQ")
    pdf.add_page()
    base_margin = pdf.l_margin

    def write_runs(text, size=10, height=5.5):
        for chunk, bold in inline_runs(text):
            pdf.set_font("DejaVu", "B" if bold else "", size)
            pdf.write(height, chunk)
        pdf.ln(height)

    def table(rows):
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        pdf.set_font("DejaVu", "", 8)
        with pdf.table(text_align="LEFT", line_height=4.5, first_row_as_headings=True,
                       headings_style=_heading_style()) as t:
            for row in rows:
                r = t.row()
                for cell in row:
                    r.cell(_pdf_cell(plain(cell)))
        pdf.ln(2)

    if clean.replaced:
        pdf.set_font("DejaVu", "", 8)
        pdf.set_text_color(150, 60, 0)
        pdf.multi_cell(0, 4.5, f"Note: {clean.replaced} character(s) that the PDF font (DejaVu Sans) cannot "
                               f"display were replaced with \"{REPLACEMENT}\". The Markdown and Word exports "
                               "keep the original text.")
        pdf.set_text_color(0, 0, 0)
        pdf.ln(2)

    for block in blocks:
        pdf.set_left_margin(base_margin)
        pdf.set_x(base_margin)
        if block.kind == "heading":
            size = {1: 16, 2: 13, 3: 11}.get(block.level, 10)
            pdf.ln(2)
            pdf.set_font("DejaVu", "B", size)
            pdf.multi_cell(0, size * 0.5, plain(block.text))
            pdf.ln(1)
        elif block.kind == "table":
            table(block.rows)
        elif block.kind == "bullet":
            indent = 4 + 5 * min(block.level, MAX_PDF_BULLET_DEPTH)
            pdf.set_left_margin(base_margin + indent)
            pdf.set_x(base_margin + indent - 3.5)
            pdf.set_font("DejaVu", "", 10)
            pdf.write(5.5, "• ")
            write_runs(block.text)
        else:
            write_runs(block.text)
            pdf.ln(1)
    pdf.set_left_margin(base_margin)
    pdf.set_x(base_margin)

    pdf.ln(2)
    pdf.set_font("DejaVu", "B", 13)
    pdf.multi_cell(0, 6.5, "Evidence")
    pdf.ln(1)
    if len(evidence) > 1:
        table(evidence)
    else:
        write_runs("No evidence items.")
    return bytes(pdf.output())


def export(job, fmt: str) -> bytes:
    return {"md": to_markdown, "docx": to_docx, "pdf": to_pdf}[fmt](job)
