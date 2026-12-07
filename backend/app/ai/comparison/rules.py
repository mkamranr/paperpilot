"""Deterministic change detection (spec §4.6 "explicit rules"): numbers, amounts, percentages,
dates, negation and obligation strength, plus topic detection used by the severity policy.
Works on Arabic and English text."""

import difflib
import re
from dataclasses import dataclass, field

from app.document_processing.normalization.text import normalize_for_matching

_NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w])")
_PERCENT = re.compile(r"\d+(?:\.\d+)?\s*(?:%|percent|per cent|بالمائة|في المائة|٪)")
_CURRENCY = re.compile(r"\b(aed|usd|eur|gbp|sar|dhs?|dirhams?|درهم|دراهم|ريال|دولار)\b", re.I)
_MONTHS = re.compile(
    r"\b(january|february|march|april|may(?=\s+\d)|june|july|august|september|october|"
    r"november|december|يناير|فبراير|مارس|أبريل|ابريل|مايو|يونيو|يوليو|أغسطس|اغسطس|سبتمبر|"
    r"أكتوبر|اكتوبر|نوفمبر|ديسمبر)\b",
    re.I,
)
_DATE = re.compile(r"\b\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b")
_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "forty-five": 45,
    "sixty": 60,
    "ninety": 90,
    "hundred": 100,
    "واحد": 1,
    "اثنان": 2,
    "ثلاثة": 3,
    "ثلاث": 3,
    "أربعة": 4,
    "خمسة": 5,
    "ستة": 6,
    "سبعة": 7,
    "عشرة": 10,
    "خمسة عشر": 15,
    "عشرون": 20,
    "عشرين": 20,
    "ثلاثون": 30,
    "ثلاثين": 30,
    "أربعون": 40,
    "ستون": 60,
    "ستين": 60,
    "تسعون": 90,
    "تسعين": 90,
}
_WORD_NUM_RE = re.compile(
    r"\b(" + "|".join(sorted(map(re.escape, _WORD_NUMBERS), key=len, reverse=True)) + r")\b", re.I
)

# Modality classes, strongest-prohibition first (order matters for matching).
_PROHIBITION = re.compile(
    r"\b(must not|shall not|may not|cannot|can not|is not permitted|are not permitted|"
    r"is prohibited|are prohibited|is not allowed|not entitled)\b|"
    r"(لا يجوز|لا يحق|يحظر|يُحظر|يمنع|يُمنع|ممنوع|لا يسمح)",
    re.I,
)
_OBLIGATION = re.compile(
    r"\b(must|shall|is required to|are required to|will be required|is obliged|agrees to|"
    r"undertakes to)\b|(يجب|يلتزم|يتعين|يتوجب|ملزم|على الموظف أن|على المستأجر أن)",
    re.I,
)
_PERMISSION = re.compile(
    r"\b(may|can|is entitled to|are entitled to|is permitted|is allowed|has the right)\b|"
    r"(يجوز|يحق|يمكن|يسمح|له الحق)",
    re.I,
)
_NEGATION = re.compile(
    r"\b(not|no|never|neither|nor|without|none|non)\b|n't\b|"
    r"(?:^|\s)(لا|لم|لن|ليس|ليست|غير|عدم|دون|بدون)(?=\s|$)",
    re.I,
)

TOPICS = {
    "payment": r"pay|payment|paid|fee|fees|rent|salary|wage|invoice|price|cost|amount|deposit|"
    r"compensation|bonus|penalt|interest|vat|tax|دفع|سداد|يدفع|إيجار|ايجار|راتب|أجر|"
    r"رسوم|مبلغ|فاتورة|تأمين|غرامة|ضريبة",
    "termination": r"terminat|notice|resign|dismiss|expir|renew|cancel|إنهاء|انهاء|فسخ|إشعار|"
    r"اشعار|استقالة|تجديد|انتهاء",
    "liability": r"liab|indemn|damage|penalt|warrant|guarantee|breach|insurance|مسؤولية|تعويض|"
    r"ضمان|غرامة|إخلال|اخلال",
    "confidentiality": r"confiden|disclos|secret|non-compete|سرية|سري|إفشاء|افشاء",
}
_TOPIC_RE = {k: re.compile(v, re.I) for k, v in TOPICS.items()}


@dataclass
class RuleResult:
    flags: list[str] = field(default_factory=list)
    numeric_changes: list[dict] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    diff_ops: list[list] = field(default_factory=list)  # [["equal"|"delete"|"insert", text]]
    formatting_only: bool = False
    modality_from: str | None = None
    modality_to: str | None = None


def numbers(text: str) -> list[str]:
    folded = normalize_for_matching(text)
    out = []
    for m in _NUM.finditer(folded):
        value = m.group(1).replace(",", "")
        if m.group(2):
            value += "." + m.group(2)
        out.append(value)
    for m in _WORD_NUM_RE.finditer(folded):
        out.append(str(_WORD_NUMBERS[m.group(1).lower()]))
    return out


def modality(text: str) -> str | None:
    t = normalize_for_matching(text)
    if _PROHIBITION.search(text) or _PROHIBITION.search(t):
        return "prohibition"
    if _OBLIGATION.search(text) or _OBLIGATION.search(t):
        return "obligation"
    if _PERMISSION.search(text) or _PERMISSION.search(t):
        return "permission"
    return None


def negated(text: str) -> bool:
    return bool(_NEGATION.search(text))


def topics(text: str) -> list[str]:
    return [k for k, rx in _TOPIC_RE.items() if rx.search(text)]


def word_diff(a: str, b: str) -> list[list]:
    ta, tb = re.findall(r"\S+|\s+", a), re.findall(r"\S+|\s+", b)
    ops: list[list] = []
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            ops.append(["equal", "".join(ta[i1:i2])])
        else:
            if i2 > i1:
                ops.append(["delete", "".join(ta[i1:i2])])
            if j2 > j1:
                ops.append(["insert", "".join(tb[j1:j2])])
    return ops


def _relative(a: str, b: str) -> float | None:
    try:
        x, y = float(a), float(b)
    except ValueError:
        return None
    return None if x == 0 else round((y - x) / x * 100, 1)


def compare_pair(original: str, revised: str) -> RuleResult:
    r = RuleResult(topics=sorted(set(topics(original)) | set(topics(revised))))
    r.diff_ops = word_diff(original, revised)
    fa = " ".join(re.sub(r"[^\w%]", " ", normalize_for_matching(original)).split())
    fb = " ".join(re.sub(r"[^\w%]", " ", normalize_for_matching(revised)).split())
    if fa == fb:
        r.formatting_only = True
        r.flags.append("formatting_only")
        return r

    na, nb = numbers(original), numbers(revised)
    if sorted(na) != sorted(nb):
        removed = [x for x in na if x not in nb]
        added = [x for x in nb if x not in na]
        for i in range(max(len(removed), len(added))):
            frm = removed[i] if i < len(removed) else None
            to = added[i] if i < len(added) else None
            change = {"from": frm, "to": to}
            if frm and to:
                change["relative_percent"] = _relative(frm, to)
            r.numeric_changes.append(change)
        kinds = set()
        if _CURRENCY.search(original) or _CURRENCY.search(revised):
            kinds.add("amount_change")
        if _PERCENT.search(original) or _PERCENT.search(revised):
            kinds.add("percentage_change")
        if _DATE.search(original) or _DATE.search(revised) or _MONTHS.search(original):
            kinds.add("date_change")
        if re.search(
            r"\b(day|days|week|weeks|month|months|year|years)\b|يوم|أيام|ايام|شهر|"
            r"أشهر|اشهر|سنة|سنوات",
            original + " " + revised,
            re.I,
        ):
            kinds.add("period_change")
        r.flags.extend(sorted(kinds) or ["number_change"])

    ma, mb = _MONTHS.findall(original), _MONTHS.findall(revised)
    if [m.lower() for m in ma] != [m.lower() for m in mb] and "date_change" not in r.flags:
        r.flags.append("date_change")

    r.modality_from, r.modality_to = modality(original), modality(revised)
    if r.modality_from != r.modality_to and (r.modality_from or r.modality_to):
        r.flags.append(f"obligation_change:{r.modality_from or 'none'}->{r.modality_to or 'none'}")
    elif negated(original) != negated(revised):
        r.flags.append("negation_flip")
    return r


def single(text: str) -> RuleResult:
    """Rules for an added/removed unit (nothing to compare against)."""
    r = RuleResult(topics=topics(text))
    if numbers(text):
        r.flags.append("contains_numbers")
    m = modality(text)
    if m:
        r.flags.append(f"contains_{m}")
    return r
