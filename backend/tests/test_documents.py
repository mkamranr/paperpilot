"""Milestone 2: upload, validation, processing pipeline, recovery, isolation and deletion."""

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.core.security import utcnow
from app.db.session import get_sessionmaker
from app.models.document import DocumentPage, JobStatus, ProcessingJob, UsageEvent
from app.workers import pipeline
from tests.conftest import LoggedIn, RecordingDispatcher, register_and_login
from tests.fixtures import (
    PNG_1PX,
    docx_with,
    pdf_scanned_like,
    pdf_with_text,
    zip_not_docx,
)

CONTRACT = "EMPLOYMENT AGREEMENT\nClause 12.2 The notice period is thirty (30) days."
ARABIC = "عقد عمل\nالبند 12.2: مدة الإشعار ثلاثون (30) يوماً ولا يجوز تقليصها."


async def upload(u: LoggedIn, *files: tuple[str, bytes, str]):  # type: ignore[no-untyped-def]
    return await u.client.post(
        "/api/v1/documents/upload",
        files=[("files", f) for f in files],
        headers=u.headers,
    )


async def run_jobs(dispatcher: RecordingDispatcher) -> list[str]:
    """Runs queued jobs, including the index jobs they enqueue. Returns one result per process or
    delete job (index jobs are asserted to succeed)."""
    fns = {
        "process_document": pipeline.process_document,
        "index_document": pipeline.index_document,
        "delete_document": pipeline.delete_document,
    }
    results = []
    while dispatcher.sent:
        job_type, job_id = dispatcher.sent.pop(0)
        result = await fns[job_type](job_id)
        if job_type == "index_document":
            assert result in ("succeeded", "cancelled"), result
        else:
            results.append(result)
    return results


async def test_upload_process_and_read_pdf(client: AsyncClient, dispatcher: RecordingDispatcher):
    u = await register_and_login(client, "pdf@example.com")
    pdf = pdf_with_text([CONTRACT, "Page two: salary AED 10,000 per month."])
    r = await upload(u, ("Employment Agreement.pdf", pdf, "application/pdf"))
    assert r.status_code == 201, r.text
    doc = r.json()["documents"][0]
    assert doc["status"] == "QUEUED"
    assert doc["file_type"] == "pdf"
    assert len(doc["checksum"]) == 64
    assert len(dispatcher.sent) == 1  # dispatched after commit

    assert await run_jobs(dispatcher) == ["succeeded"]

    r = await client.get(f"/api/v1/documents/{doc['id']}", headers=u.headers)
    body = r.json()
    assert body["status"] == "READY"
    assert body["page_count"] == 2
    assert body["language"] == "en"
    assert body["ocr_status"] == "not_needed"

    pages = (await client.get(f"/api/v1/documents/{doc['id']}/pages", headers=u.headers)).json()
    assert [p["page_number"] for p in pages] == [1, 2]
    assert "notice period is thirty (30) days" in pages[0]["extracted_text"]
    assert "AED 10,000" in pages[1]["extracted_text"]

    r = await client.get(f"/api/v1/documents/{doc['id']}/download", headers=u.headers)
    assert r.status_code == 200
    assert r.content == pdf
    assert r.headers["content-type"] == "application/pdf"
    assert "attachment" in r.headers["content-disposition"]
    assert "sandbox" in r.headers["content-security-policy"]


async def test_scanned_pdf_and_image_are_flagged_for_ocr_not_faked(
    client: AsyncClient, dispatcher: RecordingDispatcher, no_ocr: None
):
    """With no OCR engine installed, scanned pages stay flagged instead of getting fake text."""
    u = await register_and_login(client, "scan@example.com")
    r = await upload(
        u,
        ("scan.pdf", pdf_scanned_like(2), "application/pdf"),
        ("photo.png", PNG_1PX, "image/png"),
    )
    assert r.status_code == 201
    assert await run_jobs(dispatcher) == ["succeeded", "succeeded"]
    for d in r.json()["documents"]:
        body = (await client.get(f"/api/v1/documents/{d['id']}", headers=u.headers)).json()
        assert body["status"] == "READY"
        assert body["ocr_status"] == "pending"
        pages = (await client.get(f"/api/v1/documents/{d['id']}/pages", headers=u.headers)).json()
        assert all(p["needs_ocr"] and p["extracted_text"] == "" for p in pages)


async def test_docx_and_arabic_txt(client: AsyncClient, dispatcher: RecordingDispatcher):
    u = await register_and_login(client, "docx@example.com")
    d = docx_with(
        ["Rental agreement", "Rent is due monthly."], table=[["Item", "Amount"], ["Rent", "5000"]]
    )
    r = await upload(
        u,
        ("lease.docx", d, "application/octet-stream"),  # browser type is ignored
        ("عقد.txt", ARABIC.encode(), "text/plain"),
    )
    assert r.status_code == 201, r.text
    docs = {x["file_type"]: x for x in r.json()["documents"]}
    await run_jobs(dispatcher)

    pages = (
        await client.get(f"/api/v1/documents/{docs['docx']['id']}/pages", headers=u.headers)
    ).json()
    assert "Rent is due monthly." in pages[0]["extracted_text"]
    assert "Rent | 5000" in pages[0]["extracted_text"]

    txt = (await client.get(f"/api/v1/documents/{docs['txt']['id']}", headers=u.headers)).json()
    assert txt["filename"] == "عقد.txt"  # Arabic filenames preserved
    assert txt["language"] == "ar"
    pages = (
        await client.get(f"/api/v1/documents/{docs['txt']['id']}/pages", headers=u.headers)
    ).json()
    assert "لا يجوز" in pages[0]["extracted_text"]


@pytest.mark.parametrize(
    ("name", "content", "code", "status"),
    [
        ("evil.pdf", b"MZ\x90\x00 this is an exe" + b"\x00" * 50, "unsupported_file", 415),
        ("notes.pdf", b"plain text pretending to be a pdf", "type_mismatch", 422),
        ("archive.docx", zip_not_docx(), "unsupported_file", 415),
        ("empty.txt", b"", "invalid_file", 422),
    ],
)
async def test_invalid_files_rejected(client: AsyncClient, name, content, code, status):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, f"bad-{uuid.uuid4().hex[:6]}@example.com")
    r = await upload(u, (name, content, "application/pdf"))
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code


async def test_file_too_large(client: AsyncClient, settings):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "big@example.com")
    old = settings.max_upload_size_mb
    settings.max_upload_size_mb = 1
    try:
        r = await upload(u, ("big.txt", b"a" * (1024 * 1024 + 10), "text/plain"))
    finally:
        settings.max_upload_size_mb = old
    assert r.status_code == 413


async def test_duplicate_upload_links_existing(client: AsyncClient):
    u = await register_and_login(client, "dup@example.com")
    data = pdf_with_text([CONTRACT])
    first = (await upload(u, ("a.pdf", data, "application/pdf"))).json()["documents"][0]
    r = await upload(u, ("copy.pdf", data, "application/pdf"))
    assert r.status_code == 409
    assert r.json()["error"]["details"][0]["existing_document_id"] == first["id"]
    # Mixed batch: the new file is accepted, the duplicate is reported with a link.
    r = await upload(
        u, ("copy.pdf", data, "application/pdf"), ("new.txt", b"something new here", "text/plain")
    )
    assert r.status_code == 201
    body = r.json()
    assert len(body["documents"]) == 1
    assert body["errors"][0]["code"] == "duplicate"
    assert body["errors"][0]["existing_document_id"] == first["id"]


async def test_same_file_allowed_for_different_users(client: AsyncClient):
    data = pdf_with_text([CONTRACT])
    a = await register_and_login(client, "same-a@example.com")
    b = await register_and_login(client, "same-b@example.com")
    assert (await upload(a, ("x.pdf", data, "application/pdf"))).status_code == 201
    assert (await upload(b, ("x.pdf", data, "application/pdf"))).status_code == 201


async def test_users_cannot_see_or_touch_each_others_documents(client: AsyncClient):
    a = await register_and_login(client, "owner@example.com")
    b = await register_and_login(client, "intruder@example.com")
    doc = (await upload(a, ("private.txt", b"confidential salary details", "text/plain"))).json()[
        "documents"
    ][0]
    base = f"/api/v1/documents/{doc['id']}"
    for method, path in [
        ("GET", base),
        ("GET", f"{base}/status"),
        ("GET", f"{base}/pages"),
        ("GET", f"{base}/download"),
        ("POST", f"{base}/retry"),
        ("PATCH", base),
        ("DELETE", base),
    ]:
        r = await client.request(
            method, path, headers=b.headers, json={} if method == "PATCH" else None
        )
        assert r.status_code == 404, (method, path, r.status_code)
    listing = (await client.get("/api/v1/documents", headers=b.headers)).json()
    assert listing["total"] == 0
    assert (await client.get(base, headers=a.headers)).status_code == 200


async def test_permanent_failure_and_retry(client: AsyncClient, dispatcher: RecordingDispatcher):
    u = await register_and_login(client, "broken@example.com")
    broken = b"%PDF-1.4\n this is not really a pdf \n%%EOF"
    doc = (await upload(u, ("broken.pdf", broken, "application/pdf"))).json()["documents"][0]
    assert await run_jobs(dispatcher) == ["failed"]
    body = (await client.get(f"/api/v1/documents/{doc['id']}", headers=u.headers)).json()
    assert body["status"] == "FAILED"
    assert body["processing_error"]  # user-safe message
    assert "Traceback" not in body["processing_error"]

    r = await client.post(f"/api/v1/documents/{doc['id']}/retry", headers=u.headers)
    assert r.status_code == 200
    assert r.json()["status"] == "QUEUED"
    assert len(dispatcher.sent) == 1
    r = await client.post(f"/api/v1/documents/{doc['id']}/retry", headers=u.headers)
    assert r.status_code == 409  # only FAILED documents can be retried


async def test_transient_errors_retry_then_dead(
    client: AsyncClient, dispatcher, storage, monkeypatch
):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "flaky@example.com")
    doc = (await upload(u, ("f.txt", b"some text content here", "text/plain"))).json()["documents"][
        0
    ]
    _, job_id = dispatcher.sent.pop()

    async def boom(key: str) -> bytes:
        raise OSError("storage down")

    monkeypatch.setattr(storage, "get_bytes", boom)
    for attempt in (1, 2):
        with pytest.raises(pipeline.RetryLater) as exc:
            await pipeline.process_document(job_id)
        assert exc.value.countdown == pipeline.backoff_seconds(attempt)
        status = (await client.get(f"/api/v1/documents/{doc['id']}", headers=u.headers)).json()
        assert status["status"] == "QUEUED"
    # Third attempt exhausts max_attempts: no more retries.
    assert await pipeline.process_document(job_id) == "dead"
    async with get_sessionmaker()() as s:
        job = await s.get(ProcessingJob, job_id)
        assert job.status == JobStatus.DEAD
        assert job.attempts == 3
    body = (await client.get(f"/api/v1/documents/{doc['id']}", headers=u.headers)).json()
    assert body["status"] == "FAILED"


async def test_job_is_idempotent_and_not_double_claimed(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "idem@example.com")
    await upload(u, ("i.txt", b"idempotent processing text", "text/plain"))
    _, job_id = dispatcher.sent.pop()
    assert await pipeline.process_document(job_id) == "succeeded"
    assert await pipeline.process_document(job_id) == "skipped"  # duplicate delivery
    async with get_sessionmaker()() as s:
        count = (await s.execute(select(func.count()).select_from(DocumentPage))).scalar_one()
    assert count == 1


async def test_crashed_worker_job_is_recovered(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "crash@example.com")
    doc = (await upload(u, ("c.txt", b"text that survives a crash", "text/plain"))).json()[
        "documents"
    ][0]
    _, job_id = dispatcher.sent.pop()
    # Simulate a worker that claimed the job and died 20 minutes ago.
    async with get_sessionmaker()() as s:
        await s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id)
            .values(status="running", attempts=1, heartbeat_at=utcnow() - timedelta(minutes=20))
        )
        await s.commit()
    result = await pipeline.recover_jobs()
    assert result["redispatched"] == 1
    assert dispatcher.sent == [("process_document", job_id)]
    await run_jobs(dispatcher)
    body = (await client.get(f"/api/v1/documents/{doc['id']}", headers=u.headers)).json()
    assert body["status"] == "READY"


async def test_lost_queue_message_is_redispatched(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "lost@example.com")
    await upload(u, ("l.txt", b"message lost in the broker", "text/plain"))
    _, job_id = dispatcher.sent.pop()  # never delivered
    async with get_sessionmaker()() as s:
        await s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id)
            .values(dispatched_at=utcnow() - timedelta(minutes=10))
        )
        await s.commit()
    assert (await pipeline.recover_jobs())["redispatched"] == 1
    assert dispatcher.sent == [("process_document", job_id)]


async def test_delete_removes_file_pages_and_frees_checksum(
    client: AsyncClient, dispatcher, storage
):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "del@example.com")
    data = b"document that will be deleted"
    doc = (await upload(u, ("d.txt", data, "text/plain"))).json()["documents"][0]
    await run_jobs(dispatcher)
    key = f"documents/{u.user['id']}/{doc['id']}/original"
    assert await storage.size(key) == len(data)

    assert (
        await client.delete(f"/api/v1/documents/{doc['id']}", headers=u.headers)
    ).status_code == 204
    # Hidden immediately, before the worker runs.
    assert (
        await client.get(f"/api/v1/documents/{doc['id']}", headers=u.headers)
    ).status_code == 404
    assert (await client.get("/api/v1/documents", headers=u.headers)).json()["total"] == 0
    assert await run_jobs(dispatcher) == ["succeeded"]

    assert not (storage.root / key).exists()
    async with get_sessionmaker()() as s:
        n = (await s.execute(select(func.count()).select_from(DocumentPage))).scalar_one()
    assert n == 0
    # The same file can be uploaded again.
    assert (await upload(u, ("d.txt", data, "text/plain"))).status_code == 201


async def test_delete_during_processing_discards_results(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "race@example.com")
    doc = (await upload(u, ("r.txt", b"racing delete and process", "text/plain"))).json()[
        "documents"
    ][0]
    _, process_job = dispatcher.sent.pop()
    await client.delete(f"/api/v1/documents/{doc['id']}", headers=u.headers)
    assert await pipeline.process_document(process_job) == "cancelled"
    async with get_sessionmaker()() as s:
        n = (await s.execute(select(func.count()).select_from(DocumentPage))).scalar_one()
    assert n == 0


async def test_account_deletion_deletes_documents(client: AsyncClient, dispatcher, storage):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "leaving@example.com")
    doc = (await upload(u, ("bye.txt", b"goodbye document text", "text/plain"))).json()[
        "documents"
    ][0]
    await run_jobs(dispatcher)
    from tests.conftest import PASSWORD

    r = await client.post("/api/v1/users/me/delete", json={"password": PASSWORD}, headers=u.headers)
    assert r.status_code == 204
    assert await run_jobs(dispatcher) == ["succeeded"]
    assert not (storage.root / f"documents/{u.user['id']}/{doc['id']}/original").exists()


async def test_list_filters_rename_and_dashboard(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "list@example.com")
    await upload(
        u,
        ("Invoice March.txt", b"invoice number 1 total 100", "text/plain"),
        ("Contract.txt", b"contract between two parties", "text/plain"),
    )
    r = await client.get("/api/v1/documents?q=invoice", headers=u.headers)
    assert [d["filename"] for d in r.json()["items"]] == ["Invoice March.txt"]
    r = await client.get("/api/v1/documents?q=%25", headers=u.headers)  # LIKE wildcard escaped
    assert r.json()["total"] == 0

    dash = (await client.get("/api/v1/workspace/dashboard", headers=u.headers)).json()
    assert dash["total_documents"] == 2
    assert dash["documents_processing"] == 2
    await run_jobs(dispatcher)
    dash = (await client.get("/api/v1/workspace/dashboard", headers=u.headers)).json()
    assert dash["documents_processing"] == 0
    assert len(dash["recent_documents"]) == 2

    doc_id = dash["recent_documents"][0]["id"]
    r = await client.patch(
        f"/api/v1/documents/{doc_id}", json={"filename": "../../etc/passwd"}, headers=u.headers
    )
    assert r.json()["filename"] == "passwd"  # path components stripped
    r = await client.get("/api/v1/documents?status=READY", headers=u.headers)
    assert r.json()["total"] == 2

    async with get_sessionmaker()() as s:
        kinds = set((await s.execute(select(UsageEvent.kind))).scalars())
    assert {"upload_bytes", "documents_uploaded", "pages_processed"} <= kinds


async def test_processing_limit(client: AsyncClient, settings):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "limit@example.com")
    old = settings.max_concurrent_processing_per_user
    settings.max_concurrent_processing_per_user = 1
    try:
        assert (await upload(u, ("1.txt", b"first queued file", "text/plain"))).status_code == 201
        r = await upload(u, ("2.txt", b"second queued file", "text/plain"))
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "processing_limit"
    finally:
        settings.max_concurrent_processing_per_user = old


async def test_admin_jobs(client: AsyncClient, dispatcher):  # type: ignore[no-untyped-def]
    from tests.test_isolation_and_admin import make_admin

    admin = await register_and_login(client, "jobsadmin@example.com")
    await make_admin("jobsadmin@example.com")
    await upload(admin, ("a.txt", b"admin job listing test", "text/plain"))
    jobs = (await client.get("/api/v1/admin/jobs", headers=admin.headers)).json()
    assert jobs[0]["status"] == "queued"
    summary = (await client.get("/api/v1/admin/jobs/summary", headers=admin.headers)).json()
    assert summary == {"queued": 1}
    usage = (await client.get("/api/v1/admin/usage", headers=admin.headers)).json()
    assert usage["totals"]["documents_uploaded"] == 1
