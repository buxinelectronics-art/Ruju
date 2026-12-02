"""Modem Pay hosted checkout (GMD). Docs: https://docs.modempay.com/"""
from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any

import requests

API = "https://api.modempay.com"


def _secret(mode: str) -> str:
    from billing import mode as paymode
    return paymode.modem_secret(mode)


def _webhook_secret(mode: str) -> str:
    from billing import mode as paymode
    return paymode.modem_webhook_secret(mode)


def status(mode: str) -> dict[str, Any]:
    from billing import mode as paymode
    pk, _ = paymode.modem_public_key(mode)
    ok = bool(_secret(mode) and _webhook_secret(mode) and pk)
    msg = []
    if not _secret(mode):
        msg.append("Set MODEM_TEST_SECRET or MODEM_LIVE_SECRET")
    if not _webhook_secret(mode):
        msg.append("Set MODEM_TEST_WEBHOOK_SECRET or MODEM_WEBHOOK_SECRET")
    if not pk:
        msg.append("Set MODEM_TEST_PUBLIC_KEY / MODEM_LIVE_PUBLIC_KEY (or MODEM_PUBLIC_KEY)")
    return {
        "configured": ok,
        "mode": mode,
        "message": "; ".join(msg),
    }


def create_intent(
    *,
    mode: str,
    amount: float,
    currency: str,
    order_id: str,
    metadata: dict,
    customer_email: str,
    customer_name: str,
    return_url: str,
    cancel_url: str,
    title: str,
) -> dict[str, Any]:
    key = _secret(mode)
    if not key:
        raise RuntimeError("Modem Pay is not configured")
    # Docs: amount is GMD (integer dalasi, minimum 10). Hosted payment_link checkout.
    body = {
        "data": {
            "amount": int(round(float(amount))),
            "currency": (currency or "GMD").upper(),
            "title": title[:120],
            "description": f"Ruju Pro order {order_id}",
            "customer_email": customer_email[:120],
            "customer_name": customer_name[:120],
            "metadata": metadata,
            "return_url": return_url,
            "cancel_url": cancel_url,
        }
    }
    r = requests.post(
        f"{API}/v1/payments",
        json=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Modem Pay error {r.status_code}: {r.text[:300]}")
    data = r.json().get("data") or r.json()
    link = data.get("payment_link")
    if not link:
        raise RuntimeError("Modem Pay did not return payment_link")
    return {
        "checkout_url": link,
        "provider_ref": data.get("intent_secret") or data.get("payment_intent_id") or "",
        "raw": data,
    }


def verify_signature(mode: str, raw: bytes, signature: str) -> bool:
    secret = _webhook_secret(mode)
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)
