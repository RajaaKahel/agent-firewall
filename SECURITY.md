# Security

Agent Firewall is designed from the ground up to handle API keys safely. Here's exactly what we do with your data.

## What we do with your API keys

- **Stored encrypted at rest** — Provider API keys (OpenAI, Anthropic, etc.) are encrypted using AES-256-GCM with a master key derived from your `AGENT_FIREWALL_ENCRYPTION_KEY` environment variable.
- **Never logged** — API keys are never written to logs, error messages, or debug output.
- **Never transmitted** — We never send your keys to any third-party service.
- **Never stored in plaintext** — Keys are hashed (for agent auth keys) or encrypted (for provider keys) before hitting the database.

## What we do NOT do

- ❌ We never log request or response bodies from LLM providers
- ❌ We never sell or share any data
- ❌ We never phone home or send telemetry
- ❌ We never access your provider accounts outside of forwarding your requests

## Self-hosted mode (recommended)

When you self-host Agent Firewall, your API keys never leave your infrastructure. The proxy sits between your agents and the LLM providers entirely on your own server.

```bash
docker run -p 8080:8080 agent-firewall
```

That's it. Your keys stay in your SQLite database on your machine. Nobody else touches them.

## Managed mode (future)

When we offer a managed cloud option, we will:
- Store keys encrypted at rest with AES-256-GCM
- Use a customer-controlled encryption key (bring-your-own-key option)
- Never include keys in logs, error responses, or support tickets
- Publish regular security audit results

## Architecture transparency

Every line of code is open source under the MIT license. Audit it. Modify it. Run it yourself.

## Reporting vulnerabilities

If you discover a security vulnerability, email security@agentfirewall.dev (once domain is set up) or open a GitHub issue. We will respond within 48 hours.

## Data flow diagram

```
Your AI Agent → Agent Firewall Proxy → OpenAI/Anthropic API
                      │
              ┌───────▼────────┐
              │  Encrypted DB   │
              │  (SQLite)       │
              │                 │
              │  • Key hashes   │  ← Auth keys (bcrypt hashed)
              │  • Encrypted    │  ← Provider keys (AES-256-GCM)
              │    provider keys│
              │  • Spend logs   │  ← No request/response bodies
              └─────────────────┘
```

