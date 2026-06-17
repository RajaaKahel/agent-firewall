"""
Integration tests for Agent Firewall.

Tests budget enforcement, kill-switch, auth, and usage tracking.
Uses mocked upstream provider — no real API keys needed.
"""

import os
os.environ.setdefault("BCRYPT_ROUNDS", "4")
import sys
from unittest.mock import patch, AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.proxy import app
from app.database import (
    init_db,
    create_agent,
    get_db,
    get_agent_usage,
)


def _openai_response(prompt_tokens=50, completion_tokens=100):
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": "gpt-4o",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hello, I'm a test response."},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


class MockHTTPClient:
    """Mock httpx.AsyncClient with call tracking."""

    def __init__(self, response_data=None, status_code=200):
        self.call_count = 0
        if response_data is None:
            response_data = _openai_response()
        self.mock_resp = MagicMock()
        self.mock_resp.status_code = status_code
        self.mock_resp.json = MagicMock(return_value=response_data)
        self.mock_resp.text = str(response_data)

    async def post(self, *args, **kwargs):
        self.call_count += 1
        return self.mock_resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


# ─── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def test_db(tmp_path):
    old_db = os.environ.get("AGENT_FIREWALL_DB")
    old_key = os.environ.get("AGENT_FIREWALL_ENCRYPTION_KEY")
    db_path = str(tmp_path / "test.db")
    os.environ["AGENT_FIREWALL_DB"] = db_path
    os.environ["AGENT_FIREWALL_ENCRYPTION_KEY"] = "0" * 64
    init_db()
    yield
    if old_db is not None:
        os.environ["AGENT_FIREWALL_DB"] = old_db
    if old_key is not None:
        os.environ["AGENT_FIREWALL_ENCRYPTION_KEY"] = old_key
    for f in tmp_path.glob("*.db*"):
        f.unlink(missing_ok=True)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def openai_agent():
    return create_agent(
        name="Test Agent",
        provider="openai",
        provider_api_key="sk-test-key",
        model="gpt-4o",
        budget_total=1.0,
        budget_period="forever",
    )


@pytest.fixture
def unlimited_agent():
    return create_agent(
        name="Unlimited Agent",
        provider="openai",
        provider_api_key="sk-test-key",
        model="gpt-4o-mini",
        budget_total=0,
        budget_period="forever",
    )


# ─── Auth Tests ────────────────────────────────────────────────────────────

class TestAuth:
    def test_missing_api_key(self, client):
        resp = client.post("/v1/chat/completions", json={"messages": []})
        assert resp.status_code == 401

    def test_invalid_api_key(self, client):
        resp = client.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer af-totally-invalid"},
            json={"messages": []},
        )
        assert resp.status_code == 401

    def test_valid_auth_reaches_upstream(self, client, openai_agent):
        mock = MockHTTPClient(_openai_response())
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "test"}]},
            )
        assert resp.status_code == 200
        assert mock.call_count == 1


# ─── Budget Enforcement ────────────────────────────────────────────────────

class TestBudgetEnforcement:
    def test_request_allowed_within_budget(self, client, openai_agent):
        mock = MockHTTPClient(_openai_response(prompt_tokens=10, completion_tokens=20))
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "Hello"}]},
            )
        assert resp.status_code == 200
        assert mock.call_count == 1

    def test_budget_exceeded_returns_429(self, client, openai_agent):
        conn = get_db()
        conn.execute("UPDATE agents SET budget_spent = 999 WHERE id = ?", (openai_agent["id"],))
        conn.commit()
        conn.close()

        mock = MockHTTPClient()
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "test"}]},
            )
        # Upstream must NOT be called
        assert mock.call_count == 0
        assert resp.status_code == 429
        detail = resp.json().get("detail", resp.json())
        assert "budget_exceeded" in str(detail)

    def test_unlimited_agent_never_blocked(self, client, unlimited_agent):
        mock = MockHTTPClient(_openai_response())
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {unlimited_agent['api_key']}"},
                json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "test"}]},
            )
        assert resp.status_code == 200

    def test_paused_agent_blocked(self, client, openai_agent):
        conn = get_db()
        conn.execute("UPDATE agents SET status = 'paused' WHERE id = ?", (openai_agent["id"],))
        conn.commit()
        conn.close()

        mock = MockHTTPClient()
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "test"}]},
            )
        assert mock.call_count == 0
        assert resp.status_code == 429


# ─── Usage Tracking ────────────────────────────────────────────────────────

class TestUsageTracking:
    def test_spend_recorded_after_request(self, client, openai_agent):
        mock = MockHTTPClient(_openai_response(prompt_tokens=100, completion_tokens=200))
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "test"}]},
            )

        usage = get_agent_usage(openai_agent["id"])
        assert usage["total_requests"] == 1
        assert usage["total_spend"] > 0

    def test_usage_endpoint_returns_data(self, client, openai_agent):
        resp = client.get(
            "/v1/usage",
            headers={"Authorization": f"Bearer {openai_agent['api_key']}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "budget_total" in body
        assert "budget_spent" in body
        assert "budget_remaining" in body


# ─── Cost Calculation ──────────────────────────────────────────────────────

class TestCostCalculation:
    def test_openai_cost_calculation(self):
        from app.pricing import calculate_cost
        cost = calculate_cost("gpt-4o", "openai", 1000, 2000)
        expected = (1000 * 2.50 + 2000 * 10.00) / 1_000_000
        assert abs(cost - expected) < 0.0001

    def test_anthropic_cost_calculation(self):
        from app.pricing import calculate_cost
        cost = calculate_cost("claude-3-5-sonnet-20241022", "anthropic", 1000, 2000)
        expected = (1000 * 3.00 + 2000 * 15.00) / 1_000_000
        assert abs(cost - expected) < 0.0001

    def test_unknown_model_uses_default(self):
        from app.pricing import calculate_cost
        cost = calculate_cost("some-future-model", "openai", 1000, 1000)
        expected = (1000 * 3.00 + 1000 * 15.00) / 1_000_000
        assert abs(cost - expected) < 0.0001


# ─── Health & Compatibility ────────────────────────────────────────────────

class TestHealth:
    def test_health_endpoint(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.json()["service"] == "Agent Firewall"

    def test_models_endpoint(self, client):
        resp = client.get("/v1/models")
        assert resp.status_code == 200
        assert resp.json()["object"] == "list"
        assert len(resp.json()["data"]) > 0


# ─── Encryption ────────────────────────────────────────────────────────────

class TestEncryption:
    def test_encrypt_decrypt_roundtrip(self):
        from app.database import encrypt, decrypt
        encrypted = encrypt("sk-test-key")
        assert decrypt(encrypted) == "sk-test-key"

    def test_agent_storage_encrypts_provider_key(self, client, openai_agent):
        conn = get_db()
        row = conn.execute(
            "SELECT provider_api_key FROM agents WHERE id = ?",
            (openai_agent["id"],),
        ).fetchone()
        conn.close()
        stored = row["provider_api_key"]
        assert "sk-test" not in stored
        assert all(c in "0123456789abcdef" for c in stored)


# ─── Kill-Switch Integration Test ──────────────────────────────────────────

class TestKillSwitch:
    """End-to-end: send requests until budget exhausted, verify hard stop."""

    def test_budget_exhaustion_kills_requests(self, client):
        agent = create_agent(
            name="Kill Switch Test",
            provider="openai",
            provider_api_key="sk-test-key",
            model="gpt-4o",
            budget_total=0.001,  # Tiny budget
            budget_period="forever",
        )

        mock = MockHTTPClient(_openai_response(prompt_tokens=100, completion_tokens=200))

        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            # Request 1: should succeed (within budget)
            resp1 = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]},
            )
            assert resp1.status_code == 200

            # Request 2: budget exceeded after first request → hard stop
            resp2 = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {agent['api_key']}"},
                json={"model": "gpt-4o", "messages": [{"role": "user", "content": "again"}]},
            )
            assert resp2.status_code == 429

        # Only 1 upstream call should have happened
        assert mock.call_count == 1



# ─── Gemini Provider Tests ─────────────────────────────────────────────────

def _gemini_response(prompt_tokens=50, completion_tokens=100):
    return {
        "candidates": [{
            "content": {
                "parts": [{"text": "Hello from Gemini!"}]
            },
            "finishReason": "STOP",
        }],
        "usageMetadata": {
            "promptTokenCount": prompt_tokens,
            "candidatesTokenCount": completion_tokens,
            "totalTokenCount": prompt_tokens + completion_tokens,
        },
        "modelVersion": "gemini-2.5-pro",
    }


@pytest.fixture
def gemini_agent():
    return create_agent(
        name="Gemini Agent",
        provider="google",
        provider_api_key="AIza-test-key",
        model="gemini-2.5-pro",
        budget_total=1.0,
        budget_period="forever",
    )


class TestGeminiProvider:
    def test_gemini_agent_creation(self, client):
        # Register user for auth
        reg = client.post("/auth/register", json={
            "email": "gemini-test@example.com",
            "password": "password123",
        })
        token = reg.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        resp = client.post("/api/agents", json={
            "name": "Gemini Bot",
            "provider": "google",
            "provider_api_key": "AIza-test-123",
            "model": "gemini-2.5-pro",
            "budget_total": 5.0,
        }, headers=headers)
        assert resp.status_code == 201
        assert resp.json()["provider"] == "google"

    def test_gemini_request_converted(self, client, gemini_agent):
        mock = MockHTTPClient(_gemini_response())
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {gemini_agent['api_key']}"},
                json={"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "hello"}]},
            )
        assert resp.status_code == 200
        assert mock.call_count == 1
        data = resp.json()
        assert data["object"] == "chat.completion"
        assert "Gemini" in data["choices"][0]["message"]["content"]

    def test_gemini_budget_enforcement(self, client, gemini_agent):
        conn = get_db()
        conn.execute("UPDATE agents SET budget_spent = 999 WHERE id = ?", (gemini_agent["id"],))
        conn.commit()
        conn.close()

        mock = MockHTTPClient()
        with patch("app.proxy.httpx.AsyncClient", return_value=mock):
            resp = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {gemini_agent['api_key']}"},
                json={"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "test"}]},
            )
        assert mock.call_count == 0
        assert resp.status_code == 429

    def test_gemini_cost_calculation(self):
        from app.pricing import calculate_cost
        cost = calculate_cost("gemini-2.5-pro", "google", 1000, 2000)
        expected = (1000 * 1.25 + 2000 * 5.00) / 1_000_000
        assert abs(cost - expected) < 0.0001

    def test_gemini_models_listed(self, client):
        resp = client.get("/v1/models")
        assert resp.status_code == 200
        models = resp.json()["data"]
        model_ids = [m["id"] for m in models]
        assert any("gemini" in m for m in model_ids)
