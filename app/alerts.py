"""Alert delivery channels: webhook, email (Resend), Slack."""

import os
import json
from typing import Optional

import httpx


# ─── Webhook ────────────────────────────────────────────────────────────────


async def send_webhook(url: str, payload: dict) -> bool:
    """Send a POST webhook to a URL."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            return resp.status_code < 400
    except Exception:
        return False


# ─── Email (Resend) ─────────────────────────────────────────────────────────


def _get_resend_api_key() -> Optional[str]:
    return os.environ.get("RESEND_API_KEY")


def _get_from_email() -> str:
    return os.environ.get("ALERT_FROM_EMAIL", "alerts@agent-firewall.io")


async def send_email(to: str, subject: str, body_html: str) -> bool:
    """Send an email via Resend API."""
    api_key = _get_resend_api_key()
    if not api_key:
        # Fallback: log and skip
        print(f"WARNING: RESEND_API_KEY not set. Email alert skipped: {subject}")
        return False

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": "Agent Firewall <" + _get_from_email() + ">",
                    "to": [to],
                    "subject": subject,
                    "html": body_html,
                },
            )
            return resp.status_code < 400
    except Exception:
        return False


# ─── Slack ──────────────────────────────────────────────────────────────────


async def send_slack(webhook_url: str, text: str) -> bool:
    """Send a message to a Slack incoming webhook."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                webhook_url,
                json={"text": text},
            )
            return resp.status_code < 400
    except Exception:
        return False


# ─── Unified Alert Dispatcher ──────────────────────────────────────────────


def _build_alert_payload(agent: dict, alert: dict) -> dict:
    """Build a standardized alert payload."""
    pct = 0
    if agent["budget_total"] > 0:
        pct = round((agent["budget_spent"] / agent["budget_total"]) * 100, 1)

    return {
        "agent_id": agent["id"],
        "agent_name": agent["name"],
        "alert_type": f"budget_{alert['threshold_pct']}pct",
        "budget_spent": round(agent["budget_spent"], 4),
        "budget_total": agent["budget_total"],
        "percentage": pct,
        "channel": alert["channel"],
    }


async def dispatch_alert(agent: dict, alert: dict) -> bool:
    """Dispatch an alert through its configured channel."""
    payload = _build_alert_payload(agent, alert)
    channel = alert.get("channel", "webhook")
    config = {}
    try:
        config = json.loads(alert.get("channel_config", "{}"))
    except (json.JSONDecodeError, TypeError):
        pass

    if channel == "webhook":
        url = alert.get("webhook_url") or config.get("url", "")
        if not url:
            return False
        return await send_webhook(url, payload)

    elif channel == "email":
        to = config.get("email", "")
        if not to:
            return False
        subject = f"Agent Firewall: {agent['name']} budget at {payload['percentage']}%"
        body_html = (
            f"<h3>Budget Alert</h3>\n"
            f"<p>Agent <strong>{agent['name']}</strong> has reached "
            f"<strong>{payload['percentage']}%</strong> of their budget.</p>\n"
            f"<p>Spent: <strong>${agent['budget_spent']:.4f}</strong> / "
            f"${agent['budget_total']:.2f}</p>\n"
            f"<p>Check the dashboard for details.</p>"
        )
        return await send_email(to, subject, body_html)

    elif channel == "slack":
        url = alert.get("webhook_url") or config.get("webhook_url", "")
        if not url:
            return False
        text = (
            f"🚨 <b>Agent Firewall Alert</b>\n"
            f"Agent <code>{agent['name']}</code> budget at "
            f"*{payload['percentage']}%*\n"
            f"Spent: <code>${agent['budget_spent']:.4f}</code> / "
            f"<code>${agent['budget_total']:.2f}</code>"
        )
        return await send_slack(url, text)

    return False


async def dispatch_alerts(agent: dict, alerts: list[dict]) -> None:
    """Fire all triggered alerts in parallel."""
    import asyncio
    tasks = [dispatch_alert(agent, alert) for alert in alerts]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
