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


# ─── Agent CRUD ──────────────────────────────────────────────────────────────

class TestAgentCRUD:
    def test_create_agent(self, client):
        resp = client.post("/api/agents", json={
            "name": "Test Bot",
            "provider": "openai",
            "provider_api_key": "sk-test-123",
            "model": "gpt-4o",
            "budget_total": 10.0,
            "budget_period": "monthly",
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "Test Bot"
        assert data["api_key"].startswith("af-")
        assert data["budget_total"] == 10.0
        assert data["status"] == "active"

    def test_create_agent_missing_fields(self, client):
        resp = client.post("/api/agents", json={"name": "Test"})
        assert resp.status_code == 400

    def test_create_agent_invalid_provider(self, client):
        resp = client.post("/api/agents", json={
            "name": "Test", "provider": "fake-provider", "provider_api_key": "sk-x",
        })
        assert resp.status_code == 400

    def test_list_agents(self, client):
        create_agent("A1", "openai", "sk-1", "gpt-4o", 5.0)
        create_agent("A2", "anthropic", "sk-2", "claude-3-5-sonnet-20241022", 0)
        resp = client.get("/api/agents")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) >= 2
        # No sensitive fields
        for a in data:
            assert "api_key_hash" not in a
            assert "provider_api_key" not in a

    def test_get_agent(self, client):
        agent = create_agent("Get Test", "openai", "sk-x", "gpt-4o")
        resp = client.get(f"/api/agents/{agent['id']}")
        assert resp.status_code == 200
        assert resp.json()["name"] == "Get Test"
        assert "api_key_hash" not in resp.json()

    def test_get_agent_not_found(self, client):
        resp = client.get("/api/agents/nonexistent-id")
        assert resp.status_code == 404

    def test_update_agent_status(self, client):
        agent = create_agent("Pause Test", "openai", "sk-x", "gpt-4o")
        resp = client.patch(f"/api/agents/{agent['id']}", json={"status": "paused"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "paused"

        resp = client.patch(f"/api/agents/{agent['id']}", json={"status": "active"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "active"

    def test_delete_agent(self, client):
        agent = create_agent("Delete Me", "openai", "sk-x", "gpt-4o")
        resp = client.delete(f"/api/agents/{agent['id']}")
        assert resp.status_code == 200
        resp = client.get(f"/api/agents/{agent['id']}")
        assert resp.status_code == 404

    def test_rotate_key(self, client):
        agent = create_agent("Rotate Test", "openai", "sk-x", "gpt-4o")
        old_key = agent["api_key"]
        resp = client.post(f"/api/agents/{agent['id']}/rotate-key")
        assert resp.status_code == 200
        new_key = resp.json()["api_key"]
        assert new_key != old_key
        assert new_key.startswith("af-")


# ─── Usage API ──────────────────────────────────────────────────────────────

class TestUsageAPI:
    def test_usage_summary(self, client):
        create_agent("S1", "openai", "sk-1", "gpt-4o", 5.0)
        resp = client.get("/api/usage/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert "total_spend" in data
        assert "agents_count" in data
        assert "daily_spend" in data
        assert data["agents_count"] >= 1

    def test_agent_usage(self, client):
        agent = create_agent("Usage Test", "openai", "sk-x", "gpt-4o", 10.0)
        resp = client.get(f"/api/agents/{agent['id']}/usage")
        assert resp.status_code == 200
        data = resp.json()
        assert "budget_total" in data
        assert "budget_spent" in data
        assert "budget_remaining" in data

    def test_daily_spend(self, client):
        resp = client.get("/api/usage/daily?days=7")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)


# ─── Alerts ─────────────────────────────────────────────────────────────────

class TestAlerts:
    def test_create_alert(self, client):
        agent = create_agent("Alert Test", "openai", "sk-x", "gpt-4o", 10.0)
        resp = client.post(f"/api/agents/{agent['id']}/alerts", json={
            "threshold_pct": 80,
            "webhook_url": "https://example.com/hook",
        })
        assert resp.status_code == 201
        assert resp.json()["threshold_pct"] == 80

    def test_create_alert_invalid_threshold(self, client):
        agent = create_agent("Alert Bad", "openai", "sk-x", "gpt-4o", 10.0)
        resp = client.post(f"/api/agents/{agent['id']}/alerts", json={
            "threshold_pct": 99,
            "webhook_url": "https://example.com/hook",
        })
        assert resp.status_code == 400

    def test_create_alert_missing_url(self, client):
        agent = create_agent("Alert NoURL", "openai", "sk-x", "gpt-4o", 10.0)
        resp = client.post(f"/api/agents/{agent['id']}/alerts", json={
            "threshold_pct": 50,
        })
        assert resp.status_code == 400


# ─── Dashboard ──────────────────────────────────────────────────────────────

class TestDashboard:
    def test_dashboard_page(self, client):
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "Agent Firewall" in resp.text


# ─── Spend History ──────────────────────────────────────────────────────────

class TestSpendHistory:
    def test_spend_endpoint(self, client):
        agent = create_agent("Spend Test", "openai", "sk-x", "gpt-4o", 10.0)
        resp = client.get(f"/api/agents/{agent['id']}/spend")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

