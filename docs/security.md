# Security

## Implemented in Milestone 1

| Control | Where |
|---|---|
| Argon2id password hashing, auto-rehash | `app/core/security.py` |
| Password policy (≥10 chars, mixed) | `app/schemas/auth.py` |
| Short-lived JWT + rotating refresh cookie, reuse detection | `app/services/auth_service.py` |
| CSRF double-submit for cookie endpoints | `app/api/deps.py` |
| Immediate session revocation (logout, password change/reset, admin) | `get_principal` |
| Account lockout + Redis rate limits (per IP and per account) | auth service, `core/rate_limit.py` |
| No account enumeration (login, forgot-password) | auth service |
| Hashed one-time tokens, single use, expiring | `models/auth.py` |
| Tenant scoping with 404 for foreign resources | `repositories/base.py` |
| Backend-enforced admin authorization | `require_admin` |
| Audit log of security events | `services/audit_service.py` |
| No stack traces in responses; sensitive log keys redacted | `core/errors.py`, `core/logging.py` |
| Refuses insecure production config | `Settings.validate_for_production` |
| Security headers + strict CSP, no third-party origins | `infrastructure/nginx/nginx.conf` |
| Non-root containers; internal services not exposed | Dockerfiles, compose |
| File type from bytes, extension-mismatch and zip-bomb checks | `document_processing/validation.py` |
| Streaming size limit; per-request cap at nginx | document service, nginx |
| Internal storage keys; path-traversal-proof local store; sanitised display names | `storage/local.py` |
| Downloads only through the API with ownership check, `nosniff`, sandbox CSP | `api/v1/documents.py` |
| Per-user processing limit | `MAX_CONCURRENT_PROCESSING_PER_USER` |
| No document content in logs or job errors (only exception type names) | `workers/pipeline.py` |
| Document + account deletion removes stored files and extracted text | delete job |
| Search: owner filter inside Qdrant AND ownership re-check in PostgreSQL | `search_service.py` |
| Vectors removed with documents; deleted docs never returned while removal is pending | delete job, search |
| Inference service internal-only with shared bearer key; Qdrant API key supported | compose |
| Models never downloaded at runtime (`HF_HUB_OFFLINE=1`); no telemetry from Docling/HF | Dockerfile |
| Dev shortcuts (inline jobs, embedded Qdrant, hashing embeddings, extractive LLM, lexical reranker) refused in production | config |
| Prompt injection: passages are tagged data, tag-breaking text neutralised, system rule to ignore embedded instructions, no tools, authorisation before retrieval | `retrieval.py`, prompt `document_qa.v1` |
| Answers validated server-side: fabricated citation ids dropped, uncited claims flagged, numbers checked against sources | `citations.py` |
| External LLM APIs refused unless explicitly enabled | `providers/llm.py` |
| Chat rate limit and one generation per user | chat service |

## Added in Milestone 8

| Control | Where |
|---|---|
| Tenant-isolation test over **every** route (fails on unclassified new routes) | `tests/test_tenant_isolation.py` |
| Usage quotas (storage, documents, pages/month, AI requests/day), admin defaults + per-user overrides | `services/quota_service.py` |
| Per-user rate limits for uploads, AI work and exports | `RATE_LIMIT_*_PER_MINUTE` |
| Malware scanning of uploads (ClamAV, fail-closed) | `security/scanner.py`, compose `--profile av` |
| Sensitive-information warnings (cards, IBAN, Emirates ID, passport, email, phone) — counts only | `security/sensitive.py` |
| Configurable retention for documents and audit events | `services/retention_service.py` |
| AI component status admin-only; API docs off in production | `api/v1/health.py`, `main.py` |
| CI: pip-audit, npm audit, gitleaks, bandit | `.github/workflows/ci.yml` |
| Prometheus alert rules; Grafana dashboard | `infrastructure/` |

Full requirement-by-requirement review: [security-review.md](security-review.md).

## Open

- Breached-password check and MFA for administrators (security-review.md, open items).
- Measure prompt-injection resistance with the real model (`evaluation.rag_eval`).
- Independent penetration test before production use.

## Reporting

Report vulnerabilities privately to the maintainers; do not open public issues.
