"""Opaque session tokens stored hashed; sliding expiry; per-user cap."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from ..db import Database, utcnow

COOKIE_NAME = "beta_session"


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def ip_hash(ip: str | None, secret: str) -> str:
    return hashlib.sha256(f"{secret}|{ip or ''}".encode()).hexdigest()[:16]


def create(db: Database, *, user_id: int, days: int, max_sessions: int, ip: str, ua: str, secret: str) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with db.tx() as c:
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (now.isoformat(),))
        rows = c.execute("SELECT token_hash FROM sessions WHERE user_id=? ORDER BY last_seen_at DESC", (user_id,)).fetchall()
        for r in rows[max(0, max_sessions - 1):]:
            c.execute("DELETE FROM sessions WHERE token_hash=?", (r["token_hash"],))
        c.execute(
            "INSERT INTO sessions(token_hash, user_id, created_at, expires_at, last_seen_at, ip_hash, user_agent) "
            "VALUES(?,?,?,?,?,?,?)",
            (_h(token), user_id, now.isoformat(), (now + timedelta(days=days)).isoformat(), now.isoformat(),
             ip_hash(ip, secret), (ua or "")[:200]),
        )
    return token


def resolve(db: Database, token: str | None, *, days: int):
    """Return the user row for a valid session (sliding the expiry), else None."""
    if not token:
        return None
    row = db.one(
        "SELECT s.token_hash, s.expires_at, s.last_seen_at, u.* FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=?",
        (_h(token),),
    )
    if not row:
        return None
    now = datetime.now(timezone.utc)
    if datetime.fromisoformat(row["expires_at"]) < now:
        db.exec("DELETE FROM sessions WHERE token_hash=?", (row["token_hash"],))
        return None
    # slide at most once a minute to keep writes low
    if (now - datetime.fromisoformat(row["last_seen_at"])).total_seconds() > 60:
        db.exec("UPDATE sessions SET last_seen_at=?, expires_at=? WHERE token_hash=?",
                (utcnow(), (now + timedelta(days=days)).replace(microsecond=0).isoformat(), row["token_hash"]))
    return row


def destroy(db: Database, token: str | None) -> None:
    if token:
        db.exec("DELETE FROM sessions WHERE token_hash=?", (_h(token),))


def destroy_all(db: Database, user_id: int) -> None:
    db.exec("DELETE FROM sessions WHERE user_id=?", (user_id,))
