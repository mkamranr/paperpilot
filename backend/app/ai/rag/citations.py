"""Citation validation (spec §4.4, §7.3). The model cites short passage ids ([P1]); this module
maps them back to chunks on the server, drops ids that were never provided, and classifies
every sentence:

- fact:        has at least one valid citation
- general:     starts with "General note:" — the model's own explanation, shown as such
- structure:   headings, list intros and very short connectors (not flagged)
- unsupported: a statement with no valid citation (flagged "not found in your documents")

Numbers stated in a cited sentence must occur in the cited passages, otherwise the sentence is
marked for review — a cheap, deterministic guard against wrong amounts and dates.

Strict mode: an answer without a single valid citation becomes "not found".
"""

import re
from dataclasses import asdict, dataclass, field

from app.document_processing.normalization.text import normalize_for_matching

NOT_FOUND = "NOT_FOUND"

_MARKER_GROUP = re.compile(r"[\[【]\s*(P\d+(?:\s*[,،;/]\s*P?\d+)*)\s*[\]】]")
_MARKER_ID = re.compile(r"P?(\d+)")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?؟。])\s+|\n+")
_SENTENCE_ONLY = re.compile(r"(?<=[.!?؟。])[ \t]+")
_GENERAL = re.compile(r"^\s*[-*•]?\s*(general note|ملاحظة عامة)\s*[:：]", re.I)
_HEADING = re.compile(r"^\s*(#{1,6}\s|\*\*[^*]+\*\*\s*:?$)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


@dataclass
class Passage:
    marker: str
    chunk_id: str
    document_id: str
    filename: str
    page_start: int
    page_end: int
    content: str
    bboxes: list = field(default_factory=list)
    from_ocr: bool = False
    low_ocr_confidence: bool = False
    score: float | None = None


@dataclass
class Segment:
    text: str
    kind: str  # fact | general | structure | unsupported
    citations: list[int] = field(default_factory=list)  # display numbers (1-based)
    issues: list[str] = field(default_factory=list)
    new_line: bool = False  # starts a new line (bullets, paragraphs, headings)


@dataclass
class Citation:
    number: int
    marker: str
    chunk_id: str
    document_id: str
    filename: str
    page_start: int
    page_end: int
    quote: str
    bboxes: list
    from_ocr: bool
    low_ocr_confidence: bool


@dataclass
class ValidatedAnswer:
    status: str  # answered | not_found
    segments: list[Segment]
    citations: list[Citation]
    invalid_markers: list[str]
    unsupported_count: int

    @property
    def text(self) -> str:
        """Plain answer with display citation numbers, e.g. "… 30 days [1]."."""
        out = ""
        for i, s in enumerate(self.segments):
            marks = "".join(f"[{n}]" for n in s.citations)
            piece = f"{s.text} {marks}".strip() if marks else s.text
            out += ("" if i == 0 else "\n" if s.new_line else " ") + piece
        return out

    def to_json(self) -> dict:
        return {
            "status": self.status,
            "segments": [asdict(s) for s in self.segments],
            "citations": [asdict(c) for c in self.citations],
            "invalid_markers": self.invalid_markers,
            "unsupported_count": self.unsupported_count,
        }


def _numbers(text: str) -> set[str]:
    folded = normalize_for_matching(text)
    return {n.replace(",", "") for n in _NUMBER.findall(folded)}


def _split(text: str) -> list[tuple[str, bool]]:
    """Sentences as (text, starts_new_line)."""
    merged: list[tuple[str, bool]] = []
    for line in (ln.strip() for ln in text.split("\n")):
        if not line:
            continue
        for i, p in enumerate(x.strip() for x in _SENTENCE_ONLY.split(line) if x.strip()):
            # A sentence that starts with citation markers belongs to the previous one
            # ("…30 days. [P1] The …" → markers move back).
            m = re.match(r"^((?:\s*[\[【]\s*P\d+[^\]】]*[\]】])+)\s*(.*)$", p, re.S)
            if m and merged:
                prev, nl = merged[-1]
                merged[-1] = (f"{prev} {m.group(1).strip()}", nl)
                p = m.group(2).strip()
                if not p:
                    continue
            merged.append((p, i == 0))
    return merged


def _quote(passage: str, sentence: str, width: int = 240) -> str:
    """The passage sentence that shares most words with the cited sentence."""
    words = {w for w in re.findall(r"\w+", normalize_for_matching(sentence)) if len(w) > 2}
    best, best_score = "", -1
    for cand in (c.strip() for c in _SENTENCE_BREAK.split(passage) if c.strip()):
        score = len(words & set(re.findall(r"\w+", normalize_for_matching(cand))))
        if score > best_score:
            best, best_score = cand, score
    return best[:width] + ("…" if len(best) > width else "")


def validate(answer: str, passages: dict[str, Passage], *, strict: bool = True) -> ValidatedAnswer:
    raw = answer.strip()
    if not raw or raw.upper().strip(" .") == NOT_FOUND or raw.upper().startswith(NOT_FOUND):
        return ValidatedAnswer("not_found", [], [], [], 0)

    numbering: dict[str, int] = {}
    citations: list[Citation] = []
    invalid: list[str] = []
    segments: list[Segment] = []

    for sentence, new_line in _split(raw):
        markers: list[str] = []
        for group in _MARKER_GROUP.findall(sentence):
            markers += [f"P{n}" for n in _MARKER_ID.findall(group)]
        text = _MARKER_GROUP.sub("", sentence)
        text = re.sub(r"\s+([.,;:!?؟،])", r"\1", re.sub(r"[ \t]{2,}", " ", text)).strip()
        if not text:
            continue
        valid = []
        for m in dict.fromkeys(markers):
            if m in passages:
                valid.append(m)
            else:
                invalid.append(m)

        nums: list[int] = []
        for m in valid:
            if m not in numbering:
                numbering[m] = len(numbering) + 1
                p = passages[m]
                citations.append(
                    Citation(
                        numbering[m],
                        m,
                        p.chunk_id,
                        p.document_id,
                        p.filename,
                        p.page_start,
                        p.page_end,
                        _quote(p.content, text),
                        p.bboxes,
                        p.from_ocr,
                        p.low_ocr_confidence,
                    )
                )
            nums.append(numbering[m])

        issues: list[str] = []
        if _GENERAL.match(text):
            kind = "general"
        elif valid:
            kind = "fact"
            source_numbers = set().union(*(_numbers(passages[m].content) for m in valid))
            missing = sorted(n for n in _numbers(text) if n not in source_numbers)
            if missing:
                issues.append("numbers_not_in_source:" + ",".join(missing))
            if any(passages[m].low_ocr_confidence for m in valid):
                issues.append("low_ocr_confidence")
        elif (
            _HEADING.match(text)
            or text.rstrip().endswith((":", "："))
            or len(_LETTER.findall(text)) < 12
        ):
            kind = "structure"
        else:
            kind = "unsupported"
        segments.append(Segment(text, kind, nums, issues, new_line and bool(segments)))

    unsupported = sum(1 for s in segments if s.kind == "unsupported")
    if strict and not citations:
        return ValidatedAnswer("not_found", [], [], invalid, unsupported)
    return ValidatedAnswer("answered", segments, citations, invalid, unsupported)
