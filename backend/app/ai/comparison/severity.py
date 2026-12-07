"""Severity policies (spec §4.6). Severity comes from explicit rules; the LLM may raise it but
never lower it. COMPARISON_SEVERITY_POLICY selects a policy.

contract (default)
  critical  obligation/permission/prohibition change or negation flip; numeric/date change in a
            payment, termination or liability clause; removal of such a clause with numbers or
            obligations
  high      other numeric, date or percentage change; removed clause; added clause in a
            sensitive topic that contains numbers or obligations
  medium    added clause; wording change that alters meaning
  low       minor wording change
  info      formatting only

conservative: any numeric/date/obligation change is critical; removals are critical.
lenient:      only obligation changes and negation flips are critical; numbers are high.
"""

from app.ai.comparison.rules import RuleResult

LEVELS = ["informational", "low", "medium", "high", "critical"]
SENSITIVE = {"payment", "termination", "liability"}


def rank(level: str) -> int:
    return LEVELS.index(level)


def max_level(*levels: str) -> str:
    return max(levels, key=rank)


def _has(flags: list[str], *prefixes: str) -> bool:
    return any(f.startswith(p) for f in flags for p in prefixes)


NUMERIC = ("amount_change", "percentage_change", "date_change", "period_change", "number_change")


def assess(
    kind: str, rules: RuleResult, similarity: float, words: int, policy: str = "contract"
) -> tuple[str, list[str]]:
    """Returns (severity, reasons). kind: pair | moved | added | removed."""
    reasons: list[str] = []
    sensitive = bool(SENSITIVE & set(rules.topics))
    meaning = _has(rules.flags, "obligation_change", "negation_flip")
    numeric = _has(rules.flags, *NUMERIC)

    if kind in ("pair", "moved"):
        if rules.formatting_only:
            return "informational", ["formatting only"]
        if meaning:
            reasons.append("obligation or negation changed")
            return "critical", reasons
        if numeric:
            reasons.append("number/date changed" + (" in a sensitive clause" if sensitive else ""))
            if policy == "conservative" or (policy == "contract" and sensitive):
                return "critical", reasons
            return "high", reasons
        if kind == "moved":
            return "low", ["clause moved"]
        if similarity < 0.9 and words >= 4:
            return "medium", ["wording changed"]
        return "low", ["minor wording change"]

    contains = _has(rules.flags, "contains_numbers", "contains_obligation", "contains_prohibition")
    if kind == "removed":
        if words < 4:
            return "low", ["short text removed"]
        if policy == "conservative" or (policy == "contract" and sensitive and contains):
            return "critical", ["sensitive clause removed"]
        return "high", ["clause removed"]
    # added
    if words < 4:
        return "low", ["short text added"]
    if sensitive and contains:
        return ("critical" if policy == "conservative" else "high"), ["sensitive clause added"]
    return "medium", ["clause added"]


def category(kind: str, rules: RuleResult, similarity: float) -> str:
    if kind == "added":
        return "ADDED"
    if kind == "removed":
        return "REMOVED"
    if rules.formatting_only:
        return "UNCHANGED"
    if _has(rules.flags, *NUMERIC):
        return "NUMERIC_CHANGE"
    if _has(rules.flags, "obligation_change", "negation_flip"):
        return "MODIFIED"  # detected deterministically, so not "needs review"
    if similarity < 0.6:
        return "NEEDS_REVIEW"
    return "MODIFIED"
