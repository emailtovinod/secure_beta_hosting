import os
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    apps_file = tmp_path / "apps.yml"
    apps_file.write_text(textwrap.dedent("""
        apps:
          - slug: demo
            name: Demo App
            image: traefik/whoami:v1.11.0
            port: 80
          - slug: secret
            name: Secret App
            image: example/secret:1.0
            port: 3000
            access: per_app
          - slug: staging
            name: Staging
            image: example/staging:1.0
            port: 8080
            access: admin
    """))
    values = {
        "PORTAL_MODE": "local",
        "BASE_DOMAIN": "local.test",
        "PORTAL_HOST": "beta.local.test",
        "ADMIN_HOST": "admin.local.test",
        "COOKIE_DOMAIN": ".local.test",
        "COOKIE_SECURE": "true",
        "SECRET_KEY": "test-secret-key-0123456789abcdef0123456789abcdef",
        "ADMIN_IDENTIFIERS": "admin@example.com",
        "ADMIN_NOTIFY_EMAIL": "admin@example.com",
        "DEFAULT_PHONE_REGION": "IN",
        "EMAIL_PROVIDER": "console",
        "WHATSAPP_PROVIDER": "console",
        "OTP_RESEND_COOLDOWN_SECONDS": "0",
        "DB_PATH": str(tmp_path / "portal.db"),
        "APPS_FILE": str(apps_file),
        "DIGEST_SCHEDULE": "",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    from app.config import get_settings
    get_settings.cache_clear()
    yield values
    get_settings.cache_clear()


@pytest.fixture()
def client(env):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.services.mailer import OUTBOX
    from app.services.ratelimit import limiter
    OUTBOX.clear()
    limiter.reset()
    app = create_app()
    with TestClient(app, base_url="https://beta.local.test", follow_redirects=False) as c:
        yield c


def last_code(channel=None, to=None):
    import re
    from app.services.mailer import OUTBOX
    for m in reversed(OUTBOX):
        if channel and m["channel"] != channel:
            continue
        if to and m["to"] != to:
            continue
        found = re.search(r"\b(\d{6})\b", m["body"])
        if found:
            return found.group(1)
    raise AssertionError("no OTP in outbox")


def csrf(client, path="/login", host="beta.local.test"):
    r = client.get(path, headers={"host": host})
    assert r.status_code == 200, r.text
    import re
    m = re.search(r'name="csrf_token" value="([^"]+)"', r.text)
    assert m
    return m.group(1)
