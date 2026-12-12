"""End-to-end: request → OTP → pending → admin approve → login → forward_auth → stats."""
import re

from tests.conftest import csrf, last_code

ADMIN = "admin.local.test"


def _request_access(client, whatsapp="", email="", name="Priya", apps=("demo",)):
    token = csrf(client, "/request")
    data = {"csrf_token": token, "name": name, "whatsapp": whatsapp, "email": email, "message": "testing",
            "consent": "yes"}
    data["apps"] = list(apps)
    r = client.post("/request", data=data)
    assert r.status_code == 200, r.text
    assert "Enter your code" in r.text
    ident = re.search(r'name="identifier" value="([^"]+)"', r.text).group(1)
    code = last_code()
    r = client.post("/request/verify", data={"csrf_token": token, "identifier": ident, "code": code})
    assert r.status_code == 200, r.text
    assert "on the list" in r.text
    return ident


def _login(client, contact):
    token = csrf(client, "/login")
    via = "email" if "@" in contact else "whatsapp"
    r = client.post("/login", data={"csrf_token": token, "contact": contact, "via": via, "rd": ""})
    assert r.status_code == 200, r.text
    ident = re.search(r'name="identifier" value="([^"]+)"', r.text).group(1)
    code = last_code(to=ident)
    r = client.post("/login/verify", data={"csrf_token": token, "identifier": ident, "code": code, "rd": ""})
    return r


def _admin_login(client):
    r = _login(client, "admin@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/apps"


def test_request_form_validation_prompts(client):
    token = csrf(client, "/request")
    r = client.post("/request", data={"csrf_token": token, "name": "", "whatsapp": "", "email": "", "consent": ""})
    assert r.status_code == 400
    assert "Enter your name" in r.text
    assert "Enter your WhatsApp number" in r.text
    assert "agree to the beta terms" in r.text
    # accessible error reporting: summary is announced and linked, fields are flagged and described
    assert 'role="alert"' in r.text and 'href="#whatsapp"' in r.text
    assert 'aria-invalid="true"' in r.text and 'id="whatsapp-error"' in r.text
    assert "<title>Error: " in r.text
    r = client.post("/request", data={"csrf_token": token, "name": "A", "whatsapp": "12345", "consent": "yes", "apps": "demo"})
    assert "too short" in r.text
    r = client.post("/request", data={"csrf_token": token, "name": "A", "email": "a@b", "consent": "yes", "apps": "demo"})
    assert "valid email" in r.text
    r = client.post("/request", data={"csrf_token": token, "name": "A", "whatsapp": "a@example.com", "consent": "yes", "apps": "demo"})
    assert "looks like an email address" in r.text


def test_csrf_required(client):
    r = client.post("/request", data={"name": "x", "email": "a@example.com", "consent": "yes"})
    assert r.status_code == 403


def test_csrf_rejects_posts_from_sibling_app_origins(client):
    """A beta app on a sibling subdomain is same-site and can plant cookies for the parent domain; only the
    portal's own origins may post forms."""
    token = csrf(client, "/login")
    data = {"csrf_token": token, "contact": "admin@example.com", "via": "email"}
    assert client.post("/login", data=data, headers={"origin": "https://demo.local.test"}).status_code == 403
    assert client.post("/login", data=data, headers={"origin": "null"}).status_code == 403
    assert client.post("/login", data=data, headers={"sec-fetch-site": "same-site"}).status_code == 403
    assert client.post("/login", data=data, headers={"referer": "https://demo.local.test/x"}).status_code == 403
    assert client.post("/login", data=data, headers={"origin": "https://beta.local.test"}).status_code == 200
    assert client.post("/logout", data=data, headers={"origin": "https://admin.local.test"}).status_code == 303


def test_full_flow_email_user(client):
    from app.services.mailer import OUTBOX
    ident = _request_access(client, email="Tester@Example.com")
    assert ident == "tester@example.com"
    # admin got an email
    admin_mail = [m for m in OUTBOX if m["to"] == "admin@example.com" and "Access request" in m["subject"]]
    assert admin_mail and "/admin/requests/" in admin_mail[-1]["body"]

    # not approved yet: login shows the neutral code page but sends nothing
    before = len(OUTBOX)
    token = csrf(client, "/login")
    r = client.post("/login", data={"csrf_token": token, "contact": "tester@example.com", "via": "email"})
    assert r.status_code == 200 and "Enter your code" in r.text
    assert len(OUTBOX) == before
    r = client.post("/login/verify", data={"csrf_token": token, "identifier": "tester@example.com", "code": "123456"})
    assert r.status_code == 400

    # forward_auth: anonymous → redirect to login
    r = client.get("/auth/verify", headers={"x-forwarded-host": "demo.local.test", "x-forwarded-uri": "/x",
                                             "x-forwarded-proto": "https"})
    assert r.status_code == 302 and r.headers["location"].startswith("https://beta.local.test/login?rd=https%3A%2F%2Fdemo.local.test%2Fx")
    # unknown app → 404
    r = client.get("/auth/verify", headers={"x-forwarded-host": "nope.local.test"})
    assert r.status_code == 404

    # admin approves (also grants per-app 'secret')
    _admin_login(client)
    r = client.get("/admin/requests", headers={"host": ADMIN})
    assert r.status_code == 200 and "Priya" in r.text
    req_id = re.search(r"/admin/requests/(\d+)", r.text).group(1)
    token = csrf(client, f"/admin/requests/{req_id}", host=ADMIN)
    r = client.post(f"/admin/requests/{req_id}/approve", headers={"host": ADMIN},
                    data={"csrf_token": token, "grants": "secret", "note": "ok"})
    assert r.status_code == 303
    approved_mail = [m for m in OUTBOX if m["to"] == "tester@example.com" and "approved" in m["subject"]]
    assert approved_mail and "https://demo.local.test" in approved_mail[-1]["body"]
    db = client.app.state.db
    u = db.one("SELECT * FROM users WHERE email='tester@example.com'")
    assert u["status"] == "approved" and u["email_verified"] == 1

    # admin logs out, tester logs in
    client.cookies.clear()
    r = _login(client, "tester@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/apps"
    r = client.get("/apps")
    assert r.status_code == 200 and "Demo App</h3>" in r.text and "Secret App</h3>" in r.text and "Staging" not in r.text
    assert "https://demo.local.test" in r.text and "https://secret.local.test" in r.text

    # forward_auth allows and emits identity headers, records usage
    r = client.get("/auth/verify", headers={"x-forwarded-host": "demo.local.test", "x-forwarded-uri": "/page",
                                             "x-forwarded-method": "GET", "user-agent": "Mozilla/5.0 (iPhone)"})
    assert r.status_code == 200
    assert r.headers["x-beta-user-email"] == "tester@example.com" and r.headers["x-beta-app"] == "demo"
    r = client.get("/auth/verify", headers={"x-forwarded-host": "secret.local.test", "x-forwarded-uri": "/"})
    assert r.status_code == 200
    r = client.get("/auth/verify", headers={"x-forwarded-host": "staging.local.test", "x-forwarded-uri": "/"})
    assert r.status_code == 302 and r.headers["location"].endswith("/apps/staging/no-access")
    # static assets are not counted
    client.get("/auth/verify", headers={"x-forwarded-host": "demo.local.test", "x-forwarded-uri": "/app.css"})
    assert db.one("SELECT COUNT(*) AS n FROM usage_events")["n"] == 2
    assert db.one("SELECT ua_class FROM usage_events ORDER BY id LIMIT 1")["ua_class"] == "mobile"

    # tester cannot reach admin
    r = client.get("/admin", headers={"host": ADMIN})
    assert r.status_code == 303 and "/login" in r.headers["location"]
    r = client.get("/admin")  # wrong host → 404
    assert r.status_code == 404


def test_phone_only_user_and_revoke(client):
    from app.services.mailer import OUTBOX
    ident = _request_access(client, whatsapp="98765 43210", name="Ravi")
    assert ident == "+919876543210"
    assert OUTBOX[-2]["channel"] == "whatsapp"  # OTP went via WhatsApp (last message is the admin email)
    _admin_login(client)
    r = client.get("/admin/requests", headers={"host": ADMIN})
    req_id = re.search(r"/admin/requests/(\d+)", r.text).group(1)
    token = csrf(client, f"/admin/requests/{req_id}", host=ADMIN)
    client.post(f"/admin/requests/{req_id}/approve", headers={"host": ADMIN}, data={"csrf_token": token})
    assert OUTBOX[-1]["channel"] == "whatsapp" and "approved" in OUTBOX[-1]["body"]
    client.cookies.clear()
    r = _login(client, "+91 98765 43210")
    assert r.status_code == 303
    r = client.get("/auth/verify", headers={"x-forwarded-host": "demo.local.test"})
    assert r.status_code == 200 and r.headers["x-beta-user-phone"] == "+919876543210"
    # per_app not granted → no-access
    r = client.get("/auth/verify", headers={"x-forwarded-host": "secret.local.test"})
    assert r.status_code == 302 and "no-access" in r.headers["location"]
    tester_cookies = dict(client.cookies)

    # admin revokes → sessions die
    client.cookies.clear()
    _admin_login(client)
    db = client.app.state.db
    uid = db.one("SELECT id FROM users WHERE phone='+919876543210'")["id"]
    token = csrf(client, f"/admin/users/{uid}", host=ADMIN)
    r = client.post(f"/admin/users/{uid}/status", headers={"host": ADMIN},
                    data={"csrf_token": token, "action": "revoke", "note": "done", "notify_user": "yes"})
    assert r.status_code == 303
    client.cookies.clear()
    for k, v in tester_cookies.items():
        client.cookies.set(k, v, domain="local.test")
    r = client.get("/auth/verify", headers={"x-forwarded-host": "demo.local.test"})
    assert r.status_code == 302 and "/login" in r.headers["location"]


def test_admin_pages_render_and_export(client):
    _admin_login(client)
    for path in ("/admin", "/admin/requests", "/admin/users", "/admin/apps", "/admin/stats", "/admin/audit",
                 "/admin/digest/preview"):
        r = client.get(path, headers={"host": ADMIN})
        assert r.status_code == 200, path
    r = client.get("/admin/stats", headers={"host": ADMIN})
    assert "<svg" in r.text
    r = client.get("/admin/export/users.csv", headers={"host": ADMIN})
    assert r.status_code == 200 and r.text.startswith("id,name,email")
    # toggle an app off → forward_auth 404s
    token = csrf(client, "/admin/apps", host=ADMIN)
    client.post("/admin/apps/demo/toggle", headers={"host": ADMIN}, data={"csrf_token": token})
    r = client.get("/auth/verify", headers={"x-forwarded-host": "demo.local.test"})
    assert r.status_code == 404


def test_security_headers_and_open_redirect(client):
    r = client.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    from app.config import get_settings
    from app.deps import safe_redirect_target
    s = get_settings()
    assert safe_redirect_target(s, "https://evil.com/") == "/apps"
    assert safe_redirect_target(s, "//evil.com") == "/apps"
    assert safe_redirect_target(s, "https://demo.local.test/x") == "https://demo.local.test/x"
    assert safe_redirect_target(s, "/apps/demo/no-access") == "/apps/demo/no-access"
    # browsers read "\\" as "/" and drop tabs/newlines: none of these may leave our domain
    for bad in ("/\\evil.com", "/\\/evil.com", "https://evil.com\\@demo.local.test/", "/\t/evil.com", "https://demo.local.test.evil.com/",
                "javascript:alert(1)", "https://evil.com/?x=.local.test", "/x\nSet-Cookie: a=b"):
        assert safe_redirect_target(s, bad) == "/apps", bad
    assert "max-age=" in r.headers["strict-transport-security"]
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
    assert "base-uri 'none'" in r.headers["content-security-policy"]
    assert client.get("/dev/outbox").status_code == 404   # needs DEV_OUTBOX=true as well as local mode


def test_whatsapp_first_with_email_as_alternative(client):
    """WhatsApp is the default channel; an email typed on the form is only a claim until confirmed; once
    confirmed from 'Sign-in options' it works as an alternative way to sign in."""
    from app.services.mailer import OUTBOX
    r = client.get("/login")
    assert 'type="tel"' in r.text and "Send code on WhatsApp" in r.text and "/login?via=email" in r.text
    r = client.get("/login?via=email&rd=/apps")
    assert 'type="email"' in r.text and "Email me a code" in r.text and "/login?via=whatsapp&amp;rd=/apps" in r.text

    ident = _request_access(client, whatsapp="+91 98765 43210", email="Ravi@Example.com", name="Ravi")
    assert ident == "+919876543210"                       # the code went to WhatsApp, not email
    assert [m["channel"] for m in OUTBOX if m["subject"] == "otp"] == ["whatsapp"]
    db = client.app.state.db
    u = db.one("SELECT * FROM users WHERE phone='+919876543210'")
    assert (u["phone_verified"], u["email"], u["email_verified"]) == (1, "ravi@example.com", 0)

    _admin_login(client)
    r = client.get("/admin/requests", headers={"host": ADMIN})
    req_id = re.search(r"/admin/requests/(\d+)", r.text).group(1)
    r = client.get(f"/admin/requests/{req_id}", headers={"host": ADMIN})
    assert "not confirmed" in r.text
    token = csrf(client, f"/admin/requests/{req_id}", host=ADMIN)
    client.post(f"/admin/requests/{req_id}/approve", headers={"host": ADMIN}, data={"csrf_token": token})
    assert OUTBOX[-1]["channel"] == "whatsapp" and OUTBOX[-1]["to"] == "+919876543210"   # never the unconfirmed email
    client.cookies.clear()

    # the unconfirmed email cannot sign in: neutral page, nothing sent
    before = len(OUTBOX)
    token = csrf(client, "/login")
    r = client.post("/login", data={"csrf_token": token, "contact": "ravi@example.com", "via": "email"})
    assert r.status_code == 200 and "Enter your code" in r.text and len(OUTBOX) == before

    assert _login(client, "98765 43210").status_code == 303
    r = client.get("/account")
    assert r.status_code == 200 and "Add your email address" in r.text and "Add your WhatsApp number" not in r.text
    token = csrf(client, "/account")
    r = client.post("/account/contact", data={"csrf_token": token, "kind": "email", "contact": "nope"})
    assert r.status_code == 400 and "email address" in r.text
    r = client.post("/account/contact", data={"csrf_token": token, "kind": "email", "contact": "ravi@example.com"})
    assert r.status_code == 200 and 'action="/account/verify"' in r.text
    r = client.post("/account/verify", data={"csrf_token": token, "identifier": "ravi@example.com", "code": "000000"})
    assert r.status_code == 400
    r = client.post("/account/verify", data={"csrf_token": token, "identifier": "ravi@example.com",
                                             "code": last_code(channel="email", to="ravi@example.com")})
    assert r.status_code == 200 and "Email address confirmed" in r.text
    client.cookies.clear()
    assert _login(client, "ravi@example.com").status_code == 303


def test_unconfirmed_contact_cannot_squat_or_be_taken_over(client):
    """Mallory lists Victor's email as her second contact. It must not block Victor, sign anyone in to
    Mallory's account, or be attachable to another account without the code."""
    _request_access(client, whatsapp="+91 98765 43210", email="victor@example.com", name="Mallory")
    db = client.app.state.db
    client.cookies.clear()
    assert _request_access(client, email="victor@example.com", name="Victor") == "victor@example.com"
    rows = {r["name"]: r for r in db.q("SELECT * FROM users WHERE is_admin=0")}
    assert rows["Mallory"]["email"] is None and rows["Victor"]["email_verified"] == 1
    assert rows["Mallory"]["id"] != rows["Victor"]["id"]

    # an approved tester cannot attach a contact someone else has confirmed (and learns nothing about it)
    from app.services.mailer import OUTBOX
    db.exec("UPDATE users SET status='approved' WHERE name='Mallory'")
    client.cookies.clear()
    assert _login(client, "+919876543210").status_code == 303
    token = csrf(client, "/account")
    before = len(OUTBOX)
    r = client.post("/account/contact", data={"csrf_token": token, "kind": "email", "contact": "victor@example.com"})
    assert r.status_code == 200 and "Enter your code" in r.text and len(OUTBOX) == before


def test_wrong_guesses_are_capped_across_codes(client, monkeypatch):
    from app.services import otp
    db = client.app.state.db
    kw = dict(secret_key="k" * 40, identifier="a@example.com", purpose="login")
    for _ in range(4):
        otp.issue(db, ttl=600, cooldown=0, **kw)
        for _ in range(5):
            assert otp.verify(db, code="000000", max_attempts=5, daily_attempt_cap=20, **kw) is None
    code = otp.issue(db, ttl=600, cooldown=0, **kw)
    assert otp.verify(db, code=code, max_attempts=5, daily_attempt_cap=20, **kw) is None   # locked for the day
    import pytest
    with pytest.raises(otp.TooMany):
        for _ in range(20):
            otp.issue(db, ttl=600, cooldown=0, daily_cap=15, **kw)


def test_prod_guard_and_fail_closed_default(env, monkeypatch):
    import pytest
    from app.config import Settings
    monkeypatch.delenv("PORTAL_MODE")
    with pytest.raises(ValueError) as e:      # an unset mode is prod, and prod refuses console providers etc.
        Settings()
    msg = str(e.value)
    for needle in ("EMAIL_PROVIDER=console", "WHATSAPP_PROVIDER=console", "TURNSTILE", "SECRET_KEY"):
        assert needle in msg
