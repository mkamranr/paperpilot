# Structured extraction and reports (Milestone 7)

Pick a document type and PaperPilot fills its fields. Every value is checked against the
document, links to the page it came from, and can be corrected; the original output is kept.

## Templates

Seven built-in templates, each a versioned JSON Schema (draft 2020-12) in
`backend/app/ai/extraction/templates/`:

| Template | Highlights |
|---|---|
| `invoice` | vendor, TRN, customer, number, dates, currency, subtotal/tax/total, line items |
| `purchase_order` | buyer, supplier, PO number, order/delivery dates, address, terms, totals, items |
| `employment_contract` | parties, title, dates, salary + currency, probation, hours, leave, notice, law |
| `rental_agreement` | landlord, tenant, property, term, annual rent, payment, deposit, use, notice |
| `insurance_policy` | insurer, policyholder, number, type, period, premium, sum insured, deductible, coverages |
| `academic_paper` | title, authors, year, venue, DOI, keywords, question, method, findings, limitations |
| `business_agreement` | title, parties, dates, value, payment, termination, confidentiality, liability, law, disputes |

Each field has `x-kind` (string, text, number, integer, date, currency, array), English and
Arabic labels, aliases (used by the rule reader and to pick passages) and `x-important` for key
fields. `x-checks` lists consistency checks. The document type is suggested from keywords
(English and Arabic); the user confirms or changes it.

**Admins** can add templates or override built-in ones by placing `<name>.json` files in
`EXTRACTION_TEMPLATES_DIR` (an override needs the same or higher `x-version`). Files are
validated at load; a broken file is skipped and logged. A user-facing template builder is
planned for Release 2.

## How a value is produced

1. **Passages**: the document's chunks as P1…Pn. If they exceed
   `EXTRACTION_MAX_CONTEXT_TOKENS`, the opening passages plus those mentioning the template's
   labels/keywords or with many figures are used (noted on the result).
2. **Model** (`extraction.v1` prompt): returns `{"fields": {name: {"value", "source"}}}`, list
   fields as rows with a `source`. Numbers plain, dates ISO, currency ISO code.
3. **Validation**: values are coerced to the field type (Arabic-Indic digits, `1,200`,
   `(1,200)`, Arabic month names, `درهم` → AED…) and the whole object is validated against the
   schema. On problems the model is asked again with the list of errors
   (`EXTRACTION_MAX_RETRIES`, default 1). Anything still invalid is saved as **null + invalid**
   with the raw text kept — never guessed. What is saved always validates.
4. **Verification** against the document:

| Status | Meaning | Confidence |
|---|---|---|
| verified | value is written in the cited passage | 0.95 (model) / 0.85 (rules), lower for OCR text |
| relocated | not in the cited passage but written elsewhere; citation corrected | 0.75 |
| supported | long-text field, cited passage overlaps the summary | 0.70 |
| unverified | not found in the document — flagged for review | 0.30 |
| invalid | could not be read as the field type | 0 |
| not_found | not stated | 0 |

5. **Checks** (computed on every read, so they follow corrections): quantity × unit price =
   line total; line totals = subtotal; subtotal + tax = total; due/delivery/end date after the
   start date. A failed check flags the fields involved.

If the model is unavailable, or only the model-free dev provider is configured, a **rule
reader** fills fields from "Label: value" lines (English and Arabic aliases) and simple item
tables (`|`, tabs or aligned columns). The result says which method was used.

## Corrections

Stored separately from the output (`extraction_jobs.corrections`): set a value (validated for
the field type), undo it, add or remove list rows. Every change is audited
(`extraction.corrected`). Exports and the result use the corrected values; the original value
and status remain visible.

## Exports and reports

- Extraction: **JSON** (clean data + per-field page/confidence/status/corrected + checks),
  **CSV** (one row per field, UTF-8 with BOM for Excel) and **Excel** (Fields sheet, one sheet
  per list, Checks, About; right-to-left sheets for Arabic users; review rows highlighted).
  Cells that would run as formulas are neutralised.
- Summaries: **PDF/Word** with numbered citations, a source list and the AI notice.
- **Reports** page: comparisons, translation checks, extractions and summaries with their
  export buttons. Files are rendered on demand; nothing extra is stored.

## Settings

| Variable | Default | |
|---|---|---|
| `EXTRACTION_MAX_CONTEXT_TOKENS` | 6000 | document text per extraction |
| `EXTRACTION_MAX_RETRIES` | 1 | re-asks on invalid JSON |
| `EXTRACTION_DATE_ORDER` | DMY | how `03/04/2025` is read |
| `EXTRACTION_TEMPLATES_DIR` | (empty) | admin templates |

## Limits

- One model call per extraction; very long documents may miss fields outside the chosen
  passages (the result notes it).
- Long-text fields (findings, termination…) are summaries; they are marked "supported", not
  "verified".
- Highlights are at passage level, not the exact value's box.
- Tables are read as text; complex multi-line table cells may need correction.
