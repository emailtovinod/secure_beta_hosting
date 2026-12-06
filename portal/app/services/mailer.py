"""Email delivery: SMTP (STARTTLS) or a console provider for local runs and tests."""
from __future__ import annotations

import logging
from collections import deque
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import aiosmtplib

from ..config import Settings

log = logging.getLogger("portal.mail")

# Console outbox (local mode): newest last. Exposed on /dev/outbox so you can read OTPs locally.
OUTBOX: deque = deque(maxlen=200)


async def send_email(settings: Settings, to: str, subject: str, text: str, html: str | None = None) -> None:
    msg = EmailMessage()
    msg["From"] = settings.mail_from
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")

    if settings.email_provider == "console":
        OUTBOX.append({"channel": "email", "to": to, "subject": subject, "body": text})
        log.info("[console-email] to=%s subject=%r\n%s", to, subject, text)
        return

    await aiosmtplib.send(
        msg,
        hostname=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username or None,
        password=settings.smtp_password or None,
        start_tls=settings.smtp_starttls,
        use_tls=(settings.smtp_port == 465),
        timeout=20,
    )
