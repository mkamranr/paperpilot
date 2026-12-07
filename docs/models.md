# Models and AI components

Nothing is hardcoded and nothing is downloaded at runtime. Weights live in `./models`
(`MODELS_PATH`), mounted read-only at `/models` in the worker and inference containers.
Get them with `scripts/download-models.sh` on a machine with internet access.

| Component | Default | Where | Setting |
|---|---|---|---|
| Embeddings (dense + sparse) | BAAI/bge-m3 (1024-d) | `inference` service | `EMBEDDING_MODEL`, `EMBEDDING_MODEL_PATH`, `EMBEDDING_DEVICE` |
| Reranker | BAAI/bge-reranker-v2-m3 | `inference` service | `RERANKER_ENABLED`, `RERANKER_MODEL` |
| PDF layout + tables | Docling models | `worker` | `PARSER`, `DOCLING_ARTIFACTS_PATH` |
| OCR | PaddleOCR if its models exist, else Tesseract (ara+eng, in the image) | `worker` | `OCR_ENGINE`, `OCR_LANGUAGES`, `PADDLEOCR_MODEL_DIR` |
| LLM | Qwen3 8B on Ollama (CPU) — any OpenAI-compatible server works | `ollama` profile or external vLLM | `AI_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL` |

## How selection works

- **Parser:** `auto` uses Docling for DOCX (no models needed) and for PDF when its models are in
  `/models/docling`; otherwise the built-in pypdf parser. A Docling failure on one file falls back
  to the basic parser, so processing never stops because of the layout engine.
- **OCR:** runs only on pages without a usable text layer (and on images). `auto` prefers
  PaddleOCR when `/models/paddleocr/{det,rec}` exist and the image was built with
  `WITH_PADDLE=true`; otherwise Tesseract. With no engine, pages stay flagged "needs OCR" — no
  text is invented.
- **Embeddings:** the API and workers call the `inference` service (`EMBEDDING_PROVIDER=remote`),
  which loads BGE-M3 once. The service reports which model it runs; a mismatch with
  `EMBEDDING_MODEL` is refused rather than silently mixing vector spaces.

## Changing the embedding model

Vectors from different models can't be mixed. Set `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`,
a **new** `QDRANT_COLLECTION`, restart, then **Administration → Re-index all documents**.

## Resource guide (CPU only)

- Inference service with BGE-M3: ~3 GB RAM. Indexing speed on CPU is roughly tens of pages per
  minute depending on cores; it runs in the background queue `embedding_generation`.
- Tesseract OCR: ~0.3–1 s per page at 300 dpi on one core (see evaluation.md).
- Docling layout on CPU: a few seconds per PDF page.
- Measure on your hardware with `python -m evaluation.ocr_benchmark` and
  `python -m evaluation.retrieval_eval --provider local` inside the worker container.

## Language model (chat and summaries)

- Default `qwen3:8b` on Ollama, CPU. Qwen3 is a "thinking" model; PaperPilot asks for direct
  answers (`LLM_DISABLE_THINKING=true`) and strips any `<think>` block from the stream.
- Expect a few tokens per second on CPU: a cited answer of ~120 words takes roughly 30–60 s,
  and the first words appear after the prompt is processed (10–30 s for ~6k tokens of passages).
  `RAG_TOP_K` and `RAG_CONTEXT_TOKENS` trade answer quality against speed. A GPU (vLLM) cuts this
  to a few seconds: set `AI_PROVIDER=vllm`, `LLM_BASE_URL`, `LLM_MODEL` to the served name.
- Offline: on a connected machine run `docker compose --profile ai up -d ollama` and
  `docker compose exec ollama ollama pull qwen3:8b`, then copy the `paperpilot_ollama-data`
  volume (or the `/root/.ollama` folder) to the target. The offline bundle script includes it
  if present.
- Hosted APIs (`AI_PROVIDER=external`) are refused unless `ENABLE_EXTERNAL_AI=true`, and the
  admin page shows when external AI is enabled.
- Model names are configuration only. I could not check the newest model releases while
  building this; benchmark candidates with `python -m evaluation.rag_eval` before changing.
