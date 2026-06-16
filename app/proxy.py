"""
FastAPI proxy server.

Intercepts OpenAI-compatible chat completion requests, enforces per-agent
budget limits, forwards to the upstream provider, and tracks spending.
"""

import json
import time
from typing import Optional

import httpx
from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from app.database import (
    init_db,
    find_agent_by_hash,
    check_and_reset_budget,
    is_budget_exceeded,
    set_budget_exceeded,
    record_spend,
    decrypt,
)
from app.pricing import calculate_cost

app = FastAPI(
    title="Agent Firewall",
    description="Hard budget kill-switch for AI agents. Prevents runaway spending in real-time.",
    version="0.1.0",
)

# Provider API endpoints
PROVIDER_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
}

# Initialize DB on startup
@app.on_event("startup")
async def startup():
    init_db()


def _extract_api_key(auth: Optional[str]) -> Optional[str]:
    """Extract Bearer token from Authorization header."""
    if not auth:
        return None
    parts = auth.split(" ")
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    # Also support the OpenAI pattern of just the key without "Bearer"
    return auth


def _check_budget(agent: dict) -> tuple[bool, dict]:
    """
    Check if an agent is within budget.
    Returns (allowed: bool, response_data: dict).
    """
    agent = check_and_reset_budget(agent)

    if agent["status"] == "paused":
        return False, {
            "error": {
                "message": f"Agent '{agent['name']}' is paused. Activate it to resume requests.",
                "type": "permission_error",
                "param": None,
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
                "param": None,
                "code": "budget_exceeded",
            }
        }

    return True, {}


def _build_upstream_request(agent: dict, body: dict) -> tuple[str, dict, dict]:
    """
    Build the upstream request based on the provider.
    Returns (url, headers, request_body).
    """
    provider = agent["provider"]
    provider_key = decrypt(agent["provider_api_key"])
    base_url = PROVIDER_ENDPOINTS[provider]

    if provider == "openai":
        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {provider_key}",
            "Content-Type": "application/json",
        }
        return url, headers, body

    elif provider == "anthropic":
        # Convert OpenAI format to Anthropic format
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

    else:
        raise HTTPException(status_code=500, detail=f"Unsupported provider: {provider}")


def _convert_anthropic_response(raw: str) -> dict:
    """Convert Anthropic response to OpenAI-compatible format."""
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
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": content,
                },
                "finish_reason": data.get("stop_reason", "stop"),
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def _track_usage(agent: dict, body: dict, response_data: dict) -> None:
    """Track token usage and cost from the response."""
    usage = response_data.get("usage", {})
    prompt_tokens = usage.get("prompt_tokens", 0)
    completion_tokens = usage.get("completion_tokens", 0)

    if prompt_tokens == 0 and completion_tokens == 0:
        return

    model = body.get("model", agent["model"])
    cost = calculate_cost(
        model=model,
        provider=agent["provider"],
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )

    record_spend(
        agent_id=agent["id"],
        model=model,
        provider=agent["provider"],
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost,
    )

    # Check if this request pushed us over budget
    agent["budget_spent"] += cost
    if agent["budget_total"] > 0 and agent["budget_spent"] >= agent["budget_total"]:
        set_budget_exceeded(agent["id"])


async def _stream_and_track(
    agent: dict,
    body: dict,
    url: str,
    headers: dict,
) -> StreamingResponse:
    """Stream response from provider while tracking token usage."""
    async def stream_generator():
        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                if response.status_code != 200:
                    error_body = await response.aread()
                    yield f'data: {json.dumps({"error": error_body.decode("utf-8", errors="replace")})}\n\n'
                    return

                accumulated_content = ""
                prompt_tokens = 0
                completion_tokens = 0

                async for chunk in response.aiter_text():
                    # Parse SSE chunks for usage data
                    if chunk.startswith("data: "):
                        data_str = chunk[6:]
                        if data_str.strip() == "[DONE]":
                            continue
                        try:
                            data = json.loads(data_str)
                            # Track completion tokens from streaming
                            if "choices" in data and data["choices"]:
                                delta = data["choices"][0].get("delta", {})
                                if "content" in delta:
                                    accumulated_content += delta["content"]
                                    completion_tokens += len(delta["content"]) // 4  # rough token estimate
                            # Usage is in the final chunk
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
                    cost = calculate_cost(
                        model=model,
                        provider=agent["provider"],
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                    )
                    record_spend(
                        agent_id=agent["id"],
                        model=model,
                        provider=agent["provider"],
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cost_usd=cost,
                    )
                    agent["budget_spent"] += cost
                    if agent["budget_total"] > 0 and agent["budget_spent"] >= agent["budget_total"]:
                        set_budget_exceeded(agent["id"])

    return StreamingResponse(
        stream_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.post("/v1/chat/completions")
async def chat_completions(request: Request, authorization: Optional[str] = Header(None)):
    """
    OpenAI-compatible chat completions endpoint.

    Authenticates via Bearer token, checks budget, forwards to provider.
    Returns 429 when budget is exceeded.
    """
    api_key = _extract_api_key(authorization)
    if not api_key:
        raise HTTPException(
            status_code=401,
            detail={"error": {"message": "Missing API key. Set Authorization: Bearer af-...", "type": "auth_error"}},
        )

    agent = find_agent_by_hash(api_key)
    if not agent:
        raise HTTPException(
            status_code=401,
            detail={"error": {"message": "Invalid API key.", "type": "auth_error"}},
        )

    # Budget check — HARD STOP
    allowed, error_data = _check_budget(agent)
    if not allowed:
        raise HTTPException(status_code=429, detail=error_data.get("error", {}))

    body = await request.json()

    # Build upstream request
    url, headers, upstream_body = _build_upstream_request(agent, body)

    # Handle streaming
    stream = body.get("stream", False)

    try:
        if stream:
            return await _stream_and_track(agent, upstream_body, url, headers)

        # Non-streaming
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(url, headers=headers, json=upstream_body)

            if response.status_code != 200:
                raw = response.text
                try:
                    err_body = json.loads(raw) if raw else {"error": "Upstream error"}
                except (json.JSONDecodeError, TypeError):
                    err_body = {"error": "Upstream error"}
                return JSONResponse(
                    status_code=response.status_code,
                    content=err_body,
                )

            response_data = response.json()

            # Convert Anthropic response to OpenAI format if needed
            if agent["provider"] == "anthropic":
                response_data = _convert_anthropic_response(json.dumps(response_data))

            # Track usage
            _track_usage(agent, body, response_data)

            return JSONResponse(content=response_data)

    except httpx.ConnectError:
        raise HTTPException(
            status_code=502,
            detail={"error": {"message": "Cannot connect to upstream provider. Check your provider API key.", "type": "upstream_error"}},
        )
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail={"error": {"message": "Upstream provider timed out.", "type": "upstream_timeout"}},
        )


@app.post("/v1/completions")
async def completions(request: Request, authorization: Optional[str] = Header(None)):
    """
    Legacy completions endpoint. Proxies to /v1/chat/completions internally.
    """
    api_key = _extract_api_key(authorization)
    if not api_key:
        raise HTTPException(status_code=401, detail={"error": {"message": "Missing API key."}})

    agent = find_agent_by_hash(api_key)
    if not agent:
        raise HTTPException(status_code=401, detail={"error": {"message": "Invalid API key."}})

    allowed, error_data = _check_budget(agent)
    if not allowed:
        raise HTTPException(status_code=429, detail=error_data.get("error", {}))

    body = await request.json()
    # Convert legacy completions to chat format
    prompt = body.get("prompt", "")
    if isinstance(prompt, list):
        prompt = "\n".join(prompt)

    chat_body = {
        "model": body.get("model", agent["model"]),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": body.get("max_tokens") or body.get("max_tokens") or 256,
        "temperature": body.get("temperature", 1.0),
        "stream": body.get("stream", False),
    }

    url, headers, upstream_body = _build_upstream_request(agent, chat_body)

    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(url, headers=headers, json=upstream_body)
        if response.status_code != 200:
            return JSONResponse(status_code=response.status_code, content=response.text)

        response_data = response.json()
        if agent["provider"] == "anthropic":
            response_data = _convert_anthropic_response(json.dumps(response_data))

        _track_usage(agent, chat_body, response_data)

        # Convert back to legacy format
        choices = response_data.get("choices", [])
        content = choices[0]["message"]["content"] if choices else ""
        return JSONResponse(
            content={
                "id": response_data.get("id", ""),
                "object": "text_completion",
                "model": response_data.get("model", ""),
                "choices": [{"text": content, "index": 0, "finish_reason": choices[0].get("finish_reason", "stop") if choices else "stop"}],
                "usage": response_data.get("usage", {}),
            }
        )


@app.get("/v1/usage")
async def get_usage(authorization: Optional[str] = Header(None)):
    """Get current usage for an agent."""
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
        "budget_spent": agent["budget_spent"],
        "budget_remaining": max(0, agent["budget_total"] - agent["budget_spent"]),
        "budget_period": agent["budget_period"],
        "budget_resets_at": agent.get("budget_resets_at"),
        "status": agent["status"],
    }


@app.get("/v1/models")
async def list_models(authorization: Optional[str] = Header(None)):
    """Return a dummy models list for OpenAI SDK compatibility."""
    return {
        "object": "list",
        "data": [
            {"id": "gpt-4o", "object": "model", "owned_by": "agent-firewall"},
            {"id": "gpt-4o-mini", "object": "model", "owned_by": "agent-firewall"},
            {"id": "claude-sonnet-4-20250514", "object": "model", "owned_by": "agent-firewall"},
            {"id": "claude-3-5-sonnet-20241022", "object": "model", "owned_by": "agent-firewall"},
        ],
    }


@app.get("/")
async def health():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "Agent Firewall",
        "version": "0.1.0",
        "docs": "https://github.com/RajaaKahel/agent-firewall",
    }

