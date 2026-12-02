# Ruju payments Worker (`ruju.buxinelectronics.workers.dev`)

Always-on PayPal + Modem Pay webhooks and Pro / shop order status. Reads active mode from Neon (`plan_settings.payment_mode`), verifies signatures with the matching secret set, and never trusts the browser.

## Secrets (must be Cloudflare Secrets — not plain Variables)

Admin **Testing / Live** calls `POST /payments/mode` on this Worker (not Render), so it never waits for a sleeping server.

**If you currently have these as plain Variables, delete them in the dashboard, then recreate as Secrets:**

| Delete (plain Variable) | Recreate as Secret |
| --- | --- |
| `DATABASE_URL` | `DATABASE_URL` |
| `MODEM_WEBHOOK_SECRET` | `MODEM_WEBHOOK_SECRET` (live) |
| `PAYPAL_LIVE_CLIENT_ID` | `PAYPAL_LIVE_CLIENT_ID` |
| `PAYPAL_LIVE_SECRET` | `PAYPAL_LIVE_SECRET` |
| `PAYPAL_WEBHOOK_ID` | `PAYPAL_LIVE_WEBHOOK_ID` (preferred name) |
| `PAYMENT_MODE` | *(do not recreate — mode comes from Neon)* |

Also create these Secrets if missing (test + live dual-key + Admin mode switch):

```bash
cd website/workers/payments
npx wrangler secret put DATABASE_URL
npx wrangler secret put ADMIN_PASSWORD
npx wrangler secret put GITHUB_TOKEN
npx wrangler secret put MODEM_TEST_PUBLIC_KEY
npx wrangler secret put MODEM_PUBLIC_KEY
npx wrangler secret put MODEM_TEST_WEBHOOK_SECRET
npx wrangler secret put MODEM_WEBHOOK_SECRET
npx wrangler secret put PAYPAL_SANDBOX_CLIENT_ID
npx wrangler secret put PAYPAL_SANDBOX_SECRET
npx wrangler secret put PAYPAL_SANDBOX_WEBHOOK_ID
npx wrangler secret put PAYPAL_LIVE_CLIENT_ID
npx wrangler secret put PAYPAL_LIVE_SECRET
npx wrangler secret put PAYPAL_LIVE_WEBHOOK_ID
```

`MODEM_TEST_PUBLIC_KEY` must be a real **`pk_test_…`** key (not `pk_live_`). Without it, Testing mode correctly hides Modem Pay while PayPal sandbox still works.

| Secret | Purpose |
| --- | --- |
| `DATABASE_URL` | Neon pooled connection string |
| `MODEM_TEST_WEBHOOK_SECRET` | Modem test webhook signing secret |
| `MODEM_WEBHOOK_SECRET` | Modem live webhook signing secret |
| `PAYPAL_SANDBOX_CLIENT_ID` | Sandbox Client ID |
| `PAYPAL_SANDBOX_SECRET` | Sandbox secret |
| `PAYPAL_SANDBOX_WEBHOOK_ID` | Sandbox webhook ID |
| `PAYPAL_LIVE_CLIENT_ID` | Live Client ID |
| `PAYPAL_LIVE_SECRET` | Live secret |
| `PAYPAL_LIVE_WEBHOOK_ID` | Live webhook ID |

Plain vars allowed in `wrangler.toml` / dashboard Variables only: `CORS_ORIGINS`.

Deploy:

```bash
npm install
npm run deploy
```

## Webhooks (test and live may share the same URL)

- PayPal: `https://ruju.buxinelectronics.workers.dev/webhooks/paypal`
- Modem: `https://ruju.buxinelectronics.workers.dev/webhooks/modempay`

Also keep Render backups:

- `https://ruju-zxb0.onrender.com/api/webhooks/paypal`
- `https://ruju-zxb0.onrender.com/api/webhooks/modempay`

The Worker detects test vs live from which signing secret / webhook ID verifies.

## Endpoints

| Path | Purpose |
| --- | --- |
| `GET /health` | Alive + which secret *names* are present (booleans only) |
| `POST /webhooks/modempay` | Modem events → Neon |
| `POST /webhooks/paypal` | PayPal events → Neon |
| `GET /pro/:productId` | Pro status for active mode |
| `GET /shop/orders/:id` | Shop paid? for active mode |
