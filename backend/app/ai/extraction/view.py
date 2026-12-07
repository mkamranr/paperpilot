"""Effective extraction = model/rules output + the user's corrections (kept separately).

Rows keep stable indexes: removed rows are hidden, added rows get new indexes, and the clean
JSON output renumbers them."""

from datetime import UTC, datetime

from app.ai.extraction import checks
from app.ai.extraction.registry import Field, Template
from app.ai.extraction.values import ValueError_, coerce

REVIEW_STATUSES = {"unverified", "invalid", "relocated"}


class CorrectionError(ValueError):
    def __init__(self, message: str, code: str = "invalid_value") -> None:
        super().__init__(message)
        self.code = code


def _row_indexes(result: dict, corr: dict, name: str) -> list[int]:
    n = (result.get("rows") or {}).get(name, 0)
    added = (corr.get("added_rows") or {}).get(name, 0)
    removed = set((corr.get("removed_rows") or {}).get(name, []))
    return [i for i in range(n + added) if i not in removed]


def resolve(t: Template, path: str) -> tuple[Field, Field | None, int | None]:
    """path → (field, sub-field, row) or CorrectionError."""
    parts = path.split(".")
    f = t.field(parts[0])
    if f is None:
        raise CorrectionError(f"Unknown field {parts[0]!r}.", "unknown_field")
    if f.kind != "array":
        if len(parts) != 1:
            raise CorrectionError(f"Unknown field {path!r}.", "unknown_field")
        return f, None, None
    if len(parts) != 3 or not parts[1].isdigit():
        raise CorrectionError(f"Use {f.name}.<row>.<field>.", "unknown_field")
    sub = next((i for i in f.items if i.name == parts[2]), None)
    if sub is None:
        raise CorrectionError(f"Unknown field {path!r}.", "unknown_field")
    return f, sub, int(parts[1])


def set_value(t: Template, result: dict, corr: dict, path: str, value) -> dict:  # type: ignore[no-untyped-def]
    f, sub, row = resolve(t, path)
    if row is not None and row not in _row_indexes(result, corr, f.name):
        raise CorrectionError("That row doesn't exist.", "unknown_row")
    try:
        clean = coerce(value, (sub or f).kind)
    except ValueError_ as exc:
        raise CorrectionError(f"{(sub or f).lbl('en')}: {exc}.") from exc
    new = {**corr, "values": dict(corr.get("values") or {})}
    new["values"][path] = {"value": clean, "at": datetime.now(UTC).isoformat()}
    return new


def revert(corr: dict, path: str) -> dict:
    new = {**corr, "values": dict(corr.get("values") or {})}
    new["values"].pop(path, None)
    return new


def add_row(t: Template, result: dict, corr: dict, name: str) -> tuple[dict, int]:
    f = t.field(name)
    if f is None or f.kind != "array":
        raise CorrectionError(f"{name!r} is not a list field.", "unknown_field")
    added = dict(corr.get("added_rows") or {})
    index = (result.get("rows") or {}).get(name, 0) + added.get(name, 0)
    added[name] = added.get(name, 0) + 1
    return {**corr, "added_rows": added}, index


def remove_row(t: Template, result: dict, corr: dict, name: str, index: int) -> dict:
    f = t.field(name)
    if f is None or f.kind != "array" or index not in _row_indexes(result, corr, name):
        raise CorrectionError("That row doesn't exist.", "unknown_row")
    removed = {k: list(v) for k, v in (corr.get("removed_rows") or {}).items()}
    removed.setdefault(name, []).append(index)
    return {**corr, "removed_rows": removed}


def _cell(entries: dict, values: dict, path: str, f: Field, lang: str, added: bool) -> dict:
    e = entries.get(path) or {
        "value": None,
        "status": "added" if added else "not_found",
        "confidence": 0.0,
        "source": None,
    }
    c = values.get(path)
    out = {
        "path": path,
        "name": f.name,
        "label": f.lbl(lang),
        "kind": f.kind,
        "value": c["value"] if c else e["value"],
        "model_value": e["value"],
        "corrected": c is not None,
        "corrected_at": c["at"] if c else None,
        "status": "corrected" if c else e["status"],
        "model_status": e["status"],
        "confidence": e.get("confidence", 0.0),
        "source": e.get("source"),
        "note": e.get("note"),
        "important": f.important,
    }
    out["review"] = not out["corrected"] and (
        e["status"] in REVIEW_STATUSES or (f.important and out["value"] is None)
    )
    return out


def build(t: Template, result: dict, corr: dict, lang: str) -> dict:
    entries = result.get("entries") or {}
    values = corr.get("values") or {}
    n_rows = result.get("rows") or {}
    fields, data, rows = [], {}, {}
    for f in t.fields:
        if f.kind != "array":
            cell = _cell(entries, values, f.name, f, lang, False)
            fields.append(cell)
            data[f.name] = cell["value"]
            continue
        idx = _row_indexes(result, corr, f.name)
        rows[f.name] = []
        data[f.name] = []
        for i in idx:
            added = i >= n_rows.get(f.name, 0)
            cells = [
                _cell(entries, values, f"{f.name}.{i}.{s.name}", s, lang, added) for s in f.items
            ]
            rows[f.name].append({"index": i, "added": added, "cells": cells})
            data[f.name].append({c["name"]: c["value"] for c in cells})

    def label(path: str) -> str:
        fld = t.field(path.split(".")[0])
        return fld.lbl(lang) if fld else path

    found = checks.run(t, data, lang, label)
    failed_paths = set()
    for c in found:
        if c.status == "failed":
            failed_paths.update(c.fields)
    # Map renumbered line_items.{k}.x back to stable indexes for flags.
    for f in t.fields:
        if f.kind == "array":
            for k, row in enumerate(rows[f.name]):
                for cell in row["cells"]:
                    if f"{f.name}.{k}.{cell['name']}" in failed_paths and not cell["corrected"]:
                        cell["review"] = True
    for cell in fields:
        if cell["path"] in failed_paths and not cell["corrected"]:
            cell["review"] = True
    all_cells = fields + [c for f in rows.values() for r in f for c in r["cells"]]
    return {
        "data": data,
        "fields": fields,
        "rows": rows,
        "checks": [c.__dict__ for c in found],
        "valid": not list(t.validator.iter_errors(data)),
        "counts": {
            "fields": len(all_cells),
            "filled": sum(1 for c in all_cells if c["value"] is not None),
            "review": sum(1 for c in all_cells if c["review"]),
            "corrected": sum(1 for c in all_cells if c["corrected"]),
        },
    }
