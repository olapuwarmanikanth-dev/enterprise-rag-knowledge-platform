"""Build the binary files of the fictional knowledge pack from text sources.

Usage (from the repository root, with the backend venv):
    backend/.venv/Scripts/python scripts/build_knowledge_pack.py      (Windows)
    backend/.venv/bin/python scripts/build_knowledge_pack.py          (Linux/macOS)

Outputs in sample_data/knowledge_pack/:
    it-security-policy.pdf   6 pages with a text layer, from source/it-security-policy.txt
    travel-and-expenses.docx headings + paragraphs, from source/travel-and-expenses.md
    scanned-memo.pdf         one page that is only an image (no text layer): the platform
                             must report it as needing OCR, not index it

The output is byte-for-byte reproducible: fixed PDF dates and IDs, and a DOCX zip rewritten
with fixed timestamps. tests/test_knowledge_pack.py checks this.
"""

from __future__ import annotations

import io
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from docx import Document
from fpdf import FPDF
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "sample_data" / "knowledge_pack"
SOURCE = PACK / "source"
FIXED_DATE = datetime(2026, 1, 1, tzinfo=UTC)
PAGE_BREAK = "=== PAGE ==="


def _pdf() -> FPDF:
    pdf = FPDF(format="A4")
    pdf.set_creation_date(FIXED_DATE)
    pdf.set_creator("build_knowledge_pack.py")
    pdf.set_producer("fpdf2")
    pdf.set_auto_page_break(auto=True, margin=20)
    return pdf


def _pdf_bytes(pdf: FPDF) -> bytes:
    data = bytes(pdf.output())
    return data


def build_security_policy() -> bytes:
    text = (SOURCE / "it-security-policy.txt").read_text(encoding="utf-8")
    pdf = _pdf()
    pdf.set_title("Quillmoor Field Robotics - IT Security Policy")
    for page in text.split(PAGE_BREAK):
        lines = [line.strip() for line in page.strip().splitlines() if line.strip()]
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 15)
        pdf.multi_cell(0, 9, lines[0])
        pdf.ln(3)
        pdf.set_font("Helvetica", size=11)
        for line in lines[1:]:
            if len(line) < 40 and not line.endswith("."):  # a sub-heading
                pdf.set_font("Helvetica", "B", 13)
                pdf.multi_cell(0, 8, line)
                pdf.set_font("Helvetica", size=11)
            else:
                pdf.multi_cell(0, 6, line)
            pdf.ln(2)
    return _pdf_bytes(pdf)


def build_scanned_memo() -> bytes:
    """A page that is only a picture of text, as a scanner would produce."""
    img = Image.new("L", (1240, 1754), color=255)
    draw = ImageDraw.Draw(img)
    y = 120
    for line in (
        "MEMO - Warehouse reorganisation (scanned)",
        "",
        "From 1 March the spare-parts warehouse moves to Hall C.",
        "Collection hours are 08:00 to 16:00 on working days.",
        "This page has no text layer on purpose.",
    ):
        draw.text((100, y), line, fill=0)
        y += 40
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    buf.seek(0)
    pdf = _pdf()
    pdf.set_title("Scanned memo (image only)")
    pdf.add_page()
    pdf.image(buf, x=0, y=0, w=210, h=297)
    return _pdf_bytes(pdf)


def build_travel_docx() -> bytes:
    src = (SOURCE / "travel-and-expenses.md").read_text(encoding="utf-8")
    doc = Document()
    props = doc.core_properties
    props.title = "Travel and Expenses Policy"
    props.author = "Quillmoor Field Robotics (fictional)"
    props.created = props.modified = FIXED_DATE.replace(tzinfo=None)
    props.last_modified_by = ""
    props.revision = 1
    for block in src.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("## "):
            doc.add_heading(block[3:], level=2)
        elif block.startswith("# "):
            doc.add_heading(block[2:], level=1)
        else:
            doc.add_paragraph(" ".join(block.splitlines()))
    raw = io.BytesIO()
    doc.save(raw)
    return _normalise_zip(raw.getvalue())


def _normalise_zip(data: bytes) -> bytes:
    """Rewrite a zip with sorted entries, a fixed timestamp and a fixed creator system, so the
    bytes do not depend on the OS that builds the file."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        names = src.namelist()
        # [Content_Types].xml must stay first for Word; keep the rest sorted.
        ordered = [n for n in names if n == "[Content_Types].xml"] + sorted(
            n for n in names if n != "[Content_Types].xml"
        )
        for name in ordered:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix; the default depends on the OS building the file
            info.external_attr = 0o644 << 16
            dst.writestr(info, src.read(name))
    return out.getvalue()


def build_all(out_dir: Path = PACK) -> dict[str, bytes]:
    outputs = {
        "it-security-policy.pdf": build_security_policy(),
        "travel-and-expenses.docx": build_travel_docx(),
        "scanned-memo.pdf": build_scanned_memo(),
    }
    for name, data in outputs.items():
        (out_dir / name).write_bytes(data)
    return outputs


def main() -> int:
    for name, data in build_all().items():
        print(f"wrote {name} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
