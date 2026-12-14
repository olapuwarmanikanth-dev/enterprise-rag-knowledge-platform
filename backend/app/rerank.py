"""Optional reranking of the fused candidates.

``none`` (default) keeps the RRF order. ``voyage`` sends the question and the candidate texts to
Voyage AI's reranker. If the reranker fails, the RRF order is used and the run records
``rerank_fallback = true`` so evaluation numbers are never silently mixed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings
from app.retrieval import Passage

log = logging.getLogger("app.rerank")


@dataclass
class RerankOutcome:
    passages: list[Passage]
    provider: str
    fallback: bool
    tokens: int = 0


class Reranker(Protocol):
    provider: str

    def rerank(self, question: str, passages: list[Passage], top_k: int) -> RerankOutcome: ...


class NoReranker:
    provider = "none"

    def rerank(self, question: str, passages: list[Passage], top_k: int) -> RerankOutcome:
        return RerankOutcome(passages=passages[:top_k], provider=self.provider, fallback=False)


class VoyageReranker:
    provider = "voyage"
    max_candidates = 40

    def __init__(self, api_key: str, model: str, client: object | None = None) -> None:
        self.model = model
        if client is None:
            from voyageai.client import Client

            client = Client(api_key=api_key, max_retries=1, timeout=30)
        self._client: object = client

    def rerank(self, question: str, passages: list[Passage], top_k: int) -> RerankOutcome:
        candidates = passages[: self.max_candidates]
        if not candidates:
            return RerankOutcome(passages=[], provider=self.provider, fallback=False)
        try:
            result = self._client.rerank(  # type: ignore[attr-defined]
                question, [p.text for p in candidates], model=self.model, top_k=top_k
            )
            ordered: list[Passage] = []
            for item in result.results:
                p = candidates[int(item.index)]
                p.rerank_score = float(item.relevance_score)
                ordered.append(p)
            tokens = int(getattr(result, "total_tokens", 0) or 0)
        except Exception as exc:  # any provider failure: keep the fused order
            log.warning("rerank failed, using fused order", extra={"error": type(exc).__name__})
            return RerankOutcome(passages=passages[:top_k], provider=self.provider, fallback=True)
        return RerankOutcome(
            passages=ordered, provider=self.provider, fallback=False, tokens=tokens
        )


def get_reranker(provider: str | None = None) -> Reranker:
    s = get_settings()
    provider = provider or s.rerank_provider
    if provider == "voyage":
        if s.voyage_api_key is None:
            log.warning("RERANK_PROVIDER=voyage without VOYAGE_API_KEY; reranking is off")
            return NoReranker()
        return VoyageReranker(s.voyage_api_key.get_secret_value(), s.voyage_rerank_model)
    return NoReranker()
