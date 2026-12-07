"""Translation verification benchmark (spec §14.3 "translation accuracy"): recall and precision
of detected mismatches against labelled Arabic/English pairs
(evaluation/data/translation/<name>-truth.json), by mismatch type.

    python -m evaluation.translation_eval [--llm] [--provider hashing|local|remote]

Items marked "needs_ai" can only be found by the AI review; they are reported separately so
rule-only runs aren't penalised for them.
"""

import argparse
import asyncio
import json
from pathlib import Path

from app.ai.providers.embeddings import set_embedding_provider
from app.ai.translation.engine import verify
from app.document_processing.normalization.text import normalize_for_matching
from app.document_processing.parsers.basic import parse_txt
from evaluation.retrieval_eval import provider

SAME = {"numeric": {"numeric", "date"}, "date": {"date", "numeric"}}


def pages(path: Path) -> list[dict]:
    doc = parse_txt(path.read_bytes())
    return [
        {"page_number": p.page_number, "blocks": [b.to_json() for b in p.blocks]} for p in doc.pages
    ]


def _in(snippet: str | None, text: str | None) -> bool:
    return not snippet or (
        bool(text) and normalize_for_matching(snippet) in normalize_for_matching(text or "")
    )


async def run(data: Path, use_llm: bool) -> dict:
    tp = fp = fn = ai_only_missed = 0
    rows = []
    for truth_file in sorted((data / "translation").glob("*-truth.json")):
        name = truth_file.name.removesuffix("-truth.json")
        truth = json.loads(truth_file.read_text("utf-8"))
        r = await verify(
            pages(data / "translation" / f"{name}-ar.txt"),
            pages(data / "translation" / f"{name}-en.txt"),
            use_llm=use_llm,
        )
        left = list(r.differences)
        for t in truth:
            ok = SAME.get(t["type"], {t["type"]})
            m = next(
                (
                    d
                    for d in left
                    if (set(d.metadata.get("types", [d.mismatch_type])) & ok)
                    and _in(t.get("source"), d.source_text)
                    and _in(t.get("target"), d.target_text)
                ),
                None,
            )
            if m:
                left.remove(m)
                tp += 1
                rows.append((name, "OK", t["type"], m.severity))
            elif t.get("needs_ai") and not use_llm:
                ai_only_missed += 1
                rows.append((name, "AI-ONLY", t["type"], "-"))
            else:
                fn += 1
                rows.append((name, "MISS", t["type"], "-"))
        for d in left:
            fp += 1
            rows.append((name, "EXTRA", d.mismatch_type, d.severity))
    return {
        "precision": round(tp / max(tp + fp, 1), 3),
        "recall": round(tp / max(tp + fn, 1), 3),
        "ai_only_items_skipped": ai_only_missed,
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).parent / "data"))
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--provider", default="hashing", choices=["hashing", "local", "remote"])
    args = ap.parse_args()
    set_embedding_provider(provider(args.provider))
    r = asyncio.run(run(Path(args.data), args.llm))
    for row in r.pop("rows"):
        print("  {:<10} {:<8} {:<16} {}".format(*row))
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
