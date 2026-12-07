"""Translation verification engine (spec §4.7).

segment both documents → embed (cross-lingual) → align (1:1, 1:2, 2:1, omissions, additions)
→ rule checks per pair (numbers, months, currencies, obligation/negation polarity, length)
→ AI review of suspicious pairs + a sample of the least similar → severity → suggestions.

Classification per difference: meaning_changing | needs_review | informational.
Never claims a translation is certified; ambiguous cases are sent to human review.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from app.ai.comparison.segmentation import Unit, segment_pages
from app.ai.comparison.severity import LEVELS, SENSITIVE, rank
from app.ai.prompts.registry import get_prompt
from app.ai.providers.embeddings import (
    EmbeddingUnavailableError,
    HashingEmbeddingProvider,
    get_embedding_provider,
)
from app.ai.providers.llm import ChatMessage, LLMUnavailableError, get_llm
from app.ai.translation.alignment import WEAK, Scorer, TRow, align
from app.ai.translation.facts import Facts, extract, polarity_mismatch
from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.normalization.text import guess_language

log = get_logger(__name__)

MISMATCH_TYPES = (
    "numeric",
    "date",
    "currency",
    "obligation",
    "negation",
    "omission",
    "addition",
    "meaning",
    "partial_omission",
    "needs_review",
)
LANG_NAME = {"ar": "Arabic", "en": "English"}


@dataclass
class TDiff:
    number: int
    mismatch_type: str
    severity: str
    classification: str  # meaning_changing | needs_review | informational
    source_text: str | None
    target_text: str | None
    explanation: str
    source_page: int | None
    target_page: int | None
    confidence: float
    review_recommended: bool
    metadata: dict = field(default_factory=dict)


@dataclass
class TResult:
    differences: list[TDiff]
    rows: list[dict]
    source_units: list[dict]
    target_units: list[dict]
    stats: dict
    summary: str


class LanguagePairError(Exception):
    """Not an Arabic/English pair (message is user-safe)."""


# --------------------------------------------------------------------------- rule checks
def _fmt(counter) -> str:  # type: ignore[no-untyped-def]
    return ", ".join(sorted(counter.elements())) or "—"


def check_pair(src: Facts, tgt: Facts, src_text: str, tgt_text: str, ratio: float) -> list[dict]:
    issues: list[dict] = []
    if src.numbers != tgt.numbers:
        kind = "numeric"
        if src.months or tgt.months:
            kind = "date"
        # Show only what differs (shared clause numbers etc. are noise).
        issues.append(
            {
                "type": kind,
                "source": _fmt(src.numbers - tgt.numbers),
                "target": _fmt(tgt.numbers - src.numbers),
            }
        )
    if src.months != tgt.months:
        issues.append({"type": "date", "source": dict(src.months), "target": dict(tgt.months)})
    if src.currencies and tgt.currencies and set(src.currencies) != set(tgt.currencies):
        issues.append(
            {"type": "currency", "source": sorted(src.currencies), "target": sorted(tgt.currencies)}
        )
    pol = polarity_mismatch(src, tgt)
    if pol:
        kind, _, detail = pol.partition(":")
        issues.append({"type": kind, "detail": detail or None})
    expected = len(src_text) * ratio
    if len(src_text) > 60 and len(tgt_text) < 0.4 * expected:
        detail = f"translation is much shorter ({len(tgt_text)} vs ~{int(expected)} chars)"
        issues.append({"type": "partial_omission", "detail": detail})
    # De-duplicate (numeric + date for the same change)
    seen, out = set(), []
    for i in issues:
        if i["type"] not in seen:
            seen.add(i["type"])
            out.append(i)
    return out


def severity_for(types: list[str], sensitive: bool, contains: bool) -> str:
    if {"obligation", "negation"} & set(types):
        return "critical"
    if {"numeric", "date", "currency"} & set(types):
        return "critical" if sensitive else "high"
    if "omission" in types:
        return "critical" if (sensitive and contains) else "high"
    if "partial_omission" in types:
        return "high"
    if "addition" in types:
        return "high" if (sensitive and contains) else "medium"
    if "meaning" in types:
        return "medium"
    return "low"  # needs_review


EXPLAIN = {
    "en": {
        "numeric": "Numbers differ: source {s} vs translation {t}.",
        "date": "Dates differ between the source and the translation.",
        "currency": "Currency differs: source {s} vs translation {t}.",
        "obligation": "The legal force differs ({d}): e.g. 'must/must not' rendered as 'may'.",
        "negation": "A negation is present in one version but not the other.",
        "omission": "This source text has no corresponding text in the translation.",
        "partial_omission": "Part of the source text seems to be missing ({d}).",
        "addition": "The translation contains text with no corresponding source text.",
        "needs_review": "The match between source and translation is uncertain.",
    },
    "ar": {
        "numeric": "الأرقام مختلفة: الأصل {s} مقابل الترجمة {t}.",
        "date": "التواريخ مختلفة بين الأصل والترجمة.",
        "currency": "العملة مختلفة: الأصل {s} مقابل الترجمة {t}.",
        "obligation": "القوة القانونية مختلفة ({d})، مثل ترجمة «لا يجوز» إلى «يجوز».",
        "negation": "يوجد نفي في إحدى النسختين دون الأخرى.",
        "omission": "لا يوجد في الترجمة نص مقابل لهذا النص من الأصل.",
        "partial_omission": "يبدو أن جزءاً من النص الأصلي مفقود ({d}).",
        "addition": "تحتوي الترجمة على نص لا يقابله نص في الأصل.",
        "needs_review": "التطابق بين الأصل والترجمة غير مؤكد.",
    },
}


def explain(issues: list[dict], lang: str) -> str:
    t = EXPLAIN[lang]
    out = []
    for i in issues:
        s, tg = i.get("source"), i.get("target")
        out.append(
            t[i["type"]].format(
                s=", ".join(map(str, s)) if isinstance(s, list) else s,
                t=", ".join(map(str, tg)) if isinstance(tg, list) else tg,
                d=i.get("detail") or "",
            )
        )
    return " ".join(out)


# --------------------------------------------------------------------------- AI review
class _Item(BaseModel):
    id: int
    equivalent: bool
    mismatch_type: str = "meaning"
    severity: str = "medium"
    explanation: str = ""
    suggested_translation: str | None = None
    review_recommended: bool = False


def parse_items(raw: str) -> dict[int, _Item]:
    m = re.search(r"\[.*\]", raw, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    out = {}
    for obj in data if isinstance(data, list) else []:
        try:
            item = _Item.model_validate(obj)
        except ValidationError:
            continue
        if item.severity in LEVELS:
            if item.mismatch_type not in MISMATCH_TYPES:
                item.mismatch_type = "meaning"
            out[item.id] = item
    return out


@dataclass
class Candidate:
    row: TRow
    src_text: str
    tgt_text: str
    issues: list[dict]
    diff: TDiff | None  # existing rule finding, if any


async def ai_review(
    cands: list[Candidate], src_lang: str, tgt_lang: str, ui_lang: str, suggestions: bool
) -> tuple[list[tuple[Candidate, _Item]], str | None, str | None]:
    llm = get_llm()
    prompt = get_prompt("translation_check")
    results: list[tuple[Candidate, _Item]] = []
    try:
        for i in range(0, len(cands), 5):
            batch = cands[i : i + 5]
            items = "\n\n".join(
                f"ITEM {k}\nSOURCE ({LANG_NAME[src_lang]}): {c.src_text or '(none)'}\n"
                f"TRANSLATION ({LANG_NAME[tgt_lang]}): {c.tgt_text or '(missing)'}\n"
                f"DETECTED: {', '.join(x['type'] for x in c.issues) or 'nothing'}"
                for k, c in enumerate(batch, 1)
            )
            system, user = prompt.render(
                items=items,
                explanation_language=LANG_NAME[ui_lang],
                target_language=LANG_NAME[tgt_lang],
                suggestion_rule=(
                    "Include suggested_translation (corrected "
                    f"{LANG_NAME[tgt_lang]} text) whenever equivalent is false."
                    if suggestions
                    else "Set suggested_translation to null."
                ),
            )
            raw = await llm.complete(
                [ChatMessage("system", system), ChatMessage("user", user)],
                temperature=0.0,
                max_tokens=400 * len(batch),
            )
            parsed = parse_items(raw)
            results += [(c, parsed[k]) for k, c in enumerate(batch, 1) if k in parsed]
        if not results:
            return [], None, "The AI review returned no usable output; rule-based checks are shown."
        return results, llm.name, None
    except LLMUnavailableError:
        return [], None, "The AI review was unavailable; rule-based checks are shown."


# --------------------------------------------------------------------------- main
def _unit_json(u: Unit) -> dict:
    return {"text": u.text, "page": u.page, "bbox": u.bbox, "section": u.section}


def _lang_of(units: list[Unit]) -> str | None:
    return guess_language(" ".join(u.text for u in units[:300]))


async def verify(
    pages_src: list[dict], pages_tgt: list[dict], *, ui_lang: str = "en", use_llm: bool = True
) -> TResult:
    s = get_settings()
    src = segment_pages(pages_src, s.comparison_max_segments)
    tgt = segment_pages(pages_tgt, s.comparison_max_segments)
    src_lang, tgt_lang = _lang_of(src), _lang_of(tgt)
    if {src_lang, tgt_lang} != {"ar", "en"}:
        raise LanguagePairError(
            "Translation verification needs one Arabic and one English document "
            f"(detected: {src_lang or 'unknown'} and {tgt_lang or 'unknown'})."
        )
    src_facts = [extract(u.text) for u in src]
    tgt_facts = [extract(u.text) for u in tgt]

    vecs_s = vecs_t = None
    provider = get_embedding_provider()
    notes: list[str] = []
    if s.embedding_cross_lingual and not isinstance(provider, HashingEmbeddingProvider):
        try:
            vecs_s = [e.dense for e in await provider.embed_documents([u.text for u in src])]
            vecs_t = [e.dense for e in await provider.embed_documents([u.text for u in tgt])]
        except EmbeddingUnavailableError:
            notes.append(
                "Cross-lingual embeddings were unavailable; alignment used numbers, "
                "clause numbers and position only."
            )
    else:
        notes.append(
            "Alignment used numbers, clause numbers and position (no cross-lingual "
            "embedding model configured)."
        )

    scorer = Scorer(src, tgt, src_facts, tgt_facts, vecs_s, vecs_t)
    rows = await asyncio.to_thread(align, scorer)
    by_src = {u.index: k for k, u in enumerate(src)}
    by_tgt = {u.index: k for k, u in enumerate(tgt)}
    lang = ui_lang if ui_lang in EXPLAIN else "en"

    diffs: list[TDiff] = []
    out_rows: list[dict] = []
    cands: list[Candidate] = []
    equivalent = 0
    for row in rows:
        su = [src[by_src[i]] for i in row.src]
        tu = [tgt[by_tgt[j]] for j in row.tgt]
        s_text = " ".join(u.text for u in su)
        t_text = " ".join(u.text for u in tu)
        sf = extract(s_text) if su else None
        tf = extract(t_text) if tu else None
        if row.kind == "pair":
            issues = check_pair(sf, tf, s_text, t_text, scorer.ratio)  # type: ignore[arg-type]
            if row.score < WEAK and not issues:
                issues = [{"type": "needs_review", "detail": f"alignment score {row.score:.2f}"}]
        elif row.kind == "omission":
            issues = [{"type": "omission"}]
        else:
            issues = [{"type": "addition"}]
        facts = sf or tf
        sensitive = bool(SENSITIVE & set(facts.topics)) if facts else False  # type: ignore[union-attr]
        contains = bool(facts and (facts.numbers or facts.modality))
        diff = None
        if issues:
            types = [i["type"] for i in issues]
            sev = severity_for(types, sensitive, contains)
            diff = TDiff(
                number=len(diffs) + 1,
                mismatch_type=types[0],
                severity=sev,
                classification="needs_review" if types == ["needs_review"] else "meaning_changing",
                source_text=s_text or None,
                target_text=t_text or None,
                explanation=explain(issues, lang),
                source_page=su[0].page if su else None,
                target_page=tu[0].page if tu else None,
                confidence=0.95
                if set(types) & {"numeric", "date", "currency", "obligation", "negation"}
                else round(0.5 + row.score / 2, 2)
                if row.kind == "pair"
                else 0.8,
                review_recommended=types == ["needs_review"] or row.score < WEAK,
                metadata={
                    "issues": issues,
                    "types": types,
                    "alignment_score": round(row.score, 3),
                    "kind": row.kind,
                    "topics": facts.topics if facts else [],
                    "source_indexes": row.src,
                    "target_indexes": row.tgt,
                    "source_bbox": [u.bbox for u in su if u.bbox],
                    "target_bbox": [u.bbox for u in tu if u.bbox],
                    "source_numbers": sorted(sf.numbers.elements()) if sf else [],
                    "target_numbers": sorted(tf.numbers.elements()) if tf else [],
                    "suggestion": None,
                },
            )
            diffs.append(diff)
        else:
            equivalent += 1
        cands.append(Candidate(row, s_text, t_text, issues, diff))
        out_rows.append(
            {
                "src": row.src,
                "tgt": row.tgt,
                "d": diff.number if diff else None,
                "score": round(row.score, 3),
            }
        )

    llm_used, model, llm_note = False, None, None
    if use_llm and s.translation_llm_enabled:
        # Suspicious first (rule findings, omissions, weak alignment), then a sample of the
        # least similar "clean" pairs, up to the cap.
        flagged = sorted(
            [c for c in cands if c.issues], key=lambda c: -rank(c.diff.severity) if c.diff else 0
        )
        clean = sorted(
            [c for c in cands if not c.issues and c.row.kind == "pair"], key=lambda c: c.row.score
        )
        chosen = (flagged + clean)[: s.translation_llm_max_pairs]
        if len(flagged) + len(clean) > len(chosen):
            llm_note = (
                f"AI review covered {len(chosen)} of {len(flagged) + len(clean)} "
                "passages (suspicious ones first)."
            )
        reviewed, model, note = await ai_review(
            [c for c in chosen if c.src_text or c.tgt_text],
            src_lang,
            tgt_lang,
            lang,
            s.translation_suggestions,
        )
        llm_note = note or llm_note
        llm_used = bool(reviewed)
        for cand, item in reviewed:
            d = cand.diff
            if d is None:
                if item.equivalent:
                    continue
                # A mismatch only the AI could see (changed party, scope, condition…).
                rows_idx = next(
                    i
                    for i, r in enumerate(out_rows)
                    if r["src"] == cand.row.src and r["tgt"] == cand.row.tgt
                )
                d = TDiff(
                    number=len(diffs) + 1,
                    mismatch_type=item.mismatch_type,
                    severity=max(item.severity, "medium", key=rank),
                    classification="meaning_changing",
                    source_text=cand.src_text or None,
                    target_text=cand.tgt_text or None,
                    explanation=item.explanation,
                    source_page=src[by_src[cand.row.src[0]]].page if cand.row.src else None,
                    target_page=tgt[by_tgt[cand.row.tgt[0]]].page if cand.row.tgt else None,
                    confidence=0.6,
                    review_recommended=True,
                    metadata={
                        "issues": [],
                        "types": ["meaning"],
                        "found_by": "ai",
                        "alignment_score": round(cand.row.score, 3),
                        "kind": cand.row.kind,
                        "source_indexes": cand.row.src,
                        "target_indexes": cand.row.tgt,
                        "source_bbox": [],
                        "target_bbox": [],
                        "suggestion": None,
                    },
                )
                diffs.append(d)
                out_rows[rows_idx]["d"] = d.number
                equivalent -= 1
            d.metadata["ai"] = item.model_dump()
            if item.explanation.strip():
                d.explanation = item.explanation.strip()[:1000]
            if rank(item.severity) > rank(d.severity):
                d.severity = item.severity  # raise only, never lower
            if (
                item.equivalent
                and d.classification == "meaning_changing"
                and d.metadata["types"] != ["omission"]
            ):
                d.review_recommended = True  # AI and rules disagree: a human decides
            if item.review_recommended:
                d.review_recommended = True
            if item.suggested_translation and not item.equivalent:
                d.metadata["suggestion"] = item.suggested_translation.strip()[:4000]

    by_severity = {lvl: 0 for lvl in LEVELS}
    by_type: dict[str, int] = {}
    for d in diffs:
        by_severity[d.severity] += 1
        by_type[d.mismatch_type] = by_type.get(d.mismatch_type, 0) + 1
    stats = {
        "source_language": src_lang,
        "target_language": tgt_lang,
        "ui_language": lang,
        "source_units": len(src),
        "target_units": len(tgt),
        "aligned_pairs": sum(1 for r in rows if r.kind == "pair"),
        "equivalent": equivalent,
        "differences": len(diffs),
        "by_severity": by_severity,
        "by_type": by_type,
        "review_recommended": sum(d.review_recommended for d in diffs),
        "llm_used": llm_used,
        "model": model,
        "llm_note": llm_note,
        "notes": notes,
    }
    return TResult(
        diffs,
        out_rows,
        [_unit_json(u) for u in src],
        [_unit_json(u) for u in tgt],
        stats,
        summarize(stats, lang),
    )


def summarize(stats: dict, lang: str) -> str:
    n, sev, types = stats["differences"], stats["by_severity"], stats["by_type"]
    if lang == "ar":
        if n == 0:
            return "لم تُكتشف اختلافات بين الأصل والترجمة في الفحوص الآلية. هذا ليس تصديقاً للترجمة."
        return (
            f"تم العثور على {n} ملاحظة: {sev['critical']} حرجة، {sev['high']} عالية، "
            f"{sev['medium']} متوسطة. منها {types.get('omission', 0)} نص محذوف و"
            f"{types.get('numeric', 0) + types.get('date', 0)} اختلاف في الأرقام أو التواريخ."
        )
    if n == 0:
        return (
            "No mismatches were found by the automated checks. This is not a certification "
            "of the translation."
        )
    return (
        f"{n} issue(s) found: {sev['critical']} critical, {sev['high']} high, "
        f"{sev['medium']} medium, {sev['low']} low. Includes {types.get('omission', 0)} "
        f"omission(s), {types.get('numeric', 0) + types.get('date', 0)} number/date "
        f"mismatch(es) and {types.get('obligation', 0) + types.get('negation', 0)} "
        "obligation/negation mismatch(es)."
    )
