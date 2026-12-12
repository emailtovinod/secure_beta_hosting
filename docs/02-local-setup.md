# 02 — Local setup and testing

Two ways to run locally. Use **stack** for the real thing (Caddy, TLS, forward_auth) and **bare** for fast iteration on the portal.

## A. Full stack (recommended)

1. Hosts entries: `127.0.0.1 beta.local.test admin.local.test demo.local.test` (+ one per app). `make render` prints the line.
2. `cp deploy/.env.local.example deploy/.env`
3. `make local` — builds the portal image, starts Caddy (TLS via internal CA on 127.0.0.1:443), portal, Mailpit (SMTP sink + UI on 127.0.0.1:8025) and every app from `deploy/apps.yml`.
4. Browse `https://beta.local.test`. Codes: email → Mailpit, WhatsApp → `https://beta.local.test/dev/outbox` (console provider; requires `DEV_OUTBOX=true`, set in `.env.local.example`). Admin: `https://admin.local.test/admin`, sign in as `admin@example.com`.
5. `./scripts/smoke-test.sh stack` runs the whole journey with curl.
6. `make local-down` to stop; `docker volume rm beta_portal_data` to wipe local data.

Trusting Caddy's CA (optional): copy `/data/caddy/pki/authorities/local/root.crt` out of the caddy container (command in RUNBOOK Phase 1.5) and add it to your OS/browser trust store. Firefox and some Chrome builds keep their own store.

### Switching the local email path
`EMAIL_PROVIDER=smtp` + `SMTP_HOST=mailpit` (default) gives you real SMTP delivery into Mailpit. `EMAIL_PROVIDER=console` logs messages to the portal's outbox page instead (what the unit tests use).

### Testing your real app locally
Set its image/port in `deploy/apps.yml`, `make render && make local`. If the image needs secrets, create `deploy/apps/<slug>.env` (gitignored) and reference it with `env_file:`. If it must write outside volumes, set `read_only: false` for that entry.

## B. Bare portal (no Docker)

```bash
cd portal && pip install -r requirements-dev.txt
PORTAL_MODE=local DEV_OUTBOX=true BASE_DOMAIN=local.test PORTAL_HOST=beta.local.test ADMIN_HOST=admin.local.test \
COOKIE_DOMAIN=.local.test COOKIE_SECURE=false PUBLIC_SCHEME=http \
SECRET_KEY=local-only-secret-key-not-for-production-0000000000 \
ADMIN_IDENTIFIERS=admin@example.com ADMIN_NOTIFY_EMAIL=admin@example.com \
EMAIL_PROVIDER=console WHATSAPP_PROVIDER=console DB_PATH=./data/portal.db APPS_FILE=../deploy/apps.yml \
uvicorn app.main:app --port 8000
```
Then `./scripts/smoke-test.sh bare http://127.0.0.1:8000` (uses `curl --resolve` so hostnames and cookies behave like a browser). Unit tests: `make test`.

## C. Checking the tunnel path before buying anything
`cloudflared tunnel --url https://beta.local.test --no-tls-verify` (Quick Tunnel) gives a throwaway `*.trycloudflare.com` URL that forwards to your local Caddy — handy to show a friend the portal, not for real use (random hostname, no Access, no WAF rules).

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| Browser: certificate warning | Caddy's internal CA not trusted. Accept once, or trust the root (Phase 1.5). |
| `admin.local.test` redirects to login although you signed in | Cookie domain mismatch: `COOKIE_DOMAIN=.local.test` must be set and hosts entries must use `*.local.test`. |
| No OTP in Mailpit | `EMAIL_PROVIDER=smtp` + `SMTP_HOST=mailpit` in `deploy/.env`; check `docker compose logs portal` for `smtp` errors. |
| App shows `502` through Caddy | App container unhealthy / wrong `port:` in `apps.yml`. `docker compose logs app_<slug>`. |
| `Not found` on an app host | Hostname not in `apps.yml` or not rendered: `make render`, then restart Caddy. |
| Portal refuses to start | Message lists the insecure setting; local mode is permissive, prod mode is strict (`PORTAL_MODE`). |
