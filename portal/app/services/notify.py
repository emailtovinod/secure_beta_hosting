"""Outbound notifications to admins and testers, routed by identifier kind."""
from __future__ import annotations

import logging

from ..config import Settings
from . import mailer, whatsapp

log = logging.getLogger("portal.notify")


async def send_otp(settings: Settings, kind: str, value: str, code: str, purpose: str) -> None:
    minutes = max(1, settings.otp_ttl_seconds // 60)
    if kind == "email":
        what = "confirm your access request" if purpose == "request" else "sign in"
        await mailer.send_email(
            settings, value,
            subject=f"{code} is your beta portal code",
            text=(f"Use this code to {what}: {code}\n\nIt expires in {minutes} minutes. "
                  f"If you didn't request it, ignore this email.\n\n{settings.portal_url}"),
        )
    else:
        await whatsapp.send_otp(settings, value, code)


async def to_user(settings: Settings, user, subject: str, text: str) -> None:
    """Send on WhatsApp when the tester has a confirmed number, otherwise (or if that fails) by email.
    Only contacts the tester has confirmed with a code are used, so nobody else gets our messages."""
    channels = []
    if user["phone"] and user["phone_verified"]:
        channels.append(("whatsapp", user["phone"]))
    if user["email"] and user["email_verified"]:
        channels.append(("email", user["email"]))
    for channel, to in channels:
        try:
            if channel == "whatsapp":
                await whatsapp.send_notify(settings, to, f"{subject}. {text}")
            else:
                await mailer.send_email(settings, to, subject, text)
            return
        except Exception as exc:  # never break the admin flow on a delivery failure
            log.error("notify user %s via %s failed: %s", user["id"], channel, exc)


async def to_admin(settings: Settings, subject: str, text: str) -> None:
    try:
        if settings.admin_notify_email:
            await mailer.send_email(settings, settings.admin_notify_email, subject, text)
    except Exception as exc:
        log.error("admin email failed: %s", exc)
    if settings.admin_notify_whatsapp:
        try:
            await whatsapp.send_notify(settings, settings.admin_notify_whatsapp, f"{subject}. {text}")
        except Exception as exc:
            log.error("admin whatsapp failed: %s", exc)
