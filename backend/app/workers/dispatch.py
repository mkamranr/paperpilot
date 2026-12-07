"""Sends job ids to Celery. Always called AFTER the database transaction that created the job has
committed, so a worker can never pick up a job it cannot see. If sending fails, the job stays
`queued` in the database and the recovery task re-dispatches it."""

import uuid
from typing import Protocol

from app.core.logging import get_logger
from app.models.document import JobType

log = get_logger(__name__)

QUEUE_FOR = {
    JobType.PROCESS_DOCUMENT: "document_processing",
    JobType.INDEX_DOCUMENT: "embedding_generation",
    JobType.SUMMARIZE_DOCUMENT: "summarization",
    JobType.COMPARE_DOCUMENTS: "comparison",
    JobType.VERIFY_TRANSLATION: "translation_verification",
    JobType.EXTRACT_DOCUMENT: "extraction",
    JobType.DELETE_DOCUMENT: "default",
}
TASK_FOR = {
    JobType.PROCESS_DOCUMENT: "documents.process",
    JobType.INDEX_DOCUMENT: "documents.index",
    JobType.SUMMARIZE_DOCUMENT: "documents.summarize",
    JobType.COMPARE_DOCUMENTS: "comparisons.run",
    JobType.VERIFY_TRANSLATION: "translations.verify",
    JobType.EXTRACT_DOCUMENT: "extractions.run",
    JobType.DELETE_DOCUMENT: "documents.delete",
}


class JobDispatcher(Protocol):
    def dispatch(self, job_type: str, job_id: uuid.UUID, countdown: int = 0) -> None: ...


class CeleryDispatcher:
    def dispatch(self, job_type: str, job_id: uuid.UUID, countdown: int = 0) -> None:
        from app.workers.celery_app import celery_app

        try:
            celery_app.send_task(
                TASK_FOR[JobType(job_type)],
                args=[str(job_id)],
                queue=QUEUE_FOR[JobType(job_type)],
                countdown=countdown or None,
            )
        except Exception:  # noqa: BLE001 - broker down: recovery task will re-dispatch
            log.warning("job_dispatch_failed", job_id=str(job_id), job_type=job_type)


class InlineDispatcher:
    """Development only: runs jobs as asyncio tasks in the current (API) process."""

    def __init__(self) -> None:
        self._tasks: set = set()

    def dispatch(self, job_type: str, job_id: uuid.UUID, countdown: int = 0) -> None:
        import asyncio

        from app.workers import pipeline

        fns = {
            JobType.PROCESS_DOCUMENT: pipeline.process_document,
            JobType.INDEX_DOCUMENT: pipeline.index_document,
            JobType.SUMMARIZE_DOCUMENT: pipeline.summarize_document,
            JobType.COMPARE_DOCUMENTS: pipeline.compare_documents,
            JobType.VERIFY_TRANSLATION: pipeline.verify_translation,
            JobType.EXTRACT_DOCUMENT: pipeline.extract_document,
            JobType.DELETE_DOCUMENT: pipeline.delete_document,
        }

        async def run() -> None:
            await asyncio.sleep(countdown)
            try:
                await fns[JobType(job_type)](job_id)
            except pipeline.RetryLater as r:
                self.dispatch(job_type, job_id, r.countdown)
            except Exception:  # noqa: BLE001
                log.exception("inline_job_failed", job_id=str(job_id))

        task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


_dispatcher: JobDispatcher | None = None


def get_dispatcher() -> JobDispatcher:
    global _dispatcher
    if _dispatcher is None:
        from app.core.config import get_settings

        inline = get_settings().job_dispatch == "inline"
        _dispatcher = InlineDispatcher() if inline else CeleryDispatcher()
    return _dispatcher


def set_dispatcher(d: JobDispatcher | None) -> None:
    global _dispatcher
    _dispatcher = d
