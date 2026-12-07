<div align="center">

<img src="docs/assets/logo.svg" width="72" alt="PaperPilot logo">

# PaperPilot

**Private, self-hosted document intelligence for Arabic and English.**<br>
Ask questions with page-level citations, compare contract versions, verify translations and
extract structured data — on your own servers, with no external AI service.

[![CI](https://github.com/mkamranr/paperpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/mkamranr/paperpilot/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/react-19-61DAFB?logo=react&logoColor=black)
![Docker Compose](https://img.shields.io/badge/deploy-docker%20compose-2496ED?logo=docker&logoColor=white)
![Status: pre-release](https://img.shields.io/badge/status-v0.8.0%20pre--release-orange)

[Features](#features) · [Screenshots](#screenshots) · [Quick start](#quick-start) ·
[Architecture](#architecture) · [Documentation](#documentation) · [Status](#project-status)

<img src="docs/screenshots/03-chat-citations.png" alt="Asking a question about a contract; the answer cites the page it comes from" width="100%">

</div>

---

## Why PaperPilot

Contracts, invoices, policies and their translations are often too sensitive to paste into a
public AI tool, and too long to read line by line. PaperPilot runs entirely on infrastructure you
control. Answers are always tied to the page they come from, and anything the evidence doesn't
support is flagged rather than invented.

- **Evidence first.** Every answer, summary sentence and extracted value links to its source
  page. Citations are checked on the server; uncited claims are flagged and unsupported
  questions get an honest "not found".
- **Private by design.** Local LLM (Ollama or vLLM), local embeddings and OCR, no telemetry,
  works fully offline. External AI APIs are refused unless an administrator enables them.
- **Arabic and English, properly.** Right-to-left interface, Arabic OCR, Arabic-aware search
  (spelling variants, Arabic-Indic digits, number words), and cross-language checks.
- **Rules before AI.** Numbers, dates, currencies and legal force ("must" / "may" / "must not")
  are checked with deterministic rules; the model explains and can raise a severity, never
  lower it.

## Features

| | |
|---|---|
| 📄 **Documents** | PDF, Word, text and images up to 100 MB · content-based file validation · duplicate detection · background processing with live status · in-browser PDF viewer |
| 🔎 **OCR & search** | Tesseract or PaddleOCR for scanned pages (Arabic + English) · Docling layout parsing · hybrid semantic + keyword search with BGE-M3, scoped to your own documents |
| 💬 **Chat with citations** | Questions over one or several documents · streamed answers · numbered citations that open the page with the passage highlighted · quick / detailed / executive summaries |
| ⚖️ **Comparison** | Clause alignment between versions · word-level diff · changes to amounts, dates, periods and obligations ranked by severity · PDF and Word reports |
| 🌐 **Translation check** | Arabic ↔ English alignment (incl. split sentences) · number, date, currency and negation mismatches · omitted or added text · AI-drafted corrections, clearly labelled · "not a certified translation" notice |
| 🧾 **Extraction** | 7 templates (invoice, purchase order, employment, rental, insurance, academic paper, business agreement) · each value verified against the document · arithmetic checks · manual corrections kept separately · JSON / CSV / Excel |
| 📊 **Reports** | One place to download every comparison, translation check, extraction and summary |
| 🛡️ **Security** | Argon2id, rotating refresh tokens, CSRF, rate limits, account lockout · strict tenant isolation (tested on every endpoint) · audit log · malware scanning (ClamAV) · sensitive-data warnings · configurable retention |
| ⚙️ **Operations** | Admin console (users, quotas, jobs, settings, audit) · usage quotas · Prometheus metrics, Grafana dashboard and alerts · consistent backups · offline installation bundle |

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/screenshots/01-dashboard.png" alt="Dashboard"><br><sub><b>Dashboard</b> — documents, recent activity and quick actions</sub></td>
<td width="50%"><img src="docs/screenshots/02-documents.png" alt="Documents"><br><sub><b>Documents</b> — upload, processing status, search and filters</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/04-summary.png" alt="Summary"><br><sub><b>Summaries</b> — every sentence cites its page</sub></td>
<td><img src="docs/screenshots/05-search.png" alt="Search"><br><sub><b>Search</b> — meaning + keywords across all your documents</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/06-comparison.png" alt="Comparison"><br><sub><b>Comparison</b> — rent increase, new late fee and a permission turned into a prohibition, ranked by severity</sub></td>
<td><img src="docs/screenshots/07-translation-check.png" alt="Translation check"><br><sub><b>Translation check</b> — salary 18,500 translated as 15,800, flagged critical</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/08-extraction.png" alt="Extraction"><br><sub><b>Extraction</b> — every invoice field verified against the PDF, totals checked</sub></td>
<td><img src="docs/screenshots/09-reports.png" alt="Reports"><br><sub><b>Reports</b> — PDF, Word, JSON, CSV and Excel downloads</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/10-admin.png" alt="Administration"><br><sub><b>Administration</b> — health, queues, models, quotas, audit log</sub></td>
<td><img src="docs/screenshots/11-ar-chat.png" alt="Arabic chat"><br><sub><b>العربية</b> — full right-to-left interface; questions about an Arabic contract</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/12-ar-translation-check.png" alt="Arabic translation check"><br><sub><b>التحقق من الترجمة</b> — the same check with an Arabic interface</sub></td>
<td><img src="docs/screenshots/13-ar-extraction.png" alt="Arabic extraction"><br><sub><b>استخراج المعلومات</b> — an Arabic invoice with Arabic field labels</sub></td>
</tr>
</table>

<sub>Screenshots were taken with the sample documents in [`samples/`](samples/) using the built-in,
model-free development mode (`scripts/dev-single-process.sh`): answers are quoted passages and
reviews are rule-based. With a real model (e.g. Qwen3 8B on Ollama) answers are written
in natural language, with the same citation checks. Regenerate them with
`node frontend/scripts/screenshots.mjs`.</sub>

## Quick start

**Requirements:** Docker 24+ with Compose v2 · 8 GB RAM for the full stack with the CPU LLM
(16 GB recommended) · ~15 GB disk for images and models.

```bash
git clone https://github.com/mkamranr/paperpilot.git && cd paperpilot
cp .env.example .env                 # replace every "change-me" (e.g. openssl rand -base64 48)
scripts/download-models.sh           # once: embeddings, reranker, layout models (~5 GB)

docker compose --profile ai up -d --build
docker compose exec ollama ollama pull qwen3:8b
docker compose run --rm backend python -m app.cli create-admin --email you@example.com
scripts/health-check.sh
```

Open **http://localhost:8080** and sign in. For plain-HTTP testing on localhost set
`COOKIE_SECURE=false`; in production put a TLS terminator in front (see
[installation](docs/installation.md)). Try it with the files in [`samples/`](samples/).

| Optional profile | Adds |
|---|---|
| `ai` | Ollama on CPU for the local LLM (default model `qwen3:8b`) |
| `av` | ClamAV malware scanning of uploads (also set `MALWARE_SCANNER=clamav`) |
| `s3` | MinIO object storage instead of the local volume |
| `dev` | Mailpit to read verification and password-reset emails |

Air-gapped servers: build the bundle with `scripts/offline-build.sh` on a connected machine and
install it with `offline-install.sh` — see [offline deployment](docs/offline-deployment.md).

### Try it without Docker

```bash
# needs PostgreSQL 16 and Redis running locally
cd backend && pip install -e ".[dev]" && cd ..
scripts/dev-single-process.sh        # API on :8000, jobs in-process, model-free stand-ins
cd frontend && npm install && npm run dev   # http://localhost:5173
```

## Architecture

```mermaid
flowchart LR
  U[Browser<br/>React · EN/AR] -->|HTTPS| N[nginx<br/>CSP · static files]
  N --> A[FastAPI<br/>auth · tenancy · quotas]
  A --> P[(PostgreSQL<br/>documents · text · results)]
  A --> R[(Redis<br/>queues · rate limits)]
  A --> Q[(Qdrant<br/>vectors)]
  A --> S[(File storage<br/>volume or S3)]
  R --> W[Celery workers<br/>parse · OCR · index · compare<br/>translate · extract · summarise]
  W --> P & Q & S
  W --> I[Inference service<br/>BGE-M3 · reranker]
  A --> I
  A & W --> L[LLM<br/>Ollama / vLLM]
  A -. scan uploads .-> C[ClamAV]
  M[Prometheus + Grafana] -. scrape .-> A
```

- **Backend:** Python 3.12, FastAPI, SQLAlchemy (async), Alembic, Celery, Pydantic.
- **AI:** OpenAI-compatible LLM provider (Ollama, vLLM), BGE-M3 dense + sparse embeddings,
  BGE reranker, Docling, Tesseract / PaddleOCR — all behind swappable interfaces.
- **Frontend:** React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query, PDF.js.
- **Data:** PostgreSQL 16, Qdrant, Redis, local volume or S3-compatible storage.
- **Ops:** Docker Compose, nginx, Prometheus, Grafana, GitHub Actions.

Details: [architecture](docs/architecture.md) · [API reference](docs/api.md).

## Repository layout

```
backend/          FastAPI app, workers, AI pipeline, migrations, tests, evaluation sets
frontend/         React app, unit tests, Playwright end-to-end tests
infrastructure/   nginx, Prometheus (alerts), Grafana (dashboard)
scripts/          backup/restore, health check, offline bundle, acceptance run, dev server
samples/          fictional sample documents to try every feature
loadtest/         Locust scenarios for 25 concurrent users
docs/             installation, operations, security review, API, evaluation, milestones
```

## Quality

| Check | Result |
|---|---|
| Backend tests (pytest, real PostgreSQL) | 159 passed — incl. tenant isolation across all 64 non-public endpoints |
| Frontend unit tests (Vitest) | 7 passed |
| End-to-end tests (Playwright) | 9 passed — one per milestone, Arabic UI included |
| Static analysis & supply chain | ruff, bandit, pip-audit, npm audit, gitleaks — clean |
| Security review | OWASP ASVS 4.0.3 Level 2 self-review — [report](docs/security-review.md) |
| Load (sandbox, 25 users, model-free) | 3,190 requests, 0 failures, p95 260 ms — [details](docs/load-test.md) |

Evaluation sets for OCR, retrieval, chat, comparison, translation and extraction live in
`backend/evaluation`; see [evaluation](docs/evaluation.md). Current scores come from
synthetic data and are regression checks, not quality claims.

## Project status

**v0.8.0 — feature-complete pre-release.** All eight milestones of the MVP plan are implemented
([milestones](docs/milestones.md)). Before a production release:

- [ ] Run the [acceptance checklist](docs/acceptance.md) on the target server with the real
      models (Docker stack, local LLM with outbound traffic blocked, evaluations, load test,
      backup/restore drill)
- [ ] Evaluate on real labelled documents, especially scanned Arabic
- [ ] Decide the open security items: breached-password check, MFA for administrators
- [ ] Independent penetration test

Known limits: Arabic PDF text layers vary by producer (Word files or OCR give the best Arabic
text); Hijri dates are not converted; tables are compared as text; on CPU a chat answer
takes roughly 30–60 s with an 8B model — a GPU is recommended for production.

## Documentation

| Getting started | Using | Operating | Engineering |
|---|---|---|---|
| [Installation](docs/installation.md) | [Comparison](docs/comparison.md) | [Operations](docs/operations.md) | [Architecture](docs/architecture.md) |
| [Offline deployment](docs/offline-deployment.md) | [Translation check](docs/translation.md) | [Security](docs/security.md) | [API](docs/api.md) |
| [Models](docs/models.md) | [Extraction & reports](docs/extraction.md) | [Security review](docs/security-review.md) | [Development](docs/development.md) |
| [Samples](samples/README.md) | | [Load testing](docs/load-test.md) | [Evaluation](docs/evaluation.md) |
| | | [Acceptance](docs/acceptance.md) | [Milestones](docs/milestones.md) |

## Contributing

Issues and pull requests are welcome — read [CONTRIBUTING.md](CONTRIBUTING.md) first. Please
report security problems privately as described in [SECURITY.md](SECURITY.md).

## License

[GNU Affero General Public License v3.0 or later](LICENSE). If you run a modified version as a
network service, you must offer its source code to its users.
