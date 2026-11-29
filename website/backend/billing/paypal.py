"""PayPal Subscriptions API (USD). Docs: https://developer.paypal.com/api/subscriptions/v1/"""
from __future__ import annotations

import os
from typing import Any

import requests

import db


def _base(mode: str) -> str:
    return "https://api-m.paypal.com" if mode == "live" else "https://api-m.sandbox.paypal.com"


def _creds(mode: str) -> tuple[str, str]:
    if mode == "live":
        return (
            (os.getenv("PAYPAL_LIVE_CLIENT_ID") or "").strip(),
            (os.getenv("PAYPAL_LIVE_SECRET") or "").strip(),
        )
    return (
        (os.getenv("PAYPAL_SANDBOX_CLIENT_ID") or "").strip(),
        (os.getenv("PAYPAL_SANDBOX_SECRET") or "").strip(),
    )


def _webhook_id(mode: str) -> str:
    if mode == "live":
        return (os.getenv("PAYPAL_LIVE_WEBHOOK_ID") or "").strip()
    return (os.getenv("PAYPAL_SANDBOX_WEBHOOK_ID") or "").strip()


def status(mode: str) -> dict[str, Any]:
    cid, secret = _creds(mode)
    wid = _webhook_id(mode)
    plan = db.plan_row() if db.available() else {}
    plans_ok = bool(plan.get("paypal_plan_monthly_id") and plan.get("paypal_plan_yearly_id"))
    ok = bool(cid and secret and wid)
    msg = []
    if not (cid and secret):
        msg.append("Set PAYPAL_*_CLIENT_ID and SECRET")
    if not wid:
        msg.append("Set PAYPAL_*_WEBHOOK_ID")
    if ok and not plans_ok:
        msg.append("Create PayPal plans and save IDs in admin Payments")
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
    plan_id = (
        plan.get("paypal_plan_monthly_id")
        if period == "monthly"
        else plan.get("paypal_plan_yearly_id")
    )
    if not plan_id:
        raise RuntimeError("PayPal plan IDs not configured in admin")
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
