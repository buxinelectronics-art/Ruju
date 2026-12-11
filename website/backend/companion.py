"""Islamic Daily Companion — compact per-device settings (~2 KB) + prayer pack."""
from __future__ import annotations

import json
import re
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
        # Default every 5 minutes; quiet off when start==end
        "on": 1, "every": 5, "voice": "default", "vol": 70,
        "quiet": [0, 0], "days": [1, 1, 1, 1, 1, 1, 1],
    },
    "azkar": {
        # Per-session: on, time (HH:MM), item id (chosen reciter/recording), vol.
        "morning": {"on": 1, "time": "06:30", "item": 0, "vol": 70},
        "afternoon": {"on": 1, "time": "16:30", "item": 0, "vol": 70},
        "night": {"on": 1, "time": "21:30", "item": 0, "vol": 70},
        "waking": {"on": 1, "time": "05:30", "item": 0, "vol": 70},
        "after_prayer": 0,
        "speak": 1, "count": 1, "trigger": "time",
    },
    "hadith_daily": {"count": 1, "times": []},
    "silent_until": 0,
    "features": {
        "tasbih": 1,
        "hijri": 1,
        "tasbih_target": 33,
        "friday_kahf": 1,
        "friday_salawat": 1,
        "ramadan": 0,
        "suhoor_offset": -30,
        "fast_mon": 0,
        "fast_thu": 0,
        "fast_white": 0,
        "daily_ayah": 0,
        "daily_dua": 0,
        "names99": 0,
        "silent_until": 0,
    },
    "quran": {"sleep_min": 0, "goal_ayahs": 0, "memo_repeat": 1},
    "light": 1,
    "light_ts": 0,
    "ui": {
        "start": "home",
        # Permanent + optional catalog; optionals start hidden (OFF) for new devices.
        "menu": [
            "quran", "ustaz", "adhan", "huruf", "hadith", "qa", "songs", "azkar",
            "tasbih", "ayah", "dua", "names",
            "faith", "pillars", "prayer_g", "ramadan_g", "hajj", "calendar", "prophets",
            "manners", "family", "janazah", "quran_b", "quiz", "newmuslim", "lectures", "daily",
            "ramadan_cd", "qibla", "settings",
        ],
        "hidden": [
            "adhan", "huruf", "hadith", "qa", "songs", "azkar",
            "tasbih", "ayah", "dua", "names",
            "faith", "pillars", "prayer_g", "ramadan_g", "hajj", "calendar", "prophets",
            "manners", "family", "janazah", "quran_b", "quiz", "newmuslim", "lectures", "daily",
            "ramadan_cd", "qibla",
        ],
        "brightness": 100,
        "volume": -1,
        "time24": 1,
        "lang": "en",
        "hijri_adj": 0,
    },
}

UI_START_KEYS = frozenset({
    "home", "quran", "ustaz", "adhan", "huruf", "songs", "azkar", "hadith", "tasbih", "qa",
    "ayah", "dua", "names",
    "faith", "pillars", "prayer_g", "ramadan_g", "hajj", "calendar", "prophets",
    "manners", "family", "janazah", "quran_b", "quiz", "newmuslim", "lectures", "daily",
    "ramadan_cd", "qibla",
})
UI_MENU_KEYS = frozenset({
    "quran", "ustaz", "adhan", "huruf", "hadith", "qa", "songs", "azkar", "settings", "tasbih",
    "ayah", "dua", "names",
    "faith", "pillars", "prayer_g", "ramadan_g", "hajj", "calendar", "prophets",
    "manners", "family", "janazah", "quran_b", "quiz", "newmuslim", "lectures", "daily",
    "ramadan_cd", "qibla",
})
# Never hideable on device menu (Home is SCR_HOME, not a menu key).
UI_MENU_PERMANENT = frozenset({"quran", "ustaz", "settings"})
UI_MENU_OPTIONAL_ORDER = (
    "adhan", "huruf", "hadith", "qa", "songs", "azkar", "tasbih", "ayah", "dua", "names",
    "faith", "pillars", "prayer_g", "ramadan_g", "hajj", "calendar", "prophets",
    "manners", "family", "janazah", "quran_b", "quiz", "newmuslim", "lectures", "daily",
    "ramadan_cd", "qibla",
)
UI_MENU_OPTIONAL = frozenset(UI_MENU_OPTIONAL_ORDER)
# Visible fallback when menu is empty/broken: fixed screens only.
UI_MENU_DEFAULT = ["quran", "ustaz", "settings"]


def _order_menu(menu: list[str]) -> list[str]:
    """Quran, Ustaz, then optionals in given order, Settings always last."""
    rest = [k for k in menu if k not in ("quran", "ustaz", "settings")]
    out: list[str] = []
    if "quran" in menu:
        out.append("quran")
    if "ustaz" in menu:
        out.append("ustaz")
    out.extend(rest)
    if "settings" in menu:
        out.append("settings")
    return out


def _norm_hhmm(val: str, fallback: str) -> str:
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(val or "").strip())
    if not m:
        return fallback
    h = max(0, min(23, int(m.group(1))))
    mn = max(0, min(59, int(m.group(2))))
    return f"{h:02d}:{mn:02d}"


def _normalize_azkar(raw: Any) -> dict[str, Any]:
    """Accept legacy flat flags or per-session {on,time,item,vol} objects."""
    base = dict(DEFAULT_COMPANION["azkar"])
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    for key in ("morning", "afternoon", "night", "waking"):
        default_sess = dict(base.get(key) or {"on": 0, "time": "06:30", "item": 0, "vol": 70})
        val = raw.get(key, default_sess)
        if isinstance(val, dict):
            sess = {
                "on": 1 if val.get("on", default_sess.get("on", 1)) else 0,
                "time": _norm_hhmm(val.get("time"), default_sess.get("time", "06:30")),
                "item": max(0, int(val.get("item") or 0)),
                "vol": max(5, min(100, int(val.get("vol") or default_sess.get("vol") or 70))),
            }
        else:
            # Legacy: morning: 1/0
            sess = dict(default_sess)
            sess["on"] = 1 if val else 0
        out[key] = sess
    out["after_prayer"] = 1 if raw.get("after_prayer", base.get("after_prayer")) else 0
    out["speak"] = 1 if raw.get("speak", base.get("speak", 1)) else 0
    out["count"] = max(1, min(32, int(raw.get("count") or base.get("count") or 1)))
    out["trigger"] = "time" if str(raw.get("trigger") or "time") == "time" else "after_prayer"
    return out


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


_ADMIN_FLAT_ONLY = frozenset({
    "salawat_on", "salawat_every_min", "salawat_quiet_start",
    "salawat_quiet_end", "daily_hadith_count", "ui_available",
})


def _normalize_ui_available(raw: Any) -> list[str]:
    """Global optional menu keys users may enable in the app (admin catalog)."""
    if not isinstance(raw, list):
        return list(UI_MENU_OPTIONAL_ORDER)
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key not in UI_MENU_OPTIONAL or key in seen:
            continue
        seen.add(key)
        out.append(key)
    # Preserve known optional order for stable UI
    ordered = [k for k in UI_MENU_OPTIONAL_ORDER if k in seen]
    return ordered if ordered else list(UI_MENU_OPTIONAL_ORDER)


def get_ui_available() -> list[str]:
    """Optional screens published to the app (no firmware change)."""
    if not db.available():
        return list(UI_MENU_OPTIONAL_ORDER)
    try:
        row = db.execute("SELECT defaults_json FROM companion_defaults WHERE id=1", fetch="one")
        if row and row[0]:
            obj = json.loads(row[0] or "{}")
            if isinstance(obj, dict) and "ui_available" in obj:
                return _normalize_ui_available(obj.get("ui_available"))
    except Exception:
        pass
    return list(UI_MENU_OPTIONAL_ORDER)


def _normalize_admin_defaults(raw: dict) -> dict:
    """Map companion_defaults flat keys into nested companion shape."""
    if not raw:
        return {}
    out: dict = {}
    # App-only / flat admin keys must not land in device companion JSON.
    base_keys = {k: v for k, v in raw.items() if k not in _ADMIN_FLAT_ONLY}
    out = _merge(dict(DEFAULT_COMPANION), base_keys) if base_keys else {}
    sal = dict(out.get("salawat") or DEFAULT_COMPANION["salawat"])
    if "salawat_on" in raw:
        sal["on"] = 1 if raw["salawat_on"] else 0
    if "salawat_every_min" in raw:
        sal["every"] = max(1, min(180, int(raw["salawat_every_min"] or 5)))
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


def _normalize_ui_block(raw: dict | None, *, legacy_start: str | None = None) -> dict:
    base = dict(DEFAULT_COMPANION["ui"])
    if isinstance(raw, dict):
        base = _merge(base, raw)
    start = str(base.get("start") or legacy_start or "home").strip().lower()[:16]
    if start not in UI_START_KEYS:
        start = "home"
    raw_menu = base.get("menu")
    menu_in = raw_menu if isinstance(raw_menu, list) and raw_menu else UI_MENU_DEFAULT
    seen: set[str] = set()
    menu: list[str] = []
    for item in menu_in:
        key = str(item or "").strip().lower()
        if key not in UI_MENU_KEYS or key in seen:
            continue
        seen.add(key)
        menu.append(key)
    # Permanent screens must always appear in the menu order.
    for key in ("quran", "ustaz", "settings"):
        if key not in seen:
            menu.append(key)
            seen.add(key)
    if not menu:
        menu = list(UI_MENU_DEFAULT)
        seen = set(menu)
    hidden_in = base.get("hidden") if isinstance(base.get("hidden"), list) else []
    hidden: list[str] = []
    hidden_seen: set[str] = set()
    for item in hidden_in:
        key = str(item or "").strip().lower()
        if key not in UI_MENU_KEYS or key in hidden_seen or key not in seen:
            continue
        if key in UI_MENU_PERMANENT:
            continue  # reject hiding permanent screens
        hidden_seen.add(key)
        hidden.append(key)
    # Never leave the device with an empty visible menu.
    visible = [k for k in menu if k not in hidden_seen]
    if not visible:
        hidden = []
        hidden_seen = set()
        menu = list(UI_MENU_DEFAULT)
        seen = set(menu)
    menu = _order_menu(menu)
    brightness = int(base.get("brightness") if base.get("brightness") is not None else 100)
    brightness = max(10, min(100, brightness))
    vol = int(base.get("volume") if base.get("volume") is not None else -1)
    if vol != -1:
        vol = max(0, min(100, vol))
    time24 = 1 if int(base.get("time24") if base.get("time24") is not None else 1) else 0
    lang = str(base.get("lang") or "en").strip().lower()[:8]
    if not lang:
        lang = "en"
    hijri_adj = int(base.get("hijri_adj") if base.get("hijri_adj") is not None else 0)
    hijri_adj = max(-2, min(2, hijri_adj))
    return {
        "start": start,
        "menu": menu,
        "hidden": hidden,
        "brightness": brightness,
        "volume": vol,
        "time24": time24,
        "lang": lang,
        "hijri_adj": hijri_adj,
    }


def applied_of(pid: str) -> tuple[int, int]:
    """Return (companion_applied_version, unix_ts) from devices_meta.settings_json."""
    if not db.available():
        return 0, 0
    row = db.execute(
        "SELECT settings_json FROM devices_meta WHERE product_id=%s", (pid,), fetch="one",
    )
    if not row or not row[0]:
        return 0, 0
    try:
        sj = json.loads(row[0] or "{}")
    except Exception:
        return 0, 0
    if not isinstance(sj, dict):
        return 0, 0
    try:
        ver = int(sj.get("companion_applied_version") or 0)
    except Exception:
        ver = 0
    try:
        ts = int(sj.get("companion_applied_at") or 0)
    except Exception:
        ts = 0
    return max(0, ver), max(0, ts)


def set_applied(pid: str, ver: int) -> None:
    if not db.available() or ver < 0:
        return
    row = db.execute(
        "SELECT settings_json FROM devices_meta WHERE product_id=%s", (pid,), fetch="one",
    )
    sj: dict = {}
    if row and row[0]:
        try:
            obj = json.loads(row[0] or "{}")
            if isinstance(obj, dict):
                sj = obj
        except Exception:
            sj = {}
    sj["companion_applied_version"] = int(ver)
    sj["companion_applied_at"] = int(time.time())
    db.execute(
        "UPDATE devices_meta SET settings_json=%s WHERE product_id=%s",
        (json.dumps(sj, separators=(",", ":"), ensure_ascii=True), pid),
    )


def _normalize_features(raw: dict | None) -> dict:
    base = dict(DEFAULT_COMPANION["features"])
    if isinstance(raw, dict):
        for k in base:
            if k in raw:
                if k == "suhoor_offset":
                    base[k] = max(-120, min(120, int(raw[k] or 0)))
                elif k == "tasbih_target":
                    tt = int(raw[k] or 33)
                    base[k] = tt if tt in (33, 99, 100) else 33
                elif k in ("ramadan", "fast_mon", "fast_thu", "fast_white",
                           "daily_ayah", "daily_dua", "names99",
                           "friday_kahf", "friday_salawat", "tasbih", "hijri"):
                    base[k] = 1 if raw[k] else 0
                elif k == "silent_until":
                    base[k] = max(0, int(raw[k] or 0))
        # Legacy / firmware alias: fast_mon_thu
        if "fast_mon_thu" in raw and "fast_mon" not in raw and "fast_thu" not in raw:
            on = 1 if raw["fast_mon_thu"] else 0
            base["fast_mon"] = on
            base["fast_thu"] = on
    return base


def _device_features(feats: dict) -> dict:
    """Compact feature block for ESP companion file (~2 KB budget)."""
    so = int(feats.get("suhoor_offset") or 0)
    # Device beep uses minutes-before-Fajr as a positive offset.
    so_dev = abs(so) if so != 0 else 0
    so_dev = max(0, min(120, so_dev))
    return {
        "tasbih": 1 if feats.get("tasbih") else 0,
        "hijri": 1 if feats.get("hijri") else 0,
        "tasbih_target": int(feats.get("tasbih_target") or 33),
        "friday_kahf": 1 if feats.get("friday_kahf") else 0,
        "friday_salawat": 1 if feats.get("friday_salawat") else 0,
        "ramadan": 1 if feats.get("ramadan") else 0,
        "suhoor_offset": so_dev,
        "fast_mon_thu": 1 if (feats.get("fast_mon") or feats.get("fast_thu")) else 0,
        "fast_mon": 1 if feats.get("fast_mon") else 0,
        "fast_thu": 1 if feats.get("fast_thu") else 0,
        "fast_white": 1 if feats.get("fast_white") else 0,
        "daily_ayah": 1 if feats.get("daily_ayah") else 0,
        "daily_dua": 1 if feats.get("daily_dua") else 0,
        "names99": 1 if feats.get("names99") else 0,
    }


def _normalize_quran_block(raw: dict | None) -> dict:
    base = dict(DEFAULT_COMPANION["quran"])
    if isinstance(raw, dict):
        base["sleep_min"] = max(0, min(180, int(raw.get("sleep_min") or 0)))
        base["goal_ayahs"] = max(0, min(9999, int(raw.get("goal_ayahs") or 0)))
        base["memo_repeat"] = max(1, min(99, int(raw.get("memo_repeat") or 1)))
    return base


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
    """[FIX-C1] resolve a playable HTTPS URL for Salawat (storage → direct link)."""
    try:
        idx = None
        if gh and gh.configured():
            idx = gh.load_salawat_index()
        if not idx:
            # fall back to packaged Pages index when GH API unavailable
            from pathlib import Path
            p = Path(__file__).resolve().parents[1] / "docs" / "salawat.json"
            if p.is_file():
                idx = json.loads(p.read_text(encoding="utf-8"))
        if not idx:
            return ""
        vid = str(voice or "default").strip().lower()
        if not vid or vid == "default":
            vid = str(idx.get("default") or "salawat")
        voices = idx.get("voices") or {}
        if vid not in voices:
            # first voice as last resort
            vid = next(iter(voices), "")
        if not vid or vid not in voices:
            return ""
        entry = voices[vid] or {}
        ver = int(idx.get("version") or 0)
        if storage:
            url = storage.public_play_url(entry, f"salawat/{vid}.mp3", ver)
            if url:
                return str(url)[:248]
        # Direct link from admin (provider=link)
        direct = str(entry.get("url") or "").strip()
        if direct.startswith("https://"):
            return direct[:248]
        return ""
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
    merged = _merge(defaults, raw)
    merged["features"] = _normalize_features(
        merged.get("features") if isinstance(merged.get("features"), dict) else None,
    )
    merged["quran"] = _normalize_quran_block(
        merged.get("quran") if isinstance(merged.get("quran"), dict) else None,
    )
    st = int(merged.get("silent_until") or merged["features"].get("silent_until") or 0)
    merged["silent_until"] = st
    merged["features"]["silent_until"] = st
    merged["ui"] = _normalize_ui_block(
        merged.get("ui") if isinstance(merged.get("ui"), dict) else None,
        legacy_start=str(merged.get("start_screen") or "home"),
    )
    return merged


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
        "azkar": _normalize_azkar(c.get("azkar")),
        "hadith_daily": _normalize_hadith_daily(c.get("hadith_daily")),
        "silent_until": int(c.get("silent_until") or 0),
        "features": _device_features(
            _normalize_features(
                c.get("features") if isinstance(c.get("features"), dict) else None,
            ),
        ),
        "quran": _normalize_quran_block(
            c.get("quran") if isinstance(c.get("quran"), dict) else None,
        ),
        "light": 1 if int(c.get("light") if c.get("light") is not None else 1) else 0,
        "light_ts": int(c.get("light_ts") or 0),
        "ui": _normalize_ui_block(
            c.get("ui") if isinstance(c.get("ui"), dict) else None,
            legacy_start=str(c.get("start_screen") or "home"),
        ),
    }
    sw = out.get("salawat")
    if isinstance(sw, dict):
        sw = dict(sw)
        # [FIX-9.0] migrate legacy default every=10 → 5; keep explicit user choices
        try:
            ev = int(sw.get("every") or 5)
        except (TypeError, ValueError):
            ev = 5
        if ev == 10 and not sw.get("every_user"):
            ev = 5
            sw["every"] = 5
        else:
            sw["every"] = max(1, min(180, ev))
        url = _salawat_play_url(str(sw.get("voice") or "default"))
        if url:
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


def enrich_app_payload(pid: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Full companion for phone app (includes app-only blocks, not sent to firmware)."""
    raw = load_raw(pid)
    out = dict(payload)
    out["features"] = _normalize_features(
        raw.get("features") if isinstance(raw.get("features"), dict) else None,
    )
    out["quran"] = _normalize_quran_block(
        raw.get("quran") if isinstance(raw.get("quran"), dict) else None,
    )
    st = int(raw.get("silent_until") or out["features"].get("silent_until") or 0)
    out["silent_until"] = st
    out["features"]["silent_until"] = st
    ui = _normalize_ui_block(
        raw.get("ui") if isinstance(raw.get("ui"), dict) else None,
        legacy_start=str(raw.get("start_screen") or "home"),
    )
    if isinstance(out.get("ui"), dict):
        out["ui"] = _merge(out["ui"], ui)
    else:
        out["ui"] = ui
    out["light"] = 1 if int(raw.get("light") if raw.get("light") is not None else out.get("light", 1)) else 0
    out["light_ts"] = int(raw.get("light_ts") or out.get("light_ts") or 0)
    out["companion_version"] = int(payload.get("companion_version") or version_of(pid))
    applied_ver, applied_at = applied_of(pid)
    out["companion_applied_version"] = applied_ver
    out["companion_applied_at"] = applied_at
    out["ui_available"] = get_ui_available()
    out["ui_permanent"] = list(UI_MENU_PERMANENT)
    out["ui_optional"] = list(UI_MENU_OPTIONAL_ORDER)
    return out


def save_companion(pid: str, patch: dict[str, Any], *, actor: str = "user") -> dict[str, Any]:
    """Merge patch into companion_json, bump version (newest write wins)."""
    if not db.available():
        raise RuntimeError("Database not configured")
    cur = load_raw(pid)
    # Strip server-only fields from client patch
    patch = {k: v for k, v in (patch or {}).items()
             if k not in ("companion_version", "updated", "days")}
    if "light" in patch:
        patch["light"] = 1 if patch.get("light") else 0
        if "light_ts" not in patch:
            patch["light_ts"] = int(time.time())
    merged = _merge(cur, patch)
    if isinstance(patch.get("salawat"), dict) and "every" in patch["salawat"]:
        sal = dict(merged.get("salawat") or {})
        sal["every_user"] = 1  # [FIX-9.0] keep explicit choice (do not migrate 10→5)
        merged["salawat"] = sal
    if "azkar" in patch or isinstance(merged.get("azkar"), dict):
        merged["azkar"] = _normalize_azkar(merged.get("azkar"))
    if "hadith_daily" in patch or "hadith_daily" in merged:
        merged["hadith_daily"] = _normalize_hadith_daily(merged.get("hadith_daily"))
    if "ui" in patch or isinstance(merged.get("ui"), dict):
        merged["ui"] = _normalize_ui_block(
            merged.get("ui") if isinstance(merged.get("ui"), dict) else None,
            legacy_start=str(merged.get("start_screen") or "home"),
        )
    if "features" in patch or isinstance(merged.get("features"), dict):
        merged["features"] = _normalize_features(
            merged.get("features") if isinstance(merged.get("features"), dict) else None,
        )
        st = int(merged.get("silent_until") or merged["features"].get("silent_until") or 0)
        merged["silent_until"] = st
        merged["features"]["silent_until"] = st
    if "quran" in patch or isinstance(merged.get("quran"), dict):
        merged["quran"] = _normalize_quran_block(
            merged.get("quran") if isinstance(merged.get("quran"), dict) else None,
        )
    if "silent_until" in patch:
        st = max(0, int(patch.get("silent_until") or 0))
        merged["silent_until"] = st
        feats = _normalize_features(merged.get("features") if isinstance(merged.get("features"), dict) else None)
        feats["silent_until"] = st
        merged["features"] = feats
    merged.pop("start_screen", None)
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
    return enrich_app_payload(pid, build_payload(pid))


def copy_companion_to_other_devices(source_pid: str, owner_user_id: int, *, ui_only: bool = True) -> dict[str, Any]:
    """Copy companion (or ui block) from source device to all other devices owned by user."""
    if not db.available():
        raise RuntimeError("Database not configured")
    row = db.execute(
        "SELECT companion_json FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (source_pid, owner_user_id),
        fetch="one",
    )
    if not row:
        raise LookupError("Device not found")
    try:
        src = json.loads(row[0] or "{}")
    except Exception:
        src = {}
    if ui_only:
        patch_block = _normalize_ui_block(
            src.get("ui") if isinstance(src.get("ui"), dict) else None,
            legacy_start=str(src.get("start_screen") or "home"),
        )
    else:
        patch_block = {k: v for k, v in src.items()
                       if k not in ("companion_version", "updated", "days", "v")}
    others = db.execute(
        """SELECT product_id FROM devices_meta
           WHERE owner_user_id=%s AND product_id<>%s""",
        (owner_user_id, source_pid),
        fetch="all",
    )
    updated: list[str] = []
    for (opid,) in others or []:
        if ui_only:
            save_companion(opid, {"ui": patch_block}, actor=f"user:{owner_user_id}")
        else:
            cur = load_raw(opid)
            merged = _merge(cur, patch_block)
            if isinstance(merged.get("ui"), dict):
                merged["ui"] = _normalize_ui_block(merged["ui"])
            merged.pop("start_screen", None)
            raw = json.dumps(merged, separators=(",", ":"), ensure_ascii=True)
            db.execute(
                """UPDATE devices_meta SET companion_json=%s,
                   companion_version=companion_version+1,
                   companion_updated_at=NOW() WHERE product_id=%s""",
                (raw, opid),
            )
        updated.append(str(opid))
    db.audit(f"user:{owner_user_id}", "companion_copy", f"{source_pid}->{','.join(updated)}")
    return {"copied_to": updated, "count": len(updated)}
