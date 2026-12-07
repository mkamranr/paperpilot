#!/usr/bin/env bash
# Downloads all model weights into ./models (or $MODELS_PATH) on an internet-connected machine.
# The running system never downloads anything; copy this folder to offline servers.
#
#   pip install "huggingface_hub[cli]" docling      # tools only
#   scripts/download-models.sh [--with-paddle]
#
# Licences: BGE-M3 and BGE reranker (MIT), Docling models (see their model cards),
# PaddleOCR models (Apache-2.0). Review before redistribution.
set -euo pipefail
OUT="${MODELS_PATH:-$(cd "$(dirname "$0")/.." && pwd)/models}"
mkdir -p "$OUT"

echo "== BGE-M3 embeddings -> $OUT/bge-m3"
huggingface-cli download BAAI/bge-m3 --local-dir "$OUT/bge-m3" \
  --include "*.json" "*.safetensors" "*.model" "sparse_linear.pt" "colbert_linear.pt" "*.txt"

echo "== BGE reranker v2 m3 (used from Milestone 4) -> $OUT/bge-reranker-v2-m3"
huggingface-cli download BAAI/bge-reranker-v2-m3 --local-dir "$OUT/bge-reranker-v2-m3" \
  --include "*.json" "*.safetensors" "*.model" "*.txt"

echo "== Docling layout + table models -> $OUT/docling"
docling-tools models download -o "$OUT/docling"

if [[ "${1:-}" == "--with-paddle" ]]; then
  echo "== PaddleOCR detection + Arabic recognition -> $OUT/paddleocr/{det,rec}"
  # Model names differ between PaddleOCR releases; check `paddleocr --help` / the PaddleOCR docs
  # for the Arabic recognition model of your installed version and adjust REC_MODEL.
  DET_MODEL="${DET_MODEL:-PP-OCRv5_server_det}"
  REC_MODEL="${REC_MODEL:-arabic_PP-OCRv5_mobile_rec}"
  python - "$OUT/paddleocr" "$DET_MODEL" "$REC_MODEL" <<'PY'
import shutil, sys
from pathlib import Path
from paddleocr import TextDetection, TextRecognition
out, det, rec = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
for kind, cls, name in (("det", TextDetection, det), ("rec", TextRecognition, rec)):
    model = cls(model_name=name)          # downloads into the PaddleX cache
    src = Path.home() / ".paddlex" / "official_models" / name
    dst = out / kind
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    print(f"{name} -> {dst}")
PY
fi

( cd "$OUT" && find . -type f -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
du -sh "$OUT"/*
echo "Done. Mount this folder at /models (MODELS_PATH in .env)."
