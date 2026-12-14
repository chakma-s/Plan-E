# ============================================================================
# Plan-E Standalone Full-Stack Image (FastAPI Backend + Web Portals) for Railway
# Build context: repository root (.)
# ============================================================================
FROM python:3.11.11-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ============================================================================
# Stage 2: Hardened Runtime
# ============================================================================
FROM python:3.11.11-slim AS runtime

WORKDIR /app

# libpq5 for asyncpg/psycopg runtime; curl for container HEALTHCHECK
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /usr/local /usr/local
ENV PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Copy backend -> /app and web_portal -> /web_portal so main.py
# BASE_DIR = Path(__file__).resolve().parent.parent.parent (=/app/app/main.py -> /)
# resolves PORTAL_DIR = /web_portal identically to docker-compose.yml.
COPY backend/ /app/
COPY web_portal/ /web_portal/

RUN chmod +x /app/docker-entrypoint.sh && useradd -m -u 1001 appuser && chown -R appuser:appuser /app /web_portal
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD ["sh", "-c", "curl -fsS http://127.0.0.1:${PORT:-8000}/health || exit 1"]

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --no-server-header"]
