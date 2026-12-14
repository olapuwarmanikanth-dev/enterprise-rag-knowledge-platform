"""Grounding validator (docs/security.md T4).

Every claim an answerer returns is checked against the passages that were actually retrieved
for this question. A claim is kept only if:

1. it cites at least one passage id from this retrieval (unknown ids are discarded);
2. every number in the claim appears in a cited passage (catches invented limits and prices);
3. at least ``MIN_SUPPORT`` of its content words appear in the cited passages.

Rules 2 and 3 are lexical heuristics: they catch invented facts and citations to unrelated
passages, not subtle misreadings. The evaluation report states this, and faithfulness is also
reviewed by a human on the evaluation page.

For each kept claim and cited passage, the validator picks the passage sentence that best
matches the claim as the citation excerpt, with exact page offsets, so the source viewer can
highlight it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.answering import Draft
from app.answering.extractive import sentences
from app.embeddings import tokens
from app.retrieval import Passage

MIN_SUPPORT = 0.6
MAX_CLAIM_CHARS = 1200
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


@dataclass
class Support:
    passage: Passage
    excerpt: str
    char_start: int  # offsets into the page text
    char_end: int


@dataclass
class ValidClaim:
    text: str
    supports: list[Support]


@dataclass
class Validation:
    claims: list[ValidClaim]
    dropped: list[dict[str, str]] = field(default_factory=list)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def _best_sentence(passage: Passage, claim_terms: set[str]) -> tuple[int, int]:
    best, best_span = -1, (0, len(passage.text))
    for start, end in sentences(passage.text):
        overlap = len(claim_terms & set(tokens(passage.text[start:end])))
        if overlap > best:
            best, best_span = overlap, (start, end)
    return best_span


def validate(draft: Draft, passages: list[Passage]) -> Validation:
    by_marker = {p.marker: p for p in passages}
    out = Validation(claims=[])
    for i, claim in enumerate(draft.claims):
        text = " ".join(claim.text.split())
        if not text:
            out.dropped.append({"claim": str(i), "reason": "empty"})
            continue
        if len(text) > MAX_CLAIM_CHARS:
            out.dropped.append({"claim": str(i), "reason": "too_long"})
            continue
        cited = [by_marker[m] for m in dict.fromkeys(claim.passage_ids) if m in by_marker]
        if not cited:
            out.dropped.append({"claim": str(i), "reason": "no_valid_citation"})
            continue
        evidence = " ".join(p.text for p in cited)
        missing_numbers = _numbers(text) - _numbers(evidence)
        if missing_numbers:
            out.dropped.append({"claim": str(i), "reason": "number_not_in_sources"})
            continue
        terms = set(tokens(text))
        if terms:
            support = len(terms & set(tokens(evidence))) / len(terms)
            if support < MIN_SUPPORT:
                out.dropped.append({"claim": str(i), "reason": "low_lexical_support"})
                continue
        supports = []
        for p in cited:
            start, end = _best_sentence(p, terms)
            supports.append(
                Support(
                    passage=p,
                    excerpt=p.text[start:end],
                    char_start=p.char_start + start,
                    char_end=p.char_start + end,
                )
            )
        out.claims.append(ValidClaim(text=text, supports=supports))
    return out
