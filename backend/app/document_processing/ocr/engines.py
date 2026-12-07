"""OCR engines behind one interface (spec §6.3 OCRProvider).

OCR_ENGINE=auto uses PaddleOCR when it is installed and its models are present locally, otherwise
Tesseract when the binary and the requested language packs are installed, otherwise none (pages
stay flagged `needs_ocr`; nothing is invented). Models are never downloaded at runtime.

Bounding boxes are returned in PDF points (1/72 inch), top-left origin, so they line up with the
viewer regardless of the DPI used for OCR.
"""

import csv
import io
import os
import shutil
import statistics
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.normalization.text import normalize_text
from app.document_processing.types import Block, BlockType

log = get_logger(__name__)

_TESSERACT_LANG = {"ar": "ara", "en": "eng", "fr": "fra"}


@dataclass
class OCRPageResult:
    blocks: list[Block]
    confidence: float | None  # mean word/line confidence 0..1
    engine: str


class OCREngine(Protocol):
    name: str

    def recognize(self, image: Image.Image, points_per_pixel: float) -> OCRPageResult: ...


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


# --------------------------------------------------------------------------- Tesseract
class TesseractEngine:
    name = "tesseract"

    def __init__(self, cmd: str, languages: list[str]) -> None:
        self.cmd = cmd
        self.lang = "+".join(_TESSERACT_LANG.get(lang, lang) for lang in languages)

    @staticmethod
    def available(cmd: str, languages: list[str]) -> bool:
        if not shutil.which(cmd):
            return False
        try:
            out = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [cmd, "--list-langs"], capture_output=True, text=True, timeout=10, check=False
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        installed = set(out.split())
        return all(_TESSERACT_LANG.get(lang, lang) in installed for lang in languages)

    def recognize(self, image: Image.Image, points_per_pixel: float) -> OCRPageResult:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        proc = subprocess.run(  # noqa: S603
            [self.cmd, "stdin", "stdout", "-l", self.lang, "--psm", "3", "tsv"],
            input=buf.getvalue(),
            capture_output=True,
            timeout=300,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError("tesseract failed")
        rows = csv.DictReader(
            io.StringIO(proc.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE
        )

        # Group words -> lines -> paragraphs, in Tesseract's reading order.
        paragraphs: dict[tuple, dict] = {}
        for r in rows:
            text = (r.get("text") or "").strip()
            conf = float(r.get("conf") or -1)
            if r.get("level") != "5" or not text or conf < 0:
                continue
            key = (int(r["block_num"]), int(r["par_num"]))
            para = paragraphs.setdefault(key, {"lines": {}, "confs": [], "box": None})
            para["lines"].setdefault(int(r["line_num"]), []).append(text)
            para["confs"].append(conf / 100)
            left, top = int(r["left"]), int(r["top"])
            right, bottom = left + int(r["width"]), top + int(r["height"])
            b = para["box"]
            para["box"] = (
                (left, top, right, bottom)
                if b is None
                else (min(b[0], left), min(b[1], top), max(b[2], right), max(b[3], bottom))
            )

        blocks: list[Block] = []
        all_confs: list[float] = []
        for key in sorted(paragraphs):
            para = paragraphs[key]
            text = normalize_text(
                "\n".join(" ".join(ws) for _, ws in sorted(para["lines"].items()))
            )
            if not text:
                continue
            box = tuple(round(v * points_per_pixel, 1) for v in para["box"])
            blocks.append(
                Block(
                    BlockType.PARAGRAPH,
                    text,
                    bbox=box,
                    confidence=_mean(para["confs"]),  # type: ignore[arg-type]
                    source="ocr",
                )
            )
            all_confs.extend(para["confs"])
        return OCRPageResult(blocks, _mean(all_confs), self.name)


# --------------------------------------------------------------------------- PaddleOCR
class PaddleOCREngine:
    """PaddleOCR 3.x. Expects local model folders under PADDLEOCR_MODEL_DIR:
    det/ (text detection) and rec/ (recognition; use the Arabic model for ar+en documents).
    Validated with scripts/eval/ocr_benchmark.py on the target machine."""

    name = "paddleocr"

    def __init__(self, model_dir: Path) -> None:
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR

        self.ocr = PaddleOCR(
            text_detection_model_dir=str(model_dir / "det"),
            text_recognition_model_dir=str(model_dir / "rec"),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )

    @staticmethod
    def available(model_dir: Path) -> bool:
        try:
            import paddleocr  # noqa: F401
        except ImportError:
            return False
        return (model_dir / "det").is_dir() and (model_dir / "rec").is_dir()

    def recognize(self, image: Image.Image, points_per_pixel: float) -> OCRPageResult:
        import numpy as np

        results: Any = self.ocr.predict(np.array(image.convert("RGB")))
        lines: list[tuple[float, float, str, float, tuple]] = []
        for res in results or []:
            texts, scores, polys = res["rec_texts"], res["rec_scores"], res["rec_polys"]
            for text, score, poly in zip(texts, scores, polys, strict=False):
                text = normalize_text(text)
                if not text:
                    continue
                xs, ys = [float(p[0]) for p in poly], [float(p[1]) for p in poly]
                box = (min(xs), min(ys), max(xs), max(ys))
                lines.append((box[1], box[3], text, float(score), box))
        lines.sort(key=lambda x: (round(x[0] / 10), -x[4][2]))  # top-to-bottom; RTL within a row

        # Merge consecutive lines into paragraphs when the vertical gap is small.
        blocks: list[Block] = []
        confs: list[float] = []
        current: list[tuple] = []

        def flush() -> None:
            if not current:
                return
            box = (
                min(c[4][0] for c in current),
                min(c[4][1] for c in current),
                max(c[4][2] for c in current),
                max(c[4][3] for c in current),
            )
            blocks.append(
                Block(
                    BlockType.PARAGRAPH,
                    "\n".join(c[2] for c in current),
                    bbox=tuple(round(v * points_per_pixel, 1) for v in box),  # type: ignore[arg-type]
                    confidence=_mean([c[3] for c in current]),
                    source="ocr",
                )
            )
            current.clear()

        for line in lines:
            if current:
                prev = current[-1]
                height = max(prev[1] - prev[0], 1)
                if line[0] - prev[1] > height * 0.8:
                    flush()
            current.append(line)
            confs.append(line[3])
        flush()
        return OCRPageResult(blocks, _mean(confs), self.name)


# --------------------------------------------------------------------------- selection
@lru_cache(maxsize=1)
def get_engine() -> OCREngine | None:
    s = get_settings()
    paddle_dir = Path(s.model_path(s.paddleocr_model_dir, "paddleocr"))
    choice = s.ocr_engine
    if choice in ("auto", "paddleocr") and PaddleOCREngine.available(paddle_dir):
        try:
            return PaddleOCREngine(paddle_dir)
        except Exception:  # noqa: BLE001
            log.exception("paddleocr_init_failed")
            if choice == "paddleocr":
                raise
    if choice == "paddleocr":
        raise RuntimeError(f"OCR_ENGINE=paddleocr but models are missing in {paddle_dir}")
    if choice in ("auto", "tesseract") and TesseractEngine.available(
        s.tesseract_cmd, s.ocr_languages
    ):
        return TesseractEngine(s.tesseract_cmd, s.ocr_languages)
    if choice == "tesseract":
        raise RuntimeError("OCR_ENGINE=tesseract but tesseract or its language packs are missing")
    return None


def status() -> dict:
    s = get_settings()
    paddle_dir = Path(s.model_path(s.paddleocr_model_dir, "paddleocr"))
    try:
        engine = get_engine()
        selected = engine.name if engine else None
    except RuntimeError:
        selected = None
    return {
        "mode": s.ocr_engine,
        "selected": selected,
        "languages": s.ocr_languages,
        "paddleocr_available": PaddleOCREngine.available(paddle_dir),
        "tesseract_available": TesseractEngine.available(s.tesseract_cmd, s.ocr_languages),
    }
