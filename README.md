# secure_beta_hosting

Host one or more **beta apps at home**, exposed only through a **Cloudflare Tunnel**, behind a small **access-request portal**:

- Testers request access with their **WhatsApp number (the primary sign-in channel) or an email address**, prove ownership with a one-time code, and wait for your approval. Sign-in is WhatsApp-first with email as the alternative; a tester can add and confirm the other channel later under *Sign-in options*.
- The interface targets **WCAG 2.2 AA** (keyboard-only use, screen-reader announcements, contrast, 44px targets, reduced motion, dark mode); see `docs/10-accessibility.md`.
- You get an **email (and optional WhatsApp) notification**, approve in an admin UI, and the tester can **sign in with an OTP** and open the apps you granted.
- **Every app is a subdomain** (`<slug>.yourdomain.com`), defined in one file; adding app #2 needs no Cloudflare changes.
- **Usage statistics** per app and tester, CSV export, weekly digest.
- Zero inbound ports at home, Cloudflare WAF/rate limiting/Turnstile at the edge, Cloudflare Access double-locking the admin host, hardened containers.
- Cost: your domain renewal + a few rupees of WhatsApp messages. Cloudflare, Brevo, and the software are free.

Start with **[RUNBOOK.md](RUNBOOK.md)** — a phased, prescriptive procedure from local test to go-live.

## 10-minute local try-out

```bash
git clone https://github.com/emailtovinod/secure_beta_hosting.git && cd secure_beta_hosting
cp deploy/.env.local.example deploy/.env
echo "127.0.0.1 beta.local.test admin.local.test demo.local.test" | sudo tee -a /etc/hosts
make local
```
Open `https://beta.local.test` (accept Caddy's local certificate or trust it, see RUNBOOK Phase 1.5), request access, read the code in Mailpit at `http://127.0.0.1:8025`, approve it at `https://admin.local.test/admin` as `admin@example.com`, sign in as the tester, open the demo app. Scripted version: `./scripts/smoke-test.sh stack`.

## Layout

```
RUNBOOK.md            the procedure (Phases 0–9)
docs/                 deep-dives: architecture, local setup, Cloudflare, WhatsApp, email, app integration,
                      hardening, operations, cost
deploy/apps.yml       YOUR APP REGISTRY — one entry per app (slug, image, port, access)
deploy/               docker-compose.yml (prod), docker-compose.local.yml (local), caddy/, generated/, .env.example
portal/               FastAPI portal (gate, OTP auth, admin, stats) + tests
scripts/              render_apps.py, bootstrap-host.sh, backup.sh, restore.sh, smoke-test.sh
Makefile              make local | test | render | config | caddy-validate | prod-up | backup
```

## How a request reaches an app

```
browser ─TLS─▶ Cloudflare edge ─tunnel─▶ cloudflared ─▶ caddy ─forward_auth─▶ portal /auth/verify
                                                           │                      │ 200 + X-Beta-User-* headers
                                                           └──────── reverse_proxy ▶ your app container
```
If the portal answers 302 (no session / not entitled) Caddy sends the browser to the portal's login or "request access" page instead.

## Requirements

Local: Docker + Compose v2, make, python3. Server: Ubuntu/Debian/Raspberry Pi OS 64-bit (bootstrap script installs Docker). Cloud: a domain on Cloudflare DNS (free), a Cloudflare Zero Trust team (free), a Brevo account (free), a Meta developer account for WhatsApp (pay-per-message).
