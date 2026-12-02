/**
 * Ruju payments Worker — always-on webhooks + Pro status (Neon).
 * Secrets stay in Cloudflare env only. Idempotent: same event twice is harmless.
 */
import { neon } from "@neondatabase/serverless";

const CORS_DEFAULT = "https://buxinelectronics-art.github.io";

function corsHeaders(env, req) {
  const allowed = String(env.CORS_ORIGINS || CORS_DEFAULT)
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const origin = req.headers.get("Origin") || "";
  const allow = allowed.includes(origin) ? origin : allowed[0] || "*";
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Ruju-Session",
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

async function hmacHex(secret, rawBytes, algo = "SHA-512") {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: algo },
    false,
    ["sign"],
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

async function claimEvent(db, id, provider, eventType, raw) {
  try {
    await db`
      INSERT INTO webhook_events (id, provider, event_type, raw_json, processed)
      VALUES (${id}, ${provider}, ${eventType}, ${raw}, FALSE)
    `;
    return true;
  } catch (err) {
    const msg = String(err && err.message || err);
    if (/unique|duplicate|already exists/i.test(msg)) return false;
    throw err;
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

async function extendPro(db, productId, days, userId) {
  const rows = await db`
    SELECT plan_expires_at FROM devices_meta WHERE product_id=${productId}
  `;
  if (!rows.length) return null;
  const now = Date.now();
  let base = now;
  const cur = rows[0].plan_expires_at ? new Date(rows[0].plan_expires_at).getTime() : 0;
  if (cur > base) base = cur;
  const newExp = new Date(base + days * 86400000).toISOString();
  if (userId) {
    await db`
      UPDATE devices_meta
      SET plan='pro', plan_expires_at=${newExp}, cancel_at_period_end=FALSE,
          owner_user_id=COALESCE(owner_user_id, ${userId})
      WHERE product_id=${productId}
    `;
  } else {
    await db`
      UPDATE devices_meta
      SET plan='pro', plan_expires_at=${newExp}, cancel_at_period_end=FALSE
      WHERE product_id=${productId}
    `;
  }
  return newExp;
}

async function paymentExists(db, provider, providerPaymentId) {
  if (!providerPaymentId) return false;
  const rows = await db`
    SELECT 1 FROM payments
    WHERE provider=${provider} AND provider_payment_id=${providerPaymentId}
      AND status='succeeded'
    LIMIT 1
  `;
  return rows.length > 0;
}

function parseMeta(raw) {
  if (!raw) return {};
  if (typeof raw === "object") return raw;
  try {
    return JSON.parse(String(raw));
  } catch (_) {
    return {};
  }
}

async function activateModem(db, payload) {
  const meta = parseMeta(payload.metadata);
  const amount = Number(payload.amount || 0);
  const currency = String(payload.currency || "GMD").toUpperCase();
  const payId = String(payload.id || "");

  if (meta.app === "ruju-shop") {
    const orderId = String(meta.order_id || "");
    if (!orderId) return;
    if (await paymentExists(db, "modempay", payId)) return;
    const existing = await db`SELECT id, status, amount FROM shop_orders WHERE id=${orderId}`;
    if (existing.length && existing[0].status === "paid") return;
    if (existing.length) {
      const expected = Number(existing[0].amount || 0);
      if (Math.abs(expected - amount) > 0.01) return;
      await db`UPDATE shop_orders SET status='paid', updated_at=NOW() WHERE id=${orderId}`;
    } else {
      await db`
        INSERT INTO shop_orders
          (id, customer_name, customer_phone, customer_address, quantity, provider,
           amount, currency, status, fulfillment, provider_ref, metadata_json)
        VALUES (
          ${orderId},
          ${String(meta.customer_name || "Shop customer")},
          ${String(meta.customer_phone || "")},
          ${String(meta.customer_address || "")},
          ${Math.max(1, Number(meta.quantity || 1))},
          'modempay',
          ${amount},
          ${currency},
          'paid',
          'new',
          ${payId},
          ${JSON.stringify(meta)}
        )
      `;
    }
    // payments.order_id FK points at subscriptions orders table — leave null for shop.
    await db`
      INSERT INTO payments (product_id, provider, provider_payment_id, amount, currency, status, raw_json)
      VALUES (NULL, 'modempay', ${payId}, ${amount}, ${currency}, 'succeeded', ${JSON.stringify(payload)})
    `;
    return;
  }

  if (meta.app !== "ruju") return;
  const productId = String(meta.product_id || "");
  const period = String(meta.period || "monthly");
  const userId = meta.user_id ? Number(meta.user_id) : null;
  const orderId = String(meta.order_id || "");
  if (!productId) return;
  if (await paymentExists(db, "modempay", payId)) return;
  const days = period === "yearly" ? 365 : 30;
  await extendPro(db, productId, days, userId);
  // Only attach order_id when it exists in orders (Render-created). Pages refs stay null.
  let orderFk = null;
  if (orderId) {
    try {
      const found = await db`SELECT id FROM orders WHERE id=${orderId}`;
      if (found.length) orderFk = orderId;
    } catch (_) {}
  }
  await db`
    INSERT INTO payments (order_id, user_id, product_id, provider, provider_payment_id, amount, currency, status, raw_json)
    VALUES (
      ${orderFk},
      ${userId},
      ${productId},
      'modempay',
      ${payId},
      ${amount},
      ${currency},
      'succeeded',
      ${JSON.stringify(payload)}
    )
  `;
  if (userId) {
    await db`
      INSERT INTO subscriptions
        (user_id, product_id, provider, period, status, current_period_end, cancel_at_period_end)
      VALUES (
        ${userId},
        ${productId},
        'modempay',
        ${period},
        'active',
        NOW() + (${String(days)} || ' days')::interval,
        TRUE
      )
    `;
  }
  if (orderFk) {
    try {
      await db`UPDATE orders SET status='paid', updated_at=NOW() WHERE id=${orderFk} AND status <> 'paid'`;
    } catch (_) {}
  }
}

async function activatePaypal(db, resource, eventType) {
  const custom = String(resource.custom_id || resource.custom || "");
  let productId = "";
  let period = "monthly";
  let userId = null;
  let orderId = "";
  let appKind = "";

  if (custom.startsWith("ruju-shop:")) {
    appKind = "shop";
    orderId = custom.slice("ruju-shop:".length);
  } else if (custom.startsWith("ruju:")) {
    appKind = "sub";
    const parts = custom.split(":");
    // ruju:orderId  OR  ruju:pid:period:userId:ref
    if (parts.length >= 4) {
      productId = parts[1];
      period = parts[2] === "yearly" ? "yearly" : "monthly";
      userId = parts[3] ? Number(parts[3]) : null;
      orderId = parts[4] || "";
    } else {
      orderId = parts[1] || "";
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
      await db`UPDATE shop_orders SET status='paid', updated_at=NOW() WHERE id=${orderId}`;
    } else {
      await db`
        INSERT INTO shop_orders
          (id, customer_name, customer_phone, customer_address, quantity, provider,
           amount, currency, status, fulfillment, provider_ref, metadata_json)
        VALUES (
          ${orderId}, 'Shop customer', '', '', 1, 'paypal',
          ${amount || 0}, ${currency}, 'paid', 'new', ${payId}, ${JSON.stringify({ custom })}
        )
      `;
    }
    await db`
      INSERT INTO payments (provider, provider_payment_id, amount, currency, status, raw_json)
      VALUES ('paypal', ${payId}, ${amount || 0}, ${currency}, 'succeeded', ${JSON.stringify(resource)})
    `;
    return;
  }

  // Subscription path
  if (!productId && resource.billing_agreement_id) {
    const subId = resource.billing_agreement_id;
    const subs = await db`
      SELECT product_id, user_id, period FROM subscriptions
      WHERE provider_sub_id=${subId} ORDER BY id DESC LIMIT 1
    `;
    if (subs.length) {
      productId = subs[0].product_id;
      userId = subs[0].user_id;
      period = subs[0].period || "monthly";
    }
  }

  if (!productId && orderId) {
    try {
      const orders = await db`
        SELECT id, user_id, product_id, period FROM orders WHERE id=${orderId}
      `;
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
  await extendPro(db, productId, days, userId);
  const amountObj = resource.amount || {};
  const amount = Number(amountObj.total || amountObj.value || 0);
  const currency = String(amountObj.currency || amountObj.currency_code || "USD");
  let orderFk = null;
  if (orderId) {
    try {
      const found = await db`SELECT id FROM orders WHERE id=${orderId}`;
      if (found.length) orderFk = orderId;
    } catch (_) {}
  }
  await db`
    INSERT INTO payments (order_id, user_id, product_id, provider, provider_payment_id, amount, currency, status, raw_json)
    VALUES (
      ${orderFk}, ${userId}, ${productId}, 'paypal', ${payId},
      ${amount}, ${currency}, 'succeeded', ${JSON.stringify(resource)}
    )
  `;
  const subId = eventType.startsWith("BILLING") ? resource.id : resource.billing_agreement_id;
  if (subId && userId) {
    await db`
      INSERT INTO subscriptions
        (user_id, product_id, provider, provider_sub_id, period, status, current_period_end)
      VALUES (
        ${userId}, ${productId}, 'paypal', ${subId}, ${period}, 'active',
        NOW() + (${String(days)} || ' days')::interval
      )
    `;
  }
  if (orderFk) {
    try {
      await db`UPDATE orders SET status='paid', updated_at=NOW() WHERE id=${orderFk}`;
    } catch (_) {}
  }
}

async function verifyModem(env, rawBytes, signature) {
  const secret = env.MODEM_WEBHOOK_SECRET || "";
  if (!secret || !signature) return false;
  const expected = await hmacHex(secret, rawBytes, "SHA-512");
  return timingSafeEqualHex(expected, String(signature).toLowerCase());
}

async function verifyPaypal(env, headers, body) {
  const cid = env.PAYPAL_CLIENT_ID || "";
  const secret = env.PAYPAL_CLIENT_SECRET || "";
  const wid = env.PAYPAL_WEBHOOK_ID || "";
  if (!cid || !secret || !wid) return false;
  const mode = (env.PAYMENT_MODE || "test") === "live" ? "live" : "test";
  const tokenRes = await fetch(`${paypalBase(mode)}/v1/oauth2/token`, {
    method: "POST",
    headers: {
      Authorization: "Basic " + btoa(`${cid}:${secret}`),
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: "grant_type=client_credentials",
  });
  if (!tokenRes.ok) return false;
  const { access_token } = await tokenRes.json();
  const verifyRes = await fetch(`${paypalBase(mode)}/v1/notifications/verify-webhook-signature`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${access_token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      auth_algo: headers.get("paypal-auth-algo"),
      cert_url: headers.get("paypal-cert-url"),
      transmission_id: headers.get("paypal-transmission-id"),
      transmission_sig: headers.get("paypal-transmission-sig"),
      transmission_time: headers.get("paypal-transmission-time"),
      webhook_id: wid,
      webhook_event: body,
    }),
  });
  if (!verifyRes.ok) return false;
  const out = await verifyRes.json();
  return out.verification_status === "SUCCESS";
}

async function handleModemWebhook(env, req) {
  const raw = await req.arrayBuffer();
  const sig = req.headers.get("x-modem-signature") || "";
  if (!(await verifyModem(env, raw, sig))) {
    return new Response("Invalid signature", { status: 400 });
  }
  const text = new TextDecoder().decode(raw);
  let event;
  try {
    event = JSON.parse(text);
  } catch (_) {
    return new Response("Bad JSON", { status: 400 });
  }
  const payload = event.payload || event.data || {};
  const eid = `${payload.id || ""}:${event.event || ""}` || `modem:${await hmacHex("x", raw, "SHA-256")}`;
  const db = sql(env);
  const fresh = await claimEvent(db, eid.slice(0, 200), "modempay", String(event.event || ""), text);
  if (!fresh) return new Response("", { status: 200 });
  const ev = event.event || "";
  if (["charge.succeeded", "payment.succeeded", "paymentrequest.success", "payment_intent.succeeded"].includes(ev)) {
    await activateModem(db, payload);
  }
  await markProcessed(db, eid.slice(0, 200));
  return new Response("", { status: 200 });
}

async function handlePaypalWebhook(env, req) {
  const text = await req.text();
  let body;
  try {
    body = JSON.parse(text);
  } catch (_) {
    return new Response("Bad JSON", { status: 400 });
  }
  if (!(await verifyPaypal(env, req.headers, body))) {
    return new Response("Invalid signature", { status: 400 });
  }
  const eid = String(body.id || "");
  if (!eid) return new Response("Missing id", { status: 400 });
  const db = sql(env);
  const fresh = await claimEvent(db, eid, "paypal", String(body.event_type || ""), text);
  if (!fresh) return new Response("", { status: 200 });
  const et = body.event_type || "";
  const resource = body.resource || {};
  if (["BILLING.SUBSCRIPTION.ACTIVATED", "PAYMENT.SALE.COMPLETED"].includes(et)) {
    await activatePaypal(db, resource, et);
  } else if (["CHECKOUT.ORDER.APPROVED", "CHECKOUT.ORDER.COMPLETED", "PAYMENT.CAPTURE.COMPLETED"].includes(et)) {
    await activatePaypal(db, resource, et);
  } else if (["BILLING.SUBSCRIPTION.CANCELLED", "BILLING.SUBSCRIPTION.SUSPENDED", "BILLING.SUBSCRIPTION.EXPIRED"].includes(et)) {
    const subId = resource.id;
    if (subId) {
      const status = /CANCEL|EXPIRED/.test(et) ? "cancelled" : "suspended";
      await db`
        UPDATE subscriptions SET status=${status}, cancel_at_period_end=TRUE, updated_at=NOW()
        WHERE provider_sub_id=${subId}
      `;
      const rows = await db`
        SELECT product_id FROM subscriptions WHERE provider_sub_id=${subId} ORDER BY id DESC LIMIT 1
      `;
      if (rows[0]?.product_id) {
        await db`
          UPDATE devices_meta SET cancel_at_period_end=TRUE WHERE product_id=${rows[0].product_id}
        `;
      }
    }
  }
  await markProcessed(db, eid);
  return new Response("", { status: 200 });
}

async function proStatus(env, req, productId) {
  const db = sql(env);
  const grace = await graceDays(db);
  const rows = await db`
    SELECT plan, plan_expires_at, trial_ends_at, cancel_at_period_end, name
    FROM devices_meta WHERE product_id=${productId}
  `;
  if (!rows.length) {
    return json(env, req, { product_id: productId, plan: "free", you_are_pro: false });
  }
  const row = rows[0];
  const now = Date.now();
  const graceMs = grace * 86400000;
  let plan = String(row.plan || "free").toLowerCase();
  let exp = row.plan_expires_at ? new Date(row.plan_expires_at).getTime() : 0;
  let youArePro = false;
  if (plan === "pro" && exp && exp + graceMs > now) youArePro = true;
  else if (row.trial_ends_at) {
    const t = new Date(row.trial_ends_at).getTime();
    if (t + graceMs > now) {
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
    source: "worker",
  });
}

async function shopOrderStatus(env, req, orderId) {
  const db = sql(env);
  const rows = await db`
    SELECT id, status, fulfillment, amount, currency, quantity
    FROM shop_orders WHERE id=${orderId}
  `;
  if (!rows.length) {
    return json(env, req, { id: orderId, paid: false, status: "unknown" });
  }
  const r = rows[0];
  return json(env, req, {
    id: r.id,
    status: r.status,
    fulfillment: r.fulfillment,
    amount: Number(r.amount),
    currency: r.currency,
    quantity: Number(r.quantity),
    paid: r.status === "paid",
    source: "worker",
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
        return json(env, req, { ok: true, service: "ruju-payments", mode: env.PAYMENT_MODE || "test" });
      }
      if (url.pathname === "/webhooks/modempay" && req.method === "POST") {
        return await handleModemWebhook(env, req);
      }
      if (url.pathname === "/webhooks/paypal" && req.method === "POST") {
        return await handlePaypalWebhook(env, req);
      }
      if (url.pathname.startsWith("/pro/") && req.method === "GET") {
        const pid = decodeURIComponent(url.pathname.slice("/pro/".length));
        return await proStatus(env, req, pid);
      }
      if (url.pathname.startsWith("/shop/orders/") && req.method === "GET") {
        const oid = decodeURIComponent(url.pathname.slice("/shop/orders/".length));
        return await shopOrderStatus(env, req, oid);
      }
      return json(env, req, { error: "Not found" }, 404);
    } catch (err) {
      return json(env, req, { error: String(err && err.message || err) }, 500);
    }
  },
};
