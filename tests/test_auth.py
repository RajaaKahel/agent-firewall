"""Phase 3 auth tests."""

import os
os.environ.setdefault("BCRYPT_ROUNDS", "4")
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.proxy import app
from app.database import init_db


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


# ─── Registration ────────────────────────────────────────────────────────────

class TestRegister:
    def test_register_success(self, client):
        resp = client.post("/auth/register", json={
            "email": "new@example.com",
            "password": "password123",
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["email"] == "new@example.com"
        assert data["plan"] == "free"
        assert "token" in data

    def test_register_duplicate_email(self, client):
        client.post("/auth/register", json={
            "email": "dup@example.com",
            "password": "password123",
        })
        resp = client.post("/auth/register", json={
            "email": "dup@example.com",
            "password": "different",
        })
        assert resp.status_code == 409

    def test_register_missing_fields(self, client):
        resp = client.post("/auth/register", json={"email": "x@x.com"})
        assert resp.status_code == 400

    def test_register_short_password(self, client):
        resp = client.post("/auth/register", json={
            "email": "x@x.com",
            "password": "short",
        })
        assert resp.status_code == 400


# ─── Login ──────────────────────────────────────────────────────────────────

class TestLogin:
    def test_login_success(self, client):
        client.post("/auth/register", json={
            "email": "login@example.com",
            "password": "password123",
        })
        resp = client.post("/auth/login", json={
            "email": "login@example.com",
            "password": "password123",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["email"] == "login@example.com"
        assert "token" in data

    def test_login_wrong_password(self, client):
        client.post("/auth/register", json={
            "email": "wrong@example.com",
            "password": "correct",
        })
        resp = client.post("/auth/login", json={
            "email": "wrong@example.com",
            "password": "wrong",
        })
        assert resp.status_code == 401

    def test_login_nonexistent(self, client):
        resp = client.post("/auth/login", json={
            "email": "nope@example.com",
            "password": "password",
        })
        assert resp.status_code == 401

    def test_login_missing_fields(self, client):
        resp = client.post("/auth/login", json={"email": "x@x.com"})
        assert resp.status_code == 400


# ─── Auth Middleware ────────────────────────────────────────────────────────

class TestAuthMiddleware:
    def test_me_endpoint(self, client):
        reg = client.post("/auth/register", json={
            "email": "me@example.com",
            "password": "password123",
        })
        token = reg.json()["token"]

        resp = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        assert resp.json()["email"] == "me@example.com"

    def test_me_missing_token(self, client):
        resp = client.get("/auth/me")
        assert resp.status_code == 401

    def test_me_invalid_token(self, client):
        resp = client.get("/auth/me", headers={"Authorization": "Bearer invalid-token"})
        assert resp.status_code == 401

    def test_mgmt_requires_auth(self, client):
        resp = client.get("/api/agents")
        assert resp.status_code == 401

    def test_mgmt_create_requires_auth(self, client):
        resp = client.post("/api/agents", json={
            "name": "Test", "provider": "openai", "provider_api_key": "sk-x",
            "model": "gpt-4o",
        })
        assert resp.status_code == 401
