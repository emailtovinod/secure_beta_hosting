"""Cloudflare Turnstile server-side verification."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger("portal.turnstile")
SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


async def verify(secret: str, token: str, remote_ip: str | None) -> bool:
    if not secret:
        # Only reachable in local mode (prod config requires a secret).
        return True
    if not token:
        return False
    data = {"secret": secret, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            r = await client.post(SITEVERIFY, data=data)
            body = r.json()
    except Exception as exc:  # network trouble → fail closed
        log.warning("turnstile verify failed: %s", exc)
        return False
    if not body.get("success"):
        log.info("turnstile rejected: %s", body.get("error-codes"))
    return bool(body.get("success"))
