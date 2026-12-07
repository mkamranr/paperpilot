# Contributing to PaperPilot

Thanks for helping. This document explains how to propose changes.

## Before you start

- For anything larger than a small fix, open an issue first to agree on the approach.
- Security problems: do **not** open a public issue — see [SECURITY.md](SECURITY.md).
- By contributing you agree that your contribution is licensed under the AGPL-3.0-or-later.

## Development setup

See [docs/development.md](docs/development.md). In short: PostgreSQL 16 + Redis, then
`pip install -e ".[dev]"` in `backend/` and `npm install` in `frontend/`.
`scripts/dev-single-process.sh` runs everything without Docker or model downloads.

## Rules the codebase follows

- Routes are thin; business rules live in services; data access in repositories.
- User-owned data is only read through `OwnedRepository` (foreign resources → 404). Every new
  route must be classified in `backend/tests/test_tenant_isolation.py` — the test fails otherwise.
- No hard-coded models, credentials or limits: add a setting in `app/core/config.py` and
  document it in `.env.example`.
- AI goes through the provider interfaces in `app/ai/providers`; prompts are versioned files in
  `app/ai/prompts/templates` — add a new version instead of editing a released one.
- Never log document content.
- UI text lives in `frontend/src/i18n/messages.ts` in **both** English and Arabic; use logical
  CSS (`ms-`, `me-`, `start`, `end`) so layouts mirror in RTL.
- A feature is done when it has backend + frontend + migration (if needed) + tests + docs.

## Pull requests

1. Branch from `main`; keep PRs focused.
2. Run the checks locally:
   ```bash
   cd backend && ruff check . && ruff format --check . && pytest && alembic check
   cd frontend && npm run build && npm test
   ```
3. For schema changes include an Alembic migration (`alembic revision --autogenerate`, then
   review it).
4. Describe what changed and how you tested it; add screenshots for UI changes (in English and
   Arabic when layout is affected).

CI runs linting, all tests, the Docker build and the security scans on every PR.
