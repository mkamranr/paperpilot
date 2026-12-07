"""Structured extraction (spec §4.8): passages → model JSON → schema validation (retry with the
errors) → every value checked against the document → entries with citation and confidence.

If the model is unavailable or is the model-free dev provider, a rule-based reader
("Label: value" lines and simple item tables) is used instead, and the result says so."""

import json
import re
from dataclasses import dataclass, field

from app.ai.extraction.registry import Field, Template
from app.ai.extraction.values import ValueError_, appears_in, coerce, dates_in, numbers_in
from app.ai.prompts.registry import get_prompt
from app.ai.providers.llm import ChatMessage, LLMUnavailableError, get_llm
from app.ai.rag.citations import Passage
from app.ai.rag.retrieval import format_passages
from app.core.config import get_settings
from app.document_processing.chunking.chunker import estimate_tokens
from app.document_processing.normalization.text import normalize_for_matching

DEV_PROVIDERS = {"extractive-dev"}


@dataclass
class EResult:
    entries: dict[str, dict]
    rows: dict[str, int]
    stats: dict = field(default_factory=dict)
    model_name: str | None = None
    prompt_version: str | None = None


# --------------------------------------------------------------------------- context
def select_passages(t: Template, passages: list[Passage], budget: int) -> list[Passage]:
    """All passages if they fit; otherwise the opening ones plus those that mention the
    template's labels/keywords or contain many figures, kept in document order."""
    if sum(estimate_tokens(p.content) for p in passages) <= budget:
        return passages
    cues = [normalize_for_matching(a) for f in t.fields for a in f.aliases] + [
        normalize_for_matching(k) for k in t.keywords
    ]

    def score(p: Passage) -> float:
        text = normalize_for_matching(p.content)
        return sum(1 for c in cues if c and c in text) + 0.2 * min(len(numbers_in(p.content)), 10)

    chosen = list(passages[:2])
    used = sum(estimate_tokens(p.content) for p in chosen)
    for p in sorted(passages[2:], key=score, reverse=True):
        cost = estimate_tokens(p.content)
        if used + cost > budget:
            continue
        chosen.append(p)
        used += cost
    order = {p.marker: i for i, p in enumerate(passages)}
    return sorted(chosen, key=lambda p: order[p.marker])


# --------------------------------------------------------------------------- prompt
_KIND_HINT = {
    "string": "text",
    "text": "short",
    "number": "number",
    "integer": "whole number",
    "date": "date YYYY-MM-DD",
    "currency": "ISO currency code",
}


def field_list(t: Template) -> str:
    lines = []
    for f in t.fields:
        if f.kind == "array":
            subs = "; ".join(f"{i.name} ({_KIND_HINT[i.kind]})" for i in f.items)
            lines.append(f"- {f.name} (list of rows): {f.description}. Each row: {subs}")
        else:
            lines.append(f"- {f.name} ({_KIND_HINT[f.kind]}): {f.description}")
    return "\n".join(lines)


def output_shape(t: Template) -> str:
    shape: dict = {}
    for f in t.fields:
        if f.kind == "array":
            row = {i.name: "…" for i in f.items}
            row["source"] = "P2"
            shape[f.name] = [row]
        else:
            shape[f.name] = {"value": "…", "source": "P1"}
    return json.dumps({"fields": shape}, ensure_ascii=False)


def parse_json(raw: str) -> dict | None:
    raw = re.sub(r"```(?:json)?", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data["fields"] if isinstance(data.get("fields"), dict) else data


@dataclass
class Raw:
    """Values as read (before verification): path → (value, source marker, raw text)."""

    values: dict[str, tuple] = field(default_factory=dict)
    rows: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


def _one(f: Field, obj, row_source=None):  # type: ignore[no-untyped-def]
    if isinstance(obj, dict) and "value" in obj:
        value, source = obj.get("value"), obj.get("source") or row_source
    else:
        value, source = obj, row_source
    return value, source if isinstance(source, str) else None


def read_model_output(t: Template, data: dict) -> Raw:
    out = Raw()
    for f in t.fields:
        obj = data.get(f.name)
        if f.kind == "array":
            rows = obj if isinstance(obj, list) else []
            rows = [r for r in rows if isinstance(r, dict)]
            out.rows[f.name] = len(rows)
            for i, row in enumerate(rows):
                src = row.get("source") if isinstance(row.get("source"), str) else None
                for sub in f.items:
                    _store(out, f"{f.name}.{i}.{sub.name}", sub, *_one(sub, row.get(sub.name), src))
        else:
            _store(out, f.name, f, *_one(f, obj))
    return out


def _store(out: Raw, path: str, f: Field, value, source) -> None:  # type: ignore[no-untyped-def]
    try:
        out.values[path] = (coerce(value, f.kind), source, value)
    except ValueError_ as exc:
        out.values[path] = (None, source, value)
        out.errors[path] = f"{exc} (got {str(value)[:60]!r})"


def to_data(t: Template, values: dict[str, tuple], rows: dict[str, int]) -> dict:
    data: dict = {}
    for f in t.fields:
        if f.kind == "array":
            data[f.name] = [
                {s.name: values.get(f"{f.name}.{i}.{s.name}", (None,))[0] for s in f.items}
                for i in range(rows.get(f.name, 0))
            ]
        else:
            data[f.name] = values.get(f.name, (None,))[0]
    return data


def schema_errors(t: Template, data: dict) -> dict[str, str]:
    errs = {}
    for e in t.validator.iter_errors(data):
        path = ".".join(str(p) for p in e.absolute_path) or "(root)"
        errs[path] = e.message[:160]
    return errs


# --------------------------------------------------------------------------- rules reader
def _alias_rx(alias: str) -> re.Pattern:
    a = re.escape(alias).replace(r"\ ", r"\s+")
    lead = r"(?<!\w)" if alias[:1].isascii() else r"(?<![\w؀-ۿ])"
    return re.compile(lead + a + r"\s*(?:\([^)]*\))?\s*[:：\-–]\s*(.+)$", re.I | re.M)


def rules_read(t: Template, passages: list[Passage]) -> Raw:
    out = Raw()
    for f in t.fields:
        if f.kind == "array":
            _rules_table(out, f, passages)
            continue
        hit = None
        for alias in sorted(f.aliases, key=len, reverse=True):
            rx = _alias_rx(alias)
            for p in passages:
                m = rx.search(p.content)
                if m:
                    hit = (m.group(1).strip(), p.marker)
                    break
            if hit:
                break
        if hit is None and f.kind == "currency":
            for p in passages:
                try:
                    hit = (coerce(p.content, "currency"), p.marker)
                    break
                except ValueError_:
                    continue
        if hit is None:
            continue
        text, marker = hit
        if f.kind in ("number", "integer"):
            m = re.search(r"\(?-?[\d٠-٩][\d٠-٩,٬.]*\)?", text)
            text = m.group(0) if m else text
        _store(out, f.name, f, text, marker)
    return out


_CELL_NUM = re.compile(
    r"(?:[A-Za-z\u0600-\u06FF.$€£]{1,4}\s?)?\(?-?\d[\d,]*(?:\.\d+)?\)?(?:\s?[A-Za-z\u0600-\u06FF.]{1,5})?"
)
_SUMMARY_ROW = re.compile(r"total|subtotal|vat|tax|المجموع|الإجمالي|الضريبة", re.I)


_TRAILING_NUMS = re.compile(
    r"^(?P<text>[^:|]*?[^\W\d_][^:|]*?)((?:\s+\(?-?\d[\d,]*(?:\.\d+)?\)?)+)\s*$"
)


def _cells(line: str, numbers: int = 0) -> list[str]:
    if "|" in line:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
    else:
        cells = [c.strip() for c in re.split(r"\t+|\s{2,}", line.strip())]
        # PDF text often loses column spacing: "Office chair 10 450.00 4,500.00".
        if len(cells) == 1 and numbers:
            m = _TRAILING_NUMS.match(line.strip())
            if m:
                nums = m.group(2).split()
                if len(nums) >= numbers:
                    head = (m.group("text") + " " + " ".join(nums[:-numbers])).strip()
                    cells = [head, *nums[-numbers:]]
    return [c for c in cells if c]


def _rules_table(out: Raw, f: Field, passages: list[Passage]) -> None:
    """Rows of a simple item table: one text cell followed by one number cell per number field,
    separated by "|", tabs or runs of spaces (e.g. "Office chair | 10 | 450.00 | 4,500.00")."""
    text_fields = [i for i in f.items if i.kind in ("string", "text")]
    num_fields = [i for i in f.items if i.kind in ("number", "integer")]
    if len(text_fields) != 1 or not num_fields:
        return
    n, i = len(num_fields), 0
    for p in passages:
        for line in p.content.splitlines():
            cells = _cells(line.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩٬٫", "0123456789,.")), n)
            if len(cells) != n + 1 or _SUMMARY_ROW.search(cells[0]):
                continue
            if not re.search(r"[^\W\d_]", cells[0]) or not all(
                _CELL_NUM.fullmatch(c) for c in cells[1:]
            ):
                continue
            _store(out, f"{f.name}.{i}.{text_fields[0].name}", text_fields[0], cells[0], p.marker)
            for k, nf in enumerate(num_fields):
                _store(out, f"{f.name}.{i}.{nf.name}", nf, cells[k + 1], p.marker)
            i += 1
    out.rows[f.name] = i


# --------------------------------------------------------------------------- verification
def _kind_of(t: Template, path: str) -> str:
    parts = path.split(".")
    f = t.field(parts[0])
    if f is None:
        return "string"
    if f.kind == "array":
        sub = next((i for i in f.items if i.name == parts[-1]), None)
        return sub.kind if sub else "string"
    return f.kind


def _source(p: Passage) -> dict:
    return {
        "passage": p.marker,
        "chunk_id": p.chunk_id,
        "page": p.page_start,
        "page_end": p.page_end,
        "bboxes": p.bboxes,
        "ocr": p.from_ocr,
    }


def verify(t: Template, raw: Raw, passages: list[Passage], method: str) -> dict[str, dict]:
    by_marker = {p.marker: p for p in passages}
    top = 0.95 if method == "llm" else 0.85
    entries = {}
    for path, (value, marker, original) in raw.values.items():
        kind = _kind_of(t, path)
        e: dict = {"value": value, "status": "not_found", "confidence": 0.0, "source": None}
        if original is not None and str(original) != str(value):
            e["raw"] = str(original)[:200]
        if path in raw.errors:
            e.update(status="invalid", note=raw.errors[path])
        elif value is not None:
            cited = by_marker.get(marker) if marker else None
            score = appears_in(value, kind, cited.content) if cited else 0.0
            if kind == "text":
                if cited and score >= 0.4:
                    e.update(status="supported", confidence=0.7, source=_source(cited))
                else:
                    e.update(
                        status="unverified",
                        confidence=0.3,
                        source=_source(cited) if cited else None,
                    )
            elif score >= 1.0 or (score >= 0.85 and kind == "string"):
                conf = top - (0.2 if cited.low_ocr_confidence else 0.05 if cited.from_ocr else 0)
                e.update(status="verified", confidence=round(conf, 2), source=_source(cited))
            else:
                other = next(
                    (
                        p
                        for p in passages
                        if p is not cited
                        and appears_in(value, kind, p.content)
                        >= (0.85 if kind == "string" else 1.0)
                    ),
                    None,
                )
                if other:
                    e.update(status="relocated", confidence=0.75, source=_source(other))
                else:
                    e.update(
                        status="unverified",
                        confidence=0.3,
                        source=_source(cited) if cited else None,
                    )
        entries[path] = e
    return entries


# --------------------------------------------------------------------------- main
async def extract(t: Template, passages: list[Passage], *, use_llm: bool = True) -> EResult:
    s = get_settings()
    chosen = select_passages(t, passages, s.extraction_max_context_tokens)
    stats: dict = {
        "passages_total": len(passages),
        "passages_used": len(chosen),
        "attempts": 0,
        "notes": [],
    }
    if len(chosen) < len(passages):
        stats["notes"].append("long_document")
    llm = get_llm() if use_llm else None
    raw: Raw | None = None
    model_name = prompt_version = None

    if llm is not None and llm.name not in DEV_PROVIDERS:
        prompt = get_prompt("extraction")
        system, user = prompt.render(
            template_title=t.title["en"],
            output_shape=output_shape(t),
            field_list=field_list(t),
            passages=format_passages({p.marker: p for p in chosen}),
        )
        messages = [ChatMessage("system", system), ChatMessage("user", user)]
        try:
            for attempt in range(1 + max(0, s.extraction_max_retries)):
                stats["attempts"] = attempt + 1
                reply = await llm.complete(messages, temperature=0.0, max_tokens=2500)
                data = parse_json(reply)
                if data is None:
                    problems = {"(root)": "the reply was not one JSON object"}
                    candidate = None
                else:
                    candidate = read_model_output(t, data)
                    problems = dict(candidate.errors)
                    problems.update(schema_errors(t, to_data(t, candidate.values, candidate.rows)))
                if candidate is not None:
                    raw = candidate  # the latest readable answer wins
                if not problems:
                    break
                messages += [
                    ChatMessage("assistant", reply[:6000]),
                    ChatMessage(
                        "user",
                        "Your JSON has these problems:\n"
                        + "\n".join(f"- {k}: {v}" for k, v in list(problems.items())[:20])
                        + "\nReturn the corrected JSON object only, same shape.",
                    ),
                ]
            if raw is not None:
                model_name, prompt_version = llm.name, prompt.id
                stats["method"] = "llm"
            else:
                stats["notes"].append("llm_unusable")
        except LLMUnavailableError:
            stats["notes"].append("llm_unavailable")
    elif llm is not None:
        stats["notes"].append("dev_provider")

    if raw is None:
        raw = rules_read(t, chosen)
        stats["method"] = "rules"

    # Final guarantee: what is saved validates against the schema.
    data = to_data(t, raw.values, raw.rows)
    for path, msg in schema_errors(t, data).items():
        if path in raw.values:
            v = raw.values[path]
            raw.values[path] = (None, v[1], v[2])
            raw.errors[path] = msg
    entries = verify(t, raw, chosen, stats["method"])
    for f in t.fields:
        if f.kind != "array" and f.name not in entries:
            entries[f.name] = {
                "value": None,
                "status": "not_found",
                "confidence": 0.0,
                "source": None,
            }
        raw.rows.setdefault(f.name, 0) if f.kind == "array" else None
    by_status: dict[str, int] = {}
    for e in entries.values():
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    stats["by_status"] = by_status
    stats["missing_important"] = [
        f.name
        for f in t.fields
        if f.important and f.kind != "array" and entries.get(f.name, {}).get("value") is None
    ]
    stats["dates_seen"] = len({d for p in chosen for d in dates_in(p.content)})
    return EResult(entries, raw.rows, stats, model_name, prompt_version)
