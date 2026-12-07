"""Language-independent facts extracted from Arabic or English text, so a source sentence and
its translation can be checked against each other: numbers (with thousand/million words),
months, currencies, and polarity (obligation / permission / prohibition / negation)."""

import re
from collections import Counter
from dataclasses import dataclass, field

from app.ai.comparison.rules import modality, topics
from app.document_processing.normalization.text import normalize_for_matching

_NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w])")
_MULTIPLIER = re.compile(
    r"^\s*(thousand|million|billion|ألف|الف|آلاف|الاف|ألفا|الفا|مليون|ملايين|مليار)", re.I
)
_MULTIPLIERS = {
    "thousand": 1_000,
    "million": 1_000_000,
    "billion": 1_000_000_000,
    "ألف": 1_000,
    "الف": 1_000,
    "آلاف": 1_000,
    "الاف": 1_000,
    "ألفا": 1_000,
    "الفا": 1_000,
    "مليون": 1_000_000,
    "ملايين": 1_000_000,
    "مليار": 1_000_000_000,
}

_AR_UNITS = {
    "واحد": 1,
    "اثنان": 2,
    "اثنين": 2,
    "ثلاثة": 3,
    "ثلاث": 3,
    "أربعة": 4,
    "اربعة": 4,
    "خمسة": 5,
    "خمس": 5,
    "ستة": 6,
    "سبعة": 7,
    "ثمانية": 8,
    "تسعة": 9,
}
_AR_TENS = {
    "عشرون": 20,
    "عشرين": 20,
    "ثلاثون": 30,
    "ثلاثين": 30,
    "أربعون": 40,
    "اربعون": 40,
    "أربعين": 40,
    "خمسون": 50,
    "خمسين": 50,
    "ستون": 60,
    "ستين": 60,
    "سبعون": 70,
    "سبعين": 70,
    "ثمانون": 80,
    "ثمانين": 80,
    "تسعون": 90,
    "تسعين": 90,
}
# "خمسة وثمانون" = 85 (Arabic says the unit before the tens).
_AR_COMPOUND = re.compile(
    r"(?<!\w)(" + "|".join(_AR_UNITS) + r")\s+و\s*(" + "|".join(_AR_TENS) + r")(?!\w)"
)

# Number words (EN/AR). Compounds are listed explicitly; longer forms match first.
_WORDS = {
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
    "eleven": 11,
    "twelve": 12,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "forty-five": 45,
    "fifty": 50,
    "sixty": 60,
    "ninety": 90,
    "hundred": 100,
    "واحد": 1,
    "يوم واحد": 1,
    "اثنان": 2,
    "اثنين": 2,
    "يومين": 2,
    "يومان": 2,
    "شهرين": 2,
    "ثلاثة": 3,
    "ثلاث": 3,
    "أربعة": 4,
    "اربعة": 4,
    "أربع": 4,
    "خمسة": 5,
    "خمس": 5,
    "ستة": 6,
    "ست": 6,
    "سبعة": 7,
    "ثمانية": 8,
    "تسعة": 9,
    "عشرة": 10,
    "عشر": 10,
    "أحد عشر": 11,
    "احد عشر": 11,
    "اثنا عشر": 12,
    "اثني عشر": 12,
    "ثلاثة عشر": 13,
    "أربعة عشر": 14,
    "اربعة عشر": 14,
    "خمسة عشر": 15,
    "خمسة عشرة": 15,
    "ستة عشر": 16,
    "سبعة عشر": 17,
    "ثمانية عشر": 18,
    "تسعة عشر": 19,
    "عشرون": 20,
    "عشرين": 20,
    "ثلاثون": 30,
    "ثلاثين": 30,
    "أربعون": 40,
    "اربعون": 40,
    "أربعين": 40,
    "خمسون": 50,
    "خمسين": 50,
    "ستون": 60,
    "ستين": 60,
    "تسعون": 90,
    "تسعين": 90,
    "مائة": 100,
    "مئة": 100,
}
_WORD_RE = re.compile(
    r"(?<!\w)(" + "|".join(sorted(map(re.escape, _WORDS), key=len, reverse=True)) + r")(?!\w)",
    re.I,
)
_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "يناير": 1,
    "فبراير": 2,
    "مارس": 3,
    "ابريل": 4,
    "أبريل": 4,
    "مايو": 5,
    "يونيو": 6,
    "يوليو": 7,
    "اغسطس": 8,
    "أغسطس": 8,
    "سبتمبر": 9,
    "اكتوبر": 10,
    "أكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12,
    "كانون الثاني": 1,
    "شباط": 2,
    "آذار": 3,
    "نيسان": 4,
    "أيار": 5,
    "حزيران": 6,
    "تموز": 7,
    "آب": 8,
    "أيلول": 9,
    "تشرين الأول": 10,
    "تشرين الثاني": 11,
    "كانون الأول": 12,
}
_MONTH_RE = re.compile(
    r"(?<!\w)(" + "|".join(sorted(map(re.escape, _MONTHS), key=len, reverse=True)) + r")(?!\w)",
    re.I,
)
_CURRENCIES = [
    ("AED", r"\baed\b|\bdhs?\b|dirhams?|درهم|دراهم|د\.إ"),
    ("USD", r"\busd\b|us\$|dollars?|دولار"),
    ("EUR", r"\beur\b|euros?|€|يورو"),
    ("SAR", r"\bsar\b|riyals?|ريال"),
    ("GBP", r"\bgbp\b|pounds? sterling|£|جنيه"),
]
_CURRENCY_RE = [(code, re.compile(rx, re.I)) for code, rx in _CURRENCIES]
_PERCENT = re.compile(r"%|٪|percent|per cent|بالمائة|بالمئة|في المائة|في المئة", re.I)


# Clause-level negation only. Arabic "غير" mostly forms negated adjectives ("غير محدد" =
# unlimited) that English expresses with un-/non-, so it is not a polarity signal here.
_NEGATION = re.compile(
    r"\b(not|never|no|nor|neither|without)\b|n't\b|"
    r"(?:^|\s)(لا|لم|لن|ليس|ليست|عدم|دون|بدون)(?=\s|$)",
    re.I,
)


def negated(text: str) -> bool:
    return bool(_NEGATION.search(text))


def _clean(value: str) -> str:
    value = value.replace(",", "")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return value


@dataclass
class Facts:
    numbers: Counter = field(default_factory=Counter)
    months: Counter = field(default_factory=Counter)
    currencies: Counter = field(default_factory=Counter)
    modality: str | None = None
    negated: bool = False
    percent: bool = False
    topics: list[str] = field(default_factory=list)


def extract(text: str) -> Facts:
    folded = normalize_for_matching(text)
    nums: Counter = Counter()
    for m in _NUM.finditer(folded):
        value = float(m.group(1).replace(",", "") + ("." + m.group(2) if m.group(2) else ""))
        mult = _MULTIPLIER.match(folded[m.end() :])
        if mult:
            value *= _MULTIPLIERS.get(mult.group(1).lower(), 1)
        nums[_clean(f"{value:f}")] += 1
    covered: list[tuple[int, int]] = []
    for m in _AR_COMPOUND.finditer(text):
        value = _AR_UNITS[m.group(1)] + _AR_TENS[m.group(2)]
        mult = _MULTIPLIER.match(text[m.end() :])
        if mult:
            value *= _MULTIPLIERS.get(mult.group(1).lower(), 1)
        covered.append((m.start(), m.end()))
        if str(value) not in nums:
            nums[str(value)] += 1
    # Words only count when no digit already expresses the same value nearby ("thirty (30)").
    for m in _WORD_RE.finditer(text):
        if any(a <= m.start() < b for a, b in covered):
            continue
        value = _WORDS[m.group(1).lower()]
        mult = _MULTIPLIER.match(text[m.end() :])
        if mult:
            value *= _MULTIPLIERS.get(mult.group(1).lower(), 1)
        v = str(value)
        if v not in nums:
            nums[v] += 1
    months = Counter(
        _MONTHS[m.group(1).lower()]
        for m in _MONTH_RE.finditer(text)
        if not (
            m.group(1).lower() == "may" and not re.search(r"\bmay\s+\d|\d+\s+may\b", text, re.I)
        )
    )
    currencies = Counter(code for code, rx in _CURRENCY_RE for _ in rx.finditer(text))
    return Facts(
        numbers=nums,
        months=months,
        currencies=currencies,
        modality=modality(text),
        negated=negated(text),
        percent=bool(_PERCENT.search(text)),
        topics=topics(text),
    )


def jaccard(a: Counter, b: Counter) -> float | None:
    if not a and not b:
        return None
    inter = sum((a & b).values())
    union = sum((a | b).values())
    return inter / union if union else None


def polarity_mismatch(src: Facts, tgt: Facts) -> str | None:
    """Translators often add or drop "shall", so a missing modal is not a mismatch. What is:
    prohibition vs anything else, obligation vs permission, or (same modality) one side negated."""
    a, b = src.modality, tgt.modality
    if (a == "prohibition") != (b == "prohibition"):
        return f"obligation:{a or 'none'}->{b or 'none'}"
    if {a, b} == {"obligation", "permission"}:
        return f"obligation:{a}->{b}"
    if a == b and a != "prohibition" and src.negated != tgt.negated:
        return "negation"
    return None
