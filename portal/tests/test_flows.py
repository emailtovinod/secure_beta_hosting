"""End-to-end: request → OTP → pending → admin approve → login → forward_auth → stats."""
import re

from tests.conftest import csrf, last_code

ADMIN = "admin.local.test"


def _request_access(client, contact, name="Priya", apps=("demo",), contact2=""):
    token = csrf(client, "/request")
    data = {"csrf_token": token, "name": name, "contact": contact, "contact2": contact2, "message": "testing",
            "consent": "yes"}
    data["apps"] = list(apps)
    r = client.post("/request", data=data)
    assert r.status_code == 200, r.text
    assert "Enter your code" in r.text
    ident = re.search(r'name="identifier" value="([^"]+)"', r.text).group(1)
    code = last_code()
    r = client.post("/request/verify", data={"csrf_token": token, "identifier": ident, "code": code})
    assert r.status_code == 200, r.text
    assert "your request is in" in r.text
    return ident


def _login(client, contact):
    token = csrf(client, "/login")
    r = client.post("/login", data={"csrf_token": token, "contact": contact, "rd": ""})
    assert r.status_code == 200
    ident = re.search(r'name="identifier" value="([^"]+)"', r.text).group(1)
    code = last_code(to=ident)
    r = client.post("/login/verify", data={"csrf_token": token, "identifier": ident, "code": code, "rd": ""})
    return r


def _admin_login(client):
    r = _login(client, "admin@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/apps"


def test_request_form_validation_prompts(client):
    token = csrf(client, "/request")
    r = client.post("/request", data={"csrf_token": token, "name": "", "contact": "not-an-id", "consent": ""})
    assert r.status_code == 400
    assert "Tell us your name" in r.text
    assert "either an email address" in r.text
    assert "agree to the beta terms" in r.text
    r = client.post("/request", data={"csrf_token": token, "name": "A", "contact": "12345", "consent": "yes", "apps": "demo"})
    assert "too short" in r.text
    r = client.post("/request", data={"csrf_token": token, "name": "A", "contact": "a@b", "consent": "yes", "apps": "demo"})
    assert "valid email" in r.text


def test_csrf_required(client):
    r = client.post("/request", data={"name": "x", "contact": "a@example.com", "consent": "yes"})
    assert r.status_code == 403


def test_full_flow_email_user(client):
    from app.services.mailer import OUTBOX
    ident = _request_access(client, "Tester@Example.com", contact2="+91 98765 43210")
    assert ident == "tester@example.com"
    # admin got an email
    admin_mail = [m for m in OUTBOX if m["to"] == "admin@example.com" and "Access request" in m["subject"]]
    assert admin_mail and "/admin/requests/" in admin_mail[-1]["body"]

    # not approved yet: login shows the neutral code page but sends nothing
    before = len(OUTBOX)
    token = csrf(client, "/login")
    r = client.post("/login", data={"csrf_token": token, "contact": "tester@example.com"})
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
    # admin also notified on whatsapp? not configured → only email. Tester has phone stored:
    from app.db import Database
    db: Database = client.app.state.db
    u = db.one("SELECT * FROM users WHERE email='tester@example.com'")
    assert u["phone"] == "+919876543210" and u["status"] == "approved"

    # admin logs out, tester logs in
    client.cookies.clear()
    r = _login(client, "tester@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/apps"
    r = client.get("/apps")
    assert r.status_code == 200 and "Open Demo App" in r.text and "Open Secret App" in r.text and "Staging" not in r.text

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
    ident = _request_access(client, "98765 43210", name="Ravi")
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
