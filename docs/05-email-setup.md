# 05 — Email (OTP + notifications)

## Choose a sender
| Option | Free volume | Pros | Cons |
|---|---|---|---|
| **Brevo SMTP relay** (recommended) | 300/day | Own domain sender, DKIM, API + SMTP, good deliverability | Daily cap (fine for a beta) |
| Resend | 100/day, 3 000/month | Developer-friendly | Lower daily cap |
| Gmail SMTP + App Password | ~500/day | Nothing to sign up for | Sender is your Gmail; App Passwords need 2-Step Verification; not for your own domain |

The portal speaks plain SMTP (STARTTLS on 587 or implicit TLS on 465), so any provider works.

## Brevo
1. Sign up → confirm account. **Senders & IP → Senders**: add `beta@example.com`.
2. **Senders & IP → Domains → Add domain** `example.com` → Brevo shows: a verification TXT, DKIM CNAME/TXT records (`mail._domainkey` or `brevo._domainkey` style), and a DMARC suggestion. Add them in Cloudflare DNS as **DNS only** (grey cloud) → **Verify**.
3. **SMTP & API → SMTP** → **Generate a new SMTP key**. Login = your Brevo account email, password = the key, host `smtp-relay.brevo.com`, port 587.

## DNS records for deliverability (Cloudflare → DNS → Records)
```
TXT  @        "v=spf1 include:sendinblue.com -all"            (merge into an existing SPF; exactly one SPF per domain)
TXT  _dmarc   "v=DMARC1; p=quarantine; rua=mailto:dmarc@example.com; adkim=s; aspf=s; pct=100"
CNAME/TXT     the DKIM records Brevo gave you
```
Start DMARC at `p=none` for a week if the domain already sends mail from elsewhere, then move to `quarantine`.

## Portal settings
```
EMAIL_PROVIDER=smtp
SMTP_HOST=smtp-relay.brevo.com
SMTP_PORT=587
SMTP_USERNAME=<brevo login>
SMTP_PASSWORD=<smtp key>
SMTP_STARTTLS=true
MAIL_FROM="Beta Portal <beta@example.com>"
ADMIN_NOTIFY_EMAIL=you@example.com
```
Gmail: `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, username = your Gmail, password = App Password, `MAIL_FROM` must be that Gmail address.

## Test and verify
- Admin → **Usage → Email me the digest now**. Inspect headers (Gmail: *Show original*): `SPF: PASS`, `DKIM: PASS`, `DMARC: PASS`.
- Request access with your own address; the OTP subject is `<code> is your beta portal code`.
- Keep OTP emails short and plain-text (they are): fewer spam triggers.

## Operational notes
- Brevo's dashboard shows bounces/blocks; a hard-bounced tester address will keep failing — ask them for a WhatsApp number instead.
- Rotate the SMTP key yearly; it lives only in `deploy/.env`.
- The portal sets `Auto-Submitted: auto-generated` so auto-responders do not loop.
