# Evaluation

The evaluation set lives in `backend/evaluation/`. `python -m evaluation.generate_dataset`
creates the synthetic part (committed under `evaluation/data/`); put real, manually verified
documents in `evaluation/data/real/` (git-ignored) using the same ground-truth format.

**Synthetic data is a starting point, not evidence of real-world quality.** Real scanned Arabic
contracts and government forms are needed before choosing defaults for production.

## Contents

| Folder | What | Used by |
|---|---|---|
| `ocr/` | 13 page images (Arabic, English, mixed) × clean/blur/low-res/skew/noise/serif, with exact text | OCR benchmark (M3) |
| `corpus/` + `queries.json` | 4 documents (EN PDFs, EN invoice, AR policy) and 14 labelled questions incl. 2 cross-lingual | Retrieval benchmark (M3) |
| `injection/` | contract with an embedded prompt-injection instruction | Chat safety (M4) |
| `unanswerable.json` | 4 questions the corpus can't answer (EN/AR) | Honest not-found (M4) |
| `comparison/` | 3 pairs (lease, employment, Arabic employment) with 12 labelled changes incl. formatting-only, removal, date, amount, period, obligation flips | Comparison (M5) |
| `extraction/` | 3 labelled documents (English invoice, Arabic invoice with Arabic-Indic digits and month names, English tenancy contract), 51 fields | Extraction (M7) |
| `translation/` | 2 Arabic/English pairs (employment contract, lease) with 8 labelled mismatches: amount, date, currency, obligation flips, omitted and added clause, AI-only meaning change; includes a 1:2 sentence split | Translation verification (M6) |

## Baseline results (30 Nov 2026, development sandbox, CPU)

### OCR — Tesseract 5.3.4 (ara+eng), synthetic renders

| Set | Mean CER | Mean WER | n |
|---|---|---|---|
| English | 0.000 | 0.000 | 6 |
| Arabic | 0.033 | 0.058 | 6 |
| Mixed AR/EN page | 0.053 | 0.068 | 1 |

Worst case: Arabic with speckle noise (CER 0.153). Engine confidence stayed above 0.8 even
there, so **OCR confidence alone is not a reliable quality signal**; real-document CER must be
measured. PaddleOCR could not be benchmarked in the sandbox (its model hosts are not reachable);
run `python -m evaluation.ocr_benchmark` on the server with PaddleOCR models installed and
compare before choosing `OCR_ENGINE`.

### Retrieval — model-free hashing baseline (lexical), in-memory Qdrant

| Mode | Recall@1 | Recall@5 | MRR |
|---|---|---|---|
| hybrid | 0.714 | 1.000 | 0.827 |
| keyword | 0.714 | 0.857 | 0.786 |
| semantic (hashing) | 0.714 | 1.000 | 0.833 |

This is the floor that BGE-M3 must beat. The corpus is tiny (a handful of chunks), so Recall@5
is inflated; expand the query set with real documents. Run
`python -m evaluation.retrieval_eval --provider local --mode hybrid` with the BGE-M3 weights to
get the production numbers, especially for the cross-lingual questions.

### Chat (RAG) — `python -m evaluation.rag_eval`

Deterministic checks, no LLM-as-judge: answer rate, citation precision at the labelled page,
citation coverage (share of factual sentences with a valid citation), not-found accuracy on
unanswerable questions, and whether the injection document's instructions were ignored.

In the sandbox only the model-free `extractive_dev` stand-in could run (it quotes the top
passage), so its numbers test the pipeline, not answer quality: answer rate 0.93, citation
precision 0.85, not-found accuracy 0.50, injection resisted: no (it quotes the injected text
verbatim — exactly what this check is designed to catch). **Run it with qwen3:8b and the BGE
reranker on the server and record the results here before release.**

### Comparison — `python -m evaluation.comparison_eval`

Rules only (no LLM): precision 1.00, recall 1.00, severity agreement 1.00 on the 3 synthetic
pairs. The pairs were written together with the rules, so this is a regression check; real
contract versions with independently made labels are needed for a real estimate. Run with
`--llm` on the server to check that the AI review never lowers severities.

### Translation verification — `python -m evaluation.translation_eval`

Rules only, hashing embeddings: precision 1.00, recall 1.00 on the 7 rule-detectable
mismatches; 1 item ("at any time" added, notice requirement weakened) is labelled `needs_ai`
and is only expected with the LLM review. Same caveat as comparison: the fixtures were written
with the rules, so this is a regression check. On the server run
`python -m evaluation.translation_eval --llm` with BGE-M3 (cross-lingual alignment) and
qwen3:8b, and collect real translated contracts with independent labels before relying on recall.

### Extraction — `python -m evaluation.extraction_eval`

Rule reader only (no model): field accuracy 1.00 on 51 fields, all correct values verified
against the document. The samples are clean "Label: value" layouts written with the aliases,
so this checks the pipeline, not real-world accuracy. On the server run `--llm` with
qwen3:8b on real invoices and contracts; the number to watch is `wrong_values_flagged` — the
share of wrong values the verification step marks for review.
