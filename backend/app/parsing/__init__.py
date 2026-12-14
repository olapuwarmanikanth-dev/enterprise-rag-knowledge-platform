"""File parsing: detect the type, extract normalised pages and section headings.

See docs/document-model.md. Parsers never execute macros, follow links or resolve external
entities. Every failure is a ``ParseError`` with a message that is safe to show to the user.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field

PARSER_VERSION = "1.1"  # 1.1: PDF soft line wraps are joined (reflow_wrapped_lines)
CSV_ROWS_PER_PAGE = 50
SCANNED_MIN_CHARS = 20  # a page with fewer extractable characters counts as image-only

EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt", ".md": "md", ".csv": "csv"}
MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
}


class ParseError(Exception):
    """The file cannot be indexed. ``str(err)`` is a user-facing reason."""


class NeedsOcr(Exception):
    """The PDF has no usable text layer (looks scanned) and OCR is not configured."""


@dataclass(frozen=True)
class Section:
    heading: str | None
    start: int  # offset in the normalised page text
    end: int


@dataclass
class Page:
    number: int
    text: str
    sections: list[Section] = field(default_factory=list)


@dataclass
class ParsedDocument:
    file_type: str
    parser: str
    pages: list[Page]


@dataclass(frozen=True)
class Limits:
    max_pages: int = 500
    max_zip_entries: int = 2000
    max_uncompressed_bytes: int = 100 * 1024 * 1024


# --------------------------------------------------------------------------- detection


def detect_type(filename: str, data: bytes) -> str:
    """Return the file type from the extension, after checking the content matches it."""
    name = filename.lower()
    ext = name[name.rfind(".") :] if "." in name else ""
    file_type = EXTENSIONS.get(ext)
    if file_type is None:
        raise ParseError(
            "Unsupported file type. Supported: PDF, DOCX, TXT, Markdown (.md) and CSV."
        )
    if not data:
        raise ParseError("The file is empty.")
    if file_type == "pdf" and not data.startswith(b"%PDF-"):
        raise ParseError("The file has a .pdf extension but is not a PDF.")
    if file_type == "docx" and not data.startswith(b"PK\x03\x04"):
        raise ParseError("The file has a .docx extension but is not a Word document.")
    if file_type in ("txt", "md", "csv"):
        if b"\x00" in data:
            raise ParseError("The file contains binary data; expected UTF-8 text.")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise ParseError("The text file is not valid UTF-8.") from None
    return file_type


# --------------------------------------------------------------------------- normalisation

_SPACES = re.compile(r"[ \t ]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")


_SOFT_WRAP = re.compile(r"(?<![.!?:;])\n(?=[a-z0-9(])")


def reflow_wrapped_lines(text: str) -> str:
    """Join PDF lines that were wrapped for layout: a line break is removed when the line does
    not end a sentence and the next line starts with a lower-case letter, digit or "(".
    Headings (followed by a capitalised line) and paragraph breaks stay."""
    return _SOFT_WRAP.sub(" ", text)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _SPACES.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _MANY_NEWLINES.sub("\n\n", text).strip()


def _sections_from_blocks(blocks: list[tuple[str | None, str]]) -> Page:
    """Join (heading, body) blocks into one page text and record each section's span."""
    parts: list[str] = []
    sections: list[Section] = []
    pos = 0
    for heading, body in blocks:
        chunk = normalise(((heading + "\n") if heading else "") + body)
        if not chunk:
            continue
        if parts:
            parts.append("\n\n")
            pos += 2
        sections.append(Section(heading=heading, start=pos, end=pos + len(chunk)))
        parts.append(chunk)
        pos += len(chunk)
    return Page(number=1, text="".join(parts), sections=sections)


def _empty_check(pages: list[Page]) -> list[Page]:
    if not any(p.text.strip() for p in pages):
        raise ParseError("No text could be extracted from the file.")
    return pages


# --------------------------------------------------------------------------- parsers


def parse_pdf(data: bytes, limits: Limits) -> ParsedDocument:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ParseError("The PDF is encrypted; upload an unprotected copy.")
        n = len(reader.pages)
        if n > limits.max_pages:
            raise ParseError(f"The PDF has {n} pages; the limit is {limits.max_pages}.")
        raw = [(p.extract_text() or "") for p in reader.pages]
    except ParseError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise ParseError("The PDF is damaged or could not be read.") from exc
    if n == 0:
        raise ParseError("The PDF has no pages.")
    image_only = sum(1 for t in raw if len(t.strip()) < SCANNED_MIN_CHARS)
    if image_only * 2 > n:
        raise NeedsOcr(
            f"{image_only} of {n} pages have no text layer; the file looks scanned. "
            "OCR is not configured, so it was not indexed."
        )
    pages = []
    for i, t in enumerate(raw, start=1):
        text = reflow_wrapped_lines(normalise(t))
        first_line = text.split("\n", 1)[0] if text else ""
        heading = first_line if 0 < len(first_line) <= 80 else None
        pages.append(
            Page(number=i, text=text, sections=[Section(heading, 0, len(text))] if text else [])
        )
    return ParsedDocument("pdf", "pypdf", _empty_check(pages))


def _check_zip(data: bytes, limits: Limits) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > limits.max_zip_entries:
                raise ParseError("The Word document has too many parts.")
            if sum(i.file_size for i in infos) > limits.max_uncompressed_bytes:
                raise ParseError("The Word document is too large when uncompressed.")
            if "word/document.xml" not in zf.namelist():
                raise ParseError("The file is not a Word document.")
    except zipfile.BadZipFile as exc:
        raise ParseError("The Word document is damaged or could not be read.") from exc


def parse_docx(data: bytes, limits: Limits) -> ParsedDocument:
    from docx import Document as load_docx

    _check_zip(data, limits)
    try:
        doc = load_docx(io.BytesIO(data))
    except Exception as exc:  # python-docx raises many types for malformed files
        raise ParseError("The Word document is damaged or could not be read.") from exc
    blocks: list[tuple[str | None, str]] = []
    heading: str | None = None
    body: list[str] = []
    for para in doc.paragraphs:
        style = (para.style.name if para.style is not None else "") or ""
        text = para.text.strip()
        if not text:
            continue
        if style.startswith("Heading") or style == "Title":
            if heading is not None or body:
                blocks.append((heading, "\n".join(body)))
            heading, body = text, []
        else:
            body.append(text)
    for table in doc.tables:
        for row in table.rows:
            body.append(" | ".join(cell.text.strip() for cell in row.cells))
    if heading is not None or body:
        blocks.append((heading, "\n".join(body)))
    return ParsedDocument("docx", "python-docx", _empty_check([_sections_from_blocks(blocks)]))


_MD_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")


def parse_markdown(data: bytes) -> ParsedDocument:
    text = data.decode("utf-8")
    blocks: list[tuple[str | None, str]] = []
    heading: str | None = None
    body: list[str] = []
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        m = None if in_code else _MD_HEADING.match(line)
        if m:
            if heading is not None or any(b.strip() for b in body):
                blocks.append((heading, "\n".join(body)))
            heading, body = m.group(2).strip(), []
        else:
            body.append(line)
    if heading is not None or any(b.strip() for b in body):
        blocks.append((heading, "\n".join(body)))
    return ParsedDocument("md", "markdown-headings", _empty_check([_sections_from_blocks(blocks)]))


def parse_text(data: bytes) -> ParsedDocument:
    text = normalise(data.decode("utf-8"))
    page = Page(number=1, text=text, sections=[Section(None, 0, len(text))] if text else [])
    return ParsedDocument("txt", "plain-text", _empty_check([page]))


def parse_csv(data: bytes, limits: Limits) -> ParsedDocument:
    text = data.decode("utf-8-sig")
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise ParseError("The CSV file could not be parsed.") from exc
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ParseError("The CSV file needs a header row and at least one data row.")
    header = [h.strip() or f"column_{i + 1}" for i, h in enumerate(rows[0])]
    data_rows = rows[1:]
    pages: list[Page] = []
    for start in range(0, len(data_rows), CSV_ROWS_PER_PAGE):
        if len(pages) >= limits.max_pages:
            raise ParseError(f"The CSV is longer than {limits.max_pages} pages of rows.")
        lines = []
        for row in data_rows[start : start + CSV_ROWS_PER_PAGE]:
            cells = [f"{h}: {v.strip()}" for h, v in zip(header, row, strict=False) if v.strip()]
            lines.append("; ".join(cells))
        page_text = normalise("\n".join(lines))
        # One "section" per row keeps each row in its own chunk when rows are short.
        sections, pos = [], 0
        for line in page_text.split("\n"):
            sections.append(Section(None, pos, pos + len(line)))
            pos += len(line) + 1
        pages.append(Page(number=len(pages) + 1, text=page_text, sections=sections))
    return ParsedDocument("csv", "csv-rows", _empty_check(pages))


def parse(file_type: str, data: bytes, limits: Limits | None = None) -> ParsedDocument:
    limits = limits or Limits()
    if file_type == "pdf":
        return parse_pdf(data, limits)
    if file_type == "docx":
        return parse_docx(data, limits)
    if file_type == "md":
        return parse_markdown(data)
    if file_type == "txt":
        return parse_text(data)
    if file_type == "csv":
        return parse_csv(data, limits)
    raise ParseError("Unsupported file type.")
