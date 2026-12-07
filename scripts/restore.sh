#!/usr/bin/env bash
# Restores a backup made by backup.sh. DESTRUCTIVE: replaces current data.
# Usage: scripts/restore.sh backups/<timestamp> [--yes]
# The restored stack must run the same or a newer PaperPilot version (migrations run on start).
set -euo pipefail
DIR="${1:?usage: restore.sh backups/<timestamp> [--yes]}"
set -a; [ -f .env ] && . ./.env; set +a
( cd "$DIR" && sha256sum -c --quiet SHA256SUMS ) || { echo "Checksum mismatch - backup damaged" >&2; exit 1; }
if [ "${2:-}" != "--yes" ]; then
  read -r -p "This replaces all current PaperPilot data. Type 'restore' to continue: " ok
  [ "$ok" = "restore" ] || { echo "Aborted."; exit 1; }
fi
docker compose stop backend worker scheduler frontend
echo "PostgreSQL..."
docker compose exec -T postgres pg_restore -U "${POSTGRES_USER:-paperpilot}" -d "${POSTGRES_DB:-paperpilot}" \
  --clean --if-exists --no-owner < "$DIR/postgres.dump"
echo "Documents..."
docker run --rm -v "paperpilot_document-data:/data" -v "$PWD/$DIR:/backup:ro" alpine:3.20 \
  sh -c "find /data -mindepth 1 -delete && tar xzf /backup/document-data.tar.gz -C /data"
if [ -f "$DIR/qdrant.snapshot" ]; then
  echo "Qdrant..."
  docker compose run --rm -T backend python -m app.cli qdrant-restore < "$DIR/qdrant.snapshot"
fi
docker compose up -d
echo "Restore complete. Check: scripts/health-check.sh"
echo "If vectors are missing or the embedding model changed: Administration -> Re-index."
