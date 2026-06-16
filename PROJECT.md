# Agent Firewall — Project Status

**Last updated:** 2026-06-16
**Status:** ✅ Phase 2 Complete — All items from the plan done

## What It Is

Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.
Sits between your agents and LLM providers (OpenAI, Anthropic, Google Gemini), enforces per-agent budget limits.

## Phase 1 ✅ — Core Proxy MVP

- [x] FastAPI proxy that forwards OpenAI chat completions
- [x] API key authentication (bcrypt-hashed sub-keys per agent)
- [x] Per-agent budget tracking (daily/monthly/forever periods)
- [x] Hard kill-switch: return 429 when budget exceeded
- [x] SQLite database for tracking
- [x] Support OpenAI + Anthropic (with format conversion)
- [x] CLI for creating agents and setting budgets
- [x] SSE streaming support
- [x] Docker + docker-compose
- [x] 17 integration tests passing

## Phase 2 ✅ — Management API + Dashboard + Alerts + Gemini

- [x] Management API: create/list/update/delete agents
- [x] API key rotation endpoint
- [x] Spend history endpoint per agent
- [x] Usage summary + daily spend breakdown
- [x] Web dashboard (vanilla HTML + Chart.js)
- [x] Webhook alerts (50%, 80%, 100% budget thresholds)
- [x] **Google Gemini provider support** (10 models, streaming, cost calculation)
- [x] 40 total tests (17 proxy + 17 management + 6 Gemini)

## Providers

| Provider | Models Supported | Streaming | Cost Tracking |
|----------|-----------------|-----------|---------------|
| OpenAI | gpt-4o, gpt-4o-mini, o1, o3-mini, embeddings... | ✅ SSE | ✅ Exact |
| Anthropic | Claude 3.5 Sonnet/Haiku, Claude 3 Opus... | ✅ SSE | ✅ Exact |
| Google Gemini | Gemini 2.5 Pro/Flash, Gemini 2.0, Gemini 1.5... | ✅ SSE | ✅ Exact |

## File Structure

```
agent-firewall/
├── app/
│   ├── __init__.py
│   ├── proxy.py       # FastAPI proxy + management API (all 3 providers)
│   ├── database.py    # SQLite + encryption + alerts + migration
│   ├── pricing.py     # Model pricing table (40+ models)
│   ├── cli.py         # Click CLI
│   └── static/
│       └── dashboard.html   # Web dashboard
├── tests/
│   ├── test_proxy.py       # 22 proxy tests (incl. Gemini)
│   └── test_management.py  # 17 management API tests
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── README.md
├── SECURITY.md
├── LICENSE
├── PLAN.md
└── PROJECT.md
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/v1/chat/completions` | OpenAI-compatible proxy (OpenAI/Anthropic/Gemini) |
| GET | `/v1/usage` | Agent usage (auth via Bearer token) |
| GET | `/v1/models` | Model list |
| POST | `/api/agents` | Create agent (provider: openai/anthropic/google) |
| GET | `/api/agents` | List all agents |
| GET | `/api/agents/{id}` | Get agent details |
| PATCH | `/api/agents/{id}` | Update agent (status, budget) |
| DELETE | `/api/agents/{id}` | Delete agent |
| POST | `/api/agents/{id}/rotate-key` | Rotate agent API key |
| GET | `/api/agents/{id}/usage` | Agent usage stats |
| GET | `/api/agents/{id}/spend` | Spend history |
| GET | `/api/usage/summary` | Overall usage summary |
| GET | `/api/usage/daily` | Daily spend breakdown |
| POST | `/api/agents/{id}/alerts` | Create budget alert |
| GET | `/dashboard` | Web dashboard |
| GET | `/` | Health check |

## Commands

```bash
cd ~/Desktop/projects/agent-firewall

# Run all tests
.venv/bin/pytest tests/ -q

# Start server
.venv/bin/python -m app.cli server --port 8080

# Create Gemini agent via API
curl -X POST http://localhost:8080/api/agents -H 'Content-Type: application/json' \
  -d '{"name":"Gemini Bot","provider":"google","provider_api_key":"AIza-xxx","model":"gemini-2.5-pro","budget_total":10,"budget_period":"monthly"}'

# View dashboard
open http://localhost:8080/dashboard
```

## Next: Phase 3

- Stripe billing (Free/Pro/Team tiers)
- User accounts (email/password + GitHub OAuth)
- Email + Slack alert channels
- PostgreSQL migration
- Multi-tenant support

