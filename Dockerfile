# syntax=docker/dockerfile:1
FROM python:3.12-slim AS builder
WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runner
WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src
COPY --from=builder /app/pyproject.toml /app/README.md /app/

RUN DEBIAN_FRONTEND=noninteractive apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libatomic1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* /root/.cache \
    && useradd -r -u 1001 -m appuser \
    && chown -R appuser:appuser /app

USER appuser

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    HCMUT_CLOUD_MODE=1 \
    HCMUT_MAX_CONCURRENT_SCANS=4 \
    HCMUT_MAX_SCAN_QUEUE=32 \
    HCMUT_MAX_CONCURRENT_SOLVES=2 \
    HCMUT_DKMH_HTTP_WORKERS=4 \
    HCMUT_DKMH_CACHE_TTL_SECONDS=90 \
    HCMUT_MAX_SESSIONS=80 \
    HCMUT_TRUST_PROXY_HEADERS=1 \
    PORT=7860

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"7860\")}/health', timeout=3)" || exit 1

CMD ["hcmut-plan", "web", "--host", "0.0.0.0", "--no-browser", "--cloud"]
