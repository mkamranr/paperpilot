"""Comparison engine: segment → align → exact/rule diff → (LLM classification for meaningful
changes) → severity → evidence → differences + side-by-side rows.

Pure function of the two documents' stored pages; persistence lives in the worker job."""

import json
import re
from dataclasses import asdict, dataclass, field

from pydantic import BaseModel, ValidationError

from app.ai.comparison.alignment import REVIEW_BELOW, align
from app.ai.comparison.rules import RuleResult, compare_pair, single
from app.ai.comparison.segmentation import Unit, segment_pages
from app.ai.comparison.severity import LEVELS, assess, category, rank
from app.ai.prompts.registry import get_prompt
from app.ai.providers.llm import ChatMessage, LLMUnavailableError, get_llm
from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.normalization.text import guess_language

log = get_logger(__name__)

CATEGORIES = {
    "ADDED",
    "REMOVED",
    "MODIFIED",
    "UNCHANGED",
    "POTENTIAL_CONTRADICTION",
    "TRANSLATION_MISMATCH",
    "NUMERIC_CHANGE",
    "NEEDS_REVIEW",
}


@dataclass
class Difference:
    number: int
    category: str
    severity: str
    original_text: str | None
    revised_text: str | None
    explanation: str
    original_page: int | None
    revised_page: int | None
    confidence: float
    review_recommended: bool
    metadata: dict = field(default_factory=dict)


@dataclass
class ComparisonResult:
    differences: list[Difference]
    rows: list[dict]
    units_a: list[dict]
    units_b: list[dict]
    stats: dict
    summary: str
    llm_used: bool
    llm_note: str | None


# --------------------------------------------------------------------------- explanations
def _fmt_change(c: dict) -> str:
    frm, to = c.get("from"), c.get("to")
    if frm and to:
        rel = c.get("relative_percent")
        return f"{frm} → {to}" + (f" ({rel:+g}%)" if rel is not None else "")
    return f"{frm} removed" if frm else f"{to} added"


_MODAL_EN = {
    "obligation": "an obligation (must/shall)",
    "permission": "a permission (may)",
    "prohibition": "a prohibition (must not / may not)",
    "none": "no explicit modal",
}
_MODAL_AR = {
    "obligation": "إلزام (يجب)",
    "permission": "جواز (يجوز)",
    "prohibition": "حظر (لا يجوز)",
    "none": "دون صيغة إلزام",
}


def template_explanation(kind: str, rules: RuleResult, lang: str) -> str:
    ar = lang == "ar"
    parts: list[str] = []
    for f in rules.flags:
        if f.startswith("obligation_change:"):
            frm, to = f.split(":", 1)[1].split("->")
            m = _MODAL_AR if ar else _MODAL_EN
            parts.append(
                f"تغيّرت الصيغة من {m[frm]} إلى {m[to]}."
                if ar
                else f"The wording changed from {m[frm]} to {m[to]}."
            )
        elif f == "negation_flip":
            parts.append(
                "أُضيف نفي أو حُذف، مما قد يعكس المعنى."
                if ar
                else "A negation was added or removed, which can reverse the meaning."
            )
        elif f == "formatting_only":
            parts.append(
                "تغيير في التنسيق أو علامات الترقيم فقط."
                if ar
                else "Only formatting or punctuation changed."
            )
    if rules.numeric_changes:
        changes = ", ".join(_fmt_change(c) for c in rules.numeric_changes)
        parts.append(f"تغيّرت الأرقام: {changes}." if ar else f"Numbers changed: {changes}.")
    extra = []
    if "contains_numbers" in rules.flags:
        extra.append("يتضمن أرقاماً أو مبالغ" if ar else "it contains numbers or amounts")
    if any(f in rules.flags for f in ("contains_obligation", "contains_prohibition")):
        extra.append("يتضمن التزاماً أو حظراً" if ar else "it contains an obligation or prohibition")
    if not parts:
        parts.append(
            {
                "added": "بند جديد غير موجود في النسخة الأصلية."
                if ar
                else "New text that is not in the original.",
                "removed": "نص موجود في الأصل وغير موجود في النسخة المعدلة."
                if ar
                else "Text from the original that is missing in the revised version.",
                "moved": "نُقل هذا البند إلى موضع آخر." if ar else "This clause was moved.",
            }.get(kind, "تغيّرت الصياغة." if ar else "The wording changed.")
        )
    if extra:
        parts.append(("؛ ".join(extra) + ".") if ar else ("Note: " + " and ".join(extra) + "."))
    return " ".join(parts)


# --------------------------------------------------------------------------- LLM step
class _LLMItem(BaseModel):
    id: int
    meaning_changed: bool = True
    category: str = "MODIFIED"
    severity: str = "medium"
    explanation: str = ""
    review_recommended: bool = False


def _parse_llm(raw: str) -> dict[int, _LLMItem]:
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
            item = _LLMItem.model_validate(obj)
        except ValidationError:
            continue
        if item.category in CATEGORIES and item.severity in LEVELS:
            out[item.id] = item
    return out


async def _llm_review(diffs: list[Difference], lang: str) -> tuple[bool, str | None, str | None]:
    """Adds LLM explanations to selected differences in place. Returns (used, model, note)."""
    s = get_settings()
    if not s.comparison_llm_enabled:
        return False, None, None
    floor = rank(s.comparison_llm_min_severity)
    eligible = [d for d in diffs if rank(d.severity) >= floor and d.category != "UNCHANGED"]
    chosen = sorted(eligible, key=lambda d: -rank(d.severity))[: s.comparison_llm_max_items]
    if not chosen:
        return False, None, None
    llm = get_llm()
    prompt = get_prompt("comparison_classify")
    system_language = "Arabic" if lang == "ar" else "English"
    note = None
    if len(eligible) > len(chosen):
        note = f"AI explanations were limited to the {len(chosen)} most severe differences."
    applied = 0
    try:
        for i in range(0, len(chosen), 5):  # small batches keep prompts short on CPU
            batch = chosen[i : i + 5]
            items = "\n\n".join(
                f"ITEM {k}\nORIGINAL: {d.original_text or '(none)'}\n"
                f"REVISED: {d.revised_text or '(none)'}\n"
                f"DETECTED: category={d.category}; flags={', '.join(d.metadata['flags']) or 'none'}"
                for k, d in enumerate(batch, 1)
            )
            system, user = prompt.render(items=items, answer_language=system_language)
            raw = await llm.complete(
                [ChatMessage("system", system), ChatMessage("user", user)],
                temperature=0.0,
                max_tokens=300 * len(batch),
            )
            parsed = _parse_llm(raw)
            for k, d in enumerate(batch, 1):
                item = parsed.get(k)
                if item is None:
                    continue
                applied += 1
                d.metadata["llm"] = item.model_dump()
                if item.explanation.strip():
                    d.explanation = item.explanation.strip()[:1000]
                # The LLM can only make things more serious, never less (spec §4.6).
                if rank(item.severity) > rank(d.severity):
                    d.metadata["reasons"].append("raised by AI review")
                    d.severity = item.severity
                if item.category == "POTENTIAL_CONTRADICTION" and d.category == "MODIFIED":
                    d.category = item.category
                if item.review_recommended:
                    d.review_recommended = True
                if not item.meaning_changed and d.severity in ("high", "critical"):
                    d.review_recommended = True  # rules and AI disagree: ask a human
                    d.metadata["reasons"].append("AI judged the meaning unchanged")
        if not applied:
            return (
                False,
                None,
                "The AI review returned no usable output; rule-based explanations are shown.",
            )
        return True, llm.name, note
    except LLMUnavailableError:
        log.warning("comparison_llm_unavailable")
        return False, None, "AI explanations were unavailable; rule-based explanations are shown."


# --------------------------------------------------------------------------- main
def _unit_json(u: Unit) -> dict:
    return {"text": u.text, "page": u.page, "bbox": u.bbox, "section": u.section}


async def compare(
    pages_a: list[dict], pages_b: list[dict], *, policy: str, use_llm: bool = True
) -> ComparisonResult:
    import asyncio

    # Segmentation + alignment are CPU-bound: keep them off the event loop.
    result = await asyncio.to_thread(rule_pass, pages_a, pages_b, policy)
    if use_llm:
        result.llm_used, result.stats["model"], result.llm_note = await _llm_review(
            result.differences, result.stats["language"]
        )
        result.stats = _stats(result.differences, result.stats)
        result.summary = summarize(result.stats, result.differences, result.stats["language"])
    return result


def _stats(diffs: list[Difference], base: dict) -> dict:
    by_severity = {lvl: 0 for lvl in LEVELS}
    by_category: dict[str, int] = {}
    for d in diffs:
        if d.category == "UNCHANGED":
            continue
        by_severity[d.severity] += 1
        by_category[d.category] = by_category.get(d.category, 0) + 1
    return {
        **base,
        "differences": sum(by_category.values()),
        "by_severity": by_severity,
        "by_category": by_category,
        "review_recommended": sum(d.review_recommended for d in diffs),
    }


def rule_pass(pages_a: list[dict], pages_b: list[dict], policy: str) -> ComparisonResult:
    s = get_settings()
    a = segment_pages(pages_a, s.comparison_max_segments)
    b = segment_pages(pages_b, s.comparison_max_segments)
    lang = "ar" if guess_language(" ".join(u.text for u in a[:200])) == "ar" else "en"
    rows = align(a, b)

    diffs: list[Difference] = []
    out_rows: list[dict] = []
    unchanged = 0
    for row in rows:
        ua = a[row.a] if row.a is not None else None
        ub = b[row.b] if row.b is not None else None
        if row.kind == "equal" and ua and ub and ua.text.strip() == ub.text.strip():
            unchanged += 1
            out_rows.append({"a": row.a, "b": row.b, "d": None})
            continue
        if ua and ub:
            rules = compare_pair(ua.text, ub.text)
            kind = "moved" if row.kind == "moved" else "pair"
            confidence = round(min(0.99, 0.5 + row.similarity / 2), 2)
            if (
                rules.numeric_changes
                or "negation_flip" in rules.flags
                or any(f.startswith("obligation_change") for f in rules.flags)
            ):
                confidence = max(confidence, 0.95)  # exact rule detections
        else:
            rules = single((ua or ub).text)  # type: ignore[union-attr]
            kind = "removed" if ua else "added"
            confidence = 0.9
        words = len(((ua or ub).text).split())  # type: ignore[union-attr]
        severity, reasons = assess(kind, rules, row.similarity, words, policy)
        cat = category(kind, rules, row.similarity)
        if cat == "UNCHANGED":
            unchanged += 1
        diff = Difference(
            number=len(diffs) + 1,
            category=cat,
            severity=severity,
            original_text=ua.text if ua else None,
            revised_text=ub.text if ub else None,
            explanation=template_explanation(kind, rules, lang),
            original_page=ua.page if ua else None,
            revised_page=ub.page if ub else None,
            confidence=confidence,
            review_recommended=kind == "pair" and row.similarity < REVIEW_BELOW,
            metadata={
                "kind": kind,
                "flags": rules.flags,
                "numeric_changes": rules.numeric_changes,
                "topics": rules.topics,
                "reasons": reasons,
                "diff": rules.diff_ops if ua and ub else [],
                "similarity": round(row.similarity, 3),
                "a_index": row.a,
                "b_index": row.b,
                "original_bbox": ua.bbox if ua else None,
                "revised_bbox": ub.bbox if ub else None,
                "section": (ua or ub).section,  # type: ignore[union-attr]
            },
        )
        diffs.append(diff)
        out_rows.append({"a": row.a, "b": row.b, "d": diff.number})

    stats = _stats(
        diffs,
        {
            "units_a": len(a),
            "units_b": len(b),
            "unchanged": unchanged,
            "language": lang,
            "model": None,
        },
    )
    return ComparisonResult(
        differences=diffs,
        rows=out_rows,
        units_a=[_unit_json(u) for u in a],
        units_b=[_unit_json(u) for u in b],
        stats=stats,
        summary=summarize(stats, diffs, lang),
        llm_used=False,
        llm_note=None,
    )


def summarize(stats: dict, diffs: list[Difference], lang: str) -> str:
    sev = stats["by_severity"]
    n = stats["differences"]
    if lang == "ar":
        if n == 0:
            return "لم يتم العثور على اختلافات جوهرية بين المستندين."
        return (
            f"تم العثور على {n} اختلافاً: {sev['critical']} حرجة، {sev['high']} عالية، "
            f"{sev['medium']} متوسطة، {sev['low']} منخفضة."
        )
    if n == 0:
        return "No substantive differences were found between the two documents."
    top = [d for d in diffs if d.severity == "critical"][:3]
    lead = (
        f"{n} difference(s) found: {sev['critical']} critical, {sev['high']} high, "
        f"{sev['medium']} medium, {sev['low']} low, {sev['informational']} informational."
    )
    if top:
        lead += " Most important: " + " ".join(
            f"#{d.number} ({d.explanation.rstrip('.')})." for d in top
        )
    return lead


def to_json(result: ComparisonResult) -> dict:
    return {"differences": [asdict(d) for d in result.differences], "stats": result.stats}
