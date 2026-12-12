"""Landing page and the access-request flow (form → OTP proof of ownership → pending request)."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import RedirectResponse

from ..config import Settings, get_settings
from ..db import Database, utcnow
from ..deps import client_ip, current_user, db_dep, render, require_csrf, settings_dep
from ..services import apps as apps_svc
from ..services import notify, otp, turnstile, users
from ..services.identifiers import Identifier, InvalidIdentifier, classify, clean_text, example_phone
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


def _request_page(request: Request, db: Database, settings: Settings, form: dict, errors: dict, status_code: int = 200):
    return render(request, "request.html", apps=_requestable_apps(db), form=form, errors=errors,
                  phone_example=example_phone(settings.default_phone_region), status_code=status_code)


def verify_page(request: Request, purpose: str, ident: Identifier, rd: str = "", error: str | None = None,
                status_code: int = 200, **ctx):
    settings = get_settings()
    return render(request, "verify.html", purpose=purpose, ident=ident, rd=rd, error=error,
                  minutes=max(1, settings.otp_ttl_seconds // 60), status_code=status_code, **ctx)


async def deliver_code(settings: Settings, ident: Identifier, code: str, purpose: str) -> None:
    """Background delivery for sign-in codes: the response must look and take the same whether or not the
    contact belongs to an approved tester, so delivery never blocks or alters it."""
    try:
        await notify.send_otp(settings, ident.kind, ident.value, code, purpose)
    except Exception as exc:
        log.error("%s otp delivery failed (%s): %s", purpose, ident.kind, exc)


@router.get("/request")
async def request_form(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    return _request_page(request, db, settings, form={}, errors={})


@router.post("/request")
async def request_submit(
    request: Request,
    name: str = Form(""),
    whatsapp: str = Form(""),
    email: str = Form(""),
    message: str = Form(""),
    apps: list[str] = Form([]),
    consent: str = Form(""),
    csrf_token: str = Form(""),
    cf_turnstile_response: str = Form("", alias="cf-turnstile-response"),
    db: Database = Depends(db_dep),
    settings: Settings = Depends(settings_dep),
):
    require_csrf(request, csrf_token)
    region = settings.default_phone_region
    errors: dict[str, str] = {}
    form = {"name": clean_text(name, 81), "whatsapp": whatsapp.strip()[:40], "email": email.strip()[:254],
            "message": message.strip()[:1000], "apps": apps, "consent": consent}
    phone_id: Identifier | None = None
    email_id: Identifier | None = None

    if not form["name"] or len(form["name"]) > 80:
        errors["name"] = "Enter your name (up to 80 characters)."
    if not form["whatsapp"] and not form["email"]:
        errors["whatsapp"] = (f"Enter your WhatsApp number with country code, e.g. {example_phone(region)}. "
                              "No WhatsApp? Leave this empty and enter an email address instead.")
    if form["whatsapp"]:
        try:
            phone_id = classify(form["whatsapp"], region, expect="phone")
        except InvalidIdentifier as e:
            errors["whatsapp"] = e.message
    if form["email"]:
        try:
            email_id = classify(form["email"], region, expect="email")
        except InvalidIdentifier as e:
            errors["email"] = e.message
    requestable = [a["slug"] for a in _requestable_apps(db)]
    chosen = [a for a in apps if a in requestable]
    if len(requestable) == 1:
        chosen = requestable            # nothing to choose between: the form does not ask
    if requestable and not chosen:
        errors["apps"] = "Choose at least one app you'd like to test."
    if consent != "yes":
        errors["consent"] = "Tick the box to confirm you agree to the beta terms."

    # WhatsApp is the primary channel: the code goes there whenever a number is given.
    ident = phone_id or email_id
    ident2 = email_id if phone_id else None
    key = "whatsapp" if phone_id else "email"
    ip = client_ip(request)
    if not errors and not await turnstile.verify(settings.turnstile_secret_key, cf_turnstile_response, ip):
        errors["turnstile"] = "We couldn't confirm you're human. Please try again."
    if not errors and not (limiter.allow(f"req:ip:{ip}", 10, 3600) and limiter.allow(f"req:id:{ident.value}", 5, 3600)):
        errors[key] = "Too many attempts from here. Please wait a while and try again."
    if errors:
        return _request_page(request, db, settings, form, errors, status_code=400)

    existing = users.find_verified(db, ident)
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
                         ttl=settings.otp_ttl_seconds, cooldown=settings.otp_resend_cooldown_seconds, payload=payload,
                         daily_cap=settings.otp_daily_code_cap)
    except otp.TooSoon as e:
        errors[key] = f"We just sent a code to this contact. Wait {e.retry_in} seconds before asking for another."
        return _request_page(request, db, settings, form, errors, status_code=429)
    except otp.TooMany:
        errors[key] = "Too many codes have been sent to this contact today. Please try again tomorrow."
        return _request_page(request, db, settings, form, errors, status_code=429)
    try:
        await notify.send_otp(settings, ident.kind, ident.value, code, "request")
    except Exception as exc:
        log.error("otp delivery failed for request: %s", exc)
        errors[key] = ("We couldn't send a code to that WhatsApp number right now. Check the number, or clear it and use "
                       "an email address instead." if ident.kind == "phone" else
                       "We couldn't send a code to that email address right now. Check it and try again.")
        return _request_page(request, db, settings, form, errors, status_code=502)
    return verify_page(request, "request", ident)


@router.post("/request/resend")
async def request_resend(request: Request, background: BackgroundTasks, identifier: str = Form(...),
                         csrf_token: str = Form(""), db: Database = Depends(db_dep),
                         settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    return await resend(request, background, db, settings, identifier, "request", "")


async def resend(request: Request, background: BackgroundTasks, db: Database, settings: Settings, identifier: str,
                 purpose: str, rd: str):
    try:
        ident = classify(identifier, settings.default_phone_region)
    except InvalidIdentifier:
        return RedirectResponse("/", status_code=303)
    ip = client_ip(request)
    if not limiter.allow(f"resend:{purpose}:{ident.value}", 3, 900) or not limiter.allow(f"resend:ip:{ip}", 10, 900):
        return verify_page(request, purpose, ident, rd, error="Too many new codes requested. Please wait a few minutes.",
                           status_code=429)
    cooldown = settings.otp_resend_cooldown_seconds
    payload = otp.last_payload(db, ident.value, purpose)
    if purpose == "login":
        # Neutral: same answer and timing for approved and unknown contacts (cooldown is enforced on the contact
        # itself, not on the account).
        if cooldown and not limiter.allow(f"resend:cool:{ident.value}", 1, cooldown):
            return verify_page(request, purpose, ident, rd, status_code=429,
                               error=f"Please wait {cooldown} seconds between codes, then try again.")
        u = users.find_verified(db, ident)
        if u and u["status"] == "approved":
            try:
                code = otp.issue(db, secret_key=settings.secret_key, identifier=ident.value, purpose=purpose,
                                 ttl=settings.otp_ttl_seconds, cooldown=0, daily_cap=settings.otp_daily_code_cap)
                background.add_task(deliver_code, settings, ident, code, purpose)
            except otp.TooMany:
                log.warning("daily code cap reached for a sign-in contact")
        return verify_page(request, purpose, ident, rd, resent=True)
    if payload is None:
        return RedirectResponse("/request" if purpose == "request" else "/account", status_code=303)
    if purpose == "link":
        user = current_user(request)
        if not user or user["status"] != "approved" or payload.get("user_id") != user["id"]:
            return RedirectResponse("/account", status_code=303)
    try:
        code = otp.issue(db, secret_key=settings.secret_key, identifier=ident.value, purpose=purpose,
                         ttl=settings.otp_ttl_seconds, cooldown=cooldown, payload=payload,
                         daily_cap=settings.otp_daily_code_cap)
        await notify.send_otp(settings, ident.kind, ident.value, code, purpose)
    except otp.TooSoon as e:
        return verify_page(request, purpose, ident, rd, status_code=429,
                           error=f"Please wait {e.retry_in} seconds before asking for a new code.")
    except otp.TooMany:
        return verify_page(request, purpose, ident, rd, status_code=429,
                           error="Too many codes have been sent to this contact today. Please try again tomorrow.")
    except Exception as exc:
        log.error("resend failed: %s", exc)
        return verify_page(request, purpose, ident, rd, status_code=502,
                           error="We couldn't send a new code right now. Please try again shortly.")
    return verify_page(request, purpose, ident, rd, resent=True)


BAD_CODE = "That code is wrong or has expired. Check it and try again, or ask for a new code."


@router.post("/request/verify")
async def request_verify(request: Request, identifier: str = Form(...), code: str = Form(""),
                         csrf_token: str = Form(""), db: Database = Depends(db_dep),
                         settings: Settings = Depends(settings_dep)):
    require_csrf(request, csrf_token)
    try:
        ident = classify(identifier, settings.default_phone_region)
    except InvalidIdentifier:
        return RedirectResponse("/request", status_code=303)
    ip = client_ip(request)
    if not limiter.allow(f"verify:ip:{ip}", 30, 600):
        return verify_page(request, "request", ident, error="Too many attempts. Please wait a few minutes.", status_code=429)
    payload = otp.verify(db, secret_key=settings.secret_key, identifier=ident.value, purpose="request", code=code,
                         max_attempts=settings.otp_max_attempts, daily_attempt_cap=settings.otp_daily_attempt_cap)
    if payload is None:
        return verify_page(request, "request", ident, error=BAD_CODE, status_code=400)

    col = "email" if ident.kind == "email" else "phone"
    col2 = payload.get("contact2_kind") if payload.get("contact2") else None
    val2 = payload.get("contact2") if col2 in ("email", "phone") and col2 != col else None
    user = users.find_verified(db, ident)
    with db.tx() as c:
        # This person just proved they own the contact; nobody else's unconfirmed claim on it survives.
        users.release_unverified_claims(c, ident, keep_user_id=user["id"] if user else None)
        # The second contact is only a claim until confirmed from "Sign-in options": never take one in use.
        if val2 and c.execute(f"SELECT 1 FROM users WHERE {col2}=?", (val2,)).fetchone():
            val2 = None
        if user is None:
            cur = c.execute(
                f"INSERT INTO users({col}, {col}_verified, name, status, is_admin, created_at) VALUES(?,1,?,?,0,?)",
                (ident.value, payload.get("name", ""), "pending", utcnow()))
            user_id = cur.lastrowid
            if val2:
                c.execute(f"UPDATE users SET {col2}=? WHERE id=?", (val2, user_id))
        else:
            user_id = user["id"]   # status is kept (denied/revoked stay so); the admin decides on the new request
            if val2 and not user[col2]:
                c.execute(f"UPDATE users SET {col2}=? WHERE id=?", (val2, user_id))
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
        text=(f"Name: {payload.get('name', '')}\nContact (confirmed): {ident.display}"
              + (f"\nAlso gave (not confirmed): {payload.get('contact2')}" if payload.get("contact2") else "")
              + f"\nApps: {app_names}\nMessage: {payload.get('message', '') or '-'}\n\n"
              f"Review: {settings.admin_url}/admin/requests/{req_id}"),
    )
    return render(request, "request_done.html", state="submitted", ident=ident)
