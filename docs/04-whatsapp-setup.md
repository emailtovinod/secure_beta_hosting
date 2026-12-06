# 04 — WhatsApp (Meta Cloud API) for OTP and notifications

## Should you use WhatsApp at all?
For testers who sign in with a phone number, yes: it is the only delivery channel the portal has for them, and it is cheap. For email users nothing changes. Email-only is the zero-cost, zero-review path; the portal supports both at once, so you can start email-only and add WhatsApp when Meta approves your number.

Cost model (Meta, per message; verify on Meta's current rate card for your country): **authentication** messages ≈ ₹0.13 in India; **utility** messages ≈ ₹0.13; **service** replies within 24 h of a user message are free (capped). No subscription. Billing is via a payment method on the Meta Business account (or you can use a Business Solution Provider that adds a markup).

## Setup
1. **Meta developer account** → developers.facebook.com → **My Apps → Create App → Business** → add product **WhatsApp**.
2. Meta creates a **test WhatsApp Business Account** with a free **test number** (messages up to 5 verified recipients). Note **Phone number ID** (API Setup page).
3. **Permanent access token**: Meta Business Suite → **Settings → Users → System users → Add** (role Admin) → **Add assets** (your app, full control) → **Generate new token** with `whatsapp_business_messaging`, `whatsapp_business_management`. Store in `WA_ACCESS_TOKEN`. Never use the 24-hour temporary token from the API Setup page in production.
4. **App secret**: App dashboard → **App settings → Basic → App secret** → `WA_APP_SECRET` (validates webhook signatures).
5. **Templates** (WhatsApp Manager → Message templates):
   - `beta_otp` — Category *Authentication*, Language `en`. Enable **Copy code** button, expiry 10 min. Meta fixes the body text ("<code> is your verification code"). Approval is immediate for authentication templates.
   - `beta_notify` — Category *Utility*, Language `en`, body `Beta portal: {{1}}`. Sample: "Your beta access is approved. Sign in at https://beta.example.com/login". Review typically completes within an hour. Body variables cannot contain newlines; the portal flattens whitespace.
6. **Webhook** (recommended): App → **WhatsApp → Configuration**: Callback URL `https://beta.example.com/webhooks/whatsapp`, Verify token = value of `WA_WEBHOOK_VERIFY_TOKEN`, subscribe to `messages`. The portal logs failed deliveries into the audit log; inbound chat is ignored.
7. `.env`: `WHATSAPP_PROVIDER=meta`, `WA_GRAPH_VERSION` (use what the dashboard shows, e.g. `v22.0`), IDs, token, secret, template names/languages. `make prod-up`.

## Test
- API Setup page → add your number under **To** → send the sample "hello_world" from the dashboard to confirm the number works.
- Request access on the portal with that number → OTP arrives with a Copy code button → paste, done.

## Going to production
- **Your own number**: add a phone number in WhatsApp Manager (must not be registered on the consumer WhatsApp app; you can migrate it off, or use a new SIM/virtual number). Verify by SMS/voice.
- **Business verification** (Business Settings → Security Center): legal name, address, document. Needed to lift the unverified-business limit (currently 250 unique business-initiated recipients per rolling 24 h — plenty for a beta) and to raise messaging tiers.
- **Display name** approval for the number.
- Keep the quality rating green: only message testers who asked (they did, via the request form), include opt-out wording in utility messages if you broadcast.

## Alternatives considered
- **Twilio / 360dialog / Gupshup (BSPs)**: same Meta API with support and a markup; useful if Meta's dashboards frustrate you. The portal's provider interface (`portal/app/services/whatsapp.py`) can be adapted in one function.
- **SMS OTP**: costlier and spam-filtered in many countries; not implemented.
- **"Click to chat" reverse OTP** (tester sends the code to you): free because inbound messages are free, but requires a webhook-driven bot and is clunkier; not implemented.
- **Admin alerts via Telegram bot / ntfy**: free; easy to add in `notify.to_admin` if you prefer them to email.
