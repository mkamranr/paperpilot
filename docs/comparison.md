# Document comparison

```
A pages ─┐                               ┌─ exact word diff (insert/delete spans)
         ├─ segment into clauses/sentences ─ align ─┤
B pages ─┘   (page, bbox, section, clause no.)      └─ rules: numbers · amounts · % · dates ·
                                                            negation · must/may/must not · topics
     → category + severity (explicit policy)
     → LLM explains the most significant changes (may raise severity, never lower)
     → differences + side-by-side rows + summary → PDF / DOCX report
```

## Alignment

1. Identical units (after Arabic/case/punctuation normalisation) are anchored in order.
2. Between anchors, units pair by monotonic dynamic programming on a similarity score
   (character ratio + word overlap, +0.1 for the same clause number). Pairs below 0.45 become
   REMOVED + ADDED; pairs below 0.6 are marked for review.
3. A removed unit that reappears ≥ 0.85 similar elsewhere is reported as moved.
4. Formatting-only differences are recorded as `UNCHANGED` / informational and hidden by default.

Arabic text is compared on its normalised form (diacritics, alef/ya/ta-marbuta variants, Eastern
digits), so spelling variants don't show up as changes. Number words (thirty, ثلاثون) count as
numbers.

## Categories

`ADDED`, `REMOVED`, `MODIFIED`, `NUMERIC_CHANGE` (amount, date, percentage, period),
`NEEDS_REVIEW` (weak alignment), `POTENTIAL_CONTRADICTION` (AI review), `UNCHANGED`
(formatting only). `TRANSLATION_MISMATCH` is used by translation verification (M6).

## Severity policies (`COMPARISON_SEVERITY_POLICY`)

| | contract (default) | conservative | lenient |
|---|---|---|---|
| obligation change (must ↔ may ↔ must not) or negation flip | critical | critical | critical |
| number/date/% change in payment, termination or liability clause | critical | critical | high |
| other number/date/% change | high | critical | high |
| removed clause | high (critical if sensitive + numbers/obligation) | critical | high |
| added clause | medium (high if sensitive + numbers/obligation) | medium (critical if sensitive + numbers/obligation) | medium (high if sensitive + numbers/obligation) |
| wording change that alters meaning | medium | medium | medium |
| minor wording | low | low | low |
| formatting only | informational | informational | informational |

Sensitive topics are detected by English and Arabic keywords (payment: fee, rent, salary, دفع,
إيجار…; termination: notice, terminate, إنهاء، إشعار…; liability: indemnity, penalty, تعويض…).
Edit `app/ai/comparison/rules.py` (`TOPICS`) and `severity.py` to adapt them.

## AI review

Differences at or above `COMPARISON_LLM_MIN_SEVERITY` (default medium), most severe first, up to
`COMPARISON_LLM_MAX_ITEMS` (default 25), are sent to the LLM in batches of 5 with prompt
`comparison_classify.v1`. The answer must be JSON; invalid items are ignored. The AI:

- replaces the rule-based explanation with a plain-language one;
- can raise severity, never lower it;
- when it judges "meaning unchanged" for a high/critical rule finding, the difference is flagged
  for human review instead of being downgraded.

If the model is unavailable the comparison still completes with rule-based explanations.

## Privacy

Comparisons store the aligned text of both documents. Deleting either document deletes its
comparisons.

## Quality

`python -m evaluation.comparison_eval` measures precision, recall and severity agreement against
labelled pairs (`evaluation/data/comparison/*-truth.json`): 3 synthetic pairs (lease, employment,
Arabic employment) currently score precision 1.00, recall 1.00, severity agreement 1.00 with
rules only. These pairs were written alongside the rules, so treat the score as a regression
check, not a quality estimate: add real document versions with independent labels.
