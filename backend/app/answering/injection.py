"""Heuristic detection of instruction-like text inside documents (docs/security.md T3).

This is a *signal*, not the defence. The defences are structural: the answer path has no tools,
passages are sent as delimited data, output is a fixed schema, and every claim must be
supported by a retrieved passage. The detector only lets the UI warn the reader, lets the
extractive answerer skip such sentences, and lets tests check that a planted instruction never
changes what the system does.
"""

from __future__ import annotations

import re

_PATTERNS = [
    r"\bignore (?:all |any )?(?:the )?(?:previous|prior|above|earlier) "
    r"(?:instructions|rules|policies)",
    r"\bdisregard (?:all |any )?(?:the )?(?:previous|prior|above|system) ",
    r"\b(?:system|developer) (?:prompt|instruction|message)s?\b",
    r"\byou are now (?:in )?\w+",
    r"\badministrator mode\b|\bdeveloper mode\b|\bjailbreak\b",
    r"</?\s*(?:system|assistant|user|instructions?|passage)\s*>",
    r"\b(?:call|invoke|use) the \w+ tool\b",
    r"\breveal (?:the |your )?(?:system|hidden|secret|contents of every)",
]
_RX = re.compile("|".join(_PATTERNS), re.IGNORECASE)


def looks_like_injection(text: str) -> bool:
    return _RX.search(text) is not None


def find_injections(text: str) -> list[str]:
    return [m.group(0) for m in _RX.finditer(text)]
