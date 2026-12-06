"""Meta WhatsApp webhook: verification handshake + signed delivery/status callbacks."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, Depends, Query, Request, Response

from ..config import Settings
from ..db import Database
from ..deps import db_dep, settings_dep

log = logging.getLogger("portal.webhooks")
router = APIRouter(prefix="/webhooks")


@router.get("/whatsapp")
async def wa_verify(hub_mode: str = Query("", alias="hub.mode"), hub_token: str = Query("", alias="hub.verify_token"),
                    hub_challenge: str = Query("", alias="hub.challenge"), settings: Settings = Depends(settings_dep)):
    if hub_mode == "subscribe" and settings.wa_webhook_verify_token and hmac.compare_digest(hub_token, settings.wa_webhook_verify_token):
        return Response(hub_challenge, media_type="text/plain")
    return Response(status_code=403)


@router.post("/whatsapp")
async def wa_events(request: Request, db: Database = Depends(db_dep), settings: Settings = Depends(settings_dep)):
    body = await request.body()
    sig = request.headers.get("x-hub-signature-256", "")
    if not settings.wa_app_secret or not sig.startswith("sha256="):
        return Response(status_code=403)
    expected = hmac.new(settings.wa_app_secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig[7:]):
        return Response(status_code=403)
    try:
        data = json.loads(body)
    except ValueError:
        return Response(status_code=400)
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for st in value.get("statuses", []):
                if st.get("status") in ("failed", "undelivered"):
                    db.audit("whatsapp.status", target=st.get("recipient_id", ""),
                             details=json.dumps({"status": st.get("status"), "errors": st.get("errors")})[:1500])
            for msg in value.get("messages", []):
                # Inbound messages are not processed (no chat bot); logged for visibility only.
                db.audit("whatsapp.inbound", target=msg.get("from", ""), details=msg.get("type", ""))
    return Response(status_code=200)
