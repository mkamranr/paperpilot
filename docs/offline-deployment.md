# Offline (air-gapped) deployment

1. On an internet-connected machine with the repository: `scripts/offline-build.sh`.
   This builds the app images, pulls third-party images and writes
   `paperpilot-offline-<version>.tar.gz` (images + compose files + docs + checksums).
2. Before step 1, run `scripts/download-models.sh` (BGE-M3, BGE reranker, Docling, optionally
   PaddleOCR). The bundle includes `models.tar`; extract it next to `docker-compose.yml`. All
   model loading uses local paths with `HF_HUB_OFFLINE=1`; the LLM (Milestone 4) is pulled into
   Ollama/vLLM separately.
3. Transfer the bundle; on the target extract it and run `./offline-install.sh` — it verifies
   every file against `SHA256SUMS`, loads the images, extracts the models, restores the Ollama
   volume (if included) and creates `.env` from the example.
4. Configure `.env` (see installation.md).
5. `docker compose --profile ai up -d` — nothing is downloaded at start-up.
6. `scripts/health-check.sh`, then `scripts/acceptance.sh --server <url>` (docs/acceptance.md).

ClamAV (`--profile av`) needs signature files: copy `main.cvd`, `daily.cvd` and
`bytecode.cvd` from a connected machine (or a private `cvdupdate` mirror) into the
`clamav-data` volume and refresh them regularly (docs/operations.md).

The frontend has no runtime dependency on CDNs, web fonts or analytics; Grafana's update checks
and Qdrant telemetry are disabled in `docker-compose.yml`.
