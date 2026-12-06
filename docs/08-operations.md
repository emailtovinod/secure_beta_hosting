# 08 — Operations

## Daily/weekly
- Approvals arrive by email (and WhatsApp if configured); review at `https://admin.<domain>/admin`.
- Monday 08:00 local: digest email (per-app and per-tester activity, pending requests). Change with `DIGEST_SCHEDULE` ("<isoweekday> <hour>").
- Glance at Cloudflare **Security → Events** for blocked traffic.

## Adding / changing apps
See RUNBOOK Phase 9.1. `apps.yml` is the only input; `make render` regenerates `deploy/generated/*` (commit them), `make prod-up` applies. Removing an entry disables the app in the portal (history kept) and stops its container on the next `make prod-up` (`--remove-orphans`).

## Backups
- `./scripts/backup.sh` → consistent SQLite snapshot (online backup API) → gzip → optional GPG → `backups/`, 14-day rotation, optional `rclone` off-site (Google Drive/S3/B2 are free at this size).
- What is in it: testers, requests, grants, sessions (hashed), audit log, usage roll-ups. Not in it: app data — back up your apps' named volumes separately (`docker run --rm -v beta_notes_data:/v -v $PWD/backups:/b alpine tar czf /b/notes_data.tgz -C /v .`).
- Restore: `./scripts/restore.sh backups/portal-<stamp>.db.gz` (stops the portal, integrity-checks, swaps, starts).
- Test a restore quarterly.

## Upgrades
- OS: automatic (unattended-upgrades). Kernel reboots at 04:30 when needed; Compose restarts the stack (`restart: unless-stopped`).
- Stack: `git pull && make prod-up` (rebuilds the portal, pulls Caddy/cloudflared/apps). Read the diff before pulling if you track upstream changes.
- Portal DB migrations run automatically at start-up and are additive.

## Tester lifecycle
| Action | Where | Effect |
|---|---|---|
| Approve request | Admin → Requests | user approved, grants, notice sent |
| Deny request | Admin → Requests | request denied; user stays `denied` until approved manually |
| Grant/ungrant app | Admin → Testers → tester | per-app grants (only for `access: per_app` apps) |
| Revoke | Admin → Testers → tester | status revoked, all sessions deleted, optional notice |
| Sign out everywhere | same | sessions deleted, status unchanged |
| Re-approve | same | status approved again |

## Incidents
| Scenario | Steps |
|---|---|
| Tunnel token leaked | Zero Trust → Tunnels → tunnel → **Refresh token**; update `.env`; `make prod-up`. Old connectors drop. |
| `SECRET_KEY` leaked | New key in `.env`; `make prod-up`. All sessions/CSRF tokens/outstanding OTPs become invalid (testers re-login). |
| Meta token leaked | Business settings → system user → revoke/regenerate; update `.env`. |
| Suspected session theft | Admin → tester → **Sign out everywhere**; if widespread rotate `SECRET_KEY`. |
| App compromised | Admin → Apps → **Disable** (gate 404s immediately); `docker compose stop app_<slug>`; inspect `docker compose logs app_<slug>`; redeploy from a known-good digest; if the app had `egress: true`, review what it could reach. |
| Abuse via request form | Cloudflare → Security → Events to find the source; add a custom rule (block IP/ASN/country); Turnstile + rate limits already slow it. |
| Home internet down | Cloudflare serves a 5xx page; tunnel reconnects automatically. For HA, run a second `cloudflared` elsewhere with the same token. |
| Disk full | `docker system prune` (images), check `backups/`, log rotation is already bounded. |

## Logs
- `make logs` — Caddy JSON access logs (`request.host`, `status`, `duration`), portal structured logs (`portal.*` loggers), cloudflared connection logs.
- Keep logs local (10 MB × 3 per container). For retention, ship with `docker logs` → a file via cron, or add Loki/Promtail later.

## Capacity
A Raspberry Pi 4 handles this stack with tens of concurrent testers; the portal does one SQLite write per app request (usage event). If an app is very chatty, raise `USAGE_EVENT_RETENTION_DAYS` down or exclude paths in `portal/app/services/stats.py` (`STATIC_EXT`).
