"""Payment providers: Modem Pay (GMD prepaid) and PayPal Subscriptions (USD)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any

import requests

from billing import modempay as modem
from billing import paypal as pp


def payment_mode() -> str:
    m = (os.getenv("PAYMENT_MODE") or "test").strip().lower()
    return "live" if m == "live" else "test"


def provider_status() -> dict[str, Any]:
    mode = payment_mode()
    return {
        "mode": mode,
        "modempay": modem.status(mode),
        "paypal": pp.status(mode),
        "public_url": (os.getenv("PUBLIC_URL") or "").rstrip("/"),
    }


def create_checkout(
    *,
    provider: str,
    order_id: str,
    amount: float,
    currency: str,
    period: str,
    user_email: str,
    user_name: str,
    product_id: str,
    return_url: str,
    cancel_url: str,
) -> dict[str, Any]:
    mode = payment_mode()
    meta = {
        "app": "ruju",
        "order_id": order_id,
        "product_id": product_id,
        "period": period,
    }
    if provider == "modempay":
        return modem.create_intent(
            mode=mode,
            amount=amount,
            currency=currency,
            order_id=order_id,
            metadata=meta,
            customer_email=user_email,
            customer_name=user_name,
            return_url=return_url,
            cancel_url=cancel_url,
            title=f"Ruju Pro ({period})",
        )
    if provider == "paypal":
        return pp.create_subscription_checkout(
            mode=mode,
            period=period,
            order_id=order_id,
            product_id=product_id,
            return_url=return_url,
            cancel_url=cancel_url,
            custom_id=f"ruju:{order_id}",
        )
    raise ValueError("Unknown payment provider")


def create_shop_checkout(
    *,
    provider: str,
    order_id: str,
    amount: float,
    currency: str,
    customer_email: str,
    customer_name: str,
    quantity: int,
    return_url: str,
    cancel_url: str,
) -> dict[str, Any]:
    """One-time device purchase (not a subscription)."""
    mode = payment_mode()
    meta = {
        "app": "ruju-shop",
        "order_id": order_id,
        "quantity": str(int(quantity)),
    }
    if provider == "modempay":
        return modem.create_intent(
            mode=mode,
            amount=amount,
            currency=currency or "GMD",
            order_id=order_id,
            metadata=meta,
            customer_email=customer_email or "shop@ruju.app",
            customer_name=customer_name or "Shop customer",
            return_url=return_url,
            cancel_url=cancel_url,
            title=f"Ruju device x{int(quantity)}",
        )
    if provider == "paypal":
        return pp.create_order_checkout(
            mode=mode,
            amount_usd=amount,
            order_id=order_id,
            return_url=return_url,
            cancel_url=cancel_url,
            description=f"Ruju Quran Player x{int(quantity)}",
        )
    raise ValueError("Unknown payment provider")


def verify_modem_signature(raw: bytes, signature: str) -> bool:
    return modem.verify_signature(payment_mode(), raw, signature)


def verify_paypal_webhook(headers: dict, body: dict) -> bool:
    return pp.verify_webhook(payment_mode(), headers, body)
