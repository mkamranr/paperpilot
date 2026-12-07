#!/usr/bin/env bash
# Installs an offline bundle on an air-gapped host. Run inside the extracted bundle directory:
#   tar xzf paperpilot-offline-<version>.tar.gz && cd paperpilot-offline-<version>
#   ./offline-install.sh
set -euo pipefail
echo "Verifying checksums..."
sha256sum -c --quiet SHA256SUMS || { echo "Bundle is damaged - copy it again." >&2; exit 1; }
echo "Loading images (several minutes)..."
gunzip -c images.tar.gz | docker load
if [ -f models.tar ]; then
  echo "Extracting models..."
  tar xf models.tar
fi
if [ -f ollama-data.tar ]; then
  echo "Restoring the LLM weights into the ollama-data volume..."
  docker volume create paperpilot_ollama-data >/dev/null
  docker run --rm -v paperpilot_ollama-data:/data -v "$PWD:/in:ro" alpine:3.20 \
    tar xf /in/ollama-data.tar -C /data
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env - set every 'change-me' value, then run: docker compose --profile ai up -d"
else
  echo "Existing .env kept. Start with: docker compose --profile ai up -d"
fi
echo "Then: scripts/health-check.sh"
