#!/usr/bin/env bash
# Runs the API with jobs executed in-process and an embedded Qdrant — for local development
# without Docker, Redis workers or the inference service. Needs PostgreSQL and Redis running.
# Uses model-free hashing embeddings unless EMBEDDING_PROVIDER/MODELS_DIR say otherwise.
set -euo pipefail
cd "$(dirname "$0")/../backend"
export APP_ENV=development COOKIE_SECURE=false
export APP_SECRET_KEY="${APP_SECRET_KEY:-dev-secret-key-0123456789-0123456789-abcd}"
export JOB_DISPATCH=inline
# The E2E suite signs in many users from one IP within a minute.
export RATE_LIMIT_AUTH_PER_MINUTE="${RATE_LIMIT_AUTH_PER_MINUTE:-100}"
export QDRANT_URL="${QDRANT_URL:-path:${TMPDIR:-/tmp}/paperpilot-qdrant}"
export STORAGE_LOCAL_PATH="${STORAGE_LOCAL_PATH:-${TMPDIR:-/tmp}/paperpilot-documents}"
export EMBEDDING_PROVIDER="${EMBEDDING_PROVIDER:-hashing}"
# No LLM/reranker needed: the extractive dev provider quotes passages with real citations.
# Point AI_PROVIDER=ollama and LLM_BASE_URL at a running Ollama to use a real model.
export AI_PROVIDER="${AI_PROVIDER:-extractive_dev}"
export RERANKER_PROVIDER="${RERANKER_PROVIDER:-lexical}"
export MODELS_DIR="${MODELS_DIR:-$PWD/../models}"
alembic upgrade head
exec uvicorn app.main:app --port "${PORT:-8000}" --reload
