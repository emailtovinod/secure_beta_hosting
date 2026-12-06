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
- OTP: 6 digits, HMAC-SHA256 hashed with `SECRET_KEY`, 10-minute expiry, 5 attempts then invalidated, resend cooldown, superseding codes invalidate older ones, constant-time comparison.
- Neutral responses on login (no account enumeration); request form only confirms status for the identifier being verified.
- Sessions: 32-byte random token, SHA-256 at rest, sliding 7-day expiry, max 5 concurrent, revoked on admin action; cookie `HttpOnly; Secure; SameSite=Lax; Domain=.<domain>`.
- CSRF: signed double-submit token on every POST.
- Open-redirect protection: `rd` must be a relative path or a URL under `<domain>`.
- Headers: strict CSP (`script-src 'self' challenges.cloudflare.com`), `X-Frame-Options: DENY`, `nosniff`, Referrer-Policy, Permissions-Policy, `Cache-Control: no-store`; Caddy removes `Server`.
- Rate limits per IP and per identifier on request/login/verify/resend; Turnstile on form POSTs.
- Admin: role from `ADMIN_IDENTIFIERS` only (synced at start; UI cannot create admins), admin hostname only, Access JWT validation, audit log of every decision.
- Webhook: HMAC `X-Hub-Signature-256` with the Meta app secret; verification handshake token.
- Prod guard: refuses to start with console providers, weak/default secret, missing Turnstile, insecure cookies, missing admin.
- Dependencies pinned in `portal/requirements.txt`; image runs as UID 10001 with a read-only root FS.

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
