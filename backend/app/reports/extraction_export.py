"""Extraction exports: JSON (clean data + per-field sources), CSV (one row per field) and
Excel (fields sheet, one sheet per list, checks). Values a spreadsheet would run as formulas
are neutralised (CSV/formula injection)."""

import csv
import io
import json
from datetime import UTC, datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

H = {
    "en": {
        "field": "Field",
        "label": "Label",
        "value": "Value",
        "page": "Page",
        "confidence": "Confidence",
        "status": "Status",
        "corrected": "Corrected",
        "fields": "Fields",
        "checks": "Checks",
        "check": "Check",
        "result": "Result",
        "message": "Message",
        "row": "Row",
        "about": "About",
        "notice": "Extracted automatically; values marked for review must be checked against "
        "the document.",
    },
    "ar": {
        "field": "الحقل",
        "label": "الاسم",
        "value": "القيمة",
        "page": "الصفحة",
        "confidence": "الثقة",
        "status": "الحالة",
        "corrected": "مصحح",
        "fields": "الحقول",
        "checks": "الفحوص",
        "check": "الفحص",
        "result": "النتيجة",
        "message": "الرسالة",
        "row": "الصف",
        "about": "حول",
        "notice": "استُخرجت القيم آلياً؛ يجب التحقق من القيم المعلّمة للمراجعة مقابل المستند.",
    },
}
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _safe(v):  # type: ignore[no-untyped-def]
    if isinstance(v, str) and v.startswith(_FORMULA):
        return "'" + v
    return v


def _all_cells(view: dict) -> list[dict]:
    cells = list(view["fields"])
    for name, rows in view["rows"].items():
        for k, row in enumerate(rows):
            for c in row["cells"]:
                cells.append(
                    {**c, "path": f"{name}.{k}.{c['name']}", "label": f"{c['label']} #{k + 1}"}
                )
    return cells


def to_json(ext, template, view: dict) -> bytes:  # type: ignore[no-untyped-def]
    sources = {
        c["path"]: {
            "page": (c["source"] or {}).get("page"),
            "confidence": c["confidence"],
            "status": c["status"],
            "corrected": c["corrected"],
            "review": c["review"],
        }
        for c in _all_cells(view)
    }
    doc = {
        "template": f"{template.name}@{template.version}",
        "document": ext.document_name,
        "extracted_at": ext.completed_at.isoformat() if ext.completed_at else None,
        "exported_at": datetime.now(UTC).isoformat(),
        "data": view["data"],
        "sources": sources,
        "checks": [{k: c[k] for k in ("name", "status", "message")} for c in view["checks"]],
    }
    return json.dumps(doc, ensure_ascii=False, indent=2).encode()


def to_csv(ext, template, view: dict, lang: str) -> bytes:  # type: ignore[no-untyped-def]
    h = H[lang]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            h["field"],
            h["label"],
            h["value"],
            h["page"],
            h["confidence"],
            h["status"],
            h["corrected"],
        ]
    )
    for c in _all_cells(view):
        w.writerow(
            [
                c["path"],
                _safe(c["label"]),
                _safe(c["value"]) if c["value"] is not None else "",
                (c["source"] or {}).get("page") or "",
                c["confidence"],
                c["status"],
                "yes" if c["corrected"] else "",
            ]
        )
    return ("﻿" + buf.getvalue()).encode()  # BOM: Excel opens Arabic correctly


def to_xlsx(ext, template, view: dict, lang: str) -> bytes:  # type: ignore[no-untyped-def]
    h = H[lang]
    wb = Workbook()
    bold = Font(bold=True)
    review_fill = PatternFill("solid", fgColor="FEF3C7")

    def sheet(ws, header: list[str], rows: list[list], review: list[bool] | None = None):  # type: ignore[no-untyped-def]
        ws.sheet_view.rightToLeft = lang == "ar"
        ws.append(header)
        for c in ws[1]:
            c.font = bold
        for i, r in enumerate(rows):
            ws.append([_safe(v) for v in r])
            for cell in ws[ws.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # never a formula
                if review and review[i]:
                    cell.fill = review_fill
        for i, _ in enumerate(header, 1):
            ws.column_dimensions[get_column_letter(i)].width = 22 if i > 1 else 28
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = h["fields"][:31]
    sheet(
        ws,
        [
            h["label"],
            h["value"],
            h["page"],
            h["confidence"],
            h["status"],
            h["corrected"],
            h["field"],
        ],
        [
            [
                c["label"],
                c["value"],
                (c["source"] or {}).get("page"),
                c["confidence"],
                c["status"],
                "✓" if c["corrected"] else "",
                c["path"],
            ]
            for c in view["fields"]
        ],
        [c["review"] for c in view["fields"]],
    )
    for f in template.fields:
        if f.kind != "array":
            continue
        rows = view["rows"].get(f.name, [])
        ws2 = wb.create_sheet(f.lbl(lang)[:31])
        sheet(
            ws2,
            [h["row"]] + [i.lbl(lang) for i in f.items] + [h["page"]],
            [
                [k + 1]
                + [c["value"] for c in r["cells"]]
                + [next(((c["source"] or {}).get("page") for c in r["cells"] if c["source"]), None)]
                for k, r in enumerate(rows)
            ],
            [any(c["review"] for c in r["cells"]) for r in rows],
        )
    ws3 = wb.create_sheet(h["checks"][:31])
    sheet(
        ws3,
        [h["check"], h["result"], h["message"]],
        [[c["name"], c["status"], c["message"]] for c in view["checks"]],
    )
    ws4 = wb.create_sheet(h["about"][:31])
    sheet(
        ws4,
        [h["about"], ""],
        [
            ["Document", ext.document_name],
            ["Template", f"{template.name} v{template.version}"],
            ["Method", (ext.stats or {}).get("method")],
            ["Model", ext.model_name or ""],
            ["", h["notice"]],
        ],
    )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
