"""Islamic Daily Companion — compact per-device settings (~2 KB) + prayer pack."""
from __future__ import annotations

import json
import time
from typing import Any

import db
import prayer_times

try:
    import github_ops as gh
    import storage
except Exception:
    gh = None  # type: ignore
    storage = None  # type: ignore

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
    "azkar": {
        "morning": 1, "afternoon": 1, "night": 1,
        "after_prayer": 0, "waking": 0,
        "speak": 1, "count": 5, "trigger": "after_prayer",
    },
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


def _normalize_admin_defaults(raw: dict) -> dict:
    """Map companion_defaults flat keys into nested companion shape."""
    if not raw:
        return {}
    out: dict = {}
    base_keys = {k: v for k, v in raw.items()
                 if k not in (
                     "salawat_on", "salawat_every_min", "salawat_quiet_start",
                     "salawat_quiet_end", "daily_hadith_count",
                 )}
    out = _merge(dict(DEFAULT_COMPANION), base_keys) if base_keys else {}
    sal = dict(out.get("salawat") or DEFAULT_COMPANION["salawat"])
    if "salawat_on" in raw:
        sal["on"] = 1 if raw["salawat_on"] else 0
    if "salawat_every_min" in raw:
        sal["every"] = max(1, min(180, int(raw["salawat_every_min"] or 10)))
    qs = sal.get("quiet") or [22, 6]
    if "salawat_quiet_start" in raw:
        qs = [int(raw["salawat_quiet_start"]), int(qs[1] if len(qs) > 1 else 6)]
    if "salawat_quiet_end" in raw:
        qs = [int(qs[0] if qs else 22), int(raw["salawat_quiet_end"])]
    sal["quiet"] = qs
    out["salawat"] = sal
    if "daily_hadith_count" in raw:
        cnt = max(0, min(5, int(raw["daily_hadith_count"] or 1)))
        out["hadith_daily"] = _merge(
            dict(out.get("hadith_daily") or DEFAULT_COMPANION["hadith_daily"]),
            {"count": cnt},
        )
    return out


def _normalize_hadith_daily(hd: dict | None) -> dict:
    try:
        import hadith_daily_ext as hd_ext
        return hd_ext.normalize_hadith_daily(hd if isinstance(hd, dict) else None)
    except Exception:
        if not isinstance(hd, dict):
            return dict(DEFAULT_COMPANION["hadith_daily"])
        cnt = max(0, min(5, int(hd.get("count", 1) or 0)))
        return {"count": cnt, "times": hd.get("times") or []}


def _salawat_play_url(voice: str) -> str:
    if not gh or not storage:
        return ""
    try:
        if not gh.configured():
            return ""
        idx = gh.load_salawat_index()
        vid = str(voice or "default").strip().lower()
        if not vid or vid == "default":
            vid = str(idx.get("default") or "")
        if not vid or vid not in (idx.get("voices") or {}):
            return ""
        entry = idx["voices"][vid]
        ver = int(idx.get("version") or 0)
        url = storage.public_play_url(entry, f"salawat/{vid}.mp3", ver)
        return str(url or "")[:248]
    except Exception:
        return ""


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
            defaults = _merge(defaults, _normalize_admin_defaults(json.loads(drow[0] or "{}")))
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
        "salawat": dict(c.get("salawat") or DEFAULT_COMPANION["salawat"]),
        "azkar": c.get("azkar") or DEFAULT_COMPANION["azkar"],
        "hadith_daily": _normalize_hadith_daily(c.get("hadith_daily")),
        "silent_until": int(c.get("silent_until") or 0),
        "start_screen": str(c.get("start_screen") or "home")[:16],
    }
    sw = out.get("salawat")
    if isinstance(sw, dict):
        url = _salawat_play_url(str(sw.get("voice") or "default"))
        if url:
            sw = dict(sw)
            sw["url"] = url
            out["salawat"] = sw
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
        raw = json.dumps(out, separators=(",", ":"), ensure_ascii=True)
    if len(raw.encode()) > MAX_COMPANION_BYTES:
        out.pop("azkar", None)
        raw = json.dumps(out, separators=(",", ":"), ensure_ascii=True)
    if len(raw.encode()) > MAX_COMPANION_BYTES:
        sw = out.get("salawat")
        if isinstance(sw, dict) and "url" in sw:
            sw = dict(sw)
            sw.pop("url", None)
            out["salawat"] = sw
            raw = json.dumps(out, separators=(",", ":"), ensure_ascii=True)
    if len(raw.encode()) > MAX_COMPANION_BYTES:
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
    if "hadith_daily" in patch or "hadith_daily" in merged:
        merged["hadith_daily"] = _normalize_hadith_daily(merged.get("hadith_daily"))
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
