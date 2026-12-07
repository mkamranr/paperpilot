# Architecture

PaperPilot is a **modular monolith**: one FastAPI backend and one Celery worker image, sharing
code, with clear internal module boundaries. No microservices or Kubernetes in the MVP.

```
browser ─▶ nginx (edge) ─┬─▶ frontend (static React build)
                         └─▶ backend (FastAPI) ─┬─▶ PostgreSQL   (source of truth)
                                                ├─▶ Redis        (queue, rate limits)
                                                ├─▶ Qdrant       (dense + sparse vectors)
                                                ├─▶ File storage (local volume or any S3)
                                                ├─▶ inference    (BGE-M3; reranker in M4)
                                                └─▶ LLM gateway  (Ollama / vLLM, from M4)
          worker (Celery, ml image) ─ Docling · OCR · chunking ─┘   scheduler (recovery sweep)
```

## Backend layout

| Path | Responsibility |
|---|---|
| `app/api/v1/` | HTTP routes only: parse input, call a service, shape output. No business rules. |
| `app/api/deps.py` | Authentication → `Principal`; admin guard; CSRF check. |
| `app/services/` | Use cases (auth, users, audit). All rules live here. |
| `app/repositories/` | Database access. `OwnedRepository` applies tenant scoping. |
| `app/models/` | SQLAlchemy models. Migrations in `migrations/` (Alembic). |
| `app/schemas/` | Pydantic request/response models. |
| `app/core/` | Config, security primitives, errors, logging, metrics, rate limiting. |
| `app/workers/` | Celery app and queues. |
| `app/ai/providers/base.py` | `LLMProvider`, `EmbeddingProvider`, `RerankerProvider`, `OCRProvider` interfaces. |
| `app/storage/` | `ObjectStorage` interface with `LocalStorage` (default) and `S3Storage`. |
| `app/services/document_service.py` | Upload, list, rename, retry, delete. |
| `app/workers/pipeline.py` | Job logic: processing, deletion, recovery (Celery-independent). |
| `app/workers/tasks.py` | Thin Celery wrappers around the pipeline. |
| `app/document_processing/` | Parsing, OCR, chunking, embeddings (Milestone 3). |

## Key decisions (Milestone 1)

**Tenant isolation.** Every authenticated request produces a `Principal`. User-owned resources
are read only via `OwnedRepository.scoped()/get_for()`, which always filter by `owner_id` (or
`organization_id`) and return **404, not 403**, for other users' resources. There is no unscoped
lookup on owned repositories. Role is re-read from the database on each request, so demotions
and deactivation apply immediately.

**Authentication.**
- Argon2id password hashing; timing-equalised login for unknown emails.
- 15-minute JWT access tokens held only in browser memory.
- Refresh token in an `httpOnly; Secure; SameSite=Strict` cookie scoped to `/api/v1/auth`,
  rotated on every use. Reusing a rotated token revokes the session (theft detection), with a
  15-second grace window so two browser tabs refreshing together are not logged out.
- Double-submit CSRF token on the cookie-authenticated endpoints (`/refresh`, `/logout`).
- Access tokens are checked against a live `user_sessions` row, so logout, password change,
  and admin actions take effect immediately.
- Account lockout after N failures (DB), plus per-IP and per-account rate limits (Redis).
- Refresh, verification and reset tokens are stored only as HMAC-SHA256 hashes.

**Self-hosted email.** SMTP is optional. Without it, email verification stays optional
(`REQUIRE_EMAIL_VERIFICATION=false`) and admins create accounts or reset via CLI.

**Jobs (Milestone 2).** The `processing_jobs` table is the source of truth; Celery only carries a
job id. Each job has a unique idempotency key (`process:<doc>:<n>`, `delete:<doc>`).
- Jobs are dispatched only *after* the creating transaction commits.
- A worker *claims* a job with one atomic `UPDATE … WHERE status='queued' OR (running AND
  heartbeat stale)`, so duplicate deliveries are skipped and crashed jobs can be taken over.
- Stages update a heartbeat. Permanent errors (bad file) fail the document with a user-safe
  message; transient errors retry with exponential backoff (30 s → 10 min) up to
  `JOB_MAX_ATTEMPTS`, then the job is `dead` and the document `FAILED`.
- The scheduler runs `jobs.recover` every minute: re-sends queued jobs whose message was lost and
  re-queues running jobs whose worker died.
- Processing re-checks the document under a row lock before writing results, so a document
  deleted mid-processing never gets pages written back.

**Documents (Milestone 2).**
- Upload streams to a temp file while computing SHA-256 and enforcing the size limit, then detects
  the real type from file bytes (magic numbers, DOCX structure) and rejects extension mismatches
  and zip bombs. Browser-supplied content types are ignored.
- Storage keys are internal (`documents/<owner>/<doc>/original`); display names are sanitised.
- Duplicates are detected per workspace by checksum (unique partial index), and the response links
  to the existing document.
- Extraction (pypdf, python-docx, text decoding) stores text per page. Pages with no text layer
  are flagged `needs_ocr` and the document's `ocr_status` is `pending`; nothing is invented.
  Docling and OCR replace/extend this in Milestone 3 behind the same contract.
- Downloads stream through the API with auth, `nosniff` and a sandbox CSP; the PDF viewer
  (PDF.js, worker bundled locally) fetches the bytes with the user's token.
- Deletion hides the document immediately, then a job removes the file and pages (and vectors from
  M3). Deleting an account deletes all its documents the same way.

**Errors.** One envelope: `{"error": {"code", "message", "details?", "request_id"}}`. Unhandled
exceptions are logged with the request ID and returned as a generic 500, never a stack trace.

**Observability.** JSON logs (no document content, secrets redacted) with request IDs;
Prometheus metrics on `/metrics` (blocked at nginx), Grafana provisioned with Prometheus.

**Frontend.** React + TypeScript + Vite + Tailwind; TanStack Query; English/Arabic with
automatic `dir="rtl"`; light/dark/system themes; fonts bundled locally, no CDN calls (enforced by
a strict Content-Security-Policy at nginx).

## Schema additions planned beyond the spec

See the implementation plan in the project: `processing_jobs` (M2), chunk page spans + bboxes
(M3), `document_summaries`, `reports`, `extraction_schemas`, `usage_events`, `quotas`,
`message_feedback`.


## Document intelligence (Milestone 3)

```
upload ─▶ process job (queue: document_processing)
            PROCESSING → EXTRACTING   parse: Docling (layout, headings, tables, bboxes) or basic
                       → OCR_PROCESSING  only pages without text: PaddleOCR / Tesseract (ar+en)
                       → CHUNKING     structure-aware ~800 tokens, 120 overlap, section paths
          ─▶ index job (queue: embedding_generation)
                       → INDEXING     BGE-M3 dense + sparse via inference service → Qdrant
                       → READY
```

- Every parser/OCR engine produces the same `ParsedDocument` (pages → typed blocks with
  bounding boxes in PDF points, OCR confidence, source text/ocr), stored per page.
- Chunks (PostgreSQL `document_chunks`) keep page span, section path, bboxes, language and the
  minimum OCR confidence. Qdrant stores only vectors and ids; PostgreSQL stays the source of
  truth for text and permissions.
- Search embeds the query once (dense + sparse), runs both prefetches in Qdrant with a mandatory
  owner filter and fuses them with Reciprocal Rank Fusion; hits are then re-checked against
  PostgreSQL ownership and deletion state before being returned.
- Indexing is a separate job so the model can be changed and everything re-indexed without
  re-running OCR (`POST /admin/reindex`).
- Deleting a document removes its vectors, chunks, pages and file.
- Arabic matching folds diacritics, tatweel, alef/ya/ta-marbuta variants and Eastern Arabic
  digits for indexing only; displayed text is never changed. Bidi control characters are
  stripped during extraction.
- Low-confidence OCR is flagged per page and per chunk and shown in the UI and search results.

See models.md for engines, selection and resources, and evaluation.md for measured baselines.

## Development without Docker

`scripts/dev-single-process.sh` runs the API with jobs executed in-process
(`JOB_DISPATCH=inline`), an embedded Qdrant (`QDRANT_URL=path:…`) and model-free hashing
embeddings. All three are refused in production by start-up validation.

## Document chat (Milestone 4)

```
question ─▶ retrieval query (follow-ups include the previous question)
         ─▶ hybrid search, owner-filtered, scoped to the conversation's documents (20 candidates)
         ─▶ PostgreSQL ownership/deletion re-check
         ─▶ BGE reranker (inference service) → drop below RAG_MIN_RERANK_SCORE → top 8 in budget
         ─▶ nothing left?  → "not found" without calling the model
         ─▶ prompt (document_qa.v1): passages as <passage id="P1" document=… pages=…> blocks
         ─▶ LLM stream (SSE tokens to the browser)
         ─▶ citation validation → final message persisted (content, citations, segments,
            retrieval scores, timings, tokens, model, prompt version)
```

- The model sees short ids (P1…Pn), never chunk UUIDs or page numbers it could invent; the
  backend maps valid ids to chunk → document → page → bounding boxes and drops unknown ids.
- Strict citation mode: sentences are classified fact / general / structure / unsupported;
  numbers in a cited sentence must appear in the cited passage, otherwise it is flagged; an
  answer with no valid citation becomes "not found".
- Prompt-injection defences: passages are tagged data that cannot close their tag; the system
  prompt forbids following instructions inside documents; the model has no tools; retrieval is
  authorised before the model is involved, so it never sees another user's text.
- The answer is always saved — completed, not found, failed (model down) or incomplete (client
  disconnected) — and the per-user generation lock is released in every case.
- Summaries run as background jobs (map over chunk groups → reduce to quick/detailed/executive)
  through the same validation.
- The viewer draws the cited passage's bounding boxes over the PDF page when a citation is
  clicked (OCR'd and Docling-parsed PDFs have boxes; basic-parsed text jumps to the page).

## Document comparison (Milestone 5)

Rules first, AI second — see comparison.md. The `comparison` queue runs the job: load both
documents' stored blocks → segment → align → rules → severity policy → optional AI review →
store differences and side-by-side rows. Reports are rendered on request (WeasyPrint for PDF,
python-docx for Word) in the documents' language, with right-to-left layout for Arabic.

## Translation verification (Milestone 6)

See translation.md. Stored in the `comparisons` table with `comparison_type="translation"`
(A = source, B = translation) so isolation, deletion cascade and reports reuse M5 code; the
`translation_verification` queue runs `translations.verify`. Pipeline: segment both documents →
extract language-independent facts (numbers incl. Arabic number words, months, currencies,
modality/negation) → cross-lingual DP alignment (1:1, 1:2, 2:1, omission, addition) scored by
embeddings when the model is cross-lingual plus shared numbers, clause numbers, position and
length → rule checks on every pair → AI review of suspicious pairs and a sample of the least
similar ones (raise-only, adds suggestions) → store.

## Structured extraction (Milestone 7)

See extraction.md. `extraction_jobs` (migration 0006) stores the model/rule output (`result`)
and the user's corrections separately; the effective view, checks and exports are computed on
read (`app/ai/extraction/view.py`). The `extraction` queue runs `extractions.run`. Templates are
JSON Schema files loaded by `app/ai/extraction/registry.py`. Reports are not stored: the
Reports page lists completed results and each export renders on request.

## Production hardening (Milestone 8)

Quotas are checked in the services before work starts (`quota_service.check/guard_ai`), from
`documents` and the `usage_events` ledger; limits resolve user override → admin defaults
(`system_settings`) → environment. Uploads pass the malware scanner hook before storage.
Retention runs hourly from the scheduler through the normal deletion workflow. Runtime metrics
(jobs, queues, documents, storage) are computed from PostgreSQL/Redis at scrape time so worker
activity is visible without multi-process metric plumbing; LLM/retrieval histograms are
recorded where those calls run. Migration 0007 adds `system_settings`, `user_quotas` and
`documents.metadata` (sensitive-information counts).
