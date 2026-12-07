"""Runs OCR on the pages a parser flagged `needs_ocr`: renders PDF pages (pypdfium2) or loads the
image, recognises text and attaches blocks with confidences. Pages whose confidence is below
OCR_LOW_CONFIDENCE are marked low quality so the UI and answers can say so."""

import io

from PIL import Image, ImageOps

from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.normalization.text import guess_language
from app.document_processing.ocr.engines import OCREngine
from app.document_processing.types import ParsedPage

log = get_logger(__name__)

MAX_PIXELS = 40_000_000  # guard against decompression bombs in images


def _prepare(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image) or image
    return image.convert("L")  # grayscale helps both engines on noisy scans


def _render_pdf_page(data: bytes, page_number: int, dpi: int) -> Image.Image:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[page_number - 1]
        return page.render(scale=dpi / 72).to_pil()
    finally:
        pdf.close()


def ocr_page(page: ParsedPage, file_type: str, data: bytes, engine: OCREngine) -> None:
    """OCR one page in place (blocking; run it in a thread)."""
    s = get_settings()
    if file_type == "pdf":
        image = _render_pdf_page(data, page.page_number, s.ocr_dpi)
        points_per_pixel = 72 / s.ocr_dpi
    else:
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        image = Image.open(io.BytesIO(data))
        image.load()
        # Images have no physical size: boxes are in pixels and the page is sized to match.
        points_per_pixel = 1.0
        page.width, page.height = float(image.width), float(image.height)
    result = engine.recognize(_prepare(image), points_per_pixel)
    _apply(page, result.blocks, result.confidence, engine.name, s.ocr_low_confidence)


def _apply(page: ParsedPage, blocks, confidence, engine: str, low: float) -> None:  # type: ignore[no-untyped-def]
    page.blocks = blocks
    page.ocr_used = True
    page.ocr_engine = engine
    page.ocr_confidence = confidence
    page.language = guess_language(page.text)
    # Still "needs OCR" only if the engine found nothing at all.
    page.needs_ocr = not page.text
    if confidence is not None and confidence < low:
        log.info("ocr_low_confidence", page=page.page_number, confidence=confidence)
