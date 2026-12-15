FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copy packaging metadata and backend source
COPY pyproject.toml README.md ./
COPY backend ./backend

RUN pip install --upgrade pip \
    && pip install --no-cache-dir .

# Create non-root runtime user and writable data directory for SQLite
RUN useradd --create-home --shell /bin/bash aegis \
    && mkdir -p /data \
    && chown -R aegis:aegis /app /data

USER aegis

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

CMD ["uvicorn", "aegisgate.main:app", "--host", "0.0.0.0", "--port", "8000"]
