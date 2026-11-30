"""Islamic Daily Companion — compact per-device settings (~2 KB) + prayer pack."""
from __future__ import annotations

import json
import time
from typing import Any

import db
import prayer_times

# Keep payload small for ESP32 (doc buffer ~4 KB; target ~2 KB).
MAX_COMPANION_BYTES = 2000

DEFAULT_COMPANION: dict[str, Any] = {
    "v": 1,
    "prayers": {
        "fajr": {"on": 1, "adj": 0, "manual": None, "voice": "fajr"},
        "dhuhr": {"on": 1, "adj": 0, "manual": None, "voice": "adhan"},
        "asr": {"on": 1, "adj": 0, "manual": None, "voice": "adhan"},
        "maghrib": {"on": 1, "adj": 0, "manual": None, "voice": "adhan"},
        "isha": {"on": 1, "adj": 0, "manual": None, "voice": "adhan"},
    },
    "adhan_vol": 80,
    "salawat": {
        "on": 1, "every": 10, "voice": "default", "vol": 70,
        "quiet": [22, 6], "days": [1, 1, 1, 1, 1, 1, 1],
    },
    "azkar": {"morning": 1, "afternoon": 1, "night": 1, "after_prayer": 0, "waking": 0, "speak": 1},
    "hadith_daily": {"count": 1, "times": []},
    "silent_until": 0,
    "start_screen": "home",
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_raw(pid: str) -> dict[str, Any]:
    if not db.available():
        return dict(DEFAULT_COMPANION)
    row = db.execute(
        "SELECT companion_json, companion_version FROM devices_meta WHERE product_id=%s",
        (pid,), fetch="one",
    )
    raw: dict[str, Any] = {}
    if row and row[0]:
        try:
            raw = json.loads(row[0] or "{}")
        except Exception:
            raw = {}
    defaults = dict(DEFAULT_COMPANION)
    try:
        drow = db.execute("SELECT defaults_json FROM companion_defaults WHERE id=1", fetch="one")
        if drow and drow[0]:
            defaults = _merge(defaults, json.loads(drow[0] or "{}"))
    except Exception:
        pass
    return _merge(defaults, raw)


def version_of(pid: str) -> int:
    if not db.available():
        return 1
    row = db.execute(
        "SELECT companion_version FROM devices_meta WHERE product_id=%s",
        (pid,), fetch="one",
    )
    return int(row[0] or 1) if row else 1


def build_payload(pid: str, *, include_days: bool = True) -> dict[str, Any]:
    """Compact companion file for the device."""
    c = load_raw(pid)
    ver = version_of(pid)
    out: dict[str, Any] = {
        "v": int(c.get("v") or 1),
        "companion_version": ver,
        "updated": int(time.time()),
        "prayers": c.get("prayers") or DEFAULT_COMPANION["prayers"],
        "adhan_vol": int(c.get("adhan_vol") or 80),
        "salawat": c.get("salawat") or DEFAULT_COMPANION["salawat"],
        "azkar": c.get("azkar") or DEFAULT_COMPANION["azkar"],
        "hadith_daily": c.get("hadith_daily") or DEFAULT_COMPANION["hadith_daily"],
        "silent_until": int(c.get("silent_until") or 0),
        "start_screen": str(c.get("start_screen") or "home")[:16],
    }
    if include_days:
        # Location from device settings_json or owner profile.
        lat, lon, tz_name, method, asr = 13.45, -16.58, "Africa/Banjul", "MWL", "Shafi"
        meta = db.execute(
            "SELECT settings_json, owner_user_id FROM devices_meta WHERE product_id=%s",
            (pid,), fetch="one",
        ) if db.available() else None
        if meta:
            try:
                sj = json.loads(meta[0] or "{}")
                if sj.get("latitude") is not None:
                    lat = float(sj["latitude"])
                if sj.get("longitude") is not None:
                    lon = float(sj["longitude"])
                if sj.get("timezone"):
                    tz_name = str(sj["timezone"])
                if sj.get("method"):
                    method = str(sj["method"])
                if sj.get("asr"):
                    asr = str(sj["asr"])
            except Exception:
                pass
            if meta[1]:
                u = db.execute(
                    "SELECT lat,lon,timezone,prayer_method FROM app_users WHERE id=%s",
                    (meta[1],), fetch="one",
                )
                if u:
                    if u[0] is not None:
                        lat = float(u[0])
                    if u[1] is not None:
                        lon = float(u[1])
                    if u[2]:
                        tz_name = u[2]
                    if u[3]:
                        method = u[3]
        adj = {}
        for name, block in (out.get("prayers") or {}).items():
            if isinstance(block, dict) and block.get("adj") is not None:
                adj[name] = int(block.get("adj") or 0)
        try:
            out["days"] = prayer_times.pack_days(
                lat=lat, lon=lon, tz_name=tz_name, method=method, asr=asr, adj=adj, days=7,
            )
        except Exception:
            out["days"] = []
    # Trim if oversized: drop days then optional blocks.
    raw = json.dumps(out, separators=(",", ":"), ensure_ascii=True)
    if len(raw.encode()) > MAX_COMPANION_BYTES and "days" in out:
        # Keep 3 days only
        out["days"] = (out.get("days") or [])[:3]
        raw = json.dumps(out, separators=(",", ":"), ensure_ascii=True)
    if len(raw.encode()) > MAX_COMPANION_BYTES:
        out.pop("days", None)
        out.pop("azkar", None)
        out.pop("hadith_daily", None)
    return out


def save_companion(pid: str, patch: dict[str, Any], *, actor: str = "user") -> dict[str, Any]:
    """Merge patch into companion_json, bump version (newest write wins)."""
    if not db.available():
        raise RuntimeError("Database not configured")
    cur = load_raw(pid)
    # Strip server-only fields from client patch
    patch = {k: v for k, v in (patch or {}).items()
             if k not in ("companion_version", "updated", "days")}
    merged = _merge(cur, patch)
    merged["v"] = 1
    raw = json.dumps(merged, separators=(",", ":"), ensure_ascii=True)
    if len(raw.encode()) > 8000:
        raise ValueError("Companion settings too large")
    db.execute(
        """UPDATE devices_meta SET companion_json=%s,
           companion_version=companion_version+1,
           companion_updated_at=NOW() WHERE product_id=%s""",
        (raw, pid),
    )
    db.audit(actor, "companion_save", pid)
    return build_payload(pid)
