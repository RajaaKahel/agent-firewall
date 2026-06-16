FROM python:3.11-slim

WORKDIR /app

# System deps for cryptography
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir .

COPY app/ ./app/

ENV AGENT_FIREWALL_DB=/data/agent_firewall.db
RUN mkdir -p /data

EXPOSE 8080

ENTRYPOINT ["uvicorn", "app.proxy:app", "--host", "0.0.0.0", "--port", "8080"]

