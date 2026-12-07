"""Parser selection (PARSER=auto|docling|basic).

auto: Docling for DOCX when installed; Docling for PDF when installed AND its models are present;
otherwise the basic parser. A Docling runtime failure on a file falls back to basic, so
processing never stops because of the layout engine.
"""

from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.parsers import basic, docling_parser
from app.document_processing.parsers.basic import ExtractionError
from app.document_processing.types import ParsedDocument

log = get_logger(__name__)


def parse(file_type: str, data: bytes, *, max_pages: int) -> ParsedDocument:
    mode = get_settings().parser
    use_docling = False
    if mode != "basic":
        if file_type == "docx":
            use_docling = docling_parser.installed()
        elif file_type == "pdf":
            use_docling = docling_parser.pdf_available()
        if mode == "docling" and file_type in {"pdf", "docx"} and not use_docling:
            raise RuntimeError(
                "PARSER=docling but Docling or its models are not installed "
                f"(expected at {docling_parser.artifacts_path()})."
            )

    if use_docling:
        try:
            if file_type == "pdf":
                return docling_parser.parse_pdf(data, max_pages)
            return docling_parser.parse_docx(data)
        except ExtractionError:
            if mode == "docling":
                raise
            log.warning("docling_failed_falling_back", file_type=file_type)
    return basic.parse(file_type, data, max_pages=max_pages)


def status() -> dict:
    return {
        "mode": get_settings().parser,
        "docling_installed": docling_parser.installed(),
        "docling_pdf_models": docling_parser.pdf_available(),
        "docling_models_path": str(docling_parser.artifacts_path()),
    }


__all__ = ["ExtractionError", "parse", "status"]
