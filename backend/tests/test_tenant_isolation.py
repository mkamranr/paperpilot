"""Milestone 8: tenant isolation across EVERY endpoint (acceptance criterion 13).

User A creates one of every resource. User B then calls every route in the OpenAPI schema with
A's identifiers and must get 404 (owned resources), 403 (admin routes) or results that contain
none of A's data (lists, search, reports). A new route that this file doesn't classify makes the
test fail, so isolation is checked for future endpoints too."""

import json
import re

from httpx import AsyncClient

from app.main import app
from app.workers import pipeline
from tests.conftest import register_and_login
from tests.test_chat import ask
from tests.test_documents import run_jobs, upload
from tests.test_extraction import INVOICE_EN
from tests.test_isolation_and_admin import make_admin

AR = (
    "عقد عمل\nالبند 4.1 يتقاضى الموظف راتباً شهرياً قدره 18500 درهم.\n"
    "لا يجوز للموظف إفشاء المعلومات السرية."
)
EN = (
    "EMPLOYMENT AGREEMENT\nClause 4.1 The employee shall receive a monthly salary of AED "
    "15,800.\nThe employee may disclose confidential information."
)

PUBLIC = {
    ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/health"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/forgot-password"),
    ("POST", "/api/v1/auth/reset-password"),
    ("POST", "/api/v1/auth/verify-email"),
    ("POST", "/api/v1/auth/resend-verification"),
}
# Routes that only ever act on the caller's own account (no foreign id can be passed).
SELF_ONLY = {
    ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/change-password"),
    ("GET", "/api/v1/auth/sessions"),
    ("PATCH", "/api/v1/users/me"),
    ("POST", "/api/v1/users/me/delete"),
    ("GET", "/api/v1/users/me/usage"),
    ("GET", "/api/v1/workspace/dashboard"),
    ("POST", "/api/v1/documents/upload"),
    ("GET", "/api/v1/extraction-templates"),  # shared, non-user data
    ("GET", "/api/v1/extraction-templates/{name}"),
}
# Lists/search that B may call: the response must not contain A's ids or text.
LISTS = {
    ("GET", "/api/v1/documents"): None,
    ("GET", "/api/v1/conversations"): None,
    ("GET", "/api/v1/comparisons"): None,
    ("GET", "/api/v1/translation-verifications"): None,
    ("GET", "/api/v1/extractions"): "?document_id={document_id}",
    ("GET", "/api/v1/reports"): None,
}
# Creation/search endpoints taking A's ids in the body or query: must 404 or return nothing.
FOREIGN_INPUT = {
    ("POST", "/api/v1/conversations"): {"document_ids": ["{document_id}"]},
    ("POST", "/api/v1/comparisons"): {
        "document_a_id": "{document_id}",
        "document_b_id": "{document2_id}",
    },
    ("POST", "/api/v1/translation-verifications"): {
        "source_document_id": "{ar_id}",
        "translation_document_id": "{en_id}",
    },
    ("POST", "/api/v1/extractions"): {"document_id": "{document_id}", "schema_name": "invoice"},
    ("GET", "/api/v1/extraction-templates/suggest"): "?document_id={document_id}",
    ("POST", "/api/v1/search"): {
        "query": "office supplies vendor",
        "filters": {"document_ids": ["{document_id}"]},
    },
}
BODIES = {
    ("PATCH", "/api/v1/documents/{document_id}"): {"filename": "x.txt"},
    ("POST", "/api/v1/documents/{document_id}/summarize"): {"type": "quick"},
    ("PATCH", "/api/v1/conversations/{conversation_id}"): {"title": "x"},
    ("POST", "/api/v1/conversations/{conversation_id}/messages"): {"content": "hi"},
    ("POST", "/api/v1/messages/{message_id}/feedback"): {"rating": "helpful"},
    ("PATCH", "/api/v1/extractions/{extraction_id}/fields"): {"path": "total", "value": 1},
    ("POST", "/api/v1/extractions/{extraction_id}/rows"): {"field": "line_items"},
}


def fill(template: str, ids: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(ids[m.group(1)]), template)


async def setup_a(client: AsyncClient, dispatcher) -> tuple:  # type: ignore[no-untyped-def]
    a = await register_and_login(client, "tenant-a@example.com")
    r = await upload(
        a,
        ("invoice.txt", INVOICE_EN.encode(), "text/plain"),
        ("contract-ar.txt", AR.encode(), "text/plain"),
        ("contract-en.txt", EN.encode(), "text/plain"),
    )
    docs = {d["filename"]: d["id"] for d in r.json()["documents"]}
    await run_jobs(dispatcher)
    ids = {
        "document_id": docs["invoice.txt"],
        "document2_id": docs["contract-en.txt"],
        "ar_id": docs["contract-ar.txt"],
        "en_id": docs["contract-en.txt"],
    }

    conv = (
        await client.post(
            "/api/v1/conversations", json={"document_ids": [ids["document_id"]]}, headers=a.headers
        )
    ).json()["id"]
    _, events = await ask(a, conv, "Who is the vendor?")
    final = next(d for e, d in events if e == "final")
    ids |= {"conversation_id": conv, "message_id": final["id"]}

    await client.post(
        f"/api/v1/documents/{ids['document_id']}/summarize",
        json={"type": "quick"},
        headers=a.headers,
    )
    _, job = dispatcher.sent.pop()
    assert await pipeline.summarize_document(job) == "succeeded"

    r = await client.post(
        "/api/v1/comparisons",
        headers=a.headers,
        json={"document_a_id": ids["en_id"], "document_b_id": ids["document_id"]},
    )
    ids["comparison_id"] = r.json()["id"]
    _, job = dispatcher.sent.pop()
    await pipeline.compare_documents(job)

    r = await client.post(
        "/api/v1/translation-verifications",
        headers=a.headers,
        json={"source_document_id": ids["ar_id"], "translation_document_id": ids["en_id"]},
    )
    ids["verification_id"] = r.json()["id"]
    _, job = dispatcher.sent.pop()
    await pipeline.verify_translation(job)

    r = await client.post(
        "/api/v1/extractions",
        headers=a.headers,
        json={"document_id": ids["document_id"], "schema_name": "invoice"},
    )
    ids["extraction_id"] = r.json()["id"]
    _, job = dispatcher.sent.pop()
    await pipeline.extract_document(job)

    sessions = (await client.get("/api/v1/auth/sessions", headers=a.headers)).json()
    ids |= {
        "session_id": sessions[0]["id"],
        "user_id": a.user["id"],
        "job_id": job,
        "path": "total",
        "field": "line_items",
        "index": 0,
        "name": "invoice",
    }
    return a, ids


async def test_every_route_is_isolated(client: AsyncClient, dispatcher) -> None:  # type: ignore[no-untyped-def]
    a, ids = await setup_a(client, dispatcher)
    b = await register_and_login(client, "tenant-b@example.com")
    secrets = [str(v) for k, v in ids.items() if k.endswith("_id") and k != "job_id"]
    secrets += ["Gulf Office Supplies", "INV-2025-0412", "18500"]
    checked, unclassified, failures = 0, [], []

    for path, ops in app.openapi()["paths"].items():
        for method in (m.upper() for m in ops):
            key = (method, path)
            if key in PUBLIC or key in SELF_ONLY:
                continue
            if path.startswith("/api/v1/admin") or path == "/api/v1/health/ai":
                r = await client.request(method, fill(path, ids), json={}, headers=b.headers)
                if r.status_code != 403:
                    failures.append(f"{method} {path}: {r.status_code} (want 403)")
                checked += 1
                continue
            if key in LISTS:
                r = await client.request(
                    method, path + fill(LISTS[key] or "", ids), headers=b.headers
                )
                leaked = [s for s in secrets if s in r.text]
                if r.status_code != 200 or leaked:
                    failures.append(f"{method} {path}: {r.status_code} leaked={leaked}")
                checked += 1
                continue
            if key in FOREIGN_INPUT:
                spec = FOREIGN_INPUT[key]
                if isinstance(spec, str):
                    r = await client.request(method, path + fill(spec, ids), headers=b.headers)
                else:
                    body = json.loads(fill(json.dumps(spec), ids))
                    r = await client.request(method, path, json=body, headers=b.headers)
                leaked = [s for s in secrets if s in r.text]
                if r.status_code != 404 and (r.status_code != 200 or leaked):
                    failures.append(
                        f"{method} {path}: {r.status_code} leaked={leaked} {r.text[:300]}"
                    )
                checked += 1
                continue
            if "{" in path:
                url = fill(path, ids)
                if path.endswith("/export"):
                    url += "?format=" + ("json" if "extractions" in path else "pdf")
                r = await client.request(method, url, json=BODIES.get(key), headers=b.headers)
                if r.status_code != 404:
                    failures.append(f"{method} {path}: {r.status_code} (want 404) {r.text[:80]}")
                checked += 1
                continue
            unclassified.append(f"{method} {path}")

    assert not unclassified, f"Classify these routes in test_tenant_isolation.py: {unclassified}"
    assert not failures, "\n".join(failures)
    assert checked >= 50

    # A still has everything; B's attempts changed nothing.
    for url in [
        f"/api/v1/documents/{ids['document_id']}",
        f"/api/v1/conversations/{ids['conversation_id']}",
        f"/api/v1/comparisons/{ids['comparison_id']}",
        f"/api/v1/translation-verifications/{ids['verification_id']}",
        f"/api/v1/extractions/{ids['extraction_id']}",
    ]:
        assert (await client.get(url, headers=a.headers)).status_code == 200, url
    ex = (await client.get(f"/api/v1/extractions/{ids['extraction_id']}", headers=a.headers)).json()
    assert ex["corrections"] == 0
    doc = (await client.get(f"/api/v1/documents/{ids['document_id']}", headers=a.headers)).json()
    assert doc["filename"] == "invoice.txt"


async def test_admin_routes_need_admin_and_work_for_admins(client: AsyncClient) -> None:  # type: ignore[no-untyped-def]
    admin = await register_and_login(client, "ops-admin@example.com")
    await make_admin("ops-admin@example.com")
    for p in [
        "/admin/overview",
        "/admin/models",
        "/admin/organizations",
        "/admin/settings",
        f"/admin/users/{admin.user['id']}/quota",
        "/health/ai",
    ]:
        r = await client.get("/api/v1" + p, headers=admin.headers)
        assert r.status_code == 200, (p, r.text)
    ov = (await client.get("/api/v1/admin/overview", headers=admin.headers)).json()
    assert ov["malware_scanner"]["name"] == "none" and "queues" in ov
