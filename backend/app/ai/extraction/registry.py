"""Extraction templates: versioned JSON Schema files (spec §4.8).

Built-in templates live in ./templates. Admins can add templates or override built-in ones by
dropping `<name>.json` files into EXTRACTION_TEMPLATES_DIR (same name + higher x-version wins).
Each schema is checked when loaded; a broken file is skipped and logged, never half-used."""

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import structlog
from jsonschema import Draft202012Validator, FormatChecker

from app.core.config import get_settings
from app.document_processing.normalization.text import normalize_for_matching

log = structlog.get_logger()
BUILTIN = Path(__file__).parent / "templates"
KINDS = {"string", "text", "number", "integer", "date", "currency"}


@dataclass
class Field:
    name: str
    kind: str  # string | text | number | integer | date | currency | array
    label: dict[str, str]
    aliases: list[str]
    description: str
    important: bool = False
    items: list["Field"] = field(default_factory=list)  # for arrays

    def lbl(self, lang: str) -> str:
        return self.label.get(lang) or self.label.get("en") or self.name


@dataclass
class Template:
    name: str
    version: int
    title: dict[str, str]
    description: dict[str, str]
    keywords: list[str]
    checks: list[str]
    schema: dict
    fields: list[Field]

    @property
    def validator(self) -> Draft202012Validator:
        return Draft202012Validator(self.schema, format_checker=FormatChecker())

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)

    def public(self, lang: str) -> dict:
        def out(f: Field) -> dict:
            d = {"name": f.name, "kind": f.kind, "label": f.lbl(lang), "important": f.important}
            if f.items:
                d["items"] = [out(i) for i in f.items]
            return d

        return {
            "name": self.name,
            "version": self.version,
            "title": self.title.get(lang) or self.title["en"],
            "description": self.description.get(lang) or self.description["en"],
            "fields": [out(f) for f in self.fields],
        }


class TemplateError(ValueError):
    pass


def _field(name: str, spec: dict) -> Field:
    kind = spec.get("x-kind")
    if kind == "array":
        props = spec["items"]["properties"]
        items = [_field(n, s) for n, s in props.items()]
        if any(i.kind not in KINDS for i in items):
            raise TemplateError(f"{name}: array items must be simple fields")
    elif kind not in KINDS:
        raise TemplateError(f"{name}: unknown x-kind {kind!r}")
    else:
        items = []
    return Field(
        name=name,
        kind=kind,
        label=spec.get("x-label") or {"en": spec.get("title", name)},
        aliases=list(spec.get("x-aliases", [])),
        description=spec.get("description", ""),
        important=bool(spec.get("x-important")),
        items=items,
    )


def parse(doc: dict) -> Template:
    Draft202012Validator.check_schema(doc)
    name = doc.get("x-name", "")
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", name):
        raise TemplateError(f"invalid template name {name!r}")
    if doc.get("type") != "object" or not doc.get("properties"):
        raise TemplateError(f"{name}: schema must be an object with properties")
    return Template(
        name=name,
        version=int(doc.get("x-version", 1)),
        title=doc.get("x-title") or {"en": name},
        description=doc.get("x-description") or {"en": ""},
        keywords=list(doc.get("x-keywords", [])),
        checks=list(doc.get("x-checks", [])),
        schema=doc,
        fields=[_field(n, s) for n, s in doc["properties"].items()],
    )


@lru_cache(maxsize=1)
def templates() -> dict[str, Template]:
    found: dict[str, Template] = {}
    dirs = [BUILTIN]
    extra = get_settings().extraction_templates_dir
    if extra:
        dirs.append(Path(extra))
    for d in dirs:
        for path in sorted(d.glob("*.json")) if d.is_dir() else []:
            try:
                t = parse(json.loads(path.read_text(encoding="utf-8")))
            except (ValueError, KeyError, TypeError, OSError) as exc:
                log.warning("extraction_template_invalid", path=str(path), error=str(exc))
                continue
            current = found.get(t.name)
            if current is None or d != BUILTIN and t.version >= current.version:
                found[t.name] = t
    return found


def get_template(name: str) -> Template | None:
    return templates().get(name)


def suggest(text: str) -> list[tuple[str, float]]:
    """Ranks templates by how many of their keywords occur in the document's opening text."""
    folded = normalize_for_matching(text[:20000])
    scores = []
    for t in templates().values():
        hits = sum(
            min(folded.count(normalize_for_matching(k)), 3) * (2 if " " in k else 1)
            for k in t.keywords
        )
        scores.append((t.name, float(hits)))
    total = sum(s for _, s in scores) or 1.0
    return sorted(((n, round(s / total, 3)) for n, s in scores), key=lambda x: -x[1])
