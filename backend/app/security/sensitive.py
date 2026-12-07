"""Detection of potentially sensitive information (spec §11.5), for warnings only.

Stores counts and page numbers — never the matched values — so the warning itself can't leak
anything. Nothing is removed from the document or its analysis."""

import re
from collections.abc import Iterable

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30})\b")
EMIRATES_ID = re.compile(r"(?<!\d)784[- ]?\d{4}[- ]?\d{7}[- ]?\d(?!\d)")
PASSPORT = re.compile(
    r"(?:passport\s*(?:no\.?|number|#)?|رقم\s+(?:جواز\s+)?السفر|جواز\s+السفر\s*(?:رقم)?)"
    r"\s*[:：]?\s*"
    r"([A-Z]{0,2}\d{6,9})",
    re.I,
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]{2,}")
PHONE = re.compile(
    r"(?<![\w+])(?:\+|00)\d{1,3}[ -]?\d{1,3}[ -]?\d{3,4}[ -]?\d{3,4}(?!\d)"  # international
    r"|(?<!\d)05\d[ -]?\d{3}[ -]?\d{4}(?!\d)"  # UAE mobile
)

TYPES = ("payment_card", "iban", "national_id", "passport", "email", "phone")


def _luhn(number: str) -> bool:
    total, alt = 0, False
    for ch in reversed(number):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


def detect(text: str) -> dict[str, int]:
    text = text.translate(_DIGITS)
    found = {t: 0 for t in TYPES}
    ids = EMIRATES_ID.findall(text)
    found["national_id"] = len(ids)
    masked = EMIRATES_ID.sub(" ", text)
    for m in CARD.finditer(masked):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits) and len(set(digits)) > 1:
            found["payment_card"] += 1
    found["iban"] = sum(1 for m in IBAN.finditer(text) if _iban_ok(m.group(1)))
    found["passport"] = len(PASSPORT.findall(text))
    found["email"] = len(EMAIL.findall(text))
    found["phone"] = len(PHONE.findall(masked))
    return {k: v for k, v in found.items() if v}


def summarize(pages: Iterable[tuple[int, str]]) -> dict[str, dict]:
    """{type: {"count": n, "pages": [..]}} over (page_number, text) pairs."""
    out: dict[str, dict] = {}
    for page, text in pages:
        for kind, n in detect(text).items():
            entry = out.setdefault(kind, {"count": 0, "pages": []})
            entry["count"] += n
            if page not in entry["pages"] and len(entry["pages"]) < 50:
                entry["pages"].append(page)
    return out
