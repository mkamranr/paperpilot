"""Celery entry points. Each task runs the async job function on a fresh event loop and a fresh
database engine (asyncpg connections can't be shared across loops)."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.ai.providers.embeddings import reset_async_clients
from app.ai.providers.llm import reset_llm_client
from app.db.session import dispose_engine
from app.workers import pipeline
from app.workers.celery_app import celery_app

T = TypeVar("T")


def _run(fn: Callable[[], Awaitable[T]]) -> T:
    async def _wrapped() -> T:
        try:
            return await fn()
        finally:
            # DB pools and HTTP clients are bound to this event loop; models stay loaded.
            await dispose_engine()
            await reset_async_clients()
            await reset_llm_client()

    return asyncio.run(_wrapped())


@celery_app.task(name="documents.process", bind=True, max_retries=None, acks_late=True)
def process_document_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.process_document(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="documents.index", bind=True, max_retries=None, acks_late=True)
def index_document_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.index_document(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="documents.summarize", bind=True, max_retries=None, acks_late=True)
def summarize_document_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.summarize_document(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="comparisons.run", bind=True, max_retries=None, acks_late=True)
def compare_documents_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.compare_documents(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="translations.verify", bind=True, max_retries=None, acks_late=True)
def verify_translation_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.verify_translation(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="documents.delete", bind=True, max_retries=None, acks_late=True)
def delete_document_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.delete_document(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="jobs.recover")
def recover_jobs_task() -> dict[str, int]:
    return _run(pipeline.recover_jobs)


@celery_app.task(name="extractions.run", bind=True, max_retries=None, acks_late=True)
def extract_document_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    try:
        return _run(lambda: pipeline.extract_document(uuid.UUID(job_id)))
    except pipeline.RetryLater as r:
        raise self.retry(countdown=r.countdown) from None


@celery_app.task(name="retention.sweep")
def retention_sweep_task() -> dict[str, int]:
    return _run(pipeline.retention_sweep)
