"""Milestone 8: quotas, malware scanning, retention, sensitive-data warnings, rate limits,
metrics."""

import asyncio
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.security import utcnow
from app.db.session import get_sessionmaker
from app.models.audit import AuditLog
from app.models.document import Document
from app.security.scanner import ClamAVScanner, set_scanner
from app.security.sensitive import detect
from app.workers import pipeline
from tests.conftest import register_and_login
from tests.test_documents import run_jobs, upload
from tests.test_extraction import INVOICE_EN
from tests.test_isolation_and_admin import make_admin

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def txt(name: str, body: str) -> tuple[str, bytes, str]:
    return (name, body.encode(), "text/plain")


async def admin_user(client: AsyncClient, email: str = "root@example.com"):  # type: ignore[no-untyped-def]
    a = await register_and_login(client, email)
    await make_admin(email)
    return a


# --------------------------------------------------------------------------- quotas
async def test_quota_defaults_overrides_and_usage(client, dispatcher):  # type: ignore[no-untyped-def]
    admin = await admin_user(client)
    u = await register_and_login(client, "quota@example.com")
    r = await client.put(
        "/api/v1/admin/settings",
        headers=admin.headers,
        json={"quota_defaults": {"documents": 1, "ai_requests_per_day": 1}},
    )
    assert r.status_code == 200 and r.json()["quota_defaults"]["documents"] == 1
    bad = await client.put(
        "/api/v1/admin/settings", headers=admin.headers, json={"quota_defaults": {"documents": -3}}
    )
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_setting"
    bad = await client.put(
        "/api/v1/admin/settings", headers=admin.headers, json={"quota_defaults": {"bananas": 3}}
    )
    assert bad.status_code == 400

    assert (await upload(u, txt("a.txt", INVOICE_EN))).status_code == 201
    await run_jobs(dispatcher)
    r = await upload(u, txt("b.txt", "Another document entirely."))
    assert r.status_code == 429 and r.json()["error"]["code"] == "quota_exceeded"
    assert "Document limit reached (1 of 1)" in r.json()["error"]["message"]

    usage = (await client.get("/api/v1/users/me/usage", headers=u.headers)).json()
    assert usage["quotas"]["documents"] == {"used": 1, "limit": 1}
    assert usage["quotas"]["storage_mb"]["limit"] == 20480
    assert usage["retention_days"] is None

    # A per-user override lifts the limit for this user only.
    r = await client.put(
        f"/api/v1/admin/users/{u.user['id']}/quota", headers=admin.headers, json={"documents": 5}
    )
    assert r.json()["override"] == {"documents": 5}
    assert (await upload(u, txt("b.txt", "Another document entirely."))).status_code == 201
    await run_jobs(dispatcher)

    # Daily AI requests: the first extraction is allowed, the second refused.
    doc = (await client.get("/api/v1/documents", headers=u.headers)).json()["items"][0]["id"]
    body = {"document_id": doc, "schema_name": "invoice"}
    assert (
        await client.post("/api/v1/extractions", json=body, headers=u.headers)
    ).status_code == 202
    r = await client.post("/api/v1/extractions", json=body, headers=u.headers)
    assert r.status_code == 429 and r.json()["error"]["code"] == "quota_exceeded"
    r = await client.post(
        f"/api/v1/documents/{doc}/summarize", json={"type": "quick"}, headers=u.headers
    )
    assert r.status_code == 429

    # Back to defaults.
    r = await client.delete(f"/api/v1/admin/users/{u.user['id']}/quota", headers=admin.headers)
    assert r.json()["override"] == {}
    logs = (await client.get("/api/v1/admin/audit-logs", headers=admin.headers)).json()
    assert {"admin.quota_updated", "admin.settings_updated"} <= {e["action"] for e in logs}


async def test_ai_rate_limit(client, dispatcher, settings):  # type: ignore[no-untyped-def]
    old = settings.rate_limit_ai_per_minute
    settings.rate_limit_ai_per_minute = 1
    try:
        u = await register_and_login(client, "rl@example.com")
        await upload(u, txt("a.txt", INVOICE_EN))
        await run_jobs(dispatcher)
        doc = (await client.get("/api/v1/documents", headers=u.headers)).json()["items"][0]["id"]
        body = {"document_id": doc, "schema_name": "invoice"}
        assert (
            await client.post("/api/v1/extractions", json=body, headers=u.headers)
        ).status_code == 202
        r = await client.post("/api/v1/extractions", json=body, headers=u.headers)
        assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    finally:
        settings.rate_limit_ai_per_minute = old


# --------------------------------------------------------------------------- malware
class FakeClamd:
    """Speaks enough of the clamd INSTREAM protocol to test the integration."""

    def __init__(self) -> None:
        self.server: asyncio.base_events.Server | None = None
        self.port = 0

    async def handle(self, reader, writer) -> None:  # type: ignore[no-untyped-def]
        cmd = await reader.readuntil(b"\0")
        if cmd == b"zPING\0":
            writer.write(b"PONG\0")
        else:
            data = b""
            while True:
                size = int.from_bytes(await reader.readexactly(4), "big")
                if size == 0:
                    break
                data += await reader.readexactly(size)
            found = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in data
            writer.write(b"stream: Eicar-Test-Signature FOUND\0" if found else b"stream: OK\0")
        await writer.drain()
        writer.close()

    async def __aenter__(self):  # type: ignore[no-untyped-def]
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:  # type: ignore[no-untyped-def]
        assert self.server
        self.server.close()


async def test_malware_scanner_rejects_infected_uploads(client, dispatcher, settings):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "av@example.com")
    async with FakeClamd() as clamd:
        scanner = ClamAVScanner("127.0.0.1", clamd.port, 5)
        assert await scanner.health() is True
        set_scanner(scanner)
        try:
            r = await upload(u, ("eicar.txt", EICAR, "text/plain"))
            assert r.status_code == 422 and r.json()["error"]["code"] == "malware_detected"
            ok = await upload(u, txt("clean.txt", "A perfectly normal letter."))
            assert ok.status_code == 201
        finally:
            set_scanner(None)
    # Scanner down: fail closed by default, accept when configured to fail open.
    set_scanner(ClamAVScanner("127.0.0.1", clamd.port, 1))
    try:
        r = await upload(u, txt("later.txt", "Uploaded while the scanner is down."))
        assert r.status_code == 503 and r.json()["error"]["code"] == "scanner_unavailable"
        settings.malware_scan_fail_closed = False
        r = await upload(u, txt("later.txt", "Uploaded while the scanner is down."))
        assert r.status_code == 201
    finally:
        settings.malware_scan_fail_closed = True
        set_scanner(None)
    async with get_sessionmaker()() as s:
        actions = (await s.execute(select(AuditLog.action))).scalars().all()
    assert "upload.malware_detected" in actions


# --------------------------------------------------------------------------- retention
async def test_retention_sweep_deletes_old_documents_and_audit_events(client, dispatcher):  # type: ignore[no-untyped-def]
    admin = await admin_user(client)
    u = await register_and_login(client, "ret@example.com")
    r = await client.put(
        "/api/v1/admin/settings",
        headers=admin.headers,
        json={"retention": {"document_days": 30, "audit_log_days": 10}},
    )
    assert r.status_code == 400  # audit events are kept at least 30 days
    r = await client.put(
        "/api/v1/admin/settings",
        headers=admin.headers,
        json={"retention": {"document_days": 30, "audit_log_days": 90}},
    )
    assert r.json()["retention"] == {"document_days": 30, "audit_log_days": 90}
    assert (await client.get("/api/v1/users/me/usage", headers=u.headers)).json()[
        "retention_days"
    ] == 30

    await upload(u, txt("old.txt", "Old document."), txt("new.txt", "New document."))
    await run_jobs(dispatcher)
    async with get_sessionmaker()() as s:
        await s.execute(
            update(Document)
            .where(Document.filename == "old.txt")
            .values(created_at=utcnow() - timedelta(days=40))
        )
        s.add(AuditLog(action="auth.login", created_at=utcnow() - timedelta(days=100)))
        await s.commit()

    counts = await pipeline.retention_sweep()
    assert counts == {"documents": 1, "audit_logs": 1}
    await run_jobs(dispatcher)
    names = [
        d["filename"]
        for d in (await client.get("/api/v1/documents", headers=u.headers)).json()["items"]
    ]
    assert names == ["new.txt"]
    assert await pipeline.retention_sweep() == {"documents": 0, "audit_logs": 0}  # idempotent


# --------------------------------------------------------------------------- sensitive data
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Card 4111 1111 1111 1111", {"payment_card": 1}),
        ("Card 4111 1111 1111 1112", {}),  # fails Luhn
        ("IBAN AE07 0331 2345 6789 0123 456", {"iban": 1}),
        ("Emirates ID 784-1990-1234567-1", {"national_id": 1}),
        ("رقم جواز السفر: P7654321", {"passport": 1}),
        ("Invoice INV-2025-0412 total 10,290.00 on 03/04/2025", {}),
    ],
)
def test_sensitive_detection(text: str, expected: dict) -> None:
    assert detect(text) == expected


async def test_document_reports_sensitive_counts_not_values(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "pii@example.com")
    r = await upload(u, txt("p.txt", "Card 4111 1111 1111 1111. Email a.b@example.ae."))
    doc = r.json()["documents"][0]["id"]
    await run_jobs(dispatcher)
    d = (await client.get(f"/api/v1/documents/{doc}", headers=u.headers)).json()
    assert d["sensitive"] == {
        "payment_card": {"count": 1, "pages": [1]},
        "email": {"count": 1, "pages": [1]},
    }
    assert "4111" not in str(d["sensitive"])


# --------------------------------------------------------------------------- metrics
async def test_metrics_include_runtime_gauges(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "m@example.com")
    await upload(u, txt("a.txt", "Hello."))
    await run_jobs(dispatcher)
    from app.core import metrics

    metrics._last_refresh = 0.0
    body = (await client.get("/metrics")).text
    for name in [
        "paperpilot_jobs{",
        "paperpilot_documents{",
        "paperpilot_storage_bytes",
        "paperpilot_queue_depth{",
        "paperpilot_http_requests_total",
        "paperpilot_quota_rejections_total",
        "paperpilot_malware_scans_total",
    ]:
        assert name in body, name


# --------------------------------------------------------------------------- backup CLI
def test_qdrant_snapshot_and_restore_cli(monkeypatch, capsysbinary) -> None:  # type: ignore[no-untyped-def]
    import io
    import sys

    import httpx

    from app import cli

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path.endswith("/snapshots"):
            return httpx.Response(200, json={"result": {"name": "snap-1.snapshot"}})
        if request.method == "GET":
            return httpx.Response(200, content=b"SNAPSHOT-BYTES")
        return httpx.Response(200, json={"result": True})

    real = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    monkeypatch.setattr(cli, "_qdrant", lambda: ("http://q:6333", {}, "docs"))
    assert cli.qdrant_snapshot() == 0
    assert capsysbinary.readouterr().out == b"SNAPSHOT-BYTES"
    assert calls == [
        ("POST", "/collections/docs/snapshots"),
        ("GET", "/collections/docs/snapshots/snap-1.snapshot"),
        ("DELETE", "/collections/docs/snapshots/snap-1.snapshot"),
    ]
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"SNAPSHOT-BYTES")))
    assert cli.qdrant_restore() == 0
    assert calls[-1] == ("POST", "/collections/docs/snapshots/upload")
