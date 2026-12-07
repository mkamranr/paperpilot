"""Splits a processed document into comparable units (clauses / sentences) with page, bounding
box and section, from the blocks stored per page in Milestone 3."""

import re
from dataclasses import dataclass

from app.document_processing.normalization.text import normalize_for_matching

_CLAUSE_START = re.compile(
    r"^\s*(?:(?:clause|article|section|البند|المادة)\s*)?\(?\d+(?:\.\d+)*[.)]?\s|^\s*[-•*]\s|"
    r"^\s*\(?[a-z]\)\s|^\s*\(?[ivx]+\)\s",
    re.I,
)
_CLAUSE_NO = re.compile(r"^\s*(?:(?:clause|article|section|البند|المادة)\s*)?(\d+(?:\.\d+)*)", re.I)
_SENTENCE = re.compile(r"(?<=[.!?؟;؛])\s+(?=\S)")
_PUNCT = re.compile(r"[^\w\s%]", re.UNICODE)
_ENUMERATOR = re.compile(r"^\(?(\d+[a-z]?(\.\d+)*|[a-z]|[ivx]+)[.)]?$", re.I)


_ABBREV = re.compile(
    r"(?:^|\s)(?:mr|mrs|ms|dr|prof|no|nos|co|ltd|inc|st|art|cl|para|vs|etc|e\.g|i\.e|"
    r"l\.l\.c|p\.o|[a-z])\.$",
    re.I,
)


def _sentences(line: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE.split(line) if p.strip()]
    merged: list[str] = []
    for p in parts:
        # "5." / "(a)" / "2.1" alone is a clause number, not a sentence: keep it with the text.
        # "Ms. Layla", "No. 4", "L.L.C. Dubai": an abbreviation doesn't end the sentence.
        if merged and (_ENUMERATOR.match(merged[-1]) or _ABBREV.search(merged[-1])):
            merged[-1] = f"{merged[-1]} {p}"
        else:
            merged.append(p)
    return merged


@dataclass
class Unit:
    index: int
    text: str
    norm: str  # for matching: Arabic-folded, lower-case, punctuation-insensitive
    page: int
    bbox: list | None
    section: str
    clause_no: str | None
    kind: str  # paragraph | heading | table | list_item


def matching_form(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", normalize_for_matching(text)).split())


def _lines(text: str) -> list[str]:
    """Join wrapped lines back into clauses; keep new clauses on their own line."""
    out: list[str] = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if (
            out
            and not _CLAUSE_START.match(line)
            and not out[-1].rstrip().endswith((".", ":", ";", "؛", "!", "?", "؟"))
        ):
            out[-1] = f"{out[-1]} {line}"
        else:
            out.append(line)
    return out


_PAGE_NUMBER = re.compile(
    r"^\W*(?:page|صفحة|الصفحة)?\s*\d{1,4}\s*(?:/|of|من)\s*\d{1,4}\W*$|^\W*-\s*\d{1,4}\s*-\W*$",
    re.I,
)


def segment_pages(pages: list[dict], max_units: int) -> list[Unit]:
    """pages: [{"page_number", "blocks": [{type, text, bbox, level}, ...]}] in order."""
    units: list[Unit] = []
    section = ""
    for page in pages:
        for block in page["blocks"]:
            btype = block.get("type", "paragraph")
            text = (block.get("text") or "").strip()
            if not text:
                continue
            if btype == "heading":
                section = text.replace("\n", " ")[:120]
                pieces = [text]
            elif btype == "table":
                pieces = [r for r in text.split("\n") if r.strip(" |-:")]
            else:
                pieces = []
                for line in _lines(text):
                    pieces.extend(_sentences(line))
            for piece in pieces:
                if _PAGE_NUMBER.match(piece):  # running footers ("2 / 5", "Page 2 of 5")
                    continue
                m = _CLAUSE_NO.match(piece)
                units.append(
                    Unit(
                        index=len(units),
                        text=piece,
                        norm=matching_form(piece),
                        page=page["page_number"],
                        bbox=block.get("bbox"),
                        section=section,
                        clause_no=m.group(1) if m else None,
                        kind=btype,
                    )
                )
                if len(units) >= max_units:
                    return units
    return units
