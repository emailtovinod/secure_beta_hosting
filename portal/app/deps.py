"""Shared FastAPI dependencies, template env, CSRF and security helpers."""
from __future__ import annotations

import hashlib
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


def _asset_version() -> str:
    h = hashlib.sha256()
    for f in sorted((Path(__file__).parent / "static").glob("*")):
        h.update(f.read_bytes())
    return h.hexdigest()[:10]


ASSET_V = _asset_version()


def db_dep(request: Request) -> Database:
    return request.app.state.db


def settings_dep() -> Settings:
    return get_settings()


def client_ip(request: Request) -> str:
    # Caddy/cloudflared sit in front; CF-Connecting-IP is set by Cloudflare, X-Forwarded-For by Caddy.
    return (request.headers.get("cf-connecting-ip")
            or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            or (request.client.host if request.client else ""))


def _hostname(raw: str | None) -> str:
    return (raw or "").split(",")[0].split(":")[0].strip().lower()


def host_of(request: Request) -> str:
    """The hostname this request was routed on. Caddy passes the original Host through unchanged, so this is
    what the admin-host check relies on; X-Forwarded-Host is deliberately ignored here (a client can send it)."""
    return _hostname(request.headers.get("host"))


def forwarded_host(request: Request) -> str:
    """For the forward-auth subrequest only: the app hostname being authorised. Caddy strips any
    client-supplied X-Forwarded-Host before setting its own (see deploy/caddy/Caddyfile)."""
    return _hostname(request.headers.get("x-forwarded-host") or request.headers.get("host"))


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


def _same_origin_post(request: Request, settings: Settings) -> bool:
    """Reject form posts that did not come from the portal or admin pages themselves. The beta apps live on
    sibling subdomains: they are same-*site*, so SameSite cookies do not stop them, and they could plant a
    CSRF cookie for the parent domain. The Origin header cannot be forged by a page."""
    allowed = {settings.portal_url.lower(), settings.admin_url.lower()}
    origin = request.headers.get("origin")
    if origin is not None:
        return origin.rstrip("/").lower() in allowed
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return False
    referer = request.headers.get("referer")
    if referer:
        p = urlparse(referer)
        return f"{p.scheme}://{p.netloc}".lower() in allowed
    return True   # no browser metadata at all: non-browser client; the token check below still applies


def require_csrf(request: Request, form_token: str | None) -> None:
    if not _same_origin_post(request, get_settings()):
        raise HTTPException(status_code=403, detail="Form expired or invalid. Please reload and try again.")
    cookie = request.cookies.get(CSRF_COOKIE) or ""
    if not cookie or not form_token or not hmac.compare_digest(cookie, form_token):
        raise HTTPException(status_code=403, detail="Form expired or invalid. Please reload and try again.")
    try:
        _signer(get_settings()).loads(cookie)
    except BadSignature:
        raise HTTPException(status_code=403, detail="Form expired or invalid. Please reload and try again.")


def safe_redirect_target(settings: Settings, rd: str | None) -> str:
    """Only allow redirects back to our own domain family."""
    if not rd or len(rd) > 2000:
        return "/apps"
    # Browsers treat "\\" like "/" and ignore tabs/newlines, so "/\\evil.com" or "https://evil.com\\@ours" would escape.
    if "\\" in rd or any(ord(ch) < 0x21 or ord(ch) == 0x7f for ch in rd):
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
        {"settings": settings, "user": user, "csrf_token": token, "asset_v": ASSET_V, "is_admin_host": host_of(request) == settings.admin_host, **ctx},
        status_code=status_code,
    )
    if getattr(request.state, "csrf_new", False):
        set_cookie(response, settings, CSRF_COOKIE, token, max_age=60 * 60 * 12)
    return response
