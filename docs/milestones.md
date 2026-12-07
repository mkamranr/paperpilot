# Milestones

## Decisions (29 Nov 2026)

| Topic | Decision |
|---|---|
| Licence | AGPL-3.0-or-later |
| First deployment target | Self-hosted (Docker Compose); hosted SaaS later |
| Default AI runtime | Ollama on CPU with a small model; vLLM on GPU as an optional configuration |
| Code delivery | Zip download; progress notes in the PaperPilot project |
| File storage (30 Nov) | S3 interface; local Docker volume by default; MinIO optional (`--profile s3`) |
| Upload limits (30 Nov) | 100 MB per file, 500 pages per document (configurable) |
| M2 extraction (30 Nov) | Basic text extraction now (pypdf, python-docx); scanned pages flagged for OCR |
| Duplicates (30 Nov) | Rejected per workspace with a link to the existing document |
| OCR (30 Nov) | PaddleOCR + Tesseract; auto-select PaddleOCR when its models exist; choose after benchmark |
| Embeddings (30 Nov) | BGE-M3 (dense + sparse) via an internal inference service |
| PDF parsing (30 Nov) | Docling when its models exist, otherwise basic parser |
| Evaluation data (30 Nov) | Synthetic dataset now; real samples to be added |
| LLM (30 Nov) | Qwen3 8B on Ollama, CPU (configurable; vLLM for GPU) |
| Citations (30 Nov) | Strict mode |
| Reranker (30 Nov) | BGE reranker on by default (top 20 → 8) |
| Chat scope (30 Nov) | One or several selected documents |
| Comparison AI (30 Nov) | Rules first; LLM explains medium+ changes (cap 25); never lowers severity |
| Severity policy (30 Nov) | Contract-focused default; conservative/lenient selectable |
| Comparison reports (30 Nov) | PDF and DOCX |

## Milestone 8 — Production hardening: COMPLETE (server validation pending)

```
MILESTONE: 8 — Production hardening
STATUS: Complete in code. Docker, real models and the server acceptance run are still to do.

IMPLEMENTED:
- Security review against OWASP ASVS 4.0.3 L2 (docs/security-review.md): 7 findings fixed
  (public AI status, API docs in production, trojan-source character, missing per-user rate
  limits, quotas, malware scanning, CORS PUT); open: breached-password check, admin MFA,
  12-char minimum, external pentest
- Tenant-isolation suite: every one of 64 non-public routes called with another user's ids;
  fails when a new route isn't classified
- Quotas: storage, documents, pages/month, AI requests/day; env defaults → admin defaults →
  per-user overrides; enforced in services; user usage meters; 429 quota_exceeded
- Rate limits: uploads, AI work, exports (plus existing auth/search/chat limits)
- Malware scanning: ClamAV INSTREAM hook, fail-closed, audited; compose --profile av
- Retention: documents and audit events (admin, off by default), hourly batched sweep through
  the deletion workflow; user notice
- Sensitive-information warnings (cards/Luhn, IBAN/mod-97, Emirates ID, passport, email, phone),
  counts and pages only
- Monitoring: LLM latency/TTFT/tokens/errors, retrieval latency, runtime gauges (jobs, queue
  depth, job durations/failures, documents, storage, pages), quota/malware/retention counters;
  Grafana dashboard (28 panels) and 9 Prometheus alert rules
- Admin: overview, models, organizations, settings (quota defaults, retention), per-user quota,
  audit log viewer; tabs in the admin UI
- Backup/restore: consistent Qdrant snapshot via CLI, pruning, checksums, non-interactive
  restore; PostgreSQL restore drill done in the sandbox
- Offline: bundle includes ClamAV image + installer that verifies every file
- CI: pip-audit, npm audit, gitleaks, bandit (all clean today)
- Load test: Locust scenarios for 25 users; sandbox run 3,190 requests, 0 failures
- Docs: security-review, operations (quotas, retention, malware, backups, upgrades, encryption
  at rest, TLS/HSTS), acceptance (16 criteria with evidence), load-test; scripts/acceptance.sh

DATABASE:
- 0007: system_settings, user_quotas, documents.metadata

TESTS:
- Backend pytest: 156 passed (adds tenant isolation over all routes, quotas/overrides, AI rate
  limit, malware scanner via fake clamd incl. fail-open/closed, retention sweep, PII detection,
  metrics, Qdrant backup CLI)
- Frontend Vitest: 7 passed
- Playwright E2E: 9 passed (3 workers), incl. admin sets quota + retention → user sees notice,
  hits the limit, sees PII warning and usage meters; audit log shows the changes

KNOWN ISSUES / NEXT STEPS (server):
- Build images, docker compose up, run scripts/acceptance.sh --server (criteria 15-16 and all
  model-dependent evaluations); load test against the server; full backup/restore drill.
- Decide on the open security items (breached passwords, admin MFA, 12-char minimum).
```

## Milestone 7 — Extraction and reporting: COMPLETE (real-model validation pending)

```
MILESTONE: 7 — Extraction and reporting
STATUS: Complete. Model path validated with scripted replies; real-model accuracy pending.

IMPLEMENTED:
- 7 built-in JSON Schema templates (invoice, purchase order, employment, rental, insurance,
  academic paper, business agreement) with EN/AR labels, aliases, important fields, checks;
  admin template folder (add/override, validated, broken files skipped); type suggestion
- Engine: passage selection for long documents → extraction.v1 prompt → typed coercion
  (Arabic digits/months/currencies) → JSON Schema validation → retry with errors → invalid
  values nulled (raw kept) → verification of every value against the cited passage
  (verified / relocated / supported / unverified / invalid / not_found + confidence)
- Rule reader fallback (Label: value lines, item tables) when the model is down or dev-only
- Consistency checks: line math, lines = subtotal, subtotal + tax = total, date order
- Corrections kept separately (set / undo / add row / remove row), type-validated, audited
- Exports: JSON (data + sources + checks), CSV (BOM), Excel (sheets per list, RTL for Arabic,
  review highlighting); formula injection neutralised
- Summary export PDF/DOCX with citations and source list
- Reports hub API + page (comparisons, translation checks, extractions, summaries)
- Frontend: Extract information list + new (suggested type, field preview), workspace
  (inline editing, status/confidence badges, source page with highlights, failed checks,
  review filter, line-item table with add/remove), Reports page, summary download buttons,
  document → Extract link, dashboard quick action enabled
- Evaluation: 3 labelled documents (51 fields) + extraction_eval

DATABASE:
- 0006: extraction_jobs (result and corrections in separate JSONB columns)

TESTS:
- Backend pytest: 141 passed (adds template validity/override, coercion, rule reader EN/AR vs
  truth, retry on invalid JSON, fabricated value flagged, wrong citation relocated, outage
  fallback, corrections/rows/checks, API end to end, exports incl. formula injection, Arabic
  labels + RTL Excel, isolation, deletion cascade, summary export, reports hub)
- Frontend Vitest: 7 passed
- Playwright E2E: 8 passed (all specs, 2 workers), incl. upload invoice → quick action →
  suggested type → extract → correct → rejected invalid value → Excel → Reports → JSON
- extraction_eval (rules): field accuracy 1.00 on 51 fields

KNOWN ISSUES / NEXT STEPS:
- Run extraction_eval --llm with qwen3:8b on real invoices/contracts (incl. scanned Arabic).
- Highlights are passage-level, not the exact value.
- One model call per extraction; very long documents read only the most relevant passages.

NEXT MILESTONE:
- M8 Production hardening: security review (ASVS L2), isolation suite across all endpoints,
  quotas, metrics/dashboards, backup/restore drill, offline bundle, load test, MVP acceptance.
```

## Milestone 6 — Translation verification: COMPLETE (real-model validation pending)

```
MILESTONE: 6 — Translation verification (Arabic ↔ English)
STATUS: Complete. Cross-lingual embeddings and AI review validated with test doubles only.

IMPLEMENTED:
- Language-independent facts: numbers (Arabic-Indic digits, separators, Arabic/English number
  words incl. compounds and thousand/million multipliers), months, currencies, percentages,
  modality (obligation/permission/prohibition) and negation
- Cross-lingual alignment: banded DP with 1:1, 1:2, 2:1, omission, addition; score from
  embeddings (when cross-lingual) + shared numbers + clause numbers + position + length ratio
- Rule checks on every pair; severity + classification (meaning-changing / needs review /
  informational); EN/AR explanations in the user's language
- AI review (translation_check.v1): rule-flagged pairs + sample of least-similar ones, cap 40,
  raise-only, disagreement → review, can add meaning mismatches, drafts suggestions for
  confirmed mismatches; outage → rules-only with a note
- Job on translation_verification queue; stored as comparison_type="translation"; deleted with
  either document
- API /translation-verifications: create, list, get, differences (6 filters), alignment,
  export PDF/DOCX, delete; dashboard quick action enabled
- Reports: source/translation pairs, suggestions labelled as AI drafts, not-certified notice,
  Arabic/RTL
- Frontend: Translation check list + new (Arabic pre-selected, swap), side-by-side workspace
  (RTL source / LTR target), filter chips, next/previous, detail panel with numbers, suggestion,
  open source/translation page with highlights, exports
- Evaluation: 2 labelled pairs (8 mismatches) + translation_eval

DATABASE:
- No migration (reuses comparisons tables)

TESTS:
- Backend pytest: 127 passed (adds number/currency/polarity units, split + omission alignment,
  language-pair refusal, end-to-end via API with filters and alignment, AI suggestions with
  raise-only, LLM outage, validation, isolation, cascade deletion, Arabic DOCX + PDF reports)
- Frontend Vitest: 7 passed (adds filter mapping)
- Playwright E2E: 7 passed, incl. upload AR + EN contract → quick action → Arabic pre-selected
  → verify → numeric/meaning filters → detail → PDF export
  (milestone4 spec is flaky when all specs run in parallel against the single-process dev
  server — passes alone; not seen with Celery workers)
- translation_eval (rules only): precision 1.00, recall 1.00 on 7 rule-detectable items

KNOWN ISSUES / NEXT STEPS:
- Run translation_eval --llm with BGE-M3 + qwen3:8b on the server; collect real translated
  contracts with independent labels.
- Free translations with reordered paragraphs align less well than clause-by-clause ones.
- Tables are compared as text.
- Hijri dates are not converted (compared as numbers/month names only).

NEXT MILESTONE:
- M7 Extraction & reporting: JSON Schema registry (invoice first), structured extraction with
  validation/retry, field-level citations + confidence, manual corrections, JSON/CSV/XLSX export.
```

## Milestone 5 — Document comparison: COMPLETE

```
MILESTONE: 5 — Document comparison
STATUS: Complete. AI explanations validated with a scripted model only (real model pending).

IMPLEMENTED:
- Segmentation into clauses/sentences with page, bbox, section, clause number (EN/AR)
- Alignment: normalised anchors + monotonic DP pairing + moved-clause detection
- Rules: numbers (digits, Arabic-Indic, number words), amounts, %, dates, periods, negation,
  obligation/permission/prohibition (EN/AR), topic detection, word-level diff
- Severity policies (contract / conservative / lenient) and categories; confidence; review flags
- AI review: batched JSON classification, defensive parsing, raise-only severity, disagreement
  → human review, outage fallback, cap and notes
- Job on the comparison queue; comparisons + differences + alignment stored; deleted with
  either document
- API: create, list, get, differences (filters), alignment, export, delete
- Reports: PDF (WeasyPrint, Arabic shaping, RTL) and DOCX (RTL paragraphs), with methodology,
  executive summary, important + all differences, word diffs, pages, confidence, review warnings,
  disclaimer, timestamp
- Frontend: Comparisons list + new comparison, side-by-side workspace with inline word diffs,
  severity filter chips, next/previous navigation, detail panel (explanation, numbers, flags,
  open A/B at page with highlight), exports; dashboard + quick action
- Evaluation: 3 labelled pairs + comparison_eval (precision/recall/severity agreement)

DATABASE:
- 0005: comparisons, comparison_differences

TESTS:
- Backend pytest: 112 passed (adds rule units EN/AR, LLM parsing, end-to-end contract
  comparison, Arabic PDF/DOCX reports, raise-never-lower AI review, LLM outage, validation,
  isolation, cascade deletion, formatting-only, 1,500-clause performance)
- Frontend Vitest: 6 passed
- Playwright E2E: 6 passed, incl. upload two versions → compare → filter critical → inspect →
  export PDF

KNOWN ISSUES / NEXT STEPS:
- Run comparison_eval --llm with qwen3:8b; add real contract versions with independent labels.
- Paraphrases with equal meaning but different numbers-as-words ("quarterly" vs "every three
  months") are flagged by rules; the AI review marks them for human review rather than lowering.
- Very large unmatched regions (> 250k unit pairs) use a greedy window instead of full DP.

NEXT MILESTONE:
- M6 Translation verification: Arabic/English cross-lingual alignment (BGE-M3), numeric,
  negation and obligation checks across languages, omissions, RTL side-by-side, report.
```

## Milestone 4 — AI document chat: COMPLETE (real-model validation pending)

```
MILESTONE: 4 — AI document chat
STATUS: Complete in code and tests. Qwen3 and the BGE reranker could not run in the sandbox
        (model downloads blocked); a model-free extractive stand-in exercised the full pipeline.

IMPLEMENTED:
- LLM providers: OpenAI-compatible (Ollama, vLLM, external-if-enabled) with SSE streaming,
  timeouts, retry-before-first-token, <think> stripping; extractive dev provider (non-prod)
- Reranker providers (BGE local/remote, lexical for tests); /rerank in the inference service
- Version-controlled prompt templates (document_qa, summary_map, summary_reduce)
- Retrieval: follow-up aware query, scoped hybrid search, DB re-check, rerank, threshold,
  token budget, P1..Pn passages; injection-safe passage formatting
- Citation validation (strict): id mapping, fabricated ids dropped, sentence kinds, number check,
  not-found fallback; Arabic and English
- Conversations (multi-document), messages with citations/segments/metadata, regenerate,
  feedback, rename, delete; SSE on POST; per-user generation lock; rate limit; answers always
  persisted (complete / not_found / failed / incomplete)
- Summaries: quick / detailed / executive as background jobs (map-reduce) with citations
- Frontend: Ask and Summary tabs in the document workspace, streaming chat with citation chips,
  unsupported-sentence and number warnings, sources list, citation → page + highlight overlay,
  Chat history and multi-document conversations, dashboard conversations
- Evaluation: unanswerable set and rag_eval (answer rate, citation precision/coverage,
  not-found accuracy, injection)

DATABASE:
- 0004: conversations, conversation_documents, messages, message_feedback, document_summaries;
  processing_jobs.payload

TESTS:
- Backend pytest: 97 passed (adds validation units, OpenAI-compatible streaming/retry/thinking,
  cited answers, fabricated citations, insufficient evidence skips the model, injection
  containment and no cross-user context, multi-document scope, isolation, follow-up,
  regenerate, feedback, outage handling, summaries, rerank service)
- Frontend Vitest: 6 passed
- Playwright E2E: 5 passed, incl. scanned PDF → ask → cited answer → highlight → not-found →
  history → summary

KNOWN ISSUES / NEXT STEPS:
- Run evaluation.rag_eval with qwen3:8b + BGE reranker; tune RAG_MIN_RERANK_SCORE on real data.
- CPU latency: expect 30–60 s per answer with qwen3:8b; consider a GPU for production.
- Suggested follow-up questions (spec §4.4) not implemented yet.
- Highlights for image documents (pixel boxes) not drawn yet; PDFs only.

NEXT MILESTONE:
- M5 Document comparison: clause segmentation, alignment, exact + semantic diff, rule-based
  numeric/negation/obligation detection, severity rules, comparison workspace, report export.
```

## Milestone 3 — Document intelligence: COMPLETE (model-dependent parts need validation on target)

```
MILESTONE: 3 — Document intelligence
STATUS: Complete in code and tests. BGE-M3, Docling PDF layout and PaddleOCR could not be run in
        the development sandbox (model hosts unreachable); they must be validated on the target
        server with the provided benchmarks.

IMPLEMENTED:
- Common ParsedDocument model (typed blocks, bboxes in PDF points, OCR confidence)
- Parsers: Docling (DOCX verified; PDF when models present) with automatic fallback to basic
- OCR: Tesseract (ara+eng, verified) and PaddleOCR 3.x engines, auto-selection, page rendering
  with pypdfium2, low-confidence flagging through pages, chunks, search and UI
- Language detection (script share + stop-words), bidi-control cleanup, Arabic matching
  normalisation (diacritics, tatweel, alef/ya/ta-marbuta, Eastern digits)
- Structure-aware chunker (800/120 tokens, sentence-aware incl. Arabic, tables split with
  header, section paths, page spans, bboxes, no overlap across sections)
- document_chunks table; separate index job + queue; re-index endpoint
- Embedding providers: BGE-M3 local (FlagEmbedding), remote (inference service), hashing
  (tests); inference service with model-mismatch protection and shared key
- Qdrant index: named dense + sparse vectors, payload indexes, RRF hybrid search, mandatory
  owner filter, deletion by document; dimension-mismatch guard
- Search API (hybrid/semantic/keyword, filters, snippets, page refs) with PostgreSQL re-check
- /health/ai; admin AI status card + re-index button
- Frontend: Search page (filters, mixed-direction snippets, OCR warnings), viewer opens at
  ?page=N, OCR confidence notes on extracted text, processing details
- Evaluation: dataset generator (OCR, retrieval, plus M4-M6 fixtures), OCR and retrieval
  benchmarks with recorded baselines (docs/evaluation.md)
- Deployment: api/ml image targets, inference service, models volume, download-models.sh,
  offline bundle with models, single-process dev script

DATABASE:
- 0003: document_chunks; documents.parser/ocr_engine/ocr_confidence/chunk_count/
  embedding_model/indexed_at; document_pages.ocr_engine/width/height

TESTS:
- Backend pytest: 77 passed (adds real Tesseract OCR of Arabic+English scans and images,
  Docling DOCX structure, chunker behaviour, hybrid/keyword/semantic search, filters,
  cross-user search isolation, vector deletion, indexing failure → retry → clear error,
  re-index, inference-service contract and auth)
- Frontend Vitest: 5 passed
- Playwright E2E: 4 passed, incl. scanned AR/EN PDF → OCR → index → Arabic search with
  spelling variant → open result at page

KNOWN ISSUES / NEXT STEPS:
- Build images and run benchmarks on the server with real models; record numbers in
  evaluation.md; pick OCR_ENGINE default from measured CER.
- Real Arabic scanned documents needed for the evaluation set.
- Search-hit highlighting on the PDF page uses stored bboxes; the overlay ships with citations
  in M4.
- Synthetic OCR text shows small artefacts (e.g. stray diacritics), as expected from Tesseract.

NEXT MILESTONE:
- M4 AI document chat: LLM providers (Ollama/vLLM), reranker in the inference service, RAG
  with citation validation, SSE streaming, conversations, prompt-injection hardening.
```

## Milestone 2 — Document management: COMPLETE

```
MILESTONE: 2 — Document management
STATUS: Complete (same Docker-build caveat as M1)

IMPLEMENTED:
- Storage interface: LocalStorage (default, volume) and S3Storage (any S3-compatible store)
- Upload: multi-file, streaming SHA-256 + size limit, type detection from bytes, extension
  mismatch / zip-bomb checks, filename sanitising (Arabic kept), per-workspace duplicate check
  with link to existing, per-user processing limit
- documents / document_pages / processing_jobs / usage_events tables
- DB-backed jobs: idempotency keys, atomic claim, heartbeats, exponential-backoff retries,
  dead-letter state, dispatch-after-commit, scheduler recovery sweep (lost messages, dead workers)
- Extraction: per-page text for PDF (pypdf), DOCX incl. tables (python-docx), TXT (UTF-8/16,
  Windows-1256); scanned pages and images flagged needs_ocr (never faked); script-based
  language guess (ar/en/mixed)
- Endpoints: upload, list (search/filter/paging), get, status, pages, download (inline/attachment),
  rename, retry, delete; admin jobs list/summary/retry; usage totals
- Deletion: immediate hide, background removal of file + pages; account deletion cascades
- Frontend: Documents page (drag-and-drop, progress, live status polling, search, filter, retry,
  download, delete), document workspace (PDF.js viewer with lazy pages + zoom + page jump,
  image preview, extracted-text and details panel, rename), dashboard recent documents,
  admin background-jobs card; English/Arabic
- Compose: document-data volume, MinIO moved to optional `s3` profile; docs updated

DATABASE:
- 0002: documents, document_pages, processing_jobs, usage_events

TESTS:
- Backend pytest: 56 passed (adds upload/validation, extraction for PDF/scanned/PNG/DOCX/Arabic
  TXT, duplicates, cross-user 404 on every document endpoint, permanent vs transient failures,
  retry → dead, idempotent redelivery, crashed-worker and lost-message recovery, delete races,
  account deletion, filters, usage, admin jobs, local + S3 storage)
- Frontend Vitest: 5 passed
- Playwright E2E: 3 passed, including upload → real Celery worker → Ready → PDF viewer → text →
  duplicate warning → delete

KNOWN ISSUES:
- Docker images still to be built on a real host.
- DOCX/TXT have no fixed pages: stored as one logical page until Docling (M3).
- Malware scanning hook not yet added (planned with M3 pipeline).

NEXT MILESTONE:
- M3 Document intelligence: Phase 0 Docling + PaddleOCR Arabic spike first, then OCR, layout,
  language detection, structure-aware chunking, BGE-M3 embeddings, Qdrant indexing, search.
```

## Milestone 1 — Foundation: COMPLETE (with one environment caveat)

```
MILESTONE: 1 — Foundation
STATUS: Complete

IMPLEMENTED:
- Monorepo structure (spec §16), AGPL licence
- FastAPI backend: config, structured logging, error envelope, request IDs, metrics
- Auth: register, login, refresh rotation + reuse detection, logout, forgot/reset password,
  email verification (optional SMTP), change password, session list/revoke, account deletion
- Argon2id, lockout, Redis rate limiting, CSRF, immediate revocation
- Tenant scoping base (OwnedRepository), Principal, backend-enforced admin
- Admin API: users (search, enable/disable, role), audit logs, usage
- CLI: create-admin
- Celery app with all spec queues (reliability settings); scheduler service
- AI / storage provider interfaces (no implementations yet)
- React app: sign-in, sign-up, forgot/reset, verify email, dashboard, settings
  (profile, language, theme, password, sessions, privacy note, delete account), admin users
- English + Arabic with RTL, light/dark/system, self-hosted fonts
- Docker Compose (13 services + dev/ai profiles), nginx edge with CSP, Prometheus, Grafana
- Scripts: health-check, backup, restore, offline-build
- Docs: architecture, API, installation, offline deployment, security, development

DATABASE:
- 0001: users, organizations, organization_members, user_sessions, refresh_tokens,
  one_time_tokens, audit_logs (upgrade/downgrade tested; `alembic check` clean)

TESTS:
- Backend pytest: 27 passed (auth, lockout, rate limit, rotation, reuse, CSRF, reset,
  verification, sessions, isolation, admin authz, deletion, health, metrics)
- Frontend Vitest: 3 passed (login error, field validation mapping, RTL switch)
- Playwright E2E: 2 passed (register→login→reload→Arabic→logout; cross-user/admin denial)

DEPLOYMENT:
- docker compose config validates
- Images NOT built in the development sandbox (Docker Hub blocked there). The stack was run
  natively (uvicorn + PostgreSQL 16 + Redis + Vite preview) for E2E.
  → First action on a real machine: `docker compose up -d --build` + scripts/health-check.sh

KNOWN ISSUES:
- Verify Docker build on a real host (above).
- MinIO image tag pinned to a 2025 release; confirm licence/distribution status before M2.
- Dashboard counts are zero until documents exist (M2) — real values, not placeholders.

NEXT MILESTONE:
- M2 Document management: S3 storage impl, upload validation, documents/document_pages/
  processing_jobs tables, Celery pipeline with idempotency + recovery, viewer, deletion.
```
