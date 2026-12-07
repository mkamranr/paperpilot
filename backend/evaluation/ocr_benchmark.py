"""OCR benchmark: character and word error rates per engine, language and scan quality.

    python -m evaluation.ocr_benchmark [--data evaluation/data] [--engines tesseract,paddleocr]

Runs every engine that is installed (PaddleOCR needs its models under MODELS_DIR). Also reads
evaluation/data/real/ocr/*.png|.jpg with matching .txt ground truth if present.
Use the results to choose OCR_ENGINE; record them in docs/evaluation.md.
"""

import argparse
import json
import statistics
import time
from pathlib import Path

from PIL import Image

from app.core.config import get_settings
from app.document_processing.ocr.engines import OCREngine, PaddleOCREngine, TesseractEngine
from evaluation.metrics import cer, wer


def engines(names: list[str]) -> list[OCREngine]:
    s = get_settings()
    found: list[OCREngine] = []
    if "tesseract" in names and TesseractEngine.available(s.tesseract_cmd, s.ocr_languages):
        found.append(TesseractEngine(s.tesseract_cmd, s.ocr_languages))
    paddle_dir = Path(s.model_path(s.paddleocr_model_dir, "paddleocr"))
    if "paddleocr" in names and PaddleOCREngine.available(paddle_dir):
        found.append(PaddleOCREngine(paddle_dir))
    return found


def samples(data: Path) -> list[tuple[str, Path, str]]:
    out = []
    for folder in (data / "ocr", data / "real" / "ocr"):
        if not folder.is_dir():
            continue
        for img in sorted(folder.iterdir()):
            if img.suffix.lower() in {".png", ".jpg", ".jpeg"}:
                truth = img.with_suffix(".txt")
                if truth.exists():
                    out.append((img.stem, img, truth.read_text("utf-8")))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).parent / "data"))
    ap.add_argument("--engines", default="tesseract,paddleocr")
    ap.add_argument("--json", help="write raw results here")
    args = ap.parse_args()

    found = engines(args.engines.split(","))
    if not found:
        raise SystemExit("No OCR engine available.")
    rows = []
    for engine in found:
        for name, path, truth in samples(Path(args.data)):
            image = Image.open(path).convert("L")
            t0 = time.perf_counter()
            result = engine.recognize(image, 1.0)
            secs = time.perf_counter() - t0
            text = "\n".join(b.text for b in result.blocks)
            rows.append(
                {
                    "engine": engine.name,
                    "sample": name,
                    "cer": round(cer(truth, text), 4),
                    "wer": round(wer(truth, text), 4),
                    "confidence": result.confidence,
                    "seconds": round(secs, 2),
                }
            )

    print(f"{'engine':10} {'sample':14} {'CER':>6} {'WER':>6} {'conf':>6} {'sec':>5}")
    for r in rows:
        conf = f"{r['confidence']:.2f}" if r["confidence"] is not None else "  -  "
        print(
            f"{r['engine']:10} {r['sample']:14} {r['cer']:6.3f} {r['wer']:6.3f} {conf:>6} "
            f"{r['seconds']:5.1f}"
        )
    print()
    for engine in {r["engine"] for r in rows}:
        for lang in ("en", "ar", "mixed"):
            sel = [r for r in rows if r["engine"] == engine and r["sample"].startswith(lang)]
            if sel:
                print(
                    f"{engine:10} {lang:6} mean CER {statistics.fmean(r['cer'] for r in sel):.3f}"
                    f"  mean WER {statistics.fmean(r['wer'] for r in sel):.3f}  (n={len(sel)})"
                )
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2), "utf-8")


if __name__ == "__main__":
    main()
