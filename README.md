<div align="center">

<img src="docs/assets/logo.svg" width="72" alt="PaperPilot logo">

# PaperPilot

**Private, self-hosted document intelligence for Arabic and English.**

Ask questions with page-level citations, compare contract versions, verify translations and
extract structured data, all on your own servers with no external AI service.

[![CI](https://github.com/mkamranr/paperpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/mkamranr/paperpilot/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/react-19-61DAFB?logo=react&logoColor=black)
![Docker Compose](https://img.shields.io/badge/deploy-docker%20compose-2496ED?logo=docker&logoColor=white)

[Features](#features) · [Screenshots](#screenshots) · [Quick start](#quick-start) ·
[Architecture](#architecture) · [Documentation](#documentation)

<img src="docs/screenshots/03-chat-citations.png" alt="Asking a question about a contract; the answer cites the page it comes from" width="100%">

</div>

## Why PaperPilot

- **Evidence first.** Every answer, summary sentence and extracted value links to its source
  page. Claims without a citation are flagged, and if the documents don't answer a question,
  PaperPilot says so.
- **Private by design.** It uses a local LLM (Ollama or vLLM) with local embeddings and OCR,
  sends no telemetry and works fully offline.
- **Built for Arabic and English.** It has a right-to-left interface, Arabic OCR,
  Arabic-aware search and cross-language checks.
- **Rules before AI.** Numbers, dates, currencies and obligations are checked with
  deterministic rules. The model explains the findings.

## Features

| | |
|---|---|
| **Documents** | Upload PDF, Word, text and image files. Processing runs in the background, and the app has a built-in PDF viewer. |
| **OCR & search** | Tesseract or PaddleOCR for scanned pages. Hybrid semantic and keyword search with BGE-M3. |
| **Chat** | Ask questions across one or more documents. Answers stream in, and each citation opens the source page. |
| **Comparison** | Aligns clauses between contract versions and ranks changes to amounts, dates and obligations by severity. |
| **Translation check** | Arabic ↔ English alignment that flags number, date and negation mismatches and omitted text. |
| **Extraction** | Templates for invoices, purchase orders, contracts and more, with every value verified against the source. Export to JSON, CSV or Excel. |
| **Security** | Argon2id passwords, CSRF protection, rate limits, tenant isolation, an audit log and ClamAV malware scanning. |
| **Operations** | Admin console, usage quotas, Prometheus and Grafana monitoring, backups and offline installation. |

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/screenshots/01-dashboard.png" alt="Dashboard"><br><sub><b>Dashboard</b></sub></td>
<td width="50%"><img src="docs/screenshots/06-comparison.png" alt="Comparison"><br><sub><b>Contract comparison</b></sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/07-translation-check.png" alt="Translation check"><br><sub><b>Translation check</b></sub></td>
<td><img src="docs/screenshots/08-extraction.png" alt="Extraction"><br><sub><b>Data extraction</b></sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/11-ar-chat.png" alt="Arabic chat"><br><sub><b>Arabic interface</b></sub></td>
<td><img src="docs/screenshots/10-admin.png" alt="Administration"><br><sub><b>Administration</b></sub></td>
</tr>
</table>

## Quick start

**Requirements:** Docker 24+ with Compose v2, at least 8 GB RAM (16 GB recommended) and about
15 GB of disk space.

```bash
git clone https://github.com/mkamranr/paperpilot.git && cd paperpilot
cp .env.example .env                 # replace every "change-me" value
scripts/download-models.sh           # one-time model download (~5 GB)

docker compose --profile ai up -d --build
docker compose exec ollama ollama pull qwen3:8b
docker compose run --rm backend python -m app.cli create-admin --email you@example.com
```

Open **http://localhost:8080** and sign in. You can try it with the files in
[`samples/`](samples/).

| Optional profile | Adds |
|---|---|
| `ai` | Ollama for the local LLM |
| `av` | ClamAV malware scanning of uploads |
| `s3` | MinIO object storage |
| `dev` | Mailpit for testing emails |

For production (TLS) and air-gapped setups, see [Installation](docs/installation.md) and
[Offline deployment](docs/offline-deployment.md).

## Architecture

```mermaid
flowchart LR
  U[Browser<br/>React · EN/AR] -->|HTTPS| N[nginx]
  N --> A[FastAPI]
  A --> P[(PostgreSQL)]
  A --> R[(Redis)]
  A --> Q[(Qdrant)]
  A --> S[(File storage<br/>volume or S3)]
  R --> W[Celery workers<br/>parse · OCR · index · compare<br/>translate · extract]
  W --> P & Q & S
  W --> I[Inference service<br/>BGE-M3 · reranker]
  A --> I
  A & W --> L[LLM<br/>Ollama / vLLM]
```

| Layer | Stack |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy, Alembic, Celery |
| AI | Ollama / vLLM, BGE-M3, BGE reranker, Docling, Tesseract / PaddleOCR |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, PDF.js |
| Data | PostgreSQL 16, Qdrant, Redis, local or S3-compatible storage |
| Ops | Docker Compose, nginx, Prometheus, Grafana, GitHub Actions |

## Documentation

- **Setup:** [Installation](docs/installation.md) · [Offline deployment](docs/offline-deployment.md) · [Models](docs/models.md)
- **Features:** [Comparison](docs/comparison.md) · [Translation check](docs/translation.md) · [Extraction & reports](docs/extraction.md)
- **Operations:** [Operations](docs/operations.md) · [Security](docs/security.md)
- **Development:** [Architecture](docs/architecture.md) · [API](docs/api.md) · [Development guide](docs/development.md)

## Contributing

Issues and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first,
and report security issues privately as described in [SECURITY.md](SECURITY.md).

## License

Licensed under the [GNU Affero General Public License v3.0 or later](LICENSE).
