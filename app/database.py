"""SQLite database layer with encryption support for provider API keys."""

import sqlite3
import os
import uuid
import datetime
import hashlib
import secrets
import hmac
from typing import Optional

import bcrypt
import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DB_PATH = "agent_firewall.db"  # Default; overridden by env var at runtime
ENCRYPTION_KEY_ENV = "AGENT_FIREWALL_ENCRYPTION_KEY"
JWT_SECRET_ENV = "AGENT_FIREWALL_JWT_SECRET"
JWT_ALGORITHM = "HS256"
JWT_EXPIRY_HOURS = 168  # 1 week


# ─── Encryption ────────────────────────────────────────────────────────────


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


_JWT_SECRET_CACHE: str | None = None


def _get_jwt_secret() -> str:
    """Get or generate a JWT secret from environment."""
    global _JWT_SECRET_CACHE
    if _JWT_SECRET_CACHE:
        return _JWT_SECRET_CACHE
    secret = os.environ.get(JWT_SECRET_ENV)
    if not secret:
        secret = secrets.token_hex(32)
        print(
            f"WARNING: No {JWT_SECRET_ENV} set. Generated ephemeral JWT secret. "
            "Tokens will NOT survive restarts. Set this env var for production."
        )
    _JWT_SECRET_CACHE = secret
    return secret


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


def hash_password(plaintext: str) -> str:
    """Hash a user password with bcrypt."""
    rounds = int(os.environ.get("BCRYPT_ROUNDS", 12))
    return bcrypt.hashpw(plaintext.encode("utf-8"), bcrypt.gensalt(rounds=rounds)).decode("utf-8")


def verify_password(plaintext: str, hashed: str) -> bool:
    """Verify a plaintext password against a bcrypt hash."""
    try:
        return bcrypt.checkpw(plaintext.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ─── JWT ────────────────────────────────────────────────────────────────────


def create_jwt(user_id: str, email: str) -> str:
    """Create a JWT token for a user."""
    secret = _get_jwt_secret()
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "user_id": user_id,
        "email": email,
        "iat": now,
        "exp": now + datetime.timedelta(hours=JWT_EXPIRY_HOURS),
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def decode_jwt(token: str) -> Optional[dict]:
    """Decode and validate a JWT token. Returns payload or None."""
    try:
        secret = _get_jwt_secret()
        return jwt.decode(token, secret, algorithms=[JWT_ALGORITHM])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


# ─── DB Connection ─────────────────────────────────────────────────────────


def get_db() -> sqlite3.Connection:
    """Get a database connection with WAL mode for concurrent reads."""
    db_path = os.environ.get("AGENT_FIREWALL_DB", DB_PATH)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


# ─── Schema Definitions ────────────────────────────────────────────────────


_AGENTS_TABLE_SQL = """
        CREATE TABLE agents (
            id TEXT PRIMARY KEY,
            owner_id TEXT,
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
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE SET NULL
        )
"""

_USERS_TABLE_SQL = """
        CREATE TABLE users (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            plan TEXT NOT NULL DEFAULT 'free'
                CHECK(plan IN ('free', 'pro', 'team')),
            stripe_customer_id TEXT,
            stripe_subscription_id TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
"""

_SPEND_EVENTS_TABLE_SQL = """
        CREATE TABLE spend_events (
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt_tokens INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0,
            timestamp TEXT NOT NULL DEFAULT (datetime('now')),
            provider TEXT NOT NULL,
            FOREIGN KEY (agent_id) REFERENCES agents(id)
        )
"""

_ALERTS_TABLE_SQL = """
        CREATE TABLE alerts (
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            threshold_pct INTEGER NOT NULL CHECK(threshold_pct IN (50, 80, 100)),
            channel TEXT NOT NULL DEFAULT 'webhook'
                CHECK(channel IN ('webhook', 'email', 'slack')),
            channel_config TEXT NOT NULL DEFAULT '{}',
            webhook_url TEXT,
            fired BOOLEAN NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
        )
"""


# ─── Migration ─────────────────────────────────────────────────────────────


def _migrate_db(conn: sqlite3.Connection) -> None:
    """Run all needed migrations on the database."""
    tables = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}

    # Migration 1: Create users table (new in Phase 3)
    if "users" not in tables:
        conn.executescript(_USERS_TABLE_SQL)

    # Migration 2: Add owner_id to agents table
    if "agents" in tables:
        cursor = conn.execute(
            "PRAGMA table_info(agents)"
        )
        cols = {row["name"] for row in cursor.fetchall()}
        if "owner_id" not in cols:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("ALTER TABLE agents RENAME TO agents_old")
            conn.executescript(_AGENTS_TABLE_SQL)
            # Copy old data
            conn.execute("""
                INSERT INTO agents (id, name, api_key_hash, provider, provider_api_key,
                    model, budget_total, budget_spent, budget_period, budget_resets_at,
                    status, created_at, updated_at)
                SELECT id, name, api_key_hash, provider, provider_api_key,
                    model, budget_total, budget_spent, budget_period, budget_resets_at,
                    status, created_at, updated_at
                FROM agents_old
            """)
            conn.execute("DROP TABLE agents_old")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.commit()

    # Migration 3: Update agents provider constraint if missing 'google'
    if "agents" in tables:
        cursor = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='agents'"
        )
        row = cursor.fetchone()
        if row and "'google'" not in (row[0] or ""):
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("ALTER TABLE agents RENAME TO agents_old")
            conn.executescript(_AGENTS_TABLE_SQL)
            conn.execute("INSERT INTO agents SELECT * FROM agents_old")
            conn.execute("DROP TABLE agents_old")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.commit()

    # Migration 4: Add channel fields to alerts table
    if "alerts" in tables:
        cursor = conn.execute(
            "PRAGMA table_info(alerts)"
        )
        cols = {row["name"] for row in cursor.fetchall()}
        if "channel" not in cols:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("ALTER TABLE alerts RENAME TO alerts_old")
            conn.executescript(_ALERTS_TABLE_SQL)
            conn.execute("""
                INSERT INTO alerts (id, agent_id, threshold_pct, channel, channel_config,
                    webhook_url, fired, created_at)
                SELECT id, agent_id, threshold_pct, 'webhook', '{}',
                    webhook_url, fired, created_at
                FROM alerts_old
            """)
            conn.execute("DROP TABLE alerts_old")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.commit()


def init_db() -> None:
    """Create tables if they don't exist, and migrate if needed."""
    conn = get_db()

    # Create all tables if not exist
    for sql in [_USERS_TABLE_SQL, _AGENTS_TABLE_SQL, _SPEND_EVENTS_TABLE_SQL, _ALERTS_TABLE_SQL]:
        safe_sql = sql.replace('CREATE TABLE', 'CREATE TABLE IF NOT EXISTS', 1)
        conn.executescript(safe_sql)

    # Create indexes
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spend_agent ON spend_events(agent_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spend_time ON spend_events(timestamp)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_agents_owner ON agents(owner_id)")

    # Run migrations for existing databases
    _migrate_db(conn)

    conn.commit()
    conn.close()


# ─── User CRUD ─────────────────────────────────────────────────────────────


def create_user(email: str, password: str) -> Optional[dict]:
    """Create a new user. Returns user dict or None if email exists."""
    conn = get_db()
    existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing:
        conn.close()
        return None

    user_id = str(uuid.uuid4())
    pw_hash = hash_password(password)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    conn.execute(
        "INSERT INTO users (id, email, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, email, pw_hash, now, now),
    )
    conn.commit()
    conn.close()

    return {
        "id": user_id,
        "email": email,
        "plan": "free",
        "created_at": now,
    }


def authenticate_user(email: str, password: str) -> Optional[dict]:
    """Authenticate user by email/password. Returns user dict + JWT or None."""
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    conn.close()

    if not row:
        return None

    user = dict(row)
    if not verify_password(password, user["password_hash"]):
        return None

    token = create_jwt(user["id"], user["email"])
    return {
        "id": user["id"],
        "email": user["email"],
        "plan": user["plan"],
        "token": token,
    }


def get_user_by_id(user_id: str) -> Optional[dict]:
    """Get user by ID (without password_hash)."""
    conn = get_db()
    row = conn.execute(
        "SELECT id, email, plan, stripe_customer_id, stripe_subscription_id, created_at, updated_at "
        "FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_user_by_email(email: str) -> Optional[dict]:
    """Get user by email."""
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_user_plan(user_id: str, plan: str) -> Optional[dict]:
    """Update user's subscription plan."""
    if plan not in ("free", "pro", "team"):
        return None
    conn = get_db()
    conn.execute(
        "UPDATE users SET plan = ?, updated_at = datetime('now') WHERE id = ?",
        (plan, user_id),
    )
    conn.commit()
    result = get_user_by_id(user_id)
    conn.close()
    return result


def update_stripe_customer(user_id: str, customer_id: str, subscription_id: str) -> Optional[dict]:
    """Link Stripe customer/subscription to user."""
    conn = get_db()
    conn.execute(
        "UPDATE users SET stripe_customer_id = ?, stripe_subscription_id = ?, updated_at = datetime('now') WHERE id = ?",
        (customer_id, subscription_id, user_id),
    )
    conn.commit()
    conn.close()
    return get_user_by_id(user_id)


def get_user_agent_count(user_id: str) -> int:
    """Count agents owned by a user."""
    conn = get_db()
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM agents WHERE owner_id = ?",
        (user_id,),
    ).fetchone()
    conn.close()
    return row["cnt"]


# ─── Plan Limits ───────────────────────────────────────────────────────────


PLAN_LIMITS = {
    "free": {"max_agents": 3, "max_budget_per_agent": 10.0, "alerts": ["email_100"]},
    "pro": {"max_agents": 20, "max_budget_per_agent": 0, "alerts": ["email_100", "webhook", "email_50", "email_80"]},
    "team": {"max_agents": 0, "max_budget_per_agent": 0, "alerts": ["email_100", "webhook", "slack", "email_50", "email_80"]},
}


def check_plan_limits(user: dict, budget_total: float = 0) -> tuple[bool, Optional[str]]:
    """Check if creating/updating an agent would violate plan limits.
    Returns (allowed, error_message)."""
    plan = user.get("plan", "free")
    limits = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])

    agent_count = get_user_agent_count(user["id"])
    max_agents = limits["max_agents"]
    if max_agents > 0 and agent_count >= max_agents:
        return False, f"Plan '{plan}' allows maximum {max_agents} agents. Upgrade to create more."

    max_budget = limits["max_budget_per_agent"]
    if max_budget > 0 and budget_total > max_budget:
        return False, f"Plan '{plan}' allows maximum ${max_budget}/agent budget. Upgrade for custom limits."

    return True, None


# ─── Agent CRUD (with owner_id support) ────────────────────────────────────


def create_agent(
    name: str,
    provider: str,
    provider_api_key: str,
    model: str,
    budget_total: float = 0,
    budget_period: str = "forever",
    owner_id: Optional[str] = None,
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
        INSERT INTO agents (id, owner_id, name, api_key_hash, provider, provider_api_key,
                           model, budget_total, budget_period, budget_resets_at, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            agent_id, owner_id, name, key_hash, provider, encrypted_provider_key,
            model, budget_total, budget_period, resets_at, now, now,
        ),
    )
    conn.commit()
    conn.close()

    return {
        "id": agent_id,
        "owner_id": owner_id,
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


def get_agent_by_id_and_owner(agent_id: str, owner_id: str) -> Optional[dict]:
    """Get an agent by ID, scoped to owner."""
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM agents WHERE id = ? AND owner_id = ?",
        (agent_id, owner_id),
    ).fetchone()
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


def list_agents(owner_id: Optional[str] = None) -> list[dict]:
    """List all agents (without sensitive fields). Optionally scoped to owner."""
    conn = get_db()
    if owner_id:
        rows = conn.execute(
            """
            SELECT id, owner_id, name, provider, model, budget_total, budget_spent, budget_period,
                   budget_resets_at, status, created_at, updated_at
            FROM agents WHERE owner_id = ? ORDER BY created_at DESC
            """,
            (owner_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, owner_id, name, provider, model, budget_total, budget_spent, budget_period,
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


def get_total_spend(owner_id: Optional[str] = None) -> float:
    """Get total spend across all agents, optionally scoped to owner."""
    conn = get_db()
    if owner_id:
        row = conn.execute(
            "SELECT SUM(se.cost_usd) as total FROM spend_events se "
            "JOIN agents a ON se.agent_id = a.id WHERE a.owner_id = ?",
            (owner_id,),
        ).fetchone()
    else:
        row = conn.execute("SELECT SUM(cost_usd) as total FROM spend_events").fetchone()
    conn.close()
    return (row["total"] or 0) if row else 0


def get_daily_spend(days: int = 30, owner_id: Optional[str] = None) -> list[dict]:
    """Get daily spend breakdown for the last N days, optionally scoped to owner."""
    conn = get_db()
    if owner_id:
        rows = conn.execute(
            """
            SELECT date(se.timestamp) as day, SUM(se.cost_usd) as total, COUNT(*) as requests
            FROM spend_events se
            JOIN agents a ON se.agent_id = a.id
            WHERE a.owner_id = ? AND se.timestamp >= date('now', '-' || ? || ' days')
            GROUP BY day ORDER BY day DESC
            """,
            (owner_id, days),
        ).fetchall()
    else:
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


# ─── Webhook / Email / Slack Alerts ────────────────────────────────────────


def create_alert(
    agent_id: str,
    threshold_pct: int,
    channel: str = "webhook",
    channel_config: str = "{}",
    webhook_url: Optional[str] = None,
) -> dict:
    """Create a budget alert for an agent."""
    alert_id = str(uuid.uuid4())
    conn = get_db()
    conn.execute(
        "INSERT INTO alerts (id, agent_id, threshold_pct, channel, channel_config, webhook_url) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (alert_id, agent_id, threshold_pct, channel, channel_config, webhook_url),
    )
    conn.commit()
    conn.close()
    return {"id": alert_id, "agent_id": agent_id, "threshold_pct": threshold_pct, "channel": channel}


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
