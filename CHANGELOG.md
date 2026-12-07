# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.8.0] — 2026-11-30

First public pre-release: the complete MVP (milestones 1–8, see [docs/milestones.md](docs/milestones.md)).

### Added
- Accounts and security: registration, sign-in, rotating refresh tokens with reuse detection,
  CSRF protection, lockout and rate limits, sessions, account deletion, admin roles, audit log.
- Documents: validated multi-file upload (PDF, DOCX, TXT, PNG, JPEG), duplicate detection,
  background processing with retries and recovery, PDF viewer, deletion of all derived data.
- Document intelligence: Docling or basic parsing, Tesseract/PaddleOCR for scanned pages,
  structure-aware chunking, BGE-M3 hybrid search in Qdrant, Arabic-aware matching.
- Chat with documents: local LLM (Ollama/vLLM), streamed answers with validated page citations,
  honest "not found", prompt-injection defences, summaries with citations.
- Document comparison: clause alignment, rules for amounts/dates/periods/obligations, severity
  policies, AI explanations that never lower severity, PDF and Word reports.
- Arabic ↔ English translation verification: cross-language alignment, mismatch detection,
  omissions/additions, AI-drafted corrections, reports with a not-certified notice.
- Structured extraction: seven JSON Schema templates, per-value verification, arithmetic
  checks, manual corrections, JSON/CSV/Excel export; Reports hub; summary export.
- Production hardening: usage quotas, malware scanning (ClamAV), retention, sensitive-data
  warnings, Prometheus metrics with Grafana dashboard and alerts, admin console, backups,
  offline bundle, load test, OWASP ASVS L2 review, tenant-isolation tests on every endpoint.
- English and Arabic interface with full right-to-left support; sample documents.

[0.8.0]: https://github.com/mkamranr/paperpilot/releases/tag/v0.8.0
