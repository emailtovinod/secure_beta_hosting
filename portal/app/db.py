"""SQLite access layer with idempotent migrations."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

SCHEMA = [
    # 1
    """
    CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS apps (
        slug TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        access TEXT NOT NULL DEFAULT 'approved',      -- approved | per_app | admin
        enabled INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE,
        phone TEXT UNIQUE,
        name TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',       -- pending | approved | denied | revoked
        is_admin INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        approved_at TEXT,
        last_login_at TEXT,
        notes TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS access_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        message TEXT NOT NULL DEFAULT '',
        requested_apps TEXT NOT NULL DEFAULT '[]',    -- JSON list of slugs
        status TEXT NOT NULL DEFAULT 'pending',       -- pending | approved | denied
        created_at TEXT NOT NULL,
        decided_at TEXT,
        decided_by INTEGER REFERENCES users(id),
        decision_note TEXT NOT NULL DEFAULT '',
        ip_hash TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS ix_requests_status ON access_requests(status, created_at);
    CREATE TABLE IF NOT EXISTS app_grants (
        user_id INTEGER NOT NULL REFERENCES users(id),
        app_slug TEXT NOT NULL,
        granted_by INTEGER,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, app_slug)
    );
    CREATE TABLE IF NOT EXISTS otp_codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        identifier TEXT NOT NULL,
        purpose TEXT NOT NULL,                        -- request | login
        code_hash TEXT NOT NULL,
        payload TEXT NOT NULL DEFAULT '{}',
        attempts INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        consumed_at TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_otp_ident ON otp_codes(identifier, purpose, created_at);
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        ip_hash TEXT NOT NULL DEFAULT '',
        user_agent TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);
    CREATE TABLE IF NOT EXISTS usage_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        app_slug TEXT NOT NULL,
        path TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL DEFAULT 'GET',
        ua_class TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS ix_usage_ts ON usage_events(ts);
    CREATE TABLE IF NOT EXISTS usage_daily (
        day TEXT NOT NULL,
        app_slug TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        requests INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, app_slug, user_id)
    );
    CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        actor_user_id INTEGER,
        action TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '',
        details TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit_log(ts);
    CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
    # 2 — only contacts whose ownership was proven with a one-time code may be used to sign in
    """
    ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0;
    UPDATE users SET email_verified=1 WHERE email IS NOT NULL AND (phone IS NULL OR EXISTS(
        SELECT 1 FROM audit_log a WHERE a.action='request.created' AND a.actor_user_id=users.id AND a.details=users.email));
    UPDATE users SET phone_verified=1 WHERE phone IS NOT NULL AND (email IS NULL OR EXISTS(
        SELECT 1 FROM audit_log a WHERE a.action='request.created' AND a.actor_user_id=users.id AND a.details=users.phone));
    """,
]

_lock = threading.Lock()


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(db_path: str) -> sqlite3.Connection:
    d = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(d, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    with _lock:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        current = row["v"] or 0
        for i, script in enumerate(SCHEMA, start=1):
            if i > current:
                conn.executescript("BEGIN;" + script + f"INSERT INTO schema_version(version) VALUES({i}); COMMIT;")


class Database:
    """Tiny connection manager. One shared connection per process (SQLite + WAL handles this fine
    for a small portal); writes are serialised by SQLite itself."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = connect(db_path)
        migrate(self.conn)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with _lock:
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                yield self.conn
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def q(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def exec(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with _lock:
            return self.conn.execute(sql, params)

    def audit(self, action: str, actor: int | None = None, target: str = "", details: str = "") -> None:
        self.exec(
            "INSERT INTO audit_log(ts, actor_user_id, action, target, details) VALUES(?,?,?,?,?)",
            (utcnow(), actor, action, target, details[:2000]),
        )

    def close(self) -> None:
        self.conn.close()
