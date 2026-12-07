"""Milestone 3: OCR, parsing, chunking, indexing and search."""

import io
import uuid

import docx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.ai.providers.embeddings import EmbeddingUnavailableError, set_embedding_provider
from app.db.session import get_sessionmaker
from app.document_processing.chunking.chunker import Chunker, estimate_tokens
from app.document_processing.normalization.text import guess_language, normalize_for_matching
from app.document_processing.ocr import engines
from app.document_processing.parsers import docling_parser
from app.document_processing.types import Block, BlockType, ParsedDocument, ParsedPage
from app.models.document import DocumentChunk
from app.services.search_service import make_snippet
from app.workers import pipeline
from tests.conftest import LoggedIn, register_and_login
from tests.fixtures import image_png, pdf_with_text, scanned_pdf
from tests.test_documents import run_jobs, upload

needs_tesseract = pytest.mark.skipif(
    not engines.TesseractEngine.available("tesseract", ["ar", "en"]),
    reason="tesseract with ara+eng not installed",
)

AR_LINES = [
    ("عقد عمل", "rtl"),
    ("البند الأول: مدة الإشعار ثلاثون يوماً ولا يجوز تقليصها", "rtl"),
    ("الراتب الشهري 10000 درهم", "rtl"),
]
EN_LINES = [
    ("EMPLOYMENT CONTRACT", "ltr"),
    ("Clause 1: The notice period is thirty days.", "ltr"),
]


async def doc_json(u: LoggedIn, doc_id: str) -> dict:
    return (await u.client.get(f"/api/v1/documents/{doc_id}", headers=u.headers)).json()


async def pages_json(u: LoggedIn, doc_id: str) -> list[dict]:
    return (await u.client.get(f"/api/v1/documents/{doc_id}/pages", headers=u.headers)).json()


async def search(u: LoggedIn, query: str, **body) -> list[dict]:  # type: ignore[no-untyped-def]
    r = await u.client.post("/api/v1/search", json={"query": query, **body}, headers=u.headers)
    assert r.status_code == 200, r.text
    return r.json()["results"]


# --------------------------------------------------------------------------- OCR
@needs_tesseract
async def test_scanned_arabic_english_pdf_is_ocrd(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "ocr@example.com")
    pdf = scanned_pdf([AR_LINES, EN_LINES])
    doc = (await upload(u, ("scan.pdf", pdf, "application/pdf"))).json()["documents"][0]
    assert await run_jobs(dispatcher) == ["succeeded"]

    d = await doc_json(u, doc["id"])
    assert d["status"] == "READY"
    assert d["ocr_status"] == "completed"
    assert d["ocr_engine"] == "tesseract"
    assert d["ocr_confidence"] > 0.7
    assert d["language"] == "mixed"

    pages = await pages_json(u, doc["id"])
    assert pages[0]["ocr_used"] and not pages[0]["needs_ocr"]
    assert pages[0]["language"] == "ar"
    folded = normalize_for_matching(pages[0]["extracted_text"])
    assert "مده الاشعار" in folded  # logical (reading) order, not visual
    assert "notice period" in pages[1]["extracted_text"]
    # Boxes are in PDF points on an A4 page (595 x 842).
    block = pages[0]["blocks"][0]
    assert block["source"] == "ocr" and 0 < block["bbox"][2] <= 600
    assert pages[0]["width"] == pytest.approx(595.2, abs=1)

    # Searchable, including Arabic spelling variants (hamza / ta marbuta).
    hits = await search(u, "مدة الاشعار")
    assert hits and hits[0]["document_id"] == doc["id"]
    assert hits[0]["from_ocr"] is True


@needs_tesseract
async def test_image_upload_is_ocrd(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "img@example.com")
    png = image_png([("INVOICE 2024-117", "ltr"), ("Total due: 4,250 AED", "ltr")])
    doc = (await upload(u, ("invoice.png", png, "image/png"))).json()["documents"][0]
    await run_jobs(dispatcher)
    pages = await pages_json(u, doc["id"])
    assert "4,250" in pages[0]["extracted_text"]
    assert pages[0]["width"] == 1600  # image pages are measured in pixels


@needs_tesseract
async def test_low_confidence_ocr_is_flagged_through_to_search(client, dispatcher, settings):  # type: ignore[no-untyped-def]
    """Uncertain OCR must never look like verified text: the flag reaches pages and search hits.
    (Real-world OCR quality is measured by scripts/eval/ocr_benchmark.py, not here: engine
    confidence is not a reliable quality signal on its own.)"""
    u = await register_and_login(client, "lowconf@example.com")
    old = settings.ocr_low_confidence
    settings.ocr_low_confidence = 0.99  # treat everything as uncertain
    try:
        doc = (await upload(u, ("s.pdf", scanned_pdf([EN_LINES]), "application/pdf"))).json()[
            "documents"
        ][0]
        await run_jobs(dispatcher)
        assert (await pages_json(u, doc["id"]))[0]["low_confidence"] is True
        hit = (await search(u, "notice period"))[0]
        assert hit["from_ocr"] is True and hit["low_ocr_confidence"] is True
    finally:
        settings.ocr_low_confidence = old


async def test_without_ocr_engine_scans_stay_pending(client, dispatcher, no_ocr):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "noocr@example.com")
    doc = (await upload(u, ("s.pdf", scanned_pdf([EN_LINES]), "application/pdf"))).json()[
        "documents"
    ][0]
    await run_jobs(dispatcher)
    d = await doc_json(u, doc["id"])
    assert d["status"] == "READY" and d["ocr_status"] == "pending" and d["chunk_count"] == 0
    assert (await pages_json(u, doc["id"]))[0]["needs_ocr"] is True


# --------------------------------------------------------------------------- parsing
@pytest.mark.skipif(not docling_parser.installed(), reason="docling not installed")
async def test_docx_uses_docling_with_structure(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "docling@example.com")
    d = docx.Document()
    d.add_heading("Employment Contract", 0)
    d.add_heading("5. Termination", 1)
    d.add_heading("5.2 Notice", 2)
    d.add_paragraph("Either party may terminate with thirty (30) days written notice.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Item", "Amount"
    t.cell(1, 0).text, t.cell(1, 1).text = "Salary", "10,000"
    buf = io.BytesIO()
    d.save(buf)
    doc = (await upload(u, ("c.docx", buf.getvalue(), "application/octet-stream"))).json()[
        "documents"
    ][0]
    await run_jobs(dispatcher)
    assert (await doc_json(u, doc["id"]))["parser"] == "docling"
    blocks = (await pages_json(u, doc["id"]))[0]["blocks"]
    assert [b["type"] for b in blocks][:3] == ["heading", "heading", "heading"]
    assert any(b["type"] == "table" and "Salary" in b["text"] for b in blocks)
    hits = await search(u, "terminate written notice")
    assert hits[0]["section"] == "Employment Contract > 5. Termination > 5.2 Notice"


async def test_pdf_without_docling_models_falls_back_to_basic(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "basic@example.com")
    doc = (
        await upload(u, ("a.pdf", pdf_with_text(["Hello world contract text"]), "application/pdf"))
    ).json()["documents"][0]
    await run_jobs(dispatcher)
    assert (await doc_json(u, doc["id"]))["parser"] == "basic"


# --------------------------------------------------------------------------- chunking
def _doc(*pages: list[Block]) -> ParsedDocument:
    return ParsedDocument([ParsedPage(i + 1, list(b)) for i, b in enumerate(pages)], True, "t")


def test_chunker_respects_target_overlap_and_pages() -> None:
    para = "This sentence explains a contractual obligation in some detail. " * 10
    blocks = [Block(BlockType.PARAGRAPH, para) for _ in range(8)]
    chunks = Chunker(300, 60, 400).chunk(_doc(blocks[:4], blocks[4:]))
    assert len(chunks) > 2
    assert all(c.token_count <= 400 for c in chunks)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert any(c.page_start == 1 and c.page_end == 2 for c in chunks)  # spans a page break
    # Consecutive chunks overlap.
    tail = chunks[0].content[-80:]
    assert tail.split(".")[-2].strip() in chunks[1].content


def test_chunker_section_paths_and_heading_boundaries() -> None:
    long = "Detailed definition text for the agreement. " * 30
    chunks = Chunker(200, 30, 260).chunk(
        _doc(
            [
                Block(BlockType.HEADING, "1 Definitions", level=1),
                Block(BlockType.PARAGRAPH, long),
                Block(BlockType.HEADING, "2 Termination", level=1),
                Block(BlockType.HEADING, "2.1 Notice", level=2),
                Block(BlockType.PARAGRAPH, "The notice period is thirty (30) days."),
            ]
        )
    )
    last = chunks[-1]
    assert last.section_path == "2 Termination > 2.1 Notice"
    assert "Definitions" not in last.content  # no overlap across sections
    assert last.embedding_text().startswith("2 Termination > 2.1 Notice\n")


def test_chunker_splits_long_tables_keeping_header() -> None:
    rows = ["| Item | Amount |", "|---|---|"] + [
        f"| Line item {i} | {i * 10} |" for i in range(300)
    ]
    chunks = Chunker(200, 0, 250).chunk(_doc([Block(BlockType.TABLE, "\n".join(rows))]))
    assert len(chunks) > 3
    assert all(c.content.startswith("| Item | Amount |") for c in chunks)


def test_chunker_splits_arabic_sentences() -> None:
    sentence = "يلتزم الموظف بإشعار صاحب العمل كتابياً قبل ثلاثين يوماً من تاريخ الاستقالة. "
    chunks = Chunker(120, 20, 150).chunk(_doc([Block(BlockType.PARAGRAPH, sentence * 20)]))
    assert len(chunks) > 2
    assert all(c.language == "ar" for c in chunks)
    assert all(c.content.rstrip().endswith(".") for c in chunks[:-1])


def test_chunker_carries_ocr_confidence_and_bboxes() -> None:
    blocks = [
        Block(
            BlockType.PARAGRAPH,
            "Scanned clause one.",
            bbox=(10, 10, 100, 20),
            confidence=0.9,
            source="ocr",
        ),
        Block(
            BlockType.PARAGRAPH,
            "Scanned clause two.",
            bbox=(10, 30, 100, 40),
            confidence=0.55,
            source="ocr",
        ),
    ]
    (chunk,) = Chunker().chunk(_doc(blocks))
    assert chunk.has_ocr and chunk.min_ocr_confidence == 0.55
    assert chunk.bboxes == [
        {"page": 1, "bbox": [10, 10, 100, 20]},
        {"page": 1, "bbox": [10, 30, 100, 40]},
    ]


def test_text_helpers() -> None:
    assert normalize_for_matching("إشعارٌ ثلاثون ٣٠ مدّة") == "اشعار ثلاثون 30 مده"
    assert guess_language("The parties agree that the salary shall be paid monthly") == "en"
    assert guess_language("يلتزم الطرفان بأحكام هذا العقد وملاحقه") == "ar"
    assert estimate_tokens("one two three") >= 3
    assert "notice" in make_snippet(
        "x " * 400 + "the notice period is 30 days" + " y" * 400, "notice period"
    )


# --------------------------------------------------------------------------- search
async def _corpus(client, dispatcher) -> tuple[LoggedIn, dict[str, str]]:  # type: ignore[no-untyped-def]
    u = await register_and_login(client, f"search-{uuid.uuid4().hex[:6]}@example.com")
    files = {
        "contract": (
            "contract.pdf",
            pdf_with_text(
                [
                    "EMPLOYMENT AGREEMENT\nClause 12.2 The notice period is thirty (30) days.",
                    "Clause 14 Termination for cause requires a written warning.",
                ]
            ),
            "application/pdf",
        ),
        "invoice": (
            "invoice.txt",
            b"Invoice INV-2024-117\nVendor: Gulf Office Supplies\n"
            b"Total amount due: 4,250 AED including VAT",
            "text/plain",
        ),
        "arabic": (
            "lease.txt",
            "عقد إيجار\nيجب دفع الإيجار في بداية كل شهر.\nمدة الإشعار ستون يوماً.".encode(),
            "text/plain",
        ),
    }
    ids = {}
    for key, f in files.items():
        ids[key] = (await upload(u, f)).json()["documents"][0]["id"]
    assert await run_jobs(dispatcher) == ["succeeded"] * 3
    return u, ids


async def test_search_hybrid_keyword_semantic_and_filters(client, dispatcher):  # type: ignore[no-untyped-def]
    u, ids = await _corpus(client, dispatcher)
    hits = await search(u, "notice period thirty days")
    assert hits[0]["document_id"] == ids["contract"]
    assert hits[0]["page_start"] == 1
    assert "notice period" in hits[0]["snippet"]

    page2 = await search(u, "termination written warning", mode="keyword")
    assert page2[0]["document_id"] == ids["contract"]
    assert page2[0]["page_start"] <= 2 <= page2[0]["page_end"]  # short doc: one chunk, 2 pages

    assert (await search(u, "Gulf Office Supplies", mode="semantic"))[0]["document_id"] == ids[
        "invoice"
    ]
    ar = await search(u, "الإيجار")
    assert ar[0]["document_id"] == ids["arabic"] and ar[0]["language"] == "ar"

    only_invoice = await search(u, "notice", filters={"document_ids": [ids["invoice"]]})
    assert all(h["document_id"] == ids["invoice"] for h in only_invoice)
    pdf_only = await search(u, "amount due", filters={"file_type": ["pdf"]})
    assert all(h["document_id"] == ids["contract"] for h in pdf_only)


async def test_search_never_returns_other_users_documents(client, dispatcher):  # type: ignore[no-untyped-def]
    owner, ids = await _corpus(client, dispatcher)
    intruder = await register_and_login(client, "intruder-search@example.com")
    assert await search(intruder, "notice period thirty days") == []
    # Even asking for the owner's document ids explicitly.
    assert await search(intruder, "notice", filters={"document_ids": list(ids.values())}) == []


async def test_deleted_documents_leave_the_index(client, dispatcher, vector_index):  # type: ignore[no-untyped-def]
    u, ids = await _corpus(client, dispatcher)
    before = (await vector_index.client.count(vector_index.collection)).count
    await client.delete(f"/api/v1/documents/{ids['contract']}", headers=u.headers)
    # Hidden from search immediately (DB re-check), before the delete job runs.
    assert all(h["document_id"] != ids["contract"] for h in await search(u, "notice period"))
    await run_jobs(dispatcher)
    after = (await vector_index.client.count(vector_index.collection)).count
    assert after < before
    async with get_sessionmaker()() as s:
        left = (
            (
                await s.execute(
                    select(DocumentChunk).where(
                        DocumentChunk.document_id == uuid.UUID(ids["contract"])
                    )
                )
            )
            .scalars()
            .all()
        )
    assert left == []


class _DownEmbeddings:
    name = "hashing-256"
    dimension = 256

    async def embed_documents(self, texts):  # type: ignore[no-untyped-def]
        raise EmbeddingUnavailableError("down")

    async def embed_query(self, text):  # type: ignore[no-untyped-def]
        raise EmbeddingUnavailableError("down")

    def count_tokens(self, text):  # type: ignore[no-untyped-def]
        return None

    async def health(self) -> bool:
        return False


async def test_indexing_failure_retries_then_fails_with_clear_message(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "embdown@example.com")
    doc = (await upload(u, ("a.txt", b"text to be indexed later", "text/plain"))).json()[
        "documents"
    ][0]
    _, process_job = dispatcher.sent.pop()
    assert await pipeline.process_document(process_job) == "succeeded"
    assert (await doc_json(u, doc["id"]))["status"] == "INDEXING"
    _, index_job = dispatcher.sent.pop()

    set_embedding_provider(_DownEmbeddings())  # type: ignore[arg-type]
    for _ in range(2):
        with pytest.raises(pipeline.RetryLater):
            await pipeline.index_document(index_job)
    assert await pipeline.index_document(index_job) == "dead"
    d = await doc_json(u, doc["id"])
    assert d["status"] == "FAILED" and "indexing for search failed" in d["processing_error"]

    r = await client.post("/api/v1/search", json={"query": "x"}, headers=u.headers)
    assert r.status_code == 503 and r.json()["error"]["code"] == "search_unavailable"


async def test_admin_reindex_and_ai_health(client, dispatcher):  # type: ignore[no-untyped-def]
    from tests.test_isolation_and_admin import make_admin

    u, _ = await _corpus(client, dispatcher)
    await make_admin(u.user["email"])
    r = await client.post("/api/v1/admin/reindex", headers=u.headers)
    assert r.json() == {"queued": 3}
    assert await run_jobs(dispatcher) == []  # index jobs only
    assert (await search(u, "notice period"))[0]["page_start"] == 1

    health = (await client.get("/api/v1/health/ai", headers=u.headers)).json()
    assert health["embeddings"]["ready"] is True
    assert health["vector_index"]["reachable"] is True
    assert set(health["ocr"]) >= {"selected", "tesseract_available", "paddleocr_available"}
    assert health["parser"]["docling_pdf_models"] is False
