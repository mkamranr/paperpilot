"""Milestone 5: document comparison."""

import io
import time
from pathlib import Path

import docx
import pytest
from httpx import AsyncClient
from pypdf import PdfReader

from app.ai.comparison.engine import _parse_llm, compare
from app.ai.comparison.rules import compare_pair, numbers
from app.ai.providers.llm import set_llm
from app.workers import pipeline
from tests.conftest import LoggedIn, RecordingDispatcher, register_and_login
from tests.test_chat import ScriptedLLM
from tests.test_documents import run_jobs, upload

DATA = Path(__file__).parent.parent / "evaluation" / "data" / "comparison"


async def ready(u: LoggedIn, dispatcher: RecordingDispatcher, name: str, text: str) -> str:
    doc = (await upload(u, (name, text.encode(), "text/plain"))).json()["documents"][0]["id"]
    await run_jobs(dispatcher)
    return doc


async def run_comparison(u, dispatcher, a: str, b: str) -> str:  # type: ignore[no-untyped-def]
    r = await u.client.post(
        "/api/v1/comparisons", json={"document_a_id": a, "document_b_id": b}, headers=u.headers
    )
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "queued"
    job_type, job_id = dispatcher.sent.pop()
    assert job_type == "compare_documents"
    assert await pipeline.compare_documents(job_id) == "succeeded"
    return r.json()["id"]


@pytest.fixture
def no_llm_review(settings):  # type: ignore[no-untyped-def]
    old = settings.comparison_llm_enabled
    settings.comparison_llm_enabled = False
    yield
    settings.comparison_llm_enabled = old


# --------------------------------------------------------------------------- rules
def test_numbers_include_words_and_arabic_digits() -> None:
    assert numbers("thirty (30) days") == ["30", "30"]
    assert numbers("١٨٬٥٠٠ درهم") == ["18500"]
    assert numbers("AED 18,500.50") == ["18500.50"]


@pytest.mark.parametrize(
    ("a", "b", "flag"),
    [
        (
            "The employee must notify the employer.",
            "The employee may notify the employer.",
            "obligation_change:obligation->permission",
        ),
        (
            "The tenant may sublet.",
            "The tenant may not sublet.",
            "obligation_change:permission->prohibition",
        ),
        (
            "يجب على الموظف إشعار صاحب العمل.",
            "يجوز للموظف إشعار صاحب العمل.",
            "obligation_change:obligation->permission",
        ),
        ("The fee is refundable.", "The fee is not refundable.", "negation_flip"),
        ("Starts on 1 January 2025.", "Starts on 1 March 2025.", "date_change"),
        ("A fee of 5% applies.", "A fee of 7% applies.", "percentage_change"),
    ],
)
def test_meaning_rules(a: str, b: str, flag: str) -> None:
    assert flag in compare_pair(a, b).flags


def test_llm_output_parsing_is_defensive() -> None:
    raw = (
        'Sure! [{"id": 1, "severity": "low", "category": "MODIFIED", "explanation": "x"},'
        '{"id": 2, "severity": "catastrophic"}, {"bad": true}]'
    )
    parsed = _parse_llm(raw)
    assert list(parsed) == [1]
    assert _parse_llm("not json") == {}


# --------------------------------------------------------------------------- end to end
async def test_contract_comparison_end_to_end(client: AsyncClient, dispatcher, no_llm_review):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "cmp@example.com")
    a = await ready(u, dispatcher, "lease-v1.txt", (DATA / "lease-v1.txt").read_text())
    b = await ready(u, dispatcher, "lease-v2.txt", (DATA / "lease-v2.txt").read_text())
    cid = await run_comparison(u, dispatcher, a, b)

    cmp = (await client.get(f"/api/v1/comparisons/{cid}", headers=u.headers)).json()
    assert cmp["status"] == "complete"
    assert cmp["stats"]["by_severity"]["critical"] == 2
    assert cmp["summary"].startswith("3 difference(s) found")
    assert cmp["document_a_name"] == "lease-v1.txt"

    diffs = (await client.get(f"/api/v1/comparisons/{cid}/differences", headers=u.headers)).json()
    by_cat = {d["category"]: d for d in diffs}
    num = by_cat["NUMERIC_CHANGE"]
    assert num["severity"] == "critical"
    assert num["metadata"]["numeric_changes"][0] == {
        "from": "30",
        "to": "15",
        "relative_percent": -50.0,
    }
    assert ["delete", "30"] in num["metadata"]["diff"] and ["insert", "15"] in num["metadata"][
        "diff"
    ]
    assert num["original_page"] == 1 and num["revised_page"] == 1
    assert by_cat["MODIFIED"]["severity"] == "critical"
    assert "prohibition" in by_cat["MODIFIED"]["explanation"]
    assert by_cat["ADDED"]["revised_text"] == "A late fee of 2% per month applies."

    crit = (
        await client.get(
            f"/api/v1/comparisons/{cid}/differences?min_severity=critical", headers=u.headers
        )
    ).json()
    assert len(crit) == 2

    rows = (await client.get(f"/api/v1/comparisons/{cid}/alignment", headers=u.headers)).json()
    assert rows["total"] == 5
    assert rows["rows"][0]["d"] == num["number"]
    assert rows["rows"][2]["a"]["text"] == rows["rows"][2]["b"]["text"]  # unchanged deposit

    listing = (await client.get("/api/v1/comparisons", headers=u.headers)).json()
    assert [c["id"] for c in listing] == [cid]


async def test_reports_export_pdf_and_docx(client, dispatcher, no_llm_review):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "report@example.com")
    a = await ready(u, dispatcher, "ar-v1.txt", (DATA / "employment-ar-v1.txt").read_text())
    b = await ready(u, dispatcher, "ar-v2.txt", (DATA / "employment-ar-v2.txt").read_text())
    cid = await run_comparison(u, dispatcher, a, b)

    r = await client.get(f"/api/v1/comparisons/{cid}/export?format=pdf", headers=u.headers)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "تقرير مقارنة المستندات" in text  # Arabic report for Arabic documents
    assert "ar-v1.txt" in text and "حرجة" in text

    r = await client.get(f"/api/v1/comparisons/{cid}/export?format=docx", headers=u.headers)
    assert r.status_code == 200
    body = "\n".join(p.text for p in docx.Document(io.BytesIO(r.content)).paragraphs)
    assert "لا يجوز للموظف العمل عن بعد" in body or "لا يجوز" in body
    assert "ar-v2.txt" in body


async def test_ai_review_can_raise_but_never_lower(client, dispatcher, settings):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "ai-cmp@example.com")
    v1 = "The parties will meet quarterly.\nThe supplier provides support by email."
    v2 = "The parties will meet every three months.\nThe supplier provides support by phone."
    a = await ready(u, dispatcher, "a.txt", v1)
    b = await ready(u, dispatcher, "b.txt", v2)
    llm = ScriptedLLM(
        '[{"id": 1, "meaning_changed": false, "category": "UNCHANGED", "severity": "informational",'
        ' "explanation": "Quarterly means every three months.", "review_recommended": false},'
        ' {"id": 2, "meaning_changed": true, "category": "MODIFIED", "severity": "high",'
        ' "explanation": "Support channel changed from email to phone.",'
        ' "review_recommended": true}]'
    )
    set_llm(llm)
    try:
        cid = await run_comparison(u, dispatcher, a, b)
    finally:
        set_llm(None)
    diffs = {
        d["original_text"]: d
        for d in (
            await client.get(f"/api/v1/comparisons/{cid}/differences", headers=u.headers)
        ).json()
    }
    quarterly = diffs["The parties will meet quarterly."]
    assert quarterly["severity"] == "high"  # rules said high; the AI's "informational" ignored
    assert quarterly["review_recommended"] is True  # but the disagreement is flagged
    support = diffs["The supplier provides support by email."]
    assert support["severity"] == "high"  # raised from medium by the AI
    assert support["explanation"] == "Support channel changed from email to phone."
    cmp = (await client.get(f"/api/v1/comparisons/{cid}", headers=u.headers)).json()
    assert cmp["stats"]["llm_used"] is True and cmp["model_name"] == "scripted"


async def test_llm_outage_still_completes(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "cmp-down@example.com")
    a = await ready(u, dispatcher, "a.txt", "Payment within 30 days.")
    b = await ready(u, dispatcher, "b.txt", "Payment within 10 days.")
    set_llm(ScriptedLLM(fail=True))
    try:
        cid = await run_comparison(u, dispatcher, a, b)
    finally:
        set_llm(None)
    cmp = (await client.get(f"/api/v1/comparisons/{cid}", headers=u.headers)).json()
    assert cmp["status"] == "complete" and cmp["stats"]["llm_used"] is False
    assert "unavailable" in cmp["stats"]["llm_note"]


async def test_validation_isolation_and_deletion(client, dispatcher, no_llm_review):  # type: ignore[no-untyped-def]
    a_user = await register_and_login(client, "cmp-a@example.com")
    b_user = await register_and_login(client, "cmp-b@example.com")
    a = await ready(a_user, dispatcher, "x.txt", "Payment within 30 days.")
    b = await ready(a_user, dispatcher, "y.txt", "Payment within 15 days.")
    r = await client.post(
        "/api/v1/comparisons", json={"document_a_id": a, "document_b_id": a}, headers=a_user.headers
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "same_document"
    r = await client.post(
        "/api/v1/comparisons", json={"document_a_id": a, "document_b_id": b}, headers=b_user.headers
    )
    assert r.status_code == 404
    cid = await run_comparison(a_user, dispatcher, a, b)
    for path in ["", "/differences", "/alignment", "/export"]:
        r = await client.get(f"/api/v1/comparisons/{cid}{path}", headers=b_user.headers)
        assert r.status_code == 404, path

    # Deleting either document deletes the comparison (it contains the documents' text).
    await client.delete(f"/api/v1/documents/{b}", headers=a_user.headers)
    await run_jobs(dispatcher)
    r = await client.get(f"/api/v1/comparisons/{cid}", headers=a_user.headers)
    assert r.status_code == 404


async def test_formatting_only_changes_are_informational(client, dispatcher, no_llm_review):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "fmt@example.com")
    a = await ready(u, dispatcher, "a.txt", "1. The employee shall work 40 hours per week.")
    b = await ready(u, dispatcher, "b.txt", "1. The employee shall work 40 hours per week")
    cid = await run_comparison(u, dispatcher, a, b)
    cmp = (await client.get(f"/api/v1/comparisons/{cid}", headers=u.headers)).json()
    assert cmp["stats"]["differences"] == 0
    assert cmp["summary"].startswith("No substantive differences")
    all_rows = (
        await client.get(
            f"/api/v1/comparisons/{cid}/differences?include_unchanged=true", headers=u.headers
        )
    ).json()
    assert all_rows[0]["category"] == "UNCHANGED" and all_rows[0]["severity"] == "informational"


async def test_large_documents_are_fast_without_llm(settings) -> None:  # type: ignore[no-untyped-def]
    base = [
        f"{i}. Clause number {i} sets a fee of {i * 10} AED payable within {i % 60 + 1} days."
        for i in range(1, 1500)
    ]
    revised = list(base)
    for i in range(0, 1499, 50):
        revised[i] = revised[i].replace("days", "business days")
    del revised[700:705]
    revised.insert(300, "300a. A brand new clause about data protection obligations.")
    pa = [{"page_number": 1, "blocks": [{"type": "paragraph", "text": "\n".join(base)}]}]
    pb = [{"page_number": 1, "blocks": [{"type": "paragraph", "text": "\n".join(revised)}]}]
    t = time.perf_counter()
    r = await compare(pa, pb, policy="contract", use_llm=False)
    assert time.perf_counter() - t < 20
    cats = r.stats["by_category"]
    assert (
        cats["REMOVED"] == 5 and cats["ADDED"] == 1 and cats["MODIFIED"] == 29
    )  # clause 701 was deleted
