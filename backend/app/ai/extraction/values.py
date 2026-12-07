"""Typed values: coercion of model/user input and checking that a value appears in a text.

Works for English and Arabic (Arabic-Indic digits, Arabic month names, currency words)."""

import re
from datetime import date

from app.ai.translation.facts import _CURRENCY_RE, _MONTHS
from app.ai.translation.facts import extract as facts
from app.core.config import get_settings
from app.document_processing.normalization.text import normalize_for_matching


class ValueError_(ValueError):
    """A value that cannot be read as the field's type (message is user-facing)."""


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_MONTH_ALT = "|".join(sorted(map(re.escape, _MONTHS), key=len, reverse=True))
_DATE_PATTERNS = [
    ("ymd", re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")),
    ("dmy_num", re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)")),
    (
        "d_month_y",
        re.compile(
            rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_ALT})[,،]?\s+(\d{{4}})",
            re.I,
        ),
    ),
    (
        "month_d_y",
        re.compile(rf"({_MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?[,،]?\s+(\d{{4}})", re.I),
    ),
]


def _ascii(text: str) -> str:
    return text.translate(_DIGITS).replace("٬", ",").replace("٫", ".").replace("\u200f", "")


def _mk(y: int, m: int, d: int) -> str | None:
    if y < 100:
        y += 2000
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def dates_in(text: str) -> list[str]:
    """All calendar dates written in the text, as ISO strings, in order of appearance."""
    text = _ascii(text)
    found: list[tuple[int, str]] = []
    dmy = get_settings().extraction_date_order.upper() != "MDY"
    for kind, rx in _DATE_PATTERNS:
        for m in rx.finditer(text):
            g = m.groups()
            if kind == "ymd":
                iso = _mk(int(g[0]), int(g[1]), int(g[2]))
            elif kind == "dmy_num":
                a, b, y = int(g[0]), int(g[1]), int(g[2])
                d, mo = (a, b) if (dmy and a <= 31) or b > 12 else (b, a)
                iso = _mk(y, mo, d)
            elif kind == "d_month_y":
                iso = _mk(int(g[2]), _MONTHS[g[1].lower()], int(g[0]))
            else:
                iso = _mk(int(g[2]), _MONTHS[g[0].lower()], int(g[1]))
            if iso and all(abs(p - m.start()) > 2 or v != iso for p, v in found):
                found.append((m.start(), iso))
    return [v for _, v in sorted(found)]


def numbers_in(text: str) -> list[float]:
    return [float(k) for k in facts(text).numbers]


def currency_of(text: str) -> str | None:
    t = text.strip()
    if re.fullmatch(r"[A-Za-z]{3}", t):
        return t.upper()
    for code, rx in _CURRENCY_RE:
        if rx.search(t):
            return code
    return None


def coerce(value, kind: str):  # type: ignore[no-untyped-def]
    """Model or user input → the field's JSON type. None/"" → None. Raises ValueError_."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if kind in ("number", "integer"):
        if isinstance(value, bool):
            raise ValueError_("not a number")
        if isinstance(value, int | float):
            num = float(value)
        else:
            s = _ascii(str(value))
            m = re.search(r"-?\d[\d,]*(?:\.\d+)?", s)
            if not m:
                raise ValueError_("not a number")
            num = float(m.group(0).replace(",", ""))
            if re.search(r"\(\s*[\d,.]+\s*\)", s) and num > 0:  # accounting negative
                num = -num
        if kind == "integer":
            if num != int(num):
                raise ValueError_("not a whole number")
            return int(num)
        return int(num) if num == int(num) and abs(num) < 1e15 else round(num, 4)
    if kind == "date":
        s = str(value).strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) and _mk(*map(int, s.split("-"))):
            return s
        found = dates_in(s)
        if not found:
            raise ValueError_("not a date")
        return found[0]
    if kind == "currency":
        code = currency_of(str(value))
        if not code:
            raise ValueError_("not a currency")
        return code
    if isinstance(value, dict | list):
        raise ValueError_("not text")
    return " ".join(str(value).split())


def _tokens(text: str) -> list[str]:
    text = re.sub(r"(?<=[^\W\d])\.(?=[^\W\d])", "", normalize_for_matching(text))  # L.L.C.
    return re.findall(r"\w+", text)


def appears_in(value, kind: str, text: str) -> float:  # type: ignore[no-untyped-def]
    """How well the text supports the value: 1.0 = stated exactly, 0 = not found.
    Long-text fields ("text") are paraphrased by design, so partial overlap counts."""
    if value is None:
        return 0.0
    if kind in ("number", "integer"):
        return 1.0 if any(abs(n - float(value)) < 0.005 for n in numbers_in(text)) else 0.0
    if kind == "date":
        return 1.0 if value in dates_in(text) else 0.0
    if kind == "currency":
        rx = dict(_CURRENCY_RE).get(value)
        return 1.0 if (rx and rx.search(text)) or re.search(rf"\b{value}\b", text) else 0.0
    folded = " ".join(_tokens(text))
    want = _tokens(str(value))
    if not want:
        return 0.0
    if " ".join(want) in folded:
        return 1.0
    have = set(folded.split())
    overlap = sum(1 for w in want if w in have) / len(want)
    return overlap if kind == "text" else (overlap if overlap >= 0.85 else 0.0)
