"""Shared evaluation metrics."""

import re

from app.document_processing.normalization.text import normalize_for_matching


def _norm(text: str) -> str:
    # Compare content, not layout: fold Arabic variants/digits, drop punctuation spacing noise.
    text = normalize_for_matching(text)
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def levenshtein(a: list | str, b: list | str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    r, h = _norm(reference), _norm(hypothesis)
    return levenshtein(r, h) / max(len(r), 1)


def wer(reference: str, hypothesis: str) -> float:
    r, h = _norm(reference).split(), _norm(hypothesis).split()
    return levenshtein(r, h) / max(len(r), 1)


def recall_at_k(ranks: list[int | None], k: int) -> float:
    return sum(1 for r in ranks if r is not None and r <= k) / max(len(ranks), 1)


def mrr(ranks: list[int | None]) -> float:
    return sum(1 / r for r in ranks if r) / max(len(ranks), 1)
