"""PayPal Subscriptions API (USD). Docs: https://developer.paypal.com/api/subscriptions/v1/"""
from __future__ import annotations

import os
from typing import Any

import requests

import db


def _base(mode: str) -> str:
    return "https://api-m.paypal.com" if mode == "live" else "https://api-m.sandbox.paypal.com"


def _creds(mode: str) -> tuple[str, str]:
    from billing import mode as paymode
    return paymode.paypal_client_id(mode), paymode.paypal_secret(mode)


def _webhook_id(mode: str) -> str:
    from billing import mode as paymode
    return paymode.paypal_webhook_id(mode)


def _plan_ids_for_mode(mode: str, plan: dict[str, Any]) -> tuple[str, str, str]:
    if mode == "live":
        return (
            plan.get("paypal_live_plan_monthly_id") or "",
            plan.get("paypal_live_plan_yearly_id") or "",
            plan.get("paypal_live_product_id") or "",
        )
    return (
        plan.get("paypal_sandbox_plan_monthly_id")
        or plan.get("paypal_plan_monthly_id")
        or "",
        plan.get("paypal_sandbox_plan_yearly_id")
        or plan.get("paypal_plan_yearly_id")
        or "",
        plan.get("paypal_sandbox_product_id")
        or plan.get("paypal_product_id")
        or "",
    )


def status(mode: str) -> dict[str, Any]:
    cid, secret = _creds(mode)
    wid = _webhook_id(mode)
    plan = db.plan_row() if db.available() else {}
    monthly, yearly, _ = _plan_ids_for_mode(mode, plan)
    plans_ok = bool(monthly and yearly)
    ok = bool(cid and secret and wid)
    msg = []
    if not (cid and secret):
        msg.append("Set PAYPAL_SANDBOX_* or PAYPAL_LIVE_* CLIENT_ID and SECRET")
    if not wid:
        msg.append("Set PAYPAL_SANDBOX_WEBHOOK_ID or PAYPAL_LIVE_WEBHOOK_ID")
    if ok and not plans_ok:
        msg.append("Create PayPal plans for this mode in Admin Billing")
    return {"configured": ok and plans_ok, "mode": mode, "message": "; ".join(msg)}


def access_token(mode: str) -> str:
    cid, secret = _creds(mode)
    if not cid or not secret:
        raise RuntimeError("PayPal is not configured")
    r = requests.post(
        f"{_base(mode)}/v1/oauth2/token",
        data={"grant_type": "client_credentials"},
        auth=(cid, secret),
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"PayPal auth failed {r.status_code}")
    return r.json()["access_token"]


def create_subscription_checkout(
    *,
    mode: str,
    period: str,
    order_id: str,
    product_id: str,
    return_url: str,
    cancel_url: str,
    custom_id: str,
) -> dict[str, Any]:
    plan = db.plan_row()
    monthly, yearly, _ = _plan_ids_for_mode(mode, plan)
    plan_id = monthly if period == "monthly" else yearly
    if not plan_id:
        raise RuntimeError("PayPal plan IDs not configured in admin for this mode")
    token = access_token(mode)
    body = {
        "plan_id": plan_id,
        "custom_id": custom_id[:127],
        "application_context": {
            "brand_name": "Ruju",
            "user_action": "SUBSCRIBE_NOW",
            "return_url": return_url,
            "cancel_url": cancel_url,
        },
    }
    r = requests.post(
        f"{_base(mode)}/v1/billing/subscriptions",
        json=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"PayPal subscribe error {r.status_code}: {r.text[:300]}")
    data = r.json()
    approve = ""
    for link in data.get("links") or []:
        if link.get("rel") == "approve":
            approve = link.get("href") or ""
            break
    if not approve:
        raise RuntimeError("PayPal did not return approve link")
    return {
        "checkout_url": approve,
        "provider_ref": data.get("id") or "",
        "raw": data,
    }


def verify_webhook(mode: str, headers: dict, body: dict) -> bool:
    wid = _webhook_id(mode)
    if not wid:
        return False
    token = access_token(mode)
    payload = {
        "auth_algo": headers.get("PAYPAL-AUTH-ALGO") or headers.get("Paypal-Auth-Algo") or "",
        "cert_url": headers.get("PAYPAL-CERT-URL") or headers.get("Paypal-Cert-Url") or "",
        "transmission_id": headers.get("PAYPAL-TRANSMISSION-ID") or headers.get("Paypal-Transmission-Id") or "",
        "transmission_sig": headers.get("PAYPAL-TRANSMISSION-SIG") or headers.get("Paypal-Transmission-Sig") or "",
        "transmission_time": headers.get("PAYPAL-TRANSMISSION-TIME") or headers.get("Paypal-Transmission-Time") or "",
        "webhook_id": wid,
        "webhook_event": body,
    }
    r = requests.post(
        f"{_base(mode)}/v1/notifications/verify-webhook-signature",
        json=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=30,
    )
    if not r.ok:
        return False
    return (r.json() or {}).get("verification_status") == "SUCCESS"


def cancel_subscription(mode: str, sub_id: str, reason: str = "User cancelled") -> None:
    token = access_token(mode)
    r = requests.post(
        f"{_base(mode)}/v1/billing/subscriptions/{sub_id}/cancel",
        json={"reason": reason[:128]},
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=30,
    )
    if r.status_code not in (204, 200):
        raise RuntimeError(f"PayPal cancel failed {r.status_code}: {r.text[:200]}")


def _auth_headers(mode: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token(mode)}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }


def ensure_catalog_product(mode: str, product_id: str = "") -> str:
    """Return a PayPal Catalog product id for Ruju Pro (create once if missing)."""
    if product_id:
        return product_id
    token_headers = _auth_headers(mode)
    body = {
        "name": "Ruju Pro",
        "description": "AI Ustaz, Hadith and Q&A on the Ruju Quran Player",
        "type": "SERVICE",
        "category": "SOFTWARE",
    }
    r = requests.post(
        f"{_base(mode)}/v1/catalogs/products",
        json=body,
        headers=token_headers,
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"PayPal product create failed {r.status_code}: {r.text[:300]}")
    return str((r.json() or {}).get("id") or "")


def create_billing_plan(
    *,
    mode: str,
    product_id: str,
    name: str,
    price_usd: float,
    interval_unit: str,
    interval_count: int = 1,
) -> str:
    """Create a FIXED billing plan. Existing subscribers keep their old plan IDs."""
    body = {
        "product_id": product_id,
        "name": name[:127],
        "description": name[:127],
        "status": "ACTIVE",
        "billing_cycles": [{
            "frequency": {"interval_unit": interval_unit, "interval_count": interval_count},
            "tenure_type": "REGULAR",
            "sequence": 1,
            "total_cycles": 0,
            "pricing_scheme": {
                "fixed_price": {"value": f"{float(price_usd):.2f}", "currency_code": "USD"},
            },
        }],
        "payment_preferences": {
            "auto_bill_outstanding": True,
            "setup_fee_failure_action": "CONTINUE",
            "payment_failure_threshold": 3,
        },
    }
    r = requests.post(
        f"{_base(mode)}/v1/billing/plans",
        json=body,
        headers=_auth_headers(mode),
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"PayPal plan create failed {r.status_code}: {r.text[:300]}")
    return str((r.json() or {}).get("id") or "")


def sync_plans_for_prices(*, mode: str, monthly_usd: float, yearly_usd: float, product_id: str = "") -> dict[str, str]:
    """
    Create NEW PayPal plans for the given prices and return their IDs.
    Existing subscribers stay on their previous plan until they cancel/resubscribe —
    PayPal does not silently change an active subscription's price.
    """
    pid = ensure_catalog_product(mode, product_id)
    monthly = create_billing_plan(
        mode=mode, product_id=pid, name=f"Ruju Pro Monthly ({mode})",
        price_usd=monthly_usd, interval_unit="MONTH", interval_count=1,
    )
    yearly = create_billing_plan(
        mode=mode, product_id=pid, name=f"Ruju Pro Yearly ({mode})",
        price_usd=yearly_usd, interval_unit="YEAR", interval_count=1,
    )
    out = {
        "paypal_product_id": pid,
        "paypal_plan_monthly_id": monthly,
        "paypal_plan_yearly_id": yearly,
        "mode": mode,
    }
    if mode == "live":
        out["paypal_live_product_id"] = pid
        out["paypal_live_plan_monthly_id"] = monthly
        out["paypal_live_plan_yearly_id"] = yearly
    else:
        out["paypal_sandbox_product_id"] = pid
        out["paypal_sandbox_plan_monthly_id"] = monthly
        out["paypal_sandbox_plan_yearly_id"] = yearly
    return out


def create_order_checkout(
    *,
    mode: str,
    amount_usd: float,
    order_id: str,
    return_url: str,
    cancel_url: str,
    description: str,
) -> dict[str, Any]:
    """One-time PayPal Orders v2 checkout (device shop)."""
    body = {
        "intent": "CAPTURE",
        "purchase_units": [{
            "reference_id": order_id[:127],
            "custom_id": f"ruju-shop:{order_id}"[:127],
            "description": description[:127],
            "amount": {"currency_code": "USD", "value": f"{float(amount_usd):.2f}"},
        }],
        "application_context": {
            "brand_name": "Ruju",
            "user_action": "PAY_NOW",
            "return_url": return_url,
            "cancel_url": cancel_url,
        },
    }
    r = requests.post(
        f"{_base(mode)}/v2/checkout/orders",
        json=body,
        headers=_auth_headers(mode),
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"PayPal order create failed {r.status_code}: {r.text[:300]}")
    data = r.json()
    approve = ""
    for link in data.get("links") or []:
        if link.get("rel") == "approve":
            approve = link.get("href") or ""
            break
    if not approve:
        raise RuntimeError("PayPal did not return approve link")
    return {"checkout_url": approve, "provider_ref": data.get("id") or "", "raw": data}


def capture_order(mode: str, paypal_order_id: str) -> dict[str, Any]:
    r = requests.post(
        f"{_base(mode)}/v2/checkout/orders/{paypal_order_id}/capture",
        headers=_auth_headers(mode),
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"PayPal capture failed {r.status_code}: {r.text[:300]}")
    return r.json()
