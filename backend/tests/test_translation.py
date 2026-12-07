"""Milestone 6: Arabic ↔ English translation verification."""

import io
import json
from pathlib import Path

import docx
import pytest
from pypdf import PdfReader

from app.ai.providers.llm import set_llm
from app.ai.translation.engine import LanguagePairError, verify
from app.ai.translation.facts import extract, polarity_mismatch
from app.workers import pipeline
from tests.conftest import LoggedIn, RecordingDispatcher, register_and_login
from tests.test_chat import ScriptedLLM
from tests.test_documents import run_jobs, upload

DATA = Path(__file__).parent.parent / "evaluation" / "data" / "translation"
BASE = "/api/v1/translation-verifications"


def pages(text: str) -> list[dict]:
    blocks = [{"type": "paragraph", "text": line, "bbox": None} for line in text.splitlines()]
    return [{"page_number": 1, "blocks": blocks}]


@pytest.fixture
def no_llm(settings):  # type: ignore[no-untyped-def]
    old = settings.translation_llm_enabled
    settings.translation_llm_enabled = False
    yield
    settings.translation_llm_enabled = old


# --------------------------------------------------------------------------- facts
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("راتب قدره ١٨٬٥٠٠ درهم", {"18500"}),
        ("AED 15,800", {"15800"}),
        ("ثلاثون يوماً", {"30"}),
        ("thirty (30) days", {"30"}),
        ("عشرة آلاف درهم", {"10000"}),
        ("خمسة وثمانون ألف", {"85000"}),
    ],
)
def test_numbers_cross_language(text: str, expected: set[str]) -> None:
    assert set(extract(text).numbers) == expected


def test_currency_month_and_polarity() -> None:
    assert set(extract("5000 درهم").currencies) == {"AED"}
    assert set(extract("USD 5,000").currencies) == {"USD"}
    assert extract("1 مارس 2025").months == extract("1 March 2025").months

    def pm(a: str, b: str) -> str | None:
        return polarity_mismatch(extract(a), extract(b))

    assert pm("لا يجوز للموظف الإفشاء", "The employee may disclose") is not None
    assert pm("يجب على المستأجر الدفع", "The tenant shall pay") is None
    # A missing modal verb in the translation alone is not a mismatch.
    assert pm("يجب على المستأجر الدفع", "The tenant pays") is None


async def test_alignment_handles_split_and_omission() -> None:
    src = (
        "البند 1 الأجرة 1000 درهم شهرياً وتدفع مقدماً في أول كل شهر.\n"
        "البند 2 مدة العقد سنتان.\nالبند 3 لا يجوز التأجير من الباطن.\n"
        "البند 4 التأمين 500 درهم."
    )
    tgt = (
        "Clause 1 The rent is AED 1000 per month. It is paid in advance each month.\n"
        "Clause 2 The term is two years.\nClause 4 The deposit is AED 500."
    )
    result = await verify(pages(src), pages(tgt), use_llm=False)
    omitted = [d for d in result.differences if "omission" in d.metadata["types"]]
    assert len(omitted) == 1 and "البند 3" in omitted[0].source_text
    assert all(r["src"] for r in result.rows)  # nothing reported as added
    assert not [d for d in result.differences if "numeric" in d.metadata["types"]]


async def test_engine_requires_arabic_english_pair() -> None:
    with pytest.raises(LanguagePairError):
        await verify(pages("The rent is due."), pages("The rent is payable."), use_llm=False)


async def test_engine_finds_seeded_errors() -> None:
    result = await verify(
        pages((DATA / "contract-ar.txt").read_text()),
        pages((DATA / "contract-en.txt").read_text()),
        use_llm=False,
    )
    types = {t for d in result.differences for t in d.metadata["types"]}
    assert {"numeric", "obligation"} <= types
    crit = [d for d in result.differences if d.severity == "critical"]
    assert len(crit) >= 2
    assert result.stats["source_language"] == "ar"
    assert result.stats["llm_used"] is False


# --------------------------------------------------------------------------- API
async def ready(u: LoggedIn, dispatcher: RecordingDispatcher, name: str, text: str) -> str:
    doc = (await upload(u, (name, text.encode(), "text/plain"))).json()["documents"][0]["id"]
    await run_jobs(dispatcher)
    return doc


async def run_verification(u, dispatcher, src: str, tgt: str) -> str:  # type: ignore[no-untyped-def]
    r = await u.client.post(
        BASE, json={"source_document_id": src, "translation_document_id": tgt}, headers=u.headers
    )
    assert r.status_code == 202, r.text
    job_type, job_id = dispatcher.sent.pop()
    assert job_type == "verify_translation"
    assert await pipeline.verify_translation(job_id) == "succeeded"
    return r.json()["id"]


async def contract_pair(u, dispatcher):  # type: ignore[no-untyped-def]
    src = await ready(u, dispatcher, "contract-ar.txt", (DATA / "contract-ar.txt").read_text())
    tgt = await ready(u, dispatcher, "contract-en.txt", (DATA / "contract-en.txt").read_text())
    return src, tgt


async def test_verification_end_to_end(client, dispatcher, no_llm):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "tr@example.com")
    src, tgt = await contract_pair(u, dispatcher)
    tid = await run_verification(u, dispatcher, src, tgt)

    v = (await client.get(f"{BASE}/{tid}", headers=u.headers)).json()
    assert v["status"] == "complete" and v["comparison_type"] == "translation"
    assert v["document_a_name"] == "contract-ar.txt"

    diffs = (await client.get(f"{BASE}/{tid}/differences", headers=u.headers)).json()
    assert all(d["category"] == "TRANSLATION_MISMATCH" for d in diffs)
    numeric = next(d for d in diffs if "numeric" in d["metadata"]["types"])
    assert "18500" in numeric["original_text"] and "15,800" in numeric["revised_text"]
    assert numeric["severity"] == "critical"
    assert numeric["original_page"] == 1 and numeric["revised_page"] == 1

    only_num = (
        await client.get(f"{BASE}/{tid}/differences?filter=numeric", headers=u.headers)
    ).json()
    assert only_num and all(
        {"numeric", "date", "currency"} & set(d["metadata"]["types"]) for d in only_num
    )
    meaning = (
        await client.get(f"{BASE}/{tid}/differences?filter=meaning", headers=u.headers)
    ).json()
    assert any("obligation" in d["metadata"]["types"] for d in meaning)

    rows = (await client.get(f"{BASE}/{tid}/alignment", headers=u.headers)).json()
    assert rows["source_language"] == "ar" and rows["target_language"] == "en"
    assert rows["total"] >= 4
    assert any(r["d"] == numeric["number"] for r in rows["rows"])

    # Translations and comparisons are listed separately.
    assert [x["id"] for x in (await client.get(BASE, headers=u.headers)).json()] == [tid]
    assert (await client.get("/api/v1/comparisons", headers=u.headers)).json() == []
    assert (
        await client.get(f"/api/v1/comparisons/{tid}/differences", headers=u.headers)
    ).status_code == 200  # same storage, same owner

    dash = (await client.get("/api/v1/workspace/dashboard", headers=u.headers)).json()
    actions = {a["key"]: a["available"] for a in dash["quick_actions"]}
    assert actions["verify_translation"] is True


async def test_ai_review_suggests_and_never_lowers(client, dispatcher, settings):  # type: ignore[no-untyped-def]
    settings.translation_llm_enabled = True
    u = await register_and_login(client, "tr-ai@example.com")
    src, tgt = await contract_pair(u, dispatcher)
    answer = json.dumps(
        [
            {
                "id": i,
                "equivalent": False,
                "mismatch_type": "meaning",
                "severity": "low",
                "explanation": "The translation says 'at any time'.",
                "suggested_translation": "Suggested wording.",
                "review_recommended": False,
            }
            for i in range(1, 6)
        ]
    )
    llm = ScriptedLLM(answer)
    set_llm(llm)
    try:
        tid = await run_verification(u, dispatcher, src, tgt)
    finally:
        set_llm(None)
    assert llm.calls, "AI review should have run"
    v = (await client.get(f"{BASE}/{tid}", headers=u.headers)).json()
    assert v["stats"]["llm_used"] is True
    assert v["prompt_version"] == "translation_check.v1"
    diffs = (await client.get(f"{BASE}/{tid}/differences", headers=u.headers)).json()
    numeric = next(d for d in diffs if "numeric" in d["metadata"]["types"])
    assert numeric["severity"] == "critical"  # AI said "low": severity is never lowered
    assert numeric["metadata"]["suggestion"] == "Suggested wording."
    # The prompt marks document text as untrusted.
    system = llm.calls[0][0].content
    assert "untrusted" in system


async def test_llm_outage_still_completes(client, dispatcher, settings):  # type: ignore[no-untyped-def]
    settings.translation_llm_enabled = True
    u = await register_and_login(client, "tr-down@example.com")
    src, tgt = await contract_pair(u, dispatcher)
    set_llm(ScriptedLLM(fail=True))
    try:
        tid = await run_verification(u, dispatcher, src, tgt)
    finally:
        set_llm(None)
    v = (await client.get(f"{BASE}/{tid}", headers=u.headers)).json()
    assert v["status"] == "complete"
    assert v["stats"]["llm_used"] is False and v["stats"]["llm_note"]


async def test_validation_isolation_and_deletion(client, dispatcher, no_llm):  # type: ignore[no-untyped-def]
    a_user = await register_and_login(client, "tr-a@example.com")
    b_user = await register_and_login(client, "tr-b@example.com")
    src, tgt = await contract_pair(a_user, dispatcher)
    en2 = await ready(a_user, dispatcher, "other-en.txt", "The rent is due on the first day.")

    r = await client.post(
        BASE,
        json={"source_document_id": src, "translation_document_id": src},
        headers=a_user.headers,
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "same_document"
    r = await client.post(
        BASE,
        json={"source_document_id": tgt, "translation_document_id": en2},
        headers=a_user.headers,
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "language_pair"
    r = await client.post(
        BASE,
        json={"source_document_id": src, "translation_document_id": tgt},
        headers=b_user.headers,
    )
    assert r.status_code == 404

    tid = await run_verification(a_user, dispatcher, src, tgt)
    for path in ["", "/differences", "/alignment", "/export"]:
        r = await client.get(f"{BASE}/{tid}{path}", headers=b_user.headers)
        assert r.status_code == 404, path

    await client.delete(f"/api/v1/documents/{tgt}", headers=a_user.headers)
    await run_jobs(dispatcher)
    assert (await client.get(f"{BASE}/{tid}", headers=a_user.headers)).status_code == 404


async def test_export_pdf_and_docx(client, dispatcher, no_llm):  # type: ignore[no-untyped-def]
    u = await register_and_login(client, "tr-report@example.com")
    await client.patch("/api/v1/users/me", json={"preferred_language": "ar"}, headers=u.headers)
    src, tgt = await contract_pair(u, dispatcher)
    tid = await run_verification(u, dispatcher, src, tgt)

    r = await client.get(f"{BASE}/{tid}/export?format=pdf", headers=u.headers)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "15,800" in text

    r = await client.get(f"{BASE}/{tid}/export?format=docx", headers=u.headers)
    assert r.status_code == 200
    body = "\n".join(p.text for p in docx.Document(io.BytesIO(r.content)).paragraphs)
    assert "تقرير التحقق من الترجمة" in body  # Arabic UI → Arabic report
    assert "ليس ترجمة معتمدة" in body
    assert "18500" in body and "15,800" in body

    assert (await client.delete(f"{BASE}/{tid}", headers=u.headers)).status_code == 204
    assert (await client.get(f"{BASE}/{tid}", headers=u.headers)).status_code == 404


def test_arabic_teens_negated_adjectives_abbreviations_and_footers() -> None:
    from app.ai.comparison.segmentation import _sentences, segment_pages

    assert set(extract("بإشعار مدته أربعة عشر (14) يوماً").numbers) == {"14"}
    assert extract("هذا العقد غير محدد المدة").negated is False  # "unlimited", not negation
    assert extract("لا يجوز الإفشاء").negated is True
    assert _sentences("between Al Noor and Ms. Layla Haddad. Next.") == [
        "between Al Noor and Ms. Layla Haddad.",
        "Next.",
    ]
    units = segment_pages(pages("Clause 1 text.\n1 / 2\nPage 2 of 2"), 100)
    assert [u.text for u in units] == ["Clause 1 text."]


async def test_samples_translation_finds_exactly_the_seeded_errors() -> None:
    from app.document_processing.parsers.basic import parse_docx, parse_pdf

    root = Path(__file__).parent.parent.parent / "samples"

    def as_pages(doc):  # type: ignore[no-untyped-def]
        return [
            {"page_number": p.page_number, "blocks": [b.to_json() for b in p.blocks]}
            for p in doc.pages
        ]

    src = parse_docx((root / "employment-contract-ar.docx").read_bytes())
    tgt = parse_pdf((root / "employment-contract-en-translation.pdf").read_bytes(), 50)
    r = await verify(as_pages(src), as_pages(tgt), use_llm=False)
    assert sorted(d.mismatch_type for d in r.differences) == ["numeric", "obligation", "omission"]
