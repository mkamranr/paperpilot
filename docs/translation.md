# Translation verification (Milestone 6)

Checks that an English translation of an Arabic document (or the reverse) says the same thing.
It is a reviewer's aid, **not a certified translation and not legal advice**; this notice is in
the UI and in every report.

## What it detects

| Type | How | Default severity |
|---|---|---|
| Number / date / currency mismatch | Facts extracted from both sides (Arabic-Indic digits, `١٨٬٥٠٠`, Arabic and English number words incl. `خمسة وثمانون ألف`, month names, AED/درهم, USD/دولار …) compared as multisets | critical for amounts and money, high for dates |
| Legal force changed | must/shall ↔ may, prohibition ↔ anything else, negation flip; a translator merely adding or dropping "shall" is not flagged | critical |
| Omitted / partly omitted | source sentence with no aligned translation, or a much shorter one | high (critical if it contains a number or obligation) |
| Added | translation text with no source | high/medium |
| Meaning changed | AI review only (conditions, scope, exceptions…) | as judged by the model, never lower than the rules |
| Needs review | AI disagreement or ambiguous source | flagged for human review |

## Design decisions (29 Nov 2026)

- **Rules on all, AI on suspicious + sample.** Every aligned pair gets the rule checks; the LLM
  sees pairs the rules flagged plus a sample of the least-similar clean pairs, at most
  `TRANSLATION_LLM_MAX_PAIRS` (40) per verification, in batches of 5. The AI can raise but never
  lower a severity; when it disagrees with a rule finding the issue is marked for review.
- **Suggestions only for confirmed mismatches** (`TRANSLATION_SUGGESTIONS=true`), labelled
  "AI suggestion — draft, not a certified translation".
- **User chooses the source**; the Arabic document is pre-selected, with a swap button.
- Without a cross-lingual embedding model (`EMBEDDING_CROSS_LINGUAL=false` or the hashing dev
  provider) alignment falls back to numbers, clause numbers, position and length, and the
  verification records a note saying so.
- If the LLM is down or returns unusable output, the verification completes with the rule
  results and `stats.llm_note` explains why.

## Settings

| Variable | Default | |
|---|---|---|
| `TRANSLATION_LLM_ENABLED` | true | AI review on/off |
| `TRANSLATION_LLM_MAX_PAIRS` | 40 | cap per verification |
| `TRANSLATION_SUGGESTIONS` | true | draft corrected translations |
| `EMBEDDING_CROSS_LINGUAL` | true | use embeddings in alignment (BGE-M3 is cross-lingual) |

## Limits

- Arabic ↔ English only; other pairs are refused with `language_pair`.
- Layout is not compared, and tables are compared as text.
- Very free translations (reordered paragraphs) align less well; check omissions manually.
- Quality numbers so far come from synthetic fixtures (see evaluation.md).
