# 09 — Cost

| Item | Monthly | Notes |
|---|---|---|
| Domain | ≈ ₹70–100 (≈ $10–15/yr) | Already owned; renew at your registrar or move to Cloudflare Registrar at cost |
| Cloudflare DNS, Tunnel, Universal SSL, WAF free ruleset, rate limiting (1 rule), Turnstile, Zero Trust (≤50 users), Analytics | ₹0 | Free plan |
| Brevo email | ₹0 | 300 emails/day free |
| WhatsApp OTP/notifications (Meta) | ≈ ₹0.13 per message in India | 50 testers × 8 logins/month ≈ 400 messages ≈ ₹55. Email users cost nothing. |
| Meta business verification | ₹0 | time, not money |
| Home server power | ≈ ₹60–200 | Raspberry Pi 4 ≈ 5 W ≈ ₹30; mini-PC ≈ 15 W ≈ ₹90 (at ₹8/kWh) |
| Off-site backup | ₹0 | Google Drive/Backblaze B2 free tiers cover a few MB |
| Software (this repo, Caddy, cloudflared, FastAPI, SQLite) | ₹0 | open source |

Total: effectively the domain renewal and electricity. Optional paid upgrades if the beta grows: Cloudflare Pro ($20/mo) for OWASP ruleset and more rate-limiting rules; a Business Solution Provider for WhatsApp if you want support; a VPS (₹300–500/mo) only if home uptime becomes a problem (the stack moves unchanged — the tunnel token is the only tie to the location).
