"""SQLite database layer with encryption support for provider API keys."""

import sqlite3
import os
import uuid
import datetime
from typing import Optional

import bcrypt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DB_PATH = os.environ.get("AGENT_FIREWALL_DB", "agent_firewall.db")
ENCRYPTION_KEY_ENV = "AGENT_FIREWALL_ENCRYPTION_KEY"


def _get_encryption_key() -> bytes:
    """Get or generate a 256-bit encryption key from environment."""
    key_hex = os.environ.get(ENCRYPTION_KEY_ENV)
    if key_hex:
        return bytes.fromhex(key_hex)
    key = AESGCM.generate_key(bit_length=256)
    print(
        f"WARNING: No {ENCRYPTION_KEY_ENV} set. Generated ephemeral key. "
        "Provider keys will NOT survive restarts. Set this env var for production."
    )
    return key


def encrypt(value: str) -> str:
    """Encrypt a value with AES-256-GCM. Returns hex string."""
    if not value:
        return ""
    key = _get_encryption_key()
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    ct = aesgcm.encrypt(nonce, value.encode("utf-8"), None)
    return (nonce + ct).hex()


def decrypt(value: str) -> str:
    """Decrypt a hex-encoded AES-256-GCM value."""
    if not value:
        return ""
    key = _get_encryption_key()
    aesgcm = AESGCM(key)
    data = bytes.fromhex(value)
    nonce = data[:12]
    ct = data[12:]
    return aesgcm.decrypt(nonce, ct, None).decode("utf-8")


def hash_key(plaintext: str) -> str:
    """Hash an API key with bcrypt for authentication lookup."""
    rounds = int(os.environ.get("BCRYPT_ROUNDS", 12))
    return bcrypt.hashpw(plaintext.encode("utf-8"), bcrypt.gensalt(rounds=rounds)).decode("utf-8")


def verify_key(plaintext: str, hashed: str) -> bool:
    """Verify a plaintext key against a bcrypt hash."""
    try:
        return bcrypt.checkpw(plaintext.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def get_db() -> sqlite3.Connection:
    """Get a database connection with WAL mode for concurrent reads."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


_AGENTS_TABLE_SQL = """
        CREATE TABLE agents (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            api_key_hash TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL CHECK(provider IN ('openai', 'anthropic', 'google')),
            provider_api_key TEXT NOT NULL,
            model TEXT NOT NULL,
            budget_total REAL NOT NULL DEFAULT 0,
            budget_spent REAL NOT NULL DEFAULT 0,
            budget_period TEXT NOT NULL DEFAULT 'forever'
                CHECK(budget_period IN ('daily', 'weekly', 'monthly', 'forever')),
            budget_resets_at TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'paused', 'exceeded')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
"""


def _migrate_agents_table(conn: sqlite3.Connection) -> None:
    """Migrate agents table if it has old provider constraint (missing 'google')."""
    # Clean up any stale agents_old from interrupted migrations
    conn.execute("DROP TABLE IF EXISTS agents_old")
    cursor = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='agents'")
    row = cursor.fetchone()
    if not row:
        return
    sql = row[0]
    if "'google'" in sql:
        return  # Already has google
    # Migrate: recreate table with new constraint
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("ALTER TABLE agents RENAME TO agents_old")
    conn.executescript(_AGENTS_TABLE_SQL)
    conn.execute("INSERT INTO agents SELECT * FROM agents_old")
    conn.execute("DROP TABLE agents_old")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.commit()


def init_db() -> None:
    """Create tables if they don't exist, and migrate if needed."""
    conn = get_db()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS agents (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            api_key_hash TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL CHECK(provider IN ('openai', 'anthropic', 'google')),
            provider_api_key TEXT NOT NULL,
            model TEXT NOT NULL,
            budget_total REAL NOT NULL DEFAULT 0,
            budget_spent REAL NOT NULL DEFAULT 0,
            budget_period TEXT NOT NULL DEFAULT 'forever'
                CHECK(budget_period IN ('daily', 'weekly', 'monthly', 'forever')),
            budget_resets_at TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'paused', 'exceeded')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS spend_events (
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt_tokens INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0,
            timestamp TEXT NOT NULL DEFAULT (datetime('now')),
            provider TEXT NOT NULL,
            FOREIGN KEY (agent_id) REFERENCES agents(id)
        );

        CREATE TABLE IF NOT EXISTS alerts (
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            threshold_pct INTEGER NOT NULL CHECK(threshold_pct IN (50, 80, 100)),
            webhook_url TEXT NOT NULL,
            fired BOOLEAN NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_spend_agent ON spend_events(agent_id);
        CREATE INDEX IF NOT EXISTS idx_spend_time ON spend_events(timestamp);
        """
    )
    # Migrate existing tables that may have old constraints
    _migrate_agents_table(conn)
    conn.commit()
    conn.close()


def create_agent(
    name: str,
    provider: str,
    provider_api_key: str,
    model: str,
    budget_total: float = 0,
    budget_period: str = "forever",
) -> dict:
    """Create a new agent with a generated API key. Returns agent dict."""
    agent_id = str(uuid.uuid4())
    api_key = f"af-{uuid.uuid4().hex[:24]}"
    key_hash = hash_key(api_key)
    encrypted_provider_key = encrypt(provider_api_key)

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    resets_at = _compute_reset(budget_period, now)

    conn = get_db()
    conn.execute(
        """
        INSERT INTO agents (id, name, api_key_hash, provider, provider_api_key,
                           model, budget_total, budget_period, budget_resets_at, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            agent_id, name, key_hash, provider, encrypted_provider_key,
            model, budget_total, budget_period, resets_at, now, now,
        ),
    )
    conn.commit()
    conn.close()

    return {
        "id": agent_id,
        "name": name,
        "api_key": api_key,
        "provider": provider,
        "model": model,
        "budget_total": budget_total,
        "budget_spent": 0,
        "budget_period": budget_period,
        "status": "active",
    }


def lookup_agent(api_key: str) -> Optional[dict]:
    """Look up an agent by their API key (exact hash match)."""
    conn = get_db()
    row = conn.execute("SELECT * FROM agents WHERE api_key_hash = ?", (api_key,)).fetchone()
    conn.close()
    return dict(row) if row else None


def find_agent_by_hash(api_key: str) -> Optional[dict]:
    """Find agent by trying to verify the key against stored hashes."""
    conn = get_db()
    rows = conn.execute("SELECT * FROM agents").fetchall()
    conn.close()

    for row in rows:
        agent = dict(row)
        if verify_key(api_key, agent["api_key_hash"]):
            return agent
    return None


def get_agent_by_id(agent_id: str) -> Optional[dict]:
    """Get an agent by ID."""
    conn = get_db()
    row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def record_spend(
    agent_id: str,
    model: str,
    provider: str,
    prompt_tokens: int,
    completion_tokens: int,
    cost_usd: float,
) -> None:
    """Record a spend event and update agent's budget_spent."""
    conn = get_db()
    conn.execute(
        """
        INSERT INTO spend_events (id, agent_id, model, prompt_tokens, completion_tokens, cost_usd, provider)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (str(uuid.uuid4()), agent_id, model, provider, prompt_tokens, completion_tokens, cost_usd),
    )
    conn.execute(
        "UPDATE agents SET budget_spent = budget_spent + ?, updated_at = datetime('now') WHERE id = ?",
        (cost_usd, agent_id),
    )
    conn.commit()
    conn.close()


def check_and_reset_budget(agent: dict) -> dict:
    """Check if the agent's budget period has expired and reset if needed."""
    if agent["budget_period"] == "forever":
        return agent

    resets_at = agent.get("budget_resets_at")
    if not resets_at:
        return agent

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    if now >= resets_at:
        conn = get_db()
        new_reset = _compute_reset(agent["budget_period"], now)
        conn.execute(
            """
            UPDATE agents SET budget_spent = 0, budget_resets_at = ?, status = 'active', updated_at = datetime('now')
            WHERE id = ?
            """,
            (new_reset, agent["id"]),
        )
        conn.commit()
        conn.close()
        agent["budget_spent"] = 0
        agent["budget_resets_at"] = new_reset
        agent["status"] = "active"
        reset_alerts_for_agent(agent["id"])

    return agent


def is_budget_exceeded(agent: dict) -> bool:
    """Check if the agent has exceeded their budget for the current period."""
    if agent["status"] == "exceeded":
        return True
    if agent["budget_total"] <= 0:
        return False
    return agent["budget_spent"] >= agent["budget_total"]


def set_budget_exceeded(agent_id: str) -> None:
    """Mark an agent as having exceeded their budget."""
    conn = get_db()
    conn.execute(
        "UPDATE agents SET status = 'exceeded', updated_at = datetime('now') WHERE id = ?",
        (agent_id,),
    )
    conn.commit()
    conn.close()


def list_agents() -> list[dict]:
    """List all agents (without sensitive fields)."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT id, name, provider, model, budget_total, budget_spent, budget_period,
               budget_resets_at, status, created_at, updated_at
        FROM agents ORDER BY created_at DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_agent_budget(agent_id: str, budget_total: float, budget_period: str = "forever") -> Optional[dict]:
    """Update an agent's budget. Resets spend when period changes."""
    agent = get_agent_by_id(agent_id)
    if not agent:
        return None

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    resets_at = _compute_reset(budget_period, now) if budget_period != "forever" else None

    conn = get_db()
    conn.execute(
        """
        UPDATE agents SET budget_total = ?, budget_period = ?, budget_spent = 0,
            budget_resets_at = ?, status = 'active', updated_at = datetime('now')
        WHERE id = ?
        """,
        (budget_total, budget_period, resets_at, agent_id),
    )
    conn.commit()
    conn.close()
    return get_agent_by_id(agent_id)


def delete_agent(agent_id: str) -> bool:
    """Delete an agent and all their spend events."""
    conn = get_db()
    conn.execute("DELETE FROM spend_events WHERE agent_id = ?", (agent_id,))
    result = conn.execute("DELETE FROM agents WHERE id = ?", (agent_id,)).rowcount
    conn.commit()
    conn.close()
    return result > 0


def rotate_agent_key(agent_id: str) -> Optional[dict]:
    """Rotate an agent's API key. Old key becomes invalid immediately."""
    agent = get_agent_by_id(agent_id)
    if not agent:
        return None

    new_key = f"af-{uuid.uuid4().hex[:24]}"
    new_hash = hash_key(new_key)

    conn = get_db()
    conn.execute(
        "UPDATE agents SET api_key_hash = ?, updated_at = datetime('now') WHERE id = ?",
        (new_hash, agent_id),
    )
    conn.commit()
    conn.close()
    return {"id": agent_id, "name": agent["name"], "api_key": new_key}


def get_agent_usage(agent_id: str) -> dict:
    """Get usage stats for an agent."""
    conn = get_db()
    agent = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
    if not agent:
        conn.close()
        return None

    total_spend = conn.execute(
        "SELECT SUM(cost_usd) as total FROM spend_events WHERE agent_id = ?",
        (agent_id,),
    ).fetchone()["total"] or 0

    total_requests = conn.execute(
        "SELECT COUNT(*) as cnt FROM spend_events WHERE agent_id = ?",
        (agent_id,),
    ).fetchone()["cnt"]

    recent = conn.execute(
        """
        SELECT model, prompt_tokens, completion_tokens, cost_usd, timestamp, provider
        FROM spend_events WHERE agent_id = ? ORDER BY timestamp DESC LIMIT 20
        """,
        (agent_id,),
    ).fetchall()

    conn.close()
    return {
        "agent": dict(agent),
        "total_spend": total_spend,
        "total_requests": total_requests,
        "recent_events": [dict(r) for r in recent],
    }


def get_spend_events(agent_id: str, limit: int = 100) -> list[dict]:
    """Get recent spend events for an agent."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT id, agent_id, model, prompt_tokens, completion_tokens, cost_usd, timestamp, provider
        FROM spend_events WHERE agent_id = ? ORDER BY timestamp DESC LIMIT ?
        """,
        (agent_id, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_total_spend() -> float:
    """Get total spend across all agents."""
    conn = get_db()
    row = conn.execute("SELECT SUM(cost_usd) as total FROM spend_events").fetchone()
    conn.close()
    return (row["total"] or 0) if row else 0


def get_daily_spend(days: int = 30) -> list[dict]:
    """Get daily spend breakdown for the last N days."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT date(timestamp) as day, SUM(cost_usd) as total, COUNT(*) as requests
        FROM spend_events
        WHERE timestamp >= date('now', '-' || ? || ' days')
        GROUP BY day ORDER BY day DESC
        """,
        (days,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _compute_reset(period: str, from_iso: str) -> str:
    """Compute the next budget reset datetime based on period."""
    dt = datetime.datetime.fromisoformat(from_iso)
    if period == "daily":
        dt = dt.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1)
    elif period == "weekly":
        days_ahead = 7 - dt.weekday()
        dt = dt.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=days_ahead)
    elif period == "monthly":
        if dt.month == 12:
            dt = dt.replace(year=dt.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            dt = dt.replace(month=dt.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return dt.isoformat()


# ─── Webhook Alerts ──────────────────────────────────────────────────────────


def create_alert(agent_id: str, threshold_pct: int, webhook_url: str) -> dict:
    """Create a budget alert for an agent."""
    alert_id = str(uuid.uuid4())
    conn = get_db()
    conn.execute(
        "INSERT INTO alerts (id, agent_id, threshold_pct, webhook_url) VALUES (?, ?, ?, ?)",
        (alert_id, agent_id, threshold_pct, webhook_url),
    )
    conn.commit()
    conn.close()
    return {"id": alert_id, "agent_id": agent_id, "threshold_pct": threshold_pct}


def check_budget_alerts(agent: dict) -> list[dict]:
    """Check which alert thresholds have been crossed. Returns list of alert dicts to fire."""
    if agent["budget_total"] <= 0:
        return []

    pct = (agent["budget_spent"] / agent["budget_total"]) * 100
    triggered = []

    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM alerts WHERE agent_id = ? AND fired = 0",
        (agent["id"],),
    ).fetchall()
    conn.close()

    for row in rows:
        alert = dict(row)
        if pct >= alert["threshold_pct"]:
            triggered.append(alert)
            conn = get_db()
            conn.execute("UPDATE alerts SET fired = 1 WHERE id = ?", (alert["id"],))
            conn.commit()
            conn.close()

    return triggered


def reset_alerts_for_agent(agent_id: str) -> None:
    """Reset all alerts for an agent (called when budget resets)."""
    conn = get_db()
    conn.execute("UPDATE alerts SET fired = 0 WHERE agent_id = ?", (agent_id,))
    conn.commit()
    conn.close()
