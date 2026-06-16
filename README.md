# Agent Firewall

**Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://makeapullrequest.com)

> "Your AI agent hit an infinite loop and spent $800 on OpenAI overnight."

Agent Firewall stops that from happening. It sits between your agents and LLM providers, enforces per-agent budget limits, and **hard-cuts** when the limit is reached.

## ⚡ Quick Start

```bash
# 1. Run the proxy
docker run -p 8080:8080 agent-firewall

# 2. Create an agent with a $10/day budget
docker exec agent-firewall agent-firewall create \
  --name "Research Bot" \
  --provider openai \
  --key $OPENAI_API_KEY \
  --model gpt-4o \
  --budget 10 \
  --period daily

# 3. Point your agent at the proxy
export OPENAI_BASE_URL="http://localhost:8080"
export OPENAI_API_KEY="af-your-agent-key"

# 4. Done. Your agent now has a hard $10/day budget.
```

## 🔑 Why This Exists

| Problem | Agent Firewall solves it |
|---|---|
| OpenAI/Anthropic limits are **monthly only** | ✅ Daily, weekly, monthly, or forever periods |
| Limits are **per-project**, not per-agent | ✅ Independent budget per agent |
| No **cross-provider** budget management | ✅ Same limits across OpenAI + Anthropic |
| Provider limits check **asynchronously** | ✅ Hard block before the request leaves |
| Existing tools are bloated gateways | ✅ One feature, done perfectly |

## 🛡️ Trust & Security

This is the make/break for a proxy that handles your API keys. Here's our approach:

- **Open source (MIT)** — Every line of code is auditable
- **Self-hosted by default** — Your keys never leave your infrastructure
- **Encrypted at rest** — Provider keys are AES-256-GCM encrypted in SQLite
- **Never logged** — No request/response bodies, no keys in logs or errors
- **No telemetry** — We don't phone home
- **No account required** — Download, run, use

Read our full [Security documentation](SECURITY.md).

```
┌─────────────┐     ┌──────────────────┐     ┌──────────────┐
│  AI Agent   │────▶│  Agent Firewall   │────▶│  OpenAI/Anthropic
│  (any SDK)  │     │  (FastAPI proxy)  │     │  / Google API
└─────────────┘     └────────┬─────────┘     └──────────────┘
                             │
                    ┌────────▼─────────┐
                    │  Encrypted SQLite │
                    │  (spend tracking) │
                    └──────────────────┘
```

## 📖 API

The proxy implements the **OpenAI chat completions API**. Drop it in place of OpenAI:

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8080/v1",
    api_key="af-your-agent-key",  # Agent Firewall key
)

response = client.chat.completions.create(
    model="gpt-4o",
    messages=[{"role": "user", "content": "Hello"}],
)
```

When budget is exceeded, you get a `429`:
```json
{
  "error": {
    "message": "Budget exceeded for agent 'Research Bot'. Spent $10.0023 of $10.00 (daily limit).",
    "type": "insufficient_quota",
    "code": "budget_exceeded"
  }
}
```

### Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/v1/chat/completions` | OpenAI-compatible chat completions |
| `POST` | `/v1/completions` | Legacy completions |
| `GET` | `/v1/usage` | Current agent spend |
| `GET` | `/v1/models` | Model list (SDK compatibility) |
| `GET` | `/` | Health check |
| `GET` | `/docs` | Auto-generated API docs (Swagger) |

## 🔧 CLI Reference

```bash
# Create an agent
agent-firewall create --name "Code Review" --provider openai --key sk-... --model gpt-4o --budget 5 --period daily

# List all agents
agent-firewall agents

# View usage for an agent
agent-firewall usage <agent-id>

# Update budget
agent-firewall budget <agent-id> --amount 20 --period weekly

# Pause/resume
agent-firewall pause <agent-id>
agent-firewall resume <agent-id>

# Start the server
agent-firewall server --port 8080
```

## 🚀 Deployment

### Docker (recommended)
```bash
docker run -d \
  --name agent-firewall \
  -p 8080:8080 \
  -v af-data:/data \
  -e AGENT_FIREWALL_ENCRYPTION_KEY=your-32-byte-hex-key \
  agent-firewall:latest
```

### Docker Compose
```bash
cp .env.example .env  # Set your encryption key
docker compose up -d
```

### Local development
```bash
pip install -e .
agent-firewall server
```

## 🏗️ Architecture

- **Proxy**: FastAPI + httpx (async, non-blocking)
- **Database**: SQLite with WAL mode (zero ops, one file)
- **Encryption**: AES-256-GCM for provider API keys
- **Auth**: bcrypt-hashed agent API keys
- **Cost tracking**: Exact costs from provider `usage` responses (not estimates)

## 📊 Supported Providers

| Provider | Status |
|---|---|
| OpenAI | ✅ Supported |
| Anthropic | ✅ Supported |
| Google Gemini | 🔄 Phase 2 |

## 📋 Roadmap

- [x] Phase 1: Core proxy with budget enforcement
- [ ] Phase 2: Web dashboard, streaming support, webhook alerts
- [ ] Phase 3: Multi-user accounts, Stripe billing
- [ ] Phase 4: Public launch

## 📄 License

MIT — see [LICENSE](LICENSE).

## 🐛 Reporting Issues

Found a bug or security vulnerability? Open a GitHub issue. Security issues get priority response.

