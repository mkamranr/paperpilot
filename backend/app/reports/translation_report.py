"""Translation verification report (PDF via WeasyPrint, DOCX via python-docx).
Always states that the check is not a certified translation."""

import html
import io
from datetime import UTC, datetime

from app.reports.comparison_report import SEV_AR, SEV_COLORS, SEVERITY_ORDER, _para, _rtl

T = {
    "en": {
        "title": "Translation verification report",
        "source": "Source",
        "translation": "Translation",
        "generated": "Generated",
        "summary": "Summary",
        "method": "Method",
        "issues": "Issues found",
        "none": "(none)",
        "page": "p.",
        "confidence": "confidence",
        "review": "Qualified human review recommended",
        "suggestion": "AI suggestion",
        "missing": "(no corresponding text)",
        "counts": "Issues by severity",
        "method_text": (
            "The documents were split into clauses and aligned across languages using shared "
            "numbers, clause numbers, position and length{emb}. Each aligned pair was checked for "
            "differences in numbers, dates, currencies and legal force (must / may / must not, "
            "negation); unmatched text is reported as omitted or added. {ai}"
        ),
        "emb": " and a cross-lingual embedding model",
        "ai_on": "An AI model ({model}) reviewed suspicious passages and a sample of the least "
        "similar ones, explained issues and drafted corrections; it could raise but "
        "never lower a severity.",
        "ai_off": "No AI model was used; only rule-based checks were applied.",
        "notice": "This is an automated check, not a certified or sworn translation, and it is "
        "not legal advice. AI suggestions are drafts. Where the meaning is ambiguous, "
        "obtain review by a qualified translator.",
        "types": {
            "numeric": "Number mismatch",
            "date": "Date mismatch",
            "currency": "Currency mismatch",
            "obligation": "Legal force changed",
            "negation": "Negation mismatch",
            "omission": "Omitted in translation",
            "partial_omission": "Partly omitted",
            "addition": "Added in translation",
            "meaning": "Meaning changed",
            "needs_review": "Needs review",
        },
    },
    "ar": {
        "title": "تقرير التحقق من الترجمة",
        "source": "الأصل",
        "translation": "الترجمة",
        "generated": "تاريخ الإنشاء",
        "summary": "الملخص",
        "method": "المنهجية",
        "issues": "الملاحظات",
        "none": "(لا يوجد)",
        "page": "ص",
        "confidence": "الثقة",
        "review": "يُنصح بمراجعة مترجم مؤهل",
        "suggestion": "اقتراح من الذكاء الاصطناعي",
        "missing": "(لا يوجد نص مقابل)",
        "counts": "الملاحظات حسب الخطورة",
        "method_text": (
            "قُسِّم المستندان إلى بنود وطوبقت بين اللغتين باستخدام الأرقام المشتركة وأرقام البنود "
            "والموضع والطول{emb}. فُحص كل زوج متطابق بحثاً عن اختلاف الأرقام والتواريخ والعملات "
            "والقوة القانونية (يجب / يجوز / لا يجوز، النفي)، ويُعد النص غير المتطابق محذوفاً أو "
            "مضافاً. {ai}"
        ),
        "emb": " ونموذج تضمين متعدد اللغات",
        "ai_on": "راجع نموذج ذكاء اصطناعي ({model}) المقاطع المشتبه بها وعينة من أقلها تشابهاً، "
        "وشرح الملاحظات واقترح تصحيحات؛ ويمكنه رفع درجة الخطورة دون خفضها.",
        "ai_off": "لم يُستخدم نموذج ذكاء اصطناعي؛ طُبقت الفحوص القائمة على القواعد فقط.",
        "notice": "هذا فحص آلي وليس ترجمة معتمدة أو محلّفة، وليس استشارة قانونية. اقتراحات "
        "الذكاء الاصطناعي مسودات. عند غموض المعنى، يُرجى الرجوع إلى مترجم مؤهل.",
        "types": {
            "numeric": "اختلاف في الأرقام",
            "date": "اختلاف في التاريخ",
            "currency": "اختلاف في العملة",
            "obligation": "تغيّر القوة القانونية",
            "negation": "اختلاف في النفي",
            "omission": "محذوف من الترجمة",
            "partial_omission": "محذوف جزئياً",
            "addition": "مضاف في الترجمة",
            "meaning": "تغيّر المعنى",
            "needs_review": "يحتاج مراجعة",
        },
    },
}


def _lang(cmp) -> str:  # type: ignore[no-untyped-def]
    lang = (cmp.stats or {}).get("ui_language") or (cmp.options or {}).get("ui_language")
    return lang if lang in T else "en"


def _sev(level: str, lang: str) -> str:
    return SEV_AR[level] if lang == "ar" else level.capitalize()


def _method(cmp, t: dict) -> str:  # type: ignore[no-untyped-def]
    stats = cmp.stats or {}
    emb = "" if stats.get("notes") else t["emb"]
    ai = t["ai_on"].format(model=cmp.model_name or "") if stats.get("llm_used") else t["ai_off"]
    return t["method_text"].format(emb=emb, ai=ai)


def build_html(cmp, diffs) -> str:  # type: ignore[no-untyped-def]
    lang = _lang(cmp)
    t = T[lang]
    counts = (cmp.stats or {}).get("by_severity", {})
    cells = "".join(
        f'<td><span class="sev" style="background:{SEV_COLORS[s]}">{_sev(s, lang)}</span> '
        f"{counts.get(s, 0)}</td>"
        for s in SEVERITY_ORDER
    )
    items = []
    for d in diffs:
        md = d.metadata_ or {}
        pages = " · ".join(
            filter(
                None,
                [
                    f"{t['source']} {t['page']} {d.original_page}" if d.original_page else "",
                    f"{t['translation']} {t['page']} {d.revised_page}" if d.revised_page else "",
                ],
            )
        )
        sugg = md.get("suggestion")
        items.append(
            f'<div class="item"><div class="head"><span class="sev" '
            f'style="background:{SEV_COLORS[d.severity]}">{_sev(d.severity, lang)}</span> '
            f"<b>#{d.number}</b> · {t['types'].get(md.get('mismatch_type'), '')} · {pages} · "
            f"{t['confidence']} {round(d.confidence * 100)}%</div>"
            f'<table class="pair"><tr><td dir="auto">{html.escape(d.original_text or t["missing"])}'
            f'</td><td dir="auto">{html.escape(d.revised_text or t["missing"])}</td></tr></table>'
            f'<p class="expl" dir="auto">{html.escape(d.explanation)}</p>'
            + (
                f'<p class="sugg" dir="auto"><b>{t["suggestion"]}:</b> {html.escape(sugg)}</p>'
                if sugg
                else ""
            )
            + (f'<p class="review">⚠ {t["review"]}</p>' if d.review_recommended else "")
            + "</div>"
        )
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!DOCTYPE html>
<html lang="{lang}" dir="{"rtl" if lang == "ar" else "ltr"}"><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: 18mm 15mm; @bottom-center {{ content: counter(page) " / " counter(pages);
  font-size: 8pt; color: #64748b; }} }}
body {{ font-family: "DejaVu Sans", sans-serif; font-size: 9.5pt; color: #0f172a;
  line-height: 1.45; }}
h1 {{ font-size: 17pt; margin: 0 0 4mm; color: #0f766e; }}
h2 {{ font-size: 12pt; margin: 7mm 0 2mm; border-bottom: 1px solid #cbd5e1; }}
.notice {{ border: 1px solid #f59e0b; background: #fffbeb; padding: 2mm 3mm; font-size: 8.5pt; }}
.sev {{ color: #fff; border-radius: 3px; padding: 0 4px; font-size: 8pt; }}
.item {{ border: 1px solid #e2e8f0; border-radius: 4px; padding: 2mm 3mm; margin-bottom: 2.5mm;
  page-break-inside: avoid; }}
.head {{ font-size: 8.5pt; color: #334155; margin-bottom: 1mm; }}
table.pair {{ width: 100%; border-collapse: collapse; }}
table.pair td {{ width: 50%; vertical-align: top; border: 1px solid #f1f5f9; padding: 1mm 2mm; }}
.expl {{ color: #334155; margin: 1mm 0 0; }}
.sugg {{ background: #f0fdfa; padding: 1mm 2mm; margin: 1mm 0 0; }}
.review {{ color: #b45309; font-size: 8.5pt; margin: 1mm 0 0; }}
td {{ padding: 1mm 3mm 1mm 0; }}
</style></head><body>
<h1>{t["title"]}</h1>
<p class="notice">{t["notice"]}</p>
<table>
<tr><td>{t["source"]}</td><td dir="auto"><b>{html.escape(cmp.document_a_name)}</b></td></tr>
<tr><td>{t["translation"]}</td><td dir="auto"><b>{html.escape(cmp.document_b_name)}</b></td></tr>
<tr><td>{t["generated"]}</td><td>{generated}</td></tr></table>
<h2>{t["summary"]}</h2><p dir="auto">{html.escape(cmp.summary or "")}</p>
<p><b>{t["counts"]}</b></p><table><tr>{cells}</tr></table>
<h2>{t["method"]}</h2><p>{_method(cmp, t)}</p>
<h2>{t["issues"]}</h2>{"".join(items) or f"<p>{t['none']}</p>"}
</body></html>"""


def render_pdf(cmp, diffs) -> bytes:  # type: ignore[no-untyped-def]
    from weasyprint import HTML

    return HTML(string=build_html(cmp, diffs)).write_pdf()


def render_docx(cmp, diffs) -> bytes:  # type: ignore[no-untyped-def]
    import docx
    from docx.shared import Pt

    lang = _lang(cmp)
    t = T[lang]
    d = docx.Document()
    d.styles["Normal"].font.name = "Arial"
    d.styles["Normal"].font.size = Pt(10)
    heading = d.add_heading(t["title"], 0)
    if lang == "ar":
        _rtl(heading)
    _para(d, t["notice"], color="#B45309")
    _para(d, f"{t['source']}: {cmp.document_a_name}")
    _para(d, f"{t['translation']}: {cmp.document_b_name}")
    _para(d, f"{t['generated']}: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
    for title, text in [(t["summary"], cmp.summary or ""), (t["method"], _method(cmp, t))]:
        h = d.add_heading(title, 1)
        if lang == "ar":
            _rtl(h)
        _para(d, text)
    h = d.add_heading(t["issues"], 1)
    if lang == "ar":
        _rtl(h)
    if not diffs:
        _para(d, t["none"])
    for x in diffs:
        md = x.metadata_ or {}
        _para(
            d,
            f"#{x.number} · {_sev(x.severity, lang)} · "
            f"{t['types'].get(md.get('mismatch_type'), '')} · "
            f"{t['confidence']} {round(x.confidence * 100)}%",
            bold=True,
            color=SEV_COLORS[x.severity],
        )
        _para(
            d,
            f"{t['source']} ({t['page']} {x.original_page or '—'}): "
            f"{x.original_text or t['missing']}",
        )
        _para(
            d,
            f"{t['translation']} ({t['page']} {x.revised_page or '—'}): "
            f"{x.revised_text or t['missing']}",
        )
        _para(d, x.explanation, color="#334155")
        if md.get("suggestion"):
            _para(d, f"{t['suggestion']}: {md['suggestion']}", color="#0F766E")
        if x.review_recommended:
            _para(d, "⚠ " + t["review"], color="#B45309")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
