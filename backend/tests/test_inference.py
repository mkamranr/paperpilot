"""The inference service and the remote client speak the same contract."""

import httpx
import pytest

from app.ai.providers.embeddings import EmbeddingUnavailableError, RemoteEmbeddingProvider
from app.inference import server


@pytest.fixture
async def remote(settings):  # type: ignore[no-untyped-def]
    server._load()  # EMBEDDING_PROVIDER=hashing in tests
    provider = RemoteEmbeddingProvider("http://inference", "hashing-256", 256, timeout=5)
    provider.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app))
    yield provider
    await provider.client.aclose()


async def test_remote_embeddings_roundtrip(remote) -> None:  # type: ignore[no-untyped-def]
    docs = await remote.embed_documents(["notice period thirty days", "مدة الإشعار"])
    q = await remote.embed_query("notice period")
    assert len(docs) == 2 and len(q.dense) == 256 and q.sparse.indices
    assert await remote.health() is True


async def test_remote_rejects_model_mismatch(remote) -> None:  # type: ignore[no-untyped-def]
    remote.name = "BAAI/bge-m3"
    with pytest.raises(EmbeddingUnavailableError, match="Inference service runs"):
        await remote.embed_query("x")


async def test_inference_requires_key_when_configured(remote, settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "inference_api_key", SecretStr("s3cret"))
    with pytest.raises(EmbeddingUnavailableError):
        await remote.embed_query("x")  # client has no key
    remote.client.headers["Authorization"] = "Bearer s3cret"
    assert (await remote.embed_query("x")).dense


async def test_unloaded_model_returns_503(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setitem(server._state, "embedder", None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=server.app), base_url="http://i"
    ) as c:
        assert (await c.post("/embed", json={"texts": ["a"]})).status_code == 503
        assert (await c.get("/health")).json()["embedding_loaded"] is False


async def test_rerank_endpoint_and_remote_client(settings) -> None:  # type: ignore[no-untyped-def]
    from app.ai.providers.reranker import RemoteReranker, RerankerUnavailableError

    server._load()  # RERANKER_PROVIDER=lexical in tests
    client = RemoteReranker("http://inference", "lexical", 5, None)
    client.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app))
    scores = await client.rerank("notice period", ["the notice period is 30 days", "salary"])
    assert scores[0] > scores[1]
    assert await client.health() is True
    client.name = "BAAI/bge-reranker-v2-m3"
    with pytest.raises(RerankerUnavailableError):
        await client.rerank("q", ["p"])
    await client.client.aclose()
