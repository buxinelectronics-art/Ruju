"""Active payment mode (test|live) from DB, with env fallback. Public keys only for Pages."""
from __future__ import annotations

import os
from typing import Any


def _env_mode() -> str:
    m = (os.getenv("PAYMENT_MODE") or "test").strip().lower()
    return "live" if m == "live" else "test"


def payment_mode() -> str:
    """Prefer plan_settings.payment_mode; fall back to PAYMENT_MODE env."""
    try:
        import db
        if db.available():
            row = db.execute(
                "SELECT COALESCE(payment_mode, 'test') FROM plan_settings WHERE id=1",
                fetch="one",
            )
            if row:
                m = str(row[0] or "test").strip().lower()
                return "live" if m == "live" else "test"
    except Exception:
        pass
    return _env_mode()


def paypal_client_id(mode: str | None = None) -> str:
    """Public Client ID only. Ignores PAYPAL_PUBLIC_CLIENT_ID."""
    m = mode or payment_mode()
    if m == "live":
        return (os.getenv("PAYPAL_LIVE_CLIENT_ID") or "").strip()
    return (os.getenv("PAYPAL_SANDBOX_CLIENT_ID") or "").strip()


def paypal_secret(mode: str | None = None) -> str:
    m = mode or payment_mode()
    if m == "live":
        return (os.getenv("PAYPAL_LIVE_SECRET") or "").strip()
    return (os.getenv("PAYPAL_SANDBOX_SECRET") or "").strip()


def paypal_webhook_id(mode: str | None = None) -> str:
    m = mode or payment_mode()
    if m == "live":
        return (
            (os.getenv("PAYPAL_LIVE_WEBHOOK_ID") or "").strip()
            or (os.getenv("PAYPAL_WEBHOOK_ID") or "").strip()
        )
    return (os.getenv("PAYPAL_SANDBOX_WEBHOOK_ID") or "").strip()


def modem_secret(mode: str | None = None) -> str:
    m = mode or payment_mode()
    if m == "live":
        return (os.getenv("MODEM_LIVE_SECRET") or "").strip()
    return (os.getenv("MODEM_TEST_SECRET") or "").strip()


def modem_webhook_secret(mode: str | None = None) -> str:
    m = mode or payment_mode()
    if m == "live":
        return (os.getenv("MODEM_WEBHOOK_SECRET") or "").strip()
    return (os.getenv("MODEM_TEST_WEBHOOK_SECRET") or "").strip()


def modem_public_key(mode: str | None = None) -> tuple[str, str]:
    """
    Return (public_key, note). Prefer MODEM_TEST_PUBLIC_KEY / MODEM_LIVE_PUBLIC_KEY.
    Fallback MODEM_PUBLIC_KEY (pk_test_ / pk_live_). If only one key exists, still return it
    so Pages buttons work — checkout URL follows the key prefix.
    """
    m = mode or payment_mode()
    if m == "live":
        key = (os.getenv("MODEM_LIVE_PUBLIC_KEY") or "").strip()
        if key:
            return key, "MODEM_LIVE_PUBLIC_KEY"
        fallback = (os.getenv("MODEM_PUBLIC_KEY") or "").strip()
        if fallback.startswith("pk_live_"):
            return fallback, "MODEM_PUBLIC_KEY (pk_live_ — live)"
        if fallback.startswith("pk_test_"):
            # Prefer not to use test key in live; still allow so Admin is not blocked empty.
            return fallback, "MODEM_PUBLIC_KEY (pk_test_ used while mode is live — set MODEM_LIVE_PUBLIC_KEY)"
        if fallback:
            return fallback, "MODEM_PUBLIC_KEY (prefix unknown — used for live)"
        return "", "Missing MODEM_LIVE_PUBLIC_KEY (or MODEM_PUBLIC_KEY)"
    key = (os.getenv("MODEM_TEST_PUBLIC_KEY") or "").strip()
    if key:
        return key, "MODEM_TEST_PUBLIC_KEY"
    fallback = (os.getenv("MODEM_PUBLIC_KEY") or "").strip()
    if fallback.startswith("pk_test_"):
        return fallback, "MODEM_PUBLIC_KEY (pk_test_ — test)"
    if fallback.startswith("pk_live_"):
        # Only live public key is configured — still publish so Modem buttons appear.
        return fallback, "MODEM_PUBLIC_KEY (pk_live_ while mode is test — uses live checkout)"
    if fallback:
        return fallback, "MODEM_PUBLIC_KEY (prefix unknown — used for test)"
    return "", "Missing MODEM_TEST_PUBLIC_KEY (or MODEM_PUBLIC_KEY)"


def modem_checkout_base(mode: str | None = None) -> str:
    """Hosted checkout URL. Follows public key prefix when it disagrees with mode."""
    pk, _ = modem_public_key(mode)
    if pk.startswith("pk_live_"):
        return "https://checkout.modempay.com/api/pay"
    if pk.startswith("pk_test_"):
        return "https://test.checkout.modempay.com/api/pay"
    m = mode or payment_mode()
    if m == "live":
        return "https://checkout.modempay.com/api/pay"
    return "https://test.checkout.modempay.com/api/pay"


def worker_base() -> str:
    return (os.getenv("PAYMENTS_WORKER_URL") or "https://ruju.buxinelectronics.workers.dev").rstrip("/")


def live_readiness(plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """What is missing to switch to Live. Never returns secret values."""
    plan = plan or {}
    missing: list[str] = []
    if not (os.getenv("PAYPAL_LIVE_CLIENT_ID") or "").strip():
        missing.append("PAYPAL_LIVE_CLIENT_ID")
    if not (os.getenv("PAYPAL_LIVE_SECRET") or "").strip():
        missing.append("PAYPAL_LIVE_SECRET")
    if not (
        (os.getenv("PAYPAL_LIVE_WEBHOOK_ID") or "").strip()
        or (os.getenv("PAYPAL_WEBHOOK_ID") or "").strip()
    ):
        missing.append("PAYPAL_LIVE_WEBHOOK_ID (or PAYPAL_WEBHOOK_ID)")
    if not (os.getenv("MODEM_LIVE_SECRET") or "").strip():
        missing.append("MODEM_LIVE_SECRET")
    if not (os.getenv("MODEM_WEBHOOK_SECRET") or "").strip():
        missing.append("MODEM_WEBHOOK_SECRET")
    pk, note = modem_public_key("live")
    if not pk:
        missing.append(f"Modem live public key ({note})")
    if not (plan.get("paypal_live_plan_monthly_id") or "").strip():
        missing.append("PayPal live monthly plan ID (Admin → Create PayPal plans while Live)")
    if not (plan.get("paypal_live_plan_yearly_id") or "").strip():
        missing.append("PayPal live yearly plan ID (Admin → Create PayPal plans while Live)")
    return {"ok": not missing, "missing": missing}


def admin_key_status() -> dict[str, Any]:
    """Present/missing flags for Admin — no secret values."""
    mode = payment_mode()
    pk, pk_note = modem_public_key(mode)
    return {
        "mode": mode,
        "paypal_client_id_present": bool(paypal_client_id(mode)),
        "paypal_secret_present": bool(paypal_secret(mode)),
        "paypal_webhook_id_present": bool(paypal_webhook_id(mode)),
        "modem_secret_present": bool(modem_secret(mode)),
        "modem_webhook_secret_present": bool(modem_webhook_secret(mode)),
        "modem_public_key_present": bool(pk),
        "modem_public_key_source": pk_note if pk else pk_note,
        "worker_base": worker_base(),
        "live": live_readiness(),
        "test": {
            "paypal_client_id_present": bool(paypal_client_id("test")),
            "paypal_secret_present": bool(paypal_secret("test")),
            "paypal_webhook_id_present": bool(paypal_webhook_id("test")),
            "modem_secret_present": bool(modem_secret("test")),
            "modem_webhook_secret_present": bool(modem_webhook_secret("test")),
            "modem_public_key_present": bool(modem_public_key("test")[0]),
        },
    }
