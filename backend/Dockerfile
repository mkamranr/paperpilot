# syntax=docker/dockerfile:1
# Two images from one Dockerfile:
#   --target api  light image: API, migrations, scheduler
#   --target ml   adds Docling, FlagEmbedding (BGE-M3), torch CPU, Tesseract (ara+eng):
#                 workers and the inference service. Model weights are NOT baked in; they are
#                 mounted from ./models (see scripts/download-models.sh).
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1
WORKDIR /app
# Report rendering (WeasyPrint: Pango/HarfBuzz shape Arabic correctly) + fonts with Arabic glyphs.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system app && useradd --system --gid app --home /app app \
    && mkdir -p /data/documents /models && chown app:app /data/documents  # new volumes inherit

FROM base AS api-deps
COPY pyproject.toml ./
RUN mkdir app && touch app/__init__.py && pip install . && rm -rf app

FROM base AS ml-deps
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
ARG WITH_PADDLE=false
RUN pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu \
    && mkdir app && touch app/__init__.py \
    && if [ "$WITH_PADDLE" = "true" ]; then pip install ".[ml,paddle]"; else pip install ".[ml]"; fi \
    && rm -rf app

FROM base AS api
COPY --from=api-deps /usr/local /usr/local
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app app ./app
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live',timeout=2).status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

FROM ml-deps AS ml
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app app ./app
COPY --chown=app:app evaluation ./evaluation
USER app
CMD ["celery", "-A", "app.workers.celery_app", "worker", "--loglevel=INFO"]
