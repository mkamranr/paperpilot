# MVP acceptance (spec §14.4)

Status on 30 Nov 2026. "Automated" = checked on every CI run by the named tests;
"Server" = must be run once on the target server (the development sandbox can't run Docker or
download models). Run everything with `scripts/acceptance.sh`.

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Register and log in | Automated | e2e `milestone1` (register → sign in → reload → sign out); `test_auth.py` |
| 2 | Upload a supported document | Automated | e2e `milestone2`; `test_documents.py::test_upload_process_and_read_pdf`, `test_docx_and_arabic_txt`, invalid-file tests |
| 3 | Processed asynchronously | Automated | DB-backed jobs dispatched after commit; `test_documents.py` (idempotency, retries, dead jobs, crash recovery) |
| 4 | Processing progress visible | Automated | e2e `milestone2` waits for status changes in the list; `GET /documents/{id}/status` |
| 5 | Open the document | Automated | e2e `milestone2` (PDF viewer + extracted text) |
| 6 | Ask questions | Automated (stand-in model) / **Server** (qwen3:8b) | e2e `milestone4`; `test_chat.py::test_chat_answers_with_valid_page_citations` |
| 7 | Valid page citations | Automated / **Server** | `test_chat.py` (fabricated ids dropped, numbers checked, citation opens the page); `rag_eval` citation precision with the real model |
| 8 | Unsupported questions handled honestly | Automated / **Server** | `test_unsupported_and_fabricated_citations_are_handled`, `test_insufficient_evidence_skips_the_model`, `test_strict_mode_turns_uncited_answers_into_not_found`; `rag_eval` not-found accuracy |
| 9 | Two documents compared | Automated | e2e `milestone5`; `test_comparison.py` |
| 10 | Meaning-changing differences identified | Automated | `test_comparison.py` (amount, period, obligation/prohibition flips → critical); `comparison_eval` 1.00 on synthetic pairs |
| 11 | Arabic–English mismatches on the test dataset | Automated (rules) / **Server** (AI items) | e2e `milestone6`; `test_translation.py`; `translation_eval` precision/recall 1.00 on 7 rule-detectable items; the AI-only item needs `--llm` |
| 12 | Export reports | Automated | e2e `milestone5`–`milestone7` (PDF, Excel, JSON); `test_comparison.py`, `test_translation.py`, `test_extraction.py` (PDF/DOCX/CSV/XLSX/JSON, Arabic), summary export |
| 13 | No access to another user's documents | Automated | **`test_tenant_isolation.py`** — every one of 64 non-public routes called with another user's ids; e2e `milestone1` second test |
| 14 | Deletion removes stored content and vectors | Automated | `test_documents.py::test_delete_removes_file_pages_and_frees_checksum`, `test_intelligence.py::test_deleted_documents_leave_the_index`, comparison/translation/extraction cascade tests, retention test |
| 15 | Runs through Docker Compose | CI build + **Server** | CI `compose` job builds the images and starts the core services; full stack incl. workers, inference and Ollama on the server |
| 16 | Runs against a local LLM without external API access | **Server** | default `AI_PROVIDER=ollama` on the private network, `ENABLE_EXTERNAL_AI=false`; verify with the egress test below |

## Server acceptance run

```bash
docker compose --profile ai up -d --build
docker compose exec ollama ollama pull qwen3:8b          # skip if loaded from the offline bundle
docker compose run --rm backend python -m app.cli create-admin --email admin@example.com
scripts/health-check.sh
scripts/acceptance.sh --server https://your-host      # E2E against the real stack + evals
```

**Criterion 16 — no external access.** Block outbound traffic from the containers, then repeat
the chat E2E and an evaluation:

```bash
sudo iptables -I DOCKER-USER -o eth0 -m conntrack --ctstate NEW -j DROP   # eth0 = uplink
cd frontend && BASE_URL=https://your-host npx playwright test e2e/milestone4.spec.ts
docker compose exec backend python -m evaluation.rag_eval
sudo iptables -D DOCKER-USER -o eth0 -m conntrack --ctstate NEW -j DROP
```

Record the results (and the server-side evaluation numbers) in docs/evaluation.md and tick the
"Server" items here.
