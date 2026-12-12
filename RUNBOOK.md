# RUNBOOK — Secure home-hosted beta portal behind Cloudflare Tunnel

This is the prescriptive, start-to-finish procedure. Follow the phases in order; each step says what to do, what you should see, and how to verify. Deep-dives live in `docs/`.

| Phase | What you get | Time |
|---|---|---|
| 0 | Prerequisites checked | 15 min |
| 1 | Everything running **locally** (portal, admin, demo app, OTP by Mailpit/console) | 30 min |
| 2 | Home server hardened: Docker, firewall, SSH keys, auto-updates | 30 min |
| 3 | Domain on Cloudflare DNS (registrar unchanged) | 15 min + DNS propagation |
| 4 | Cloudflare Tunnel: public hostnames → home, zero inbound ports | 20 min |
| 5 | Email delivery (Brevo free) with SPF/DKIM/DMARC | 20 min |
| 6 | WhatsApp OTP + notifications (Meta Cloud API) | 45–90 min + Meta review |
| 7 | Edge security: WAF, rate limiting, Turnstile, Bot Fight Mode, Access on admin | 30 min |
| 8 | Go-live checklist and first tester | 20 min |
| 9 | Operations: adding apps, backups, upgrades, revocation, incidents | ongoing |

Architecture (one line): **Browser → Cloudflare edge (TLS, WAF, Access on admin) → Tunnel → `cloudflared` → `caddy` → `portal` (gate) / your apps.** Nothing at home listens on the internet.

```
beta.<domain>     portal: landing · request access · OTP login · app launcher
admin.<domain>    portal admin: approvals · per-app grants · usage · audit   (+ Cloudflare Access)
<slug>.<domain>   each app from deploy/apps.yml, guarded by Caddy forward_auth → portal
```

---

## Phase 0 — Prerequisites

**0.1 You have**
- A domain you own (registered anywhere). You will move only its DNS to Cloudflare (free).
- A Cloudflare account (free plan). Sign up at dash.cloudflare.com if needed.
- A Linux home server (Ubuntu 22.04/24.04, Debian 12, or Raspberry Pi OS 64-bit) with ≥2 GB RAM and a static LAN IP or DHCP reservation.
- Your app image(s) in a registry you can pull from (Docker Hub, GHCR, or a private registry with credentials). Each app must listen on one HTTP port.
- A workstation with Docker Desktop/Engine + Compose v2, `git`, `make`, `python3`, and `curl` for local testing.
- An email address for admin notifications and a WhatsApp-capable mobile number for the admin (optional but recommended).

**0.2 Decide and write down** (you will paste these into `deploy/.env`):

| Item | Example | Notes |
|---|---|---|
| `BASE_DOMAIN` | `example.com` | apex, on Cloudflare |
| `PORTAL_HOST` | `beta.example.com` | request form + login |
| `ADMIN_HOST` | `admin.example.com` | admin UI |
| app slugs | `demo`, `notes` | DNS labels, one subdomain each |
| `ADMIN_IDENTIFIERS` | `you@example.com,+9198xxxxxxx` | who gets the admin role |
| `DEFAULT_PHONE_REGION` | `IN` | region assumed when a tester omits +country |
| `TZ` | `Asia/Kolkata` | digests and roll-ups |

**0.3 Clone**
```bash
git clone https://github.com/emailtovinod/secure_beta_hosting.git
cd secure_beta_hosting
```

---

## Phase 1 — Run everything locally first

Goal: prove the full flow (request → OTP → approve → login → app) on your workstation with no Cloudflare, no real email, no Meta.

**1.1 Hosts entries.** Add to `/etc/hosts` (macOS/Linux) or `C:\Windows\System32\drivers\etc\hosts` (Windows, as Administrator):
```
127.0.0.1 beta.local.test admin.local.test demo.local.test
```
Add one `<slug>.local.test` per app you put in `deploy/apps.yml`. `make render` prints the exact line.

**1.2 Local environment.** The local example has no secrets:
```bash
cp deploy/.env.local.example deploy/.env
```
Edit `ADMIN_IDENTIFIERS` if you want to log in as yourself; otherwise `admin@example.com` works with Mailpit.

**1.3 (Optional) put your real image in.** Edit `deploy/apps.yml`: replace the demo entry's `image:`/`port:` or add a second entry. Keep the demo while you learn the flow.

**1.4 Start the stack**
```bash
make local
```
What happens: `render_apps.py` generates the per-app Compose/Caddy files, Compose builds the portal image, starts Caddy (HTTPS with its own internal CA on 127.0.0.1:443), the portal, Mailpit, and every app.

Expected: `docker compose ps` shows `caddy`, `portal`, `mailpit`, `app_demo` all `running` / `healthy` within ~30 s.

**1.5 Trust Caddy's local CA once** (otherwise the browser shows a certificate warning; you can also just click through):
```bash
docker compose --env-file deploy/.env -f deploy/docker-compose.yml -f deploy/generated/compose.apps.yml -f deploy/docker-compose.local.yml \
  cp caddy:/data/caddy/pki/authorities/local/root.crt /tmp/caddy-local-root.crt
```
- macOS: `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain /tmp/caddy-local-root.crt`
- Ubuntu: `sudo cp /tmp/caddy-local-root.crt /usr/local/share/ca-certificates/caddy-local.crt && sudo update-ca-certificates` (Chrome/Firefox may need the cert imported in their own settings)
- Windows: double-click the file → Install Certificate → Local Machine → Trusted Root Certification Authorities.

**1.6 Walk the tester journey in a browser**
1. Open `https://beta.local.test` → **Request access**. Type a phone number without `+` and watch the prompt ask for a country code; type an email with a typo and watch the prompt. Submit.
2. The OTP arrives in **Mailpit** at `http://127.0.0.1:8025` (email) or on the portal's **dev outbox** at `https://beta.local.test/dev/outbox` (WhatsApp numbers, console provider; needs `DEV_OUTBOX=true`, which the local example sets).
3. Enter the code → "your request is in". Mailpit now also holds the **admin notification** with a review link.
4. Open `https://beta.local.test/login`, sign in as `admin@example.com` (code from Mailpit), then go to `https://admin.local.test/admin` → **Requests** → **Review** → **Approve & notify**. Mailpit shows the tester's approval email.
5. Sign out, sign in as the tester → **My apps** → **Open Demo App** → `https://demo.local.test` shows the whoami page including the `X-Beta-User-Email` header the portal injected. That header is what any of your apps can trust.
6. `https://admin.local.test/admin/stats` now shows the visit.

**1.7 Automated check** (same journey, scripted):
```bash
./scripts/smoke-test.sh stack
```
Expected: every line `ok …` and a final `== all good`.

**1.8 Unit tests** (optional): `make test` → `18 passed`.

**1.9 Stop**: `make local-down`. Leave `deploy/.env` in place if you keep testing; you will replace it in Phase 2.

Troubleshooting: see `docs/02-local-setup.md`.

---

## Phase 2 — Prepare and harden the home server

Do this on the server over SSH from your LAN.

**2.1 Base OS**: fresh Ubuntu Server 24.04 LTS / Debian 12 / Raspberry Pi OS Lite 64-bit, fully updated (`sudo apt update && sudo apt full-upgrade -y && sudo reboot`).

**2.2 Give the server a fixed LAN address** (DHCP reservation in your router). No port-forwarding, no UPnP, no DMZ: disable UPnP on the router if it is on.

**2.3 Put your SSH public key on the server** before hardening (`ssh-copy-id user@server`).

**2.4 Run the bootstrap** (installs Docker + Compose, UFW deny-all inbound except SSH from LAN, unattended security upgrades, log rotation, a `beta` user):
```bash
git clone https://github.com/emailtovinod/secure_beta_hosting.git /opt/secure_beta_hosting
cd /opt/secure_beta_hosting
sudo LAN_CIDR=192.168.1.0/24 bash scripts/bootstrap-host.sh
```
Set `LAN_CIDR` to your LAN. The script prints the firewall status; expected: `22/tcp ALLOW IN 192.168.1.0/24` and default `deny (incoming)`.

**2.5 Move to the `beta` user and copy your key to it** (the script tells you how), confirm `ssh beta@server` works, then close the root/admin session.

**2.6 Repo ownership and secrets file**
```bash
sudo chown -R beta:beta /opt/secure_beta_hosting
cd /opt/secure_beta_hosting
cp deploy/.env.example deploy/.env && chmod 600 deploy/.env
openssl rand -hex 32    # → paste as SECRET_KEY
```
Fill `deploy/.env` with the Phase 0 values. Set `PORTAL_MODE=prod`. Leave the tunnel, SMTP, Meta and Turnstile values empty for now; Phases 4–7 fill them.

**2.7 Registry login** (if your images are private): `docker login ghcr.io` as the `beta` user. Credentials are stored in `~/.docker/config.json`; keep that file `600`.

Checklist: `sudo ufw status` shows deny-all; `sudo sshd -T | grep passwordauthentication` → `no`; `docker ps` works without sudo as `beta`.

Deep-dive: `docs/07-security-hardening.md`.

---

## Phase 3 — Domain onto Cloudflare DNS

**3.1 Add the site**: Cloudflare dashboard → **Add a domain** → enter `example.com` → **Free** plan → continue. Cloudflare scans existing records; review them. Keep any MX/TXT records you rely on (email!).

**3.2 Change nameservers at your registrar** to the two Cloudflare nameservers shown (replace, do not append). Propagation: minutes to 24 h. Cloudflare emails you when the zone is **Active**.

**3.3 Zone settings** (Cloudflare → your zone):
- **SSL/TLS → Overview**: encryption mode **Full (strict)** (harmless with a tunnel, correct if you ever add an origin).
- **SSL/TLS → Edge Certificates**: **Always Use HTTPS** on; **Minimum TLS 1.2**; **TLS 1.3** on; **HSTS**: enable, max-age 6 months, include subdomains, no preload yet; **Automatic HTTPS Rewrites** on.
- **DNS → Settings**: DNSSEC → enable, then add the DS record at your registrar.

Verify: `dig NS example.com` returns Cloudflare nameservers; the zone shows **Active**; Universal SSL certificate shows **Active** (covers `example.com` and `*.example.com`).

Deep-dive: `docs/03-cloudflare-setup.md`.

---

## Phase 4 — Cloudflare Tunnel

**4.1 Create the tunnel**: Cloudflare dashboard → **Zero Trust** (one.dash.cloudflare.com; pick a team name when first asked, you will need it later as `CF_ACCESS_TEAM`) → **Networks → Tunnels → Create a tunnel → Cloudflared** → name `home-beta` → **Save**. On the next screen copy the **token** (the long string after `--token`). Do not run the shown install command; Compose runs cloudflared.

**4.2 Public hostnames** (same tunnel → **Public Hostname** tab → **Add a public hostname**). Create three routes, all with **Service type HTTP**, **URL `caddy:80`**:

| Subdomain | Domain | Service |
|---|---|---|
| `beta` | example.com | `http://caddy:80` |
| `admin` | example.com | `http://caddy:80` |
| `*` | example.com | `http://caddy:80` |

The wildcard carries every app subdomain now and in the future. Cloudflare creates the `beta` and `admin` CNAME records automatically; **create the wildcard DNS record yourself**: **DNS → Records → Add**: type `CNAME`, name `*`, target `<TUNNEL-ID>.cfargotunnel.com`, **Proxied** on. (The tunnel ID is shown on the tunnel page.)

Optional additional settings per hostname (→ **Additional application settings → HTTP**): `HTTP Host Header` leave default (Caddy routes by it); `No TLS Verify` not needed (plain HTTP inside Docker).

**4.3 Put the token on the server**: `deploy/.env` → `TUNNEL_TOKEN=<token>`. Keep the file `chmod 600`; anyone with the token can run your tunnel.

**4.4 First production start.** For this connectivity check keep `PORTAL_MODE=local` and `EMAIL_PROVIDER=console` / `WHATSAPP_PROVIDER=console` in `deploy/.env`, and **keep `DEV_OUTBOX=false`**: the stack is reachable from the internet during this step, and the dev outbox would show sign-in codes (including the admin's) to anyone. Read codes from `make logs` instead. In local mode the portal is not hardened, so do this step briefly and do not invite anyone yet (prod mode refuses to start until Phases 5–7 have filled in real providers and Turnstile; you switch to `prod` in 7.7).
```bash
make render
make caddy-validate      # both Caddyfiles parse
make config              # compose files parse
make prod-up
docker compose --env-file deploy/.env -f deploy/docker-compose.yml -f deploy/generated/compose.apps.yml ps
```
Expected: `cloudflared`, `caddy`, `portal`, `app_*` running; the Zero Trust tunnel page shows **HEALTHY** with one connector.

**4.5 Verify from outside** (phone on mobile data): `https://beta.example.com` shows the portal landing page with a valid certificate; `https://demo.example.com` redirects to the login page; `https://random.example.com` shows `Not found`.

No port on your router was opened; `cloudflared` dials out to Cloudflare over QUIC/TLS and keeps the connection alive.

Deep-dive: `docs/03-cloudflare-setup.md` (sections Tunnel, DNS, certificates).

---

## Phase 5 — Email (OTP + notifications)

Recommended: **Brevo** free tier (300 emails/day, SMTP relay, proper DKIM). Alternative: Gmail SMTP with an App Password (500/day, fine for tiny betas, but sender shows as your Gmail).

**5.1 Brevo**: sign up → **Senders & IP → Senders → Add a sender** `beta@example.com` → **Domains → Add a domain** `example.com` → Brevo shows DKIM/DMARC/verification DNS records → add them in Cloudflare DNS (type TXT/CNAME exactly as shown, **DNS only**, not proxied) → **Verify**. Then **SMTP & API → SMTP** → create an SMTP key.

**5.2 DNS for deliverability** (Cloudflare → DNS): SPF `TXT @ "v=spf1 include:sendinblue.com -all"` (merge with an existing SPF if you have one; only one SPF record is allowed); DMARC `TXT _dmarc "v=DMARC1; p=quarantine; rua=mailto:you@example.com; adkim=s; aspf=s"`.

**5.3 Configure** in `deploy/.env`:
```
EMAIL_PROVIDER=smtp
SMTP_HOST=smtp-relay.brevo.com
SMTP_PORT=587
SMTP_USERNAME=<your Brevo login email>
SMTP_PASSWORD=<SMTP key>
SMTP_STARTTLS=true
MAIL_FROM="Beta Portal <beta@example.com>"
ADMIN_NOTIFY_EMAIL=you@example.com
```
**5.4 Test**: `make prod-up`, then from the admin UI → **Usage → Email me the digest now**. Expected: the digest lands in your inbox (not spam); headers show `DKIM=pass`, `SPF=pass`.

Deep-dive: `docs/05-email-setup.md`.

---

## Phase 6 — WhatsApp (OTP + notifications)

Needed because testers may sign in with a phone number. Costs: no monthly fee; authentication messages are billed per message (India ≈ ₹0.13; check Meta's rate card for your country). A beta of 50 testers signing in twice a week is well under ₹100/month.

**6.1 Meta setup** (developers.facebook.com): create a **Business** app → add the **WhatsApp** product → a WhatsApp Business Account (WABA) and a **test phone number** are created for you. Note the **Phone number ID** and **WhatsApp Business Account ID**.

**6.2 Permanent token**: Meta Business Suite → **Business settings → Users → System users → Add** (Admin) → **Generate token** for your app with `whatsapp_business_messaging` and `whatsapp_business_management` → copy. (Temporary tokens from the app dashboard expire in 24 h; do not use them in `.env`.)

**6.3 Templates** (WhatsApp Manager → **Message templates → Create**):
- `beta_otp`, category **Authentication**, language `en`, body "{{1}} is your verification code." with **Copy code** button, code expiry 10 minutes. Authentication templates are approved automatically within minutes.
- `beta_notify`, category **Utility**, language `en`, body: `Beta portal: {{1}}` — used for approval/denial/revocation notices and admin alerts. Utility templates need a short review (usually < 1 h). Provide a sample value when asked.

**6.4 Webhook** (for delivery failures, optional but recommended): app dashboard → **WhatsApp → Configuration → Webhook** → Callback URL `https://beta.example.com/webhooks/whatsapp`, Verify token = the random string you put in `WA_WEBHOOK_VERIFY_TOKEN` → **Verify and save** → subscribe to **messages**. The portal checks the `X-Hub-Signature-256` HMAC with `WA_APP_SECRET` (app dashboard → **App settings → Basic → App secret**).

**6.5 Configure** `deploy/.env`:
```
WHATSAPP_PROVIDER=meta
WA_GRAPH_VERSION=v22.0        # use the version shown in your app dashboard
WA_PHONE_NUMBER_ID=<id>
WA_ACCESS_TOKEN=<system user token>
WA_APP_SECRET=<app secret>
WA_WEBHOOK_VERIFY_TOKEN=<openssl rand -hex 16>
WA_OTP_TEMPLATE=beta_otp
WA_NOTIFY_TEMPLATE=beta_notify
ADMIN_NOTIFY_WHATSAPP=+91xxxxxxxxxx   # optional
```
**6.6 Test with the test number**: add your own mobile under **API Setup → To** (test numbers may message up to 5 recipients), `make prod-up`, request access with your phone number at `https://beta.example.com/request` → the OTP arrives on WhatsApp with a Copy code button.

**6.7 Go beyond 5 recipients**: register **your own number** (a number not currently on WhatsApp, or migrate one) and complete **Business verification** in Business Settings → Security Center. Until verified, Meta limits business-initiated conversations (currently 250 unique recipients per 24 h); more than enough for a beta.

Deep-dive and cost table: `docs/04-whatsapp-setup.md`.

---

## Phase 7 — Edge security

**7.1 Turnstile** (bot protection on request/login forms): Cloudflare → **Turnstile → Add widget** → hostname `example.com` (covers subdomains) → mode **Managed** → copy **Site key** and **Secret key** into `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY`.

**7.2 WAF managed rules**: zone → **Security → WAF → Managed rules** → deploy **Cloudflare Managed Ruleset** (free) and **Cloudflare OWASP Core Ruleset** if offered on your plan.

**7.3 Rate limiting** (free plan: one rule): **Security → WAF → Rate limiting rules → Create**: name `otp-endpoints`; expression  
`(http.host eq "beta.example.com" and (starts_with(http.request.uri.path, "/login") or starts_with(http.request.uri.path, "/request")))`  
and `http.request.method eq "POST"`; characteristics IP; **10 requests per 10 seconds** (free-plan period) → action **Block** for 10 s. The portal has its own per-identifier limits behind this.

**7.4 Bot Fight Mode**: **Security → Bots → Bot Fight Mode** on. **Security → Settings**: Security Level *Medium*, Browser Integrity Check on.

**7.5 Cloudflare Access on the admin host** (second lock in front of `admin.example.com`): **Zero Trust → Access → Applications → Add → Self-hosted**: name `beta-admin`, domain `admin.example.com`, session duration 24 h, identity provider **One-time PIN** (default). Policy `admins`: **Allow**, include **Emails** = your email(s). Save. Open **Overview** of the application and copy the **Application Audience (AUD) tag** → `CF_ACCESS_AUD`; your team name → `CF_ACCESS_TEAM`. The portal validates the `Cf-Access-Jwt-Assertion` on every admin request, so a bypass of Cloudflare cannot reach the admin UI.

**7.6 Lock the edge to the tunnel**: because the origin has no public IP, there is nothing to firewall; make sure every DNS record is **Proxied** (orange cloud), including the wildcard.

**7.7 Switch to prod mode** and restart:
```
PORTAL_MODE=prod
```
```bash
make prod-up && docker compose --env-file deploy/.env -f deploy/docker-compose.yml -f deploy/generated/compose.apps.yml logs portal --tail=20
```
Expected: `portal started mode=prod apps=[...]`. If it refuses to start, the log lists exactly which setting is insecure.

**7.8 Verify**: `https://admin.example.com/admin` first shows the Cloudflare Access one-time-PIN page, then the portal login; `https://beta.example.com/request` renders a Turnstile widget; hammering `/login` with `curl` gets a 429/Block page from Cloudflare after 10 hits.

Deep-dive: `docs/07-security-hardening.md` and `docs/03-cloudflare-setup.md`.

---

## Phase 8 — Go-live checklist

- [ ] `deploy/.env` is `600`, owned by `beta`, not in git (`git status` clean of it).
- [ ] `PORTAL_MODE=prod`, `SECRET_KEY` random, `COOKIE_DOMAIN=.example.com`.
- [ ] All DNS records proxied; HSTS on; Universal SSL active; DNSSEC on.
- [ ] Tunnel healthy; `*.example.com` wildcard hostname + CNAME present.
- [ ] Access application protects `admin.example.com`; `CF_ACCESS_AUD`/`TEAM` set.
- [ ] Turnstile on both forms; WAF managed ruleset deployed; rate limit rule active; Bot Fight Mode on.
- [ ] Email: digest test delivered with SPF/DKIM pass. WhatsApp: OTP received with Copy code.
- [ ] `./scripts/smoke-test.sh` logic walked manually in production with your own email **and** your own phone number (request → approve → login → app).
- [ ] Backups: `./scripts/backup.sh` runs; cron entry installed (Phase 9.3); restore tested once on a copy.
- [ ] Router: UPnP off, no port-forwards, server has a DHCP reservation.
- [ ] Apps pinned by digest in `apps.yml` (`image@sha256:...`); `egress: false` unless needed.
- [ ] Admin notifications arrive (request a test account from a friend's email).

Invite your first testers by sending them `https://beta.example.com/request`.

---

## Phase 9 — Operations

**9.1 Add a second (third, …) app** — no Cloudflare changes:
1. Edit `deploy/apps.yml`: add an entry (slug, name, image, port, access).
2. `make render` → review `deploy/generated/*`.
3. `make prod-up` (pulls, builds, starts; existing containers untouched unless changed).
4. The app appears on the request form and launcher at `https://<slug>.example.com`. For `access: per_app`, grant testers under **Admin → Testers → tester → Per-app grants** or when approving a request.
5. Local test first if you like: add `<slug>.local.test` to `/etc/hosts` and `make local`.

**9.2 Update an app**: change `image:` (new tag or digest) → `make prod-up`. Roll back by reverting the line. Maintenance switch without redeploy: **Admin → Apps → Disable**.

**9.3 Backups**: nightly as the `beta` user: `crontab -e` →
```
15 3 * * * cd /opt/secure_beta_hosting && ./scripts/backup.sh >> backups/backup.log 2>&1
```
Off-site: set `RCLONE_REMOTE` and/or `BACKUP_GPG_RECIPIENT` in the cron line. Restore: `./scripts/restore.sh backups/<file>`.

**9.4 Upgrades**: OS patches apply automatically (reboot 04:30 if needed). Containers: monthly `make prod-pull && make prod-up`; the portal image rebuilds from this repo (`git pull` first). Check `docker compose ... logs` after.

**9.5 Revoke a tester**: **Admin → Testers → open → Revoke access** (kills sessions immediately; optional notice). Re-approve the same way.

**9.6 Usage**: **Admin → Usage** (per app, per tester, export CSV); Monday 08:00 digest email (`DIGEST_SCHEDULE`); Cloudflare **Analytics & Logs** for traffic/threats; **Zero Trust → Logs → Access** for admin logins.

**9.7 Incident playbook** (`docs/08-operations.md`): suspected leaked token → rotate in Zero Trust (tunnel → *Refresh token*) and `.env`; suspected session theft → **Sign out everywhere** on the tester, rotate `SECRET_KEY` to invalidate all CSRF/session signing; app compromise → **Disable** the app in Admin, `docker compose stop app_<slug>`, inspect logs, restore from image digest.

**9.8 Logs**: `make logs` (JSON access logs from Caddy, structured portal logs). Rotation is configured (10 MB × 3 per container).
