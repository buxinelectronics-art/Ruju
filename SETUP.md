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
| `PUBLIC_URL` | Render API HTTPS URL, **no trailing slash** — webhooks + API only |
| `APP_URL` | PWA on GitHub Pages, e.g. `https://buxinelectronics-art.github.io/Ruju/app` |
| `SITE_URL` | optional site root for claim QR (default `https://buxinelectronics-art.github.io/Ruju`) |
| `FRONTEND_ORIGIN` | `https://buxinelectronics-art.github.io` (CORS; no path) |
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
2. Authorized JavaScript origins: **`https://buxinelectronics-art.github.io`** (required for the Pages app).
3. Set `GOOGLE_CLIENT_ID` on Render to the Web client ID.
4. Server verifies ID tokens with Google `tokeninfo` and checks `aud`.
5. Auth uses **Bearer / X-Ruju-Session** headers (not cross-site cookies).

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

- **Site root / Admin:** https://buxinelectronics-art.github.io/Ruju/
- **App (frontend):** https://buxinelectronics-art.github.io/Ruju/app/
- **API (backend):** `PUBLIC_URL` on Render (e.g. `https://ruju-zxb0.onrender.com`)
- Set on Render:
  - `APP_URL=https://buxinelectronics-art.github.io/Ruju/app`
  - `SITE_URL=https://buxinelectronics-art.github.io/Ruju` (optional; this is the default)
  - `FRONTEND_ORIGIN=https://buxinelectronics-art.github.io`
  - `PUBLIC_URL=https://ruju-zxb0.onrender.com`
- **Claim QR (53 chars, QR v3 L):** `https://buxinelectronics-art.github.io/Ruju/?c=XXXXXX`  
  (6-character code). Root page forwards `?c=` into the app and keeps the code through sign-up. Admin still loads when `?c=` is absent.
- Legacy Render `/c/CODE` redirects to the same GitHub `?c=` URL.
- Auth: session token in `Authorization` / `X-Ruju-Session` (no cross-site cookies).
- Sign-in silently retries while Render wakes.
- Google Sign-In: authorized JS origin `https://buxinelectronics-art.github.io`
- City list: `app/data/cities.json` (GeoNames CC BY 4.0 subset)
- Legal drafts: `website/docs/app/legal/`

## Admin (GitHub Pages)

- UI: `https://buxinelectronics-art.github.io/Ruju/` (same root; claim QR does not break it)
- Tabs: Devices, Users, Billing, Subscriptions, Payments, Analysis, Audit, …
- Device **View**: owner, claim QR (GitHub `?c=`), regen, unlink (new claim), grant/revoke Pro
- Users: modal profile + devices; delete user

## Neon migration

On first boot with `DATABASE_URL`, schema is created and existing devices from the JSON `store` blob are imported into `devices_meta` **keeping token hashes**. Claim codes for migrated devices are written once to `audit_log` (`migrate_claim`); regenerate from admin for printed labels. Additive columns (`city`, claim `user_id`, …) are applied with `ALTER … IF NOT EXISTS`.

## Firmware

- Open `QuranPlayerV7/QuranPlayerV7.ino` (+ `huruf_bitmaps.h`, QR sources)
- Board: ESP32-C3, **Huge APP**, USB CDC On Boot Enabled
- Libraries: U8g2, arduino-libhelix (+ QRCode vendor files)
- Set `PRODUCT_ID` / `DEVICE_TOKEN` / `BACKEND_HOST`
- Onboarding: Wi‑Fi → claim QR (poll 5 s) → Connected → Home; unlink returns to claim
- Pro: AI / Hadith / Q&A only (“Go Pro”); **Ustaz is free**; cached Pro ≤ 3 days
- Settings → Device Info (ID, claim, link, plan, Show QR)
- **Adhan (FW 7.6+):** open Adhan → scroll → **OK** play/stop anytime; auto window 5 min; audio from `docs/adhan/*.mp3` on Pages
- **Companion settings:** device GETs `/api/device/companion` only when `companion_version` changes (~2 KB). App: Worship → Adhan.

## Islamic Companion

| Part | Status |
|------|--------|
| 0 Memory / compact settings | Done (heap watermark, companion API) |
| 1 Adhan play + app settings | Done (press-to-play, Pages MP3, prayer toggles) |
| 2 Salawat | Done (admin voices, app settings, FW 7.7 timer + LittleFS ≤150 KB) |
| 3 Daily Azkar | Done (admin CRUD/Excel, app reader, FW 7.8 menu + reminders) |
| 4 Daily Hadith (Pro) | Done (0–5/day + times, cycle, favs/history, FW 7.9) |
| 5 Device personalisation | Done (start screen, menu order, brightness, copy, FW 8.0) |
| 6 Extra features | Done (Tasbih/Hijri/Friday/Ramadan/fasting/Ayah/Dua/99 Names/Quran tools; FW 8.1) |
| 7 Sound rules | Done (priority AI→Adhan→user→Azkar→Salawat; silent 1h; ±5 min Adhan window) |
| 8 App redesign | Done (Home/Worship/Quran/Device/Account bottom nav) |
| 9 Authentic content | Done (empty until Admin; Dua / 99 Names / daily Ayah APIs — no AI text) |

Upload in Admin → Adhan: `adhan.mp3` and `fajr.mp3` (Fajr currently copies Adhan until you upload a Fajr voice).  
Upload in Admin → Salawat: short human MP3 ≤150 KB, set default. Empty until you upload.  
Upload in Admin → Dua / 99 Names (and set daily Ayah meta) before device/app readers show text.  
Flash **FW 8.1**. Redeploy Render after pull so Neon creates new tables. No new secrets for Parts 6–9.

## Test checklist (keep `PAYMENT_MODE=test`)

- [ ] Register with country/city/address; email verify; password reset
- [ ] Google Sign-In → complete city profile
- [ ] QR `…/Ruju/?c=CODE` opens app (not admin); code survives signup
- [ ] Admin add device → 6-char claim + GitHub QR URL (53 chars)
- [ ] Claim with code; reject Device ID alone; reject wrong code; IP/account/global rate limit
- [ ] Device hello temp claim QR; poll unlocks when claimed
- [ ] Trial once per device
- [ ] After claim: Go Pro / Not now
- [ ] No linked device → only Connect / Add (not full app)
- [ ] Modem Pay test → webhook unlocks Pro (return page alone does not)
- [ ] Bad Modem signature rejected; duplicate ignored
- [ ] PayPal sandbox subscribe → activated unlocks Pro
- [ ] Bad PayPal signature / foreign `app` ignored
- [ ] Renew / cancel / unlink regenerates claim; device returns to claim screen
- [ ] Pro lock: AI/Hadith/Q&A; Ustaz never locked; KEY3/KEY4; unlock live
- [ ] Free features offline when previously linked
- [ ] Admin Users modal/delete; Billing/Subscriptions/Payments/Analysis/Audit pages
- [ ] Account deletion blocked until renewals cancelled

## Could not test from this environment

- Live Modem Pay / live PayPal (do **not** switch `PAYMENT_MODE` to live here)
- Real SMTP delivery and Google OAuth on your phone
- Physical ESP32 OLED QR scan on iPhone/Android
- End-to-end webhook delivery until secrets + webhook URLs are set on Render
- Exhaustive sandbox refund/reversal matrix without your test keys
- Full iPhone Safari + Android Chrome payment-return walkthrough (Pages + Render cold start)
