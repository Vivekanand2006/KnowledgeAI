FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed_cache \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Download the embedding model at build time so the first request is not slow.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/all-MiniLM-L6-v2')"

# Optional extras, switched on with build arguments:
#   docker build --build-arg INSTALL_OCR=true --build-arg PRELOAD_RERANKER=true ./backend
# Then set OCR_ENABLED=true and/or RERANKER_ENABLED=true when running the container.
ARG INSTALL_OCR=false
RUN if [ "$INSTALL_OCR" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
      && rm -rf /var/lib/apt/lists/*; \
    fi
ARG PRELOAD_RERANKER=false
RUN if [ "$PRELOAD_RERANKER" = "true" ]; then \
      python -c "from fastembed.rerank.cross_encoder import TextCrossEncoder; TextCrossEncoder('Xenova/ms-marco-MiniLM-L-6-v2')"; \
    fi

RUN useradd --create-home app \
    && mkdir -p /app/chroma_db /app/reports /opt/fastembed_cache \
    && chown -R app:app /app /opt/fastembed_cache
COPY --chown=app:app . .
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://localhost:%s/health' % os.getenv('PORT','8000'))"

# --proxy-headers lets rate limiting see the real client IP behind a reverse proxy. Uvicorn only trusts
# the forwarded headers from addresses listed in FORWARDED_ALLOW_IPS (default 127.0.0.1), so a directly
# exposed container cannot be tricked by a spoofed X-Forwarded-For header.
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT} --proxy-headers"]
