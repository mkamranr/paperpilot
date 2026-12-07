"""Milestone 7: structured extraction, corrections, exports, reports hub, summary export."""

import csv
import io
import json
from pathlib import Path

import docx
import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.ai.extraction import view
from app.ai.extraction.engine import extract
from app.ai.extraction.registry import BUILTIN, get_template, parse, suggest, templates
from app.ai.extraction.values import ValueError_, coerce, dates_in
from app.ai.providers.llm import LLMUnavailableError, set_llm
from app.ai.rag.citations import Passage
from app.workers import pipeline
from tests.conftest import LoggedIn, RecordingDispatcher, register_and_login
from tests.test_chat import ScriptedLLM
from tests.test_documents import run_jobs, upload

DATA = Path(__file__).parent.parent / "evaluation" / "data" / "extraction"
INVOICE_EN = (DATA / "invoice-en.txt").read_text()
INVOICE_AR = (DATA / "invoice-ar.txt").read_text()


def passages(text: str) -> list[Passage]:
    paras = [p for p in text.split("\n\n") if p.strip()]
    return [Passage(f"P{i + 1}", f"c{i}", "d", "f.txt", 1, 1, p) for i, p in enumerate(paras)]


class SequenceLLM:
    """Returns the scripted replies in order; records the conversations."""

    name = "scripted"

    def __init__(self, *replies: str, fail: bool = False) -> None:
        self.replies = list(replies)
        self.fail = fail
        self.calls: list = []

    async def complete(self, messages, *, temperature, max_tokens):  # type: ignore[no-untyped-def]
        self.calls.append(list(messages))
        if self.fail:
            raise LLMUnavailableError("down")
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def model_reply(**overrides) -> str:  # type: ignore[no-untyped-def]
    fields = {
        "vendor_name": {"value": "Gulf Office Supplies L.L.C.", "source": "P1"},
        "vendor_tax_id": {"value": "100234567800003", "source": "P1"},
        "customer_name": {"value": "Al Noor Engineering Consultants", "source": "P1"},
        "invoice_number": {"value": "INV-2025-0412", "source": "P1"},
        "invoice_date": {"value": "2025-04-03", "source": "P1"},
        "due_date": {"value": "2025-05-03", "source": "P1"},
        "currency": {"value": "AED", "source": "P1"},
        "subtotal": {"value": 9800, "source": "P3"},
        "tax": {"value": 490, "source": "P3"},
        "total": {"value": 10290, "source": "P3"},
        "line_items": [
            {
                "description": "Ergonomic office chair",
                "quantity": 10,
                "unit_price": 450,
                "total": 4500,
                "source": "P2",
            },
            {
                "description": "Standing desk 160cm",
                "quantity": 4,
                "unit_price": 1250,
                "total": 5000,
                "source": "P2",
            },
            {
                "description": "Delivery and installation",
                "quantity": 1,
                "unit_price": 300,
                "total": 300,
                "source": "P2",
            },
        ],
    }
    fields.update(overrides)
    return "```json\n" + json.dumps({"fields": fields}) + "\n```"


# --------------------------------------------------------------------------- templates
def test_all_seven_templates_load_and_are_valid_schemas() -> None:
    assert set(templates()) == {
        "invoice",
        "purchase_order",
        "employment_contract",
        "rental_agreement",
        "insurance_policy",
        "academic_paper",
        "business_agreement",
    }
    for t in templates().values():
        assert t.fields and all(f.label.get("ar") for f in t.fields)
        empty = {f.name: [] if f.kind == "array" else None for f in t.fields}
        assert not list(t.validator.iter_errors(empty)), t.name


def test_suggest_and_template_override_rules() -> None:
    assert suggest(INVOICE_EN)[0][0] == "invoice"
    assert suggest(INVOICE_AR)[0][0] == "invoice"
    with pytest.raises(ValueError):
        parse({"x-name": "Bad Name", "type": "object", "properties": {"a": {"x-kind": "string"}}})
    with pytest.raises(ValueError):
        parse({"x-name": "ok", "type": "object", "properties": {"a": {"x-kind": "colour"}}})


def test_value_coercion_and_dates() -> None:
    assert coerce("AED 18,500.50", "number") == 18500.5
    assert coerce("(1,200)", "number") == -1200
    assert coerce("١٬٤٧٠", "number") == 1470
    assert coerce("Dirhams", "currency") == "AED"
    assert coerce("03/04/2025", "date") == "2025-04-03"  # day first (UAE)
    assert coerce("12 مارس 2025", "date") == "2025-03-12"
    assert coerce("2020", "integer") == 2020
    with pytest.raises(ValueError_):
        coerce("next week", "date")
    with pytest.raises(ValueError_):
        coerce("2.5", "integer")
    assert dates_in("from 1 March 2025 to March 31, 2026") == ["2025-03-01", "2026-03-31"]


# --------------------------------------------------------------------------- engine
@pytest.mark.parametrize("name", ["invoice-en", "invoice-ar"])
async def test_rules_reader_matches_truth(name: str) -> None:
    truth = json.loads((DATA / f"{name}-truth.json").read_text())
    r = await extract(
        get_template("invoice"), passages((DATA / f"{name}.txt").read_text()), use_llm=False
    )
    assert r.stats["method"] == "rules"
    for field, want in truth["fields"].items():
        if field == "line_items":
            assert r.rows["line_items"] == len(want)
            for i, row in enumerate(want):
                for k, v in row.items():
                    assert r.entries[f"line_items.{i}.{k}"]["value"] == v
        else:
            assert r.entries[field]["value"] == want, field
            assert r.entries[field]["status"] == "verified", field


async def test_llm_retry_on_invalid_json_then_verifies_values() -> None:
    llm = SequenceLLM(
        "Sure! Here are the fields: vendor is Gulf…",  # not JSON
        model_reply(invoice_date={"value": "next week", "source": "P1"}),  # invalid date
        model_reply(
            total={"value": 99999, "source": "P3"},  # not in the document
            vendor_name={"value": "Gulf Office Supplies L.L.C.", "source": "P3"},  # wrong cite
        ),
    )
    set_llm(llm)
    try:
        r = await extract(get_template("invoice"), passages(INVOICE_EN))
    finally:
        set_llm(None)
    assert r.stats["method"] == "llm" and r.stats["attempts"] == 2  # max_retries=1
    # The second answer still had an invalid date: it is saved as null + invalid, not guessed.
    assert r.entries["invoice_date"] == {
        "value": None,
        "status": "invalid",
        "confidence": 0.0,
        "source": None,
        "raw": "next week",
        "note": r.entries["invoice_date"]["note"],
    }
    assert r.entries["subtotal"]["status"] == "verified"
    assert r.entries["subtotal"]["source"]["passage"] == "P3"
    assert r.model_name == "scripted" and r.prompt_version == "extraction.v1"
    retry_msg = llm.calls[1][-1].content
    assert "not one JSON object" in retry_msg
    assert "untrusted" in llm.calls[0][0].content

    set_llm(
        SequenceLLM(
            model_reply(
                total={"value": 99999, "source": "P3"},
                vendor_name={"value": "Gulf Office Supplies L.L.C.", "source": "P3"},
            )
        )
    )
    try:
        r = await extract(get_template("invoice"), passages(INVOICE_EN))
    finally:
        set_llm(None)
    assert r.entries["total"]["status"] == "unverified" and r.entries["total"]["confidence"] < 0.5
    assert r.entries["vendor_name"]["status"] == "relocated"
    assert r.entries["vendor_name"]["source"]["passage"] == "P1"


async def test_llm_outage_falls_back_to_rules() -> None:
    set_llm(SequenceLLM("x", fail=True))
    try:
        r = await extract(get_template("invoice"), passages(INVOICE_EN))
    finally:
        set_llm(None)
    assert r.stats["method"] == "rules" and "llm_unavailable" in r.stats["notes"]
    assert r.entries["total"]["value"] == 10290


def test_view_applies_corrections_and_checks() -> None:
    t = get_template("invoice")
    result = {
        "entries": {
            "subtotal": {"value": 100, "status": "verified", "confidence": 0.9, "source": None},
            "tax": {"value": 5, "status": "verified", "confidence": 0.9, "source": None},
            "total": {"value": 150, "status": "verified", "confidence": 0.9, "source": None},
            "line_items.0.quantity": {
                "value": 2,
                "status": "verified",
                "confidence": 0.9,
                "source": None,
            },
            "line_items.0.unit_price": {
                "value": 50,
                "status": "verified",
                "confidence": 0.9,
                "source": None,
            },
            "line_items.0.total": {
                "value": 100,
                "status": "verified",
                "confidence": 0.9,
                "source": None,
            },
        },
        "rows": {"line_items": 1},
    }
    v = view.build(t, result, {}, "en")
    failed = [c for c in v["checks"] if c["status"] == "failed"]
    assert [c["name"] for c in failed] == ["subtotal_plus_tax"]
    assert next(f for f in v["fields"] if f["name"] == "total")["review"] is True

    corr = view.set_value(t, result, {}, "total", "105.00")
    v = view.build(t, result, corr, "en")
    total = next(f for f in v["fields"] if f["name"] == "total")
    assert total["value"] == 105 and total["model_value"] == 150 and total["corrected"]
    assert all(c["status"] == "ok" for c in v["checks"])

    corr, idx = view.add_row(t, result, corr, "line_items")
    assert idx == 1
    corr = view.set_value(t, result, corr, "line_items.1.description", "Extra")
    corr = view.remove_row(t, result, corr, "line_items", 0)
    v = view.build(t, result, corr, "en")
    assert v["data"]["line_items"] == [
        {"description": "Extra", "quantity": None, "unit_price": None, "total": None}
    ]
    with pytest.raises(view.CorrectionError):
        view.set_value(t, result, corr, "line_items.0.quantity", 1)  # removed row
    with pytest.raises(view.CorrectionError):
        view.set_value(t, result, corr, "invoice_date", "soon")
    with pytest.raises(view.CorrectionError):
        view.set_value(t, result, corr, "colour", "red")


# --------------------------------------------------------------------------- API
async def ready(u: LoggedIn, dispatcher: RecordingDispatcher, name: str, text: str) -> str:
    doc = (await upload(u, (name, text.encode(), "text/plain"))).json()["documents"][0]["id"]
    await run_jobs(dispatcher)
    return doc


async def run_extraction(u, dispatcher, doc: str, schema: str = "invoice") -> str:  # type: ignore[no-untyped-def]
    r = await u.client.post(
        "/api/v1/extractions", json={"document_id": doc, "schema_name": schema}, headers=u.headers
    )
    assert r.status_code == 202, r.text
    job_type, job_id = dispatcher.sent.pop()
    assert job_type == "extract_document"
    assert await pipeline.extract_document(job_id) == "succeeded"
    return r.json()["id"]


async def test_extraction_end_to_end(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "ex@example.com")
    doc = await ready(u, dispatcher, "invoice-en.txt", INVOICE_EN)

    tpl = (await client.get("/api/v1/extraction-templates", headers=u.headers)).json()
    assert len(tpl) == 7 and any(t["name"] == "invoice" for t in tpl)
    sug = (
        await client.get(
            f"/api/v1/extraction-templates/suggest?document_id={doc}", headers=u.headers
        )
    ).json()
    assert sug["suggested"] == "invoice"

    r = await client.post(
        "/api/v1/extractions", json={"document_id": doc, "schema_name": "x"}, headers=u.headers
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_template"
    eid = await run_extraction(u, dispatcher, doc)

    e = (await client.get(f"/api/v1/extractions/{eid}", headers=u.headers)).json()
    assert e["status"] == "complete" and e["stats"]["method"] == "rules"
    res = (await client.get(f"/api/v1/extractions/{eid}/result", headers=u.headers)).json()
    assert res["valid"] is True
    assert res["data"]["total"] == 10290 and res["data"]["invoice_date"] == "2025-04-03"
    assert len(res["data"]["line_items"]) == 3
    total = next(f for f in res["fields"] if f["name"] == "total")
    assert total["status"] == "verified" and total["source"]["page"] == 1
    assert all(c["status"] == "ok" for c in res["checks"]) and len(res["checks"]) == 6

    # Correct a value, then try an invalid one.
    r = await client.patch(
        f"/api/v1/extractions/{eid}/fields",
        json={"path": "customer_name", "value": "Al Noor Eng."},
        headers=u.headers,
    )
    assert r.status_code == 200 and r.json()["corrections"] == 1
    r = await client.patch(
        f"/api/v1/extractions/{eid}/fields",
        json={"path": "due_date", "value": "whenever"},
        headers=u.headers,
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_value"
    r = await client.post(
        f"/api/v1/extractions/{eid}/rows", json={"field": "line_items"}, headers=u.headers
    )
    assert r.status_code == 200
    await client.patch(
        f"/api/v1/extractions/{eid}/fields",
        json={"path": "line_items.3.description", "value": "=cmd|' /C calc'!A0"},
        headers=u.headers,
    )
    res = (await client.get(f"/api/v1/extractions/{eid}/result", headers=u.headers)).json()
    customer = next(f for f in res["fields"] if f["name"] == "customer_name")
    assert customer["value"] == "Al Noor Eng."
    assert customer["model_value"] == "Al Noor Engineering Consultants"
    assert customer["status"] == "corrected"
    assert len(res["data"]["line_items"]) == 4

    # Exports
    r = await client.get(f"/api/v1/extractions/{eid}/export?format=json", headers=u.headers)
    j = json.loads(r.content)
    assert j["data"]["customer_name"] == "Al Noor Eng." and j["template"] == "invoice@1"
    assert j["sources"]["total"]["page"] == 1
    r = await client.get(f"/api/v1/extractions/{eid}/export?format=csv", headers=u.headers)
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][0] == "Field"
    bad = next(row for row in rows if row[0] == "line_items.3.description")
    assert bad[2].startswith("'=")  # formula neutralised
    r = await client.get(f"/api/v1/extractions/{eid}/export?format=xlsx", headers=u.headers)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[:2] == ["Fields", "Line items"]
    items = wb["Line items"]
    assert items.cell(2, 2).value == "Ergonomic office chair" and items.cell(2, 5).value == 4500
    assert str(items.cell(5, 2).value).startswith("'=")

    # Revert, delete the added row.
    r = await client.delete(f"/api/v1/extractions/{eid}/fields/customer_name", headers=u.headers)
    assert r.json()["corrections"] == 2  # added row + its description remain
    r = await client.delete(f"/api/v1/extractions/{eid}/rows/line_items/3", headers=u.headers)
    res = (await client.get(f"/api/v1/extractions/{eid}/result", headers=u.headers)).json()
    assert len(res["data"]["line_items"]) == 3

    # Reports hub lists it with its exports.
    hub = (await client.get("/api/v1/reports", headers=u.headers)).json()
    assert hub[0]["kind"] == "extraction" and hub[0]["id"] == eid
    assert [x["format"] for x in hub[0]["exports"]] == ["json", "csv", "xlsx"]
    dash = (await client.get("/api/v1/workspace/dashboard", headers=u.headers)).json()
    assert {a["key"]: a["available"] for a in dash["quick_actions"]}["extract"] is True


async def test_arabic_invoice_and_arabic_labels(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "ex-ar@example.com")
    await client.patch("/api/v1/users/me", json={"preferred_language": "ar"}, headers=u.headers)
    doc = await ready(u, dispatcher, "فاتورة.txt", INVOICE_AR)
    eid = await run_extraction(u, dispatcher, doc)
    res = (await client.get(f"/api/v1/extractions/{eid}/result", headers=u.headers)).json()
    assert res["data"]["total"] == 1470 and res["data"]["currency"] == "AED"
    assert res["template"]["title"] == "فاتورة"
    assert next(f for f in res["fields"] if f["name"] == "total")["label"] == "الإجمالي"
    r = await client.get(f"/api/v1/extractions/{eid}/export?format=xlsx", headers=u.headers)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.worksheets[0].sheet_view.rightToLeft is True
    assert wb.worksheets[0].cell(1, 1).value == "الاسم"


async def test_isolation_and_document_deletion(client, dispatcher):  # type: ignore[no-untyped-def]
    a = await register_and_login(client, "ex-a@example.com")
    b = await register_and_login(client, "ex-b@example.com")
    doc = await ready(a, dispatcher, "inv.txt", INVOICE_EN)
    r = await client.post(
        "/api/v1/extractions",
        json={"document_id": doc, "schema_name": "invoice"},
        headers=b.headers,
    )
    assert r.status_code == 404
    eid = await run_extraction(a, dispatcher, doc)
    for method, path, body in [
        ("GET", "", None),
        ("GET", "/result", None),
        ("GET", "/export?format=csv", None),
        ("PATCH", "/fields", {"path": "total", "value": 1}),
        ("DELETE", "", None),
    ]:
        r = await client.request(
            method, f"/api/v1/extractions/{eid}{path}", json=body, headers=b.headers
        )
        assert r.status_code == 404, path
    assert (await client.get("/api/v1/reports", headers=b.headers)).json() == []
    sug = await client.get(
        f"/api/v1/extraction-templates/suggest?document_id={doc}", headers=b.headers
    )
    assert sug.status_code == 404

    await client.delete(f"/api/v1/documents/{doc}", headers=a.headers)
    await run_jobs(dispatcher)
    assert (await client.get(f"/api/v1/extractions/{eid}", headers=a.headers)).status_code == 404


async def test_llm_extraction_via_api_records_model(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "ex-llm@example.com")
    doc = await ready(u, dispatcher, "inv.txt", INVOICE_EN)
    set_llm(SequenceLLM(model_reply()))
    try:
        eid = await run_extraction(u, dispatcher, doc)
    finally:
        set_llm(None)
    e = (await client.get(f"/api/v1/extractions/{eid}", headers=u.headers)).json()
    assert e["model_name"] == "scripted" and e["prompt_version"] == "extraction.v1"
    res = (await client.get(f"/api/v1/extractions/{eid}/result", headers=u.headers)).json()
    # A .txt is one chunk here, so all passages map to P1 — values are still verified/relocated.
    assert res["counts"]["filled"] == res["counts"]["fields"]
    assert all(f["status"] in ("verified", "relocated") for f in res["fields"])


async def test_summary_export_and_reports_hub(client, dispatcher):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "sum-ex@example.com")
    doc = await ready(
        u,
        dispatcher,
        "contract.txt",
        "Employment contract.\n\nThe salary is AED 18,500 per month. Notice is thirty (30) days.",
    )
    set_llm(ScriptedLLM("- Salary is AED 18,500 per month [P1].\n- Notice is 30 days [P1]."))
    try:
        await client.post(
            f"/api/v1/documents/{doc}/summarize", json={"type": "quick"}, headers=u.headers
        )
        job_type, job_id = dispatcher.sent.pop()
        assert await pipeline.summarize_document(job_id) == "succeeded"
    finally:
        set_llm(None)
    base = f"/api/v1/documents/{doc}/summary/export?type=quick"
    r = await client.get(base + "&format=pdf", headers=u.headers)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "18,500" in text and "Sources" in text
    r = await client.get(base + "&format=docx", headers=u.headers)
    body = "\n".join(p.text for p in docx.Document(io.BytesIO(r.content)).paragraphs)
    assert "Salary is AED 18,500 per month.[1]" in body
    r = await client.get(f"/api/v1/documents/{doc}/summary/export?type=detailed", headers=u.headers)
    assert r.status_code == 404  # no detailed summary yet

    hub = (await client.get("/api/v1/reports?kind=summary", headers=u.headers)).json()
    assert len(hub) == 1 and hub[0]["exports"][0]["url"].endswith("format=pdf")
    other = await register_and_login(client, "sum-ex-b@example.com")
    assert (await client.get(base, headers=other.headers)).status_code == 404


def test_admin_template_dir_adds_and_overrides(settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    base = json.loads((BUILTIN / "invoice.json").read_text())
    base["x-version"] = 2
    base["x-title"] = {"en": "Invoice (ours)", "ar": "فاتورة"}
    (tmp_path / "invoice.json").write_text(json.dumps(base))
    (tmp_path / "broken.json").write_text("{not json")
    custom = {
        "x-name": "delivery_note",
        "x-version": 1,
        "type": "object",
        "properties": {"note_no": {"type": ["string", "null"], "x-kind": "string"}},
    }
    (tmp_path / "delivery_note.json").write_text(json.dumps(custom))
    old = settings.extraction_templates_dir
    settings.extraction_templates_dir = str(tmp_path)
    templates.cache_clear()
    try:
        ts = templates()
        assert ts["invoice"].version == 2 and ts["invoice"].title["en"] == "Invoice (ours)"
        assert "delivery_note" in ts and len(ts) == 8
    finally:
        settings.extraction_templates_dir = old
        templates.cache_clear()


async def test_rules_reader_handles_pdf_rows_without_column_gaps() -> None:
    text = (
        "Invoice No: A-1\nDescription Qty Unit price Amount\n"
        "Standing desk 160 cm 4 1,250.00 5,000.00\nMonitor arm, dual 6 320.00 1,920.00\n"
        "Bank: ECB IBAN AE07 0331 2345 6789 0123 456\nSubtotal: 6,920.00"
    )
    r = await extract(get_template("invoice"), passages(text), use_llm=False)
    assert r.rows["line_items"] == 2
    assert r.entries["line_items.0.description"]["value"] == "Standing desk 160 cm"
    assert r.entries["line_items.1.total"]["value"] == 1920
