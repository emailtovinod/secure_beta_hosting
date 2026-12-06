# 03 — Cloudflare setup (DNS, Tunnel, TLS, WAF, rate limiting, Turnstile, Access)

Menu names drift; use the dashboard search box if a path below has moved.

## 1. Zone (domain) on the Free plan
1. dash.cloudflare.com → **Add a domain** → `example.com` → **Free**.
2. Review imported DNS records. Keep MX/TXT for existing email. Delete stale A records you do not recognise.
3. At your registrar replace the nameservers with the two Cloudflare ones (Full setup is the only option on Free). Wait for the "zone is active" email.
4. **DNS → Settings → DNSSEC → Enable**; copy the DS record into the registrar.

## 2. TLS at the edge
- Universal SSL is automatic for `example.com` and first-level wildcards `*.example.com`. Deeper levels (`a.b.example.com`) are **not** covered on Free — keep apps at one level, which `apps.yml` enforces.
- **SSL/TLS → Overview**: **Full (strict)**. **Edge Certificates**: Always Use HTTPS, HSTS (6 months, include subdomains, preload off until stable), Min TLS 1.2, TLS 1.3, Automatic HTTPS Rewrites.
- No origin certificate is required: the tunnel is the origin, and `cloudflared` speaks HTTP to Caddy inside Docker. Optional belt-and-braces: Caddy `tls internal` on an `https://` site + hostname setting **No TLS Verify** in the tunnel; not needed on a single host.

## 3. Tunnel
1. **Zero Trust → Networks → Tunnels → Create a tunnel → Cloudflared** → name → **Save tunnel**. Copy the token into `deploy/.env` (`TUNNEL_TOKEN`). Rotate it any time from the tunnel's menu (**Refresh token**), then `make prod-up`.
2. **Public Hostname** tab → add `beta` → `http://caddy:80`; `admin` → `http://caddy:80`; `*` → `http://caddy:80`.
3. **DNS → Records**: Cloudflare auto-creates `beta` and `admin` CNAMEs (proxied). Create `*` CNAME → `<tunnel-id>.cfargotunnel.com`, proxied.
4. Compose runs `cloudflared tunnel --no-autoupdate run` with `TUNNEL_TOKEN` from the environment. The connector shows **HEALTHY** once up. Two connectors (e.g. a second Pi) give HA for free.
5. Hostname settings worth knowing: **HTTP Host Header** (leave empty so Caddy sees the real host), **Origin Server Name**, **No TLS Verify**, **Connect/TCP keepalive**, **HTTP2 origin**.

Why wildcard: new apps = new `apps.yml` entry only. Caddy answers 404 for any hostname it does not know, so the wildcard exposes nothing extra.

## 4. WAF, rate limiting, bots
- **Security → WAF → Managed rules**: deploy **Cloudflare Managed Ruleset** (Free includes the free managed rules; OWASP is Pro+).
- **Rate limiting rules** (Free: 1 rule, 10-second periods, action block up to 10 s): expression targets `POST` on `/login*` and `/request*` of `beta.example.com`; 10 req/10 s per IP. The portal also limits per identifier/IP (`portal/app/services/ratelimit.py`).
- **Custom rules** (Free: 5): optional geo-restriction, e.g. block countries you will never have testers in; block known bad ASNs; challenge `/webhooks/*` from anything but Meta's user-agent is *not* recommended (Meta IPs change) — the HMAC check protects that endpoint.
- **Security → Bots**: Bot Fight Mode on. **Security → Settings**: Browser Integrity Check on, Security Level Medium.
- **Turnstile**: **Turnstile → Add widget**: hostname `example.com`, **Managed** mode (invisible for most humans). Site key → `TURNSTILE_SITE_KEY`, secret → `TURNSTILE_SECRET_KEY`. The widget renders on the request and login forms; the portal verifies every submission with `siteverify` including the client IP.

## 5. Cloudflare Access for the admin host
1. **Zero Trust → Settings → Authentication → Login methods**: One-time PIN is on by default; optionally add Google/GitHub for one-click admin login.
2. **Access → Applications → Add an application → Self-hosted**: name `beta-admin`, subdomain `admin`, domain `example.com`, session 24 h. **Policy**: Allow → Include → Emails: your addresses. Optionally **Require** → Country = yours, or a **Device posture**/WARP rule.
3. Save, open the app's **Overview**, copy the **Application Audience (AUD) Tag** → `CF_ACCESS_AUD`. `CF_ACCESS_TEAM` = your team name (`<team>.cloudflareaccess.com`).
4. The portal validates `Cf-Access-Jwt-Assertion` (RS256, JWKS from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`, audience + issuer) on every `/admin` request and refuses with 403 if missing/invalid. Logs: **Zero Trust → Logs → Access**.

Free Zero Trust covers up to 50 users; the admin app uses one or two seats. Testers never touch Access (they use the portal's OTP), so the seat limit does not constrain the beta size.

## 6. Analytics you get for free
- **Analytics & Logs → Traffic / Security**: requests, bandwidth, threats, countries, bot score (sampled).
- **Zero Trust → Analytics**: tunnel traffic and Access logins.
- Combine with the portal's **Usage** page for per-tester/app figures.

## 7. Cloudflare account hygiene
- Enable **2FA** on the Cloudflare account; create a separate member login if others need access.
- Create API tokens (if you ever script DNS) with the minimum scopes; never use the Global API Key.
- **Notifications**: enable "Tunnel health" and "Universal SSL" alerts to your email.
