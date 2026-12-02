"""Publish public shop + subscription catalogs to GitHub Pages (no secrets)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import github_ops as gh
from billing import mode as paymode


def _dumps(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=True, indent=2).encode("utf-8")


def build_shop_product(plan: dict[str, Any]) -> dict[str, Any]:
    media = plan.get("shop_media")
    if not isinstance(media, list) or not media:
        media = [{
            "type": "image",
            "url": "./images/device-placeholder.svg",
            "alt": plan.get("shop_name") or "Ruju Quran Player",
        }]
    mode = plan.get("payment_mode") or paymode.payment_mode()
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
        "mode": mode,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def build_plans_catalog(plan: dict[str, Any]) -> dict[str, Any]:
    """Public values only — Client ID, Modem pk_*, plan IDs, prices, mode."""
    mode = plan.get("payment_mode") or paymode.payment_mode()
    if mode == "live":
        plan_monthly = plan.get("paypal_live_plan_monthly_id") or ""
        plan_yearly = plan.get("paypal_live_plan_yearly_id") or ""
    else:
        plan_monthly = (
            plan.get("paypal_sandbox_plan_monthly_id")
            or plan.get("paypal_plan_monthly_id")
            or ""
        )
        plan_yearly = (
            plan.get("paypal_sandbox_plan_yearly_id")
            or plan.get("paypal_plan_yearly_id")
            or ""
        )
    pk, _ = paymode.modem_public_key(mode)
    return {
        "version": int(plan.get("plans_catalog_version") or 1),
        "mode": mode,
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
        "paypal_client_id": paymode.paypal_client_id(mode),
        "paypal_plan_monthly_id": plan_monthly,
        "paypal_plan_yearly_id": plan_yearly,
        "modem_public_key": pk,
        "modem_checkout_base": paymode.modem_checkout_base(mode),
        "worker_base": paymode.worker_base(),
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
    # Preserve missing fields only within the SAME mode (never keep live Modem pk in Testing).
    try:
        existing = gh.get_file_bytes("website/docs/app/plans.json")
        if existing:
            old = json.loads(existing.decode("utf-8"))
            if (old.get("mode") or "") == (plans.get("mode") or ""):
                for key in (
                    "paypal_client_id",
                    "modem_public_key",
                    "paypal_plan_monthly_id",
                    "paypal_plan_yearly_id",
                    "modem_checkout_base",
                    "worker_base",
                ):
                    if not (plans.get(key) or "").strip() and (old.get(key) or "").strip():
                        plans[key] = old[key]
    except Exception:
        pass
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
        "mode": plans.get("mode"),
        "paypal_client_id_published": bool(plans.get("paypal_client_id")),
        "modem_public_key_published": bool(plans.get("modem_public_key")),
        "paypal_plans_published": bool(
            plans.get("paypal_plan_monthly_id") and plans.get("paypal_plan_yearly_id")
        ),
    }
