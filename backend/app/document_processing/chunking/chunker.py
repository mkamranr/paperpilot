"""Structure-aware chunking (spec §4.4): ~CHUNK_TARGET_TOKENS per chunk with
CHUNK_OVERLAP_TOKENS overlap, never splitting blindly at fixed character offsets.

- Blocks are kept whole when they fit; long blocks split on sentence boundaries (Arabic and Latin
  punctuation); long tables split by rows with the header row repeated.
- A heading starts a new chunk once the current one has a reasonable amount of text, so chunks
  tend to align with sections. Each chunk records its section path (e.g. "5 Termination >
  5.2 Notice"), used as context when embedding.
- Every chunk keeps its page span and the bounding boxes of the blocks it came from, which is
  what lets a citation open the right page and highlight the passage.
- OCR confidence is carried through (minimum over the chunk's OCR blocks).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app.document_processing.normalization.text import guess_language
from app.document_processing.types import Block, BlockType, ParsedDocument

_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_SENTENCE_END = re.compile(r"(?<=[.!?؟۔;؛])\s+|\n+")


def estimate_tokens(text: str) -> int:
    """Approximation of XLM-R/BGE-M3 sub-word tokens (~1.3 per word/punctuation mark). Used only
    when the real tokenizer isn't loaded in this process; sizes are targets, not hard limits."""
    return int(len(_TOKEN.findall(text)) * 1.3) + 1


@dataclass
class _Unit:
    text: str
    page: int
    bbox: tuple | None
    confidence: float | None
    ocr: bool
    tokens: int


@dataclass
class Chunk:
    chunk_index: int
    content: str
    token_count: int
    page_start: int
    page_end: int
    section_path: str
    bboxes: list[dict] = field(default_factory=list)  # [{"page": n, "bbox": [l, t, r, b]}]
    language: str | None = None
    has_ocr: bool = False
    min_ocr_confidence: float | None = None

    def embedding_text(self) -> str:
        """Text sent to the embedding model: section context + content."""
        return f"{self.section_path}\n{self.content}" if self.section_path else self.content


class Chunker:
    def __init__(
        self,
        target_tokens: int = 800,
        overlap_tokens: int = 120,
        max_tokens: int = 1000,
        count_tokens: Callable[[str], int] = estimate_tokens,
    ) -> None:
        if not 0 <= overlap_tokens < target_tokens <= max_tokens:
            raise ValueError("Require 0 <= overlap < target <= max")
        self.target = target_tokens
        self.overlap = overlap_tokens
        self.max = max_tokens
        self.count = count_tokens

    # ------------------------------------------------------------------ splitting
    def _split_text(self, text: str) -> list[str]:
        """Split an oversize text on sentence boundaries, then on words as a last resort."""
        pieces: list[str] = []
        buf = ""
        for sentence in (s.strip() for s in _SENTENCE_END.split(text)):
            if not sentence:
                continue
            if self.count(sentence) > self.target:
                if buf:
                    pieces.append(buf)
                    buf = ""
                words = sentence.split()
                part: list[str] = []
                for w in words:
                    part.append(w)
                    if self.count(" ".join(part)) >= self.target:
                        pieces.append(" ".join(part))
                        part = []
                if part:
                    pieces.append(" ".join(part))
                continue
            candidate = f"{buf} {sentence}".strip()
            if buf and self.count(candidate) > self.target:
                pieces.append(buf)
                buf = sentence
            else:
                buf = candidate
        if buf:
            pieces.append(buf)
        return pieces

    def _split_table(self, text: str) -> list[str]:
        rows = text.split("\n")
        header = rows[:2] if len(rows) > 1 and set(rows[1]) <= set("|-: ") else rows[:1]
        body = rows[len(header) :]
        pieces, current = [], list(header)
        for row in body:
            if self.count("\n".join([*current, row])) > self.target and len(current) > len(header):
                pieces.append("\n".join(current))
                current = [*header]
            current.append(row)
        if len(current) > len(header) or not pieces:
            pieces.append("\n".join(current))
        return pieces

    def _units(self, block: Block, page: int) -> list[_Unit]:
        ocr = block.source == "ocr"
        tokens = self.count(block.text)
        if tokens <= self.max:
            texts = [block.text]
        elif block.type is BlockType.TABLE:
            texts = self._split_table(block.text)
        else:
            texts = self._split_text(block.text)
        return [
            _Unit(t, page, block.bbox, block.confidence, ocr, self.count(t)) for t in texts if t
        ]

    # ------------------------------------------------------------------ main
    def chunk(self, doc: ParsedDocument) -> list[Chunk]:
        chunks: list[Chunk] = []
        headings: dict[int, str] = {}
        current: list[_Unit] = []
        current_tokens = 0
        current_section = ""
        fresh = 0  # units added since the last emit (overlap units don't count)
        has_body = False  # current chunk has non-heading text

        def section_path() -> str:
            return " > ".join(headings[k] for k in sorted(headings))

        def emit() -> None:
            nonlocal current, current_tokens, fresh
            nonlocal has_body
            if not current or fresh == 0:
                return
            fresh = 0
            has_body = False
            content = "\n\n".join(u.text for u in current)
            confs = [u.confidence for u in current if u.ocr and u.confidence is not None]
            bboxes = []
            for u in current:
                if u.bbox is not None:
                    entry = {"page": u.page, "bbox": list(u.bbox)}
                    if entry not in bboxes:
                        bboxes.append(entry)
            chunks.append(
                Chunk(
                    chunk_index=len(chunks),
                    content=content,
                    token_count=self.count(content),
                    page_start=min(u.page for u in current),
                    page_end=max(u.page for u in current),
                    section_path=current_section,
                    bboxes=bboxes,
                    language=guess_language(content),
                    has_ocr=any(u.ocr for u in current),
                    min_ocr_confidence=min(confs) if confs else None,
                )
            )
            # Carry the tail of this chunk into the next one as overlap.
            tail: list[_Unit] = []
            tail_tokens = 0
            for u in reversed(current):
                if tail_tokens + u.tokens > self.overlap:
                    if not tail and self.overlap > 0:
                        # Take the last sentences of a long unit as overlap.
                        sentences = [s for s in _SENTENCE_END.split(u.text) if s.strip()]
                        picked: list[str] = []
                        for s in reversed(sentences):
                            if self.count(" ".join([s, *picked])) > self.overlap:
                                break
                            picked.insert(0, s.strip())
                        if picked and len(picked) < len(sentences):
                            text = " ".join(picked)
                            tail.insert(
                                0,
                                _Unit(text, u.page, u.bbox, u.confidence, u.ocr, self.count(text)),
                            )
                    break
                tail.insert(0, u)
                tail_tokens += u.tokens
            current = tail if len(tail) < len(current) else []
            current_tokens = sum(u.tokens for u in current)

        for page in doc.pages:
            for block in page.blocks:
                if not block.text.strip():
                    continue
                if block.type is BlockType.HEADING:
                    level = block.level if block.level is not None else 1
                    # A new section: close the current chunk if it already says something.
                    if current_tokens >= self.target * 0.25 and fresh:
                        emit()
                        current, current_tokens = [], 0  # no overlap across sections
                    headings = {k: v for k, v in headings.items() if k < level}
                    headings[level] = block.text.strip().replace("\n", " ")[:120]
                    if not current or not has_body:
                        current_section = section_path()
                for unit in self._units(block, page.page_number):
                    if fresh and current_tokens + unit.tokens > self.target:
                        emit()
                        current_section = section_path()
                    if not current:
                        current_section = section_path()
                    current.append(unit)
                    current_tokens += unit.tokens
                    fresh += 1
                    if block.type is not BlockType.HEADING:
                        has_body = True
        emit()  # no-op when only overlap is left
        return chunks
