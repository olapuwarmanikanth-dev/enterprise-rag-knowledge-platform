"""Answer adapters and the grounding validator.

An answerer receives the question and the retrieved passages (ids ``P1..Pk``) and returns a
``Draft``: a status and a list of claims, each citing passage ids. It has no tools and cannot act
on anything; its output is only data that the grounding validator then checks
(docs/security.md T3/T4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.retrieval import Passage

DraftStatus = Literal["answered", "insufficient_evidence"]


@dataclass
class DraftClaim:
    text: str
    passage_ids: list[str]


@dataclass
class Draft:
    status: DraftStatus
    claims: list[DraftClaim]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    notes: list[str] = field(default_factory=list)


class AnswerError(Exception):
    """The provider failed or returned unusable output; the chat status becomes ``error``."""


class Answerer(Protocol):
    provider: str
    model: str

    def answer(self, question: str, passages: list[Passage]) -> Draft: ...
