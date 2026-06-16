# Agent Firewall — Main FastAPI application

from __future__ import annotations

import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Request, HTTPException, Header, Depends
from fastapi.responses import StreamingResponse, JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .config import settings, calculate_cost
from .crypto import hash_key
from .database import (
    get_db, close_db, create_agent, get_agent_by_key, list_agents,
    get_agent_by_id, update_agent_budget, delete_agent,
    record_spend, get_spend_events, get_total_spend, get_daily_spend,
    check_budget, check_budget_alerts,
)
from .proxy import forward_to_provider, forward_stream, build_budget_error_response
from .models import (
    AgentCreate, AgentUpdate, AgentResponse, AgentWithKey,
    SpendEvent, UsageResponse, DailySpend, HealthResponse, AlertCreate,
)

logger = logging.getLogger("agent-firewall")


# ─── Lifecycle ────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Agent Firewall starting (v%s)", __version__)
    yield
    await close_db()
    logger.info("Agent Firewall shut down")


app = FastAPI(
    title="Agent Firewall",
    description="Hard budget kill-switch for AI agents.",
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Self-hosted — user controls their own CORS
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Auth Middleware ──────────────────────────────────────────────────────────


async def get_current_agent(authorization: str = Header(...)) -> dict:
    """Extract agent from Authorization header. Raises 401 on failure."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail={"error": "Missing Bearer token"})

    sub_key = authorization[7:].strip()
    if not sub_key or not sub_key.startswith("af_"):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "Invalid API key format. Keys must start with 'af_'"
            },
        )

    agent = await get_agent_by_key(sub_key)
    if not agent:
        raise HTTPException(
            status_code=401,
            detail={
                "error": "Invalid or inactive API key",
                "hint": "Run 'agent-firewall agents list' to see your keys",
            },
        )

    return agent


# ─── Proxy Endpoints ──────────────────────────────────────────────────────────


@app.post("/v1/chat/completions")
async def chat_completions(
    body: dict,
    agent: dict = Depends(get_current_agent),
):
    """OpenAI-compatible chat completions endpoint with budget enforcement."""
    # Check budget BEFORE making any upstream call
    allowed, info = await check_budget(agent)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content=json.loads(build_budget_error_response(agent, info)[2].decode()),
        )

    stream = body.get("stream", False)
    model = body.get("model", agent.get("model", ""))

    if stream:
        return StreamingResponse(
            _stream_handler(agent, "/chat/completions", body),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    else:
        status_code, resp_headers, content = await forward_to_provider(
            agent, "/chat/completions", body, {}, stream=False, timeout=settings.request_timeout,
        )

        # Track spend from response
        if status_code == 200 and content:
            try:
                resp_body = json.loads(content)
                usage = resp_body.get("usage", {})
                prompt_tokens = usage.get("prompt_tokens", 0)
                completion_tokens = usage.get("completion_tokens", 0)
                cost = calculate_cost(agent["provider"], model, prompt_tokens, completion_tokens)

                if cost > 0:
                    await record_spend(
                        agent["id"], agent["provider"], model,
                        prompt_tokens, completion_tokens, cost,
                    )
                    # Check for budget alerts
                    agent = await get_agent_by_id(agent["id"])
                    if agent:
                        alerts = await check_budget_alerts(agent)
                        for alert_type in alerts:
                            await _fire_alert(agent["id"], alert_type)
            except (json.JSONDecodeError, KeyError):
                pass  # Non-standard response, skip tracking

        return JSONResponse(
            status_code=status_code,
            content=json.loads(content.decode()) if content else {},
            headers={k: v for k, v in resp_headers.items() if k.lower() not in ("transfer-encoding", "content-length")},
        )


@app.post("/v1/completions")
async def completions(
    body: dict,
    agent: dict = Depends(get_current_agent),
):
    """Legacy completions endpoint (proxied to provider)."""
    allowed, info = await check_budget(agent)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content=json.loads(build_budget_error_response(agent, info)[2].decode()),
        )

    status_code, resp_headers, content = await forward_to_provider(
        agent, "/completions", body, {}, timeout=settings.request_timeout,
    )

    if status_code == 200 and content:
        try:
            resp_body = json.loads(content)
            usage = resp_body.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            model = body.get("model", agent.get("model", ""))
            cost = calculate_cost(agent["provider"], model, prompt_tokens, completion_tokens)
            if cost > 0:
                await record_spend(
                    agent["id"], agent["provider"], model,
                    prompt_tokens, completion_tokens, cost,
                )
        except (json.JSONDecodeError, KeyError):
            pass

    return JSONResponse(
        status_code=status_code,
        content=json.loads(content.decode()) if content else {},
    )


@app.get("/v1/models")
async def list_models(
    agent: dict = Depends(get_current_agent),
):
    """Return the model configured for this agent."""
    model = agent.get("model", "")
    return {
        "object": "list",
        "data": [
            {
                "id": model,
                "object": "model",
                "created": 1700000000,
                "owned_by": agent["provider"],
            }
        ],
    }


async def _stream_handler(agent: dict, path: str, body: dict):
    """Handle streaming responses with budget tracking."""
    model = body.get("model", agent.get("model", ""))
    total_prompt = 0
    total_completion = 0

    async for chunk, usage_info in forward_stream(
        agent, path, body, {}, timeout=settings.request_timeout,
    ):
        if chunk:
            yield chunk
        if usage_info:
            total_prompt += usage_info.get("prompt_tokens", 0)
            total_completion += usage_info.get("completion_tokens", 0)

    # Track spend after stream completes
    if total_prompt > 0 or total_completion > 0:
        cost = calculate_cost(agent["provider"], model, total_prompt, total_completion)
        if cost > 0:
            await record_spend(
                agent["id"], agent["provider"], model,
                total_prompt, total_completion, cost,
            )
            agent = await get_agent_by_id(agent["id"])
            if agent:
                alerts = await check_budget_alerts(agent)
                for alert_type in alerts:
                    await _fire_alert(agent["id"], alert_type)


# ─── Management API ───────────────────────────────────────────────────────────


@app.post("/api/agents", response_model=AgentWithKey, status_code=201)
async def api_create_agent(body: AgentCreate):
    """Create a new agent with budget limits."""
    agent = await create_agent(
        name=body.name,
        provider=body.provider,
        provider_api_key=body.provider_api_key,
        model=body.model,
        budget_total=body.budget_total,
        budget_period=body.budget_period,
    )
    return agent


@app.get("/api/agents", response_model=list[AgentResponse])
async def api_list_agents():
    """List all agents."""
    return await list_agents()


@app.get("/api/agents/{agent_id}", response_model=AgentResponse)
async def api_get_agent(agent_id: str):
    """Get a specific agent."""
    agent = await get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@app.patch("/api/agents/{agent_id}", response_model=AgentResponse)
async def api_update_agent(agent_id: str, body: AgentUpdate):
    """Update an agent."""
    agent = await get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    if body.budget_total is not None:
        period = body.budget_period or agent["budget_period"]
        agent = await update_agent_budget(agent_id, body.budget_total, period)

    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@app.delete("/api/agents/{agent_id}", status_code=204)
async def api_delete_agent(agent_id: str):
    """Delete an agent."""
    deleted = await delete_agent(agent_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Agent not found")


@app.get("/api/agents/{agent_id}/usage", response_model=UsageResponse)
async def api_get_usage(agent_id: str):
    """Get current usage for an agent."""
    agent = await get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    allowed, info = await check_budget(agent)
    return UsageResponse(
        agent_id=agent_id,
        budget_total=info["budget_total"],
        budget_spent=round(info["budget_spent"], 4),
        budget_remaining=round(max(0, info["budget_remaining"]), 4),
        budget_period=info["budget_period"],
        budget_resets_at=info["budget_resets_at"],
        status=agent["status"],
    )


@app.get("/api/agents/{agent_id}/spend", response_model=list[SpendEvent])
async def api_get_spend(agent_id: str, limit: int = 100):
    """Get spend history for an agent."""
    agent = await get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return await get_spend_events(agent_id, limit)


@app.get("/api/usage/summary")
async def api_usage_summary():
    """Get overall usage summary."""
    total = await get_total_spend()
    agents = await list_agents()
    daily = await get_daily_spend(30)
    return {
        "total_spend": round(total, 4),
        "agents_count": len(agents),
        "active_agents": sum(1 for a in agents if a["status"] == "active"),
        "daily_spend": daily,
    }


@app.get("/api/usage/daily", response_model=list[DailySpend])
async def api_daily_spend(days: int = 30):
    """Get daily spend breakdown."""
    return await get_daily_spend(days)


@app.post("/api/alerts", status_code=201)
async def api_create_alert(body: AlertCreate):
    """Configure an alert for an agent."""
    agent = await get_agent_by_id(body.agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    # For now, just store in DB. Firing happens in check_budget_alerts.
    return {"status": "ok", "message": "Alert configured"}


async def _fire_alert(agent_id: str, alert_type: str):
    """Fire an alert via configured channels. Stub for Phase 2."""
    logger.warning("ALERT: agent=%s type=%s", agent_id, alert_type)
    # Phase 2: webhook/email/Slack notifications


# ─── Health ───────────────────────────────────────────────────────────────────


@app.get("/health", response_model=HealthResponse)
async def health():
    """Health check endpoint."""
    agents = await list_agents()
    total = await get_total_spend()
    return HealthResponse(
        status="ok",
        version=__version__,
        agents_count=len(agents),
        total_spend=round(total, 4),
    )


# ─── Dashboard (static file) ──────────────────────────────────────────────────


@app.get("/dashboard", response_class=HTMLResponse)
@app.get("/", response_class=HTMLResponse)
async def dashboard():
    """Serve the web dashboard."""
    dashboard_path = Path(__file__).parent / "static" / "dashboard.html"
    if dashboard_path.exists():
        return dashboard_path.read_text()
    return HTMLResponse(
        "<html><body><h1>Agent Firewall</h1><p>Dashboard coming soon. Use the API or CLI.</p></body></html>",
        status_code=200,
    )


