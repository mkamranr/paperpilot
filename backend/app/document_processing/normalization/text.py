"""Text clean-up, language detection and Arabic normalisation for matching.

Language detection is deliberately light (no model files): the share of Arabic vs Latin letters
decides the script, and a stop-word vote picks the Latin-script language. PaperPilot's
first-class languages are Arabic and English; others are labelled when detected confidently.
"""

import re
import unicodedata

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
_SPACES = re.compile(r"[ \t ]+")
_BLANK_LINES = re.compile(r"\n{3,}")
# Bidi control characters (LRM/RLM, embeddings, isolates) carry no content and break matching.
_BIDI_CONTROLS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c]")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _BIDI_CONTROLS.sub("", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def guess_language(text: str, min_letters: int = 20) -> str | None:
    arabic = len(_ARABIC.findall(text))
    latin = len(_LATIN.findall(text))
    total = arabic + latin
    if total < min_letters:
        return None
    share = arabic / total
    if share >= 0.8:
        return "ar"
    if share <= 0.2:
        return _latin_language(text)
    return "mixed"


_STOPWORDS = {
    "en": {"the", "and", "of", "to", "in", "is", "for", "that", "with", "shall", "be", "this"},
    "fr": {"le", "la", "les", "et", "des", "du", "un", "une", "est", "pour", "dans", "que"},
    "de": {"der", "die", "das", "und", "ist", "nicht", "mit", "den", "von", "zu", "ein", "für"},
    "es": {"el", "los", "las", "y", "del", "que", "en", "por", "una", "con", "para", "es"},
}
_WORD = re.compile(r"[A-Za-zÀ-ɏ]+")


def _latin_language(text: str) -> str:
    words = [w.lower() for w in _WORD.findall(text[:20000])]
    scores = {lang: sum(w in sw for w in words) for lang, sw in _STOPWORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    # Default to English unless another language clearly wins.
    if best != "en" and scores[best] >= max(3, 2 * scores["en"]):
        return best
    return "en"


# --------------------------------------------------------------------------- Arabic matching
_DIACRITICS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_TATWEEL = "\u0640"
_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا"})


def normalize_for_matching(text: str) -> str:
    """Folds spelling variants so search matches: Arabic diacritics/tatweel removed, alef forms
    unified, ta marbuta -> ha, alef maqsura -> ya, Eastern Arabic digits -> 0-9, lower-case.
    Used only for indexing/search; stored and displayed text is never altered."""
    text = unicodedata.normalize("NFKC", text)
    text = _DIACRITICS.sub("", text).replace(_TATWEEL, "")
    text = text.translate(_ALEF).replace("ة", "ه").replace("ى", "ي")
    text = text.translate(_ARABIC_INDIC).replace("٬", ",").replace("٫", ".")
    return text.lower()


def combine_languages(langs: list[str | None]) -> str | None:
    found = {lang for lang in langs if lang}
    if not found:
        return None
    if len(found) == 1:
        return found.pop()
    return "mixed"
