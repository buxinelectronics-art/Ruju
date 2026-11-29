# Ruju setup

Defaults used in code until you change them in **Admin → Payments**:
business country **GM**, trial **7 days**, Modem Pay **GMD 150 / 1500**, PayPal **USD 4.99 / 49.99**.

## Render (Flask API)

- Root Directory: `website/backend`
- Build: `pip install -r requirements.txt`
- Start: `gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
  (**workers must stay 1** so device JSON + Neon stay consistent)

### Required env

| Name | Purpose |
|------|---------|
| `ADMIN_PASSWORD` | Admin dashboard password |
| `SECRET_KEY` | Encrypts OpenAI key at rest |
| `DATABASE_URL` | Neon Postgres (users, devices_meta, orders, payments, Pro content) |
| `PUBLIC_URL` | This app’s HTTPS URL, **no trailing slash** (e.g. `https://ruju-xxxx.onrender.com`) |
| `PAYMENT_MODE` | `test` (default) or `live` — never switch to live from this checklist |

### GitHub / content

| Name | Purpose |
|------|---------|
| `GITHUB_TOKEN` | Repo write for Adhan/Huruf/Songs (and clearing public Hadith/Q&A stubs) |
| `GITHUB_REPO` | `buxinelectronics-art/Ruju` |
| `GITHUB_BRANCH` | `main` |
| `DEFAULT_CONTENT_URL` | `https://buxinelectronics-art.github.io/Ruju` |
| `FRONTEND_ORIGIN` | optional, e.g. GitHub Pages origin |

### Email (verify / reset)

| Name | Purpose |
|------|---------|
| `SMTP_HOST` | SMTP server |
| `SMTP_PORT` | usually `587` |
| `SMTP_USER` / `SMTP_PASSWORD` | auth |
| `SMTP_FROM` or `MAIL_FROM` | From address |

Without SMTP, verify/reset links are logged on the server only.

### Google Sign-In

1. Google Cloud Console → APIs → OAuth client (Web).
2. Authorized JavaScript origins: your `PUBLIC_URL` and GitHub Pages if needed.
3. Authorized redirect URIs: `PUBLIC_URL` (GIS uses popup/token; origin must match).
4. Set `GOOGLE_CLIENT_ID` on Render to the Web client ID.
5. Server verifies ID tokens with Google `tokeninfo` and checks `aud`.

### Modem Pay (GMD prepaid)

Docs: https://docs.modempay.com/ — hosted `payment_link`, webhook HMAC-SHA512 on raw body.

| Env (exact names) | Mode |
|-------------------|------|
| `MODEM_TEST_SECRET` | test |
| `MODEM_TEST_WEBHOOK_SECRET` | test |
| `MODEM_LIVE_SECRET` | live |
| `MODEM_WEBHOOK_SECRET` | live webhook secret |

Dashboard → Developers → Webhooks → URL:

`PUBLIC_URL/api/webhooks/modempay`

Copy the signing secret into the matching `*_WEBHOOK_SECRET`.
Missing secrets disable Modem Pay with a clear admin message. **Never** send secrets to the browser or device.

Modem Pay has no automatic recurring billing in the docs we use → sell **prepaid month/year**; early renewal extends remaining time.

### PayPal Subscriptions (USD)

| Env (exact names) | Mode |
|-------------------|------|
| `PAYPAL_SANDBOX_CLIENT_ID` / `PAYPAL_SANDBOX_SECRET` / `PAYPAL_SANDBOX_WEBHOOK_ID` | test |
| `PAYPAL_LIVE_CLIENT_ID` / `PAYPAL_LIVE_SECRET` / `PAYPAL_LIVE_WEBHOOK_ID` | live |

1. Create a Product + two Billing Plans (monthly / yearly, USD) in the PayPal developer dashboard for the mode you use.
2. Paste plan IDs into **Admin → Payments** (`paypal_plan_monthly_id`, `paypal_plan_yearly_id`).
3. Webhook URL: `PUBLIC_URL/api/webhooks/paypal`
4. Subscribe to at least: `BILLING.SUBSCRIPTION.ACTIVATED`, `BILLING.SUBSCRIPTION.CANCELLED`, `BILLING.SUBSCRIPTION.SUSPENDED`, `BILLING.SUBSCRIPTION.EXPIRED`, `PAYMENT.SALE.COMPLETED`, `PAYMENT.SALE.REFUNDED`, `PAYMENT.SALE.REVERSED`.
5. Save the Webhook ID into the matching env var. Verification uses PayPal’s signature API.

Tag every payment with `app=ruju` + order id; ignore foreign events (shared merchant accounts).

### Optional media storage

Cloudinary / S3 env vars unchanged from before.

## User app (PWA) — GitHub Pages frontend

- **App (frontend):** https://buxinelectronics-art.github.io/Ruju/app/
- **API (backend):** `PUBLIC_URL` on Render (e.g. `https://ruju-zxb0.onrender.com`)
- Set on Render:
  - `APP_URL=https://buxinelectronics-art.github.io/Ruju/app`
  - `FRONTEND_ORIGIN=https://buxinelectronics-art.github.io` (exact Origin, no path)
  - `PUBLIC_URL=https://ruju-zxb0.onrender.com`
- Claim short links stay on Render for short QR: `PUBLIC_URL/c/<CLAIM_CODE>` → redirects to the GitHub app with `?code=`
- Sign-in silently retries while Render wakes (no “sleeping” message)
- Google Sign-In: add `https://buxinelectronics-art.github.io` as an authorized JavaScript origin
- Legal drafts: under `website/docs/app/legal/` on GitHub Pages

## Admin (GitHub Pages)

- UI: `https://buxinelectronics-art.github.io/Ruju/`
- Point API base at your Render URL (existing setting in the page).
- New tabs: **Users**, **Payments**. Device **View** shows owner, claim QR, grant/revoke Pro.

## Neon migration

On first boot with `DATABASE_URL`, schema is created and existing devices from the JSON `store` blob are imported into `devices_meta` **keeping token hashes**. Claim codes for migrated devices are written once to `audit_log` (`migrate_claim`) so admin can recover them; regenerate from admin for printed labels.

## Firmware

- Open `QuranPlayerV7/QuranPlayerV7.ino` (+ `huruf_bitmaps.h`, QR sources if present)
- Board: ESP32-C3, **Huge APP**, USB CDC On Boot Enabled
- Libraries: U8g2, arduino-libhelix (+ QRCode vendor files)
- Set `PRODUCT_ID` / `DEVICE_TOKEN` / `BACKEND_HOST`
- Pro: AI / Hadith / Q&A gated; Free features work offline; cached Pro ≤ 3 days

## Test checklist (keep `PAYMENT_MODE=test`)

- [ ] Register, email verify (or SMTP log), password reset
- [ ] Google Sign-In → complete country/address
- [ ] Admin add device → note claim code + QR URL
- [ ] Claim with Device ID + claim code; reject Device ID alone; reject wrong code; rate limit
- [ ] Temp claim from device hello QR (10 min)
- [ ] Trial once per device; second claim no second trial
- [ ] Subscribe Modem Pay test → webhook `charge.succeeded` unlocks Pro (return page alone does not)
- [ ] Duplicate webhook ignored; bad `x-modem-signature` rejected
- [ ] PayPal sandbox subscribe → activated / sale completed unlocks Pro
- [ ] Bad PayPal signature rejected; foreign `app` metadata ignored
- [ ] Renew early (Modem) extends expiry; cancel keeps access until period end
- [ ] Refund / reverse removes or marks paid access per handler
- [ ] Device: Pro lock screen + QR; KEY3 poll; KEY4 back; unlock without reboot
- [ ] Unpaid AI/Hadith/Q&A → `pro_required`
- [ ] Free: Quran, Ustaz, Adhan, Huruf, Songs, Wi-Fi still work with server down
- [ ] Admin Users / Payments / CSV / audit / grant-revoke Pro / unlink
- [ ] Account deletion blocked until renewals cancelled

## Could not test from this environment

- Live Modem Pay / live PayPal (do **not** switch `PAYMENT_MODE` to live here)
- Real SMTP delivery and Google OAuth consent on your domain
- Physical ESP32 button/QR scan and OLED QR readability
- End-to-end webhook delivery until secrets + webhook URLs are set on Render
- Exhaustive duplicate/refund matrix against provider sandboxes without your test keys
