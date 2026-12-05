# Production image for the FastAPI backend.
#
# Build context is the repository root because requirements.txt installs the
# backend package in editable mode (`-e ./backend`).
#
#   docker build -t agentic-rag .
#   docker run --env-file .env -p 8000:8000 agentic-rag

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Tesseract handles scanned PDFs (no text layer). Kept in the image so OCR works
# in production without an API key; the trained data for English is ~4 MB.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first: this layer is cached until requirements change.
COPY requirements.txt ./
COPY backend ./backend
RUN pip install --no-cache-dir -r requirements.txt

# The model-preference cache lives here; make it writable by the app user.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/backend/data \
    && chown -R appuser:appuser /app/backend

USER appuser
WORKDIR /app/backend

EXPOSE 8000

# Render terminates TLS and forwards the client address.
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
