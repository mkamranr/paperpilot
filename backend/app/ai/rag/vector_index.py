"""Qdrant vector index (spec §8.3).

One collection with two named vectors per chunk: "dense" (cosine) and "sparse" (lexical
weights). Every query is built here with a mandatory owner/organisation filter; callers cannot
search without a Principal. Payload carries the ids needed to map hits back to PostgreSQL, which
stays the source of truth for content and permissions.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from app.ai.providers.embeddings import Embedding
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.principal import Principal

log = get_logger(__name__)

DENSE = "dense"
SPARSE = "sparse"
_INDEXED_FIELDS = (
    "owner_id",
    "organization_id",
    "document_id",
    "language",
    "document_type",
    "file_type",
)


class IndexMismatchError(Exception):
    """The collection was built with a different embedding model/dimension."""


@dataclass
class IndexedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    owner_id: uuid.UUID
    organization_id: uuid.UUID | None
    chunk_index: int
    page_start: int
    page_end: int
    language: str | None
    document_type: str | None
    file_type: str
    embedding: Embedding


@dataclass
class SearchFilters:
    document_ids: list[uuid.UUID] | None = None
    languages: list[str] | None = None
    document_types: list[str] | None = None
    file_types: list[str] | None = None


@dataclass
class Hit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    score: float


class VectorIndex:
    def __init__(self, client: AsyncQdrantClient, collection: str, model: str, dimension: int):
        self.client = client
        self.collection = collection
        self.model = model
        self.dimension = dimension
        self._ready = False

    async def ensure_collection(self) -> None:
        if self._ready:
            return
        if await self.client.collection_exists(self.collection):
            info = await self.client.get_collection(self.collection)
            vectors: Any = info.config.params.vectors
            size = vectors[DENSE].size if isinstance(vectors, dict) and DENSE in vectors else None
            if size != self.dimension:
                raise IndexMismatchError(
                    f"Collection {self.collection} has dimension {size}, model needs "
                    f"{self.dimension}. Set QDRANT_COLLECTION to a new name and re-index."
                )
        else:
            await self.client.create_collection(
                self.collection,
                vectors_config={
                    DENSE: models.VectorParams(size=self.dimension, distance=models.Distance.COSINE)
                },
                sparse_vectors_config={SPARSE: models.SparseVectorParams()},
            )
            for field in _INDEXED_FIELDS:
                await self.client.create_payload_index(
                    self.collection, field, models.PayloadSchemaType.KEYWORD
                )
            log.info("qdrant_collection_created", collection=self.collection)
        self._ready = True

    async def upsert(self, chunks: list[IndexedChunk]) -> None:
        await self.ensure_collection()
        points = [
            models.PointStruct(
                id=str(c.chunk_id),
                vector={
                    DENSE: c.embedding.dense,
                    SPARSE: models.SparseVector(
                        indices=c.embedding.sparse.indices, values=c.embedding.sparse.values
                    ),
                },
                payload={
                    "chunk_id": str(c.chunk_id),
                    "document_id": str(c.document_id),
                    "owner_id": str(c.owner_id),
                    "organization_id": str(c.organization_id) if c.organization_id else None,
                    "chunk_index": c.chunk_index,
                    "page_start": c.page_start,
                    "page_end": c.page_end,
                    "language": c.language,
                    "document_type": c.document_type,
                    "file_type": c.file_type,
                    "embedding_model": self.model,
                },
            )
            for c in chunks
        ]
        for i in range(0, len(points), 128):
            await self.client.upsert(self.collection, points=points[i : i + 128], wait=True)

    async def delete_document(self, document_id: uuid.UUID) -> None:
        if not await self.client.collection_exists(self.collection):
            return
        await self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=_match("document_id", [str(document_id)])),
            wait=True,
        )

    def _filter(self, principal: Principal, f: SearchFilters) -> models.Filter:
        owner = [
            models.FieldCondition(
                key="owner_id", match=models.MatchValue(value=str(principal.user_id))
            )
        ]
        if principal.organization_id is not None:
            owner.append(
                models.FieldCondition(
                    key="organization_id",
                    match=models.MatchValue(value=str(principal.organization_id)),
                )
            )
        must: list[Any] = [models.Filter(should=owner)]
        if f.document_ids:
            must.append(_match("document_id", [str(d) for d in f.document_ids]))
        if f.languages:
            must.append(_match("language", f.languages))
        if f.document_types:
            must.append(_match("document_type", f.document_types))
        if f.file_types:
            must.append(_match("file_type", f.file_types))
        return models.Filter(must=must)

    async def search(
        self,
        principal: Principal,
        query: Embedding,
        filters: SearchFilters,
        *,
        limit: int,
        mode: str = "hybrid",
    ) -> list[Hit]:
        await self.ensure_collection()
        flt = self._filter(principal, filters)
        dense_q = query.dense
        sparse_q = models.SparseVector(indices=query.sparse.indices, values=query.sparse.values)
        if mode == "semantic":
            res = await self.client.query_points(
                self.collection, query=dense_q, using=DENSE, query_filter=flt, limit=limit
            )
        elif mode == "keyword":
            if not query.sparse.indices:
                return []
            res = await self.client.query_points(
                self.collection, query=sparse_q, using=SPARSE, query_filter=flt, limit=limit
            )
        else:
            prefetch = [models.Prefetch(query=dense_q, using=DENSE, filter=flt, limit=limit * 4)]
            if query.sparse.indices:
                prefetch.append(
                    models.Prefetch(query=sparse_q, using=SPARSE, filter=flt, limit=limit * 4)
                )
            res = await self.client.query_points(
                self.collection,
                prefetch=prefetch,
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=flt,
                limit=limit,
            )
        return [
            Hit(uuid.UUID(p.payload["chunk_id"]), uuid.UUID(p.payload["document_id"]), p.score)
            for p in res.points
            if p.payload
        ]

    async def health(self) -> bool:
        try:
            await self.client.get_collections()
            return True
        except Exception:  # noqa: BLE001
            return False


def _match(key: str, values: list[str]) -> models.Filter:
    return models.Filter(must=[models.FieldCondition(key=key, match=models.MatchAny(any=values))])


_index: VectorIndex | None = None


def get_vector_index() -> VectorIndex:
    global _index
    if _index is None:
        s = get_settings()
        from app.ai.providers.embeddings import get_embedding_provider

        provider = get_embedding_provider()
        if s.qdrant_url == ":memory:":  # development / tests only
            client = AsyncQdrantClient(location=":memory:")
        elif s.qdrant_url.startswith("path:"):  # development only: embedded on-disk mode
            client = AsyncQdrantClient(path=s.qdrant_url[5:])
        else:
            client = AsyncQdrantClient(
                url=s.qdrant_url,
                api_key=s.qdrant_api_key.get_secret_value() if s.qdrant_api_key else None,
                timeout=30,
            )
        _index = VectorIndex(client, s.qdrant_collection, provider.name, provider.dimension)
    return _index


def set_vector_index(index: VectorIndex | None) -> None:
    global _index
    _index = index
