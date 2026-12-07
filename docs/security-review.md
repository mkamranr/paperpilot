# Security review — OWASP ASVS 4.0.3 Level 2 (Milestone 8, 30 Nov 2026)

Scope: backend API, workers, frontend, Docker Compose deployment. Method: requirement-by-
requirement review of the code, automated checks (ruff `S` rules, bandit, pip-audit,
npm audit, gitleaks in CI) and the tests listed as evidence. Status: **Pass**, **Partial**
(works, with a noted limit) or **Gap** (open item with an owner decision). Requirements that
don't apply (no SOAP, no GraphQL, no WebSockets, no OAuth provider) are left out.

This is a self-review by the implementers. Before handling production documents, commission an
independent penetration test against a deployed instance.

## Summary

| Chapter | Result | Open items |
|---|---|---|
| V1 Architecture | Pass | — |
| V2 Authentication | Partial | breached-password check, MFA for admins |
| V3 Session management | Pass | — |
| V4 Access control | Pass | — |
| V5 Validation, sanitisation, encoding | Pass | — |
| V6 Cryptography | Pass | — |
| V7 Errors and logging | Pass | — |
| V8 Data protection | Partial | encryption at rest is the host's job |
| V9 Communication | Partial | TLS + HSTS at the reverse proxy (deployment) |
| V10 Malicious code | Pass | — |
| V11 Business logic | Pass | — |
| V12 Files and resources | Pass | — |
| V13 API | Pass | — |
| V14 Configuration | Pass | — |

Findings fixed during this review:

1. `GET /health/ai` was public and revealed model names and internal configuration →
   now admin-only (also served as `/admin/models`); `scripts/health-check.sh` checks it is
   protected.
2. Swagger UI / OpenAPI JSON were served in production → off by default in production
   (`API_DOCS_ENABLED` to opt in).
3. A source file contained an invisible right-to-left mark (bandit B613, "trojan source") →
   replaced with an escape sequence; CI now runs bandit.
4. No per-user limit on upload, AI and export requests → `RATE_LIMIT_UPLOAD/AI/EXPORT_PER_MINUTE`.
5. No usage quotas → storage, documents, pages/month and AI requests/day, enforced in services.
6. No malware scanning → ClamAV hook (fail-closed by default when enabled).
7. CORS did not allow `PUT` (needed by new admin endpoints) — added; credentials remain
   limited to the configured origin.

## V1 Architecture

| Req | Status | Evidence |
|---|---|---|
| 1.1 Secure SDLC, threat model | Pass | docs/architecture.md, this review, tests per milestone |
| 1.2 Authentication architecture: one server-side mechanism | Pass | `app/api/deps.py` (`get_principal` on every protected route) |
| 1.4 Access control enforced at a trusted service layer, deny by default | Pass | `OwnedRepository.scoped/get_for`; `tests/test_tenant_isolation.py` fails on any unclassified route |
| 1.5 Input/output architecture; untrusted data never executed | Pass | Pydantic schemas everywhere; documents are data to the LLM (`retrieval.format_passages`) |
| 1.6 Key management | Pass | secrets only from environment; production refuses defaults (`validate_for_production`) |
| 1.8 Data classification | Pass | documents, extracted text, vectors and AI results treated as user-confidential; no content in logs |
| 1.12 File upload architecture | Pass | stored outside web root under generated keys, served only via authorised API |
| 1.14 Configuration architecture | Pass | containers isolated; only nginx exposed; internal services on the private network |

## V2 Authentication

| Req | Status | Evidence / note |
|---|---|---|
| 2.1.1 ≥ 12 chars | Partial | minimum is 10 (`PASSWORD_MIN_LENGTH`, configurable). **Set 12 for ASVS L2 conformance.** |
| 2.1.2–2.1.6 long passwords, Unicode, change password needs current | Pass | `schemas/auth.py`, `/auth/change-password` |
| 2.1.7 check against breached passwords | **Gap** | no offline breach list yet. Option: ship a k-anonymity-free offline list (top 100k) — decision needed |
| 2.2.1 anti-automation | Pass | per-IP + per-account rate limits, lockout after 5 failures (`test_auth.py`) |
| 2.2.3 notify on credential change | Partial | sessions revoked on password change/reset; email notice only if SMTP configured |
| 2.4.1 Argon2id | Pass | `core/security.py` (auto-rehash on login) |
| 2.5 Credential recovery | Pass | single-use hashed reset tokens, 30-min expiry, no enumeration (`test_auth.py`) |
| 2.7/2.8 MFA | **Gap** | not implemented. Recommended for admins before SaaS/public exposure |
| 2.10 Service credentials | Pass | inference service shared key, Qdrant API key, no hard-coded secrets (gitleaks in CI) |

## V3 Session management

| Req | Status | Evidence |
|---|---|---|
| 3.1 No tokens in URLs | Pass | bearer header; refresh token in `HttpOnly; Secure; SameSite=Strict` cookie |
| 3.2 New token on login; high entropy | Pass | 384-bit random refresh tokens (`secrets.token_urlsafe(48)`), rotated on every refresh |
| 3.3 Logout/expiry invalidate; revoke all sessions | Pass | `get_principal` checks the live session row on every request; session list + revoke |
| 3.4 Cookie attributes | Pass | `deps.py`, `COOKIE_SECURE` enforced in production |
| 3.5 Token-based sessions; reuse detection | Pass | refresh reuse revokes the family (`test_auth.py::reuse`) |
| 3.7 Re-authentication for sensitive actions | Pass | password change and account deletion require the current password |

## V4 Access control

| Req | Status | Evidence |
|---|---|---|
| 4.1.1–4.1.3 enforced server-side, least privilege, deny by default | Pass | every route needs `CurrentPrincipal` or `AdminPrincipal`; role read from DB per request |
| 4.1.5 fail securely | Pass | foreign resources → 404 (no existence oracle) |
| 4.2.1 IDOR protection | Pass | `tests/test_tenant_isolation.py`: user B calls **every** route with user A's ids (64 routes, incl. exports, corrections, chat, search filters) |
| 4.2.2 CSRF | Pass | bearer API (not ambient); cookie endpoints use double-submit token |
| 4.3.1 admin interfaces protected | Pass | `/admin/*` and `/health/ai` → 403 for users (tested) |
| 4.3.2 directory browsing / metadata | Pass | nginx: `/metrics` blocked; no autoindex; API docs off in production |
| LLM-specific | Pass | authorisation happens before retrieval; the model never decides access; no tools |

## V5 Validation, sanitisation and encoding

| Req | Status | Evidence |
|---|---|---|
| 5.1 Input validation (types, lengths, allow-lists) | Pass | Pydantic models with bounds on every body/query |
| 5.2 Sanitisation; untrusted HTML | Pass | React escapes output; reports escape with `html.escape`; WeasyPrint has no network access to user URLs |
| 5.3 Output encoding, injection | Pass | SQLAlchemy parameters only; CSV/Excel formula injection neutralised (`extraction_export._safe`, tested) |
| 5.5 Deserialisation | Pass | JSON only; LLM output parsed defensively and schema-validated |
| Prompt injection (LLM01) | Partial | data tagging, tag-breaking neutralised, instruction-ignoring rules, citation validation; **effectiveness with the real model still to be measured** (`rag_eval` injection case) |

## V6 Stored cryptography

| Req | Status | Evidence |
|---|---|---|
| 6.2 Approved algorithms | Pass | Argon2id, HS256 JWT with 256-bit secret, SHA-256 token hashes |
| 6.3 Random values | Pass | `secrets` module |
| 6.4 Secret management | Pass | environment / Docker secrets; refuses `change-me` in production |

## V7 Error handling and logging

| Req | Status | Evidence |
|---|---|---|
| 7.1 No sensitive data in logs | Pass | structlog redaction of secret keys; document text never logged; job errors store exception type names only; PII warnings store counts only |
| 7.2 Security events logged | Pass | audit log: logins, failures, lockouts, password changes, admin actions, quota/settings changes, malware detections, retention deletions, exports, corrections |
| 7.3 Log protection | Pass | audit log admin-only, append-only from the app; retention configurable (min 30 days) |
| 7.4 Generic errors | Pass | JSON error envelope with code + request id; no stack traces |

## V8 Data protection

| Req | Status | Evidence / note |
|---|---|---|
| 8.1 Server-side data protection; caching | Pass | `Cache-Control: no-store` on downloads and exports |
| 8.2 Client-side | Pass | access token in memory only; nothing sensitive in local storage |
| 8.3 Sensitive private data | Partial | deletion of document/account/conversation; configurable retention; export; PII detection warnings. **Encryption at rest = encrypted volumes on the host** (docs/operations.md) |

## V9 Communication

| Req | Status | Note |
|---|---|---|
| 9.1 TLS for all client traffic | Partial | the stack listens on HTTP behind your TLS terminator; enable TLS 1.2+ and **HSTS** there (docs/installation.md). `COOKIE_SECURE` forces HTTPS-only cookies in production |
| 9.2 Server communication | Pass | internal services on the private Docker network; external AI disabled unless `ENABLE_EXTERNAL_AI=true` |

## V10 Malicious code

| Req | Status | Evidence |
|---|---|---|
| 10.2 No back doors, telemetry, time bombs | Pass | telemetry disabled (Grafana, Qdrant, HF, Docling); no outbound calls at runtime |
| 10.3 Integrity of updates/dependencies | Pass | pinned images; pip-audit + npm audit + gitleaks in CI; offline bundle with SHA-256 checksums |

## V11 Business logic

| Req | Status | Evidence |
|---|---|---|
| 11.1 Sequential flow, limits on automated abuse | Pass | rate limits (auth, upload, AI, export, search), per-user processing limit, daily/monthly quotas, one chat generation at a time per user |

## V12 Files and resources

| Req | Status | Evidence |
|---|---|---|
| 12.1 Size/quantity limits | Pass | streaming size cap, page cap, files-per-upload cap, storage quota |
| 12.2 File integrity / type | Pass | magic-byte detection, extension mismatch, zip-bomb checks for DOCX |
| 12.3 File execution / path traversal | Pass | generated storage keys; local store rejects traversal; never executed |
| 12.4 Storage outside web root | Pass | volume / S3, downloads only via authorised API |
| 12.5 Download safety | Pass | `nosniff`, `Content-Disposition`, sandbox CSP for inline view |
| 12.6 SSRF | Pass | no user-supplied URLs are fetched |
| Malware (11.2 of the spec) | Pass | ClamAV hook (`MALWARE_SCANNER=clamav`, `--profile av`), fail-closed |

## V13 API

| Req | Status | Evidence |
|---|---|---|
| 13.1 Generic API security | Pass | authenticated, JSON only, sensible methods, request ids |
| 13.2 RESTful | Pass | method-appropriate routes; CORS restricted to `APP_BASE_URL`; schema validation |

## V14 Configuration

| Req | Status | Evidence |
|---|---|---|
| 14.1 Build/deploy | Pass | reproducible images, non-root containers, CI builds |
| 14.2 Dependencies | Pass | audited in CI; no CDN dependencies in the frontend |
| 14.3 No debug/unintended disclosure | Pass | debug refused in production; docs/AI status/metrics not public |
| 14.4 Security headers | Pass | CSP (self only, `frame-ancestors 'none'`), nosniff, X-Frame-Options, Referrer-Policy, Permissions-Policy; HSTS at TLS terminator |
| 14.5 HTTP request validation | Pass | method allow-list in CORS; nginx body limit |

## Open items (decisions for the product owner)

1. **Breached-password check** (2.1.7): ship an offline list of common/breached passwords?
2. **MFA** (2.7/2.8): TOTP for administrators at least, before any public exposure.
3. Raise `PASSWORD_MIN_LENGTH` default from 10 to 12 for strict L2 conformance.
4. External penetration test on a deployed instance.
5. Measure prompt-injection resistance with the real model (`evaluation.rag_eval`).
