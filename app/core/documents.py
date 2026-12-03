"""
Uploaded documents (Phase 3, item C): type detection, text extraction and
chunking. Nothing here touches the disk: an upload is handled in memory
and only its extracted text (as chunks) is stored, never the original file.

  - Type comes from the bytes, not the name: PDF ("%PDF-"), DOCX (a ZIP
    holding word/document.xml) or plain text (UTF-8 with no NUL bytes,
    which covers .txt and .md).
  - Limits: 10 MB per file, 300 PDF pages, encrypted PDFs rejected, DOCX
    archives that expand past 100 MB rejected (zip bombs), and at most
    2,000,000 characters of extracted text (the rest is cut and the
    result says so).
  - Chunking: paragraphs are packed into parent chunks of about 1,200
    characters. At search time app/core/parent_child.py splits each parent
    into sentence-level children, matches on those and returns the parent.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 300
MAX_TEXT_CHARS = 2_000_000
MAX_DOCX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
CHUNK_CHARS = 1200

KINDS = ("pdf", "docx", "text")


class DocumentError(Exception):
    """A rejected upload. `status` is the HTTP status the API returns."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class ExtractedDocument:
    kind: str
    text: str
    pages: int | None
    truncated: bool


def detect_kind(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "word/document.xml" in zf.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
        raise DocumentError(415, "unsupported file type: only .txt, .md, .pdf and .docx are accepted")
    if b"\x00" not in data:
        try:
            data.decode("utf-8")
            return "text"
        except UnicodeDecodeError:
            pass
    raise DocumentError(415, "unsupported file type: only .txt, .md, .pdf and .docx are accepted")


def _extract_pdf(data: bytes) -> tuple[str, int]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentError(422, "encrypted PDFs are not accepted")
        pages = len(reader.pages)
        if pages > MAX_PDF_PAGES:
            raise DocumentError(422, f"PDF has {pages} pages; the limit is {MAX_PDF_PAGES}")
        parts, total = [], 0
        for page in reader.pages:
            text = page.extract_text() or ""
            parts.append(text)
            total += len(text)
            if total > MAX_TEXT_CHARS:
                break
        return "\n\n".join(parts), pages
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as e:
        raise DocumentError(422, f"could not read the PDF: {type(e).__name__}") from e


def _extract_docx(data: bytes) -> str:
    import docx

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if sum(i.file_size for i in zf.infolist()) > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise DocumentError(422, "DOCX expands to more than 100 MB")
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as e:  # python-docx raises several types for malformed files
        raise DocumentError(422, f"could not read the DOCX: {type(e).__name__}") from e
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def extract(data: bytes) -> ExtractedDocument:
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError(413, f"file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    if not data:
        raise DocumentError(422, "the file is empty")
    kind = detect_kind(data)
    pages = None
    if kind == "pdf":
        text, pages = _extract_pdf(data)
    elif kind == "docx":
        text = _extract_docx(data)
    else:
        text = data.decode("utf-8").lstrip("﻿")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    truncated = len(text) > MAX_TEXT_CHARS
    text = text[:MAX_TEXT_CHARS]
    if not text.strip():
        raise DocumentError(422, "no extractable text (a scanned PDF needs OCR first)")
    return ExtractedDocument(kind=kind, text=text, pages=pages, truncated=truncated)


def chunk_text(text: str, max_chars: int = CHUNK_CHARS) -> list[str]:
    """Packs paragraphs into chunks of at most max_chars. A paragraph longer
    than that is split at sentence ends, and a sentence longer than that is
    cut hard."""
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if not para:
            continue
        if len(para) <= max_chars:
            pieces.append(para)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", para):
            while len(sentence) > max_chars:
                pieces.append(sentence[:max_chars])
                sentence = sentence[max_chars:]
            if sentence:
                pieces.append(sentence)
    chunks: list[str] = []
    for piece in pieces:
        if chunks and len(chunks[-1]) + 2 + len(piece) <= max_chars:
            chunks[-1] = f"{chunks[-1]}\n\n{piece}"
        else:
            chunks.append(piece)
    return chunks


def safe_display_name(filename: str | None) -> str:
    """A display label only (never used as a path): the base name, without
    control characters, at most 120 characters."""
    name = re.split(r"[\\/]", filename or "")[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip()
    return name[:120] or "untitled"
