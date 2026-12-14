"""The bundled knowledge pack is reproducible from its sources and has the expected shape."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "sample_data" / "knowledge_pack"


def _builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "build_knowledge_pack", ROOT / "scripts" / "build_knowledge_pack.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_files_match_committed_bytes(tmp_path: Path) -> None:
    outputs = _builder().build_all(tmp_path)
    for name, data in outputs.items():
        assert (PACK / name).read_bytes() == data, f"{name} is stale: rerun the builder"


def test_security_policy_has_six_text_pages() -> None:
    reader = PdfReader(PACK / "it-security-policy.pdf")
    assert len(reader.pages) == 6
    assert all(len(p.extract_text() or "") > 100 for p in reader.pages)


def test_scanned_memo_has_no_text_layer() -> None:
    reader = PdfReader(PACK / "scanned-memo.pdf")
    assert (reader.pages[0].extract_text() or "").strip() == ""


def test_every_text_document_says_it_is_fictional() -> None:
    for name in ("employee-handbook.md", "product-faq.txt", "vendor-onboarding-notes.md"):
        assert "Fictional company" in (PACK / name).read_text(encoding="utf-8")
