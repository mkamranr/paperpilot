# Development

## Setup

```bash
# Backend (Python 3.12+), needs PostgreSQL 16 + Redis (or `docker compose up -d postgres redis`)
cd backend
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload            # http://localhost:8000, API docs at /api/docs
pytest                                    # uses database paperpilot_test
ruff check . && ruff format --check .

# Frontend (Node 22)
cd frontend
npm install
npm run dev                               # http://localhost:5173, proxies /api to :8000
npm test                                  # Vitest + Testing Library
npx playwright test                       # end-to-end against a running stack
```

`scripts/dev-single-process.sh` starts the API with jobs run in-process, an embedded Qdrant and
model-free stand-ins (hashing embeddings, an extractive "LLM" that quotes passages, a lexical
reranker), so every feature works without Docker or model downloads. These stand-ins are
refused when `APP_ENV=production`.

Screenshots for the README: start the dev server on a fresh database, run `npx vite`, then
`node frontend/scripts/screenshots.mjs`.

## Rules (from spec §18)

- Milestone-based. Do not start a milestone until the previous one passes acceptance.
- Routes are thin; rules in services; data access in repositories.
- User-owned data only through `OwnedRepository`. Never filter for security in the frontend.
- No hardcoded models, credentials or limits — use `Settings`.
- All AI through `app/ai/providers` interfaces. No mock results in production paths.
- Every feature: backend + frontend + migration + tests + docs.

## Database migrations

```bash
cd backend
alembic revision --autogenerate -m "describe change"   # review the generated file!
alembic upgrade head
alembic check                                           # fails if models and migrations differ
```

## Tests

- Backend: `pytest` (real PostgreSQL database `paperpilot_test`; rebuilt from migrations each
  run). `TEST_REDIS_URL=redis://localhost:6379/1` runs rate-limit tests against Redis.
- Frontend unit: `npm test`.
- End-to-end: `npx playwright test` with the stack running (`BASE_URL` to override).

## Conventions

- Python: ruff (lint + format), type hints throughout.
- TypeScript: strict mode; feature folders under `src/features/`.
- UI text lives in `src/i18n/messages.ts` (English and Arabic). Use logical CSS
  (`ms-`, `me-`, `start`, `end`) so layouts mirror in RTL.
