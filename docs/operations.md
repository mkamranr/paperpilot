# Operations guide

For administrators running PaperPilot with Docker Compose. Installation is in
installation.md, air-gapped installs in offline-deployment.md.

## Daily checks

- **Administration → Overview**: users, documents, storage, waiting and failed jobs, malware
  scanner state. Failed jobs can be retried under **Jobs**.
- **Grafana** (`http://127.0.0.1:3000`, folder *PaperPilot*): API rate/errors/latency, queue
  depth, job durations and failures, pages processed, LLM latency and time to first token,
  retrieval latency, quota rejections, malware scans, retention deletions, GPU (if
  dcgm-exporter is configured).
- **Prometheus alerts** (`infrastructure/prometheus/alerts.yml`): API down, 5xx > 5 %,
  p95 of non-AI routes > 2 s, queue backlog > 100, > 5 failed jobs/hour, dead jobs, LLM errors,
  malware found, scanner unreachable. Wire Alertmanager to your mail/chat if you want
  notifications (not included, to keep the stack offline-friendly).
- `scripts/health-check.sh` — liveness, readiness, and that admin-only/internal endpoints are
  not public.

## Quotas and rate limits

Workspace defaults come from `.env` (`QUOTA_*`) and can be changed by an admin in
**Administration → Settings** (stored in the database, effective immediately). Per-user
overrides: **Administration → Users → Quota**. 0 or empty = unlimited.

| Limit | Counts | Resets |
|---|---|---|
| Storage (MB) | original files of non-deleted documents | — |
| Documents | non-deleted documents | — |
| Pages per month | pages processed (incl. OCR) | 1st of the month, UTC |
| AI requests per day | chat questions, summaries, comparisons, translation checks, extractions | midnight UTC |

Users see their meters in **Settings → Usage** and get a clear message (HTTP 429,
`quota_exceeded`) when a limit is reached. Per-minute rate limits:
`RATE_LIMIT_UPLOAD_PER_MINUTE`, `RATE_LIMIT_AI_PER_MINUTE`, `RATE_LIMIT_EXPORT_PER_MINUTE`,
plus sign-in limits (`RATE_LIMIT_AUTH_PER_MINUTE`).

## Retention

Off by default. In **Administration → Settings → Data retention** set:

- *Delete documents after N days*: older documents go through the normal deletion workflow
  (file, pages, chunks, vectors, comparisons, translation checks, extractions, summaries).
  Users see the policy on their Documents page and in Settings.
- *Delete audit events after N days* (minimum 30).

The scheduler runs the sweep hourly in batches of 500 (`retention.sweep`); run one pass by
hand with `docker compose exec backend python -m app.cli retention-sweep`. Every pass that
deletes documents writes a `retention.deleted` audit event.

## Malware scanning

```bash
# .env
MALWARE_SCANNER=clamav
docker compose --profile av up -d
```

Uploads are streamed to clamd before storage. Infected files are rejected (`malware_detected`)
and audited (`upload.malware_detected`, signature name only). While the scanner is
unreachable, uploads are refused (`MALWARE_SCAN_FAIL_CLOSED=true`, default) — set false to
accept with a warning instead. ClamAV needs ~1.5 GB RAM and up-to-date signatures:
online it runs `freshclam`; offline, run a private mirror (`cvdupdate`) or copy
`main.cvd`, `daily.cvd`, `bytecode.cvd` into the `clamav-data` volume regularly.

## Sensitive information

Processing flags payment cards (Luhn-checked), IBANs (checksum), Emirates IDs, passport
numbers, email addresses and phone numbers. Only counts and page numbers are stored and shown
as a warning on the document — never the values. Nothing is removed from the document.

## Backups

`scripts/backup.sh` (no downtime) writes `backups/<UTC timestamp>/`:

| File | How | Consistency |
|---|---|---|
| `postgres.dump` | `pg_dump -Fc` | transactional snapshot |
| `qdrant.snapshot` | collection snapshot via the Qdrant API (`app.cli qdrant-snapshot`) | consistent |
| `document-data.tar.gz` | the document volume | objects are write-once |
| `schema-version.txt`, `SHA256SUMS` | | |

It keeps the last `BACKUP_KEEP` (14) backups. Schedule it with cron/systemd, e.g. nightly, and
copy `backups/` off the host. **`.env` is not in the backup** — store it separately (it holds
the secrets). With MinIO (`--profile s3`) back up the bucket with `mc mirror` instead of the
volume.

Small inconsistencies between the three parts (a document uploaded or deleted while the backup
runs) are safe: search results are always re-checked against PostgreSQL, and missing vectors
are rebuilt with **Administration → Re-index**.

### Restore

```bash
scripts/restore.sh backups/20261130T020000Z        # asks you to type 'restore'
```

Verifies checksums, stops the app containers, restores PostgreSQL, documents and the Qdrant
collection, and starts the stack (migrations run on start, so restoring into a newer version
works). Then run `scripts/health-check.sh` and open a few documents.

### Restore drill (do this quarterly)

1. Restore the latest backup on a spare host or VM with the same `.env`.
2. Sign in, open three documents, ask a question, run a search, download a report.
3. Compare counts: `select count(*) from documents where deleted_at is null` and the Qdrant
   collection's point count (Administration → Overview / Qdrant dashboard).
4. Record date, backup size and restore time below.

| Date | Where | Backup size | Restore time | Result |
|---|---|---|---|---|
| 30 Nov 2026 | dev sandbox, PostgreSQL only (`pg_dump` → `pg_restore` into a new database) | 0.2 MB | < 1 s | row counts identical (users, documents, chunks, extractions, schema 0007) |

The Qdrant snapshot/restore commands are covered by a test against a mocked Qdrant API; run
the full drill on the server before go-live.

## Upgrades

1. Read the release notes / `docs/milestones.md` for breaking changes.
2. `scripts/backup.sh`
3. `git pull` (or load the new offline bundle), then `docker compose build` (online) or
   `docker load < images.tar.gz` (offline).
4. `docker compose up -d` — the `migrate` service applies database migrations before the API
   starts; workers pick up the new code.
5. If the release changes the embedding model: Administration → Re-index.
6. `scripts/health-check.sh`.

Rolling back: restore the backup taken in step 2 with the previous images (migrations are
forward-only in production).

## Encryption at rest

PaperPilot doesn't encrypt files itself. Put the Docker volumes (`document-data`,
`postgres-data`, `qdrant-data`, `backups/`) on encrypted storage: LUKS/dm-crypt on Linux,
encrypted EBS/managed disks in a cloud, or an encrypted S3 bucket (SSE) with MinIO/S3.

## TLS

Terminate TLS in front of the `nginx` container (your load balancer, Caddy, or nginx with
certificates) and add `Strict-Transport-Security: max-age=31536000; includeSubDomains` there.
Keep `COOKIE_SECURE=true`.
