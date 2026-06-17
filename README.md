# Agent Firewall

**Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Tests: 55 passing](https://img.shields.io/badge/tests-55%20passing-brightgreen.svg)](tests/)

> "Your AI agent hit an infinite loop and spent $800 on OpenAI overnight."

Agent Firewall stops that from happening. It sits between your agents and LLM providers, enforces per-agent budget limits, and **hard-cuts** when the limit is reached.

## ⚡ Quick Start

```bash
# 1. Run the proxy
docker compose up -d

# 2. Register an account
curl -X POST http://localhost:8080/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"your-password"}'

# 3. Create an agent with a $10/day budget
curl -X POST http://localhost:8080/api/agents \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer YOUR_JWT_TOKEN" \
  -d '{"name":"Research Bot","provider":"openai","provider_api_key":"$OPENAI_API_KEY","model":"gpt-4o","budget_total":10,"budget_period":"daily"}'

# 4. Point your agent at the proxy
export OPENAI_BASE_URL="http://localhost:8080"
export OPENAI_API_KEY="af-your-agent-key"

# 5. Done. Your agent now has a hard $10/day budget.
```

## 🔑 Why This Exists

| Problem | Agent Firewall solves it |
|---|---|
| OpenAI/Anthropic limits are **monthly only** | ✅ Daily, weekly, monthly, or forever periods |
| Limits are **per-project**, not per-agent | ✅ Independent budget per agent |
| No **cross-provider** budget management | ✅ Same limits across OpenAI + Anthropic + Gemini |
| Provider limits check **asynchronously** | ✅ Hard block before the request leaves |
| Existing tools are bloated gateways | ✅ One feature, done perfectly |

## 🛡️ Trust & Security

This is the make/break for a proxy that handles your API keys. Here's our approach:

- **Open source (MIT)** — Every line of code is auditable
- **Self-hosted by default** — Your keys never leave your infrastructure
- **Encrypted at rest** — Provider keys are AES-256-GCM encrypted in SQLite
- **Never logged** — No request/response bodies, no keys in logs or errors
- **No telemetry** — We don't phone home
- **Multi-tenant isolation** — Users can only access their own agents

Read our full [Security documentation](SECURITY.md).

```
┌─────────────┐     ┌──────────────────┐     ┌──────────────┐
│  AI Agent   │────▶│  Agent Firewall   │────▶│  OpenAI/Anthropic
│  (any SDK)  │     │  (FastAPI proxy)  │     │  / Gemini API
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

### Key Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/auth/register` | Register account |
| `POST` | `/auth/login` | Login, get JWT |
| `POST` | `/v1/chat/completions` | OpenAI-compatible proxy |
| `GET` | `/v1/usage` | Agent spend |
| `POST` | `/api/agents` | Create agent (JWT required) |
| `GET` | `/api/agents` | List your agents (JWT required) |
| `POST` | `/api/checkout` | Create Stripe checkout (JWT required) |
| `GET` | `/dashboard` | Web dashboard |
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

### Docker Compose (recommended)
```bash
cp .env.example .env  # Set your encryption key + JWT secret
docker compose up -d
```

### Docker (bare)
```bash
docker run -d \
  --name agent-firewall \
  -p 8080:8080 \
  -v af-data:/data \
  -e AGENT_FIREWALL_ENCRYPTION_KEY=your-32-byte-hex-key \
  -e AGENT_FIREWALL_JWT_SECRET=your-jwt-secret \
  agent-firewall:latest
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
- **Auth**: bcrypt for user passwords + agent keys, JWT for management API
- **Billing**: Stripe subscriptions (Free/Pro/Team)
- **Alerts**: Webhook, Email (Resend), Slack
- **Cost tracking**: Exact costs from provider `usage` responses

## 📊 Supported Providers

| Provider | Status |
|---|---|
| OpenAI | ✅ Supported |
| Anthropic | ✅ Supported |
| Google Gemini | ✅ Supported |

## 💰 Pricing

| Plan | Price | Max Agents | Budget/Agent | Alert Channels |
|---|---|---|---|---|
| **Free** | $0 | 3 | $10/month | Email (100%) |
| **Pro** | $49/mo | 20 | Unlimited | Email + Webhook |
| **Team** | $199/mo | Unlimited | Unlimited | Email + Webhook + Slack |

Self-hosting is always free with no limits.

## 📋 Roadmap

- [x] Phase 1: Core proxy with budget enforcement
- [x] Phase 2: Web dashboard, streaming, webhook alerts, Gemini
- [x] Phase 3: Multi-user accounts, Stripe billing, email/Slack alerts
- [ ] Phase 4: GitHub OAuth, PostgreSQL migration, public launch

## 📄 License

MIT — see [LICENSE](LICENSE).

## 🐛 Reporting Issues

Found a bug or security vulnerability? Open a GitHub issue. Security issues get priority response.
