# 07 — Security hardening (what is on by default, and what you still do)

## Threat model
Attackers on the internet scanning and probing; curious or compromised testers; a vulnerable app image; a leaked secret. Not in scope: a hostile person on your LAN with physical access.

## Edge (Cloudflare)
| Control | State |
|---|---|
| Origin IP hidden; no inbound ports | Tunnel — by design |
| TLS 1.2+/1.3, HSTS, Always HTTPS | Phase 3 |
| Universal SSL certificates, auto-renewed | automatic |
| WAF managed rules | Phase 7 |
| Rate limiting on OTP endpoints | Phase 7 (1 rule on Free) |
| Bot Fight Mode, Browser Integrity Check | Phase 7 |
| Turnstile on forms | Phase 7 |
| Cloudflare Access (email OTP, your addresses only) on `admin.` | Phase 7 |
| DNSSEC | Phase 3 |
| Cloudflare account 2FA, scoped API tokens, alerts | docs/03 §7 |
| Optional: geo-restriction custom rule, WARP/device posture for admin | optional |

## Portal application
- **Sign-in**: WhatsApp code first, email code as the alternative. Only a contact whose owner has confirmed a code can sign in or receive notifications. A second contact typed on the request form is stored as *not confirmed* (shown as such to admins), cannot block its real owner from registering, and becomes usable only after its owner confirms it under *Sign-in options*.
- **OTP**: 6 digits, HMAC-SHA256 hashed with `SECRET_KEY`, 10-minute expiry, 5 wrong guesses then invalidated, resend cooldown, superseding codes invalidate older ones, constant-time comparison. Per contact and per 24 hours: at most `OTP_DAILY_CODE_CAP` codes sent (15) and `OTP_DAILY_ATTEMPT_CAP` wrong guesses across all codes (20), so asking for fresh codes does not buy more guesses. Trade-off: someone who knows a tester's number can use up that tester's daily allowance; Turnstile and the per-IP limits make this costly, and the other channel still works.
- **No account enumeration**: sign-in shows the same page with the same timing whether or not the contact is approved (the code is delivered after the response is sent, and delivery errors are only logged).
- **Sessions**: 32-byte random token, SHA-256 at rest, sliding 7-day expiry, max 5 concurrent, revoked on admin action; cookie `HttpOnly; Secure; SameSite=Lax; Domain=.<domain>`.
- **CSRF**: signed double-submit token on every POST **and** an origin check: the `Origin` (or `Referer` / `Sec-Fetch-Site`) of a form post must be the portal or admin host. The beta apps live on sibling subdomains, which browsers treat as the same *site*: without this check a compromised app could post forms as a signed-in admin.
- **Redirects**: `rd` must be a relative path or a URL under `<domain>`; backslashes and control characters are rejected (browsers read `/\evil.com` as `//evil.com`).
- **Host trust**: admin pages are served only when the real `Host` is `ADMIN_HOST`; `X-Forwarded-Host` is ignored there. For the forward-auth call Caddy deletes any client-sent `X-Forwarded-Host` and sets its own, so a tester cannot make the portal authorise one app while Caddy serves another.
- **Apps never see portal cookies**: Caddy removes `beta_session` and `beta_csrf` from the `Cookie` header before proxying to an app, so a buggy or malicious app cannot capture a tester's or admin's portal session. Identity reaches apps only through the `X-Beta-*` headers, which Caddy strips from client requests first.
- **Headers**: strict CSP (`script-src 'self' challenges.cloudflare.com`, no inline script or style, `base-uri 'none'`, `form-action` limited to `<domain>`), HSTS, `X-Frame-Options: DENY`, `nosniff`, Referrer-Policy, Permissions-Policy, COOP/CORP `same-origin`, `Cache-Control: no-store` on pages; Caddy removes `Server` and caps request bodies at 256 KB on the portal and admin hosts.
- Rate limits per IP and per contact on request/sign-in/verify/resend (bounded memory); Turnstile on the public form POSTs.
- Admin: role from `ADMIN_IDENTIFIERS` only (synced at start; UI cannot create admins), admin hostname only, Access JWT validation, audit log of every decision. CSV exports neutralise spreadsheet formulas in tester-supplied names.
- Webhook: HMAC `X-Hub-Signature-256` with the Meta app secret; verification handshake token.
- **Fail closed**: an unset `PORTAL_MODE` means `prod`. Prod refuses to start with console providers, a weak/default secret, missing Turnstile or WhatsApp credentials, insecure cookies, non-HTTPS scheme, mismatched domains, half-configured Cloudflare Access, or out-of-range OTP/session settings. The dev outbox needs both `PORTAL_MODE=local` and `DEV_OUTBOX=true`.
- Dependencies pinned in `portal/requirements.txt` and checked with `pip-audit` (re-run it before each release: `pip install pip-audit && pip-audit -r portal/requirements.txt`); image runs as UID 10001 with a read-only root FS.

### Known limits (accepted for a small beta)
- Apps share the parent domain with the portal. A hostile app can still *set* cookies for `.<domain>` (for example to swap a visitor into the attacker's own tester session). Only host images you trust, keep `egress: false`, and consider a separate registrable domain for apps you do not control.
- Rate limits live in memory and reset when the portal restarts; the daily OTP caps are stored in the database and do not.
- The forward-auth fix relies on the shipped Caddyfile. If you put a different proxy in front of the portal, make sure it overwrites `X-Forwarded-Host` and strips the portal cookies too.

## Containers (Compose)
- No published ports in production; three internal networks separate tunnel/portal/apps; apps have no internet unless `egress: true`.
- `cap_drop: ALL` (Caddy adds `NET_BIND_SERVICE` only), `no-new-privileges`, `read_only` + tmpfs, memory/CPU/PID limits, log rotation, healthchecks, `restart: unless-stopped`.
- No Docker socket mounted anywhere. No bind mounts from apps (the renderer rejects them; only named volumes).
- Pin images: Caddy `2-alpine` → pin to a digest once tested; `cloudflared:latest` → pin to a digest (`docker inspect --format='{{index .RepoDigests 0}}' cloudflare/cloudflared:latest`); your apps by digest.
- Secrets: only in `deploy/.env` (600) and `deploy/apps/*.env` (600); both gitignored. Rotate: `SECRET_KEY` (invalidates sessions/CSRF), `TUNNEL_TOKEN` (Zero Trust → refresh), SMTP key, Meta token.

## Host
- `scripts/bootstrap-host.sh`: Docker from the official repo, `daemon.json` log limits + `no-new-privileges`, UFW default deny inbound (SSH from LAN only), SSH key-only + no root login, unattended security upgrades with 04:30 reboots, NTP.
- Router: UPnP off, no port-forwards, DHCP reservation. The server needs only outbound 443/7844 (QUIC) to Cloudflare.
- Disk encryption (LUKS) if the box can be stolen; at minimum, backups are GPG-encrypted off-site.
- Optional: Docker **rootless** mode or Podman; fail2ban for SSH; `auditd`; Tailscale for admin SSH from outside the LAN instead of opening port 22.

## Monitoring and response
- Caddy JSON access logs + portal logs (`make logs`); Cloudflare security events; Zero Trust Access logs; portal audit log.
- Weekly digest shows unusual activity (a tester with thousands of requests).
- Alerts: Cloudflare notifications for tunnel down; optionally Uptime Kuma or a free uptime monitor hitting `https://beta.<domain>/healthz`.
- Incidents: `docs/08-operations.md`.

## Things deliberately not done (and why)
- No Docker socket-based reverse-proxy automation (Traefik labels): a compromised proxy would own the host. The renderer generates static config instead.
- No password login: OTP-only removes credential stuffing and password storage.
- No self-hosted analytics beacon in the apps: usage is measured at the gate, zero JavaScript in your apps.
