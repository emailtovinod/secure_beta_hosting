# 01 — Architecture

## Components

| Component | Runs where | Role |
|---|---|---|
| Cloudflare edge | Cloudflare | DNS, TLS termination (Universal SSL), WAF, rate limiting, Bot Fight Mode, Turnstile, Access (admin host) |
| Cloudflare Tunnel (`cloudflared`) | home, container | Outbound-only connection to Cloudflare; receives requests for `beta.`, `admin.`, `*.<domain>` and forwards them to Caddy |
| Caddy | home, container | Host-based routing; `forward_auth` gate for every app subdomain; security headers; JSON access logs |
| Portal (FastAPI + SQLite) | home, container | Landing + request form, OTP login (email / WhatsApp), app launcher, forward-auth decisions, admin UI, usage stats, notifications |
| Apps (`app_<slug>`) | home, containers | Your images; one per `deploy/apps.yml` entry; reachable only from Caddy |
| Brevo (SMTP) | SaaS, free | Email OTPs + notifications |
| Meta WhatsApp Cloud API | SaaS, per-message | WhatsApp OTPs + notifications |

## Networks (Docker)

```
edge     cloudflared ↔ caddy
backend  caddy ↔ portal            (portal has internet egress for SMTP/Meta/Turnstile)
apps     caddy ↔ app_*  (internal: no internet)
egress   app_* that set egress: true (internet, nothing else)
```
No service publishes a port in production. Locally, Caddy publishes 127.0.0.1:443/80 and Mailpit 127.0.0.1:8025 only.

## Flows

### Request access
```
tester → GET beta/request → form (name, email-or-phone, 2nd contact, apps, consent, Turnstile)
       → POST /request  : validate → Turnstile siteverify → rate limit → issue OTP (hashed, 10 min, 5 tries)
       → OTP delivered by email (SMTP) or WhatsApp (auth template)
       → POST /request/verify : code ok → user(pending) + access_request(pending) → admin notified (email [+WhatsApp])
```
Unverified requests never reach the admin: spam and typos stop at the OTP.

### Approve
```
admin → admin host (Cloudflare Access OTP → portal admin login OTP) → Requests → Approve (+ per-app grants)
      → user.status=approved, grants saved, tester notified on their channel with app links
```

### Login and app hand-off
```
tester → beta/login → identifier → OTP → session cookie (Domain=.<domain>, HttpOnly, Secure, SameSite=Lax, 7d sliding)
       → /apps launcher → https://<slug>.<domain>
caddy  → strips client-sent X-Forwarded-Host and X-Beta-* headers, then
         forward_auth GET portal:/auth/verify (X-Forwarded-Host/Uri/Method set by Caddy, cookies)
         → on 200 proxies to the app with identity headers and WITHOUT the portal's cookies
portal → 200 + X-Beta-User-Id/Email/Phone/Name/Admin + X-Beta-App   (and records a usage event)
       | 302 → beta/login?rd=<original url>        (no session)
       | 302 → beta/apps/<slug>/no-access          (session but not entitled)
       | 404                                       (unknown / disabled app)
caddy  → strips any client-sent X-Beta-* headers, copies the portal's, reverse_proxies to app_<slug>:<port>
```
The app sees a plain HTTP request with trustworthy identity headers. It never sees unauthenticated traffic.

### Usage statistics
Each forward-auth hit (minus static assets) becomes a `usage_events` row; every 10 minutes they are rolled up into `usage_daily (day, app, user, requests)` and raw events older than `USAGE_EVENT_RETENTION_DAYS` are dropped. The admin **Usage** page, CSV exports and the weekly digest read from the roll-up plus today's live events.

## Trust boundaries

1. **Internet → Cloudflare**: TLS, WAF, rate limits, Turnstile, Access (admin). Attackers never see the home IP.
2. **Cloudflare → home**: tunnel token authenticates the connector; traffic arrives only for the configured hostnames.
3. **Caddy → portal**: all authorization decisions; identity headers are stripped from client input and only set from the portal's answer.
4. **Portal → data**: SQLite in a named volume; OTPs hashed with HMAC(SECRET_KEY); sessions stored as SHA-256 of the token; audit log of admin actions.
5. **Apps**: no inbound path except Caddy, no outbound path unless `egress: true`, read-only root FS, no capabilities, resource limits.

## Why the portal does its own OTP instead of Cloudflare Access

Cloudflare Access cannot send one-time PINs to phone numbers and your requirement is that both email and phone must work for login. The portal therefore owns authentication, and Access is used where it fits perfectly: as a second, independent lock on the admin hostname. If you later drop phone login, Access could front every hostname with the same forward-auth wiring left in place.

## Data model (SQLite)
`apps`, `users`, `access_requests` (+ requested apps JSON), `app_grants`, `otp_codes`, `sessions`, `usage_events`, `usage_daily`, `audit_log`, `kv`. Migrations are idempotent and run at start-up (`portal/app/db.py`).
