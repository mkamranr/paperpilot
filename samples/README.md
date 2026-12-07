# Sample documents

Fictional documents (made-up companies and people) to try every feature. Regenerate them with
`cd backend && python ../samples/make_samples.py`.

| File | Try it with |
|---|---|
| `employment-contract-en.pdf` | Chat ("What is the notice period after probation?"), summaries, search |
| `lease-v1.pdf` → `lease-v2.pdf` | **Comparison** — rent raised to AED 104,000, new 2 % late fee, subletting now prohibited, notice cut from 90 to 60 days |
| `employment-contract-ar.docx` → `employment-contract-en-translation.pdf` | **Translation check** — three seeded errors: salary 18,500 → 15,800, "must not disclose" → "may disclose", clause 7.2 left out |
| `invoice-gulf-office-supplies.pdf` | **Extraction** (Invoice) — totals add up; edit a value to see the checks react |
| `invoice-ar.docx` | **Extraction** with an Arabic invoice and Arabic field labels |
| `employment-contract-ar.docx` | Chat in Arabic ("ما هي مدة فترة التجربة؟") |

The Arabic samples are Word files on purpose: Arabic text layers in PDFs differ a lot between
the tools that produced them, whereas Word text is exact. Scanned Arabic pages go through OCR.
