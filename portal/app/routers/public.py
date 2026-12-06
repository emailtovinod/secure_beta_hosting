"""Landing page and the access-request flow (form → OTP proof of ownership → pending request)."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from ..config import Settings
from ..db import Database, utcnow
from ..deps import client_ip, current_user, db_dep, render, require_csrf, settings_dep
from ..services import apps as apps_svc
from ..services import notify, otp, turnstile, users
from ..services.identifiers import Identifier, InvalidIdentifier, classify, classify_optional, example_phone
from ..services.ratelimit import limiter
from ..services.sessions import ip_hash

log = logging.getLogger("portal.public")
router = APIRouter()


def _requestable_apps(db: Database) -> list:
    return [a for a in apps_svc.list_enabled(db) if a["access"] != "admin"]


@router.get("/")
async def index(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    user = current_user(request)
    if user and user["status"] == "approved":
        return RedirectResponse("/apps", status_code=303)
    return render(request, "index.html", user=user, apps=_requestable_apps(db))


@router.get("/request")
async def request_form(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    return render(request, "request.html", apps=_requestable_apps(db), form={}, errors={},
                  phone_example=example_phone(settings.default_phone_region))


@router.post("/request")
async def request_submit(
    request: Request,
    name: str = Form(""),
    contact: str = Form(""),
    contact2: str = Form(""),
    message: str = Form(""),
    apps: list[str] = Form([]),
    consent: str = Form(""),
    csrf_token: str = Form(""),
    cf_turnstile_response: str = Form("", alias="cf-turnstile-response"),
    db: Database = Depends(db_dep),
    settings: Settings = Depends(settings_dep),
):
    require_csrf(request, csrf_token)
    errors: dict[str, str] = {}
    form = {"name": name.strip(), "contact": contact.strip(), "contact2": contact2.strip(),
            "message": message.strip()[:1000], "apps": apps, "consent": consent}
    ident: Identifier | None = None
    ident2: Identifier | None = None

    if not form["name"] or len(form["name"]) > 80:
        errors["name"] = "Tell us your name (up to 80 characters)."
    try:
        ident = classify(contact, settings.default_phone_region)
    except InvalidIdentifier as e:
        errors["contact"] = e.message
    try:
        ident2 = classify_optional(contact2, settings.default_phone_region)
        if ident and ident2 and ident2.kind == ident.kind:
            errors["contact2"] = "Add the other kind of contact here (an email if you gave a phone, or vice-versa)."
    except InvalidIdentifier as e:
        errors["contact2"] = e.message
    requestable = {a["slug"] for a in _requestable_apps(db)}
    chosen = [a for a in apps if a in requestable]
    if requestable and not chosen:
        errors["apps"] = "Pick at least one app you'd like to test."
    if consent != "yes":
        errors["consent"] = "Please confirm you agree to the beta terms."

    ip = client_ip(request)
    if not errors and not await turnstile.verify(settings.turnstile_secret_key, cf_turnstile_response, ip):
        errors["turnstile"] = "We couldn't verify you're human. Please try again."
    if not errors and not (limiter.allow(f"req:ip:{ip}", 10, 3600) and limiter.allow(f"req:id:{ident.value}", 5, 3600)):
        errors["contact"] = "Too many attempts from here. Please wait a while and try again."

    if errors:
        return render(request, "request.html", apps=_requestable_apps(db), form=form, errors=errors,
                      phone_example=example_phone(settings.default_phone_region), status_code=400)

    existing = users.find_by_identifier(db, ident)
    if existing and existing["status"] == "approved":
        return render(request, "request_done.html", state="already_approved", ident=ident)
    if existing and existing["status"] == "pending" and db.one(
            "SELECT 1 FROM access_requests WHERE user_id=? AND status='pending'", (existing["id"],)):
        return render(request, "request_done.html", state="already_pending", ident=ident)

    payload = {"name": form["name"], "message": form["message"], "apps": chosen,
               "contact2": ident2.value if ident2 else None, "contact2_kind": ident2.kind if ident2 else None,
               "ip_hash": ip_hash(ip, settings.secret_key)}
    try:
        code = otp.issue(db, secret_key=settings.secret_key, identifier=ident.value, purpose="request",
                         ttl=settings.otp_ttl_seconds, cooldown=settings.otp_resend_cooldown_seconds, payload=payload)
    except otp.TooSoon as e:
        errors["contact"] = f"We just sent a code to this contact. Wait {e.retry_in}s before requesting another."
        return render(request, "request.html", apps=_requestable_apps(db), form=form, errors=errors,
                      phone_example=example_phone(settings.default_phone_region), status_code=429)
    try:
        await notify.send_otp(settings, ident.kind, ident.value, code, "request")
    except Exception as exc:
        log.error("otp delivery failed for request: %s", exc)
        errors["contact"] = ("We couldn't deliver a code to that contact right now. Check it and try again, "
                             "or use the other contact method.")
        return render(request, "request.html", apps=_requestable_apps(db), form=form, errors=errors,
                      phone_example=example_phone(settings.default_phone_region), status_code=502)
    return render(request, "verify.html", purpose="request", ident=ident, rd="", error=None)


@router.post("/request/resend")
async def request_resend(request: Request, identifier: str = Form(...), csrf_token: str = Form(""),
                         db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    return await _resend(request, db, settings, identifier, "request", "")


async def _resend(request: Request, db: Database, settings: Settings, identifier: str, purpose: str, rd: str):
    try:
        ident = classify(identifier, settings.default_phone_region)
    except InvalidIdentifier:
        return RedirectResponse("/", status_code=303)
    ip = client_ip(request)
    if not limiter.allow(f"resend:{ident.value}", 3, 900) or not limiter.allow(f"resend:ip:{ip}", 10, 900):
        return render(request, "verify.html", purpose=purpose, ident=ident, rd=rd,
                      error="Too many resend attempts. Please wait a few minutes.", status_code=429)
    payload = otp.last_payload(db, ident.value, purpose)
    if purpose == "login":
        u = users.find_by_identifier(db, ident)
        if not (u and u["status"] == "approved"):
            return render(request, "verify.html", purpose=purpose, ident=ident, rd=rd, error=None)
    elif payload is None:
        return RedirectResponse("/request", status_code=303)
    try:
        code = otp.issue(db, secret_key=settings.secret_key, identifier=ident.value, purpose=purpose,
                         ttl=settings.otp_ttl_seconds, cooldown=settings.otp_resend_cooldown_seconds, payload=payload)
        await notify.send_otp(settings, ident.kind, ident.value, code, purpose)
    except otp.TooSoon as e:
        return render(request, "verify.html", purpose=purpose, ident=ident, rd=rd,
                      error=f"Please wait {e.retry_in}s before requesting a new code.", status_code=429)
    except Exception as exc:
        log.error("resend failed: %s", exc)
        return render(request, "verify.html", purpose=purpose, ident=ident, rd=rd,
                      error="We couldn't send a new code right now. Try again shortly.", status_code=502)
    return render(request, "verify.html", purpose=purpose, ident=ident, rd=rd, error=None, resent=True)


@router.post("/request/verify")
async def request_verify(request: Request, identifier: str = Form(...), code: str = Form(...),
                         csrf_token: str = Form(""), db: Database = Depends(db_dep),
                         settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    try:
        ident = classify(identifier, settings.default_phone_region)
    except InvalidIdentifier:
        return RedirectResponse("/request", status_code=303)
    ip = client_ip(request)
    if not limiter.allow(f"verify:ip:{ip}", 30, 600):
        return render(request, "verify.html", purpose="request", ident=ident, rd="",
                      error="Too many attempts. Please wait a few minutes.", status_code=429)
    payload = otp.verify(db, secret_key=settings.secret_key, identifier=ident.value, purpose="request", code=code,
                         max_attempts=settings.otp_max_attempts)
    if payload is None:
        return render(request, "verify.html", purpose="request", ident=ident, rd="",
                      error="That code is invalid or has expired. Check it and try again, or request a new one.",
                      status_code=400)

    email = ident.value if ident.kind == "email" else (payload.get("contact2") if payload.get("contact2_kind") == "email" else None)
    phone = ident.value if ident.kind == "phone" else (payload.get("contact2") if payload.get("contact2_kind") == "phone" else None)
    user = users.find_by_identifier(db, ident)
    with db.tx() as c:
        if user is None:
            cur = c.execute(
                "INSERT INTO users(email, phone, name, status, is_admin, created_at) VALUES(?,?,?,?,0,?)",
                (email, phone, payload.get("name", ""), "pending", utcnow()))
            user_id = cur.lastrowid
        else:
            user_id = user["id"]
            # fill in a missing secondary contact, never overwrite a verified one
            if email and not user["email"] and not c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                c.execute("UPDATE users SET email=? WHERE id=?", (email, user_id))
            if phone and not user["phone"] and not c.execute("SELECT 1 FROM users WHERE phone=?", (phone,)).fetchone():
                c.execute("UPDATE users SET phone=? WHERE id=?", (phone, user_id))
            if user["status"] in ("denied", "revoked"):
                pass  # keep status; admin decides on the new request
        c.execute(
            "INSERT INTO access_requests(user_id, message, requested_apps, status, created_at, ip_hash) VALUES(?,?,?,?,?,?)",
            (user_id, payload.get("message", ""), json.dumps(payload.get("apps", [])), "pending", utcnow(),
             payload.get("ip_hash", "")))
        req_id = c.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    db.audit("request.created", actor=user_id, target=f"request:{req_id}", details=ident.value)

    app_names = ", ".join(payload.get("apps", [])) or "(no specific app)"
    await notify.to_admin(
        settings,
        subject=f"[Beta] Access request from {payload.get('name', '')} ({ident.display})",
        text=(f"Name: {payload.get('name', '')}\nContact: {ident.display}"
              + (f"\nAlso: {payload.get('contact2')}" if payload.get("contact2") else "")
              + f"\nApps: {app_names}\nMessage: {payload.get('message', '') or '-'}\n\n"
              f"Review: {settings.admin_url}/admin/requests/{req_id}"),
    )
    return render(request, "request_done.html", state="submitted", ident=ident)
