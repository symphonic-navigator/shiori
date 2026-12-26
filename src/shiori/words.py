"""Search by words: BM25 over the `embed` texts. Needs no provider."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

K1, B = 1.5, 0.75
_WORD = re.compile(r"\w+")


def tokens(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFC", text).casefold())


def bm25(question: str, texts: list[str]) -> list[float]:
    """A score for each text, 0 where no word matches."""
    counts = [Counter(tokens(t)) for t in texts]
    lengths = [c.total() for c in counts]
    average = sum(lengths) / len(lengths) if lengths else 1
    scores = [0.0] * len(texts)
    for word in dict.fromkeys(tokens(question)):
        holders = [i for i, c in enumerate(counts) if word in c]
        rarity = math.log(1 + (len(texts) - len(holders) + 0.5) / (len(holders) + 0.5))
        for i in holders:
            n = counts[i][word]
            scores[i] += rarity * n * (K1 + 1) / (n + K1 * (1 - B + B * lengths[i] / average))
    return scores
