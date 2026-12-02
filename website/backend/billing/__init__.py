"""Payment providers: Modem Pay (GMD prepaid) and PayPal Subscriptions (USD)."""
from __future__ import annotations

from typing import Any

from billing import modempay as modem
from billing import mode as paymode
from billing import paypal as pp


def payment_mode() -> str:
    return paymode.payment_mode()


def provider_status() -> dict[str, Any]:
    mode = payment_mode()
    pk, pk_note = paymode.modem_public_key(mode)
    return {
        "mode": mode,
        "modempay": {
            **modem.status(mode),
            "public_key_present": bool(pk),
            "public_key_note": pk_note,
        },
        "paypal": {
            **pp.status(mode),
            "client_id_present": bool(paymode.paypal_client_id(mode)),
        },
        "public_url": (__import__("os").getenv("PUBLIC_URL") or "").rstrip("/"),
        "worker_base": paymode.worker_base(),
        "keys": paymode.admin_key_status(),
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
        "mode": mode,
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
        "mode": mode,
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
    """Try active mode first, then the other (backup)."""
    mode = payment_mode()
    if modem.verify_signature(mode, raw, signature):
        return True
    other = "live" if mode == "test" else "test"
    return modem.verify_signature(other, raw, signature)


def verify_modem_signature_detect(raw: bytes, signature: str) -> str | None:
    """Return 'test'|'live' if signature matches, else None."""
    if modem.verify_signature("test", raw, signature):
        return "test"
    if modem.verify_signature("live", raw, signature):
        return "live"
    return None


def verify_paypal_webhook(headers: dict, body: dict) -> bool:
    mode = payment_mode()
    if pp.verify_webhook(mode, headers, body):
        return True
    other = "live" if mode == "test" else "test"
    return pp.verify_webhook(other, headers, body)


def verify_paypal_webhook_detect(headers: dict, body: dict) -> str | None:
    if pp.verify_webhook("test", headers, body):
        return "test"
    if pp.verify_webhook("live", headers, body):
        return "live"
    return None
