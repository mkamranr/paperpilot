"""Celery application. Queues are declared now so worker/scheduler containers are wired from
Milestone 1; document-processing tasks arrive in Milestone 2.

Reliability settings follow the spec (§10): a worker crash must not lose a job.
"""

from celery import Celery
from kombu import Queue

from app.core.config import get_settings

QUEUES = (
    "default",
    "document_processing",
    "ocr_processing",
    "embedding_generation",
    "summarization",
    "comparison",
    "translation_verification",
    "extraction",
    "report_generation",
)

settings = get_settings()

celery_app = Celery("paperpilot", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_queues=[Queue(q) for q in QUEUES],
    task_default_queue="default",
    task_acks_late=True,  # ack only after the task finishes
    task_reject_on_worker_lost=True,  # requeue if the worker dies mid-task
    worker_prefetch_multiplier=1,  # long-running jobs: don't hoard
    task_track_started=True,
    task_serializer="json",
    accept_content=["json"],
    result_expires=86400,
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600},
    include=["app.workers.tasks"],
    beat_schedule={
        "recover-jobs": {"task": "jobs.recover", "schedule": 60.0, "options": {"queue": "default"}},
        "retention-sweep": {
            "task": "retention.sweep",
            "schedule": 3600.0,  # hourly; each pass handles a batch, so backlogs drain steadily
            "options": {"queue": "default"},
        },
    },
)


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"
