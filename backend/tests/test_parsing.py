"""Parser tests: each file type, empty, corrupt, long, mismatched, scanned and zip-bomb files."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from docx import Document as NewDocx
from fpdf import FPDF

from app.parsing import (
    CSV_ROWS_PER_PAGE,
    Limits,
    NeedsOcr,
    ParseError,
    detect_type,
    normalise,
    parse,
)

PACK = Path(__file__).resolve().parents[2] / "sample_data" / "knowledge_pack"


def _pdf(pages: list[str]) -> bytes:
    pdf = FPDF()
    pdf.set_font("Helvetica", size=11)
    for text in pages:
        pdf.add_page()
        if text:
            pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


def _docx(paragraphs: list[tuple[str, str]]) -> bytes:
    doc = NewDocx()
    for style, text in paragraphs:
        if style.startswith("Heading"):
            doc.add_heading(text, level=int(style[-1]))
        else:
            doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- detection


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("notes.exe", b"MZ...", "Unsupported file type"),
        ("noext", b"hello", "Unsupported file type"),
        ("empty.txt", b"", "empty"),
        ("fake.pdf", b"hello", "not a PDF"),
        ("fake.docx", b"%PDF-1.4", "not a Word document"),
        ("bin.txt", b"abc\x00def", "binary data"),
        ("latin1.md", "café".encode("latin-1"), "not valid UTF-8"),
    ],
)
def test_detect_type_rejects_with_clear_reason(name: str, data: bytes, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        detect_type(name, data)


def test_detect_type_is_case_insensitive() -> None:
    assert detect_type("Report.PDF", b"%PDF-1.7 ...") == "pdf"
    assert detect_type("a.Md", b"# hi") == "md"


def test_normalise() -> None:
    assert normalise("  a \t b\r\n\r\n\r\n\r\nc  d  ") == "a b\n\nc d"
    assert normalise("café") == "café"  # NFC


# --------------------------------------------------------------------------- per type


def test_pdf_pages_and_heading() -> None:
    data = _pdf(["Passwords\nUse at least 14 characters.", "MFA\nUse a security key always."])
    doc = parse("pdf", data)
    assert [p.number for p in doc.pages] == [1, 2]
    assert "14 characters" in doc.pages[0].text
    assert doc.pages[1].sections[0].heading == "MFA"


def test_bundled_security_policy_parses_to_six_pages() -> None:
    doc = parse("pdf", (PACK / "it-security-policy.pdf").read_bytes())
    assert len(doc.pages) == 6
    assert "within 1 hour" in doc.pages[3].text


def test_scanned_pdf_needs_ocr() -> None:
    with pytest.raises(NeedsOcr, match="looks scanned"):
        parse("pdf", (PACK / "scanned-memo.pdf").read_bytes())


def test_mostly_blank_pdf_needs_ocr() -> None:
    with pytest.raises(NeedsOcr):
        parse("pdf", _pdf(["Some real text on the first page here.", "", ""]))


def test_corrupt_pdf() -> None:
    with pytest.raises(ParseError, match="damaged"):
        parse("pdf", b"%PDF-1.4\n" + b"\x8f" * 200)


def test_pdf_page_limit() -> None:
    with pytest.raises(ParseError, match="limit is 2"):
        parse("pdf", _pdf(["one page text", "two page text", "three page text"]), Limits(2))


def test_docx_sections_follow_headings() -> None:
    data = _docx(
        [
            ("Heading1", "Policy"),
            ("Normal", "Intro text."),
            ("Heading2", "Receipts"),
            ("Normal", "Receipts are required above EUR 25."),
        ]
    )
    doc = parse("docx", data)
    page = doc.pages[0]
    assert [s.heading for s in page.sections] == ["Policy", "Receipts"]
    receipts = page.sections[1]
    assert page.text[receipts.start : receipts.end].endswith("above EUR 25.")


def test_bundled_docx() -> None:
    doc = parse("docx", (PACK / "travel-and-expenses.docx").read_bytes())
    headings = [s.heading for s in doc.pages[0].sections]
    assert "Per-diem allowance" in headings and "Approval levels" in headings


def test_corrupt_docx() -> None:
    with pytest.raises(ParseError, match="damaged"):
        parse("docx", b"PK\x03\x04" + b"\x00" * 100)


def test_zip_without_document_xml_is_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "x")
    with pytest.raises(ParseError, match="not a Word document"):
        parse("docx", buf.getvalue())


def test_docx_zip_bomb_guards() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "<w/>")
        zf.writestr("big.bin", b"\x00" * 2_000_000)  # compresses to a few KB
    with pytest.raises(ParseError, match="too large when uncompressed"):
        parse("docx", buf.getvalue(), Limits(max_uncompressed_bytes=1_000_000))
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("word/document.xml", "<w/>")
        for i in range(30):
            zf.writestr(f"part{i}.xml", "x")
    with pytest.raises(ParseError, match="too many parts"):
        parse("docx", buf2.getvalue(), Limits(max_zip_entries=10))


def test_markdown_sections_and_code_blocks() -> None:
    md = b"# Title\nintro\n\n## Leave\n26 days.\n```\n# not a heading\n```\n### Carry over\n5 days"
    page = parse("md", md).pages[0]
    assert [s.heading for s in page.sections] == ["Title", "Leave", "Carry over"]
    leave = page.sections[1]
    assert "# not a heading" in page.text[leave.start : leave.end]


def test_text_and_empty_text() -> None:
    assert parse("txt", b"Hello\n\n\n\nworld").pages[0].text == "Hello\n\nworld"
    with pytest.raises(ParseError, match="No text"):
        parse("txt", b"   \n\t  ")


def test_csv_rows_become_labelled_lines_and_pages() -> None:
    rows = "part,price\n" + "\n".join(f"P{i},{i}" for i in range(CSV_ROWS_PER_PAGE + 5))
    doc = parse("csv", rows.encode())
    assert len(doc.pages) == 2
    assert doc.pages[0].text.split("\n")[0] == "part: P0; price: 0"
    assert len(doc.pages[0].sections) == CSV_ROWS_PER_PAGE


def test_csv_needs_header_and_data() -> None:
    with pytest.raises(ParseError, match="header row"):
        parse("csv", b"only,a,header\n")


def test_long_text_document() -> None:
    text = ("Sentence number one is here. " * 4000).encode()  # ~116 KB
    doc = parse("txt", text)
    assert len(doc.pages[0].text) > 100_000


def test_section_offsets_match_text_for_every_bundled_file() -> None:
    for name, ftype in [
        ("employee-handbook.md", "md"),
        ("product-faq.txt", "txt"),
        ("spare-parts-pricelist.csv", "csv"),
        ("travel-and-expenses.docx", "docx"),
        ("it-security-policy.pdf", "pdf"),
    ]:
        for page in parse(ftype, (PACK / name).read_bytes()).pages:
            for s in page.sections:
                assert 0 <= s.start < s.end <= len(page.text), name
                if s.heading:
                    assert page.text[s.start : s.end].startswith(s.heading), name
