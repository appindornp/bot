"""
Turns an uploaded business document into a list of text chunks ready to
embed and index (app/knowledge_base.py). One parser per file type, all
converging on the same output shape: `list[str]`.

Chunking strategy differs by content shape on purpose:
- Tabular data (xlsx/csv) chunks one row at a time — "what's the price of
  X" should retrieve exactly the row about X, not a blob of ten products.
- Prose (docx/pdf/txt) chunks by paragraph, packed up to ~_MAX_CHARS so a
  short answer isn't split away from its own question/heading.
"""

import csv
import io

import openpyxl
import pdfplumber
from docx import Document

_MAX_CHARS = 800


def parse_file(filename: str, content: bytes) -> list[str]:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("xlsx", "xlsm"):
        return _parse_xlsx(content)
    if ext == "csv":
        return _parse_csv(content)
    if ext == "docx":
        return _parse_docx(content)
    if ext == "pdf":
        return _parse_pdf(content)
    if ext in ("txt", "md"):
        return _parse_text(content.decode("utf-8", errors="ignore"))
    raise ValueError(f"Unsupported file type: .{ext}. Supported: xlsx, csv, docx, pdf, txt, md.")


def _row_to_chunk(headers: list[str], row: list) -> str | None:
    pairs = [f"{h}: {v}" for h, v in zip(headers, row) if h and v not in (None, "")]
    return " | ".join(pairs) if pairs else None


def _parse_xlsx(content: bytes) -> list[str]:
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    chunks = []
    for sheet in wb.worksheets:
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            continue
        headers = [str(h) if h is not None else "" for h in rows[0]]
        for row in rows[1:]:
            chunk = _row_to_chunk(headers, list(row))
            if chunk:
                chunks.append(chunk)
    return chunks


def _parse_csv(content: bytes) -> list[str]:
    text = content.decode("utf-8", errors="ignore")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        return []
    headers = rows[0]
    chunks = []
    for row in rows[1:]:
        chunk = _row_to_chunk(headers, row)
        if chunk:
            chunks.append(chunk)
    return chunks


def _parse_docx(content: bytes) -> list[str]:
    doc = Document(io.BytesIO(content))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    return _pack_paragraphs(paragraphs)


def _parse_pdf(content: bytes) -> list[str]:
    paragraphs = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            paragraphs.extend(p.strip() for p in text.split("\n\n") if p.strip())
    return _pack_paragraphs(paragraphs)


def _parse_text(text: str) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    return _pack_paragraphs(paragraphs)


def _pack_paragraphs(paragraphs: list[str]) -> list[str]:
    """Greedily combine consecutive paragraphs into ~_MAX_CHARS chunks so
    related sentences stay together, without ever splitting mid-paragraph
    (except a single paragraph that alone exceeds the limit)."""
    chunks = []
    current = ""
    for para in paragraphs:
        if len(para) > _MAX_CHARS:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(para), _MAX_CHARS):
                chunks.append(para[i : i + _MAX_CHARS])
            continue
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) > _MAX_CHARS:
            chunks.append(current)
            current = para
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks
