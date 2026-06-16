# API and budget enforcement tests

from __future__ import annotations

import pytest
from httpx import AsyncClient


# ─── Health ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health(app_client: AsyncClient):
    resp = await app_client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version" in data
    assert data["agents_count"] == 0


# ─── Agent CRUD ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_agent(app_client: AsyncClient):
    resp = await app_client.post("/api/agents", json={
        "name": "Research Bot",
        "provider": "openai",
        "provider_api_key": "sk-test-123",
        "model": "gpt-4o",
        "budget_total": 10.0,
        "budget_period": "daily",
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Research Bot"
    assert data["provider"] == "openai"
    assert data["api_key"].startswith("af_")
    assert data["budget_total"] == 10.0
    assert data["status"] == "active"


@pytest.mark.asyncio
async def test_create_agent_minimal(app_client: AsyncClient):
    resp = await app_client.post("/api/agents", json={
        "name": "Minimal",
        "provider": "anthropic",
        "provider_api_key": "sk-ant-test",
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["budget_total"] == 0  # unlimited
    assert data["budget_period"] == "forever"


@pytest.mark.asyncio
async def test_list_agents(app_client: AsyncClient, sample_agent: dict):
    resp = await app_client.get("/api/agents")
    assert resp.status_code == 200
    agents = resp.json()
    assert len(agents) == 1
    assert agents[0]["name"] == "Test Agent"
    # Provider key should NOT be in list response
    assert "provider_api_key" not in agents[0]
    assert "api_key" not in agents[0]


@pytest.mark.asyncio
async def test_get_agent(app_client: AsyncClient, sample_agent: dict):
    resp = await app_client.get(f"/api/agents/{sample_agent['id']}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Test Agent"


@pytest.mark.asyncio
async def test_get_agent_not_found(app_client: AsyncClient):
    resp = await app_client.get("/api/agents/nonexistent")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_update_agent_budget(app_client: AsyncClient, sample_agent: dict):
    resp = await app_client.patch(
        f"/api/agents/{sample_agent['id']}",
        json={"budget_total": 25.0, "budget_period": "weekly"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["budget_total"] == 25.0
    assert data["budget_period"] == "weekly"
    assert data["budget_spent"] == 0.0  # Reset on period change


@pytest.mark.asyncio
async def test_delete_agent(app_client: AsyncClient, sample_agent: dict):
    resp = await app_client.delete(f"/api/agents/{sample_agent['id']}")
    assert resp.status_code == 204
    resp = await app_client.get(f"/api/agents/{sample_agent['id']}")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_create_agent_invalid_provider(app_client: AsyncClient):
    resp = await app_client.post("/api/agents", json={
        "name": "Bad",
        "provider": "invalid_provider",
        "provider_api_key": "sk-test",
    })
    assert resp.status_code == 422  # Pydantic validation


# ─── Auth ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_auth_missing_header(app_client: AsyncClient):
    resp = await app_client.post("/v1/chat/completions", json={
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "hi"}],
    })
    assert resp.status_code == 422  # FastAPI validation error for missing header


@pytest.mark.asyncio
async def test_auth_invalid_key(app_client: AsyncClient):
    resp = await app_client.post("/v1/chat/completions", json={
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "hi"}],
    }, headers={"Authorization": "Bearer af_invalidkey"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_auth_valid_key(app_client: AsyncClient, sample_agent: dict):
    """A valid key should get past auth (will fail on upstream since we have no real key, but auth works)."""
    resp = await app_client.post("/v1/chat/completions", json={
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hi"}],
    }, headers={"Authorization": f"Bearer {sample_agent['api_key']}"})
    # Should be 401 from OpenAI (invalid test key), not 401 from our auth
    # The key point: we got past our auth layer
    assert resp.status_code != 401 or "Invalid or inactive API key" not in str(resp.json())


# ─── Budget Enforcement ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_budget_exceeded_returns_429(app_client: AsyncClient):
    """When budget is $0 and spent is $0.01, should return 429."""
    # Create agent with $0 budget
    resp = await app_client.post("/api/agents", json={
        "name": "Zero Budget",
        "provider": "openai",
        "provider_api_key": "sk-test",
        "model": "gpt-4o-mini",
        "budget_total": 0.01,  # Tiny budget
        "budget_period": "forever",
    })
    agent = resp.json()

    # Manually set spent to exceed budget
    from app.database import get_db
    db = await get_db()
    await db.execute(
        "UPDATE agents SET budget_spent = 0.02 WHERE id = ?",
        (agent["id"],),
    )
    await db.commit()

    # Now try to make a request
    resp = await app_client.post("/v1/chat/completions", json={
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hi"}],
    }, headers={"Authorization": f"Bearer {agent['api_key']}"})

    assert resp.status_code == 429
    data = resp.json()
    assert data["error"]["type"] == "budget_exceeded"
    assert "Budget exceeded" in data["error"]["message"]


@pytest.mark.asyncio
async def test_unlimited_budget_allows_requests(app_client: AsyncClient, sample_agent: dict):
    """Agent with budget=0 (unlimited) should not be blocked by budget check."""
    # We can't test the full upstream call, but budget check should pass
    from app.database import get_agent_by_key, check_budget
    agent = await get_agent_by_key(sample_agent["api_key"])
    allowed, info = await check_budget(agent)
    assert allowed is True


# ─── Usage ───────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_usage_summary(app_client: AsyncClient):
    resp = await app_client.get("/api/usage/summary")
    assert resp.status_code == 200
    data = resp.json()
    assert "total_spend" in data
    assert "agents_count" in data
    assert "daily_spend" in data


@pytest.mark.asyncio
async def test_agent_usage(app_client: AsyncClient, sample_agent: dict):
    resp = await app_client.get(f"/api/agents/{sample_agent['id']}/usage")
    assert resp.status_code == 200
    data = resp.json()
    assert data["agent_id"] == sample_agent["id"]
    assert "budget_total" in data
    assert "budget_spent" in data
    assert "budget_remaining" in data


# ─── Dashboard ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dashboard_served(app_client: AsyncClient):
    resp = await app_client.get("/dashboard")
    assert resp.status_code == 200
    assert "Agent Firewall" in resp.text


@pytest.mark.asyncio
async def test_root_redirects_to_dashboard(app_client: AsyncClient):
    resp = await app_client.get("/")
    assert resp.status_code == 200


# ─── Pricing ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_pricing_calculation():
    from app.config import calculate_cost
    cost = calculate_cost("openai", "gpt-4o", 1000, 2000)
    # $2.50/1M input + $10.00/1M output
    expected = (1000 * 2.50 / 1_000_000) + (2000 * 10.00 / 1_000_000)
    assert abs(cost - expected) < 0.0001


@pytest.mark.asyncio
async def test_unknown_model_returns_zero():
    from app.config import calculate_cost
    cost = calculate_cost("openai", "unknown-model", 1000, 2000)
    assert cost == 0.0


# ─── Crypto ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_encrypt_decrypt():
    from app.crypto import encrypt, decrypt
    original = "sk-secret-api-key-12345"
    encrypted = encrypt(original)
    decrypted = decrypt(encrypted)
    assert decrypted == original


@pytest.mark.asyncio
async def test_key_hashing_deterministic():
    from app.crypto import hash_key
    h1 = hash_key("test-key")
    h2 = hash_key("test-key")
    assert h1 == h2
    h3 = hash_key("different-key")
    assert h1 != h3

