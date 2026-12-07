"""Field-level accuracy of structured extraction on the labelled samples.

    python -m evaluation.extraction_eval            # rule-based reader (no model)
    python -m evaluation.extraction_eval --llm      # configured LLM (run on the server)

A field counts as correct when the extracted value equals the label (numbers within 0.01,
strings compared after Arabic/case/whitespace folding). Also reports how many correct values
were verified against the cited passage and how many wrong values were flagged for review —
the second number is what protects users."""

import argparse
import asyncio
import json
from pathlib import Path

from app.ai.extraction.engine import extract
from app.ai.extraction.registry import get_template
from app.ai.rag.citations import Passage
from app.document_processing.normalization.text import normalize_for_matching

DATA = Path(__file__).parent / "data" / "extraction"


def passages(text: str) -> list[Passage]:
    paras = [p for p in text.split("\n\n") if p.strip()]
    return [Passage(f"P{i + 1}", f"c{i}", "d", "f", 1, 1, p) for i, p in enumerate(paras)]


def same(a, b) -> bool:  # type: ignore[no-untyped-def]
    if isinstance(b, int | float) and isinstance(a, int | float):
        return abs(a - b) < 0.01
    if a is None or b is None:
        return a is b
    return " ".join(normalize_for_matching(str(a)).split()) == " ".join(
        normalize_for_matching(str(b)).split()
    )


def flatten(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if isinstance(v, list):
            for i, row in enumerate(v):
                for kk, vv in row.items():
                    out[f"{k}.{i}.{kk}"] = vv
        else:
            out[k] = v
    return out


async def run(use_llm: bool) -> dict:
    total = correct = verified = wrong = wrong_flagged = 0
    per_file = {}
    for truth_path in sorted(DATA.glob("*-truth.json")):
        truth = json.loads(truth_path.read_text())
        text = (DATA / truth_path.name.replace("-truth.json", ".txt")).read_text()
        r = await extract(get_template(truth["template"]), passages(text), use_llm=use_llm)
        ok = 0
        for path, want in flatten(truth["fields"]).items():
            e = r.entries.get(path, {"value": None, "status": "not_found"})
            total += 1
            if same(e["value"], want):
                ok += 1
                correct += 1
                verified += e["status"] in ("verified", "relocated", "supported")
            else:
                wrong += 1
                wrong_flagged += e["status"] in ("unverified", "invalid", "not_found")
                print(f"  {truth_path.stem:22} {path:28} got={e['value']!r} want={want!r}")
        per_file[truth_path.stem.replace("-truth", "")] = {
            "accuracy": round(ok / len(flatten(truth["fields"])), 3),
            "method": r.stats["method"],
        }
    return {
        "field_accuracy": round(correct / total, 3),
        "correct_and_verified": round(verified / max(correct, 1), 3),
        "wrong_values_flagged": round(wrong_flagged / wrong, 3) if wrong else None,
        "fields": total,
        "files": per_file,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true")
    args = ap.parse_args()
    print(json.dumps(asyncio.run(run(args.llm)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
