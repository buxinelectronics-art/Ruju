/**
 * Ruju payments Worker — dual-mode (test+live) webhooks + Pro/order status.
 * Secrets via wrangler secret put only. Idempotent. Mode from verified signature.
 */
import { neon } from "@neondatabase/serverless";

const CORS_DEFAULT = "https://buxinelectronics-art.github.io";
let modeCache = { value: "test", at: 0 };

function corsHeaders(env, req) {
  const allowed = String(env.CORS_ORIGINS || CORS_DEFAULT)
    .split(",").map((s) => s.trim()).filter(Boolean);
  const origin = req.headers.get("Origin") || "";
  const allow = allowed.includes(origin) ? origin : allowed[0] || "*";
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Ruju-Session, X-Admin-Password",
    "Access-Control-Max-Age": "86400",
  };
}

function json(env, req, body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...corsHeaders(env, req) },
  });
}

function sql(env) {
  if (!env.DATABASE_URL) throw new Error("DATABASE_URL missing");
  return neon(env.DATABASE_URL);
}

function paypalBase(mode) {
  return mode === "live" ? "https://api-m.paypal.com" : "https://api-m.sandbox.paypal.com";
}

function paypalCreds(env, mode) {
  if (mode === "live") {
    return {
      clientId: env.PAYPAL_LIVE_CLIENT_ID || "",
      secret: env.PAYPAL_LIVE_SECRET || "",
      webhookId: env.PAYPAL_LIVE_WEBHOOK_ID || env.PAYPAL_WEBHOOK_ID || "",
    };
  }
  return {
    clientId: env.PAYPAL_SANDBOX_CLIENT_ID || env.PAYPAL_CLIENT_ID || "",
    secret: env.PAYPAL_SANDBOX_SECRET || env.PAYPAL_CLIENT_SECRET || "",
    webhookId: env.PAYPAL_SANDBOX_WEBHOOK_ID || "",
  };
}

function modemWebhookSecret(env, mode) {
  if (mode === "live") return env.MODEM_WEBHOOK_SECRET || "";
  return env.MODEM_TEST_WEBHOOK_SECRET || env.MODEM_WEBHOOK_SECRET || "";
}

async function activeMode(db) {
  const now = Date.now();
  if (now - modeCache.at < 30000) return modeCache.value;
  try {
    const rows = await db`SELECT COALESCE(payment_mode, 'test') AS m FROM plan_settings WHERE id=1`;
    const m = String(rows[0]?.m || "test").toLowerCase() === "live" ? "live" : "test";
    modeCache = { value: m, at: now };
    return m;
  } catch (_) {
    return modeCache.value || "test";
  }
}

async function hmacHex(secret, rawBytes, algo = "SHA-512") {
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: algo }, false, ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, rawBytes);
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function timingSafeEqualHex(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let out = 0;
  for (let i = 0; i < a.length; i++) out |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return out === 0;
}

async function claimEvent(db, id, provider, eventType, raw, mode) {
  try {
    await db`
      INSERT INTO webhook_events (id, provider, event_type, raw_json, processed, mode)
      VALUES (${id}, ${provider}, ${eventType}, ${raw}, FALSE, ${mode || ""})
    `;
    return true;
  } catch (err) {
    if (/unique|duplicate|already exists/i.test(String(err && err.message || err))) return false;
    // Older DBs without mode column
    try {
      await db`
        INSERT INTO webhook_events (id, provider, event_type, raw_json, processed)
        VALUES (${id}, ${provider}, ${eventType}, ${raw}, FALSE)
      `;
      return true;
    } catch (err2) {
      if (/unique|duplicate|already exists/i.test(String(err2 && err2.message || err2))) return false;
      throw err2;
    }
  }
}

async function markProcessed(db, id) {
  await db`UPDATE webhook_events SET processed=TRUE WHERE id=${id}`;
}

async function graceDays(db) {
  try {
    const rows = await db`SELECT COALESCE(grace_days, 3) AS g FROM plan_settings WHERE id=1`;
    return Math.max(0, Math.min(30, Number(rows[0]?.g || 3)));
  } catch (_) {
    return 3;
  }
}

async function extendPro(db, productId, days, userId, mode) {
  const rows = await db`SELECT plan_expires_at, COALESCE(pro_mode,'') AS pm FROM devices_meta WHERE product_id=${productId}`;
  if (!rows.length) return null;
  const now = Date.now();
  let base = now;
  const cur = rows[0].plan_expires_at ? new Date(rows[0].plan_expires_at).getTime() : 0;
  const same = !rows[0].pm || rows[0].pm === mode;
  if (same && cur > base) base = cur;
  const newExp = new Date(base + days * 86400000).toISOString();
  if (userId) {
    await db`
      UPDATE devices_meta
      SET plan='pro', plan_expires_at=${newExp}, pro_mode=${mode}, cancel_at_period_end=FALSE,
          owner_user_id=COALESCE(owner_user_id, ${userId})
      WHERE product_id=${productId}
    `;
  } else {
    await db`
      UPDATE devices_meta
      SET plan='pro', plan_expires_at=${newExp}, pro_mode=${mode}, cancel_at_period_end=FALSE
      WHERE product_id=${productId}
    `;
  }
  return newExp;
}

async function paymentExists(db, provider, providerPaymentId) {
  if (!providerPaymentId) return false;
  const rows = await db`
    SELECT 1 FROM payments
    WHERE provider=${provider} AND provider_payment_id=${providerPaymentId} AND status='succeeded'
    LIMIT 1
  `;
  return rows.length > 0;
}

function parseMeta(raw) {
  if (!raw) return {};
  if (typeof raw === "object") return raw;
  try { return JSON.parse(String(raw)); } catch (_) { return {}; }
}

async function activateModem(db, payload, mode) {
  const meta = parseMeta(payload.metadata);
  const amount = Number(payload.amount || 0);
  const currency = String(payload.currency || "GMD").toUpperCase();
  const payId = String(payload.id || "");
  const payMode = String(meta.mode || mode || "test");

  if (meta.app === "ruju-shop") {
    const orderId = String(meta.order_id || "");
    if (!orderId) return;
    if (await paymentExists(db, "modempay", payId)) return;
    const existing = await db`SELECT id, status, amount FROM shop_orders WHERE id=${orderId}`;
    if (existing.length && existing[0].status === "paid") return;
    if (existing.length) {
      if (Math.abs(Number(existing[0].amount || 0) - amount) > 0.01) return;
      await db`UPDATE shop_orders SET status='paid', mode=${payMode}, updated_at=NOW() WHERE id=${orderId}`;
    } else {
      await db`
        INSERT INTO shop_orders
          (id, customer_name, customer_phone, customer_address, quantity, provider,
           amount, currency, status, fulfillment, provider_ref, metadata_json, mode)
        VALUES (
          ${orderId}, ${String(meta.customer_name || "Shop customer")},
          ${String(meta.customer_phone || "")}, ${String(meta.customer_address || "")},
          ${Math.max(1, Number(meta.quantity || 1))}, 'modempay',
          ${amount}, ${currency}, 'paid', 'new', ${payId}, ${JSON.stringify(meta)}, ${payMode}
        )
      `;
    }
    await db`
      INSERT INTO payments (provider, provider_payment_id, amount, currency, status, raw_json, mode)
      VALUES ('modempay', ${payId}, ${amount}, ${currency}, 'succeeded', ${JSON.stringify(payload)}, ${payMode})
    `;
    return;
  }

  if (meta.app !== "ruju") return;
  const productId = String(meta.product_id || "");
  const period = String(meta.period || "monthly");
  const userId = meta.user_id ? Number(meta.user_id) : null;
  if (!productId) return;
  if (await paymentExists(db, "modempay", payId)) return;
  const days = period === "yearly" ? 365 : 30;
  await extendPro(db, productId, days, userId, payMode);
  await db`
    INSERT INTO payments (user_id, product_id, provider, provider_payment_id, amount, currency, status, raw_json, mode)
    VALUES (${userId}, ${productId}, 'modempay', ${payId}, ${amount}, ${currency}, 'succeeded', ${JSON.stringify(payload)}, ${payMode})
  `;
  if (userId) {
    await db`
      INSERT INTO subscriptions
        (user_id, product_id, provider, period, status, current_period_end, cancel_at_period_end, mode)
      VALUES (${userId}, ${productId}, 'modempay', ${period}, 'active',
              NOW() + (${String(days)} || ' days')::interval, TRUE, ${payMode})
    `;
  }
}

async function activatePaypal(db, resource, eventType, mode) {
  const custom = String(resource.custom_id || resource.custom || "");
  let productId = "", period = "monthly", userId = null, orderId = "", appKind = "";
  const payMode = mode || "test";

  if (custom.startsWith("ruju-shop:")) {
    appKind = "shop";
    orderId = custom.slice("ruju-shop:".length);
  } else if (custom.startsWith("ruju:")) {
    const parts = custom.split(":");
    if (parts.length >= 4 && (parts[2] === "monthly" || parts[2] === "yearly")) {
      appKind = "sub";
      productId = parts[1];
      period = parts[2];
      userId = parts[3] ? Number(parts[3]) : null;
      orderId = parts[4] || "";
    } else {
      orderId = parts[1] || "";
      appKind = "sub";
    }
  }

  const payId = String(resource.id || "");
  if (appKind === "shop" && orderId) {
    if (await paymentExists(db, "paypal", payId)) return;
    const amountObj = resource.amount || resource.purchase_units?.[0]?.amount || {};
    const amount = Number(amountObj.value || amountObj.total || 0);
    const currency = String(amountObj.currency_code || amountObj.currency || "USD").toUpperCase();
    const existing = await db`SELECT id, status FROM shop_orders WHERE id=${orderId}`;
    if (existing.length && existing[0].status === "paid") return;
    if (existing.length) {
      await db`UPDATE shop_orders SET status='paid', mode=${payMode}, updated_at=NOW() WHERE id=${orderId}`;
    } else {
      await db`
        INSERT INTO shop_orders
          (id, customer_name, customer_phone, customer_address, quantity, provider,
           amount, currency, status, fulfillment, provider_ref, metadata_json, mode)
        VALUES (${orderId}, 'Shop customer', '', '', 1, 'paypal',
                ${amount || 0}, ${currency}, 'paid', 'new', ${payId}, ${JSON.stringify({ custom })}, ${payMode})
      `;
    }
    await db`
      INSERT INTO payments (provider, provider_payment_id, amount, currency, status, raw_json, mode)
      VALUES ('paypal', ${payId}, ${amount || 0}, ${currency}, 'succeeded', ${JSON.stringify(resource)}, ${payMode})
    `;
    return;
  }

  if (!productId && resource.billing_agreement_id) {
    const subs = await db`
      SELECT product_id, user_id, period FROM subscriptions
      WHERE provider_sub_id=${resource.billing_agreement_id} ORDER BY id DESC LIMIT 1
    `;
    if (subs.length) {
      productId = subs[0].product_id;
      userId = subs[0].user_id;
      period = subs[0].period || "monthly";
    }
  }
  if (!productId && orderId) {
    try {
      const orders = await db`SELECT user_id, product_id, period FROM orders WHERE id=${orderId}`;
      if (orders.length) {
        productId = orders[0].product_id;
        userId = orders[0].user_id;
        period = orders[0].period || "monthly";
      }
    } catch (_) {}
  }
  if (!productId) return;
  if (await paymentExists(db, "paypal", payId)) return;
  const days = period === "yearly" ? 365 : 30;
  await extendPro(db, productId, days, userId, payMode);
  const amountObj = resource.amount || {};
  const amount = Number(amountObj.total || amountObj.value || 0);
  const currency = String(amountObj.currency || amountObj.currency_code || "USD");
  await db`
    INSERT INTO payments (user_id, product_id, provider, provider_payment_id, amount, currency, status, raw_json, mode)
    VALUES (${userId}, ${productId}, 'paypal', ${payId}, ${amount}, ${currency}, 'succeeded', ${JSON.stringify(resource)}, ${payMode})
  `;
  const subId = eventType.startsWith("BILLING") ? resource.id : resource.billing_agreement_id;
  if (subId && userId) {
    await db`
      INSERT INTO subscriptions
        (user_id, product_id, provider, provider_sub_id, period, status, current_period_end, mode)
      VALUES (${userId}, ${productId}, 'paypal', ${subId}, ${period}, 'active',
              NOW() + (${String(days)} || ' days')::interval, ${payMode})
    `;
  }
}

async function detectModemMode(env, rawBytes, signature) {
  if (!signature) return null;
  for (const mode of ["test", "live"]) {
    const secret = modemWebhookSecret(env, mode);
    if (!secret) continue;
    const expected = await hmacHex(secret, rawBytes, "SHA-512");
    if (timingSafeEqualHex(expected, String(signature).toLowerCase())) return mode;
  }
  return null;
}

async function verifyPaypalMode(env, headers, body, mode) {
  const { clientId, secret, webhookId } = paypalCreds(env, mode);
  if (!clientId || !secret || !webhookId) return false;
  const tokenRes = await fetch(`${paypalBase(mode)}/v1/oauth2/token`, {
    method: "POST",
    headers: {
      Authorization: "Basic " + btoa(`${clientId}:${secret}`),
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: "grant_type=client_credentials",
  });
  if (!tokenRes.ok) return false;
  const { access_token } = await tokenRes.json();
  const verifyRes = await fetch(`${paypalBase(mode)}/v1/notifications/verify-webhook-signature`, {
    method: "POST",
    headers: { Authorization: `Bearer ${access_token}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      auth_algo: headers.get("paypal-auth-algo"),
      cert_url: headers.get("paypal-cert-url"),
      transmission_id: headers.get("paypal-transmission-id"),
      transmission_sig: headers.get("paypal-transmission-sig"),
      transmission_time: headers.get("paypal-transmission-time"),
      webhook_id: webhookId,
      webhook_event: body,
    }),
  });
  if (!verifyRes.ok) return false;
  const out = await verifyRes.json();
  return out.verification_status === "SUCCESS";
}

async function detectPaypalMode(env, headers, body) {
  if (await verifyPaypalMode(env, headers, body, "test")) return "test";
  if (await verifyPaypalMode(env, headers, body, "live")) return "live";
  return null;
}

async function handleModemWebhook(env, req) {
  const raw = await req.arrayBuffer();
  const sig = req.headers.get("x-modem-signature") || "";
  const mode = await detectModemMode(env, raw, sig);
  if (!mode) return new Response("Invalid signature", { status: 400 });
  const text = new TextDecoder().decode(raw);
  let event;
  try { event = JSON.parse(text); } catch (_) { return new Response("Bad JSON", { status: 400 }); }
  const payload = event.payload || event.data || {};
  const eid = `${payload.id || ""}:${event.event || ""}`.slice(0, 200) || `modem:${Date.now()}`;
  const db = sql(env);
  const fresh = await claimEvent(db, eid, "modempay", String(event.event || ""), text, mode);
  if (!fresh) return new Response("", { status: 200 });
  const ev = event.event || "";
  if (["charge.succeeded", "payment.succeeded", "paymentrequest.success", "payment_intent.succeeded"].includes(ev)) {
    await activateModem(db, payload, mode);
  }
  await markProcessed(db, eid);
  return new Response("", { status: 200 });
}

async function handlePaypalWebhook(env, req) {
  const text = await req.text();
  let body;
  try { body = JSON.parse(text); } catch (_) { return new Response("Bad JSON", { status: 400 }); }
  const mode = await detectPaypalMode(env, req.headers, body);
  if (!mode) return new Response("Invalid signature", { status: 400 });
  const eid = String(body.id || "");
  if (!eid) return new Response("Missing id", { status: 400 });
  const db = sql(env);
  const fresh = await claimEvent(db, eid, "paypal", String(body.event_type || ""), text, mode);
  if (!fresh) return new Response("", { status: 200 });
  const et = body.event_type || "";
  const resource = body.resource || {};
  if (["BILLING.SUBSCRIPTION.ACTIVATED", "PAYMENT.SALE.COMPLETED"].includes(et)) {
    await activatePaypal(db, resource, et, mode);
  } else if (["CHECKOUT.ORDER.APPROVED", "CHECKOUT.ORDER.COMPLETED", "PAYMENT.CAPTURE.COMPLETED"].includes(et)) {
    await activatePaypal(db, resource, et, mode);
  } else if (["BILLING.SUBSCRIPTION.CANCELLED", "BILLING.SUBSCRIPTION.SUSPENDED", "BILLING.SUBSCRIPTION.EXPIRED"].includes(et)) {
    const subId = resource.id;
    if (subId) {
      const status = /CANCEL|EXPIRED/.test(et) ? "cancelled" : "suspended";
      await db`UPDATE subscriptions SET status=${status}, cancel_at_period_end=TRUE, updated_at=NOW() WHERE provider_sub_id=${subId}`;
      const rows = await db`SELECT product_id FROM subscriptions WHERE provider_sub_id=${subId} ORDER BY id DESC LIMIT 1`;
      if (rows[0]?.product_id) {
        await db`UPDATE devices_meta SET cancel_at_period_end=TRUE WHERE product_id=${rows[0].product_id}`;
        if (/EXPIRED|CANCEL/.test(et) && /EXPIRED/.test(et)) {
          await db`UPDATE devices_meta SET plan='free', plan_expires_at=NOW() WHERE product_id=${rows[0].product_id}`;
        }
      }
    }
  }
  await markProcessed(db, eid);
  return new Response("", { status: 200 });
}

async function proStatus(env, req, productId) {
  const db = sql(env);
  const active = await activeMode(db);
  const grace = await graceDays(db);
  const rows = await db`
    SELECT plan, plan_expires_at, trial_ends_at, cancel_at_period_end, name, COALESCE(pro_mode,'') AS pro_mode
    FROM devices_meta WHERE product_id=${productId}
  `;
  if (!rows.length) {
    return json(env, req, { product_id: productId, plan: "free", you_are_pro: false, mode: active });
  }
  const row = rows[0];
  const now = Date.now();
  const graceMs = grace * 86400000;
  let plan = String(row.plan || "free").toLowerCase();
  let exp = row.plan_expires_at ? new Date(row.plan_expires_at).getTime() : 0;
  const proMode = (row.pro_mode || active || "test").toLowerCase();
  let youArePro = false;
  if (plan === "pro" && exp && exp + graceMs > now && proMode === active) youArePro = true;
  else if (row.trial_ends_at) {
    const t = new Date(row.trial_ends_at).getTime();
    if (t + graceMs > now && active === "test") {
      youArePro = true;
      plan = "pro";
      exp = t;
    }
  }
  if (!youArePro) plan = "free";
  return json(env, req, {
    product_id: productId,
    name: row.name || "",
    plan,
    you_are_pro: youArePro,
    plan_expires_at: exp ? new Date(exp).toISOString() : null,
    cancel_at_period_end: Boolean(row.cancel_at_period_end),
    pro_mode: proMode,
    mode: active,
    source: "worker",
  });
}

async function shopOrderStatus(env, req, orderId) {
  const db = sql(env);
  const active = await activeMode(db);
  const rows = await db`
    SELECT id, status, fulfillment, amount, currency, quantity, COALESCE(mode,'test') AS mode
    FROM shop_orders WHERE id=${orderId}
  `;
  if (!rows.length) {
    return json(env, req, { id: orderId, paid: false, status: "unknown", mode: active });
  }
  const r = rows[0];
  const realPaid = r.status === "paid" && String(r.mode) === active;
  return json(env, req, {
    id: r.id,
    status: r.status,
    fulfillment: r.fulfillment,
    amount: Number(r.amount),
    currency: r.currency,
    quantity: Number(r.quantity),
    paid: realPaid,
    mode: r.mode,
    active_mode: active,
    source: "worker",
  });
}

function adminOk(env, req) {
  const got = req.headers.get("X-Admin-Password") || "";
  const want = env.ADMIN_PASSWORD || "";
  if (!want || !got || got.length !== want.length) return false;
  let out = 0;
  for (let i = 0; i < want.length; i++) out |= got.charCodeAt(i) ^ want.charCodeAt(i);
  return out === 0;
}

function modemPublicForMode(env, mode) {
  if (mode === "live") {
    const live = (env.MODEM_LIVE_PUBLIC_KEY || "").trim();
    if (live && !live.startsWith("pk_test_")) return { key: live, note: "MODEM_LIVE_PUBLIC_KEY" };
    const fb = (env.MODEM_PUBLIC_KEY || "").trim();
    if (fb.startsWith("pk_live_")) return { key: fb, note: "MODEM_PUBLIC_KEY" };
    return { key: "", note: "Missing MODEM_LIVE_PUBLIC_KEY / pk_live_" };
  }
  const test = (env.MODEM_TEST_PUBLIC_KEY || "").trim();
  if (test.startsWith("pk_test_")) return { key: test, note: "MODEM_TEST_PUBLIC_KEY" };
  if (test.startsWith("pk_live_")) return { key: "", note: "MODEM_TEST_PUBLIC_KEY is pk_live_ — need pk_test_" };
  const fb = (env.MODEM_PUBLIC_KEY || "").trim();
  if (fb.startsWith("pk_test_")) return { key: fb, note: "MODEM_PUBLIC_KEY" };
  return { key: "", note: "Missing MODEM_TEST_PUBLIC_KEY (pk_test_)" };
}

function paypalClientForMode(env, mode) {
  if (mode === "live") return (env.PAYPAL_LIVE_CLIENT_ID || "").trim();
  return (env.PAYPAL_SANDBOX_CLIENT_ID || env.PAYPAL_CLIENT_ID || "").trim();
}

async function loadPlanRow(db) {
  const rows = await db`
    SELECT
      COALESCE(payment_mode, 'test') AS payment_mode,
      COALESCE(modem_enabled, TRUE) AS modem_enabled,
      COALESCE(paypal_enabled, TRUE) AS paypal_enabled,
      COALESCE(modem_monthly_gmd, 150) AS modem_monthly_gmd,
      COALESCE(modem_yearly_gmd, 1500) AS modem_yearly_gmd,
      COALESCE(paypal_monthly_usd, 4.99) AS paypal_monthly_usd,
      COALESCE(paypal_yearly_usd, 49.99) AS paypal_yearly_usd,
      COALESCE(grace_days, 3) AS grace_days,
      COALESCE(shop_name, 'Ruju Quran Player') AS shop_name,
      COALESCE(shop_description, '') AS shop_description,
      COALESCE(shop_price_gmd, 4500) AS shop_price_gmd,
      COALESCE(shop_price_usd, 79) AS shop_price_usd,
      COALESCE(shop_enabled, TRUE) AS shop_enabled,
      COALESCE(shop_media_json, '[]') AS shop_media_json,
      COALESCE(shop_box_contents_json, '[]') AS shop_box_contents_json,
      COALESCE(paypal_plan_monthly_id, '') AS paypal_plan_monthly_id,
      COALESCE(paypal_plan_yearly_id, '') AS paypal_plan_yearly_id,
      COALESCE(paypal_sandbox_plan_monthly_id, '') AS paypal_sandbox_plan_monthly_id,
      COALESCE(paypal_sandbox_plan_yearly_id, '') AS paypal_sandbox_plan_yearly_id,
      COALESCE(paypal_live_plan_monthly_id, '') AS paypal_live_plan_monthly_id,
      COALESCE(paypal_live_plan_yearly_id, '') AS paypal_live_plan_yearly_id
    FROM plan_settings WHERE id=1
  `;
  return rows[0] || null;
}

function buildPlansCatalog(env, row, mode) {
  const modem = modemPublicForMode(env, mode);
  const planMonthly = mode === "live"
    ? (row.paypal_live_plan_monthly_id || "")
    : (row.paypal_sandbox_plan_monthly_id || row.paypal_plan_monthly_id || "");
  const planYearly = mode === "live"
    ? (row.paypal_live_plan_yearly_id || "")
    : (row.paypal_sandbox_plan_yearly_id || row.paypal_plan_yearly_id || "");
  return {
    version: 1,
    mode,
    title: "Go Pro",
    subtitle: "Unlock AI on your player",
    benefits: [
      "Ustaz AI answers on your device",
      "Hadith on your device",
      "Q&A on your device",
    ],
    modem_enabled: row.modem_enabled !== false,
    paypal_enabled: row.paypal_enabled !== false,
    modem_monthly_gmd: Number(row.modem_monthly_gmd || 0),
    modem_yearly_gmd: Number(row.modem_yearly_gmd || 0),
    paypal_monthly_usd: Number(row.paypal_monthly_usd || 0),
    paypal_yearly_usd: Number(row.paypal_yearly_usd || 0),
    paypal_client_id: paypalClientForMode(env, mode),
    paypal_plan_monthly_id: planMonthly,
    paypal_plan_yearly_id: planYearly,
    modem_public_key: modem.key,
    modem_checkout_base: mode === "live"
      ? "https://checkout.modempay.com/api/pay"
      : "https://test.checkout.modempay.com/api/pay",
    worker_base: "https://ruju.buxinelectronics.workers.dev",
    grace_days: Number(row.grace_days || 3),
    modem_renewal_mode: "manual_period",
    updated_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
  };
}

function buildShopProduct(row, mode) {
  let media = [];
  let box = [];
  try { media = JSON.parse(row.shop_media_json || "[]"); } catch (_) {}
  try { box = JSON.parse(row.shop_box_contents_json || "[]"); } catch (_) {}
  if (!Array.isArray(media) || !media.length) {
    media = [{ type: "image", url: "./images/device-placeholder.svg", alt: row.shop_name || "Ruju Quran Player" }];
  }
  if (!Array.isArray(box) || !box.length) {
    box = ["Quran Player device", "USB cable", "Quick start guide"];
  }
  return {
    version: 1,
    name: row.shop_name || "Ruju Quran Player",
    description: row.shop_description || "",
    price_gmd: Number(row.shop_price_gmd || 0),
    price_usd: Number(row.shop_price_usd || 0),
    currency_gmd: "GMD",
    currency_usd: "USD",
    box_contents: box,
    media,
    enabled: row.shop_enabled !== false,
    mode,
    updated_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
  };
}

async function ghApi(env, method, path, body) {
  const repo = env.GITHUB_REPO || "buxinelectronics-art/Ruju";
  const token = env.GITHUB_TOKEN || "";
  if (!token) throw new Error("GITHUB_TOKEN missing on Worker");
  const r = await fetch(`https://api.github.com/repos/${repo}/${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "Content-Type": "application/json",
      "User-Agent": "ruju-payments-worker",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: body == null ? undefined : JSON.stringify(body),
  });
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (_) { data = { raw: text.slice(0, 200) }; }
  if (!r.ok) throw new Error(`GitHub ${method} ${path} failed ${r.status}: ${text.slice(0, 200)}`);
  return data;
}

function bytesToBase64(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

async function publishCatalogs(env, row, mode) {
  const branch = env.GITHUB_BRANCH || "main";
  const plans = buildPlansCatalog(env, row, mode);
  const shop = buildShopProduct(row, mode);
  const files = {
    "website/docs/app/plans.json": JSON.stringify(plans, null, 2) + "\n",
    "website/docs/shop/product.json": JSON.stringify(shop, null, 2) + "\n",
  };
  const ref = await ghApi(env, "GET", `git/ref/heads/${branch}`);
  const oldCommit = ref.object.sha;
  const commit = await ghApi(env, "GET", `git/commits/${oldCommit}`);
  const baseTree = commit.tree.sha;
  const treeItems = [];
  for (const [path, content] of Object.entries(files)) {
    const blob = await ghApi(env, "POST", "git/blobs", {
      content: bytesToBase64(content),
      encoding: "base64",
    });
    treeItems.push({ path, mode: "100644", type: "blob", sha: blob.sha });
  }
  const tree = await ghApi(env, "POST", "git/trees", { base_tree: baseTree, tree: treeItems });
  const newCommit = await ghApi(env, "POST", "git/commits", {
    message: `Worker: publish catalogs for ${mode} mode`,
    tree: tree.sha,
    parents: [oldCommit],
  });
  await ghApi(env, "PATCH", `git/refs/heads/${branch}`, { sha: newCommit.sha, force: false });
  return {
    sha: newCommit.sha,
    mode,
    paypal_client_id_published: Boolean(plans.paypal_client_id),
    modem_public_key_published: Boolean(plans.modem_public_key),
    paypal_plans_published: Boolean(plans.paypal_plan_monthly_id && plans.paypal_plan_yearly_id),
    modem_note: modemPublicForMode(env, mode).note,
    message: "Published to GitHub",
  };
}

async function handleSetMode(env, req) {
  if (!adminOk(env, req)) return json(env, req, { error: "Wrong password" }, 401);
  const t0 = Date.now();
  const body = await req.json().catch(() => ({}));
  const want = String(body.mode || "").trim().toLowerCase();
  if (want !== "test" && want !== "live") {
    return json(env, req, { error: "mode must be test or live" }, 400);
  }
  const db = sql(env);
  if (want === "live") {
    const missing = [];
    if (!paypalClientForMode(env, "live")) missing.push("PAYPAL_LIVE_CLIENT_ID");
    if (!(env.PAYPAL_LIVE_SECRET || "").trim()) missing.push("PAYPAL_LIVE_SECRET");
    if (!(env.PAYPAL_LIVE_WEBHOOK_ID || env.PAYPAL_WEBHOOK_ID || "").trim()) missing.push("PAYPAL_LIVE_WEBHOOK_ID");
    const modem = modemPublicForMode(env, "live");
    if (!modem.key) missing.push(modem.note);
    const row0 = await loadPlanRow(db);
    if (!row0?.paypal_live_plan_monthly_id) missing.push("PayPal live monthly plan ID");
    if (!row0?.paypal_live_plan_yearly_id) missing.push("PayPal live yearly plan ID");
    if (missing.length) {
      return json(env, req, {
        ok: false,
        error: "Cannot switch to Live — missing: " + missing.join("; "),
        missing,
      }, 400);
    }
  }
  await db`UPDATE plan_settings SET payment_mode=${want}, updated_at=NOW() WHERE id=1`;
  modeCache = { value: want, at: Date.now() };
  try {
    await db`INSERT INTO audit_log (actor, action, detail) VALUES (${"admin"}, ${"payment_mode"}, ${want})`;
  } catch (_) {}
  const row = await loadPlanRow(db);
  let github = { published: false };
  try {
    github = { published: true, ...(await publishCatalogs(env, row, want)) };
  } catch (ex) {
    github = { published: false, error: String(ex && ex.message || ex).slice(0, 300) };
  }
  const modem = modemPublicForMode(env, want);
  return json(env, req, {
    ok: true,
    mode: want,
    elapsed_ms: Date.now() - t0,
    note: github.published
      ? `Saved on Cloudflare Worker — mode is ${want === "live" ? "Live" : "Testing"}. Published to GitHub.`
      : `Saved mode on Worker, but GitHub publish failed: ${github.error || "unknown"}`,
    github,
    keys: {
      mode: want,
      paypal_client_id_present: Boolean(paypalClientForMode(env, want)),
      modem_public_key_present: Boolean(modem.key),
      modem_public_key_source: modem.note,
      worker_base: "https://ruju.buxinelectronics.workers.dev",
    },
    plans: {
      payment_mode: want,
      modem_enabled: row?.modem_enabled !== false,
      paypal_enabled: row?.paypal_enabled !== false,
      modem_monthly_gmd: Number(row?.modem_monthly_gmd || 0),
      modem_yearly_gmd: Number(row?.modem_yearly_gmd || 0),
      paypal_monthly_usd: Number(row?.paypal_monthly_usd || 0),
      paypal_yearly_usd: Number(row?.paypal_yearly_usd || 0),
      paypal_plan_monthly_id: want === "live"
        ? (row?.paypal_live_plan_monthly_id || "")
        : (row?.paypal_sandbox_plan_monthly_id || row?.paypal_plan_monthly_id || ""),
      paypal_plan_yearly_id: want === "live"
        ? (row?.paypal_live_plan_yearly_id || "")
        : (row?.paypal_sandbox_plan_yearly_id || row?.paypal_plan_yearly_id || ""),
    },
  });
}

async function handleGetMode(env, req) {
  const db = sql(env);
  const mode = await activeMode(db);
  const modem = modemPublicForMode(env, mode);
  return json(env, req, {
    ok: true,
    mode,
    keys: {
      mode,
      paypal_client_id_present: Boolean(paypalClientForMode(env, mode)),
      modem_public_key_present: Boolean(modem.key),
      modem_public_key_source: modem.note,
    },
  });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(env, req) });
    }
    try {
      if (url.pathname === "/" || url.pathname === "/health") {
        let mode = "unknown";
        try { mode = await activeMode(sql(env)); } catch (_) {}
        return json(env, req, {
          ok: true,
          service: "ruju-payments",
          mode,
          secrets_hint: {
            database: Boolean(env.DATABASE_URL),
            modem_test: Boolean(env.MODEM_TEST_WEBHOOK_SECRET),
            modem_live: Boolean(env.MODEM_WEBHOOK_SECRET),
            paypal_sandbox: Boolean(env.PAYPAL_SANDBOX_CLIENT_ID && env.PAYPAL_SANDBOX_SECRET && env.PAYPAL_SANDBOX_WEBHOOK_ID),
            paypal_live: Boolean(env.PAYPAL_LIVE_CLIENT_ID && env.PAYPAL_LIVE_SECRET && (env.PAYPAL_LIVE_WEBHOOK_ID || env.PAYPAL_WEBHOOK_ID)),
            admin_password: Boolean(env.ADMIN_PASSWORD),
            github_token: Boolean(env.GITHUB_TOKEN),
            modem_test_pk: Boolean((env.MODEM_TEST_PUBLIC_KEY || "").startsWith("pk_test_")),
            modem_live_pk: Boolean((env.MODEM_LIVE_PUBLIC_KEY || env.MODEM_PUBLIC_KEY || "").startsWith("pk_live_")),
          },
        });
      }
      if (url.pathname === "/payments/mode" && req.method === "GET") {
        return await handleGetMode(env, req);
      }
      if (url.pathname === "/payments/mode" && req.method === "POST") {
        return await handleSetMode(env, req);
      }
      if (url.pathname === "/webhooks/modempay" && req.method === "POST") {
        return await handleModemWebhook(env, req);
      }
      if (url.pathname === "/webhooks/paypal" && req.method === "POST") {
        return await handlePaypalWebhook(env, req);
      }
      if (url.pathname.startsWith("/pro/") && req.method === "GET") {
        return await proStatus(env, req, decodeURIComponent(url.pathname.slice("/pro/".length)));
      }
      if (url.pathname.startsWith("/shop/orders/") && req.method === "GET") {
        return await shopOrderStatus(env, req, decodeURIComponent(url.pathname.slice("/shop/orders/".length)));
      }
      return json(env, req, { error: "Not found" }, 404);
    } catch (err) {
      return json(env, req, { error: String(err && err.message || err) }, 500);
    }
  },
};
