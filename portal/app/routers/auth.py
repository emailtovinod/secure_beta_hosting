"""Login (OTP), logout, the app launcher and the forward-auth endpoint used by Caddy."""
from __future__ import annotations

import json
import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import RedirectResponse

from ..config import Settings
from ..db import Database, utcnow
from ..deps import (clear_cookie, client_ip, current_user, db_dep, host_of, render, require_csrf,
                    safe_redirect_target, set_cookie, settings_dep)
from ..services import apps as apps_svc
from ..services import notify, otp, sessions, stats, turnstile, users
from ..services.identifiers import InvalidIdentifier, classify, example_phone
from ..services.ratelimit import limiter
from .public import _resend

log = logging.getLogger("portal.auth")
router = APIRouter()


@router.get("/login")
async def login_form(request: Request, rd: str = "", settings: Settings = Depends(settings_dep)):
    user = current_user(request)
    if user and user["status"] == "approved":
        return RedirectResponse(safe_redirect_target(settings, rd), status_code=303)
    return render(request, "login.html", user=None, rd=rd, error=None,
                  phone_example=example_phone(settings.default_phone_region))


@router.post("/login")
async def login_submit(
    request: Request,
    contact: str = Form(""),
    rd: str = Form(""),
    csrf_token: str = Form(""),
    cf_turnstile_response: str = Form("", alias="cf-turnstile-response"),
    db: Database = Depends(db_dep),
    settings: Settings = Depends(settings_dep),
):
    require_csrf(request, csrf_token)
    ex = example_phone(settings.default_phone_region)
    try:
        ident = classify(contact, settings.default_phone_region)
    except InvalidIdentifier as e:
        return render(request, "login.html", user=None, rd=rd, error=e.message, phone_example=ex, status_code=400)
    ip = client_ip(request)
    if not await turnstile.verify(settings.turnstile_secret_key, cf_turnstile_response, ip):
        return render(request, "login.html", user=None, rd=rd, error="We couldn't verify you're human. Please try again.",
                      phone_example=ex, status_code=400)
    if not (limiter.allow(f"login:ip:{ip}", 20, 3600) and limiter.allow(f"login:id:{ident.value}", 10, 3600)):
        return render(request, "login.html", user=None, rd=rd, error="Too many attempts. Please wait and try again.",
                      phone_example=ex, status_code=429)

    user = users.find_by_identifier(db, ident)
    if user and user["status"] == "approved":
        try:
            code = otp.issue(db, secret_key=settings.secret_key, identifier=ident.value, purpose="login",
                             ttl=settings.otp_ttl_seconds, cooldown=settings.otp_resend_cooldown_seconds)
            await notify.send_otp(settings, ident.kind, ident.value, code, "login")
        except otp.TooSoon:
            pass  # a valid code is already on its way; the verify page lets them use it
        except Exception as exc:
            log.error("login otp delivery failed: %s", exc)
            return render(request, "login.html", user=None, rd=rd, phone_example=ex,
                          error="We couldn't send a code right now. Please try again shortly.", status_code=502)
    # Same page whether or not this contact is approved (no account enumeration).
    return render(request, "verify.html", user=None, purpose="login", ident=ident, rd=rd, error=None)


@router.post("/login/resend")
async def login_resend(request: Request, identifier: str = Form(...), rd: str = Form(""), csrf_token: str = Form(""),
                       db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    return await _resend(request, db, settings, identifier, "login", rd)


@router.post("/login/verify")
async def login_verify(request: Request, identifier: str = Form(...), code: str = Form(...), rd: str = Form(""),
                       csrf_token: str = Form(""), db: Database = Depends(db_dep),
                       settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    try:
        ident = classify(identifier, settings.default_phone_region)
    except InvalidIdentifier:
        return RedirectResponse("/login", status_code=303)
    ip = client_ip(request)
    if not limiter.allow(f"verify:ip:{ip}", 30, 600):
        return render(request, "verify.html", user=None, purpose="login", ident=ident, rd=rd,
                      error="Too many attempts. Please wait a few minutes.", status_code=429)
    payload = otp.verify(db, secret_key=settings.secret_key, identifier=ident.value, purpose="login", code=code,
                         max_attempts=settings.otp_max_attempts)
    user = users.find_by_identifier(db, ident)
    if payload is None or not user or user["status"] != "approved":
        return render(request, "verify.html", user=None, purpose="login", ident=ident, rd=rd,
                      error="That code is invalid or has expired. Check it and try again, or request a new one.",
                      status_code=400)
    token = sessions.create(db, user_id=user["id"], days=settings.session_days,
                            max_sessions=settings.max_sessions_per_user, ip=ip,
                            ua=request.headers.get("user-agent", ""), secret=settings.secret_key)
    db.exec("UPDATE users SET last_login_at=? WHERE id=?", (utcnow(), user["id"]))
    db.audit("login", actor=user["id"], target=f"user:{user['id']}", details=ident.kind)
    resp = RedirectResponse(safe_redirect_target(settings, rd), status_code=303)
    set_cookie(resp, settings, sessions.COOKIE_NAME, token, max_age=settings.session_days * 86400)
    return resp


@router.post("/logout")
async def logout(request: Request, csrf_token: str = Form(""), db: Database = Depends(db_dep),
                 settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    sessions.destroy(db, request.cookies.get(sessions.COOKIE_NAME))
    resp = RedirectResponse("/", status_code=303)
    clear_cookie(resp, settings, sessions.COOKIE_NAME)
    return resp


@router.get("/apps")
async def launcher(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    user = current_user(request)
    if not user or user["status"] != "approved":
        return RedirectResponse("/login?rd=/apps", status_code=303)
    mine = apps_svc.entitled_apps(db, user)
    mine_slugs = {a["slug"] for a in mine}
    others = [a for a in apps_svc.list_enabled(db) if a["slug"] not in mine_slugs and a["access"] != "admin"]
    pending = {s for r in db.q(
        "SELECT requested_apps FROM access_requests WHERE user_id=? AND status='pending'", (user["id"],))
        for s in json.loads(r["requested_apps"])}
    return render(request, "apps.html", user=user, mine=mine, others=others, pending=pending)


@router.get("/apps/{slug}/no-access")
async def no_access(request: Request, slug: str, db: Database = Depends(db_dep)):
    user = current_user(request)
    if not user:
        return RedirectResponse(f"/login?rd=/apps/{slug}/no-access", status_code=303)
    app = apps_svc.get_app(db, slug)
    if not app or not app["enabled"] or app["access"] == "admin":
        return render(request, "error.html", user=user, title="Not found", message="That app doesn't exist.", status_code=404)
    pending = db.one("SELECT 1 FROM access_requests r WHERE r.user_id=? AND r.status='pending' AND r.requested_apps LIKE ?",
                     (user["id"], f'%"{slug}"%'))
    return render(request, "no_access.html", user=user, app=app, pending=bool(pending))


@router.post("/apps/{slug}/request")
async def request_app(request: Request, slug: str, message: str = Form(""), csrf_token: str = Form(""),
                      db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    user = current_user(request)
    if not user or user["status"] != "approved":
        return RedirectResponse("/login", status_code=303)
    app = apps_svc.get_app(db, slug)
    if not app or not app["enabled"] or app["access"] == "admin":
        return RedirectResponse("/apps", status_code=303)
    if not limiter.allow(f"apprequest:{user['id']}", 5, 3600):
        return RedirectResponse(f"/apps/{slug}/no-access", status_code=303)
    exists = db.one("SELECT 1 FROM access_requests WHERE user_id=? AND status='pending' AND requested_apps LIKE ?",
                    (user["id"], f'%"{slug}"%'))
    if not exists:
        cur = db.exec("INSERT INTO access_requests(user_id, message, requested_apps, status, created_at) VALUES(?,?,?,?,?)",
                      (user["id"], message.strip()[:1000], json.dumps([slug]), "pending", utcnow()))
        db.audit("request.created", actor=user["id"], target=f"request:{cur.lastrowid}", details=slug)
        await notify.to_admin(settings, subject=f"[Beta] {users.label(user)} requests access to {app['name']}",
                              text=f"Message: {message.strip() or '-'}\n\nReview: {settings.admin_url}/admin/requests/{cur.lastrowid}")
    return RedirectResponse(f"/apps/{slug}/no-access", status_code=303)


# --------------------------------------------------------------------------- forward_auth (Caddy)

@router.get("/auth/verify")
async def forward_auth(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    """Caddy calls this for every request to <slug>.<base_domain>.
    200 → allowed (identity headers copied to the app); 302 → send the browser to log in / no-access; 404 → unknown app."""
    fhost = host_of(request)
    uri = request.headers.get("x-forwarded-uri", "/")
    proto = request.headers.get("x-forwarded-proto", settings.public_scheme)
    method = request.headers.get("x-forwarded-method", "GET")
    slug = apps_svc.slug_from_host(fhost, settings.base_domain)
    app = apps_svc.get_app(db, slug) if slug else None
    if not app or not app["enabled"]:
        return Response(status_code=404)
    user = current_user(request)
    original = f"{proto}://{fhost}{uri}"
    if not user:
        return RedirectResponse(f"{settings.portal_url}/login?rd={quote(original, safe='')}", status_code=302)
    if not apps_svc.is_entitled(db, user, app):
        return RedirectResponse(f"{settings.portal_url}/apps/{app['slug']}/no-access", status_code=302)
    stats.record_event(db, user_id=user["id"], app_slug=app["slug"], path=uri, method=method,
                       ua=request.headers.get("user-agent", ""))
    headers = {
        "X-Beta-User-Id": str(user["id"]),
        "X-Beta-User-Email": user["email"] or "",
        "X-Beta-User-Phone": user["phone"] or "",
        "X-Beta-User-Name": (user["name"] or "").encode("ascii", "ignore").decode(),
        "X-Beta-User-Admin": "1" if user["is_admin"] else "0",
        "X-Beta-App": app["slug"],
    }
    return Response(status_code=200, headers=headers)
