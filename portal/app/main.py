"""Beta portal — FastAPI application factory."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings, get_settings
from .db import Database
from .deps import render
from .routers import admin, auth, public, webhooks
from .routers.admin import _Redirect
from .services import apps as apps_svc
from .services import mailer, notify, otp, stats, users

log = logging.getLogger("portal")

def build_csp(settings: Settings) -> str:
    # form-action also governs where a form post may *redirect* (Chromium enforces this): after sign-in we send
    # people back to the app they came from, and the admin pages post sign-out to the portal host.
    family = f"{settings.public_scheme}://{settings.base_domain} {settings.public_scheme}://*.{settings.base_domain}"
    return ("default-src 'self'; script-src 'self' https://challenges.cloudflare.com; "
            "frame-src https://challenges.cloudflare.com; style-src 'self'; img-src 'self' data:; "
            f"font-src 'self'; connect-src 'self'; form-action 'self' {family}; frame-ancestors 'none'; "
            "base-uri 'none'; object-src 'none'")


async def _housekeeping(app: FastAPI, settings: Settings) -> None:
    """Every 10 minutes: roll up usage, purge OTPs, send the weekly digest when due."""
    while True:
        try:
            db: Database = app.state.db
            stats.rollup(db, retention_days=settings.usage_event_retention_days)
            otp.purge_expired(db)
            try:
                now_local = datetime.now(ZoneInfo(settings.tz))
            except Exception:
                now_local = datetime.now()
            if stats.digest_due(db, settings.digest_schedule, now_local):
                await notify.to_admin(settings, "[Beta] Weekly usage digest", stats.digest_text(db))
        except Exception as exc:  # keep the loop alive
            log.exception("housekeeping failed: %s", exc)
        await asyncio.sleep(600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    db = Database(settings.db_path)
    app.state.db = db
    specs = apps_svc.load_apps(settings.apps_file)
    apps_svc.sync_apps(db, specs)
    users.sync_admins(db, settings)
    log.info("portal started mode=%s apps=%s admins=%d", settings.portal_mode, [s.slug for s in specs], len(settings.admin_list))
    task = asyncio.create_task(_housekeeping(app, settings))
    try:
        yield
    finally:
        task.cancel()
        db.close()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Beta Portal", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

    csp = build_csp(settings)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        start = time.monotonic()
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", csp)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if settings.public_scheme == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/static/") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=3600"   # no secrets in static files
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["Server-Timing"] = f"app;dur={(time.monotonic() - start) * 1000:.0f}"
        return response

    @app.exception_handler(_Redirect)
    async def _redir(request: Request, exc: _Redirect):
        return RedirectResponse(exc.url, status_code=303)

    @app.exception_handler(StarletteHTTPException)   # also covers unknown URLs (raised by Starlette, not FastAPI)
    async def _http_exc(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith(("/auth/verify", "/webhooks")):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        titles = {403: "Not allowed", 404: "Page not found", 405: "Not allowed", 429: "Too many attempts"}
        return render(request, "error.html", title=titles.get(exc.status_code, "Something went wrong"),
                      message=exc.detail if isinstance(exc.detail, str) and exc.status_code not in (404, 405) else
                      "Check the address, or head back to the home page.", status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _val_exc(request: Request, exc: RequestValidationError):
        return render(request, "error.html", title="Invalid input", message="Please check the form and try again.",
                      status_code=400)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    app.include_router(public.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(webhooks.router)

    if settings.is_local and settings.dev_outbox:
        @app.get("/dev/outbox")
        async def dev_outbox(request: Request):
            """Local only: shows console-provider messages so you can read OTP codes."""
            return render(request, "dev_outbox.html", messages=list(reversed(mailer.OUTBOX)))

        @app.get("/dev/outbox.json")
        async def dev_outbox_json():
            return JSONResponse(list(mailer.OUTBOX))

    return app


app = create_app()
