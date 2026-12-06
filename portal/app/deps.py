"""Shared FastAPI dependencies, template env, CSRF and security helpers."""
from __future__ import annotations

import hmac
import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeSerializer
from pathlib import Path

from .config import Settings, get_settings
from .db import Database
from .services import sessions

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

CSRF_COOKIE = "beta_csrf"


def db_dep(request: Request) -> Database:
    return request.app.state.db


def settings_dep() -> Settings:
    return get_settings()


def client_ip(request: Request) -> str:
    # Caddy/cloudflared sit in front; CF-Connecting-IP is set by Cloudflare, X-Forwarded-For by Caddy.
    return (request.headers.get("cf-connecting-ip")
            or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            or (request.client.host if request.client else ""))


def host_of(request: Request) -> str:
    return (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].split(":")[0].strip().lower()


def current_user(request: Request):
    settings = get_settings()
    token = request.cookies.get(sessions.COOKIE_NAME)
    return sessions.resolve(request.app.state.db, token, days=settings.session_days)


def set_cookie(response, settings: Settings, name: str, value: str, *, max_age: int, http_only: bool = True) -> None:
    response.set_cookie(
        name, value, max_age=max_age, httponly=http_only, secure=settings.cookie_secure, samesite="lax",
        domain=settings.cookie_domain or None, path="/",
    )


def clear_cookie(response, settings: Settings, name: str) -> None:
    response.delete_cookie(name, domain=settings.cookie_domain or None, path="/")


# ---- CSRF: double-submit token (cookie + hidden field), signed so it can't be forged ----------------

def _signer(settings: Settings) -> URLSafeSerializer:
    return URLSafeSerializer(settings.secret_key, salt="csrf")


def csrf_token(request: Request) -> str:
    """Return the request's CSRF token, creating one if needed (stored on request.state for the response)."""
    settings = get_settings()
    raw = request.cookies.get(CSRF_COOKIE)
    if raw:
        try:
            _signer(settings).loads(raw)
            request.state.csrf_cookie = raw
            return raw
        except BadSignature:
            pass
    raw = _signer(settings).dumps(secrets.token_urlsafe(16))
    request.state.csrf_cookie = raw
    request.state.csrf_new = True
    return raw


def require_csrf(request: Request, form_token: str | None) -> None:
    cookie = request.cookies.get(CSRF_COOKIE) or ""
    if not cookie or not form_token or not hmac.compare_digest(cookie, form_token):
        raise HTTPException(status_code=403, detail="Form expired or invalid. Please reload and try again.")
    try:
        _signer(get_settings()).loads(cookie)
    except BadSignature:
        raise HTTPException(status_code=403, detail="Form expired or invalid. Please reload and try again.")


def safe_redirect_target(settings: Settings, rd: str | None) -> str:
    """Only allow redirects back to our own domain family."""
    if not rd:
        return "/apps"
    if rd.startswith("/") and not rd.startswith("//"):
        return rd
    try:
        p = urlparse(rd)
    except ValueError:
        return "/apps"
    host = (p.hostname or "").lower()
    if p.scheme in ("http", "https") and (host == settings.base_domain or host.endswith("." + settings.base_domain)):
        return rd
    return "/apps"


def render(request: Request, name: str, **ctx):
    settings = get_settings()
    user = ctx.pop("user", None)
    if user is None and "user" not in ctx:
        user = current_user(request)
    token = csrf_token(request)
    status_code = ctx.pop("status_code", 200)
    response = templates.TemplateResponse(
        request, name,
        {"settings": settings, "user": user, "csrf_token": token, "is_admin_host": host_of(request) == settings.admin_host, **ctx},
        status_code=status_code,
    )
    if getattr(request.state, "csrf_new", False):
        set_cookie(response, settings, CSRF_COOKIE, token, max_age=60 * 60 * 12)
    return response
