#!/usr/bin/env bash
# Builds an offline bundle (all images) on an internet-connected machine.
# Includes ./models (run scripts/download-models.sh first).
set -euo pipefail
VERSION="${PAPERPILOT_VERSION:-dev}"
OUT="paperpilot-offline-$VERSION"
mkdir -p "$OUT"
docker compose --profile ai --profile av --profile dev build
docker compose --profile ai --profile av --profile dev pull --ignore-buildable
IMAGES=$(docker compose --profile ai --profile av --profile dev config --images | sort -u)
echo "$IMAGES" > "$OUT/images.txt"
docker save $IMAGES | gzip > "$OUT/images.tar.gz"
cp -r docker-compose.yml .env.example infrastructure scripts docs README.md LICENSE "$OUT/"
if [ -d models ] && [ -n "$(ls -A models)" ]; then
  tar cf "$OUT/models.tar" models
else
  echo "WARNING: ./models is empty - run scripts/download-models.sh or search/OCR won't work offline." >&2
fi
# LLM weights pulled into Ollama (docker compose exec ollama ollama pull qwen3:8b)
if docker volume inspect paperpilot_ollama-data >/dev/null 2>&1; then
  docker run --rm -v paperpilot_ollama-data:/data:ro -v "$PWD/$OUT:/out" alpine:3.20 \
    tar cf /out/ollama-data.tar -C /data .
else
  echo "NOTE: no Ollama volume found - pull the LLM before building the bundle (docs/models.md)." >&2
fi
cp scripts/offline-install.sh "$OUT/"
( cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
tar czf "$OUT.tar.gz" "$OUT"
echo "Bundle: $OUT.tar.gz  (on the target: docker load < images.tar.gz)"
