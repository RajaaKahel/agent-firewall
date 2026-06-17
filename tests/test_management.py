"""Management API tests for Phase 2."""

import os
os.environ.setdefault("BCRYPT_ROUNDS", "4")
import sys
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.proxy import app
from app.database import init_db, create_agent, get_db, get_agent_by_id, delete_agent


class MockHTTPClient:
    def __init__(self, response_data=None, status_code=200):
        self.call_count = 0
        from tests.test_proxy import _openai_response
        if response_data is None:
            response_data = _openai_response()
        self.mock_resp = __import__("unittest.mock").mock.MagicMock()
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


@pytest.fixture(autouse=True)
def test_db(tmp_path):
    old_db = os.environ.get("AGENT_FIREWALL_DB")
    old_key = os.environ.get("AGENT_FIREWALL_ENCRYPTION_KEY")
    os.environ["AGENT_FIREWALL_DB"] = str(tmp_path / "test.db")
    os.environ["AGENT_FIREWALL_ENCRYPTION_KEY"] = "0" * 64
    init_db()
    yield
    if old_db is not None:
        os.environ["AGENT_FIREWALL_DB"] = old_db
    if old_key is not None:
        os.environ["AGENT_FIREWALL_ENCRYPTION_KEY"] = old_key


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def test_user(client):
    """Register a test user and return their token."""
    resp = client.post("/auth/register", json={
        "email": "test@example.com",
        "password": "password123",
    })
    assert resp.status_code == 201
    data = resp.json()
    return {"token": data["token"], **data}


@pytest.fixture
def auth_header(test_user):
    return {"Authorization": f"Bearer {test_user['token']}"}


# ─── Agent CRUD ──────────────────────────────────────────────────────────────

class TestAgentCRUD:
    def test_create_agent(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Test Bot",
            "provider": "openai",
            "provider_api_key": "sk-test-123",
            "model": "gpt-4o",
            "budget_total": 10.0,
            "budget_period": "monthly",
        }, headers=auth_header)
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "Test Bot"
        assert data["api_key"].startswith("af-")
        assert data["budget_total"] == 10.0
        assert data["status"] == "active"

    def test_create_agent_missing_fields(self, client, auth_header):
        resp = client.post("/api/agents", json={"name": "Test"}, headers=auth_header)
        assert resp.status_code == 400

    def test_create_agent_invalid_provider(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Test", "provider": "fake-provider", "provider_api_key": "sk-x",
        }, headers=auth_header)
        assert resp.status_code == 400

    def test_list_agents(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "A1", "provider": "openai", "provider_api_key": "sk-1",
            "model": "gpt-4o", "budget_total": 5.0,
        }, headers=auth_header)
        assert resp.status_code == 201

        resp = client.get("/api/agents", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) >= 1
        for a in data:
            assert "api_key_hash" not in a
            assert "provider_api_key" not in a

    def test_get_agent(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Get Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o",
        }, headers=auth_header)
        assert resp.status_code == 201
        agent_id = resp.json()["id"]

        resp = client.get(f"/api/agents/{agent_id}", headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["name"] == "Get Test"
        assert "api_key_hash" not in resp.json()

    def test_get_agent_not_found(self, client, auth_header):
        resp = client.get("/api/agents/nonexistent-id", headers=auth_header)
        assert resp.status_code == 404

    def test_update_agent_status(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Pause Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o",
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.patch(f"/api/agents/{agent_id}", json={"status": "paused"}, headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["status"] == "paused"

        resp = client.patch(f"/api/agents/{agent_id}", json={"status": "active"}, headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["status"] == "active"

    def test_delete_agent(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Delete Me", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o",
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.delete(f"/api/agents/{agent_id}", headers=auth_header)
        assert resp.status_code == 200
        resp = client.get(f"/api/agents/{agent_id}", headers=auth_header)
        assert resp.status_code == 404

    def test_rotate_key(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Rotate Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o",
        }, headers=auth_header)
        agent_id = resp.json()["id"]
        old_key = None
        # Get the agent's key from DB
        from app.database import get_db
        conn = get_db()
        row = conn.execute("SELECT id FROM agents WHERE id = ?", (agent_id,)).fetchone()
        conn.close()

        resp = client.post(f"/api/agents/{agent_id}/rotate-key", headers=auth_header)
        assert resp.status_code == 200
        new_key = resp.json()["api_key"]
        assert new_key.startswith("af-")


# ─── Usage API ──────────────────────────────────────────────────────────────

class TestUsageAPI:
    def test_usage_summary(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "S1", "provider": "openai", "provider_api_key": "sk-1",
            "model": "gpt-4o", "budget_total": 5.0,
        }, headers=auth_header)
        assert resp.status_code == 201

        resp = client.get("/api/usage/summary", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert "total_spend" in data
        assert "agents_count" in data
        assert "daily_spend" in data
        assert data["agents_count"] >= 1

    def test_agent_usage(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Usage Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o", "budget_total": 10.0,
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.get(f"/api/agents/{agent_id}/usage", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert "budget_total" in data
        assert "budget_spent" in data
        assert "budget_remaining" in data

    def test_daily_spend(self, client, auth_header):
        resp = client.get("/api/usage/daily?days=7", headers=auth_header)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)


# ─── Alerts ─────────────────────────────────────────────────────────────────

class TestAlerts:
    def test_create_alert(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Alert Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o", "budget_total": 10.0,
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.post(f"/api/agents/{agent_id}/alerts", json={
            "threshold_pct": 80,
            "webhook_url": "https://example.com/hook",
        }, headers=auth_header)
        assert resp.status_code == 201
        assert resp.json()["threshold_pct"] == 80

    def test_create_alert_invalid_threshold(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Alert Bad", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o", "budget_total": 10.0,
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.post(f"/api/agents/{agent_id}/alerts", json={
            "threshold_pct": 99,
            "webhook_url": "https://example.com/hook",
        }, headers=auth_header)
        assert resp.status_code == 400

    def test_create_alert_missing_url(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Alert NoURL", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o", "budget_total": 10.0,
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.post(f"/api/agents/{agent_id}/alerts", json={
            "threshold_pct": 50,
        }, headers=auth_header)
        assert resp.status_code == 400

    def test_create_email_alert(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Email Alert", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o", "budget_total": 10.0,
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.post(f"/api/agents/{agent_id}/alerts", json={
            "threshold_pct": 80,
            "channel": "email",
            "channel_config": {"email": "user@example.com"},
        }, headers=auth_header)
        assert resp.status_code == 201
        assert resp.json()["channel"] == "email"


# ─── Dashboard ──────────────────────────────────────────────────────────────

class TestDashboard:
    def test_dashboard_page(self, client):
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "Agent Firewall" in resp.text


# ─── Spend History ──────────────────────────────────────────────────────────

class TestSpendHistory:
    def test_spend_endpoint(self, client, auth_header):
        resp = client.post("/api/agents", json={
            "name": "Spend Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o", "budget_total": 10.0,
        }, headers=auth_header)
        agent_id = resp.json()["id"]

        resp = client.get(f"/api/agents/{agent_id}/spend", headers=auth_header)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)


# ─── Multi-tenant Isolation ─────────────────────────────────────────────────

class TestMultiTenant:
    def test_users_cannot_see_each_other_agents(self, client):
        # User A
        resp_a = client.post("/auth/register", json={
            "email": "a@example.com", "password": "password123",
        })
        token_a = resp_a.json()["token"]

        # User B
        resp_b = client.post("/auth/register", json={
            "email": "b@example.com", "password": "password123",
        })
        token_b = resp_b.json()["token"]

        # User A creates an agent
        resp = client.post("/api/agents", json={
            "name": "A's Agent", "provider": "openai", "provider_api_key": "sk-a",
            "model": "gpt-4o",
        }, headers={"Authorization": f"Bearer {token_a}"})
        assert resp.status_code == 201
        agent_id = resp.json()["id"]

        # User B cannot see A's agent
        resp = client.get(f"/api/agents/{agent_id}", headers={"Authorization": f"Bearer {token_b}"})
        assert resp.status_code == 404

        # User B sees empty list
        resp = client.get("/api/agents", headers={"Authorization": f"Bearer {token_b}"})
        assert resp.status_code == 200
        assert len(resp.json()) == 0

    def test_free_plan_agent_limit(self, client):
        """Free plan allows 3 agents max."""
        resp = client.post("/auth/register", json={
            "email": "limited@example.com", "password": "password123",
        })
        token = resp.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        for i in range(3):
            resp = client.post("/api/agents", json={
                "name": f"Agent {i}", "provider": "openai", "provider_api_key": f"sk-{i}",
                "model": "gpt-4o", "budget_total": 5.0,
            }, headers=headers)
            assert resp.status_code == 201, f"Agent {i} creation failed: {resp.text}"

        # 4th agent should be rejected
        resp = client.post("/api/agents", json={
            "name": "Agent 3", "provider": "openai", "provider_api_key": "sk-3",
            "model": "gpt-4o", "budget_total": 5.0,
        }, headers=headers)
        assert resp.status_code == 403
        assert "maximum 3 agents" in resp.json()["detail"]
