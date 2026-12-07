# Installation

## 1. Configure

```bash
cp .env.example .env
```

Set at minimum `APP_SECRET_KEY` (32+ random characters), `INFERENCE_API_KEY`, `POSTGRES_PASSWORD`,
`GRAFANA_ADMIN_PASSWORD`, and `APP_BASE_URL` (the URL
users open). The backend refuses to start in production with a default or short secret.

## 2. Download models (once, needs internet)

```bash
pip install "huggingface_hub[cli]" docling
scripts/download-models.sh            # add --with-paddle for PaddleOCR (and set WITH_PADDLE=true)
```

This fills `./models` (≈4–5 GB). Without it the stack still starts, but search indexing waits
for the inference service and PDFs use the basic parser (see models.md).

## 3. Start

```bash
docker compose up -d --build
```

The one-shot `migrate` service applies database migrations before `backend`, `worker` and
`scheduler` start.

## 4. Create the first administrator

```bash
docker compose run --rm -e PAPERPILOT_ADMIN_PASSWORD backend \
  python -m app.cli create-admin --email admin@example.org --name "Admin"
```

(If `PAPERPILOT_ADMIN_PASSWORD` isn't set you'll be prompted.) Running it for an existing email
promotes that user.

## 5. Verify

```bash
scripts/health-check.sh
```

## HTTPS

Put TLS in front of the `nginx` service (corporate load balancer, or add a `listen 443 ssl`
block with your certificates to `infrastructure/nginx/nginx.conf`). Keep `COOKIE_SECURE=true`.
Browsers accept Secure cookies on `http://localhost`, so local testing works without TLS.

## File storage

By default uploaded files live on the `document-data` Docker volume (`STORAGE_BACKEND=local`).
To use an S3-compatible store instead, set `STORAGE_BACKEND=s3`, `S3_ENDPOINT_URL`,
`S3_ACCESS_KEY`, `S3_SECRET_KEY` and `S3_BUCKET` (created on start-up if missing). A MinIO
service is included behind `--profile s3`. Switching backends does not migrate existing files.

Limits: `MAX_UPLOAD_SIZE_MB` (default 100), `MAX_PAGES_PER_DOCUMENT` (500),
`MAX_FILES_PER_UPLOAD` (20), `MAX_CONCURRENT_PROCESSING_PER_USER` (10).

## Email

Optional. Without SMTP, leave `REQUIRE_EMAIL_VERIFICATION=false`; password resets can be done by
an administrator (CLI) until SMTP is configured.

## Ports

Only nginx (`HTTP_PORT`, default 8080) is exposed. Grafana (3000), the optional MinIO console (9001) and
Mailpit (8025) bind to 127.0.0.1 only.

## Upgrades

```bash
scripts/backup.sh
git pull            # or unpack the new release
docker compose up -d --build   # migrate runs automatically
```

## Backup and restore

`scripts/backup.sh` writes PostgreSQL, Qdrant and object-storage backups with checksums to
`backups/<timestamp>/`. `scripts/restore.sh backups/<timestamp>` restores (destructive, asks for
confirmation).
