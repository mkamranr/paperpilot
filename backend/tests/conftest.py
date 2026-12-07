import os

# Must be set before the app (and its cached settings) is imported.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://paperpilot:paperpilot@localhost:5432/paperpilot_test"
)
os.environ["APP_ENV"] = "test"
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "memory://")
os.environ["COOKIE_SECURE"] = "false"  # test client talks plain http
os.environ["APP_SECRET_KEY"] = "test-secret-key-that-is-long-enough-0123456789"
os.environ["SMTP_HOST"] = ""
os.environ["CORS_ORIGINS"] = "http://test"
os.environ["EMBEDDING_PROVIDER"] = "hashing"
os.environ["AI_PROVIDER"] = "extractive_dev"
os.environ["RERANKER_PROVIDER"] = "lexical"
os.environ["EMBEDDING_DIMENSION"] = "256"
os.environ["MODELS_DIR"] = "/nonexistent-models"  # Docling PDF models / PaddleOCR absent

import uuid  # noqa: E402
from collections.abc import AsyncIterator, Iterator  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from qdrant_client import AsyncQdrantClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.ai.providers.embeddings import (  # noqa: E402
    HashingEmbeddingProvider,
    set_embedding_provider,
)
from app.ai.rag.vector_index import VectorIndex, set_vector_index  # noqa: E402
from app.core import rate_limit  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_sessionmaker  # noqa: E402
from app.main import app  # noqa: E402
from app.storage import set_storage  # noqa: E402
from app.storage.local import LocalStorage  # noqa: E402
from app.workers.dispatch import set_dispatcher  # noqa: E402

TABLES = (
    "comparison_differences, comparisons, message_feedback, messages, "
    "conversation_documents, conversations, document_summaries, "
    "usage_events, processing_jobs, document_chunks, document_pages, documents, "
    "audit_logs, refresh_tokens, user_sessions, one_time_tokens, organization_members, "
    "organizations, users, extraction_jobs, user_quotas, system_settings"
)

PASSWORD = "correct-horse-42"


@pytest.fixture(scope="session", autouse=True)
def _migrate() -> None:
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option(
        "script_location", os.path.join(os.path.dirname(__file__), "..", "migrations")
    )
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


class RecordingDispatcher:
    """Collects dispatched jobs instead of sending them to Celery; tests run them explicitly."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, uuid.UUID]] = []

    def dispatch(self, job_type: str, job_id: uuid.UUID, countdown: int = 0) -> None:
        self.sent.append((job_type, job_id))


@pytest.fixture(autouse=True)
def storage(tmp_path: Path) -> Iterator[LocalStorage]:
    s = LocalStorage(tmp_path / "storage")
    set_storage(s)
    yield s
    set_storage(None)


@pytest.fixture(autouse=True)
def vector_index() -> Iterator[VectorIndex]:
    """Real Qdrant semantics, in memory."""
    s = get_settings()
    index = VectorIndex(
        AsyncQdrantClient(location=":memory:"), "test_chunks", "hashing-256", s.embedding_dimension
    )
    set_embedding_provider(HashingEmbeddingProvider(s.embedding_dimension))
    set_vector_index(index)
    yield index
    set_vector_index(None)
    set_embedding_provider(None)


@pytest.fixture(autouse=True)
def dispatcher() -> Iterator[RecordingDispatcher]:
    d = RecordingDispatcher()
    set_dispatcher(d)
    yield d
    set_dispatcher(None)


@pytest.fixture(autouse=True)
async def _clean_db() -> AsyncIterator[None]:
    rate_limit.set_backend(rate_limit.MemoryBackend())
    async with get_sessionmaker()() as s:
        await s.execute(text(f"TRUNCATE {TABLES} CASCADE"))
        await s.commit()
    yield


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@dataclass
class LoggedIn:
    client: AsyncClient
    user: dict
    token: str
    headers: dict = field(default_factory=dict)


async def register_and_login(client: AsyncClient, email: str, password: str = PASSWORD) -> LoggedIn:
    r = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": password, "full_name": "T"}
    )
    assert r.status_code == 201, r.text
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    body = r.json()
    return LoggedIn(
        client,
        body["user"],
        body["access_token"],
        {"Authorization": f"Bearer {body['access_token']}"},
    )


@pytest.fixture
def settings():  # type: ignore[no-untyped-def]
    return get_settings()


@pytest.fixture
def no_ocr(settings) -> Iterator[None]:  # type: ignore[no-untyped-def]
    from app.document_processing.ocr import engines

    old = settings.ocr_engine
    settings.ocr_engine = "none"
    engines.get_engine.cache_clear()
    yield
    settings.ocr_engine = old
    engines.get_engine.cache_clear()
