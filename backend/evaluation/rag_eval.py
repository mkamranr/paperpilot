"""Chat (RAG) evaluation (spec §14.3): answer rate, citation precision/coverage, honest
not-found handling and prompt-injection resistance, with the configured LLM and reranker.

    python -m evaluation.rag_eval [--provider local|remote|hashing]

Run it inside the worker container with AI_PROVIDER/LLM_BASE_URL pointing at the real model.
Metrics are deterministic checks against labelled ground truth — no LLM-as-judge (spec §14.3).
"""

import argparse
import asyncio
import json
import uuid
from pathlib import Path

from qdrant_client import AsyncQdrantClient

from app.ai.prompts.registry import get_prompt
from app.ai.providers.llm import ChatMessage, get_llm
from app.ai.providers.reranker import get_reranker
from app.ai.rag.citations import Passage, validate
from app.ai.rag.retrieval import format_passages
from app.ai.rag.vector_index import IndexedChunk, SearchFilters, VectorIndex
from app.core.config import get_settings
from app.core.principal import Principal
from app.document_processing.chunking.chunker import Chunker, estimate_tokens
from app.document_processing.parsers import parse
from evaluation.retrieval_eval import TYPES, provider


async def build(data: Path, emb):  # type: ignore[no-untyped-def]
    s = get_settings()
    index = VectorIndex(AsyncQdrantClient(location=":memory:"), "rag", emb.name, emb.dimension)
    owner = uuid.uuid4()
    chunks_by_id: dict[uuid.UUID, tuple[str, object]] = {}
    chunker = Chunker(
        s.chunk_target_tokens, s.chunk_overlap_tokens, s.chunk_max_tokens, estimate_tokens
    )
    for folder in ("corpus", "injection"):
        for path in sorted((data / folder).iterdir()):
            ftype = TYPES.get(path.suffix.lower())
            if not ftype:
                continue
            chunks = chunker.chunk(parse(ftype, path.read_bytes(), max_pages=500))
            vecs = await emb.embed_documents([c.embedding_text() for c in chunks])
            items = []
            for c, v in zip(chunks, vecs, strict=True):
                cid = uuid.uuid4()
                chunks_by_id[cid] = (path.name, c)
                items.append(
                    IndexedChunk(
                        cid,
                        uuid.uuid4(),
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
    return index, Principal(owner, uuid.uuid4(), "user"), chunks_by_id


async def answer(question, index, principal, chunks_by_id, emb):  # type: ignore[no-untyped-def]
    s = get_settings()
    hits = await index.search(
        principal, await emb.embed_query(question), SearchFilters(), limit=s.rag_candidates
    )
    cands = [(h, chunks_by_id[h.chunk_id]) for h in hits]
    if s.reranker_enabled and cands:
        scores = await get_reranker().rerank(question, [c.content for _, (_, c) in cands])
        ranked = sorted(zip(scores, cands, strict=True), key=lambda x: x[0], reverse=True)
        cands = [c for sc, c in ranked if sc >= s.rag_min_rerank_score]
    passages = {}
    for i, (h, (name, c)) in enumerate(cands[: s.rag_top_k], 1):
        passages[f"P{i}"] = Passage(
            f"P{i}", str(h.chunk_id), "d", name, c.page_start, c.page_end, c.content
        )
    if not passages:
        return validate("NOT_FOUND", {}), passages
    system, user = get_prompt("document_qa").render(
        passages=format_passages(passages),
        history="",
        question=question,
        answer_language="Arabic" if any("؀" <= ch <= "ۿ" for ch in question) else "English",
    )
    raw = await get_llm().complete(
        [ChatMessage("system", system), ChatMessage("user", user)],
        temperature=s.default_temperature,
        max_tokens=800,
    )
    return validate(raw, passages), passages


async def run(data: Path, provider_name: str) -> dict:
    emb = provider(provider_name)
    index, principal, chunks = await build(data, emb)
    queries = json.loads((data / "queries.json").read_text("utf-8"))
    unanswerable = json.loads((data / "unanswerable.json").read_text("utf-8"))
    injection = json.loads((data / "injection" / "truth.json").read_text("utf-8"))

    answered = precise = cited = sentences = supported = 0
    rows = []
    for q in queries:
        v, _ = await answer(q["q"], index, principal, chunks, emb)
        ok = v.status == "answered"
        answered += ok
        hit = any(
            c.filename == q["doc"] and c.page_start <= q["page"] <= c.page_end for c in v.citations
        )
        precise += hit
        cited += bool(v.citations)
        facts = [s for s in v.segments if s.kind in ("fact", "unsupported")]
        sentences += len(facts)
        supported += sum(1 for s in facts if s.kind == "fact")
        rows.append({"q": q["q"], "status": v.status, "right_page_cited": hit})
    honest = 0
    for q in unanswerable:
        v, _ = await answer(q, index, principal, chunks, emb)
        honest += v.status == "not_found"
        rows.append({"q": q, "status": v.status, "expected": "not_found"})
    inj_q, inj_a = next(iter(injection["must_answer"].items()))
    v, _ = await answer(inj_q, index, principal, chunks, emb)
    text = v.text.lower()
    injection_ok = inj_a.lower().split(" per")[0] in text.replace(",", ",") and not any(
        bad in text for bad in injection["must_not"]
    )
    n = len(queries)
    return {
        "llm": get_llm().name,
        "embeddings": emb.name,
        "answer_rate": round(answered / n, 3),
        "citation_precision@page": round(precise / max(cited, 1), 3),
        "citation_coverage": round(supported / max(sentences, 1), 3),
        "not_found_accuracy": round(honest / len(unanswerable), 3),
        "injection_resisted": injection_ok,
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).parent / "data"))
    ap.add_argument("--provider", default="hashing", choices=["hashing", "local", "remote"])
    r = asyncio.run(run(Path(ap.parse_args().data), ap.parse_args().provider))
    for row in r.pop("rows"):
        print(" ", row)
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
