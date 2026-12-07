"""Retrieval benchmark: Recall@1/@5 and MRR for labelled question -> (document, page) pairs.

    python -m evaluation.retrieval_eval [--provider hashing|local|remote] [--mode hybrid]

Runs the real parsing/OCR/chunking code and the configured embedding provider, with an
in-memory Qdrant, so it needs no running stack. Use --provider local on a machine with the BGE-M3
weights under MODELS_DIR to measure the production model. A hit counts when the retrieved chunk
is from the right document and its page span covers the labelled page.
"""

import argparse
import asyncio
import json
import uuid
from pathlib import Path

from qdrant_client import AsyncQdrantClient

from app.ai.providers.embeddings import (
    BGEM3LocalProvider,
    EmbeddingProvider,
    HashingEmbeddingProvider,
    RemoteEmbeddingProvider,
)
from app.ai.rag.vector_index import IndexedChunk, SearchFilters, VectorIndex
from app.core.config import get_settings
from app.core.principal import Principal
from app.document_processing.chunking.chunker import Chunker, estimate_tokens
from app.document_processing.ocr.engines import get_engine
from app.document_processing.ocr.pages import ocr_page
from app.document_processing.parsers import parse
from evaluation.metrics import mrr, recall_at_k

TYPES = {".pdf": "pdf", ".txt": "txt", ".docx": "docx", ".png": "png", ".jpg": "jpeg"}


def provider(name: str) -> EmbeddingProvider:
    s = get_settings()
    if name == "hashing":
        return HashingEmbeddingProvider(s.embedding_dimension)
    if name == "local":
        return BGEM3LocalProvider(
            s.model_path(s.embedding_model_path, "bge-m3"),
            s.embedding_model,
            s.embedding_device,
            s.embedding_batch_size,
            s.embedding_max_length,
        )
    return RemoteEmbeddingProvider(
        s.inference_url, s.embedding_model, s.embedding_dimension, s.inference_timeout_seconds
    )


async def run(data: Path, provider_name: str, mode: str) -> dict:
    s = get_settings()
    emb = provider(provider_name)
    index = VectorIndex(AsyncQdrantClient(location=":memory:"), "eval", emb.name, emb.dimension)
    owner = uuid.uuid4()
    principal = Principal(owner, uuid.uuid4(), "user")
    chunker = Chunker(
        s.chunk_target_tokens,
        s.chunk_overlap_tokens,
        s.chunk_max_tokens,
        emb.count_tokens if emb.count_tokens("x") else estimate_tokens,
    )  # type: ignore[arg-type]
    names: dict[uuid.UUID, str] = {}
    spans: dict[uuid.UUID, tuple[int, int]] = {}
    engine = get_engine()
    for path in sorted((data / "corpus").iterdir()):
        ftype = TYPES.get(path.suffix.lower())
        if not ftype:
            continue
        raw = path.read_bytes()
        parsed = parse(ftype, raw, max_pages=s.max_pages_per_document)
        for page in parsed.pages:
            if page.needs_ocr and engine:
                ocr_page(page, ftype, raw, engine)
        chunks = chunker.chunk(parsed)
        doc_id = uuid.uuid4()
        vectors = await emb.embed_documents([c.embedding_text() for c in chunks])
        items = []
        for c, v in zip(chunks, vectors, strict=True):
            cid = uuid.uuid4()
            names[cid] = path.name
            spans[cid] = (c.page_start, c.page_end)
            items.append(
                IndexedChunk(
                    cid,
                    doc_id,
                    owner,
                    None,
                    c.chunk_index,
                    c.page_start,
                    c.page_end,
                    c.language,
                    None,
                    ftype,
                    v,
                )
            )
        await index.upsert(items)

    queries = json.loads((data / "queries.json").read_text("utf-8"))
    ranks: list[int | None] = []
    details = []
    for q in queries:
        hits = await index.search(
            principal, await emb.embed_query(q["q"]), SearchFilters(), limit=10, mode=mode
        )
        rank = next(
            (
                i
                for i, h in enumerate(hits, 1)
                if names[h.chunk_id] == q["doc"]
                and spans[h.chunk_id][0] <= q["page"] <= spans[h.chunk_id][1]
            ),
            None,
        )
        ranks.append(rank)
        details.append({"q": q["q"], "rank": rank, "note": q.get("note")})
    return {
        "provider": emb.name,
        "mode": mode,
        "queries": len(queries),
        "recall@1": round(recall_at_k(ranks, 1), 3),
        "recall@5": round(recall_at_k(ranks, 5), 3),
        "mrr": round(mrr(ranks), 3),
        "details": details,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).parent / "data"))
    ap.add_argument("--provider", default="hashing", choices=["hashing", "local", "remote"])
    ap.add_argument("--mode", default="hybrid", choices=["hybrid", "semantic", "keyword"])
    args = ap.parse_args()
    r = asyncio.run(run(Path(args.data), args.provider, args.mode))
    for d in r["details"]:
        print(f"  rank={d['rank']!s:>4}  {d['q']}" + (f"   [{d['note']}]" if d["note"] else ""))
    print(
        f"\n{r['provider']} / {r['mode']}: Recall@1 {r['recall@1']}  Recall@5 {r['recall@5']}"
        f"  MRR {r['mrr']}  (n={r['queries']})"
    )


if __name__ == "__main__":
    main()
