#!/usr/bin/env bash
# Checks that the stack is up. Usage: scripts/health-check.sh [base_url]
set -euo pipefail
BASE="${1:-http://localhost:${HTTP_PORT:-8080}}"
fail=0
check() {
  local name="$1" url="$2"
  if body=$(curl -fsS --max-time 5 "$url"); then echo "OK    $name  $body"; else echo "FAIL  $name  ($url)"; fail=1; fi
}
check "api-live" "$BASE/api/v1/health/live"
check "api-ready" "$BASE/api/v1/health"
# AI component status is admin-only (Administration -> Models); it must not be public.
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE/api/v1/health/ai" || true)
if [ "$code" = "401" ]; then echo "OK    ai-status protected (401 without login)"; else echo "FAIL  /api/v1/health/ai returned $code without login"; fail=1; fi
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE/metrics" || true)
if [ "$code" = "404" ] || [ "$code" = "403" ]; then echo "OK    /metrics not public ($code)"; else echo "WARN  /metrics answered $code through the edge"; fi
check "frontend" "$BASE/"
docker compose ps --format 'table {{.Service}}\t{{.Status}}' 2>/dev/null || true
exit $fail
