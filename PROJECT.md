# Agent Firewall — Project Status

**Last updated:** 2026-06-17
**Status:** ✅ Phase 3 Complete — Multi-tenant, Stripe, email/Slack alerts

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

## Phase 3 ✅ — Multi-Tenant, Billing, Alert Channels

- [x] **Dockerfile + docker-compose.yml** (proper multi-stage build)
- [x] **User accounts** (email/password, bcrypt hashing, JWT auth)
- [x] **Management API scoped to authenticated user** (owner_id on agents)
- [x] **Multi-tenant isolation** (users can only see/manipulate their own agents)
- [x] **Plan enforcement** (Free: 3 agents/$10 cap, Pro: 20 agents, Team: unlimited)
- [x] **Stripe integration** (checkout sessions, webhook handler, subscription lifecycle)
- [x] **Email alerts** via Resend API
- [x] **Slack alerts** via Incoming Webhooks
- [x] **55 total tests passing** (22 proxy + 20 management + 13 auth)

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
│   ├── proxy.py       # FastAPI proxy + management API + auth + Stripe
│   ├── database.py    # SQLite + encryption + JWT + user CRUD + migration
│   ├── pricing.py     # Model pricing table (40+ models)
│   ├── alerts.py      # Alert delivery: webhook, email (Resend), Slack
│   ├── cli.py         # Click CLI
│   └── static/
│       └── dashboard.html   # Web dashboard
├── tests/
│   ├── test_proxy.py       # 22 proxy tests (incl. Gemini)
│   ├── test_management.py  # 20 management + multi-tenant tests
│   └── test_auth.py        # 13 auth tests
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
| **Auth** |
| POST | `/auth/register` | Register new account |
| POST | `/auth/login` | Login, get JWT token |
| GET | `/auth/me` | Get current user info |
| **Proxy** |
| POST | `/v1/chat/completions` | OpenAI-compatible proxy (OpenAI/Anthropic/Gemini) |
| GET | `/v1/usage` | Agent usage (auth via Bearer token) |
| GET | `/v1/models` | Model list |
| **Management** (JWT auth required) |
| POST | `/api/agents` | Create agent (provider: openai/anthropic/google) |
| GET | `/api/agents` | List your agents |
| GET | `/api/agents/{id}` | Get agent details |
| PATCH | `/api/agents/{id}` | Update agent (status, budget) |
| DELETE | `/api/agents/{id}` | Delete agent |
| POST | `/api/agents/{id}/rotate-key` | Rotate agent API key |
| GET | `/api/agents/{id}/usage` | Agent usage stats |
| GET | `/api/agents/{id}/spend` | Spend history |
| GET | `/api/usage/summary` | Overall usage summary |
| GET | `/api/usage/daily` | Daily spend breakdown |
| POST | `/api/agents/{id}/alerts` | Create budget alert |
| **Stripe** |
| POST | `/api/checkout` | Create Stripe checkout session |
| POST | `/api/stripe/webhook` | Stripe webhook handler |
| **Dashboard** |
| GET | `/dashboard` | Web dashboard |
| GET | `/` | Health check |

## Pricing Tiers

| Plan | Price | Max Agents | Budget/Agent | Alert Channels |
|------|-------|-----------|-------------|----------------|
| Free | $0 | 3 | $10/month | Email (100%) |
| Pro | $49/mo | 20 | Unlimited | Email + Webhook |
| Team | $199/mo | Unlimited | Unlimited | Email + Webhook + Slack |

## Commands

```bash
cd ~/Desktop/projects/agent-firewall

# Run all tests
.venv/bin/pytest tests/ -q

# Start server
.venv/bin/python -m app.cli server --port 8080

# Docker
docker compose up -d

# View dashboard
open http://localhost:8080/dashboard
```

## Next: Phase 4

- [ ] GitHub OAuth login
- [ ] PostgreSQL migration (for production scale)
- [ ] SSL/TLS + domain support
- [ ] Rate limiting per user
- [ ] Team member management
