"""Beta portal — FastAPI application factory."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, get_settings
from .db import Database
from .deps import render
from .routers import admin, auth, public, webhooks
from .routers.admin import _Redirect
from .services import apps as apps_svc
from .services import mailer, notify, otp, stats, users

log = logging.getLogger("portal")

CSP = ("default-src 'self'; script-src 'self' https://challenges.cloudflare.com; "
       "frame-src https://challenges.cloudflare.com; style-src 'self'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'; "
       "object-src 'none'")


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

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        start = time.monotonic()
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["Server-Timing"] = f"app;dur={(time.monotonic() - start) * 1000:.0f}"
        return response

    @app.exception_handler(_Redirect)
    async def _redir(request: Request, exc: _Redirect):
        return RedirectResponse(exc.url, status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_exc(request: Request, exc: HTTPException):
        if request.url.path.startswith(("/auth/verify", "/webhooks")):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        titles = {403: "Not allowed", 404: "Not found", 429: "Slow down"}
        return render(request, "error.html", title=titles.get(exc.status_code, "Something went wrong"),
                      message=exc.detail if isinstance(exc.detail, str) else "", status_code=exc.status_code)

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

    if settings.is_local:
        @app.get("/dev/outbox")
        async def dev_outbox(request: Request):
            """Local only: shows console-provider messages so you can read OTP codes."""
            return render(request, "dev_outbox.html", messages=list(reversed(mailer.OUTBOX)))

        @app.get("/dev/outbox.json")
        async def dev_outbox_json():
            return JSONResponse(list(mailer.OUTBOX))

    return app


app = create_app()
