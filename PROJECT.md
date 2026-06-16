# Agent Firewall — Project Status

**Last updated:** 2026-06-16
**Status:** ✅ Phase 1 Complete — Core proxy MVP built and tested

## What It Is

Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.
Sits between your agents and LLM providers (OpenAI, Anthropic), enforces per-agent budget limits.

## Architecture

| Component | Tech | Purpose |
|---|---|---|
| Proxy | FastAPI + httpx | Async HTTP proxy, OpenAI-compatible API |
| Database | SQLite + WAL | Spend tracking, agent config |
| Encryption | AES-256-GCM | Provider API keys encrypted at rest |
| Auth | bcrypt | Agent API keys hashed |
| CLI | Click | Agent management (create, list, usage, budget) |
| Container | Docker | One-command deploy |

## Phase 1 Deliverables ✅

- [x] FastAPI proxy that forwards OpenAI chat completions
- [x] API key authentication (bcrypt-hashed sub-keys per agent)
- [x] Per-agent budget tracking (daily/monthly/forever periods)
- [x] Hard kill-switch: return 429 when budget exceeded
- [x] SQLite database for tracking
- [x] Support OpenAI + Anthropic (with format conversion)
- [x] CLI for creating agents and setting budgets
- [x] Dockerfile + docker-compose.yml
- [x] README with setup instructions
- [x] SECURITY.md with trust documentation
- [x] MIT LICENSE
- [x] 17 integration tests passing (auth, budget, encryption, kill-switch)

## Test Results

```
17 passed in 65.95s

Auth (3): missing key → 401, invalid key → 401, valid key → upstream
Budget (4): within budget → 200, exceeded → 429, unlimited → never blocked, paused → blocked
Usage (2): spend recorded after request, /v1/usage endpoint works
Cost (3): OpenAI pricing, Anthropic pricing, unknown model fallback
Health (2): health check, models endpoint
Encryption (2): encrypt/decrypt roundtrip, provider key stored encrypted
Kill-Switch (1): budget exhaustion hard stops after 1 request
```

## File Structure

```
agent-firewall/
├── app/
│   ├── __init__.py
│   ├── proxy.py       # FastAPI proxy server (~350 lines)
│   ├── database.py    # SQLite layer + encryption (~250 lines)
│   ├── pricing.py     # Model pricing table + cost calculator (~90 lines)
│   └── cli.py         # Click CLI (~200 lines)
├── tests/
│   └── test_proxy.py  # 17 integration tests (~330 lines)
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── README.md
├── SECURITY.md
├── LICENSE
├── PLAN.md            # Full build plan with research
└── PROJECT.md         # This file
```

## Next: Phase 2

- Web dashboard (vanilla HTML + Chart.js)
- Streaming support (SSE passthrough)
- Webhook alerts (50%, 80%, 100% budget)
- Google Gemini provider support

## Next: Phase 3

- Multi-user accounts
- Stripe billing (Free/Pro/Team tiers)
- Email + Slack alerts
- PostgreSQL migration

## Commands

```bash
# Run tests
cd ~/Desktop/projects/agent-firewall && timeout 120 .venv/bin/pytest tests/ -v

# Start server
.venv/bin/python -m app.cli server --port 8080

# Create agent
.venv/bin/python -m app.cli create --name "Bot" --provider openai --key $SK --model gpt-4o --budget 10

# List agents
.venv/bin/python -m app.cli agents
```
