"""Comparison report export (spec §4.10): PDF (HTML rendered by WeasyPrint — HarfBuzz shaping,
so Arabic renders correctly) and DOCX (python-docx with right-to-left paragraphs).

Contents: title, document details, methodology, executive summary, important differences,
detailed comparison, page references, confidence and review warnings, generation timestamp.
"""

import html
import io
from datetime import UTC, datetime

from app.ai.comparison.severity import LEVELS
from app.document_processing.normalization.text import guess_language

SEVERITY_ORDER = list(reversed(LEVELS))
SEV_COLORS = {
    "critical": "#b91c1c",
    "high": "#c2410c",
    "medium": "#a16207",
    "low": "#4d7c0f",
    "informational": "#475569",
}

T = {
    "en": {
        "title": "Document comparison report",
        "original": "Original (A)",
        "revised": "Revised (B)",
        "type": "Comparison type",
        "generated": "Generated",
        "policy": "Severity policy",
        "method": "Methodology",
        "summary": "Executive summary",
        "important": "Important differences",
        "detailed": "All differences",
        "page": "p.",
        "confidence": "confidence",
        "review": "Human review recommended",
        "none": "(none)",
        "explanation": "Explanation",
        "counts": "Differences by severity",
        "method_text": (
            "Both documents were split into clauses and sentences, aligned in order, and compared "
            "word by word. Numbers, amounts, percentages, dates, negations and obligation words "
            "(must/may/must not) were checked by explicit rules, which set the severity. "
            "{ai}Formatting-only changes are excluded. Page numbers refer to each document."
        ),
        "ai_on": "An AI model ({model}) explained the more significant changes; it could raise "
        "but never lower a severity. ",
        "ai_off": "Explanations are rule-based; no AI model was used. ",
        "disclaimer": "This report was generated automatically by PaperPilot and may contain "
        "errors. It is not legal advice. Verify important differences against "
        "the original documents.",
    },
    "ar": {
        "title": "تقرير مقارنة المستندات",
        "original": "الأصل (أ)",
        "revised": "المعدّل (ب)",
        "type": "نوع المقارنة",
        "generated": "تاريخ الإنشاء",
        "policy": "سياسة الخطورة",
        "method": "المنهجية",
        "summary": "الملخص التنفيذي",
        "important": "أهم الاختلافات",
        "detailed": "جميع الاختلافات",
        "page": "ص",
        "confidence": "الثقة",
        "review": "يُنصح بمراجعة بشرية",
        "none": "(لا يوجد)",
        "explanation": "الشرح",
        "counts": "الاختلافات حسب الخطورة",
        "method_text": (
            "قُسِّم المستندان إلى بنود وجمل، ثم طوبقت بالترتيب وقورنت كلمة بكلمة. فُحصت الأرقام "
            "والمبالغ والنسب والتواريخ وصيغ النفي والإلزام بقواعد صريحة تحدد درجة الخطورة. {ai}"
            "استُبعدت تغييرات التنسيق فقط. أرقام الصفحات تشير إلى كل مستند."
        ),
        "ai_on": "شرح نموذج ذكاء اصطناعي ({model}) التغييرات الأهم، ويمكنه رفع درجة الخطورة "
        "دون خفضها. ",
        "ai_off": "الشروحات مبنية على القواعد ولم يُستخدم نموذج ذكاء اصطناعي. ",
        "disclaimer": "أُنشئ هذا التقرير آلياً بواسطة PaperPilot وقد يحتوي على أخطاء، وهو ليس "
        "استشارة قانونية. تحقق من الاختلافات المهمة في المستندات الأصلية.",
    },
}
SEV_AR = {
    "critical": "حرجة",
    "high": "عالية",
    "medium": "متوسطة",
    "low": "منخفضة",
    "informational": "معلوماتية",
}


def _lang(cmp, diffs) -> str:  # type: ignore[no-untyped-def]
    stats_lang = (cmp.stats or {}).get("language")
    if stats_lang in T:
        return stats_lang
    sample = " ".join((d.original_text or d.revised_text or "") for d in diffs[:20])
    return "ar" if guess_language(sample) == "ar" else "en"


def _sev(level: str, lang: str) -> str:
    return SEV_AR[level] if lang == "ar" else level.capitalize()


def _diff_html(ops: list[list]) -> str:
    out = []
    for op, text in ops:
        t = html.escape(text)
        if op == "delete":
            out.append(f"<del>{t}</del> ")  # keep deleted and inserted words apart
        elif op == "insert":
            out.append(f"<ins>{t}</ins>")
        else:
            out.append(t)
    return "".join(out)


def _item_html(d, t: dict, lang: str) -> str:  # type: ignore[no-untyped-def]
    pages = []
    if d.original_page:
        pages.append(f"A {t['page']} {d.original_page}")
    if d.revised_page:
        pages.append(f"B {t['page']} {d.revised_page}")
    ops = (d.metadata_ or {}).get("diff") or []
    body = (
        f'<p class="diff" dir="auto">{_diff_html(ops)}</p>'
        if ops
        else f'<p dir="auto"><b>A:</b> {html.escape(d.original_text or t["none"])}</p>'
        f'<p dir="auto"><b>B:</b> {html.escape(d.revised_text or t["none"])}</p>'
    )
    review = f'<p class="review">⚠ {t["review"]}</p>' if d.review_recommended else ""
    return (
        f'<div class="item"><div class="head"><span class="sev" '
        f'style="background:{SEV_COLORS[d.severity]}">{_sev(d.severity, lang)}</span> '
        f"<b>#{d.number}</b> · {d.category} · {' · '.join(pages)} · "
        f"{t['confidence']} {round(d.confidence * 100)}%</div>{body}"
        f'<p class="expl" dir="auto">{html.escape(d.explanation)}</p>{review}</div>'
    )


def build_html(cmp, diffs) -> str:  # type: ignore[no-untyped-def]
    lang = _lang(cmp, diffs)
    t = T[lang]
    stats = cmp.stats or {}
    ai = (
        t["ai_on"].format(model=html.escape(cmp.model_name or ""))
        if stats.get("llm_used")
        else t["ai_off"]
    )
    counts = stats.get("by_severity", {})
    count_cells = "".join(
        f'<td><span class="sev" style="background:{SEV_COLORS[s]}">{_sev(s, lang)}</span> '
        f"{counts.get(s, 0)}</td>"
        for s in SEVERITY_ORDER
    )
    shown = [d for d in diffs if d.category != "UNCHANGED"]
    important = [d for d in shown if d.severity in ("critical", "high")]
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    rtl = lang == "ar"
    return f"""<!DOCTYPE html>
<html lang="{lang}" dir="{"rtl" if rtl else "ltr"}"><head><meta charset="utf-8">
<style>
@page {{ size: A4; margin: 18mm 16mm; @bottom-center {{ content: counter(page) " / " counter(pages);
  font-size: 8pt; color: #64748b; }} }}
body {{ font-family: "DejaVu Sans", "Noto Sans Arabic", sans-serif; font-size: 9.5pt;
  color: #0f172a; line-height: 1.45; }}
h1 {{ font-size: 17pt; margin: 0 0 4mm; color: #0f766e; }}
h2 {{ font-size: 12pt; margin: 7mm 0 2mm; border-bottom: 1px solid #cbd5e1; padding-bottom: 1mm; }}
table.meta td {{ padding: 1mm 3mm 1mm 0; vertical-align: top; }}
table.counts td {{ padding: 1mm 3mm 1mm 0; }}
.sev {{ color: #fff; border-radius: 3px; padding: 0 4px; font-size: 8pt; }}
.item {{ border: 1px solid #e2e8f0; border-radius: 4px; padding: 2mm 3mm; margin: 0 0 2.5mm;
  page-break-inside: avoid; }}
.head {{ font-size: 8.5pt; color: #334155; margin-bottom: 1mm; }}
del {{ background: #fee2e2; color: #991b1b; }}
ins {{ background: #dcfce7; color: #166534; text-decoration: none; }}
.expl {{ color: #334155; margin: 1mm 0 0; }}
.review {{ color: #b45309; margin: 1mm 0 0; font-size: 8.5pt; }}
.disclaimer {{ margin-top: 8mm; font-size: 8pt; color: #64748b; }}
p {{ margin: 0.5mm 0; }}
</style></head><body>
<h1>{t["title"]}</h1>
<table class="meta">
<tr><td>{t["original"]}</td><td dir="auto"><b>{html.escape(cmp.document_a_name)}</b></td></tr>
<tr><td>{t["revised"]}</td><td dir="auto"><b>{html.escape(cmp.document_b_name)}</b></td></tr>
<tr><td>{t["type"]}</td><td>{html.escape(cmp.comparison_type)}</td></tr>
<tr><td>{t["policy"]}</td><td>{html.escape(cmp.severity_policy or "")}</td></tr>
<tr><td>{t["generated"]}</td><td>{generated}</td></tr>
</table>
<h2>{t["summary"]}</h2>
<p dir="auto">{html.escape(cmp.summary or "")}</p>
<p><b>{t["counts"]}</b></p><table class="counts"><tr>{count_cells}</tr></table>
<h2>{t["method"]}</h2><p>{t["method_text"].format(ai=ai)}</p>
<h2>{t["important"]}</h2>
{"".join(_item_html(d, t, lang) for d in important) or f"<p>{t['none']}</p>"}
<h2>{t["detailed"]}</h2>
{"".join(_item_html(d, t, lang) for d in shown) or f"<p>{t['none']}</p>"}
<p class="disclaimer">{t["disclaimer"]}</p>
</body></html>"""


def render_pdf(cmp, diffs) -> bytes:  # type: ignore[no-untyped-def]
    from weasyprint import HTML

    return HTML(string=build_html(cmp, diffs)).write_pdf()


# --------------------------------------------------------------------------- DOCX
def _rtl(paragraph) -> None:  # type: ignore[no-untyped-def]
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    bidi.set(qn("w:val"), "1")
    ppr.append(bidi)
    for run in paragraph.runs:
        rpr = run._r.get_or_add_rPr()
        rtl = OxmlElement("w:rtl")
        rtl.set(qn("w:val"), "1")
        rpr.append(rtl)


def _para(
    doc,
    text: str,
    *,
    bold: bool = False,
    color: str | None = None,  # type: ignore[no-untyped-def]
    size: float | None = None,
    style: str | None = None,
):
    from docx.shared import Pt, RGBColor

    p = doc.add_paragraph(style=style)
    run = p.add_run(text)
    run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color.lstrip("#"))
    if size:
        run.font.size = Pt(size)
    if guess_language(text, min_letters=3) == "ar":
        _rtl(p)
    return p


def render_docx(cmp, diffs) -> bytes:  # type: ignore[no-untyped-def]
    import docx
    from docx.shared import Pt, RGBColor

    lang = _lang(cmp, diffs)
    t = T[lang]
    stats = cmp.stats or {}
    d = docx.Document()
    d.styles["Normal"].font.name = "Arial"
    d.styles["Normal"].font.size = Pt(10)
    h = d.add_heading(t["title"], 0)
    if lang == "ar":
        _rtl(h)
    for label, value in [
        (t["original"], cmp.document_a_name),
        (t["revised"], cmp.document_b_name),
        (t["type"], cmp.comparison_type),
        (t["policy"], cmp.severity_policy or ""),
        (t["generated"], datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")),
    ]:
        _para(d, f"{label}: {value}")
    for heading, text in [
        (t["summary"], cmp.summary or ""),
        (
            t["method"],
            t["method_text"].format(
                ai=t["ai_on"].format(model=cmp.model_name or "")
                if stats.get("llm_used")
                else t["ai_off"]
            ),
        ),
    ]:
        hh = d.add_heading(heading, 1)
        if lang == "ar":
            _rtl(hh)
        _para(d, text)
    counts = stats.get("by_severity", {})
    _para(
        d,
        t["counts"]
        + ": "
        + ", ".join(f"{_sev(s, lang)} {counts.get(s, 0)}" for s in SEVERITY_ORDER),
    )

    shown = [x for x in diffs if x.category != "UNCHANGED"]
    for heading, items in [
        (t["important"], [x for x in shown if x.severity in ("critical", "high")]),
        (t["detailed"], shown),
    ]:
        hh = d.add_heading(heading, 1)
        if lang == "ar":
            _rtl(hh)
        if not items:
            _para(d, t["none"])
        for x in items:
            pages = " · ".join(
                filter(
                    None,
                    [
                        f"A {t['page']} {x.original_page}" if x.original_page else "",
                        f"B {t['page']} {x.revised_page}" if x.revised_page else "",
                    ],
                )
            )
            _para(
                d,
                f"#{x.number} · {_sev(x.severity, lang)} · {x.category} · {pages} · "
                f"{t['confidence']} {round(x.confidence * 100)}%",
                bold=True,
                color=SEV_COLORS[x.severity],
            )
            ops = (x.metadata_ or {}).get("diff") or []
            if ops:
                p = d.add_paragraph()
                for op, text in ops:
                    run = p.add_run(text)
                    if op == "delete":
                        run.font.strike = True
                        run.font.color.rgb = RGBColor(0x99, 0x1B, 0x1B)
                    elif op == "insert":
                        run.font.underline = True
                        run.font.color.rgb = RGBColor(0x16, 0x65, 0x34)
                if guess_language(x.original_text or "", min_letters=3) == "ar":
                    _rtl(p)
            else:
                _para(d, f"A: {x.original_text or t['none']}")
                _para(d, f"B: {x.revised_text or t['none']}")
            _para(d, x.explanation, color="#334155")
            if x.review_recommended:
                _para(d, "⚠ " + t["review"], color="#B45309")
    _para(d, t["disclaimer"], size=8, color="#64748B")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
