"""Extra admin APIs: users, payments, device claim QR, plan settings."""
from __future__ import annotations

import csv
import io
import json
import logging
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Blueprint, Response, g, jsonify, request

import billing
import db
from user_app import extend_pro

bp = Blueprint("admin_ext", __name__)
log = logging.getLogger("ruju.admin_ext")

# Last catalog publish result (in-memory; for Admin UI after background publish).
_publish_lock = threading.Lock()
_last_publish: dict = {
    "status": "idle",  # idle | running | ok | error
    "message": "",
    "at": None,
    "mode": "",
}


def _admin_ok():
    # Reuse header check done in app.before_request for /api/admin*
    return True


def _set_publish(status: str, message: str = "", mode: str = "") -> None:
    with _publish_lock:
        _last_publish["status"] = status
        _last_publish["message"] = (message or "")[:500]
        _last_publish["at"] = datetime.now(timezone.utc).isoformat()
        if mode:
            _last_publish["mode"] = mode


def _publish_catalogs_bg(reason: str = "admin") -> None:
    """Publish Pages catalogs in a daemon thread — never block Admin responses."""
    def _run():
        _set_publish("running", f"Publishing ({reason})…", "")
        try:
            import pages_catalog as pc
            plan = _attach_shop_media(db.plan_row())
            mode = plan.get("payment_mode") or "test"
            result = pc.publish_catalogs(plan)
            msg = result.get("message") or "Published to GitHub"
            detail = (
                f"{msg} · mode={mode} · "
                f"paypal_client={'yes' if result.get('paypal_client_id_published') else 'no'} · "
                f"modem_pk={'yes' if result.get('modem_public_key_published') else 'no'} · "
                f"plans={'yes' if result.get('paypal_plans_published') else 'no'}"
            )
            _set_publish("ok", detail, mode)
            log.info("catalog publish ok reason=%s mode=%s", reason, mode)
        except Exception as ex:
            err = str(ex)[:400]
            _set_publish("error", err, "")
            log.error("catalog publish failed reason=%s err=%s", reason, err)

    threading.Thread(target=_run, name="pages-catalog-publish", daemon=True).start()


@bp.get("/api/admin/users")
def users_list():
    q = str(request.args.get("q") or "").strip()
    if q:
        rows = db.execute(
            """SELECT id,email,name,country,city,address,email_verified,created_at
               FROM app_users WHERE deleted_at IS NULL AND
               (email ILIKE %s OR name ILIKE %s OR city ILIKE %s) ORDER BY id DESC LIMIT 100""",
            (f"%{q}%", f"%{q}%", f"%{q}%"), fetch="all",
        ) or []
    else:
        rows = db.execute(
            """SELECT id,email,name,country,city,address,email_verified,created_at
               FROM app_users WHERE deleted_at IS NULL ORDER BY id DESC LIMIT 100""",
            fetch="all",
        ) or []
    return jsonify(users=[{
        "id": r[0], "email": r[1], "name": r[2], "country": r[3], "city": r[4],
        "address": r[5], "email_verified": bool(r[6]),
        "created_at": r[7].isoformat() if r[7] else None,
    } for r in rows])


@bp.get("/api/admin/users/<int:uid>")
def user_detail(uid):
    row = db.execute(
        """SELECT id,email,name,country,city,address,email_verified,created_at,lat,lon,timezone
           FROM app_users WHERE id=%s AND deleted_at IS NULL""",
        (uid,), fetch="one",
    )
    if not row:
        return jsonify(error="Not found"), 404
    devices = db.execute(
        """SELECT product_id,name,plan,plan_expires_at,last_seen_at,claimed_at
           FROM devices_meta WHERE owner_user_id=%s""",
        (uid,), fetch="all",
    ) or []
    return jsonify(
        user={
            "id": row[0], "email": row[1], "name": row[2], "country": row[3],
            "city": row[4], "address": row[5], "email_verified": bool(row[6]),
            "created_at": row[7].isoformat() if row[7] else None,
            "lat": row[8], "lon": row[9], "timezone": row[10] or "",
        },
        devices=[{
            "id": d[0], "name": d[1], "plan": d[2],
            "plan_expires_at": d[3].isoformat() if d[3] else None,
            "last_seen_at": d[4].isoformat() if d[4] else None,
            "claimed_at": d[5].isoformat() if d[5] else None,
        } for d in devices],
    )


@bp.delete("/api/admin/users/<int:uid>")
def user_delete(uid):
    """Admin soft-delete: unlink devices, end sessions, mark user deleted."""
    row = db.execute(
        "SELECT email FROM app_users WHERE id=%s AND deleted_at IS NULL",
        (uid,), fetch="one",
    )
    if not row:
        return jsonify(error="Not found"), 404
    db.execute(
        "UPDATE devices_meta SET owner_user_id=NULL WHERE owner_user_id=%s",
        (uid,),
    )
    db.execute(
        "UPDATE subscriptions SET status='cancelled', cancel_at_period_end=TRUE, updated_at=NOW() WHERE user_id=%s AND status='active'",
        (uid,),
    )
    db.execute("DELETE FROM user_sessions WHERE user_id=%s", (uid,))
    db.execute(
        "UPDATE app_users SET deleted_at=NOW(), email=email||'.deleted.'||id::text WHERE id=%s",
        (uid,),
    )
    db.audit("admin", "delete_user", f"{uid}:{row[0]}")
    return jsonify(ok=True)


@bp.get("/api/admin/payments")
def payments_admin():
    plan = db.plan_row()
    pays = db.execute(
        """SELECT id,order_id,user_id,product_id,provider,amount,currency,status,created_at
           FROM payments ORDER BY id DESC LIMIT 200""",
        fetch="all",
    ) or []
    subs = db.execute(
        """SELECT id,user_id,product_id,provider,provider_sub_id,period,status,
                  current_period_end,cancel_at_period_end FROM subscriptions
           ORDER BY id DESC LIMIT 200""",
        fetch="all",
    ) or []
    totals = db.execute(
        """SELECT currency, status, SUM(amount) FROM payments GROUP BY currency, status""",
        fetch="all",
    ) or []
    return jsonify(
        providers=billing.provider_status(),
        plans=plan,
        payments=[{
            "id": p[0], "order_id": p[1], "user_id": p[2], "product_id": p[3],
            "provider": p[4], "amount": float(p[5]), "currency": p[6], "status": p[7],
            "created_at": p[8].isoformat() if p[8] else None,
        } for p in pays],
        subscriptions=[{
            "id": s[0], "user_id": s[1], "product_id": s[2], "provider": s[3],
            "provider_sub_id": s[4], "period": s[5], "status": s[6],
            "current_period_end": s[7].isoformat() if s[7] else None,
            "cancel_at_period_end": bool(s[8]),
        } for s in subs],
        totals=[{"currency": t[0], "status": t[1], "sum": float(t[2] or 0)} for t in totals],
    )


def _attach_shop_media(plan: dict) -> dict:
    media_row = db.execute(
        "SELECT shop_media_json, shop_box_contents_json FROM plan_settings WHERE id=1",
        fetch="one",
    )
    if media_row:
        if media_row[0]:
            try:
                plan["shop_media"] = json.loads(media_row[0])
            except Exception:
                pass
        if media_row[1]:
            try:
                plan["shop_box_contents"] = json.loads(media_row[1])
            except Exception:
                pass
    return plan


def _save_paypal_plan_ids(ids: dict, mode: str) -> None:
    if mode == "live":
        db.execute(
            """UPDATE plan_settings SET
               paypal_live_product_id=%s,
               paypal_live_plan_monthly_id=%s,
               paypal_live_plan_yearly_id=%s,
               paypal_product_id=%s,
               paypal_plan_monthly_id=%s,
               paypal_plan_yearly_id=%s,
               updated_at=NOW() WHERE id=1""",
            (
                ids.get("paypal_live_product_id") or ids.get("paypal_product_id"),
                ids.get("paypal_live_plan_monthly_id") or ids.get("paypal_plan_monthly_id"),
                ids.get("paypal_live_plan_yearly_id") or ids.get("paypal_plan_yearly_id"),
                ids.get("paypal_product_id"),
                ids.get("paypal_plan_monthly_id"),
                ids.get("paypal_plan_yearly_id"),
            ),
        )
    else:
        db.execute(
            """UPDATE plan_settings SET
               paypal_sandbox_product_id=%s,
               paypal_sandbox_plan_monthly_id=%s,
               paypal_sandbox_plan_yearly_id=%s,
               paypal_product_id=%s,
               paypal_plan_monthly_id=%s,
               paypal_plan_yearly_id=%s,
               updated_at=NOW() WHERE id=1""",
            (
                ids.get("paypal_sandbox_product_id") or ids.get("paypal_product_id"),
                ids.get("paypal_sandbox_plan_monthly_id") or ids.get("paypal_plan_monthly_id"),
                ids.get("paypal_sandbox_plan_yearly_id") or ids.get("paypal_plan_yearly_id"),
                ids.get("paypal_product_id"),
                ids.get("paypal_plan_monthly_id"),
                ids.get("paypal_plan_yearly_id"),
            ),
        )


@bp.post("/api/admin/payments/settings")
def payments_settings():
    d = request.get_json(silent=True) or {}
    old = db.plan_row()
    sync_paypal = bool(d.get("sync_paypal_plans"))
    shop_media = d.get("shop_media")
    shop_box = d.get("shop_box_contents")
    db.execute(
        """UPDATE plan_settings SET
           business_country=COALESCE(%s, business_country),
           trial_days=COALESCE(%s, trial_days),
           modem_monthly_gmd=COALESCE(%s, modem_monthly_gmd),
           modem_yearly_gmd=COALESCE(%s, modem_yearly_gmd),
           paypal_monthly_usd=COALESCE(%s, paypal_monthly_usd),
           paypal_yearly_usd=COALESCE(%s, paypal_yearly_usd),
           ai_daily_limit=COALESCE(%s, ai_daily_limit),
           paypal_plan_monthly_id=COALESCE(%s, paypal_plan_monthly_id),
           paypal_plan_yearly_id=COALESCE(%s, paypal_plan_yearly_id),
           pro_features_json=COALESCE(%s, pro_features_json),
           grace_days=COALESCE(%s, grace_days),
           modem_enabled=COALESCE(%s, modem_enabled),
           paypal_enabled=COALESCE(%s, paypal_enabled),
           shop_name=COALESCE(%s, shop_name),
           shop_description=COALESCE(%s, shop_description),
           shop_price_gmd=COALESCE(%s, shop_price_gmd),
           shop_price_usd=COALESCE(%s, shop_price_usd),
           shop_enabled=COALESCE(%s, shop_enabled),
           shop_media_json=COALESCE(%s, shop_media_json),
           shop_box_contents_json=COALESCE(%s, shop_box_contents_json),
           updated_at=NOW() WHERE id=1""",
        (
            d.get("business_country"),
            d.get("trial_days"),
            d.get("modem_monthly_gmd"),
            d.get("modem_yearly_gmd"),
            d.get("paypal_monthly_usd"),
            d.get("paypal_yearly_usd"),
            d.get("ai_daily_limit"),
            d.get("paypal_plan_monthly_id"),
            d.get("paypal_plan_yearly_id"),
            json.dumps(d["pro_features"]) if isinstance(d.get("pro_features"), list) else None,
            d.get("grace_days"),
            d.get("modem_enabled") if "modem_enabled" in d else None,
            d.get("paypal_enabled") if "paypal_enabled" in d else None,
            d.get("shop_name"),
            d.get("shop_description"),
            d.get("shop_price_gmd"),
            d.get("shop_price_usd"),
            d.get("shop_enabled") if "shop_enabled" in d else None,
            json.dumps(shop_media) if isinstance(shop_media, list) else None,
            json.dumps(shop_box) if isinstance(shop_box, list) else None,
        ),
    )
    note = ""
    price_changed = (
        d.get("paypal_monthly_usd") is not None
        and float(d.get("paypal_monthly_usd")) != float(old.get("paypal_monthly_usd") or 0)
    ) or (
        d.get("paypal_yearly_usd") is not None
        and float(d.get("paypal_yearly_usd")) != float(old.get("paypal_yearly_usd") or 0)
    )
    if sync_paypal or price_changed:
        try:
            from billing import paypal as pp
            plan = db.plan_row()
            mode = billing.payment_mode()
            product = (
                plan.get("paypal_live_product_id") if mode == "live"
                else plan.get("paypal_sandbox_product_id")
            ) or plan.get("paypal_product_id") or ""
            ids = pp.sync_plans_for_prices(
                mode=mode,
                monthly_usd=float(plan["paypal_monthly_usd"]),
                yearly_usd=float(plan["paypal_yearly_usd"]),
                product_id=product,
            )
            _save_paypal_plan_ids(ids, mode)
            note = (
                f"Created new PayPal {mode} plans for the new prices. "
                "Existing PayPal subscribers stay on their old plan amount until they cancel and subscribe again."
            )
        except Exception as ex:
            note = f"Prices saved, but PayPal plan sync failed: {ex}"
    db.audit("admin", "plan_settings", json.dumps({k: d.get(k) for k in d if k != "shop_description"})[:500])

    note = (note + " · " if note else "") + "Saved. Publishing catalogs to GitHub in the background…"
    _publish_catalogs_bg("payments_settings")
    return jsonify(
        ok=True, plans=db.plan_row(), note=note,
        github={"published": False, "status": "running", "message": "Publishing in background"},
        keys=billing.provider_status().get("keys"),
        publish=_last_publish_snapshot(),
    )


def _last_publish_snapshot() -> dict:
    with _publish_lock:
        return dict(_last_publish)


@bp.post("/api/admin/payments/mode")
def payments_set_mode():
    """Switch Testing / Live. Saves DB first (<2s); GitHub publish runs in background."""
    t0 = time.time()
    d = request.get_json(silent=True) or {}
    want = str(d.get("mode") or "").strip().lower()
    # print so Render always shows the hit even if logging config is quiet
    print(f"[payments_mode] request mode={want} ip={request.remote_addr}", flush=True)
    log.info("payments_mode request mode=%s ip=%s", want, request.remote_addr)
    if want not in ("test", "live"):
        log.info("payments_mode rejected invalid_mode=%s", want)
        return jsonify(error="mode must be test or live"), 400

    # Schema ensure is cached after first success — cheap on warm process.
    db.ensure_payment_schema()
    try:
        plan = db.plan_row()
    except db.DatabaseUnavailable as ex:
        log.error("payments_mode plan_row failed: %s", str(ex))
        return jsonify(error=str(ex)), 503

    if want == "live":
        from billing import mode as paymode
        ready = paymode.live_readiness(plan)
        if not ready["ok"]:
            log.info("payments_mode live blocked missing=%s", ",".join(ready["missing"])[:300])
            return jsonify(
                ok=False,
                error="Cannot switch to Live — missing: " + "; ".join(ready["missing"]),
                missing=ready["missing"],
            ), 400

    try:
        db.execute(
            "UPDATE plan_settings SET payment_mode=%s, updated_at=NOW() WHERE id=1",
            (want,),
            step="set_payment_mode",
        )
    except db.DatabaseUnavailable as ex:
        db.ensure_payment_schema()
        try:
            db.execute(
                "UPDATE plan_settings SET payment_mode=%s, updated_at=NOW() WHERE id=1",
                (want,),
                step="set_payment_mode_retry",
            )
        except db.DatabaseUnavailable as ex2:
            log.error("payments_mode update failed: %s", str(ex2))
            return jsonify(error=str(ex2)), 503

    db.audit("admin", "payment_mode", want)
    note = f"Saved — mode is now {'Live' if want == 'live' else 'Testing'}. Publishing to GitHub…"
    _publish_catalogs_bg(f"mode:{want}")
    elapsed_ms = int((time.time() - t0) * 1000)
    print(f"[payments_mode] saved mode={want} elapsed_ms={elapsed_ms}", flush=True)
    log.info("payments_mode saved mode=%s elapsed_ms=%s", want, elapsed_ms)
    # Avoid extra DB round-trips on the hot path — reuse plan we already loaded.
    plan["payment_mode"] = want
    return jsonify(
        ok=True,
        mode=want,
        plans=plan,
        note=note,
        github={"published": False, "status": "running", "message": "Publishing in background"},
        keys=billing.provider_status().get("keys"),
        publish=_last_publish_snapshot(),
        elapsed_ms=elapsed_ms,
    )


@bp.get("/api/admin/payments/publish-status")
def payments_publish_status():
    return jsonify(ok=True, publish=_last_publish_snapshot())


@bp.get("/api/admin/payments/setup-check")
def payments_setup_check():
    """Admin-only checklist: green/red present flags — never secret values."""
    from billing import mode as paymode
    import urllib.request

    schema = db.ensure_payment_schema()
    plan = db.plan_row()
    mode = plan.get("payment_mode") or paymode.payment_mode()
    keys = paymode.admin_key_status()
    worker = paymode.worker_base()
    worker_ok = False
    try:
        req = urllib.request.Request(worker.rstrip("/") + "/health", method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            worker_ok = 200 <= getattr(resp, "status", 200) < 300
    except Exception:
        worker_ok = False

    db_ok = False
    try:
        db.execute("SELECT 1", fetch="one", step="setup_check_ping")
        db_ok = True
    except Exception:
        db_ok = False

    if mode == "live":
        plan_m = bool(plan.get("paypal_live_plan_monthly_id"))
        plan_y = bool(plan.get("paypal_live_plan_yearly_id"))
    else:
        plan_m = bool(plan.get("paypal_sandbox_plan_monthly_id") or plan.get("paypal_plan_monthly_id"))
        plan_y = bool(plan.get("paypal_sandbox_plan_yearly_id") or plan.get("paypal_plan_yearly_id"))

    checks = {
        "mode": mode,
        "paypal_client_id": bool(keys.get("paypal_client_id_present")),
        "paypal_secret": bool(keys.get("paypal_secret_present")),
        "paypal_webhook_id": bool(keys.get("paypal_webhook_id_present")),
        "paypal_plan_monthly_id": plan_m,
        "paypal_plan_yearly_id": plan_y,
        "modem_public_key": bool(keys.get("modem_public_key_present")),
        "modem_public_key_source": keys.get("modem_public_key_source") or "",
        "modem_secret": bool(keys.get("modem_secret_present")),
        "modem_webhook_secret": bool(keys.get("modem_webhook_secret_present")),
        "worker_reachable": worker_ok,
        "worker_base": worker,
        "database_reachable": db_ok,
        "schema_ok": bool(schema.get("ok")),
        "schema_errors": schema.get("errors") or [],
        "last_github_publish": _last_publish_snapshot(),
        "pages_ready_for_buttons": bool(
            (keys.get("paypal_client_id_present") and plan_m and plan_y)
            or keys.get("modem_public_key_present")
        ),
    }
    return jsonify(ok=True, checks=checks, keys=keys, plans=plan)


@bp.post("/api/admin/payments/create-paypal-plans")
def payments_create_paypal_plans():
    """Create (or recreate) monthly/yearly PayPal plans for the active mode."""
    db.ensure_payment_schema()
    plan = db.plan_row()
    mode = billing.payment_mode()
    from billing import paypal as pp
    product = (
        plan.get("paypal_live_product_id") if mode == "live"
        else plan.get("paypal_sandbox_product_id")
    ) or plan.get("paypal_product_id") or ""
    d = request.get_json(silent=True) or {}
    force = bool(d.get("force"))
    if mode == "live":
        have_m = plan.get("paypal_live_plan_monthly_id")
        have_y = plan.get("paypal_live_plan_yearly_id")
    else:
        have_m = plan.get("paypal_sandbox_plan_monthly_id") or plan.get("paypal_plan_monthly_id")
        have_y = plan.get("paypal_sandbox_plan_yearly_id") or plan.get("paypal_plan_yearly_id")
    if have_m and have_y and not force:
        return jsonify(
            ok=True,
            reused=True,
            note=(
                f"PayPal {mode} plans already exist — reused. "
                "Check “force new plans” only when you changed the price and want new plan IDs. "
                "Existing subscribers keep their approved price."
            ),
            plans=plan,
        )
    try:
        ids = pp.sync_plans_for_prices(
            mode=mode,
            monthly_usd=float(plan["paypal_monthly_usd"]),
            yearly_usd=float(plan["paypal_yearly_usd"]),
            product_id=product,
        )
        _save_paypal_plan_ids(ids, mode)
    except Exception as ex:
        return jsonify(ok=False, error=str(ex)), 502
    note = (
        f"Created PayPal {mode} monthly and yearly plans. "
        "Existing subscribers stay on their old plan until they cancel and subscribe again. "
        "Publishing catalogs in the background…"
    )
    _publish_catalogs_bg(f"create_paypal_plans:{mode}")
    return jsonify(
        ok=True, reused=False, plans=db.plan_row(), note=note,
        github={"status": "running"}, publish=_last_publish_snapshot(),
    )


@bp.post("/api/admin/catalog/publish")
def catalog_publish():
    """Publish shop/product.json + app/plans.json to GitHub Pages (waits — explicit button)."""
    try:
        import pages_catalog as pc
        db.ensure_payment_schema()
        plan = _attach_shop_media(db.plan_row())
        result = pc.publish_catalogs(plan)
        msg = result.get("message") or "Published to GitHub"
        _set_publish("ok", msg, plan.get("payment_mode") or "")
        return jsonify(ok=True, message=msg, **result, publish=_last_publish_snapshot())
    except Exception as ex:
        _set_publish("error", str(ex)[:400], "")
        return jsonify(ok=False, error=str(ex), publish=_last_publish_snapshot()), 502


@bp.get("/api/admin/shop/orders")
def shop_orders_list():
    rows = db.execute(
        """SELECT id,customer_name,customer_phone,customer_address,quantity,provider,
                  amount,currency,status,fulfillment,created_at
           FROM shop_orders ORDER BY created_at DESC LIMIT 200""",
        fetch="all",
    ) or []
    return jsonify(orders=[{
        "id": r[0], "customer_name": r[1], "customer_phone": r[2], "customer_address": r[3],
        "quantity": int(r[4]), "provider": r[5], "amount": float(r[6]), "currency": r[7],
        "status": r[8], "fulfillment": r[9],
        "created_at": r[10].isoformat() if r[10] else None,
        "paid": r[8] == "paid",
    } for r in rows])


@bp.patch("/api/admin/shop/orders/<oid>")
def shop_order_patch(oid):
    d = request.get_json(silent=True) or {}
    fulfillment = str(d.get("fulfillment") or "").strip().lower()
    if fulfillment not in ("new", "packed", "shipped", "delivered"):
        return jsonify(error="fulfillment must be new, packed, shipped or delivered"), 400
    exists = db.execute("SELECT 1 FROM shop_orders WHERE id=%s", (oid,), fetch="one")
    if not exists:
        return jsonify(error="Not found"), 404
    db.execute(
        "UPDATE shop_orders SET fulfillment=%s, updated_at=NOW() WHERE id=%s",
        (fulfillment, oid),
    )
    db.audit("admin", "shop_fulfillment", f"{oid}:{fulfillment}")
    return jsonify(ok=True)


@bp.get("/api/admin/subscribers")
def subscribers_list():
    rows = db.execute(
        """SELECT d.product_id, d.name, d.plan, d.plan_expires_at, d.cancel_at_period_end,
                  u.email, u.name,
                  (SELECT provider FROM subscriptions s WHERE s.product_id=d.product_id
                   ORDER BY s.id DESC LIMIT 1) AS provider
           FROM devices_meta d
           LEFT JOIN app_users u ON u.id=d.owner_user_id
           WHERE d.owner_user_id IS NOT NULL
           ORDER BY d.plan_expires_at DESC NULLS LAST
           LIMIT 300""",
        fetch="all",
    ) or []
    out = []
    for r in rows:
        from user_app import _effective_plan
        plan, exp = _effective_plan({"plan": r[2], "plan_expires_at": r[3], "trial_ends_at": None})
        out.append({
            "product_id": r[0], "device_name": r[1], "plan": plan,
            "plan_expires_at": exp.isoformat() if exp else None,
            "cancel_at_period_end": bool(r[4]),
            "user_email": r[5], "user_name": r[6],
            "method": r[7] or "—",
            "status": "pro" if plan == "pro" else "ended",
        })
    return jsonify(subscribers=out)


@bp.get("/api/admin/payments/export.csv")
def payments_csv():
    rows = db.execute(
        """SELECT id,order_id,user_id,product_id,provider,amount,currency,status,created_at
           FROM payments ORDER BY id""",
        fetch="all",
    ) or []
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "order_id", "user_id", "product_id", "provider", "amount", "currency", "status", "created_at"])
    for r in rows:
        w.writerow(list(r))
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=ruju-payments.csv"})


@bp.get("/api/admin/devices/<pid>/owner")
def device_owner(pid):
    row = db.execute(
        """SELECT d.product_id,d.name,d.owner_user_id,d.claimed_at,d.plan,d.plan_expires_at,
                  d.trial_used,d.trial_ends_at,d.cancel_at_period_end,d.last_seen_at,d.claim_code_hint,
                  u.email,u.name,u.country,u.city,u.address
           FROM devices_meta d LEFT JOIN app_users u ON u.id=d.owner_user_id
           WHERE d.product_id=%s""",
        (pid,), fetch="one",
    )
    if not row:
        return jsonify(error="Unknown device"), 404
    pays = db.execute(
        "SELECT id,provider,amount,currency,status,created_at FROM payments WHERE product_id=%s ORDER BY id DESC LIMIT 50",
        (pid,), fetch="all",
    ) or []
    return jsonify(device={
        "id": row[0], "name": row[1], "owner_user_id": row[2],
        "claimed_at": row[3].isoformat() if row[3] else None,
        "plan": row[4], "plan_expires_at": row[5].isoformat() if row[5] else None,
        "trial_used": bool(row[6]), "trial_ends_at": row[7].isoformat() if row[7] else None,
        "cancel_at_period_end": bool(row[8]),
        "last_seen_at": row[9].isoformat() if row[9] else None,
        "claim_code_hint": row[10],
        "owner_email": row[11], "owner_name": row[12], "owner_country": row[13],
        "owner_city": row[14], "owner_address": row[15],
    }, payments=[{
        "id": p[0], "provider": p[1], "amount": float(p[2]), "currency": p[3], "status": p[4],
        "created_at": p[5].isoformat() if p[5] else None,
    } for p in pays])


@bp.post("/api/admin/devices/<pid>/claim-code")
def regen_claim(pid):
    code = db.new_claim_code()
    exists = db.execute("SELECT 1 FROM devices_meta WHERE product_id=%s", (pid,), fetch="one")
    if not exists:
        return jsonify(error="Unknown device"), 404
    db.execute(
        "UPDATE devices_meta SET claim_code_hash=%s, claim_code_hint=%s WHERE product_id=%s",
        (db.hashlib_sha(code), code[:4] + "…", pid),
    )
    # Refresh short-lived on-device QR code as well.
    db.execute(
        """INSERT INTO device_temp_claims (product_id, code_hash, code_plain, expires_at)
           VALUES (%s,%s,%s,NOW()+INTERVAL '10 minutes')
           ON CONFLICT (product_id) DO UPDATE
           SET code_hash=EXCLUDED.code_hash, code_plain=EXCLUDED.code_plain,
               expires_at=EXCLUDED.expires_at""",
        (pid, db.hashlib_sha(code), code),
    )
    url = db.claim_qr_url(code)
    db.audit("admin", "regen_claim", pid)
    return jsonify(ok=True, claim_code=code, claim_url=url, qr_text=url)


@bp.post("/api/admin/devices/<pid>/unlink")
def admin_unlink(pid):
    code = db.new_claim_code()
    db.execute(
        """UPDATE devices_meta SET owner_user_id=NULL,
           claim_code_hash=%s, claim_code_hint=%s WHERE product_id=%s""",
        (db.hashlib_sha(code), code[:4] + "…", pid),
    )
    db.execute(
        """INSERT INTO device_temp_claims (product_id, code_hash, code_plain, expires_at)
           VALUES (%s,%s,%s,NOW()+INTERVAL '10 minutes')
           ON CONFLICT (product_id) DO UPDATE
           SET code_hash=EXCLUDED.code_hash, code_plain=EXCLUDED.code_plain,
               expires_at=EXCLUDED.expires_at""",
        (pid, db.hashlib_sha(code), code),
    )
    db.audit("admin", "unlink", f"{pid}:{code[:4]}")
    return jsonify(ok=True, claim_code=code, claim_url=db.claim_qr_url(code), qr_text=db.claim_qr_url(code))


@bp.post("/api/admin/devices/<pid>/grant-pro")
def grant_pro(pid):
    days = int((request.get_json(silent=True) or {}).get("days") or 30)
    days = max(1, min(days, 3660))
    exp = extend_pro(pid, days, None)
    db.audit("admin", "grant_pro", f"{pid}:{days}")
    return jsonify(ok=True, plan_expires_at=exp.isoformat())


@bp.post("/api/admin/devices/<pid>/revoke-pro")
def revoke_pro(pid):
    db.execute(
        "UPDATE devices_meta SET plan='free', plan_expires_at=NOW(), trial_ends_at=NULL WHERE product_id=%s",
        (pid,),
    )
    db.audit("admin", "revoke_pro", pid)
    return jsonify(ok=True)


def _companion_defaults_row() -> dict:
    import companion as companion_mod
    row = db.execute("SELECT defaults_json FROM companion_defaults WHERE id=1", fetch="one")
    if not row or not row[0]:
        return {
            "salawat_on": True,
            "salawat_every_min": 5,
            "salawat_quiet_start": 0,
            "salawat_quiet_end": 0,
            "daily_hadith_count": 1,
            "ui_available": list(companion_mod.UI_MENU_OPTIONAL_ORDER),
        }
    try:
        obj = json.loads(row[0] or "{}")
        if not isinstance(obj, dict):
            return {}
        if "ui_available" not in obj:
            obj["ui_available"] = list(companion_mod.UI_MENU_OPTIONAL_ORDER)
        else:
            obj["ui_available"] = companion_mod._normalize_ui_available(obj.get("ui_available"))
        return obj
    except Exception:
        return {}


@bp.get("/api/admin/companion-defaults")
def companion_defaults_get():
    import companion as companion_mod
    defaults = _companion_defaults_row()
    return jsonify(
        defaults=defaults,
        ui_optional=list(companion_mod.UI_MENU_OPTIONAL_ORDER),
        ui_permanent=list(companion_mod.UI_MENU_PERMANENT),
    )


@bp.patch("/api/admin/companion-defaults")
def companion_defaults_patch():
    if not db.available():
        return jsonify(error="Database not configured"), 503
    import companion as companion_mod
    d = request.get_json(silent=True) or {}
    cur = _companion_defaults_row()
    allowed = (
        "salawat_on", "salawat_every_min", "salawat_quiet_start",
        "salawat_quiet_end", "daily_hadith_count", "ui_available",
    )
    for k in allowed:
        if k in d:
            cur[k] = d[k]
    if "salawat_every_min" in cur:
        cur["salawat_every_min"] = max(1, min(180, int(cur["salawat_every_min"] or 5)))
    for hk in ("salawat_quiet_start", "salawat_quiet_end", "daily_hadith_count"):
        if hk in cur:
            cur[hk] = int(cur[hk])
    if "daily_hadith_count" in cur:
        cur["daily_hadith_count"] = max(0, min(5, int(cur["daily_hadith_count"] or 0)))
    if "salawat_on" in cur:
        cur["salawat_on"] = bool(cur["salawat_on"])
    if "ui_available" in d:
        cur["ui_available"] = companion_mod._normalize_ui_available(d.get("ui_available"))
    elif "ui_available" not in cur:
        cur["ui_available"] = list(companion_mod.UI_MENU_OPTIONAL_ORDER)
    raw = json.dumps(cur, separators=(",", ":"), ensure_ascii=True)
    db.execute(
        """INSERT INTO companion_defaults (id, defaults_json) VALUES (1, %s)
           ON CONFLICT (id) DO UPDATE SET defaults_json=EXCLUDED.defaults_json""",
        (raw,),
    )
    db.audit("admin", "companion_defaults", raw[:400])
    return jsonify(ok=True, defaults=cur)


@bp.get("/api/admin/audit")
def audit_list():
    rows = db.execute(
        "SELECT id,actor,action,detail,created_at FROM audit_log ORDER BY id DESC LIMIT 200",
        fetch="all",
    ) or []
    return jsonify(events=[{
        "id": r[0], "actor": r[1], "action": r[2], "detail": r[3],
        "created_at": r[4].isoformat() if r[4] else None,
    } for r in rows])


@bp.post("/api/admin/payments/retry/<order_id>")
def payments_retry(order_id):
    """Re-check a pending order against provider (admin). Does not trust client success pages."""
    order = db.execute(
        "SELECT id,provider,provider_ref,status,product_id,user_id,period,amount,currency FROM orders WHERE id=%s",
        (order_id,), fetch="one",
    )
    if not order:
        return jsonify(error="Order not found"), 404
    if order[3] == "paid":
        return jsonify(ok=True, status="paid", message="Already paid")
    return jsonify(
        ok=True,
        status=order[3],
        message="Use provider dashboard or wait for webhook. Activation only via verified webhook.",
        provider=order[1],
        provider_ref=order[2],
    )
