"""WhatsApp delivery through Meta's Cloud API (or a console provider locally).

OTP messages use an *authentication* template with a copy-code button; notifications use a *utility*
template with a single body variable. See docs/04-whatsapp-setup.md for creating both templates.
"""
from __future__ import annotations

import logging

import httpx

from ..config import Settings
from .mailer import OUTBOX

log = logging.getLogger("portal.whatsapp")


class WhatsAppError(RuntimeError):
    pass


def _to(phone_e164: str) -> str:
    return phone_e164.lstrip("+")


async def _send(settings: Settings, payload: dict) -> dict:
    url = f"https://graph.facebook.com/{settings.wa_graph_version}/{settings.wa_phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {settings.wa_access_token}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(url, json=payload, headers=headers)
    if r.status_code >= 400:
        log.error("whatsapp send failed %s: %s", r.status_code, r.text[:500])
        raise WhatsAppError(f"Meta API {r.status_code}")
    return r.json()


async def send_otp(settings: Settings, phone_e164: str, code: str) -> None:
    if settings.whatsapp_provider == "console":
        OUTBOX.append({"channel": "whatsapp", "to": phone_e164, "subject": "otp", "body": f"Your code is {code}"})
        log.info("[console-whatsapp] to=%s otp=%s", phone_e164, code)
        return
    payload = {
        "messaging_product": "whatsapp",
        "to": _to(phone_e164),
        "type": "template",
        "template": {
            "name": settings.wa_otp_template,
            "language": {"code": settings.wa_otp_template_lang},
            "components": [
                {"type": "body", "parameters": [{"type": "text", "text": code}]},
                {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]},
            ],
        },
    }
    await _send(settings, payload)


async def send_notify(settings: Settings, phone_e164: str, text: str) -> None:
    if settings.whatsapp_provider == "console":
        OUTBOX.append({"channel": "whatsapp", "to": phone_e164, "subject": "notify", "body": text})
        log.info("[console-whatsapp] to=%s text=%r", phone_e164, text)
        return
    # Template body variables may not contain newlines or >4 consecutive spaces.
    clean = " ".join(text.split())[:900]
    payload = {
        "messaging_product": "whatsapp",
        "to": _to(phone_e164),
        "type": "template",
        "template": {
            "name": settings.wa_notify_template,
            "language": {"code": settings.wa_notify_template_lang},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": clean}]}],
        },
    }
    await _send(settings, payload)
