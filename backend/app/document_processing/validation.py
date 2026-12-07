"""Upload validation: detect the real file type from its bytes (never trust the extension or the
browser's Content-Type), check it matches the extension, and sanitise the display filename."""

import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import AppError


class UnsupportedFileError(AppError):
    status_code = 415
    code = "unsupported_file"
    message = "This file type is not supported. Upload PDF, DOCX, TXT, PNG or JPG files."


class InvalidFileError(AppError):
    status_code = 422
    code = "invalid_file"
    message = "The file could not be read."


class FileTooLargeError(AppError):
    status_code = 413
    code = "file_too_large"
    message = "The file is too large."


@dataclass(frozen=True)
class FileKind:
    file_type: str
    mime_type: str
    extensions: tuple[str, ...]


PDF = FileKind("pdf", "application/pdf", (".pdf",))
DOCX = FileKind(
    "docx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    (".docx",),
)
TXT = FileKind("txt", "text/plain", (".txt", ".text", ".md"))
PNG = FileKind("png", "image/png", (".png",))
JPEG = FileKind("jpeg", "image/jpeg", (".jpg", ".jpeg"))

SUPPORTED = (PDF, DOCX, TXT, PNG, JPEG)
ACCEPTED_EXTENSIONS = sorted({e for k in SUPPORTED for e in k.extensions})


def _looks_like_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    if head.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):  # BOMs
        return True
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        # The sample may cut a multi-byte character at the end.
        return exc.start >= len(head) - 3


def sniff(path: Path) -> FileKind | None:
    with path.open("rb") as f:
        head = f.read(8192)
    if head.startswith(b"%PDF-") or (b"%PDF-" in head[:1024]):
        return PDF
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if head.startswith(b"\xff\xd8\xff"):
        return JPEG
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
        except zipfile.BadZipFile:
            return None
        if "[Content_Types].xml" in names and "word/document.xml" in names:
            return DOCX
        return None
    if head and _looks_like_text(head):
        return TXT
    return None


def validate_file(path: Path, filename: str) -> FileKind:
    if path.stat().st_size == 0:
        raise InvalidFileError("The file is empty.")
    kind = sniff(path)
    if kind is None:
        raise UnsupportedFileError()
    ext = Path(filename).suffix.lower()
    if ext and ext not in kind.extensions:
        raise InvalidFileError(
            f"The file's content does not match its extension ({ext}).", code="type_mismatch"
        )
    if kind is DOCX:
        _check_zip_bomb(path)
    return kind


def _check_zip_bomb(path: Path, max_ratio: int = 100, max_total: int = 500 * 1024 * 1024) -> None:
    with zipfile.ZipFile(path) as z:
        total = sum(i.file_size for i in z.infolist())
        compressed = sum(i.compress_size for i in z.infolist()) or 1
    if total > max_total or total / compressed > max_ratio:
        raise InvalidFileError("The document's compressed content is suspicious.")


_UNSAFE = re.compile(r"[\x00-\x1f\x7f<>:\"/\\|?*]")


def sanitize_filename(name: str | None, fallback_ext: str = "") -> str:
    """Display name only (storage keys are UUIDs). Keeps Arabic and other scripts."""
    name = unicodedata.normalize("NFC", name or "")
    name = name.replace("\\", "/").split("/")[-1]  # drop any path component
    name = _UNSAFE.sub("_", name).strip(" .")
    if not name:
        name = f"document{fallback_ext}"
    if len(name) > 200:
        stem, ext = Path(name).stem, Path(name).suffix[:16]
        name = stem[: 200 - len(ext)] + ext
    return name
