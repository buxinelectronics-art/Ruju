# Ruju payments Worker (always-on)

This Cloudflare Worker receives PayPal and Modem Pay webhooks, writes to Neon, and answers Pro / shop order status. It does **not** sleep like a free Render web service.

## Why Cloudflare (not Vercel)

- Free Workers plan is enough for webhooks + light Pro checks.
- No cold-start sleep like Render’s free web service.
- Secrets live only in Cloudflare (`wrangler secret`), never in GitHub.

## What you create (non-technical steps)

### 1. Cloudflare account

1. Open [https://dash.cloudflare.com](https://dash.cloudflare.com) and sign up (free).
2. On your computer, install Node.js from [https://nodejs.org](https://nodejs.org) (LTS).
3. Open a terminal in this folder: `website/workers/payments`
4. Run:
   ```bash
   npm install
   npx wrangler login
   ```
   A browser window opens — approve Cloudflare.

### 2. Put secrets on the Worker

Still in this folder, run each command and paste the value when asked:

```bash
npx wrangler secret put DATABASE_URL
npx wrangler secret put MODEM_WEBHOOK_SECRET
npx wrangler secret put PAYPAL_CLIENT_ID
npx wrangler secret put PAYPAL_CLIENT_SECRET
npx wrangler secret put PAYPAL_WEBHOOK_ID
```

| Secret | Where to copy it from |
| --- | --- |
| `DATABASE_URL` | Neon dashboard → your project → Connection string (use the **pooled** / serverless URL if Neon shows one) |
| `MODEM_WEBHOOK_SECRET` | Modem Pay → Developers → Webhooks → signing secret (same mode as test/live) |
| `PAYPAL_CLIENT_ID` | PayPal Developer → your app → Client ID (public; sandbox for test) |
| `PAYPAL_CLIENT_SECRET` | PayPal Developer → Secret (never put this in GitHub) |
| `PAYPAL_WEBHOOK_ID` | PayPal → Webhooks → the ID of the webhook you create below |

Optional in `wrangler.toml` `[vars]`:

- `PAYMENT_MODE` = `test` or `live`
- `CORS_ORIGINS` = your GitHub Pages origin, e.g. `https://buxinelectronics-art.github.io`

### 3. Deploy

```bash
npm run deploy
```

Cloudflare prints a URL like:

`https://ruju-payments.<your-subdomain>.workers.dev`

### 4. Point webhooks at the Worker

Add **both** of these (Worker is primary; Render stays as backup):

**Modem Pay** (Developers → Webhooks):

- `https://ruju-payments.<subdomain>.workers.dev/webhooks/modempay`
- Also keep: `https://ruju-zxb0.onrender.com/api/webhooks/modempay`

**PayPal** (Developer Dashboard → Webhooks):

- `https://ruju-payments.<subdomain>.workers.dev/webhooks/paypal`
- Also keep: `https://ruju-zxb0.onrender.com/api/webhooks/paypal`

Subscribe to at least:

- Modem: `charge.succeeded` (and fail/cancel/refund if available)
- PayPal: `BILLING.SUBSCRIPTION.ACTIVATED`, `PAYMENT.SALE.COMPLETED`, `CHECKOUT.ORDER.COMPLETED`, `PAYMENT.CAPTURE.COMPLETED`, subscription cancel/suspend/expire

### 5. Tell the website about the Worker

On Render, set:

```
PAYMENTS_WORKER_URL=https://ruju-payments.<subdomain>.workers.dev
MODEM_PUBLIC_KEY=pk_test_...   (or pk_live_...)
PAYPAL_PUBLIC_CLIENT_ID=...    (same as Client ID — public)
```

Then in Admin → Billing, click **Save pricing** (publishes `plans.json`) or **Publish all to GitHub**.

### 6. Check it works

- Open `https://ruju-payments.<subdomain>.workers.dev/health` → should say `"ok": true`
- Open Pro check: `/pro/YOUR_DEVICE_ID`
- Pay in **test** mode from the shop or app; Pro / order should flip after the webhook (not after the browser redirect alone)

## Endpoints

| Path | Purpose |
| --- | --- |
| `GET /health` | Alive check |
| `POST /webhooks/modempay` | Modem Pay events → Neon |
| `POST /webhooks/paypal` | PayPal events → Neon |
| `GET /pro/:productId` | Pro status (no Render) |
| `GET /shop/orders/:id` | Shop order paid? (no Render) |
