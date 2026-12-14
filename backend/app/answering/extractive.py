"""Extractive answerer (default, offline, free).

Picks up to ``MAX_CLAIMS`` sentences from the retrieved passages that share the most content
words with the question and returns them verbatim as claims, each citing its passage. It never
writes text of its own, so every claim is a quotation; the price is that answers read like
excerpts, not prose. Sentences flagged as instruction-like are never quoted.
"""

from __future__ import annotations

import math
import re

from app.answering import Draft, DraftClaim
from app.answering.injection import looks_like_injection
from app.embeddings import tokens
from app.retrieval import Passage

MAX_CLAIMS = 3
MIN_WORDS = 4
RELATIVE_CUTOFF = 0.6  # keep further sentences scoring at least this share of the best one
# A sentence ends at . ! ? followed by whitespace or the end, or at a line break; "2.5" and
# "QF-210.b" stay whole because their dot is followed by a non-space character.
_SENTENCE = re.compile(r"(?:[^\n.!?]|[.!?](?=\S))+(?:[.!?]+|$)", re.MULTILINE)


def sentences(text: str) -> list[tuple[int, int]]:
    """(start, end) spans of sentences/lines in ``text``, whitespace-trimmed."""
    spans = []
    for m in _SENTENCE.finditer(text):
        start, end = m.start(), m.end()
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start:
            spans.append((start, end))
    return spans


_SUFFIXES = ("ations", "ation", "ings", "ing", "als", "al", "ed", "es", "e")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")


def terms(text: str) -> list[str]:
    """Matching terms: ``tokens`` plus a crude suffix strip ("approval" ~ "approved") and
    thousands separators removed ("2,500" ~ "2500"). Used only for sentence selection."""
    out = []
    for w in tokens(_THOUSANDS.sub("", text)):
        for suf in _SUFFIXES:
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


def identifiers(text: str) -> set[str]:
    """Code-like words (letters and digits, e.g. part numbers "QFR-BAT-R5")."""
    return {w for w in tokens(text) if any(c.isdigit() for c in w) and any(c.isalpha() for c in w)}


def _required_overlap(n_question_terms: int) -> int:
    """Short questions need every term ("capital of France" must not match "capital cities");
    longer ones need at least half of their terms, and never fewer than two."""
    if n_question_terms <= 2:
        return max(n_question_terms, 1)
    return max(2, math.ceil(n_question_terms / 2))


class ExtractiveAnswerer:
    provider = "extractive"
    model = "extractive-v1"

    def answer(self, question: str, passages: list[Passage]) -> Draft:
        q = set(terms(question))
        # A question naming an identifier is only answered by sentences containing it; an
        # unknown part number must not be answered with a different part.
        ids = identifiers(question)
        scored: list[tuple[float, int, int, str, str]] = []
        for rank, p in enumerate(passages):
            for start, end in sentences(p.text):
                sentence = p.text[start:end]
                words = terms(sentence)
                if len(words) < MIN_WORDS or looks_like_injection(sentence):
                    continue
                overlap = len(q & set(words))
                if overlap < _required_overlap(len(q)):
                    continue
                if ids and not ids & identifiers(sentence):
                    continue
                # Coverage of the question dominates; earlier passages win ties.
                score = overlap / max(len(q), 1) - rank * 0.01
                scored.append((score, rank, start, sentence, p.marker))
        if not scored:
            return Draft(
                status="insufficient_evidence",
                claims=[],
                provider=self.provider,
                model=self.model,
                notes=["no sentence in the retrieved passages matches the question"],
            )
        scored.sort(key=lambda s: (-s[0], s[1], s[2]))
        best = scored[0][0]
        claims: list[DraftClaim] = []
        seen: set[str] = set()
        for score, _rank, _start, sentence, marker in scored:
            if len(claims) == MAX_CLAIMS or score < best * RELATIVE_CUTOFF:
                break
            key = " ".join(terms(sentence))
            # Overlapping chunks can hold the same sentence, or a tail of it.
            if any(key in other or other in key for other in seen):
                continue
            seen.add(key)
            claims.append(DraftClaim(text=sentence, passage_ids=[marker]))
        return Draft(status="answered", claims=claims, provider=self.provider, model=self.model)
