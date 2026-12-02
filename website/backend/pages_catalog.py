"""Publish public shop + subscription catalogs to GitHub Pages (no secrets)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

import github_ops as gh


def _dumps(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=True, indent=2).encode("utf-8")


def _paypal_public_client_id(plan: dict[str, Any]) -> str:
    """Client ID is public; never publish the secret."""
    explicit = (os.getenv("PAYPAL_PUBLIC_CLIENT_ID") or "").strip()
    if explicit:
        return explicit
    mode = (os.getenv("PAYMENT_MODE") or "test").lower()
    if mode == "live":
        return (os.getenv("PAYPAL_LIVE_CLIENT_ID") or plan.get("paypal_public_client_id") or "").strip()
    return (
        (os.getenv("PAYPAL_SANDBOX_CLIENT_ID") or "").strip()
        or (plan.get("paypal_public_client_id") or "").strip()
    )


def build_shop_product(plan: dict[str, Any]) -> dict[str, Any]:
    media = plan.get("shop_media")
    if not isinstance(media, list) or not media:
        media = [{
            "type": "image",
            "url": "./images/device-placeholder.svg",
            "alt": plan.get("shop_name") or "Ruju Quran Player",
        }]
    return {
        "version": int(plan.get("shop_catalog_version") or 1),
        "name": plan.get("shop_name") or "Ruju Quran Player",
        "description": plan.get("shop_description") or "",
        "price_gmd": float(plan.get("shop_price_gmd") or 0),
        "price_usd": float(plan.get("shop_price_usd") or 0),
        "currency_gmd": "GMD",
        "currency_usd": "USD",
        "box_contents": plan.get("shop_box_contents")
            or ["Quran Player device", "USB cable", "Quick start guide"],
        "media": media,
        "enabled": bool(plan.get("shop_enabled", True)),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def build_plans_catalog(plan: dict[str, Any]) -> dict[str, Any]:
    # Public Client ID / public Modem key only — never secret keys.
    return {
        "version": int(plan.get("plans_catalog_version") or 1),
        "title": "Go Pro",
        "subtitle": "Unlock AI on your player",
        "benefits": [
            "Ustaz AI answers on your device",
            "Hadith on your device",
            "Q&A on your device",
        ],
        "modem_enabled": bool(plan.get("modem_enabled", True)),
        "paypal_enabled": bool(plan.get("paypal_enabled", True)),
        "modem_monthly_gmd": float(plan.get("modem_monthly_gmd") or 0),
        "modem_yearly_gmd": float(plan.get("modem_yearly_gmd") or 0),
        "paypal_monthly_usd": float(plan.get("paypal_monthly_usd") or 0),
        "paypal_yearly_usd": float(plan.get("paypal_yearly_usd") or 0),
        "paypal_client_id": _paypal_public_client_id(plan),
        "paypal_plan_monthly_id": plan.get("paypal_plan_monthly_id") or "",
        "paypal_plan_yearly_id": plan.get("paypal_plan_yearly_id") or "",
        "modem_public_key": (
            (os.getenv("MODEM_PUBLIC_KEY") or "").strip()
            or (plan.get("modem_public_key") or "")
        ),
        "modem_checkout_base": (
            "https://checkout.modempay.com/api/pay"
            if (os.getenv("PAYMENT_MODE") or "test").lower() == "live"
            else "https://test.checkout.modempay.com/api/pay"
        ),
        "worker_base": (os.getenv("PAYMENTS_WORKER_URL") or plan.get("worker_base") or "").rstrip("/"),
        "grace_days": int(plan.get("grace_days") or 3),
        "modem_renewal_mode": "manual_period",
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def publish_catalogs(plan: dict[str, Any]) -> dict[str, str]:
    """Write product.json + plans.json to GitHub Pages. Returns path → commit note."""
    if not gh.configured():
        raise RuntimeError("Set GITHUB_TOKEN, GITHUB_REPO and GITHUB_BRANCH on Render")
    shop = build_shop_product(plan)
    plans = build_plans_catalog(plan)
    files = {
        "website/docs/shop/product.json": _dumps(shop),
        "website/docs/app/plans.json": _dumps(plans),
    }
    sha = gh.atomic_update(files, "Publish shop + subscription catalogs to Pages")
    return {
        "sha": sha,
        "shop": "website/docs/shop/product.json",
        "plans": "website/docs/app/plans.json",
        "message": "Published to GitHub",
    }
