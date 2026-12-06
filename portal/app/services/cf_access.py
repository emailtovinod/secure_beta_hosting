"""Validate Cloudflare Access JWTs (Cf-Access-Jwt-Assertion) for the admin hostname."""
from __future__ import annotations

import logging
import time

import httpx
import jwt
from jwt import PyJWK

log = logging.getLogger("portal.cf_access")

_cache: dict[str, tuple[float, dict]] = {}
CACHE_TTL = 3600


async def _jwks(team: str) -> dict:
    url = f"https://{team}.cloudflareaccess.com/cdn-cgi/access/certs"
    now = time.time()
    hit = _cache.get(url)
    if hit and hit[0] > now:
        return hit[1]
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(url)
        r.raise_for_status()
        data = r.json()
    _cache[url] = (now + CACHE_TTL, data)
    return data


async def verify_access_jwt(token: str, team: str, aud: str) -> dict | None:
    """Return the token claims if valid for this team/aud, else None."""
    if not token or not team or not aud:
        return None
    try:
        header = jwt.get_unverified_header(token)
        keys = await _jwks(team)
        key = next((k for k in keys.get("keys", []) if k.get("kid") == header.get("kid")), None)
        if key is None:
            _cache.clear()  # rotation → refetch once
            keys = await _jwks(team)
            key = next((k for k in keys.get("keys", []) if k.get("kid") == header.get("kid")), None)
        if key is None:
            return None
        claims = jwt.decode(
            token,
            PyJWK.from_dict(key).key,
            algorithms=["RS256"],
            audience=aud,
            issuer=f"https://{team}.cloudflareaccess.com",
        )
        return claims
    except Exception as exc:
        log.info("Access JWT rejected: %s", exc)
        return None
