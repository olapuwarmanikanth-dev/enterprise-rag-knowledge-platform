"""Chunker and hash-embedder properties."""

from __future__ import annotations

import math
import random

import pytest

from app.chunking import chunk_pages
from app.core.config import EMBEDDING_DIM
from app.embeddings import HashEmbedder, tokens
from app.parsing import Page, Section, parse


def _page(text: str, sections: list[Section] | None = None, number: int = 1) -> Page:
    return Page(number=number, text=text, sections=sections or [Section(None, 0, len(text))])


def test_offsets_are_exact_and_within_size() -> None:
    rng = random.Random(7)  # noqa: S311 - test data, not crypto
    words = ["alpha", "beta", "gamma", "delta", "robot", "battery", "warranty"]
    text = " ".join(rng.choice(words) + ("." if rng.random() < 0.1 else "") for _ in range(3000))
    chunks = chunk_pages([_page(text)], size=400, overlap=60)
    assert len(chunks) > 10
    for c in chunks:
        assert text[c.char_start : c.char_end] == c.text
        assert len(c.text) <= 400
        assert not c.text[0].isspace() and not c.text[-1].isspace()
    # Consecutive chunks overlap (or touch) and together cover the text.
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert b.char_start <= a.char_end
        assert b.char_start > a.char_start
    assert chunks[0].char_start == 0 and chunks[-1].char_end == len(text)


def test_zero_overlap_does_not_overlap() -> None:
    text = "word " * 500
    chunks = chunk_pages([_page(text.strip())], size=200, overlap=0)
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert b.char_start >= a.char_end


def test_prefers_sentence_boundaries() -> None:
    text = ("This is a sentence of moderate length. " * 40).strip()
    chunks = chunk_pages([_page(text)], size=300, overlap=0)
    assert all(c.text.endswith(".") for c in chunks[:-1])


def test_never_crosses_sections_or_pages() -> None:
    text = "Heading A\nbody a " * 3 + "\n\nHeading B\nbody b"
    split = text.index("\n\nHeading B")
    sections = [Section("Heading A", 0, split), Section("Heading B", split + 2, len(text))]
    chunks = chunk_pages(
        [_page(text, sections), _page("second page", number=2)], size=500, overlap=50
    )
    assert [(c.page_number, c.section) for c in chunks] == [
        (1, "Heading A"),
        (1, "Heading B"),
        (2, None),
    ]


def test_ordinals_are_sequential_and_deterministic() -> None:
    from pathlib import Path

    pack = Path(__file__).resolve().parents[2] / "sample_data" / "knowledge_pack"
    doc = parse("md", (pack / "employee-handbook.md").read_bytes())
    a = chunk_pages(doc.pages, 800, 120)
    b = chunk_pages(doc.pages, 800, 120)
    assert a == b
    assert [c.ordinal for c in a] == list(range(len(a)))


def test_invalid_overlap() -> None:
    with pytest.raises(ValueError):
        chunk_pages([_page("x")], size=100, overlap=100)


def test_hash_embedding_is_unit_length_and_deterministic() -> None:
    e = HashEmbedder()
    v1 = e.embed(["Annual leave is 26 days"], "document")[0]
    v2 = e.embed(["Annual leave is 26 days"], "query")[0]
    assert v1 == v2
    assert len(v1) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(x * x for x in v1)), 1.0, rel_tol=1e-9)


def test_hash_embedding_similarity_follows_word_overlap() -> None:
    e = HashEmbedder()

    def cos(a: str, b: str) -> float:
        va, vb = e.embed_one(a), e.embed_one(b)
        return sum(x * y for x, y in zip(va, vb, strict=True))

    q = "how many days of annual leave"
    assert cos(q, "Employees receive 26 days of paid annual leave") > cos(
        q, "The Harvester H9 battery lasts 5 hours"
    )


def test_empty_text_still_embeds() -> None:
    v = HashEmbedder().embed_one("the and of")
    assert math.isclose(sum(x * x for x in v), 1.0)


def test_tokens_strip_stopwords_and_plurals() -> None:
    assert tokens("The batteries of robots") == ["battery", "robot"]
