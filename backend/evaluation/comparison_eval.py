"""Comparison benchmark (spec §14.3): precision and recall of detected differences, plus
severity agreement, against labelled pairs in evaluation/data/comparison/<name>-truth.json.

    python -m evaluation.comparison_eval [--llm]

A truth item matches a reported difference when the category agrees and its `original` /
`revised` snippets occur in the difference's texts (Arabic-normalised). Reported differences
that match no truth item count against precision.
"""

import argparse
import asyncio
import json
from pathlib import Path

from app.ai.comparison.engine import compare
from app.document_processing.normalization.text import normalize_for_matching
from app.document_processing.parsers.basic import parse_txt

ALIASES = {"MODIFIED": {"MODIFIED", "POTENTIAL_CONTRADICTION"}}


def pages(path: Path) -> list[dict]:
    doc = parse_txt(path.read_bytes())
    return [
        {"page_number": p.page_number, "blocks": [b.to_json() for b in p.blocks]} for p in doc.pages
    ]


def _in(snippet: str | None, text: str | None) -> bool:
    if not snippet:
        return True
    return bool(text) and normalize_for_matching(snippet) in normalize_for_matching(text)


async def run(data: Path, use_llm: bool) -> dict:
    totals = {"tp": 0, "fp": 0, "fn": 0, "sev_ok": 0}
    report = []
    for truth_file in sorted((data / "comparison").glob("*-truth.json")):
        name = truth_file.name.removesuffix("-truth.json")
        truth = json.loads(truth_file.read_text("utf-8"))
        result = await compare(
            pages(data / "comparison" / f"{name}-v1.txt"),
            pages(data / "comparison" / f"{name}-v2.txt"),
            policy="contract",
            use_llm=use_llm,
        )
        unmatched = list(result.differences)
        for t in truth:
            ok_cats = ALIASES.get(t["category"], {t["category"]})
            match = next(
                (
                    d
                    for d in unmatched
                    if d.category in ok_cats
                    and _in(t.get("original"), d.original_text)
                    and _in(t.get("revised"), d.revised_text)
                ),
                None,
            )
            if match:
                unmatched.remove(match)
                totals["tp"] += 1
                totals["sev_ok"] += match.severity == t["severity"]
                report.append((name, "OK ", t["category"], t["severity"], match.severity))
            else:
                totals["fn"] += 1
                report.append((name, "MISS", t["category"], t["severity"], "-"))
        for d in unmatched:
            totals["fp"] += 1
            report.append((name, "EXTRA", d.category, "-", d.severity))
    tp = totals["tp"]
    return {
        "precision": round(tp / max(tp + totals["fp"], 1), 3),
        "recall": round(tp / max(tp + totals["fn"], 1), 3),
        "severity_agreement": round(totals["sev_ok"] / max(tp, 1), 3),
        "rows": report,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).parent / "data"))
    ap.add_argument("--llm", action="store_true", help="include the LLM review step")
    args = ap.parse_args()
    r = asyncio.run(run(Path(args.data), args.llm))
    for row in r.pop("rows"):
        print("  {:<14} {:<5} {:<15} expected={:<14} got={}".format(*row))
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
