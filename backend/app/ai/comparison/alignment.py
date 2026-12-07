"""Section alignment (spec §4.6): which unit of document A corresponds to which unit of B.

1. Identical units (after normalisation) are anchored in order with a sequence matcher.
2. Between anchors, units are paired by monotonic dynamic programming over a similarity score
   (character-level ratio blended with word overlap, plus optional embedding similarity),
   so "Payment within 30 days" pairs with "Payment within 15 days".
3. Leftover removed/added units that are near-identical are paired as moved clauses.
"""

import difflib
from collections.abc import Callable
from dataclasses import dataclass

from app.ai.comparison.segmentation import Unit

PAIR_THRESHOLD = 0.45  # below: treat as removed + added
REVIEW_BELOW = 0.6  # paired, but ambiguous enough to ask for human review
MOVE_THRESHOLD = 0.85


@dataclass
class Row:
    a: int | None
    b: int | None
    similarity: float
    kind: str  # equal | pair | removed | added | moved


def similarity(x: Unit, y: Unit) -> float:
    if x.norm == y.norm:
        return 1.0
    wx, wy = set(x.norm.split()), set(y.norm.split())
    jacc = len(wx & wy) / max(len(wx | wy), 1)
    ratio = difflib.SequenceMatcher(None, x.norm, y.norm, autojunk=False).ratio()
    score = 0.6 * ratio + 0.4 * jacc
    if x.clause_no and y.clause_no and x.clause_no == y.clause_no:
        score = min(1.0, score + 0.1)
    return score


def _dp(a: list[Unit], b: list[Unit], sim: Callable[[Unit, Unit], float]) -> list[Row]:
    n, m = len(a), len(b)
    if n * m > 250_000:  # very long unmatched stretches: greedy fallback keeps it linear-ish
        return _greedy(a, b, sim)
    scores = [[sim(a[i], b[j]) for j in range(m)] for i in range(n)]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            s = scores[i][j]
            take = best[i + 1][j + 1] + s if s >= PAIR_THRESHOLD else -1.0
            best[i][j] = max(take, best[i + 1][j], best[i][j + 1])
    rows, i, j = [], 0, 0
    while i < n and j < m:
        s = scores[i][j]
        if s >= PAIR_THRESHOLD and best[i][j] == best[i + 1][j + 1] + s:
            rows.append(Row(a[i].index, b[j].index, s, "pair"))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            rows.append(Row(a[i].index, None, 0.0, "removed"))
            i += 1
        else:
            rows.append(Row(None, b[j].index, 0.0, "added"))
            j += 1
    rows += [Row(x.index, None, 0.0, "removed") for x in a[i:]]
    rows += [Row(None, y.index, 0.0, "added") for y in b[j:]]
    return rows


def _greedy(a: list[Unit], b: list[Unit], sim: Callable[[Unit, Unit], float]) -> list[Row]:
    rows, j = [], 0
    for x in a:
        window = b[j : j + 20]
        scored = [(sim(x, y), k) for k, y in enumerate(window)]
        s, k = max(scored, default=(0.0, -1))
        if s >= PAIR_THRESHOLD:
            rows += [Row(None, y.index, 0.0, "added") for y in window[:k]]
            rows.append(Row(x.index, window[k].index, s, "pair"))
            j += k + 1
        else:
            rows.append(Row(x.index, None, 0.0, "removed"))
    rows += [Row(None, y.index, 0.0, "added") for y in b[j:]]
    return rows


def align(
    a: list[Unit], b: list[Unit], sim: Callable[[Unit, Unit], float] = similarity
) -> list[Row]:
    matcher = difflib.SequenceMatcher(
        None, [u.norm for u in a], [u.norm for u in b], autojunk=False
    )
    rows: list[Row] = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            rows += [
                Row(a[i].index, b[j].index, 1.0, "equal")
                for i, j in zip(range(i1, i2), range(j1, j2), strict=True)
            ]
        else:
            rows += _dp(a[i1:i2], b[j1:j2], sim)

    # Moved clauses: a removed unit that reappears (almost) verbatim elsewhere.
    removed = [r for r in rows if r.kind == "removed"]
    added = {r.b: r for r in rows if r.kind == "added"}
    by_index_b = {u.index: u for u in b}
    by_index_a = {u.index: u for u in a}
    for r in removed:
        best, best_s = None, MOVE_THRESHOLD
        for bi in added:
            s = sim(by_index_a[r.a], by_index_b[bi])  # type: ignore[index]
            if s >= best_s:
                best, best_s = bi, s
        if best is not None:
            added.pop(best).kind = "moved_target"
            r.b, r.kind, r.similarity = best, "moved", best_s
    return [r for r in rows if r.kind != "moved_target"]
