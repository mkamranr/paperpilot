"""Model-free parser (pypdf, python-docx, text decoding). Always available; used when Docling or
its models are unavailable, and for TXT/images. Never invents text: a page without a text layer
is returned empty and flagged `needs_ocr`."""

import io
import re

from app.document_processing.normalization.text import guess_language, normalize_text
from app.document_processing.types import Block, BlockType, ParsedDocument, ParsedPage

# A PDF page with fewer extracted characters than this is treated as scanned.
MIN_TEXT_CHARS_PER_PAGE = 20

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_NUMBERED_HEADING = re.compile(r"^(\d+(\.\d+)*\.?|[IVX]+\.)\s+\S.{0,80}$")


class ExtractionError(Exception):
    """Permanent: the file itself cannot be processed. The message is safe to show users."""


def _paragraph_blocks(text: str) -> list[Block]:
    """Split plain text into paragraph/heading blocks on blank lines."""
    blocks: list[Block] = []
    for para in re.split(r"\n\s*\n", normalize_text(text)):
        para = para.strip()
        if not para:
            continue
        m = _MD_HEADING.match(para)
        if m and "\n" not in para:
            blocks.append(Block(BlockType.HEADING, m.group(2).strip(), level=len(m.group(1))))
        elif (
            "\n" not in para
            and len(para) < 90
            and (para.isupper() or _NUMBERED_HEADING.match(para))
        ):
            blocks.append(Block(BlockType.HEADING, para, level=2))
        else:
            blocks.append(Block(BlockType.PARAGRAPH, para))
    return blocks


def _finish_page(page: ParsedPage, *, scanned_check: bool) -> ParsedPage:
    text = page.text
    page.needs_ocr = scanned_check and len(text) < MIN_TEXT_CHARS_PER_PAGE
    if page.needs_ocr:
        page.blocks = []  # a few stray characters on a scan are noise, OCR will replace them
    page.language = guess_language(text)
    return page


def parse_pdf(data: bytes, max_pages: int) -> ParsedDocument:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")  # some PDFs are "encrypted" with an empty password
            except Exception as exc:  # noqa: BLE001 - pypdf raises various types here
                raise ExtractionError("Password-protected PDFs are not supported.") from exc
            if not ok:
                raise ExtractionError("Password-protected PDFs are not supported.")
        count = len(reader.pages)
    except PdfReadError as exc:
        raise ExtractionError("The PDF is damaged or not a valid PDF.") from exc
    check_page_count(count, max_pages)

    pages = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            raw = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one bad page must not fail the document
            raw = ""
        box = page.mediabox
        p = ParsedPage(i, _paragraph_blocks(raw), width=float(box.width), height=float(box.height))
        pages.append(_finish_page(p, scanned_check=True))
    info = reader.metadata or {}
    meta = {k: str(info.get(f"/{k}")) for k in ("Title", "Author") if info.get(f"/{k}")}
    return ParsedDocument(pages, paginated=True, parser="basic", metadata=meta)


def check_page_count(count: int, max_pages: int) -> None:
    if count == 0:
        raise ExtractionError("The PDF has no pages.")
    if count > max_pages:
        raise ExtractionError(f"The PDF has {count} pages; the limit is {max_pages}.")


def parse_docx(data: bytes) -> ParsedDocument:
    import docx
    from docx.opc.exceptions import PackageNotFoundError
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        d = docx.Document(io.BytesIO(data))
    except (PackageNotFoundError, KeyError, ValueError) as exc:
        raise ExtractionError("The Word document is damaged or not a valid DOCX.") from exc

    blocks: list[Block] = []
    for item in d.iter_inner_content():
        if isinstance(item, Paragraph):
            text = normalize_text(item.text)
            if not text:
                continue
            style = (item.style.name if item.style is not None else "") or ""
            if style.lower().startswith("heading") or style == "Title":
                level = int(style.split()[-1]) if style.split()[-1].isdigit() else 0
                blocks.append(Block(BlockType.HEADING, text, level=level))
            elif "list" in style.lower():
                blocks.append(Block(BlockType.LIST_ITEM, text))
            else:
                blocks.append(Block(BlockType.PARAGRAPH, text))
        elif isinstance(item, Table):
            rows = [" | ".join(normalize_text(c.text) for c in row.cells) for row in item.rows]
            if any(r.strip(" |") for r in rows):
                blocks.append(Block(BlockType.TABLE, "\n".join(rows)))
    meta = {k: v for k, v in {"Title": d.core_properties.title}.items() if v}
    # DOCX has no fixed pagination: one logical page.
    page = _finish_page(ParsedPage(1, blocks), scanned_check=False)
    return ParsedDocument([page], paginated=False, parser="basic", metadata=meta)


def parse_txt(data: bytes) -> ParsedDocument:
    text, encoding = data.decode("latin-1"), "latin-1"
    for enc in ("utf-8-sig", "utf-16", "cp1256"):
        try:
            text, encoding = data.decode(enc), enc
            break
        except UnicodeDecodeError:
            continue
    # Form feeds mark page breaks in some exported text files.
    chunks = text.split("\f") if "\f" in text else [text]
    pages = [
        _finish_page(ParsedPage(i, _paragraph_blocks(c)), scanned_check=False)
        for i, c in enumerate(chunks, start=1)
    ]
    return ParsedDocument(
        pages, paginated="\f" in text, parser="basic", metadata={"encoding": encoding}
    )


def parse_image(data: bytes) -> ParsedDocument:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
    except (UnidentifiedImageError, OSError) as exc:
        raise ExtractionError("The image is damaged or not a valid PNG/JPEG.") from exc
    page = ParsedPage(1, [], width=float(width), height=float(height), needs_ocr=True)
    return ParsedDocument([page], paginated=True, parser="basic")


def parse(file_type: str, data: bytes, *, max_pages: int) -> ParsedDocument:
    if file_type == "pdf":
        return parse_pdf(data, max_pages)
    if file_type == "docx":
        return parse_docx(data)
    if file_type == "txt":
        return parse_txt(data)
    if file_type in {"png", "jpeg"}:
        return parse_image(data)
    raise ExtractionError("Unsupported file type.")
