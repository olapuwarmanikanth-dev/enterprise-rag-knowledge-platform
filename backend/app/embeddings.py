"""Embedding adapters. Every embedder returns unit-length vectors of ``EMBEDDING_DIM`` floats.

* ``hash`` (default): deterministic feature hashing of word unigrams and bigrams. Needs no
  network or key and gives identical vectors on every machine, so tests, CI and the offline demo
  use it. It is lexical, not semantic: "laptop" and "notebook" do not match.
* ``voyage`` (optional): Voyage AI embeddings with ``output_dimension=512``. Documents and
  queries use different ``input_type`` values, as the provider recommends.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Literal, Protocol

from app.core.config import EMBEDDING_DIM, get_settings

InputType = Literal["document", "query"]

_WORD = re.compile(r"[a-z0-9]+(?:[.'-][a-z0-9]+)*")
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "me",
        "must",
        "my",
        "not",
        "of",
        "on",
        "or",
        "our",
        "should",
        "so",
        "than",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "this",
        "those",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "within",
        "without",
        "you",
        "your",
    ]
)


class EmbeddingError(Exception):
    """The provider failed; the caller records the job as failed with this message."""


class Embedder(Protocol):
    provider: str
    model: str

    def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]: ...


def tokens(text: str) -> list[str]:
    """Lower-case word tokens without stop words, with a light plural/verb suffix strip."""
    out = []
    for w in _WORD.findall(text.lower()):
        if w in STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def _bucket(feature: str) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    n = int.from_bytes(digest, "big")
    return n % EMBEDDING_DIM, 1.0 if (n >> 63) & 1 else -1.0


class HashEmbedder:
    provider = "hash"
    model = f"hash-v1-{EMBEDDING_DIM}"

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * EMBEDDING_DIM
        toks = tokens(text)
        counts: dict[str, float] = {}
        for t in toks:
            counts[t] = counts.get(t, 0.0) + 1.0
        for a, b in zip(toks, toks[1:], strict=False):
            key = f"{a} {b}"
            counts[key] = counts.get(key, 0.0) + 0.5
        for feature, count in counts.items():
            idx, sign = _bucket(feature)
            vec[idx] += sign * (1.0 + math.log(count))  # sublinear term frequency
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            # An empty or stop-word-only text still needs a valid unit vector.
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


class VoyageEmbedder:
    provider = "voyage"
    batch_size = 64

    def __init__(self, api_key: str, model: str) -> None:
        from voyageai.client import Client

        self.model = model
        self._client = Client(api_key=api_key, max_retries=2, timeout=60)

    def embed(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            try:
                result = self._client.embed(
                    batch,
                    model=self.model,
                    input_type=input_type,
                    output_dimension=EMBEDDING_DIM,
                )
            except Exception as exc:  # the SDK raises several error types
                raise EmbeddingError(f"embedding provider error: {type(exc).__name__}") from exc
            vectors = [list(map(float, v)) for v in result.embeddings]
            if any(len(v) != EMBEDDING_DIM for v in vectors):
                raise EmbeddingError("embedding provider returned an unexpected dimension")
            out.extend(vectors)
        return out


def get_embedder(provider: str | None = None, model: str | None = None) -> Embedder:
    """The embedder for an index configuration (or the configured default)."""
    s = get_settings()
    provider = provider or s.embedding_provider
    if provider == "hash":
        return HashEmbedder()
    if provider == "voyage":
        if s.voyage_api_key is None:
            raise EmbeddingError("EMBEDDING_PROVIDER=voyage needs VOYAGE_API_KEY")
        return VoyageEmbedder(
            s.voyage_api_key.get_secret_value(), model or s.voyage_embedding_model
        )
    raise EmbeddingError(f"unknown embedding provider {provider!r}")
