"""User lookup/creation and admin bootstrap."""
from __future__ import annotations

from ..config import Settings
from ..db import Database, utcnow
from .identifiers import Identifier, classify


def find_by_identifier(db: Database, ident: Identifier):
    col = "email" if ident.kind == "email" else "phone"
    return db.one(f"SELECT * FROM users WHERE {col}=?", (ident.value,))


def get(db: Database, user_id: int):
    return db.one("SELECT * FROM users WHERE id=?", (user_id,))


def create(db: Database, *, name: str, email: str | None, phone: str | None, status: str = "pending",
           is_admin: bool = False) -> int:
    now = utcnow()
    cur = db.exec(
        "INSERT INTO users(email, phone, name, status, is_admin, created_at, approved_at) VALUES(?,?,?,?,?,?,?)",
        (email, phone, name, status, int(is_admin), now, now if status == "approved" else None),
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
        row = find_by_identifier(db, ident)
        if row is None:
            uid = create(db, name="Admin", email=ident.value if ident.kind == "email" else None,
                         phone=ident.value if ident.kind == "phone" else None, status="approved", is_admin=True)
        else:
            uid = row["id"]
            db.exec("UPDATE users SET is_admin=1, status='approved', approved_at=COALESCE(approved_at, ?) WHERE id=?",
                    (utcnow(), uid))
        admin_ids.append(uid)
    if admin_ids:
        db.exec(f"UPDATE users SET is_admin=0 WHERE is_admin=1 AND id NOT IN ({','.join('?'*len(admin_ids))})",
                tuple(admin_ids))
