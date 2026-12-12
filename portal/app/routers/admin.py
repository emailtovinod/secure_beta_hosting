"""Admin area: served only on ADMIN_HOST, requires an admin session (+ Cloudflare Access JWT when configured)."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from ..config import Settings
from ..db import Database, utcnow
from ..deps import current_user, db_dep, host_of, render, require_csrf, settings_dep
from ..services import apps as apps_svc
from ..services import cf_access, notify, sessions, stats, users

log = logging.getLogger("portal.admin")
router = APIRouter(prefix="/admin")


async def require_admin(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    if host_of(request) != settings.admin_host:
        raise HTTPException(status_code=404)
    if settings.cf_access_aud and settings.cf_access_team:
        claims = await cf_access.verify_access_jwt(request.headers.get("cf-access-jwt-assertion", ""),
                                                  settings.cf_access_team, settings.cf_access_aud)
        if not claims:
            raise HTTPException(status_code=403, detail="Cloudflare Access verification failed.")
    user = current_user(request)
    if not user or not user["is_admin"] or user["status"] != "approved":
        target = f"{settings.admin_url}{request.url.path}"
        raise _Redirect(f"{settings.portal_url}/login?rd={quote(target, safe='')}")
    return user


class _Redirect(Exception):
    def __init__(self, url: str):
        self.url = url


def _local_now(settings: Settings) -> datetime:
    try:
        return datetime.now(ZoneInfo(settings.tz))
    except Exception:
        return datetime.now()


def _request_with_user(db: Database, req_id: int):
    r = db.one("SELECT r.*, u.name AS user_name, u.email, u.phone, u.email_verified, u.phone_verified, "
               "u.status AS user_status FROM access_requests r "
               "JOIN users u ON u.id=r.user_id WHERE r.id=?", (req_id,))
    if not r:
        raise HTTPException(status_code=404)
    return r


@router.get("")
async def dashboard(request: Request, admin=Depends(require_admin), db: Database = Depends(db_dep)):
    s = stats.summary(db, days=14)
    pending = db.q("SELECT r.*, u.name AS user_name, u.email, u.phone FROM access_requests r JOIN users u ON u.id=r.user_id "
                   "WHERE r.status='pending' ORDER BY r.created_at DESC LIMIT 20")
    return render(request, "admin/dashboard.html", user=admin, s=s, pending=pending, json=json,
                  chart_active=stats.svg_bars(s["days"], s["active_by_day"], title="Active testers per day"),
                  chart_requests=stats.svg_bars(s["days"], s["requests_by_day"], title="App requests per day"))


@router.get("/requests")
async def requests_list(request: Request, status: str = "pending", admin=Depends(require_admin),
                        db: Database = Depends(db_dep)):
    status = status if status in ("pending", "approved", "denied") else "pending"
    rows = db.q("SELECT r.*, u.name AS user_name, u.email, u.phone FROM access_requests r JOIN users u ON u.id=r.user_id "
                "WHERE r.status=? ORDER BY r.created_at DESC LIMIT 200", (status,))
    return render(request, "admin/requests.html", user=admin, rows=rows, status=status, json=json)


@router.get("/requests/{req_id}")
async def request_detail(request: Request, req_id: int, admin=Depends(require_admin), db: Database = Depends(db_dep)):
    r = _request_with_user(db, req_id)
    requested = json.loads(r["requested_apps"] or "[]")
    all_apps = apps_svc.list_enabled(db)
    grants = {g["app_slug"] for g in db.q("SELECT app_slug FROM app_grants WHERE user_id=?", (r["user_id"],))}
    return render(request, "admin/request_detail.html", user=admin, r=r, requested=requested, apps=all_apps, grants=grants)


@router.post("/requests/{req_id}/approve")
async def approve(request: Request, req_id: int, grants: list[str] = Form([]), note: str = Form(""),
                  csrf_token: str = Form(""), admin=Depends(require_admin), db: Database = Depends(db_dep),
                  settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    r = _request_with_user(db, req_id)
    if r["status"] != "pending":
        return RedirectResponse(f"/admin/requests/{req_id}", status_code=303)
    valid = {a["slug"] for a in apps_svc.list_enabled(db) if a["access"] == "per_app"}
    now = utcnow()
    with db.tx() as c:
        c.execute("UPDATE access_requests SET status='approved', decided_at=?, decided_by=?, decision_note=? WHERE id=?",
                  (now, admin["id"], note.strip()[:500], req_id))
        c.execute("UPDATE users SET status='approved', approved_at=COALESCE(approved_at, ?) WHERE id=?", (now, r["user_id"]))
        for slug in grants:
            if slug in valid:
                c.execute("INSERT OR IGNORE INTO app_grants(user_id, app_slug, granted_by, created_at) VALUES(?,?,?,?)",
                          (r["user_id"], slug, admin["id"], now))
    db.audit("request.approved", actor=admin["id"], target=f"request:{req_id}", details=",".join(grants))
    user = users.get(db, r["user_id"])
    mine = apps_svc.entitled_apps(db, user)
    links = "\n".join(f"  - {a['name']}: {settings.app_url(a['slug'])}" for a in mine) or "  (none yet)"
    await notify.to_user(settings, user, "Your beta access is approved",
                         f"Hi {user['name'] or ''},\n\nYou're in. Sign in at {settings.portal_url}/login "
                         f"with your WhatsApp number or email; we'll send you a one-time code.\n\nYour apps:\n{links}\n\n"
                         "Please don't share these links. Thanks for testing!")
    return RedirectResponse("/admin/requests", status_code=303)


@router.post("/requests/{req_id}/deny")
async def deny(request: Request, req_id: int, note: str = Form(""), notify_user: str = Form(""),
               csrf_token: str = Form(""), admin=Depends(require_admin), db: Database = Depends(db_dep),
               settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    r = _request_with_user(db, req_id)
    if r["status"] != "pending":
        return RedirectResponse(f"/admin/requests/{req_id}", status_code=303)
    now = utcnow()
    with db.tx() as c:
        c.execute("UPDATE access_requests SET status='denied', decided_at=?, decided_by=?, decision_note=? WHERE id=?",
                  (now, admin["id"], note.strip()[:500], req_id))
        c.execute("UPDATE users SET status='denied' WHERE id=? AND status='pending'", (r["user_id"],))
    db.audit("request.denied", actor=admin["id"], target=f"request:{req_id}", details=note[:200])
    if notify_user == "yes":
        await notify.to_user(settings, users.get(db, r["user_id"]), "About your beta access request",
                             "Thanks for your interest. We can't offer you a spot in this round of the beta."
                             + (f"\n\nNote from the team: {note.strip()}" if note.strip() else ""))
    return RedirectResponse("/admin/requests", status_code=303)


@router.get("/users")
async def users_list(request: Request, status: str = "", q: str = "", admin=Depends(require_admin),
                     db: Database = Depends(db_dep)):
    sql, params = "SELECT * FROM users WHERE 1=1", []
    if status in ("pending", "approved", "denied", "revoked"):
        sql += " AND status=?"; params.append(status)
    if q.strip():
        like = f"%{q.strip()}%"
        sql += " AND (name LIKE ? OR email LIKE ? OR phone LIKE ?)"; params += [like, like, like]
    rows = db.q(sql + " ORDER BY created_at DESC LIMIT 500", tuple(params))
    return render(request, "admin/users.html", user=admin, rows=rows, status=status, q=q)


@router.get("/users/{user_id}")
async def user_detail(request: Request, user_id: int, admin=Depends(require_admin), db: Database = Depends(db_dep)):
    u = users.get(db, user_id)
    if not u:
        raise HTTPException(status_code=404)
    grants = {g["app_slug"] for g in db.q("SELECT app_slug FROM app_grants WHERE user_id=?", (user_id,))}
    all_apps = apps_svc.list_enabled(db)
    reqs = db.q("SELECT * FROM access_requests WHERE user_id=? ORDER BY created_at DESC", (user_id,))
    sess = db.q("SELECT created_at, last_seen_at, user_agent FROM sessions WHERE user_id=? ORDER BY last_seen_at DESC", (user_id,))
    usage = db.q("SELECT app_slug, SUM(requests) AS requests, MAX(day) AS last_day FROM usage_daily WHERE user_id=? GROUP BY app_slug",
                 (user_id,))
    return render(request, "admin/user_detail.html", user=admin, u=u, grants=grants, apps=all_apps, reqs=reqs,
                  sess=sess, usage=usage, json=json)


@router.post("/users/{user_id}/status")
async def user_status(request: Request, user_id: int, action: str = Form(...), note: str = Form(""),
                      notify_user: str = Form(""), csrf_token: str = Form(""), admin=Depends(require_admin),
                      db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    u = users.get(db, user_id)
    if not u:
        raise HTTPException(status_code=404)
    if u["is_admin"] and action == "revoke":
        raise HTTPException(status_code=400, detail="Remove the admin from ADMIN_IDENTIFIERS first.")
    if action == "revoke":
        db.exec("UPDATE users SET status='revoked', notes=? WHERE id=?", (note.strip()[:500], user_id))
        sessions.destroy_all(db, user_id)
        db.audit("user.revoked", actor=admin["id"], target=f"user:{user_id}", details=note[:200])
        if notify_user == "yes":
            await notify.to_user(settings, u, "Your beta access has ended",
                                 "Your access to the beta has been switched off. Thanks for taking part.")
    elif action == "approve":
        db.exec("UPDATE users SET status='approved', approved_at=COALESCE(approved_at, ?) WHERE id=?", (utcnow(), user_id))
        db.audit("user.approved", actor=admin["id"], target=f"user:{user_id}")
        if notify_user == "yes":
            await notify.to_user(settings, u, "Your beta access is active",
                                 f"You can sign in at {settings.portal_url}/login with your WhatsApp number or email.")
    elif action == "logout_all":
        sessions.destroy_all(db, user_id)
        db.audit("user.sessions_cleared", actor=admin["id"], target=f"user:{user_id}")
    else:
        raise HTTPException(status_code=400)
    return RedirectResponse(f"/admin/users/{user_id}", status_code=303)


@router.post("/users/{user_id}/grants")
async def user_grants(request: Request, user_id: int, grants: list[str] = Form([]), csrf_token: str = Form(""),
                      admin=Depends(require_admin), db: Database = Depends(db_dep)):
    require_csrf(request, csrf_token)
    if not users.get(db, user_id):
        raise HTTPException(status_code=404)
    valid = {a["slug"] for a in apps_svc.list_enabled(db) if a["access"] == "per_app"}
    with db.tx() as c:
        c.execute("DELETE FROM app_grants WHERE user_id=?", (user_id,))
        for slug in grants:
            if slug in valid:
                c.execute("INSERT INTO app_grants(user_id, app_slug, granted_by, created_at) VALUES(?,?,?,?)",
                          (user_id, slug, admin["id"], utcnow()))
    db.audit("user.grants", actor=admin["id"], target=f"user:{user_id}", details=",".join(sorted(set(grants) & valid)))
    return RedirectResponse(f"/admin/users/{user_id}", status_code=303)


@router.get("/apps")
async def apps_list(request: Request, admin=Depends(require_admin), db: Database = Depends(db_dep),
                    settings: Settings = Depends(settings_dep)):
    rows = db.q("SELECT a.*, (SELECT COUNT(*) FROM app_grants g WHERE g.app_slug=a.slug) AS grants FROM apps a ORDER BY sort_order, slug")
    return render(request, "admin/apps.html", user=admin, rows=rows)


@router.post("/apps/{slug}/toggle")
async def app_toggle(request: Request, slug: str, csrf_token: str = Form(""), admin=Depends(require_admin),
                     db: Database = Depends(db_dep)):
    require_csrf(request, csrf_token)
    a = apps_svc.get_app(db, slug)
    if not a:
        raise HTTPException(status_code=404)
    db.exec("UPDATE apps SET enabled=?, updated_at=? WHERE slug=?", (0 if a["enabled"] else 1, utcnow(), slug))
    db.audit("app.toggled", actor=admin["id"], target=f"app:{slug}", details="disabled" if a["enabled"] else "enabled")
    return RedirectResponse("/admin/apps", status_code=303)


@router.get("/stats")
async def stats_page(request: Request, days: int = 30, app: str = "", admin=Depends(require_admin),
                     db: Database = Depends(db_dep)):
    days = min(max(days, 7), 180)
    app = app if app and apps_svc.get_app(db, app) else ""
    s = stats.summary(db, days=days, app=app or None)
    return render(request, "admin/stats.html", user=admin, s=s, days=days, app=app, apps=db.q("SELECT slug, name FROM apps ORDER BY sort_order"),
                  chart_active=stats.svg_bars(s["days"], s["active_by_day"], title="Active testers per day"),
                  chart_requests=stats.svg_bars(s["days"], s["requests_by_day"], title="Requests per day"),
                  chart_logins=stats.svg_bars(s["days"], s["logins_by_day"], title="Logins per day"),
                  chart_apps=stats.svg_hbars(s["per_app"], key="requests", label_key="slug", title="Requests per app"),
                  chart_users=stats.svg_hbars(s["top_users"], key="requests", label_key="label", title="Most active testers"))


@router.get("/export/users.csv")
async def export_users(admin=Depends(require_admin), db: Database = Depends(db_dep)):
    return Response(stats.users_csv(db), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=users.csv"})


@router.get("/export/usage.csv")
async def export_usage(admin=Depends(require_admin), db: Database = Depends(db_dep)):
    return Response(stats.usage_csv(db), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=usage.csv"})


@router.get("/audit")
async def audit(request: Request, admin=Depends(require_admin), db: Database = Depends(db_dep)):
    rows = db.q("SELECT a.*, u.name AS actor_name, u.email AS actor_email, u.phone AS actor_phone FROM audit_log a "
                "LEFT JOIN users u ON u.id=a.actor_user_id ORDER BY a.id DESC LIMIT 500")
    return render(request, "admin/audit.html", user=admin, rows=rows)


@router.post("/digest/send")
async def send_digest(request: Request, csrf_token: str = Form(""), admin=Depends(require_admin),
                      db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    await notify.to_admin(settings, "[Beta] Usage digest (manual)", stats.digest_text(db))
    db.audit("digest.sent", actor=admin["id"])
    return RedirectResponse("/admin/stats", status_code=303)


@router.get("/digest/preview", response_class=PlainTextResponse)
async def digest_preview(admin=Depends(require_admin), db: Database = Depends(db_dep)):
    return stats.digest_text(db)
