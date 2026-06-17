# ──────────────────────────────────────────────
# Agent Firewall — Dockerfile
# Multi-stage build for minimal image size
# ──────────────────────────────────────────────

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# ── Stage 1: Install dependencies ─────────────
COPY pyproject.toml ./
RUN pip install --no-deps -e . 2>&1 | tail -5 \
    || pip install fastapi httpx uvicorn[standard] bcrypt cryptography click python-dotenv stripe resend PyJWT

# ── Stage 2: Copy application code ────────────
COPY app/ ./app/

# Data volume for SQLite
VOLUME ["/data"]
ENV AGENT_FIREWALL_DB=/data/agent_firewall.db

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/')" || exit 1

# Run with uvicorn
CMD ["uvicorn", "app.proxy:app", "--host", "0.0.0.0", "--port", "8080", "--log-level", "info"]

