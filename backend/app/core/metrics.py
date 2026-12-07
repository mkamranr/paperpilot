"""Prometheus metrics. Exposed on /metrics, which nginx does not route publicly."""

import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

REQUESTS = Counter("paperpilot_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram(
    "paperpilot_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)


# --- AI (recorded in the process that calls the model: chat in the API) ---
LLM_LATENCY = Histogram(
    "paperpilot_llm_request_seconds",
    "LLM request duration",
    buckets=(0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300),
)
LLM_TTFT = Histogram(
    "paperpilot_llm_time_to_first_token_seconds",
    "LLM time to first token",
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
)
LLM_TOKENS = Counter("paperpilot_llm_tokens_total", "LLM tokens", ["kind"])
LLM_ERRORS = Counter("paperpilot_llm_errors_total", "LLM requests that failed after retries")
RETRIEVAL_LATENCY = Histogram(
    "paperpilot_retrieval_seconds",
    "Hybrid retrieval (embed + search + rerank)",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
)

# --- Runtime state, refreshed from PostgreSQL/Redis at scrape time (covers worker jobs too,
# without multi-process metric plumbing) ---
JOBS = Gauge("paperpilot_jobs", "Processing jobs by type and status", ["type", "status"])
JOB_DURATION = Gauge(
    "paperpilot_job_duration_seconds",
    "Job duration over the last hour (avg and max) by type",
    ["type", "stat"],
)
JOB_FAILURES = Gauge(
    "paperpilot_job_failures_last_hour", "Failed/dead jobs in the last hour", ["type"]
)
QUEUE_DEPTH = Gauge("paperpilot_queue_depth", "Messages waiting per Celery queue", ["queue"])
DOCUMENTS = Gauge("paperpilot_documents", "Documents by status", ["status"])
STORAGE = Gauge("paperpilot_storage_bytes", "Bytes of stored original documents")
PAGES_PROCESSED = Gauge(
    "paperpilot_pages_processed_last_hour", "Pages processed (OCR incl.)", ["kind"]
)
_last_refresh = 0.0


async def queue_depths() -> dict[str, int]:
    from redis import asyncio as aioredis

    from app.core.config import get_settings
    from app.workers.celery_app import QUEUES

    url = get_settings().redis_url
    if url.startswith("memory://"):
        return {q: 0 for q in QUEUES}
    client = aioredis.from_url(url, socket_timeout=1, socket_connect_timeout=1)
    try:
        pipe = client.pipeline()
        for q in QUEUES:
            pipe.llen(q)
        return dict(zip(QUEUES, [int(n) for n in await pipe.execute()], strict=True))
    except Exception:  # noqa: BLE001
        return {}
    finally:
        await client.aclose()


async def refresh_runtime_gauges(min_interval: float = 10.0) -> None:
    global _last_refresh
    if time.monotonic() - _last_refresh < min_interval:
        return
    _last_refresh = time.monotonic()
    from datetime import timedelta

    from sqlalchemy import func, select

    from app.core.security import utcnow
    from app.db.session import get_sessionmaker
    from app.models.document import Document, ProcessingJob, UsageEvent

    hour_ago = utcnow() - timedelta(hours=1)
    try:
        async with get_sessionmaker()() as s:
            JOBS.clear()
            for jt, st, n in (
                await s.execute(
                    select(ProcessingJob.job_type, ProcessingJob.status, func.count()).group_by(
                        ProcessingJob.job_type, ProcessingJob.status
                    )
                )
            ).all():
                JOBS.labels(jt, str(st)).set(n)
            dur = func.extract("epoch", ProcessingJob.finished_at - ProcessingJob.started_at)
            JOB_DURATION.clear()
            for jt, avg, mx in (
                await s.execute(
                    select(ProcessingJob.job_type, func.avg(dur), func.max(dur))
                    .where(
                        ProcessingJob.finished_at >= hour_ago, ProcessingJob.started_at.is_not(None)
                    )
                    .group_by(ProcessingJob.job_type)
                )
            ).all():
                JOB_DURATION.labels(jt, "avg").set(float(avg or 0))
                JOB_DURATION.labels(jt, "max").set(float(mx or 0))
            JOB_FAILURES.clear()
            for jt, n in (
                await s.execute(
                    select(ProcessingJob.job_type, func.count())
                    .where(
                        ProcessingJob.finished_at >= hour_ago,
                        ProcessingJob.status.in_(["failed", "dead"]),
                    )
                    .group_by(ProcessingJob.job_type)
                )
            ).all():
                JOB_FAILURES.labels(jt).set(n)
            DOCUMENTS.clear()
            total = 0
            for st, n, size in (
                await s.execute(
                    select(
                        Document.status,
                        func.count(),
                        func.coalesce(func.sum(Document.file_size), 0),
                    )
                    .where(Document.deleted_at.is_(None))
                    .group_by(Document.status)
                )
            ).all():
                DOCUMENTS.labels(str(st)).set(n)
                total += int(size)
            STORAGE.set(total)
            for kind in ("pages_processed", "pages_ocr"):
                n = (
                    await s.execute(
                        select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
                            UsageEvent.kind == kind, UsageEvent.created_at >= hour_ago
                        )
                    )
                ).scalar_one()
                PAGES_PROCESSED.labels(kind).set(int(n))
        for q, n in (await queue_depths()).items():
            QUEUE_DEPTH.labels(q).set(n)
    except Exception as exc:  # noqa: BLE001 - metrics must never break the endpoint
        import logging

        logging.getLogger(__name__).warning("metrics_refresh_failed: %s", type(exc).__name__)


def install_metrics(app: FastAPI) -> None:
    @app.middleware("http")
    async def _metrics(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        # Use the route template (e.g. /api/v1/auth/sessions/{session_id}) to bound cardinality.
        route = getattr(request.scope.get("route"), "path", "unmatched")
        LATENCY.labels(request.method, route).observe(time.perf_counter() - start)
        REQUESTS.labels(request.method, route, str(response.status_code)).inc()
        return response

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        await refresh_runtime_gauges()
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
