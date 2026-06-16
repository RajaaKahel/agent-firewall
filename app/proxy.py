"""
FastAPI proxy server with management API.

Intercepts OpenAI-compatible chat completion requests, enforces per-agent
budget limits, forwards to the upstream provider (OpenAI, Anthropic, Google),
and tracks spending.
"""

import json
import datetime
import asyncio
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.responses import JSONResponse, StreamingResponse, HTMLResponse

from app.database import (
    get_db,
    init_db,
    find_agent_by_hash,
    check_and_reset_budget,
    is_budget_exceeded,
    set_budget_exceeded,
    record_spend,
    decrypt,
    get_agent_by_id,
    create_agent,
    list_agents,
    delete_agent,
    rotate_agent_key,
    get_spend_events,
    get_total_spend,
    get_daily_spend,
    create_alert,
    check_budget_alerts,
)
from app.pricing import calculate_cost

app = FastAPI(
    title="Agent Firewall",
    description="Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.",
    version="0.3.0",
)

# Provider API endpoints
PROVIDER_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta",
}


@app.on_event("startup")
async def startup():
    init_db()


def _extract_api_key(auth: Optional[str]) -> Optional[str]:
    if not auth:
        return None
    parts = auth.split(" ")
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return auth


def _check_budget(agent: dict) -> tuple[bool, dict]:
    agent = check_and_reset_budget(agent)

    if agent["status"] == "paused":
        return False, {
            "error": {
                "message": f"Agent '{agent['name']}' is paused.",
                "type": "permission_error",
                "code": "agent_paused",
            }
        }

    if is_budget_exceeded(agent):
        set_budget_exceeded(agent["id"])
        return False, {
            "error": {
                "message": (
                    f"Budget exceeded for agent '{agent['name']}'. "
                    f"Spent ${agent['budget_spent']:.4f} of ${agent['budget_total']:.2f} "
                    f"({agent['budget_period']} limit)."
                ),
                "type": "insufficient_quota",
                "code": "budget_exceeded",
            }
        }

    return True, {}


def _build_upstream_request(agent: dict, body: dict) -> tuple[str, dict, dict]:
    provider = agent["provider"]
    provider_key = decrypt(agent["provider_api_key"])
    base_url = PROVIDER_ENDPOINTS[provider]

    if provider == "openai":
        url = f"{base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {provider_key}", "Content-Type": "application/json"}
        return url, headers, body

    elif provider == "anthropic":
        messages = body.get("messages", [])
        model = body.get("model", agent["model"])
        max_tokens = body.get("max_tokens") or 4096
        temperature = body.get("temperature")
        system_msg = None
        anthropic_messages = []

        for msg in messages:
            if msg.get("role") == "system":
                system_msg = msg.get("content", "")
            else:
                anthropic_messages.append(msg)

        anthropic_body = {
            "model": model,
            "messages": anthropic_messages,
            "max_tokens": max_tokens,
        }
        if system_msg:
            anthropic_body["system"] = system_msg
        if temperature is not None:
            anthropic_body["temperature"] = temperature

        url = f"{base_url}/messages"
        headers = {
            "x-api-key": provider_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        return url, headers, anthropic_body

    elif provider == "google":
        return _build_gemini_request(body, provider_key, base_url)

    else:
        raise HTTPException(status_code=500, detail=f"Unsupported provider: {provider}")


# ─── Gemini Conversion ─────────────────────────────────────────────────────


def _build_gemini_request(body: dict, api_key: str, base_url: str) -> tuple[str, dict, dict]:
    """Convert OpenAI-format request to Gemini API format."""
    messages = body.get("messages", [])
    model = body.get("model", "gemini-2.5-pro")
    temperature = body.get("temperature")
    max_tokens = body.get("max_tokens")

    # Extract system message
    system_instruction = None
    contents = []
    for msg in messages:
        if msg.get("role") == "system":
            system_instruction = {"parts": [{"text": msg.get("content", "")}]}
        else:
            role = "user" if msg.get("role") == "user" else "model"
            part = msg.get("content", "")
            contents.append({"role": role, "parts": [{"text": part}]})

    gemini_body = {
        "contents": contents,
    }
    if system_instruction:
        gemini_body["systemInstruction"] = system_instruction
    if temperature is not None:
        gemini_body["generationConfig"] = {"temperature": temperature}
    if max_tokens:
        gemini_body.setdefault("generationConfig", {})["maxOutputTokens"] = max_tokens

    url = f"{base_url}/models/{model}:generateContent?key={api_key}"
    headers = {"Content-Type": "application/json"}
    return url, headers, gemini_body


def _convert_gemini_response(raw: str) -> dict:
    """Convert Gemini API response to OpenAI chat.completion format."""
    data = json.loads(raw)

    # Extract text content
    content = ""
    candidates = data.get("candidates", [])
    if candidates:
        for part in candidates[0].get("content", {}).get("parts", []):
            if part.get("text"):
                content += part["text"]

    # Extract usage metadata
    usage = data.get("usageMetadata", {})
    prompt_tokens = usage.get("promptTokenCount", 0)
    completion_tokens = usage.get("candidatesTokenCount", 0)

    # Extract model from response
    model = data.get("modelVersion", "")
    if not model and candidates:
        model = candidates[0].get("finishReason", "")

    finish_reason = "stop"
    if candidates:
        fr = candidates[0].get("finishReason", "STOP")
        reason_map = {"STOP": "stop", "MAX_TOKENS": "length", "SAFETY": "content_filter", "RECITATION": "content_filter"}
        finish_reason = reason_map.get(fr, "stop")

    return {
        "id": data.get("promptFeedback", {}).get("blockReason", "") or "gemini-completion",
        "object": "chat.completion",
        "model": model or "gemini",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": finish_reason,
        }],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def _convert_gemini_stream_chunk(chunk_str: str) -> str:
    """Convert a Gemini SSE chunk to OpenAI SSE format."""
    chunk_str = chunk_str.strip()
    if not chunk_str:
        return ""

    try:
        data = json.loads(chunk_str)
    except json.JSONDecodeError:
        return chunk_str  # pass through

    # Extract text
    text = ""
    candidates = data.get("candidates", [])
    if candidates:
        for part in candidates[0].get("content", {}).get("parts", []):
            if part.get("text"):
                text = part["text"]

    if text:
        delta = {"role": "assistant", "content": text}
        return f'data: {json.dumps({"choices": [{"delta": delta}]})}'

    # Check for finish
    if candidates and candidates[0].get("finishReason"):
        return 'data: {"choices": [{"finish_reason": "stop"}]}\ndata: [DONE]'

    return chunk_str


# ─── Response Conversion ────────────────────────────────────────────────────


def _convert_anthropic_response(raw: str) -> dict:
    data = json.loads(raw)
    content = ""
    for block in data.get("content", []):
        if block.get("type") == "text":
            content += block.get("text", "")

    usage = data.get("usage", {})
    prompt_tokens = usage.get("input_tokens", 0)
    completion_tokens = usage.get("output_tokens", 0)

    return {
        "id": data.get("id", ""),
        "object": "chat.completion",
        "model": data.get("model", ""),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": data.get("stop_reason", "stop"),
        }],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


# ─── Webhook Alerts ─────────────────────────────────────────────────────────


async def _fire_webhook_alerts(agent: dict, alerts: list[dict]) -> None:
    """Send webhook notifications for triggered budget alerts."""
    for alert in alerts:
        payload = {
            "agent_id": agent["id"],
            "agent_name": agent["name"],
            "alert_type": f"budget_{alert['threshold_pct']}pct",
            "budget_spent": agent["budget_spent"],
            "budget_total": agent["budget_total"],
            "percentage": round((agent["budget_spent"] / agent["budget_total"]) * 100, 1) if agent["budget_total"] > 0 else 0,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(alert["webhook_url"], json=payload)
        except Exception:
            pass


# ─── Streaming ──────────────────────────────────────────────────────────────


async def _stream_and_track(
    agent: dict,
    body: dict,
    url: str,
    headers: dict,
) -> StreamingResponse:
    """Stream response from provider while tracking token usage."""
    provider = agent["provider"]

    async def stream_generator():
        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                if response.status_code != 200:
                    error_body = await response.aread()
                    yield f'data: {json.dumps({"error": error_body.decode("utf-8", errors="replace")})}\n\n'
                    return

                prompt_tokens = 0
                completion_tokens = 0

                async for chunk in response.aiter_text():
                    if provider == "google":
                        # Gemini SSE: chunks are JSON objects prefixed with "data: "
                        if chunk.startswith("data: "):
                            json_str = chunk[6:].strip()
                            if json_str:
                                converted = _convert_gemini_stream_chunk(json_str)
                                if converted:
                                    if not converted.startswith("data: "):
                                        converted = f"data: {converted}"
                                    yield converted + "\n\n"
                        # Track token counts from final chunk
                        if "usageMetadata" in chunk:
                            try:
                                parts = chunk.split("data: ")
                                if len(parts) > 1:
                                    d = json.loads(parts[1].strip())
                                    um = d.get("usageMetadata", {})
                                    prompt_tokens = um.get("promptTokenCount", 0)
                                    completion_tokens = um.get("candidatesTokenCount", 0)
                            except (json.JSONDecodeError, IndexError):
                                pass
                    else:
                        # OpenAI/Anthropic SSE format
                        if chunk.startswith("data: "):
                            data_str = chunk[6:]
                            if data_str.strip() == "[DONE]":
                                yield chunk
                                continue
                            try:
                                data = json.loads(data_str)
                                if "choices" in data and data["choices"]:
                                    delta = data["choices"][0].get("delta", {})
                                    if "content" in delta:
                                        completion_tokens += len(delta["content"]) // 4
                                if "usage" in data:
                                    usage = data["usage"]
                                    prompt_tokens = usage.get("prompt_tokens", 0)
                                    completion_tokens = usage.get("completion_tokens", completion_tokens)
                            except (json.JSONDecodeError, KeyError):
                                pass
                        yield chunk

                # Track usage after stream completes
                model = body.get("model", agent["model"])
                if prompt_tokens > 0 or completion_tokens > 0:
                    cost = calculate_cost(model, provider, prompt_tokens, completion_tokens)
                    record_spend(agent["id"], model, provider, prompt_tokens, completion_tokens, cost)
                    agent["budget_spent"] += cost
                    if agent["budget_total"] > 0 and agent["budget_spent"] >= agent["budget_total"]:
                        set_budget_exceeded(agent["id"])

    return StreamingResponse(
        stream_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ─── Proxy Endpoints ────────────────────────────────────────────────────────


@app.post("/v1/chat/completions")
async def chat_completions(request: Request, authorization: Optional[str] = Header(None)):
    api_key = _extract_api_key(authorization)
    if not api_key:
        raise HTTPException(status_code=401, detail={"error": {"message": "Missing API key.", "type": "auth_error"}})

    agent = find_agent_by_hash(api_key)
    if not agent:
        raise HTTPException(status_code=401, detail={"error": {"message": "Invalid API key.", "type": "auth_error"}})

    allowed, error_data = _check_budget(agent)
    if not allowed:
        raise HTTPException(status_code=429, detail=error_data.get("error", {}))

    body = await request.json()
    url, headers, upstream_body = _build_upstream_request(agent, body)

    try:
        if body.get("stream", False):
            return await _stream_and_track(agent, upstream_body, url, headers)

        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(url, headers=headers, json=upstream_body)

            if response.status_code != 200:
                return JSONResponse(status_code=response.status_code, content=json.loads(response.text) if response.text else {"error": "Upstream error"})

            response_data = response.json()

            # Convert provider-specific format to OpenAI format
            if agent["provider"] == "anthropic":
                response_data = _convert_anthropic_response(json.dumps(response_data))
            elif agent["provider"] == "google":
                response_data = _convert_gemini_response(json.dumps(response_data))

            # Track usage
            usage = response_data.get("usage", {})
            pt = usage.get("prompt_tokens", 0)
            ct = usage.get("completion_tokens", 0)
            if pt > 0 or ct > 0:
                model = body.get("model", agent["model"])
                cost = calculate_cost(model, agent["provider"], pt, ct)
                record_spend(agent["id"], model, agent["provider"], pt, ct, cost)
                agent["budget_spent"] += cost

                # Check webhook alerts
                triggered = check_budget_alerts(agent)
                if triggered:
                    await _fire_webhook_alerts(agent, triggered)

                if agent["budget_total"] > 0 and agent["budget_spent"] >= agent["budget_total"]:
                    set_budget_exceeded(agent["id"])

            return JSONResponse(content=response_data)

    except httpx.ConnectError:
        raise HTTPException(status_code=502, detail={"error": {"message": "Cannot connect to upstream provider.", "type": "upstream_error"}})
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail={"error": {"message": "Upstream provider timed out.", "type": "upstream_timeout"}})


@app.get("/v1/usage")
async def get_usage(authorization: Optional[str] = Header(None)):
    api_key = _extract_api_key(authorization)
    if not api_key:
        raise HTTPException(status_code=401, detail={"error": {"message": "Missing API key."}})

    agent = find_agent_by_hash(api_key)
    if not agent:
        raise HTTPException(status_code=401, detail={"error": {"message": "Invalid API key."}})

    agent = check_and_reset_budget(agent)

    return {
        "agent_name": agent["name"],
        "provider": agent["provider"],
        "model": agent["model"],
        "budget_total": agent["budget_total"],
        "budget_spent": round(agent["budget_spent"], 4),
        "budget_remaining": round(max(0, agent["budget_total"] - agent["budget_spent"]), 4),
        "budget_period": agent["budget_period"],
        "status": agent["status"],
    }


@app.get("/v1/models")
async def list_models(authorization: Optional[str] = Header(None)):
    return {
        "object": "list",
        "data": [
            {"id": "gpt-4o", "object": "model", "owned_by": "agent-firewall"},
            {"id": "gpt-4o-mini", "object": "model", "owned_by": "agent-firewall"},
            {"id": "claude-3-5-sonnet-20241022", "object": "model", "owned_by": "agent-firewall"},
            {"id": "gemini-2.5-pro", "object": "model", "owned_by": "agent-firewall"},
            {"id": "gemini-2.5-flash", "object": "model", "owned_by": "agent-firewall"},
        ],
    }


# ─── Management API ─────────────────────────────────────────────────────────


@app.post("/api/agents")
async def api_create_agent(request: Request):
    body = await request.json()
    name = body.get("name")
    provider = body.get("provider")
    provider_api_key = body.get("provider_api_key")
    model = body.get("model", "gpt-4o")
    budget_total = body.get("budget_total", 0)
    budget_period = body.get("budget_period", "forever")

    if not name or not provider or not provider_api_key:
        raise HTTPException(status_code=400, detail="Missing required fields: name, provider, provider_api_key")
    if provider not in ("openai", "anthropic", "google"):
        raise HTTPException(status_code=400, detail=f"Unsupported provider: {provider}")

    agent = create_agent(name, provider, provider_api_key, model, budget_total, budget_period)
    return JSONResponse(content=agent, status_code=201)


@app.get("/api/agents")
async def api_list_agents():
    return JSONResponse(content=list_agents())


@app.get("/api/agents/{agent_id}")
async def api_get_agent(agent_id: str):
    agent = get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    safe = {k: v for k, v in agent.items() if k not in ("api_key_hash", "provider_api_key")}
    return JSONResponse(content=safe)


@app.patch("/api/agents/{agent_id}")
async def api_update_agent(agent_id: str, request: Request):
    body = await request.json()
    agent = get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    conn = get_db()
    updates = []
    params = []

    if "budget_total" in body or "budget_period" in body:
        from app.database import _compute_reset
        budget_total = body.get("budget_total", agent["budget_total"])
        budget_period = body.get("budget_period", agent["budget_period"])
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        resets_at = _compute_reset(budget_period, now) if budget_period != "forever" else None
        updates.append("budget_total = ?")
        params.append(budget_total)
        updates.append("budget_period = ?")
        params.append(budget_period)
        updates.append("budget_spent = 0")
        updates.append("budget_resets_at = ?")
        params.append(resets_at)
        updates.append("status = 'active'")

    if "status" in body:
        updates.append("status = ?")
        params.append(body["status"])

    if updates:
        params.append(agent_id)
        conn.execute(f"UPDATE agents SET {', '.join(updates)}, updated_at = datetime('now') WHERE id = ?", params)
        conn.commit()
    conn.close()

    updated = get_agent_by_id(agent_id)
    safe = {k: v for k, v in updated.items() if k not in ("api_key_hash", "provider_api_key")}
    return JSONResponse(content=safe)


@app.delete("/api/agents/{agent_id}")
async def api_delete_agent(agent_id: str):
    ok = delete_agent(agent_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Agent not found")
    return JSONResponse(content={"status": "deleted"})


@app.post("/api/agents/{agent_id}/rotate-key")
async def api_rotate_key(agent_id: str):
    result = rotate_agent_key(agent_id)
    if not result:
        raise HTTPException(status_code=404, detail="Agent not found")
    return JSONResponse(content=result)


@app.get("/api/agents/{agent_id}/usage")
async def api_get_usage(agent_id: str):
    agent = get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    agent = check_and_reset_budget(agent)
    return {
        "agent_id": agent_id,
        "agent_name": agent["name"],
        "budget_total": agent["budget_total"],
        "budget_spent": round(agent["budget_spent"], 4),
        "budget_remaining": round(max(0, agent["budget_total"] - agent["budget_spent"]), 4),
        "budget_period": agent["budget_period"],
        "status": agent["status"],
    }


@app.get("/api/agents/{agent_id}/spend")
async def api_get_spend(agent_id: str, limit: int = 100):
    agent = get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return JSONResponse(content=get_spend_events(agent_id, limit))


@app.get("/api/usage/summary")
async def api_usage_summary():
    agents = list_agents()
    daily = get_daily_spend(30)
    return {
        "total_spend": round(get_total_spend(), 4),
        "agents_count": len(agents),
        "active_agents": sum(1 for a in agents if a["status"] == "active"),
        "daily_spend": daily,
    }


@app.get("/api/usage/daily")
async def api_daily_spend(days: int = 30):
    return JSONResponse(content=get_daily_spend(days))


@app.post("/api/agents/{agent_id}/alerts")
async def api_create_alert(agent_id: str, request: Request):
    agent = get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    body = await request.json()
    threshold_pct = body.get("threshold_pct", 100)
    webhook_url = body.get("webhook_url")

    if threshold_pct not in (50, 80, 100):
        raise HTTPException(status_code=400, detail="threshold_pct must be 50, 80, or 100")
    if not webhook_url:
        raise HTTPException(status_code=400, detail="webhook_url is required")

    alert = create_alert(agent_id, threshold_pct, webhook_url)
    return JSONResponse(content=alert, status_code=201)


# ─── Dashboard ──────────────────────────────────────────────────────────────


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page():
    dashboard_path = Path(__file__).parent / "static" / "dashboard.html"
    if dashboard_path.exists():
        return HTMLResponse(content=dashboard_path.read_text())
    return HTMLResponse("<h1>Agent Firewall</h1><p>Dashboard loading...</p>", status_code=200)


# ─── Health ─────────────────────────────────────────────────────────────────


@app.get("/")
async def health():
    return {
        "status": "healthy",
        "service": "Agent Firewall",
        "version": "0.3.0",
        "dashboard": "/dashboard",
    }
