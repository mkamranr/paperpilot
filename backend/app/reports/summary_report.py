"""Summary export (spec §4.10): the summary with its numbered citations and a source list.
Sentences that failed citation validation are shown as unsupported, as in the app."""

import html
import io
from datetime import UTC, datetime

from app.reports.comparison_report import _para, _rtl

T = {
    "en": {
        "title": "Document summary",
        "document": "Document",
        "type": "Summary type",
        "generated": "Generated",
        "sources": "Sources",
        "page": "p.",
        "unsupported": "not supported by a cited passage",
        "types": {"quick": "Quick", "detailed": "Detailed", "executive": "Executive"},
        "notice": "AI-generated summary. Every statement is linked to the page it comes "
        "from; check important points against the document.",
        "model": "Model",
    },
    "ar": {
        "title": "ملخص المستند",
        "document": "المستند",
        "type": "نوع الملخص",
        "generated": "تاريخ الإنشاء",
        "sources": "المصادر",
        "page": "ص",
        "unsupported": "غير مدعوم بمقطع مستشهد به",
        "types": {"quick": "سريع", "detailed": "مفصل", "executive": "تنفيذي"},
        "notice": "ملخص منشأ بالذكاء الاصطناعي. كل عبارة مرتبطة بالصفحة التي وردت فيها؛ "
        "تحقق من النقاط المهمة مقابل المستند.",
        "model": "النموذج",
    },
}


def _pages(c: dict, t: dict) -> str:
    a, b = c.get("page_start"), c.get("page_end")
    return f"{t['page']} {a}" if a == b else f"{t['page']} {a}–{b}"


def _paragraphs(summary) -> list[list[dict]]:  # type: ignore[no-untyped-def]
    """Segments grouped into paragraphs (a segment with new_line starts a new one)."""
    segs = (summary.metadata_ or {}).get("segments") or [
        {"text": summary.content or "", "kind": "general", "citations": [], "new_line": True}
    ]
    out: list[list[dict]] = []
    for s in segs:
        if s.get("new_line") or not out:
            out.append([])
        out[-1].append(s)
    return out


def build_html(summary, document_name: str) -> str:  # type: ignore[no-untyped-def]
    lang = summary.language if summary.language in T else "en"
    t = T[lang]
    paras = []
    for group in _paragraphs(summary):
        parts = []
        for s in group:
            text = html.escape(s["text"])
            if s.get("kind") == "unsupported":
                text = f'<span class="uns" title="{t["unsupported"]}">{text} ⚠</span>'
            refs = "".join(f"<sup>[{n}]</sup>" for n in s.get("citations", []))
            parts.append(text + refs)
        paras.append(f'<p dir="auto">{" ".join(parts)}</p>')
    sources = "".join(
        f'<li dir="auto"><b>[{c["number"]}]</b> {_pages(c, t)} — '
        f'<span class="q">{html.escape((c.get("quote") or "")[:240])}</span></li>'
        for c in summary.citations or []
    )
    return f"""<!DOCTYPE html>
<html lang="{lang}" dir="{"rtl" if lang == "ar" else "ltr"}"><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: 20mm 18mm; @bottom-center {{ content: counter(page) " / " counter(pages);
  font-size: 8pt; color: #64748b; }} }}
body {{ font-family: "DejaVu Sans", sans-serif; font-size: 10pt; color: #0f172a;
  line-height: 1.55; }}
h1 {{ font-size: 17pt; color: #0f766e; margin: 0 0 3mm; }}
h2 {{ font-size: 12pt; border-bottom: 1px solid #cbd5e1; margin: 7mm 0 2mm; }}
.meta td {{ padding: 0.5mm 4mm 0.5mm 0; color: #334155; }}
.notice {{ border: 1px solid #cbd5e1; background: #f8fafc; padding: 2mm 3mm; font-size: 8.5pt; }}
sup {{ color: #0f766e; font-size: 7pt; }}
.uns {{ color: #92400e; }}
li {{ margin-bottom: 1.5mm; }} .q {{ color: #475569; font-size: 8.5pt; }}
</style></head><body>
<h1>{t["title"]}</h1>
<table class="meta">
<tr><td>{t["document"]}</td><td dir="auto"><b>{html.escape(document_name)}</b></td></tr>
<tr><td>{t["type"]}</td><td>{t["types"].get(summary.summary_type, summary.summary_type)}</td></tr>
<tr><td>{t["model"]}</td><td>{html.escape(summary.model_name or "")}</td></tr>
<tr><td>{t["generated"]}</td><td>{datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")}</td></tr>
</table>
<p class="notice">{t["notice"]}</p>
{"".join(paras)}
<h2>{t["sources"]}</h2><ol style="list-style:none;padding:0">{sources}</ol>
</body></html>"""


def render_pdf(summary, document_name: str) -> bytes:  # type: ignore[no-untyped-def]
    from weasyprint import HTML

    return HTML(string=build_html(summary, document_name)).write_pdf()


def render_docx(summary, document_name: str) -> bytes:  # type: ignore[no-untyped-def]
    import docx
    from docx.shared import Pt

    lang = summary.language if summary.language in T else "en"
    t = T[lang]
    d = docx.Document()
    d.styles["Normal"].font.name = "Arial"
    d.styles["Normal"].font.size = Pt(10.5)
    h = d.add_heading(t["title"], 0)
    if lang == "ar":
        _rtl(h)
    _para(d, f"{t['document']}: {document_name}")
    _para(d, f"{t['type']}: {t['types'].get(summary.summary_type, summary.summary_type)}")
    _para(d, f"{t['generated']}: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
    _para(d, t["notice"], color="#475569", size=9)
    for group in _paragraphs(summary):
        text = " ".join(
            s["text"]
            + "".join(f"[{n}]" for n in s.get("citations", []))
            + (" ⚠" if s.get("kind") == "unsupported" else "")
            for s in group
        )
        _para(d, text)
    h = d.add_heading(t["sources"], 1)
    if lang == "ar":
        _rtl(h)
    for c in summary.citations or []:
        _para(d, f"[{c['number']}] {_pages(c, t)} — {(c.get('quote') or '')[:240]}", size=9)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
