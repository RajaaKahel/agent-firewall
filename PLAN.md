# Agent Firewall — Build Plan

**Working name:** Agent Firewall (change before launch)
**Core value prop:** Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.
**Tagline:** "The circuit breaker for your AI agents."

---

## Competitive Landscape (researched Jun 15, 2026)

### What exists

| Player | Model | Open Source | Budget Limits | Trust Approach | Weakness vs Us |
|---|---|---|---|---|---|
| LiteLLM | Self-hosted proxy | ✅ MIT | Per-key budgets | You host it | Feature bloat. 100+ providers, 50 features. Budget is buried |n|---|---|---|
| Helicone | Managed + self-host | ✅ Apache 2.0 | Observability + limits | Self-host option | Observability-first. Heavy stack (Next.js + Postgres + Redis) |
| SatGate | Managed cloud | Partial | Per-token budgets + MCP | "Non-custodial" | Enterprise overkill. Opaque pricing |
| EUrouter | Managed gateway | ❌ | Per-key spend caps | They hold keys | GDPR angle, not budget-first. No self-host |
| AgentGuard | npm library | ✅ MIT | Library monkey-patch | Runs locally | Only protects code you wrote. Can't protect third-party agents |
| OpenAI native | Platform | N/A | Project monthly hard limit | N/A | Monthly only. No per-agent, no sub-daily, no cross-provider |
| Anthropic native | Platform | N/A | Similar to OpenAI | N/A | Same limitations |

### The gap nobody fills

1. **Per-agent limits** — OpenAI/Anthropic limits are per-project (monthly). If you run 5 agents, you can't limit each independently.
2. **Sub-monthly granularity** — No native daily/hourly/per-session limits from providers.
3. **Cross-provider** — Same budget policy across OpenAI + Anthropic + Google.
4. **Hard kill-switch speed** — Provider limits check asynchronously. A proxy can block mid-request.
5. **Multi-tenant sub-keys** — Give team members scoped API keys with their own budgets.
6. **Simple** — All existing tools are either bloated (LiteLLM) or enterprise (SatGate). None are "one feature done perfectly."

---

## Trust Architecture (CRITICAL — this is the make/break)

The proxy model requires users to trust us with their API keys. Here's how established players solve it and how we do it better:

### Strategy: Open-source first, self-hostable, transparent architecture

**1. Open source from Day 1 (MIT License)**
- Every line of proxy code on GitHub before launch
- Users can audit exactly what happens with their keys
- No "open core" bullshit — the full proxy is free

**2. Self-hosted by default**
- Docker one-liner to run locally
- User's API keys never leave their infrastructure in self-hosted mode
- This is our primary trust signal — "Run it yourself, we're not touching your keys"

**3. Managed cloud option (Phase 2) with non-custodial architecture**
- When we offer managed hosting, use this pattern:
  - User stores their real API key in their own environment
  - They create a "sub-key" on our platform that forwards to their real key
  - We never see their real OpenAI/Anthropic key — only our generated sub-key
  - Architecture: `User's Agent → Our Proxy (with sub-key) → User's real key (in their env) → Provider`
  - Actually, simpler: We store the key encrypted at rest (AES-256-GCM) and never log it. Standard practice.

**4. Security documentation from Day 1**
- `/SECURITY.md` on GitHub
- Architecture diagram showing data flow
- Clear statement: "We never log request/response bodies. We never sell data."
- Key storage: encrypted at rest, never in logs, never in error messages

**5. No account required for self-hosted mode**
- Download, run, use. Zero signup friction.
- Cloud dashboard is optional for advanced features.

**6. SOC 2 / security audit (Phase 3 — post-revenue)**
- Not day 1. Signal seriousness after proving demand.

### Trust messaging (what we say)

> "Open source. Self-hostable. Your API keys never touch our servers unless you choose the managed option. When they do, they're encrypted at rest and never logged."

---

## Product Architecture

### Core Proxy (Week 1)

```
┌─────────────┐     ┌──────────────────┐     ┌──────────────┐
│  AI Agent   │────▶│  Agent Firewall   │────▶│  OpenAI/Anthropic
│  (any SDK)  │     │  (FastAPI proxy)  │     │  / Google API  │
└─────────────┘     └────────┬─────────┘     └──────────────┘
                             │
                    ┌────────▼─────────┐
                    │   SQLite/Postgres│
                    │  (spend tracking)│
                    └──────────────────┘
                             │
                    ┌────────▼─────────┐
                    │   Simple HTML     │
                    │   Dashboard       │
                    └──────────────────┘
```

**Stack:**
- **Proxy:** Python/FastAPI + httpx (async, non-blocking)
- **Database:** SQLite for MVP (zero infra cost). Migrate to Postgres when needed.
- **Dashboard:** Single HTML file with vanilla JS + Chart.js. No framework.
- **Container:** Docker (one `docker run` command)

**Why this stack:**
- FastAPI is battle-tested for async HTTP proxies
- SQLite = zero ops. No Postgres to manage for the MVP.
- Single HTML dashboard = no frontend build step, no npm, no React hell
- Docker = one command deploy

### API Design (OpenAI-compatible)

The proxy implements the OpenAI chat completions API surface. Any OpenAI SDK works with zero code changes — just change the `base_url`.

```
# User points their agent at our proxy instead of OpenAI:
export OPENAI_BASE_URL="http://localhost:8080"
export OPENAI_API_KEY="af-your-subscription-key"

# That's it. Existing code works unchanged.
```

**Endpoints (MVP):**
- `POST /v1/chat/completions` — proxy to OpenAI/Anthropic/Google
- `POST /v1/completions` — legacy completion endpoint
- `GET /v1/usage` — current spend for this key
- `GET /v1/agents` — list agents and their budgets
- `GET /dashboard` — web dashboard

**Request flow:**
1. Agent sends request to proxy with subscription key
2. Proxy looks up key → finds agent config (budget, provider, model)
3. Proxy checks: has this agent exceeded its budget?
4. If YES → return `429 Budget Exceeded` immediately (no upstream call)
5. If NO → forward to provider, stream response back
6. On response → track token usage, calculate cost, update database
7. If this request pushed over the limit → flag for next request

### Data Model

```python
# Agents (formerly "keys" — each agent gets its own budget)
class Agent:
    id: uuid
    name: str           # "Research Bot", "Code Review Agent"
    owner_id: uuid      # which user created this
    api_key_hash: str   # hash of the agent's API key (what they use to auth with us)
    provider: str       # "openai", "anthropic", "google"
    provider_api_key: str  # encrypted — the real key for the upstream provider
    model: str          # "gpt-4o", "claude-sonnet-4", "gemini-2.0-pro"
    budget_total: float    # dollars
    budget_spent: float    # dollars
    budget_period: str     # "daily", "weekly", "monthly", "forever"
    budget_resets_at: datetime
    status: str        # "active", "paused", "exceeded"
    created_at: datetime
    updated_at: datetime

# Users (owners of agents)
class User:
    id: uuid
    email: str
    password_hash: str    # or OAuth only
    api_key: str          # their subscription key to manage agents
    plan: str             # "free", "pro", "team"
    created_at: datetime

# Spend log (for dashboard + alerts)
class SpendEvent:
    id: uuid
    agent_id: uuid
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    timestamp: datetime
    provider: str

# Alerts (email/webhook notifications)
class Alert:
    id: uuid
    agent_id: uuid
    type: str           # "budget_50_percent", "budget_80_percent", "budget_exceeded"
    channel: str        # "email", "webhook", "slack"
    channel_config: str # JSON: email address, webhook URL, etc.
    sent_at: datetime
```

### Token Cost Calculation

**MVP approach:** Use the `usage` field from provider responses to calculate exact cost.

```
OpenAI: (prompt_tokens * input_price + completion_tokens * output_price) / 1000
Anthropic: Same pattern
Google: Same pattern
```

Maintain a pricing table (JSON config) that's easily updated when providers change prices. Version-date it.

**Why not estimate from input?** Actual costs are known from the response. Estimate-only approaches (like AgentGuard) are inaccurate and erode trust when the numbers don't match the bill.

---

## Build Phases

### Phase 1: Core Proxy MVP (Week 1) — $0 cost, proves the concept

**Deliverable:** A Docker container that runs a proxy with per-agent budget limits.

**Scope:**
- [ ] FastAPI proxy that forwards OpenAI chat completions
- [ ] API key authentication (generate sub-keys per agent)
- [ ] Per-agent budget tracking (daily/monthly/forever periods)
- [ ] Hard kill-switch: return 429 when budget exceeded
- [ ] SQLite database for tracking
- [ ] Support OpenAI + Anthropic
- [ ] CLI for creating agents and setting budgets
- [ ] Dockerfile + docker-compose.yml
- [ ] README with setup instructions
- [ ] GitHub repo (public)

**Out of scope:**
- Dashboard (CLI only for MVP)
- User accounts
- Email alerts
- Google/other providers
- Streaming (handle after MVP)

**Success criteria:**
- `docker run` → proxy running on localhost:8080
- Point OpenAI SDK at it → works
- Hit budget → get 429 error
- Check CLI → see spend tracked

**Code size target:** ~500 lines of Python (proxy + models + CLI)

### Phase 2: Dashboard + Alerts (Week 2) — makes it usable

**Deliverable:** Web dashboard where users can see spend, set limits, configure alerts.

**Scope:**
- [ ] Single-page HTML dashboard (vanilla JS + Chart.js)
- [ ] View all agents, their budgets, and current spend
- [ ] Create/edit/delete agents via UI
- [ ] Set budget periods (daily/weekly/monthly)
- [ ] Configure webhook alerts (50%, 80%, 100%)
- [ ] Streaming support (SSE passthrough)
- [ ] Google Gemini support
- [ ] API key rotation

**Success criteria:**
- Open `localhost:8080/dashboard` → see spend chart
- Create agent, set $5/day limit → agent respects it
- Webhook fires at 80% budget

### Phase 3: Multi-user + Stripe (Week 3) — makes it a product

**Deliverable:** Multi-tenant SaaS with Stripe billing.

**Scope:**
- [ ] User accounts (email/password + optional GitHub OAuth)
- [ ] Stripe integration (Free/Pro/Team tiers)
- [ ] Per-user agent limits based on plan
- [ ] Email alerts (Resend or SendGrid)
- [ ] Slack webhook alerts
- [ ] API for programmatic management
- [ ] PostgreSQL migration (from SQLite)
- [ ] SSL/TLS support (Let's Encrypt)
- [ ] Domain setup

**Success criteria:**
- User signs up → gets dashboard
- User creates agent → gets API key
- Agent respects budget
- Stripe charges work

### Phase 4: Launch (Week 4)

**Deliverable:** Public launch with real users.

**Scope:**
- [ ] Hacker News "Show HN" post
- [ ] Reddit: r/artificial, r/LocalLLaMA, r/SideProject
- [ ] Product Hunt launch
- [ ] Landing page (simple, one section, clear value prop)
- [ ] Security documentation
- [ ] Star on GitHub target: 100+

---

## Revenue Model

### Pricing (adjusted from initial plan)

| Tier | Price | Agents | Limits | Alerts | Dashboard |
|---|---|---|---|---|---|
| **Free** | $0 | 3 agents | $10/mo per agent | Email at 100% | Basic |
| **Pro** | $9/mo | 20 agents | Custom limits | Email + webhook | Full + charts |
| **Team** | $29/mo | Unlimited | Custom + shared | Email + webhook + Slack | Full + API |
| **Self-hosted** | Free (open source) | Unlimited | Unlimited | Self-managed | CLI + basic web |

**Why these prices:**
- $9/mo Pro is below LiteLLM Cloud ($49/mo) and SatGate Pro. We're the budget option.
- $29/mo Team is competitive and positions us below enterprise tools.
- Free tier has 3 agents — enough to be useful, not enough to be an enterprise replacement.
- Self-hosted is fully free — this is our trust engine, not a revenue stream.

**To hit $1,000/mo:** 112 Pro users or 35 Team users.
**To hit $5,000/mo:** 2 Pro + 1 Team ratio → ~50 paying customers.

---

## Risk Assessment

| Risk | Severity | Mitigation |
|---|---|---|
| Users won't trust us with API keys | HIGH | Open source + self-hosted first. Managed is Phase 2. |
| LiteLLM adds focused budget UI | MEDIUM | We're faster, simpler, more focused. They're 50K stars but bloated. |
| OpenAI improves native limits | MEDIUM | Their limits are monthly-only, per-project. We're per-agent, sub-daily, cross-provider. |
| Nobody needs this | MEDIUM | Real pain exists: 62M tokens wasted, $72K retry storms. People are searching for solutions. |
| Technical: streaming edge cases | LOW | FastAPI handles SSE well. Test thoroughly. |
| Technical: cost calculation drift | LOW | Use provider response usage data. Update pricing table when providers change. |
| Legal: liability if proxy fails to cut off | LOW | ToS: "Best-effort enforcement. Not financial advice." Standard disclaimers. |

---

## Technical Decisions (with rationale)

### Why FastAPI, not LiteLLM fork?
- LiteLLM is 40K+ lines of code. Forking it is a maintenance nightmare.
- We only need OpenAI chat completions + budget tracking. That's 500 lines.
- Owning the codebase means we control the roadmap, security model, and trust story.

### Why SQLite first, not Postgres?
- Zero infrastructure. One file. No Docker container for the database.
- SQLite handles concurrent reads fine. Write contention is low (one write per request).
- Migrate to Postgres in Phase 3 when multi-tenant requires it.

### Why single HTML dashboard, not React?
- No build step. No npm. No dependency hell.
- Chart.js CDN + vanilla JS = everything we need.
- Can be served directly by FastAPI as a static file.
- When we need more complexity (Phase 3), migrate to a framework then.

### Why not use LiteLLM under the hood?
- It's tempting but wrong. LiteLLM pulls in 100+ provider integrations we don't need.
- Supply chain risk: we'd inherit every vulnerability in their dependency tree.
- Trust story: "We wrote every line" beats "We wrap LiteLLM."

### Key storage in managed mode
- Encrypt at rest with AES-256-GCM using a master key from environment variable
- Never log keys. Never include keys in error responses.
- Key rotation supported: update the stored key without changing the sub-key.

---

## Naming (TBD)

Options to research:
- **Agent Firewall** — clear, descriptive
- **BudgetGuard** — generic
- **CircuitBreaker** — technical metaphor
- **SpendStop** — simple
- **AgentCircuit** — compound

Research trademark availability before committing.

---

## Success Metrics

**Week 1:** Proxy works. Docker runs. Budget enforcement verified with test scripts.
**Week 2:** Dashboard usable. 3 providers supported. Streaming works.
**Week 3:** Stripe integration. Multi-user. Deployed to domain.
**Week 4:** 100 GitHub stars. 10 paying users. HN post gets 100+ points.

**Month 2:** 50 paying users. First referral from satisfied customer.
**Month 3:** $500 MRR. SOC 2 started. Second provider (Google) added.

---

## What This Is NOT

- ❌ Not an AI gateway (we don't do load balancing, fallbacks, caching, model routing)
- ❌ Not an observability platform (we don't do prompt logging, LLM evals, tracing)
- ❌ Not a cost optimization tool (we don't suggest cheaper models)
- ❌ Not a security scanner (we don't scan prompts for injection)

**One job: Stop agents from burning money. Everything else is noise.**

---

## Next Step

Build Phase 1: Core Proxy MVP.
- Repo: `~/Desktop/projects/agent-firewall/`
- Target: Working Docker container in 5 days
- First commit: MIT license, README, proxy skeleton
