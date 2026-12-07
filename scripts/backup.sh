#!/usr/bin/env bash
# Backs up PostgreSQL, the Qdrant collection and stored documents to ./backups/<timestamp>/.
# Run from the repository root while the stack is running (no downtime).
#   - PostgreSQL: pg_dump (consistent snapshot)
#   - Qdrant: collection snapshot through its API (consistent)
#   - Documents: the document-data volume (objects are immutable once written)
# With --profile s3 (MinIO) back up the bucket with your S3 tooling instead (docs/operations.md).
# .env holds the secrets and is NOT included: keep a copy of it somewhere safe and separate.
set -euo pipefail
set -a; [ -f .env ] && . ./.env; set +a
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
OUT="${BACKUP_DIR:-backups}/$STAMP"
mkdir -p "$OUT"
echo "PostgreSQL..."
docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-paperpilot}" -d "${POSTGRES_DB:-paperpilot}" -Fc > "$OUT/postgres.dump"
echo "Qdrant snapshot..."
if docker compose exec -T backend python -m app.cli qdrant-snapshot > "$OUT/qdrant.snapshot"; then :; else
  code=$?; rm -f "$OUT/qdrant.snapshot"
  [ "$code" = 3 ] && echo "  (no collection yet - skipped)" || { echo "Qdrant snapshot failed" >&2; exit 1; }
fi
echo "Documents..."
docker run --rm -v "paperpilot_document-data:/data:ro" -v "$PWD/$OUT:/backup" alpine:3.20 \
  tar czf /backup/document-data.tar.gz -C /data .
docker compose exec -T postgres psql -U "${POSTGRES_USER:-paperpilot}" -d "${POSTGRES_DB:-paperpilot}" -Atc \
  "select version_num from alembic_version" > "$OUT/schema-version.txt"
( cd "$OUT" && sha256sum * > SHA256SUMS )
echo "Backup written to $OUT ($(du -sh "$OUT" | cut -f1))"
# Keep the last N backups (BACKUP_KEEP, default 14).
ls -1d "${BACKUP_DIR:-backups}"/*/ 2>/dev/null | sort | head -n -"${BACKUP_KEEP:-14}" | xargs -r rm -rf
