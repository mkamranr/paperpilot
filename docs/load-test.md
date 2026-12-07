# Load testing

Target (decision 30 Nov 2026): **25 concurrent users** on the CPU reference server, measured
with Locust. Non-AI API routes must keep **p95 < 1 s and no errors**; AI throughput is reported
separately because the CPU LLM is the bottleneck by design (one answer at a time per Ollama
instance).

## Running it

```bash
# on the server (accounts are created directly in the database)
docker compose exec -T backend sh -c "cd /app && PYTHONPATH=. python loadtest/seed.py 25"
# Logins come from one IP; raise the sign-in limit for the test window only:
#   RATE_LIMIT_AUTH_PER_MINUTE=200 docker compose up -d backend
pip install locust
locust -f loadtest/locustfile.py --host https://paperpilot.example \
       --users 25 --spawn-rate 5 --run-time 10m --headless --csv loadtest/results/server
# afterwards: restore RATE_LIMIT_AUTH_PER_MINUTE and delete the accounts
docker compose exec -T backend sh -c "cd /app && PYTHONPATH=. python loadtest/seed.py --delete"
```

The scenario mix per user (weights): browse dashboard/documents/pages 6, lists 3, search 3,
chat question streamed over SSE 2, upload 1, extraction 1, comparison 1. Requests that start AI
work are named `[AI] …`; the chat stream also reports time to first token. Watch the Grafana
"PaperPilot" dashboard during the run (queue depth, job durations, LLM latency).

## Sandbox run (30 Nov 2026) — pipeline check, not a capacity figure

Single uvicorn process with jobs run **in-process** (`scripts/dev-single-process.sh`), embedded
Qdrant, model-free stand-ins (hashing embeddings, extractive LLM), 25 users for 3 minutes:

| | Requests | Failures | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| All requests | 3,190 | **0** | 11 ms | 260 ms | 1.1 s | 2.6 s |
| GET documents/{id} | 376 | 0 | 6 ms | 22 ms | 260 ms | 370 ms |
| POST search | 199 | 0 | 25 ms | 46 ms | 630 ms | 2.6 s |
| GET workspace/dashboard | 376 | 0 | 15 ms | 50 ms | 1.3 s | 2.5 s |
| POST documents/upload | 120 | 0 | 53 ms | 1.4 s | 1.7 s | 1.7 s |
| [AI] chat (stand-in model) | 123 | 0 | 21 ms | 260 ms | 610 ms | 720 ms |

~18 requests/s sustained. The long tails come from document processing running inside the
same API process in this mode; in the Docker stack processing runs in the worker containers.

**Not measured here (needs the real server):** CPU LLM answer time and time to first token
(expect 30–60 s per answer on CPU with qwen3:8b — chat questions queue behind each other),
BGE-M3 embedding latency, OCR throughput. Record the server run in this file before release
and compare p95 of non-AI routes against the 1 s target.
