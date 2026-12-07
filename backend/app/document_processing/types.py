"""Common structures produced by every parser and OCR engine, so later stages (chunking,
indexing, citations) don't depend on which engine ran."""

from dataclasses import asdict, dataclass, field
from enum import StrEnum


class BlockType(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    CAPTION = "caption"
    OTHER = "other"


# (left, top, right, bottom) in PDF points with the origin at the TOP-left of the page.
BBox = tuple[float, float, float, float]


@dataclass
class Block:
    type: BlockType
    text: str
    bbox: BBox | None = None
    level: int | None = None  # heading level
    confidence: float | None = None  # OCR confidence 0..1, None for digital text
    source: str = "text"  # "text" (embedded text layer) or "ocr"

    def to_json(self) -> dict:
        d = asdict(self)
        d["type"] = self.type.value
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Block":
        bbox = tuple(d["bbox"]) if d.get("bbox") else None
        return cls(
            type=BlockType(d.get("type", "paragraph")),
            text=d.get("text", ""),
            bbox=bbox,  # type: ignore[arg-type]
            level=d.get("level"),
            confidence=d.get("confidence"),
            source=d.get("source", "text"),
        )


@dataclass
class ParsedPage:
    page_number: int  # 1-based
    blocks: list[Block] = field(default_factory=list)
    width: float | None = None
    height: float | None = None
    needs_ocr: bool = False
    ocr_used: bool = False
    ocr_confidence: float | None = None
    ocr_engine: str | None = None
    language: str | None = None

    @property
    def text(self) -> str:
        return "\n\n".join(b.text for b in self.blocks if b.text)


@dataclass
class ParsedDocument:
    pages: list[ParsedPage]
    paginated: bool
    parser: str
    metadata: dict = field(default_factory=dict)
