"""Consistency checks on extracted data (arithmetic and date order). They never change values;
a failed check marks the fields involved for review."""

from dataclasses import dataclass

TOL_ABS, TOL_REL = 0.02, 0.005


@dataclass
class Check:
    name: str
    status: str  # ok | failed
    fields: list[str]
    message: str


MSG = {
    "line_math": {
        "en": "Line {i}: quantity × unit price = {exp}, but the line total is {got}.",
        "ar": "البند {i}: الكمية × سعر الوحدة = {exp}، لكن إجمالي البند {got}.",
    },
    "lines_sum_to_subtotal": {
        "en": "Line totals add up to {exp}, but the subtotal is {got}.",
        "ar": "مجموع البنود {exp}، لكن المجموع الفرعي {got}.",
    },
    "subtotal_plus_tax": {
        "en": "Subtotal + tax = {exp}, but the total is {got}.",
        "ar": "المجموع الفرعي + الضريبة = {exp}، لكن الإجمالي {got}.",
    },
    "date_order": {
        "en": "{later} ({got}) is before {earlier} ({exp}).",
        "ar": "{later} ({got}) يسبق {earlier} ({exp}).",
    },
    "ok": {"en": "Consistent.", "ar": "متسق."},
}
DATE_PAIRS = {
    "due_after_issue": ("invoice_date", "due_date"),
    "delivery_after_order": ("order_date", "delivery_date"),
    "end_after_start": (None, "end_date"),  # start field depends on the template
}
START_FIELDS = ("start_date", "effective_date")


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(TOL_ABS, TOL_REL * max(abs(a), abs(b)))


def _fmt(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def run(template, data: dict, lang: str, label) -> list[Check]:  # type: ignore[no-untyped-def]
    """`label(path)` gives a field's display name."""
    lang = lang if lang in ("en", "ar") else "en"
    out: list[Check] = []
    items = data.get("line_items") or []
    num = lambda v: isinstance(v, int | float) and not isinstance(v, bool)  # noqa: E731

    for name in template.checks:
        if name == "line_math":
            for i, row in enumerate(items):
                q, u, t = row.get("quantity"), row.get("unit_price"), row.get("total")
                if num(q) and num(u) and num(t):
                    exp = q * u
                    ok = _close(exp, t)
                    out.append(
                        Check(
                            f"{name}:{i}",
                            "ok" if ok else "failed",
                            [
                                f"line_items.{i}.quantity",
                                f"line_items.{i}.unit_price",
                                f"line_items.{i}.total",
                            ],
                            MSG["ok"][lang]
                            if ok
                            else MSG[name][lang].format(i=i + 1, exp=_fmt(exp), got=_fmt(t)),
                        )
                    )
        elif name == "lines_sum_to_subtotal":
            totals = [r.get("total") for r in items]
            sub = data.get("subtotal")
            if totals and all(num(t) for t in totals) and num(sub):
                exp = sum(totals)
                ok = _close(exp, sub)
                out.append(
                    Check(
                        name,
                        "ok" if ok else "failed",
                        ["subtotal"],
                        MSG["ok"][lang]
                        if ok
                        else MSG[name][lang].format(exp=_fmt(exp), got=_fmt(sub)),
                    )
                )
        elif name == "subtotal_plus_tax":
            sub, tax, tot = data.get("subtotal"), data.get("tax"), data.get("total")
            if num(sub) and num(tax) and num(tot):
                exp = sub + tax
                ok = _close(exp, tot)
                out.append(
                    Check(
                        name,
                        "ok" if ok else "failed",
                        ["subtotal", "tax", "total"],
                        MSG["ok"][lang]
                        if ok
                        else MSG[name][lang].format(exp=_fmt(exp), got=_fmt(tot)),
                    )
                )
        elif name in DATE_PAIRS:
            a, b = DATE_PAIRS[name]
            if a is None:
                a = next((f for f in START_FIELDS if template.field(f)), None)
            da, db = data.get(a) if a else None, data.get(b)
            if isinstance(da, str) and isinstance(db, str):
                ok = db >= da  # ISO dates compare as strings
                out.append(
                    Check(
                        name,
                        "ok" if ok else "failed",
                        [a, b],
                        MSG["ok"][lang]
                        if ok
                        else MSG["date_order"][lang].format(
                            later=label(b), got=db, earlier=label(a), exp=da
                        ),
                    )
                )
    return out
