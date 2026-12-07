"""Cross-lingual alignment of a source document and its translation (spec §4.7).

Each source unit is matched to zero, one or two target units (and two source units to one
target), in order, by dynamic programming over a score built from:

- embedding similarity (BGE-M3 places Arabic and English in one space), when available;
- shared numbers (digits, Arabic-Indic digits, number words in either language);
- matching clause numbers ("البند 4.1" ↔ "Clause 4.1");
- relative position in the document, and a plausible length ratio.

Unmatched source units are omissions; unmatched target units are additions.
"""

import math
from collections import Counter
from dataclasses import dataclass

from app.ai.comparison.segmentation import Unit
from app.ai.translation.facts import Facts, jaccard

SKIP = -0.05  # score for leaving a unit unmatched
MIN_PAIR = 0.35  # a pair scoring below this is never preferred to omission + addition
WEAK = 0.55  # aligned, but not confidently


@dataclass
class TRow:
    src: list[int]
    tgt: list[int]
    score: float
    kind: str  # pair | omission | addition


def _cos(a: list[float] | None, b: list[float] | None) -> float | None:
    if not a or not b:
        return None
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else None


def _merge_vec(vs: list[list[float] | None]) -> list[float] | None:
    vs2 = [v for v in vs if v]
    if not vs2:
        return None
    return [sum(c) / len(vs2) for c in zip(*vs2, strict=True)]


class Scorer:
    def __init__(
        self,
        src: list[Unit],
        tgt: list[Unit],
        src_facts: list[Facts],
        tgt_facts: list[Facts],
        src_vecs: list | None,
        tgt_vecs: list | None,
    ) -> None:
        self.src, self.tgt = src, tgt
        self.sf, self.tf = src_facts, tgt_facts
        self.sv, self.tv = src_vecs, tgt_vecs
        # Typical character-length ratio target/source for this document pair.
        sl = sum(len(u.text) for u in src) or 1
        tl = sum(len(u.text) for u in tgt) or 1
        self.ratio = tl / sl

    def score(self, si: list[int], ti: list[int]) -> float:
        n, m = len(self.src), len(self.tgt)
        parts: list[tuple[float, float]] = []  # (weight, value)
        if self.sv is not None and self.tv is not None:
            cos = _cos(_merge_vec([self.sv[i] for i in si]), _merge_vec([self.tv[j] for j in ti]))
            if cos is not None:
                # BGE-M3 cross-lingual translations typically score 0.6-0.9; unrelated 0.2-0.45.
                parts.append((3.0, max(0.0, min(1.0, (cos - 0.3) / 0.5))))
        nums_s = sum((self.sf[i].numbers for i in si), Counter())
        nums_t = sum((self.tf[j].numbers for j in ti), Counter())
        jac = jaccard(nums_s, nums_t)
        if jac is not None:
            parts.append((1.5, jac))
        cs = next((self.src[i].clause_no for i in si if self.src[i].clause_no), None)
        ct = next((self.tgt[j].clause_no for j in ti if self.tgt[j].clause_no), None)
        if cs and ct:
            parts.append((2.0, 1.0 if cs == ct else 0.0))
        pos = abs((si[0] + 0.5) / n - (ti[0] + 0.5) / m)
        parts.append((1.0, max(0.0, 1 - pos * 4)))
        ls = sum(len(self.src[i].text) for i in si) * self.ratio
        lt = sum(len(self.tgt[j].text) for j in ti)
        lr = min(ls, lt) / max(ls, lt, 1)
        parts.append((0.7, lr))
        total_w = sum(w for w, _ in parts)
        return sum(w * v for w, v in parts) / total_w


def align(scorer: Scorer) -> list[TRow]:
    n, m = len(scorer.src), len(scorer.tgt)
    band = max(40, int(0.15 * max(n, m)))
    neg = -1e9
    best = [[neg] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    moves = [(1, 1), (1, 2), (2, 1), (1, 0), (0, 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            if best[i][j] == neg:
                continue
            if abs(i / max(n, 1) * m - j) > band and not (i == n or j == m):
                continue
            for di, dj in moves:
                ni, nj = i + di, j + dj
                if ni > n or nj > m:
                    continue
                if di and dj:
                    s = scorer.score(list(range(i, ni)), list(range(j, nj)))
                    if s < MIN_PAIR:
                        continue
                    # Prefer 1:1 unless merging clearly helps.
                    gain = s - (0.08 if (di, dj) != (1, 1) else 0.0)
                else:
                    gain = SKIP
                if best[i][j] + gain > best[ni][nj]:
                    best[ni][nj] = best[i][j] + gain
                    back[ni][nj] = (i, j, gain)
    rows: list[TRow] = []
    i, j = n, m
    while (i, j) != (0, 0):
        step = back[i][j]
        if step is None:  # unreachable in practice; fall back to skipping
            if i:
                rows.append(TRow([i - 1], [], 0.0, "omission"))
                i -= 1
            else:
                rows.append(TRow([], [j - 1], 0.0, "addition"))
                j -= 1
            continue
        pi, pj, gain = step
        si, ti = list(range(pi, i)), list(range(pj, j))
        if si and ti:
            rows.append(
                TRow(
                    [scorer.src[k].index for k in si],
                    [scorer.tgt[k].index for k in ti],
                    scorer.score(si, ti),
                    "pair",
                )
            )
        elif si:
            rows.append(TRow([scorer.src[k].index for k in si], [], 0.0, "omission"))
        else:
            rows.append(TRow([], [scorer.tgt[k].index for k in ti], 0.0, "addition"))
        i, j = pi, pj
    rows.reverse()
    return rows
