"""Chunker ``sections-v1`` (docs/document-model.md, "Chunking").

Windows of ``size`` characters inside one section of one page, cut at a sentence end or
whitespace in the last 20 % of the window, overlapping by ``overlap`` characters. A chunk never
crosses a page or section boundary, so each chunk has exactly one page and one heading, and its
offsets point into the stored page text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.parsing import Page

CHUNKER_VERSION = "sections-v1"
_SENTENCE_END = re.compile(r"[.!?:;]\s")


@dataclass(frozen=True)
class ChunkSpan:
    ordinal: int
    page_number: int
    section: str | None
    char_start: int
    char_end: int
    text: str

    @property
    def token_estimate(self) -> int:
        return max(1, len(self.text) // 4)


def _cut_point(text: str, start: int, end: int, size: int) -> int:
    """Best end for a window [start, end): sentence end, else whitespace, in the last 20 %."""
    if end >= len(text):
        return len(text)
    floor = start + int(size * 0.8)
    best = -1
    for m in _SENTENCE_END.finditer(text, floor, end):
        best = m.start() + 1
    if best > floor:
        return best
    ws = text.rfind(" ", floor, end)
    if ws == -1:
        ws = text.rfind("\n", floor, end)
    return ws if ws > floor else end


def _windows(text: str, start: int, end: int, size: int, overlap: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = start
    while pos < end:
        cut = _cut_point(text[:end], pos, min(pos + size, end), size)
        spans.append((pos, cut))
        if cut >= end:
            break
        nxt = max(cut - overlap, pos + 1)
        # Start the overlap at a word boundary so chunks do not begin mid-word.
        space = text.find(" ", nxt, cut)
        pos = space + 1 if space != -1 else nxt
    return spans


def chunk_pages(pages: list[Page], size: int, overlap: int) -> list[ChunkSpan]:
    if not 0 <= overlap < size:
        raise ValueError("overlap must be >= 0 and smaller than size")
    out: list[ChunkSpan] = []
    for page in pages:
        for section in page.sections:
            for s, e in _windows(page.text, section.start, section.end, size, overlap):
                # Trim whitespace while keeping offsets exact.
                while s < e and page.text[s].isspace():
                    s += 1
                while e > s and page.text[e - 1].isspace():
                    e -= 1
                if e <= s:
                    continue
                out.append(
                    ChunkSpan(
                        ordinal=len(out),
                        page_number=page.number,
                        section=section.heading,
                        char_start=s,
                        char_end=e,
                        text=page.text[s:e],
                    )
                )
    return out
