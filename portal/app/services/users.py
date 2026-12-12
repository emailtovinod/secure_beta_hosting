"""User lookup/creation and admin bootstrap."""
from __future__ import annotations

from ..config import Settings
from ..db import Database, utcnow
from .identifiers import Identifier, classify


def _col(ident: Identifier) -> str:
    return "email" if ident.kind == "email" else "phone"


def find_by_identifier(db: Database, ident: Identifier):
    """Any user row carrying this contact, verified or not."""
    return db.one(f"SELECT * FROM users WHERE {_col(ident)}=?", (ident.value,))


def find_verified(db: Database, ident: Identifier):
    """The user who has *proven* ownership of this contact. Only these may sign in with it: a second
    contact typed on the request form is a claim, not proof, until its owner confirms a code."""
    col = _col(ident)
    return db.one(f"SELECT * FROM users WHERE {col}=? AND {col}_verified=1", (ident.value,))


def release_unverified_claims(conn, ident: Identifier, keep_user_id: int | None = None) -> None:
    """Someone just proved they own this contact: drop it from any other row that merely claimed it."""
    col = _col(ident)
    conn.execute(f"UPDATE users SET {col}=NULL WHERE {col}=? AND {col}_verified=0 AND id IS NOT ?",
                 (ident.value, keep_user_id))


def get(db: Database, user_id: int):
    return db.one("SELECT * FROM users WHERE id=?", (user_id,))


def create(db: Database, *, name: str, email: str | None, phone: str | None, status: str = "pending",
           is_admin: bool = False) -> int:
    now = utcnow()
    cur = db.exec(
        "INSERT INTO users(email, phone, name, status, is_admin, created_at, approved_at, email_verified, phone_verified) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (email, phone, name, status, int(is_admin), now, now if status == "approved" else None,
         int(bool(email)), int(bool(phone))),
    )
    return cur.lastrowid


def label(user) -> str:
    return user["name"] or user["email"] or user["phone"] or f"user {user['id']}"


def sync_admins(db: Database, settings: Settings) -> None:
    """Ensure every ADMIN_IDENTIFIERS entry exists, is approved and flagged admin; demote others."""
    idents: list[Identifier] = []
    for raw in settings.admin_list:
        idents.append(classify(raw, settings.default_phone_region))
    admin_ids: list[int] = []
    for ident in idents:
        with db.tx() as c:   # the operator's config is authoritative for admin contacts
            release_unverified_claims(c, ident)
        row = find_by_identifier(db, ident)
        if row is None:
            uid = create(db, name="Admin", email=ident.value if ident.kind == "email" else None,
                         phone=ident.value if ident.kind == "phone" else None, status="approved", is_admin=True)
        else:
            uid = row["id"]
            db.exec(f"UPDATE users SET is_admin=1, status='approved', {_col(ident)}_verified=1, "
                    "approved_at=COALESCE(approved_at, ?) WHERE id=?", (utcnow(), uid))
        admin_ids.append(uid)
    if admin_ids:
        db.exec(f"UPDATE users SET is_admin=0 WHERE is_admin=1 AND id NOT IN ({','.join('?'*len(admin_ids))})",
                tuple(admin_ids))
