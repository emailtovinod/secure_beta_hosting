# 06 — Integrating your app(s)

## The no-change path (your case: the app has no login)
Nothing in your image changes. Requirements:
1. The app listens on one HTTP port inside the container (`port:` in `apps.yml`).
2. It works when served at the root of its own hostname `https://<slug>.<domain>/` (no path prefix is added).
3. It tolerates being behind a reverse proxy: respects `X-Forwarded-Proto: https` when generating absolute URLs (most frameworks do once told they are behind a proxy; e.g. Express `trust proxy`, Django `SECURE_PROXY_SSL_HEADER`, Rails `config.force_ssl` + proxy headers, Spring `server.forward-headers-strategy=framework`).
4. WebSockets and SSE pass through Caddy unchanged.

Register it:
```yaml
apps:
  - slug: notes
    name: "Notes Beta"
    image: ghcr.io/you/notes@sha256:…     # pin by digest in production
    port: 8080
    access: approved                        # or per_app
    env_file: apps/notes.env               # optional secrets (gitignored)
    volumes: ["notes_data:/var/lib/notes"]  # optional persistence
    egress: false                           # true only if the app calls the internet
```
`make render && make prod-up`.

## Using the tester identity (optional)
Caddy forwards these headers to the app on every authorised request and strips any client-supplied copies, so the app may trust them:

| Header | Example |
|---|---|
| `X-Beta-User-Id` | `42` |
| `X-Beta-User-Email` | `priya@example.com` (empty if phone-only) |
| `X-Beta-User-Phone` | `+919876543210` (empty if email-only) |
| `X-Beta-User-Name` | `Priya` |
| `X-Beta-User-Admin` | `1` / `0` |
| `X-Beta-App` | `notes` |

Typical uses: auto-create a per-tester profile, tag feedback/crash reports with the tester, show "Signed in as …", restrict admin-only screens to `X-Beta-User-Admin: 1`. There is **no logout inside the app**; link to `https://beta.<domain>/apps` (launcher) and let the portal's Sign out handle it.

Security note: these headers are trustworthy only because the app is reachable solely from Caddy on an internal network. Never publish the app's port and never run it outside this stack with the same trust assumption.

## If a future app has its own login
Options, best first:
1. **Replace it with header auth**: trust `X-Beta-User-*` and skip the login form (many apps support "proxy auth"/"remote user" modes: Grafana `auth.proxy`, Gitea `REVERSE_PROXY_AUTHENTICATION`, Nextcloud/Keycloak header auth, etc.).
2. **Keep it as a second factor**: do nothing; testers log in twice.
3. **OIDC**: not provided by the portal today; if needed later, the portal could be extended with an OIDC provider or you could put Cloudflare Access (an OIDC-capable IdP) in front of that app instead.

## Health checks
If the image ships `wget` or `curl`, set `health: /healthz` and Compose will mark the container healthy/unhealthy (Caddy keeps proxying either way; use `docker compose ps` to see state). Distroless/scratch images (like the demo whoami) cannot run a healthcheck command — leave `health` out.

## Read-only root filesystem
Default `read_only: true` with a `tmpfs` at `/tmp`. If your app writes elsewhere (caches, uploads), either add a named volume for that path or set `read_only: false` for that app. Prefer the volume.

## Resource limits
Defaults 512 MB RAM / 1 CPU / 512 PIDs per app. Raise with `memory:` and `cpus:`.

## Multiple apps sharing a database
Add the DB as another `apps.yml` entry with `access: admin` (never exposed to testers, still reachable by other containers on the `apps` network by service name `app_<slug>`), or run it in a separate Compose file joined to the `apps` network. The `apps` network has no internet access, which is right for a database.
