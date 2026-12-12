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


class TooMany(Exception):
    """Daily cap reached for this contact (codes issued or wrong guesses)."""


def _day_ago(now: datetime) -> str:
    return (now - timedelta(hours=24)).replace(microsecond=0).isoformat()


def _hash(secret_key: str, identifier: str, purpose: str, code: str) -> str:
    msg = f"{identifier}|{purpose}|{code}".encode()
    return hmac.new(secret_key.encode(), msg, hashlib.sha256).hexdigest()


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def issue(db: Database, *, secret_key: str, identifier: str, purpose: str, ttl: int,
          cooldown: int, payload: dict | None = None, daily_cap: int = 15) -> str:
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
    issued = db.one("SELECT COUNT(*) AS n FROM otp_codes WHERE identifier=? AND purpose=? AND created_at>=?",
                    (identifier, purpose, _day_ago(now)))["n"]
    if issued >= daily_cap:
        raise TooMany()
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
           max_attempts: int, daily_attempt_cap: int = 20) -> dict | None:
    """Return the stored payload on success, None on failure. Consumes the code either way once spent.
    Wrong guesses are also capped per contact across codes, so requesting fresh codes does not buy more tries."""
    code = (code or "").strip().replace(" ", "")
    if not (code.isascii() and code.isdigit() and len(code) == 6):
        return None
    wrong = db.one("SELECT COALESCE(SUM(attempts), 0) AS n FROM otp_codes WHERE identifier=? AND purpose=? AND created_at>=?",
                   (identifier, purpose, _day_ago(datetime.now(timezone.utc))))["n"]
    if wrong >= daily_attempt_cap:
        return None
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
    given = _hash(secret_key, identifier, purpose, code)
    ok = hmac.compare_digest(expected, given)
    if ok:   # `attempts` counts wrong guesses only
        db.exec("UPDATE otp_codes SET consumed_at=? WHERE id=?", (utcnow(), row["id"]))
        return json.loads(row["payload"] or "{}")
    attempts = row["attempts"] + 1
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
