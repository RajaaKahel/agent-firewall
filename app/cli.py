"""
CLI for managing agents.

Usage:
    agent-firewall create --name "Research Bot" --provider openai --key sk-... --model gpt-4o --budget 10
    agent-firewall list
    agent-firewall usage <agent-id>
    agent-firewall budget <agent-id> --amount 50 --period daily
    agent-firewall pause <agent-id>
    agent-firewall resume <agent-id>
    agent-firewall server
"""

import click
import json
import sys

from app.database import (
    init_db,
    create_agent,
    list_agents,
    get_agent_usage,
    list_agents as db_list_agents,
)
from app.proxy import app


def _ensure_db():
    init_db()


@click.group()
def cli():
    """Agent Firewall — Hard budget kill-switch for AI agents."""
    _ensure_db()


@cli.command()
@click.option("--name", "-n", required=True, help="Agent name (e.g., 'Research Bot')")
@click.option("--provider", "-p", required=True, type=click.Choice(["openai", "anthropic"]), help="LLM provider")
@click.option("--key", "-k", "provider_key", required=True, help="Provider API key (sk-...)")
@click.option("--model", "-m", required=True, help="Model name (e.g., 'gpt-4o')")
@click.option("--budget", "-b", default=0, type=float, help="Budget limit in USD (0 = unlimited)")
@click.option("--period", default="forever", type=click.Choice(["daily", "weekly", "monthly", "forever"]), help="Budget reset period")
@click.option("--json", "as_json", is_flag=True, help="Output as JSON")
def create(name, provider, provider_key, model, budget, period, as_json):
    """Create a new agent with a budget limit."""
    agent = create_agent(
        name=name,
        provider=provider,
        provider_api_key=provider_key,
        model=model,
        budget_total=budget,
        budget_period=period,
    )

    if as_json:
        click.echo(json.dumps(agent, indent=2))
    else:
        click.echo(f"✅ Agent created: {agent['name']}")
        click.echo(f"   ID:       {agent['id']}")
        click.echo(f"   API Key:  {agent['api_key']} ← Save this! It won't be shown again.")
        click.echo(f"   Provider: {agent['provider']}")
        click.echo(f"   Model:    {agent['model']}")
        click.echo(f"   Budget:   ${agent['budget_total']:.2f}/{agent['budget_period']}")
        click.echo()
        click.echo("   Point your agent at the proxy:")
        click.echo(f"   export OPENAI_BASE_URL='http://localhost:8080'")
        click.echo(f"   export OPENAI_API_KEY='{agent['api_key']}'")


@cli.command()
@click.option("--json", "as_json", is_flag=True, help="Output as JSON")
def agents(as_json):
    """List all agents."""
    ags = db_list_agents()
    if not ags:
        click.echo("No agents found. Create one with: agent-firewall create")
        return

    if as_json:
        click.echo(json.dumps(ags, indent=2))
    else:
        click.echo(f"{'Name':<20} {'Provider':<12} {'Model':<20} {'Spent':<12} {'Budget':<12} {'Status':<10}")
        click.echo("-" * 86)
        for a in ags:
            budget_str = f"${a['budget_total']:.2f}/{a['budget_period']}"
            spent_str = f"${a['budget_spent']:.4f}"
            click.echo(f"{a['name']:<20} {a['provider']:<12} {a['model']:<20} {spent_str:<12} {budget_str:<12} {a['status']:<10}")


@cli.command()
@click.argument("agent_id")
@click.option("--json", "as_json", is_flag=True, help="Output as JSON")
def usage(agent_id, as_json):
    """Show usage for an agent."""
    data = get_agent_usage(agent_id)
    if not data:
        click.echo(f"❌ Agent not found: {agent_id}")
        sys.exit(1)

    if as_json:
        click.echo(json.dumps(data, indent=2, default=str))
    else:
        a = data["agent"]
        click.echo(f"Agent: {a['name']}")
        click.echo(f"Provider: {a['provider']} | Model: {a['model']}")
        click.echo(f"Budget: ${a['budget_spent']:.4f} / ${a['budget_total']:.2f} ({a['budget_period']})")
        click.echo(f"Status: {a['status']}")
        click.echo(f"Total requests: {data['total_requests']}")
        click.echo()
        if data["recent_events"]:
            click.echo("Recent requests:")
            click.echo(f"  {'Time':<22} {'Model':<20} {'In':>8} {'Out':>8} {'Cost':>10}")
            click.echo("  " + "-" * 68)
            for e in data["recent_events"][:10]:
                click.echo(f"  {e['timestamp']:<22} {e['model']:<20} {e['prompt_tokens']:>8} {e['completion_tokens']:>8} ${e['cost_usd']:>9.6f}")


@cli.command()
@click.argument("agent_id")
@click.option("--amount", "-a", required=True, type=float, help="New budget amount in USD")
@click.option("--period", "-p", default=None, type=click.Choice(["daily", "weekly", "monthly", "forever"]), help="New budget period")
def budget(agent_id, amount, period):
    """Update an agent's budget."""
    import sqlite3
    import datetime
    from app.database import get_db, _compute_reset

    conn = get_db()
    agent = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
    if not agent:
        click.echo(f"❌ Agent not found: {agent_id}")
        conn.close()
        sys.exit(1)

    new_period = period or agent["budget_period"]
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    resets_at = _compute_reset(new_period, now)

    conn.execute(
        "UPDATE agents SET budget_total = ?, budget_period = ?, budget_resets_at = ?, updated_at = datetime('now') WHERE id = ?",
        (amount, new_period, resets_at, agent_id),
    )
    conn.commit()
    conn.close()

    click.echo(f"✅ Budget updated: ${amount:.2f}/{new_period} for agent {agent_id}")


@cli.command()
@click.argument("agent_id")
def pause(agent_id):
    """Pause an agent (block all requests)."""
    import sqlite3
    from app.database import get_db

    conn = get_db()
    result = conn.execute(
        "UPDATE agents SET status = 'paused', updated_at = datetime('now') WHERE id = ?",
        (agent_id,),
    )
    conn.commit()
    changed = result.rowcount
    conn.close()

    if changed:
        click.echo(f"✅ Agent paused: {agent_id}")
    else:
        click.echo(f"❌ Agent not found: {agent_id}")


@cli.command()
@click.argument("agent_id")
def resume(agent_id):
    """Resume a paused agent."""
    from app.database import get_db

    conn = get_db()
    result = conn.execute(
        "UPDATE agents SET status = 'active', updated_at = datetime('now') WHERE id = ?",
        (agent_id,),
    )
    conn.commit()
    changed = result.rowcount
    conn.close()

    if changed:
        click.echo(f"✅ Agent resumed: {agent_id}")
    else:
        click.echo(f"❌ Agent not found: {agent_id}")


@cli.command()
@click.option("--host", default="0.0.0.0", help="Host to bind to")
@click.option("--port", "-p", default=8080, type=int, help="Port to listen on")
def server(host, port):
    """Start the proxy server."""
    import uvicorn
    click.echo(f"🚀 Agent Firewall starting on http://{host}:{port}")
    click.echo(f"   Health check: http://localhost:{port}/")
    click.echo(f"   API docs:     http://localhost:{port}/docs")
    click.echo()
    uvicorn.run(app, host=host, port=port, log_level="info")

