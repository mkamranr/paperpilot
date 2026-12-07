#!/usr/bin/env bash
# Runs the MVP acceptance checks (docs/acceptance.md).
#   scripts/acceptance.sh                 # local: backend tests, frontend unit tests, build
#   scripts/acceptance.sh --e2e URL       # + Playwright against a running stack
#   scripts/acceptance.sh --server URL    # + evaluations with the configured models (in Docker)
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:-}"; URL="${2:-http://localhost:8080}"
step() { printf '\n== %s\n' "$*"; }

step "Backend: lint, migrations, tests (incl. tenant isolation over every route)"
( cd backend && ruff check . && ruff format --check . && pytest -q && alembic check )

step "Frontend: type check, unit tests, build"
( cd frontend && npm run build && npx vitest run )

if [ "$MODE" = "--e2e" ] || [ "$MODE" = "--server" ]; then
  step "End-to-end against $URL"
  ( cd frontend && BASE_URL="$URL" npx playwright test --workers=2 )
fi

if [ "$MODE" = "--server" ]; then
  step "Evaluations with the deployed models"
  for e in "ocr_benchmark" "retrieval_eval --provider local" "rag_eval" "comparison_eval --llm" \
           "translation_eval --llm" "extraction_eval --llm"; do
    echo "-- $e"; docker compose exec -T backend python -m evaluation.$e || echo "   (failed: $e)"
  done
  step "Health"
  scripts/health-check.sh "$URL"
fi
echo; echo "Acceptance checks finished."
