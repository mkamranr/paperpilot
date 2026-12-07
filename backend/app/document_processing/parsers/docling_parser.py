"""Docling parser: layout-aware headings, paragraphs, lists and tables with page bounding boxes.

- DOCX needs no ML models.
- PDF needs Docling's layout (and table) models. They are loaded from DOCLING_ARTIFACTS_PATH
  (default {MODELS_DIR}/docling) and never downloaded at runtime. If they are missing,
  `pdf_available()` is False and the factory falls back to the basic parser.
- Docling's own OCR is disabled; PaperPilot runs its OCR stage on the pages that need it, so OCR
  engine choice and confidence handling are the same for every parser.
"""

import io
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.normalization.text import guess_language, normalize_text
from app.document_processing.parsers.basic import (
    MIN_TEXT_CHARS_PER_PAGE,
    ExtractionError,
    check_page_count,
)
from app.document_processing.types import Block, BlockType, ParsedDocument, ParsedPage

log = get_logger(__name__)

# Repeated page furniture is excluded from the text used for chunking and search.
_SKIP_LABELS = {"page_header", "page_footer"}
_LABEL_MAP = {
    "title": BlockType.HEADING,
    "section_header": BlockType.HEADING,
    "text": BlockType.PARAGRAPH,
    "paragraph": BlockType.PARAGRAPH,
    "list_item": BlockType.LIST_ITEM,
    "caption": BlockType.CAPTION,
    "table": BlockType.TABLE,
    "footnote": BlockType.OTHER,
    "formula": BlockType.OTHER,
    "code": BlockType.OTHER,
}


def installed() -> bool:
    try:
        import docling  # noqa: F401
    except ImportError:
        return False
    return True


def artifacts_path() -> Path:
    s = get_settings()
    return Path(s.model_path(s.docling_artifacts_path, "docling"))


def pdf_available() -> bool:
    """Docling is installed and its PDF models are present locally."""
    path = artifacts_path()
    return installed() and path.is_dir() and any(path.iterdir())


@lru_cache(maxsize=2)
def _converter(with_pdf: bool) -> Any:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")  # never download at runtime
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    formats = [InputFormat.DOCX]
    options: dict = {}
    if with_pdf:
        formats.append(InputFormat.PDF)
        pdf_opts = PdfPipelineOptions(
            artifacts_path=str(artifacts_path()),
            do_ocr=False,
            do_table_structure=True,
        )
        options[InputFormat.PDF] = PdfFormatOption(pipeline_options=pdf_opts)
    return DocumentConverter(allowed_formats=formats, format_options=options)


def _label(item: Any) -> str:
    label = getattr(item, "label", "")
    return str(getattr(label, "value", label)).lower()


def _bbox(prov: Any, page_height: float | None) -> tuple[float, float, float, float] | None:
    bbox = getattr(prov, "bbox", None)
    if bbox is None:
        return None
    if page_height is not None and hasattr(bbox, "to_top_left_origin"):
        bbox = bbox.to_top_left_origin(page_height=page_height)
    return (round(bbox.l, 1), round(bbox.t, 1), round(bbox.r, 1), round(bbox.b, 1))


def _convert(data: bytes, filename: str, with_pdf: bool, max_pages: int) -> Any:
    from docling.datamodel.base_models import ConversionStatus, DocumentStream

    stream = DocumentStream(name=filename, stream=io.BytesIO(data))
    try:
        result = _converter(with_pdf).convert(
            stream, raises_on_error=False, max_num_pages=max_pages
        )
    except Exception as exc:  # noqa: BLE001 - docling raises many types for bad input
        raise ExtractionError("The document could not be read.") from exc
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        raise ExtractionError("The document could not be read.")
    return result.document


def _to_parsed(doc: Any, *, paginated: bool) -> ParsedDocument:
    pages: dict[int, ParsedPage] = {}
    for no, page in (getattr(doc, "pages", None) or {}).items():
        size = getattr(page, "size", None)
        pages[no] = ParsedPage(
            no,
            width=getattr(size, "width", None),
            height=getattr(size, "height", None),
        )

    for item, _level in doc.iterate_items():
        label = _label(item)
        if label in _SKIP_LABELS or label == "picture":
            continue
        block_type = _LABEL_MAP.get(label, BlockType.OTHER)
        if block_type is BlockType.TABLE:
            try:
                text = item.export_to_markdown(doc=doc)
            except Exception:  # noqa: BLE001
                text = ""
        else:
            text = getattr(item, "text", "") or ""
        text = normalize_text(text)
        if not text:
            continue
        prov = (getattr(item, "prov", None) or [None])[0]
        page_no = getattr(prov, "page_no", 1) if (paginated and prov) else 1
        page = pages.setdefault(page_no, ParsedPage(page_no))
        heading_level = getattr(item, "level", None) if block_type is BlockType.HEADING else None
        if label == "title":
            heading_level = 0  # the document title sits above numbered sections
        page.blocks.append(
            Block(
                block_type,
                text,
                bbox=_bbox(prov, page.height) if prov is not None else None,
                level=heading_level,
            )
        )

    if not pages:
        pages[1] = ParsedPage(1)
    ordered = [pages[n] for n in sorted(pages)]
    for p in ordered:
        p.needs_ocr = paginated and len(p.text) < MIN_TEXT_CHARS_PER_PAGE
        if p.needs_ocr:
            p.blocks = []
        p.language = guess_language(p.text)
    return ParsedDocument(ordered, paginated=paginated, parser="docling")


def parse_pdf(data: bytes, max_pages: int) -> ParsedDocument:
    # Count pages (and reject encrypted/oversized files) cheaply before running the models.
    from app.document_processing.parsers.basic import parse_pdf as basic_parse_pdf

    basic = basic_parse_pdf(data, max_pages)
    check_page_count(len(basic.pages), max_pages)
    parsed = _to_parsed(_convert(data, "document.pdf", True, max_pages), paginated=True)
    # Docling omits pages it found empty; keep every physical page so page numbers line up.
    by_no = {p.page_number: p for p in parsed.pages}
    full = []
    for bp in basic.pages:
        page = by_no.get(bp.page_number) or ParsedPage(bp.page_number, needs_ocr=True)
        page.width = page.width or bp.width
        page.height = page.height or bp.height
        full.append(page)
    parsed.pages = full
    return parsed


def parse_docx(data: bytes) -> ParsedDocument:
    return _to_parsed(_convert(data, "document.docx", False, 10_000), paginated=False)
