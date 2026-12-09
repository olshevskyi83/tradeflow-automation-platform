# syntax=docker/dockerfile:1
FROM python:3.13-slim AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /build
COPY pyproject.toml ./
COPY backend ./backend
COPY alembic.ini ./
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        tesseract-ocr-osd \
        tesseract-ocr-chi-sim \
        curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 tradeflow \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin tradeflow \
    && mkdir -p /var/lib/tradeflow/documents /var/lib/tradeflow/integrations /var/lib/tradeflow/backups \
    && chown -R 10001:10001 /var/lib/tradeflow
WORKDIR /app
COPY --from=builder /wheels /wheels
COPY pyproject.toml alembic.ini ./
COPY backend ./backend
RUN pip install --no-cache-dir --no-index --find-links=/wheels tradeflow-automation-platform \
    && rm -rf /wheels
USER 10001:10001
EXPOSE 3021
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:3021/health/ready || exit 1
STOPSIGNAL SIGTERM
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "3021", "--timeout-graceful-shutdown", "20"]

