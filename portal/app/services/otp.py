"""One-time passcodes: hashed at rest, time-limited, attempt-capped, cooldown on resend."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone

from ..db import Database, utcnow


class TooSoon(Exception):
    def __init__(self, retry_in: int):
        super().__init__(f"retry in {retry_in}s")
        self.retry_in = retry_in


def _hash(secret_key: str, identifier: str, purpose: str, code: str) -> str:
    msg = f"{identifier}|{purpose}|{code}".encode()
    return hmac.new(secret_key.encode(), msg, hashlib.sha256).hexdigest()


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def issue(db: Database, *, secret_key: str, identifier: str, purpose: str, ttl: int,
          cooldown: int, payload: dict | None = None) -> str:
    """Create a fresh code, invalidating any previous unconsumed code for the same identifier/purpose."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    last = db.one(
        "SELECT created_at FROM otp_codes WHERE identifier=? AND purpose=? ORDER BY id DESC LIMIT 1",
        (identifier, purpose),
    )
    if last:
        age = (now - _parse(last["created_at"])).total_seconds()
        if age < cooldown:
            raise TooSoon(int(cooldown - age))
    code = f"{secrets.randbelow(10**6):06d}"
    with db.tx() as c:
        c.execute("UPDATE otp_codes SET consumed_at=? WHERE identifier=? AND purpose=? AND consumed_at IS NULL",
                  (now.isoformat(), identifier, purpose))
        c.execute(
            "INSERT INTO otp_codes(identifier, purpose, code_hash, payload, created_at, expires_at) VALUES(?,?,?,?,?,?)",
            (identifier, purpose, _hash(secret_key, identifier, purpose, code), json.dumps(payload or {}),
             now.isoformat(), (now + timedelta(seconds=ttl)).isoformat()),
        )
    return code


def verify(db: Database, *, secret_key: str, identifier: str, purpose: str, code: str,
           max_attempts: int) -> dict | None:
    """Return the stored payload on success, None on failure. Consumes the code either way once spent."""
    row = db.one(
        "SELECT * FROM otp_codes WHERE identifier=? AND purpose=? AND consumed_at IS NULL ORDER BY id DESC LIMIT 1",
        (identifier, purpose),
    )
    if not row:
        return None
    now = datetime.now(timezone.utc)
    if _parse(row["expires_at"]) < now:
        db.exec("UPDATE otp_codes SET consumed_at=? WHERE id=?", (utcnow(), row["id"]))
        return None
    expected = row["code_hash"]
    given = _hash(secret_key, identifier, purpose, (code or "").strip().replace(" ", ""))
    ok = hmac.compare_digest(expected, given)
    attempts = row["attempts"] + 1
    if ok:
        db.exec("UPDATE otp_codes SET consumed_at=?, attempts=? WHERE id=?", (utcnow(), attempts, row["id"]))
        return json.loads(row["payload"] or "{}")
    if attempts >= max_attempts:
        db.exec("UPDATE otp_codes SET consumed_at=?, attempts=? WHERE id=?", (utcnow(), attempts, row["id"]))
    else:
        db.exec("UPDATE otp_codes SET attempts=? WHERE id=?", (attempts, row["id"]))
    return None


def purge_expired(db: Database, older_than_days: int = 2) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
    cur = db.exec("DELETE FROM otp_codes WHERE created_at < ?", (cutoff,))
    return cur.rowcount


def last_payload(db: Database, identifier: str, purpose: str) -> dict | None:
    row = db.one("SELECT payload FROM otp_codes WHERE identifier=? AND purpose=? ORDER BY id DESC LIMIT 1",
                 (identifier, purpose))
    return json.loads(row["payload"] or "{}") if row else None
