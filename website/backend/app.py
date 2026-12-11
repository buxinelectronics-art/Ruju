import base64, hashlib, hmac, json, os, re, secrets, threading, time
import requests
from cryptography.fernet import Fernet
from flask import Flask, Response, jsonify, redirect, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
SECRET_KEY = os.environ["SECRET_KEY"]
DATABASE_URL = os.getenv("DATABASE_URL")        # Neon (keeps data after restarts)
DEFAULT_CONTENT_URL = os.getenv(
    "DEFAULT_CONTENT_URL", "https://buxinelectronics-art.github.io/Ruju"
).rstrip("/")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO = os.getenv("GITHUB_REPO", "buxinelectronics-art/Ruju")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")
GITHUB_ALLOWED = (
    "website/docs/adhan/", "website/docs/huruf/", "website/docs/hadith/",
    "website/docs/qa/", "website/docs/songs/", "website/docs/salawat/",
)
fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode()).digest()))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024   # default; songs routes raise to 10 MB
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)
app.json.ensure_ascii = False
# GitHub Pages Origin is host-only (no /Ruju path). Accept FRONTEND_ORIGIN or CORS_ORIGINS.
_FRONTEND_LIST = [
    o.strip().rstrip("/")
    for o in (
        os.getenv("FRONTEND_ORIGIN")
        or os.getenv("CORS_ORIGINS")
        or "https://buxinelectronics-art.github.io"
    ).split(",")
    if o.strip()
]
if "https://buxinelectronics-art.github.io" not in _FRONTEND_LIST:
    _FRONTEND_LIST.append("https://buxinelectronics-art.github.io")
_FRONTEND = _FRONTEND_LIST[0]
_CORS_ADMIN = {
    "origins": _FRONTEND_LIST,
    "supports_credentials": False,
    "allow_headers": ["Content-Type", "X-Admin-Password", "Authorization", "X-Requested-With"],
    "methods": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    "expose_headers": ["Content-Type"],
}
CORS(app, resources={
    r"/api/admin/*": _CORS_ADMIN,
    r"/api/admin": _CORS_ADMIN,
    r"/api/user/*": {
        "origins": _FRONTEND_LIST,
        # Header tokens only (no cross-site cookies).
        "supports_credentials": False,
        "allow_headers": "*",
        "methods": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        "expose_headers": ["Content-Type"],
    },
    r"/api/shop/*": {
        "origins": _FRONTEND_LIST + ["*"],
        "supports_credentials": False,
        "allow_headers": "*",
        "methods": ["GET", "HEAD", "POST", "OPTIONS"],
        "expose_headers": ["Content-Type"],
    },
    # Browser <audio> preview for archive.org / linked MP3s
    r"/api/media/*": {
        "origins": "*",
        "supports_credentials": False,
        "allow_headers": "*",
        "methods": ["GET", "HEAD", "OPTIONS"],
        "expose_headers": ["Content-Type", "Accept-Ranges", "Content-Length"],
    },
})


@app.after_request
def _media_friendly_headers(resp):
    """Allow media playback from the admin/app origin (no CSP blocking audio)."""
    csp = resp.headers.get("Content-Security-Policy")
    if csp and "media-src" in csp and "https:" not in csp:
        # Widen media-src if a host CSP is present and too strict.
        resp.headers["Content-Security-Policy"] = csp.replace(
            "media-src", "media-src https: blob: data: mediastream:"
        )
    resp.headers.setdefault("Referrer-Policy", "no-referrer-when-downgrade")
    return resp

# User PWA + billing admin extensions (Neon tables). Soft-fail per module.
import logging as _logging
_log = _logging.getLogger("ruju")
app_db = None
user_app = None  # type: ignore
_EXT_STATUS: dict[str, str] = {}


def _register_ext(name: str):
    """Import+register one blueprint; never block the others."""
    global app_db, user_app
    try:
        if name == "db":
            import db as _db
            app_db = _db
            _EXT_STATUS["db"] = "ok"
            return
        mod = __import__(name)
        if hasattr(mod, "bp"):
            app.register_blueprint(mod.bp)
        if name == "user_app":
            user_app = mod
        _EXT_STATUS[name] = "ok"
    except Exception as ex:
        _EXT_STATUS[name] = f"fail:{ex}"
        _log.exception("extension %s not loaded: %s", name, ex)


_register_ext("db")
for _ext in ("user_app", "admin_ext", "azkar_ext", "hadith_daily_ext", "islamic_content_ext", "teach_ext"):
    _register_ext(_ext)

SETTINGS = {
    "chat_model": "gpt-5.4-mini",
    "stt_model": "gpt-4o-mini-transcribe",
    "tts_model": "gpt-4o-mini-tts",
    "voice": "alloy",
    "audio_provider": "github",  # github | cloudinary | s3 — new uploads only
    "instructions": "You are Deen AI, a religious question assistant. Focus on Islam; you may also answer "
    "questions about Christianity and religion. If a question is not about religion, reply exactly: "
    "I can only answer religious questions. A greeting may get a short greeting. Answer in simple English, "
    "at most 60 words, plain text. Never invent verses or hadith. For personal rulings, advise asking a scholar.",
}

METHODS = ("MWL", "ISNA", "Egypt", "UmmAlQura", "Karachi")
ASR_OPTIONS = ("Shafi", "Hanafi")
HIGH_LAT = ("None", "MidNight", "OneSeventh", "AngleBased")
ADJ_KEYS = ("adj_fajr", "adj_sunrise", "adj_dhuhr", "adj_asr", "adj_maghrib", "adj_isha")
PRAYER_KEYS = ("prayer_fajr", "prayer_dhuhr", "prayer_asr", "prayer_maghrib", "prayer_isha")

DEVICE_DEFAULTS = {
    "content_url": DEFAULT_CONTENT_URL,
    "timezone": "GMT0",
    "latitude": 21.4225,
    "longitude": 39.8262,
    "method": "MWL",
    "asr": "Shafi",
    "high_lat": "None",
    "adj_fajr": 0,
    "adj_sunrise": 0,
    "adj_dhuhr": 0,
    "adj_asr": 0,
    "adj_maghrib": 0,
    "adj_isha": 0,
    "prayer_fajr": True,
    "prayer_dhuhr": True,
    "prayer_asr": True,
    "prayer_maghrib": True,
    "prayer_isha": True,
    "volume": -1,
    "reciter": -1,
    "config_version": 1,
}

# ---------- storage: one JSON document in Neon, or a local file ----------
def database(sql, args=()):
    import psycopg
    # Must use connect_timeout: a hung Neon connect at import blocks gunicorn port bind.
    with psycopg.connect(DATABASE_URL, connect_timeout=10) as c:
        c.execute("CREATE TABLE IF NOT EXISTS store (id INT PRIMARY KEY, data TEXT NOT NULL)")
        cur = c.execute(sql, args)
        return cur.fetchone() if cur.description else None

def normalize_device(raw):
    if not isinstance(raw, dict):
        raw = {}
    out = {**DEVICE_DEFAULTS}
    out["name"] = str(raw.get("name", ""))[:60]
    out["hash"] = str(raw.get("hash", ""))
    for key, default in DEVICE_DEFAULTS.items():
        if key not in raw:
            continue
        out[key] = raw[key]
    # keep types sane even if old data is messy
    out["content_url"] = str(out.get("content_url") or DEFAULT_CONTENT_URL).rstrip("/")[:200]
    try:
        from tz_posix import to_posix
        out["timezone"] = to_posix(str(out.get("timezone") or "GMT0"), None)[:40]
    except Exception:
        out["timezone"] = str(out.get("timezone") or "GMT0")[:40]
    try:
        out["latitude"] = float(out["latitude"])
        out["longitude"] = float(out["longitude"])
    except (TypeError, ValueError):
        out["latitude"], out["longitude"] = DEVICE_DEFAULTS["latitude"], DEVICE_DEFAULTS["longitude"]
    if out.get("method") not in METHODS:
        out["method"] = "MWL"
    if out.get("asr") not in ASR_OPTIONS:
        out["asr"] = "Shafi"
    if out.get("high_lat") not in HIGH_LAT:
        out["high_lat"] = "None"
    for key in ADJ_KEYS:
        try:
            out[key] = max(-90, min(90, int(out[key])))
        except (TypeError, ValueError):
            out[key] = 0
    for key in PRAYER_KEYS:
        out[key] = bool(out.get(key, True))
    try:
        out["volume"] = int(out.get("volume", -1))
    except (TypeError, ValueError):
        out["volume"] = -1
    try:
        out["reciter"] = int(out.get("reciter", -1))
    except (TypeError, ValueError):
        out["reciter"] = -1
    try:
        out["config_version"] = max(1, int(out.get("config_version", 1)))
    except (TypeError, ValueError):
        out["config_version"] = 1
    # Keep encrypted DEVICE_TOKEN for admin re-copy (never expose in device_public)
    enc = str(raw.get("token_enc") or "")
    if enc:
        out["token_enc"] = enc[:500]
    return out

ONLINE_SEC = 660  # device counts as online if hello within this window

def load():
    text = None
    if DATABASE_URL:
        try:
            row = database("SELECT data FROM store WHERE id=1")
            text = row[0] if row else None
        except Exception:
            # Never hang boot: empty store; later requests can reload.
            try:
                app.logger.exception("load() database failed — empty store for boot")
            except Exception:
                pass
            text = None
    else:
        text = open("data.json").read() if os.path.exists("data.json") else None
    saved = json.loads(text) if text else {}
    devices = {pid: normalize_device(dev) for pid, dev in (saved.get("devices") or {}).items()}
    seen = {}
    for pid, ts in (saved.get("last_seen") or {}).items():
        try:
            seen[str(pid)] = float(ts)
        except (TypeError, ValueError):
            pass
    return {
        "key": saved.get("key", ""),
        "settings": {**SETTINGS, **saved.get("settings", {})},
        "devices": devices,
        "last_seen": seen,
    }

def apply_loaded(fresh):
    """Replace in-memory store from disk/DB; keep newer last_seen timestamps."""
    global data, last_seen
    merged = dict(fresh.get("last_seen") or {})
    for pid, ts in last_seen.items():
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            continue
        if ts > float(merged.get(pid, 0) or 0):
            merged[pid] = ts
    last_seen = merged
    data = {
        "key": fresh.get("key", ""),
        "settings": fresh.get("settings", {**SETTINGS}),
        "devices": fresh.get("devices", {}),
    }

def reload():
    """Re-read store so multi-worker / multi-instance edits are not overwritten."""
    apply_loaded(load())

def save():
    text = json.dumps({**data, "last_seen": last_seen})
    if DATABASE_URL:
        database("INSERT INTO store VALUES (1,%s) ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data", (text,))
    else:
        open("data.json", "w").write(text)

_seen_dirty = False
_seen_flush_at = 0.0

def flush_last_seen():
    """Persist last_seen without clobbering newer device rows from another worker."""
    global last_seen, _seen_dirty, _seen_flush_at
    if not _seen_dirty:
        return
    fresh = load()
    merged = dict(fresh.get("last_seen") or {})
    for pid, ts in last_seen.items():
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            continue
        if ts > float(merged.get(pid, 0) or 0):
            merged[pid] = ts
    # Keep devices/settings from DB so a stale worker cannot revive deleted devices.
    payload = {
        "key": fresh.get("key", ""),
        "settings": fresh.get("settings", {**SETTINGS}),
        "devices": fresh.get("devices", {}),
        "last_seen": merged,
    }
    text = json.dumps(payload)
    if DATABASE_URL:
        database("INSERT INTO store VALUES (1,%s) ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data", (text,))
    else:
        open("data.json", "w").write(text)
    last_seen = merged
    data["key"] = payload["key"]
    data["settings"] = payload["settings"]
    data["devices"] = payload["devices"]
    _seen_dirty = False
    _seen_flush_at = time.time()

def validate_device_settings(d):
    out = {}
    url = str(d.get("content_url", "")).strip().rstrip("/")
    if not url.startswith("https://") or len(url) > 200:
        return None, "content_url must be https://... (max 200 chars)"
    out["content_url"] = url

    # [FIX-B3] accept IANA or POSIX; always store POSIX for ESP32 setenv(TZ)
    try:
        from tz_posix import to_posix
        off = d.get("utc_offset_min")
        off_i = int(off) if off is not None and str(off).strip() != "" else None
        tz = to_posix(str(d.get("timezone", "")).strip(), off_i)
    except Exception:
        tz = str(d.get("timezone", "")).strip() or "GMT0"
    if not tz or len(tz) > 40 or any(c in tz for c in " \t\r\n\"'/"):
        return None, "timezone must convert to a POSIX string (no spaces/slashes), max 40 chars"
    out["timezone"] = tz
    if d.get("utc_offset_min") is not None:
        try:
            out["utc_offset_min"] = int(d.get("utc_offset_min"))
        except (TypeError, ValueError):
            pass
    if d.get("phone_epoch") is not None:
        try:
            pe = int(d.get("phone_epoch"))
            if pe > 1700000000:
                out["phone_epoch"] = pe
        except (TypeError, ValueError):
            pass

    try:
        lat = float(d.get("latitude"))
        lon = float(d.get("longitude"))
    except (TypeError, ValueError):
        return None, "latitude and longitude must be numbers"
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, "latitude/longitude out of range"
    out["latitude"], out["longitude"] = lat, lon

    method = str(d.get("method", "")).strip()
    if method not in METHODS:
        return None, "method must be one of: " + ", ".join(METHODS)
    out["method"] = method

    asr = str(d.get("asr", "")).strip()
    if asr not in ASR_OPTIONS:
        return None, "asr must be Shafi or Hanafi"
    out["asr"] = asr

    high = str(d.get("high_lat", "")).strip()
    if high not in HIGH_LAT:
        return None, "high_lat must be one of: " + ", ".join(HIGH_LAT)
    out["high_lat"] = high

    for key in ADJ_KEYS:
        try:
            val = int(d.get(key, 0))
        except (TypeError, ValueError):
            return None, key + " must be an integer minute adjustment"
        if val < -90 or val > 90:
            return None, key + " must be between -90 and 90"
        out[key] = val

    for key in PRAYER_KEYS:
        out[key] = bool(d.get(key, True))

    if "volume" in d and d.get("volume") is not None and str(d.get("volume")).strip() != "":
        try:
            vol = int(d.get("volume"))
        except (TypeError, ValueError):
            return None, "volume must be -1 or 5..100"
        if vol != -1 and not (5 <= vol <= 100):
            return None, "volume must be -1 or 5..100"
        out["volume"] = vol

    if "reciter" in d and d.get("reciter") is not None and str(d.get("reciter")).strip() != "":
        try:
            rec = int(d.get("reciter"))
        except (TypeError, ValueError):
            return None, "reciter must be -1 or 0..3"
        if rec != -1 and not (0 <= rec <= 3):
            return None, "reciter must be -1 or 0..3"
        out["reciter"] = rec

    return out, None

def device_online(pid):
    seen = float(last_seen.get(pid, 0) or 0)
    return bool(seen) and (time.time() - seen) < ONLINE_SEC

def device_public(pid, d, online=None):
    seen = float(last_seen.get(pid, 0) or 0)
    if online is None:
        online = device_online(pid)
    return {
        "id": pid,
        "name": d["name"],
        "online": online,
        "last_seen": int(seen) if seen else 0,
        "last_seen_ago": int(time.time() - seen) if seen else None,
        "content_url": d["content_url"],
        "timezone": d["timezone"],
        "latitude": d["latitude"],
        "longitude": d["longitude"],
        "method": d["method"],
        "asr": d["asr"],
        "high_lat": d["high_lat"],
        "adj_fajr": d["adj_fajr"],
        "adj_sunrise": d["adj_sunrise"],
        "adj_dhuhr": d["adj_dhuhr"],
        "adj_asr": d["adj_asr"],
        "adj_maghrib": d["adj_maghrib"],
        "adj_isha": d["adj_isha"],
        "prayer_fajr": d["prayer_fajr"],
        "prayer_dhuhr": d["prayer_dhuhr"],
        "prayer_asr": d["prayer_asr"],
        "prayer_maghrib": d["prayer_maghrib"],
        "prayer_isha": d["prayer_isha"],
        "volume": d["volume"],
        "reciter": d["reciter"],
        "config_version": d["config_version"],
    }

def hello_payload(d, pid=None):
    out = {
        "config_version": d["config_version"],
        "volume": d["volume"],
        "reciter": d["reciter"],
        "content_url": d["content_url"],
        "timezone": d["timezone"],
        "latitude": d["latitude"],
        "longitude": d["longitude"],
        "method": d["method"],
        "asr": d["asr"],
        "high_lat": d["high_lat"],
        "adj_fajr": d["adj_fajr"],
        "adj_sunrise": d["adj_sunrise"],
        "adj_dhuhr": d["adj_dhuhr"],
        "adj_asr": d["adj_asr"],
        "adj_maghrib": d["adj_maghrib"],
        "adj_isha": d["adj_isha"],
        "prayer_fajr": 1 if d["prayer_fajr"] else 0,
        "prayer_dhuhr": 1 if d["prayer_dhuhr"] else 0,
        "prayer_asr": 1 if d["prayer_asr"] else 0,
        "prayer_maghrib": 1 if d["prayer_maghrib"] else 0,
        "prayer_isha": 1 if d["prayer_isha"] else 0,
        "pro": 0,
        "pro_features": [],
        "linked": 0,
        "plan": "free",
        "claim_code": "",
        "claim_url": "",
        "subscribe_url": "",
        "companion_version": 0,
        "phone_epoch": 0,          # [FIX-B4] app clock fallback when NTP blocked
        "utc_offset_min": None,
        "prayer_mode": "auto",     # [FIX-B5]
    }
    if pid and app_db and app_db.available():
        try:
            from user_app import device_has_pro
            import companion as companion_mod
            from tz_posix import to_posix
            pro = device_has_pro(pid)
            plan = app_db.plan_row()
            out["pro"] = 1 if pro else 0
            out["pro_features"] = plan.get("pro_features") or ["ai", "hadith", "qa"]
            out["plan"] = "pro" if pro else "free"
            out["companion_version"] = companion_mod.version_of(pid)
            try:
                comp = companion_mod.load_raw(pid)
                prayers = comp.get("prayers") or {}
                for name, key in (
                    ("fajr", "prayer_fajr"), ("dhuhr", "prayer_dhuhr"), ("asr", "prayer_asr"),
                    ("maghrib", "prayer_maghrib"), ("isha", "prayer_isha"),
                ):
                    block = prayers.get(name) or {}
                    if "on" in block:
                        out[key] = 1 if block.get("on") else 0
                    if block.get("adj") is not None:
                        out[f"adj_{name}"] = int(block.get("adj") or 0)
            except Exception:
                pass
            # Short Pro subscribe QR (≤53 bytes, GitHub Pages).
            out["subscribe_url"] = f"{app_db.site_url()}/?g=pro"
            row = app_db.execute(
                "SELECT owner_user_id FROM devices_meta WHERE product_id=%s", (pid,), fetch="one",
            )
            linked = bool(row and row[0])
            out["linked"] = 1 if linked else 0
            # Prefer owner location / prayer settings from Neon when present.
            meta = app_db.execute(
                "SELECT settings_json FROM devices_meta WHERE product_id=%s", (pid,), fetch="one",
            )
            if meta and meta[0]:
                try:
                    sj = json.loads(meta[0] or "{}")
                    for src, dst in (
                        ("latitude", "latitude"), ("longitude", "longitude"),
                        ("method", "method"),
                        ("asr", "asr"), ("high_lat", "high_lat"),
                        ("content_url", "content_url"),
                    ):
                        if sj.get(src) not in (None, ""):
                            out[dst] = sj[src]
                    # [FIX-B3/B4] always emit POSIX TZ + optional phone clock
                    off = sj.get("utc_offset_min")
                    try:
                        off_i = int(off) if off is not None and str(off).strip() != "" else None
                    except (TypeError, ValueError):
                        off_i = None
                    # offset minutes always win (DST-correct); never send IANA to device
                    if off_i is not None:
                        out["timezone"] = to_posix("", off_i)
                    elif sj.get("timezone") not in (None, ""):
                        out["timezone"] = to_posix(str(sj.get("timezone")), None)
                    if off_i is not None:
                        out["utc_offset_min"] = off_i
                    pe = sj.get("phone_epoch")
                    try:
                        pe_i = int(pe) if pe is not None else 0
                    except (TypeError, ValueError):
                        pe_i = 0
                    if pe_i > 1700000000:
                        out["phone_epoch"] = pe_i
                    if sj.get("prayer_mode") in ("auto", "manual"):
                        out["prayer_mode"] = sj["prayer_mode"]
                    if "volume" in sj and sj["volume"] is not None:
                        out["volume"] = sj["volume"]
                    if "reciter" in sj and sj["reciter"] is not None:
                        out["reciter"] = sj["reciter"]
                except Exception:
                    pass
            if row and not row[0]:
                # Reuse a still-valid temp claim so the on-device QR stays stable.
                existing = app_db.execute(
                    """SELECT code_plain FROM device_temp_claims
                       WHERE product_id=%s AND expires_at > NOW()""",
                    (pid,), fetch="one",
                )
                if existing and existing[0]:
                    code = existing[0]
                else:
                    code = app_db.new_claim_code()
                    app_db.execute(
                        """INSERT INTO device_temp_claims (product_id, code_hash, code_plain, expires_at)
                           VALUES (%s,%s,%s,NOW()+INTERVAL '10 minutes')
                           ON CONFLICT (product_id) DO UPDATE
                           SET code_hash=EXCLUDED.code_hash, code_plain=EXCLUDED.code_plain,
                               expires_at=EXCLUDED.expires_at""",
                        (pid, app_db.hashlib_sha(code), code),
                    )
                out["claim_code"] = code
                out["claim_url"] = app_db.claim_qr_url(code)
        except Exception:
            app.logger.exception("hello pro/claim enrich failed")
    return out

_boot = load()
data = {
    "key": _boot.get("key", ""),
    "settings": _boot.get("settings", {**SETTINGS}),
    "devices": _boot.get("devices", {}),
}
last_seen = dict(_boot.get("last_seen") or {})
# Migrate in a daemon thread so gunicorn can bind $PORT immediately.
# A synchronous Neon migrate was timing out Render ("No open ports detected").
_boot_for_migrate = _boot
del _boot

def _run_startup_migrate():
    try:
        if app_db and app_db.available():
            app_db.migrate(_boot_for_migrate)
    except Exception as ex:
        try:
            from db import DatabaseUnavailable, _safe_db_log
            if not isinstance(ex, DatabaseUnavailable):
                _safe_db_log(ex)
        except Exception:
            pass
        try:
            app.logger.error(
                "database migrate failed at startup — DB routes will return Database unavailable, try again"
            )
        except Exception:
            pass

threading.Thread(target=_run_startup_migrate, name="db-migrate", daemon=True).start()
lock = threading.Lock()
hits, audio_store = {}, {}

if user_app is not None:
    def _sync_device_name(pid, name):
        with lock:
            reload()
            if pid in data["devices"]:
                data["devices"][pid]["name"] = name
                save()
    user_app.set_device_name_sync(_sync_device_name)

def too_many(key, limit, seconds):
    now = time.time()
    recent = [t for t in hits.get(key, []) if now - t < seconds]
    hits[key] = recent + [now]
    return len(recent) >= limit

def error(message, code):
    return jsonify(error=message), code


try:
    from db import DatabaseUnavailable as _DatabaseUnavailable

    @app.errorhandler(_DatabaseUnavailable)
    def _db_unavailable(ex):
        return error(str(ex) or "Database unavailable, try again", 503)
except Exception:
    pass


# ---------- OpenAI ----------
class AIError(Exception):
    pass

def openai(path, **kw):
    if not data["key"]:
        raise AIError("No API key saved")
    key = fernet.decrypt(data["key"].encode()).decode()
    last_err = "OpenAI unreachable"
    for attempt in range(8):
        try:
            r = requests.post("https://api.openai.com/v1" + path, timeout=60,
                              headers={"Authorization": "Bearer " + key}, **kw)
        except requests.RequestException:
            if attempt == 7:
                raise AIError("OpenAI unreachable")
            time.sleep(1 + attempt)
            continue
        if r.status_code == 429:
            last_err = "No credit or busy"
            app.logger.warning("OpenAI rate limit %s attempt %s", path, attempt + 1)
            time.sleep(min(45, 2 ** attempt))
            continue
        if not r.ok:
            app.logger.warning("OpenAI %s %s %s", path, r.status_code, r.text[:300])
            raise AIError({401: "Wrong API key", 429: "No credit or busy"}.get(
                r.status_code, f"OpenAI error {r.status_code}"))
        return r
    raise AIError(last_err)

def _limit_words(text: str, n: int = 60) -> str:
    words = (text or "").split()
    if len(words) <= n:
        return (text or "").strip()
    return " ".join(words[:n]).rstrip(".,;:") + "."


def chat(text):
    s = data["settings"]
    body = openai("/responses", json={"model": s["chat_model"], "instructions": s["instructions"],
                                      "input": text, "max_output_tokens": 120, "store": False}).json()
    answer = "".join(p.get("text", "") for item in body.get("output", []) if item.get("type") == "message"
                     for p in item.get("content", []) if p.get("type") == "output_text").strip()
    if not answer:
        raise AIError("No answer")
    return _limit_words(answer, 60)

def tts(text):
    s = data["settings"]
    return openai("/audio/speech", json={"model": s["tts_model"], "voice": s["voice"],
                                         "input": text, "response_format": "mp3"}).content

@app.errorhandler(AIError)
def ai_failed(e):
    return error(str(e), 502)

@app.get("/")
def home():
    # User app is on GitHub Pages; API root stays JSON for devices/health checks.
    app_url = (os.getenv("APP_URL") or "https://buxinelectronics-art.github.io/Ruju/app").rstrip("/")
    if request.accept_mimetypes.best_match(["text/html", "application/json"]) == "text/html":
        return redirect(app_url + "/")
    return jsonify(ok=True, app=app_url + "/")


@app.get("/api/health")
@app.get("/health")
def api_health():
    """Liveness only — no database, no GitHub, no secrets. Safe for Render health checks."""
    return jsonify(ok=True, ext=dict(_EXT_STATUS), fw_hint="9.2.1")


@app.post("/api/admin/publish-all")
def admin_publish_all():
    """Publish azkar/dua/names (+ seed) lists to GitHub Pages from the database."""
    try:
        import pages_publish as pp
    except Exception as ex:
        return error(f"Publish module missing: {ex}", 503)
    result = pp.publish_all_from_db(app_db)
    if result.get("ok"):
        return jsonify(**result, message=result.get("message") or "Published to GitHub")
    return jsonify(**result), 400 if result.get("error") else 200


@app.get("/api/media/proxy")
def media_proxy():
    """Stream a verified HTTPS MP3 for Admin/App <audio> preview (follows redirects)."""
    url = str(request.args.get("url") or "").strip()
    if not url:
        return error("url required", 400)
    try:
        from storage.link_fetch import assert_safe_url
        from storage.base import StorageError
    except Exception as ex:
        return error(f"Proxy unavailable: {ex}", 503)
    try:
        current = assert_safe_url(url)
    except Exception as ex:
        return error(str(ex), 400)
    try:
        r = requests.get(
            current,
            timeout=40,
            stream=True,
            allow_redirects=True,
            headers={"User-Agent": "RujuMediaProxy/1.0", "Accept": "*/*"},
        )
    except Exception as ex:
        return error(f"Could not fetch audio: {ex}", 502)
    if r.status_code not in (200, 206):
        r.close()
        return error(f"Upstream HTTP {r.status_code}", 502)
    ctype = (r.headers.get("Content-Type") or "audio/mpeg").split(";")[0].strip()
    if "text/html" in ctype or "application/json" in ctype:
        r.close()
        return error("Upstream is not audio", 400)

    def generate():
        try:
            for chunk in r.iter_content(64 * 1024):
                if chunk:
                    yield chunk
        finally:
            r.close()

    resp = Response(generate(), status=200, mimetype=ctype or "audio/mpeg")
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Cache-Control"] = "public, max-age=3600"
    resp.headers["Accept-Ranges"] = "none"
    return resp

# ---------- admin dashboard ----------
@app.before_request
def admin_login():
    # CORS preflight must return 2xx (not 404/401) or the browser shows "Failed to fetch".
    if request.method == "OPTIONS" and request.path.startswith("/api/"):
        return ("", 204)
    # Songs uploads may be up to 10 MB; Excel previews up to 20 MB; else 8 MB.
    if request.path.startswith("/api/admin/songs"):
        app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024 + 256 * 1024
    elif request.path.startswith("/api/admin/azkar/import") or request.path.startswith("/api/admin/azkar/bulk"):
        app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024 + 256 * 1024
    elif "/preview" in request.path and (
        request.path.startswith("/api/admin/qa") or request.path.startswith("/api/admin/hadith")
    ):
        app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024 + 256 * 1024
    else:
        app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
    if request.path.startswith("/api/admin") and request.method != "OPTIONS":
        who = "login:" + str(request.remote_addr)
        if len([t for t in hits.get(who, []) if time.time() - t < 300]) >= 10:
            return error("Too many wrong passwords. Wait 5 minutes.", 429)
        if not hmac.compare_digest(request.headers.get("X-Admin-Password", "").encode(), ADMIN_PASSWORD.encode()):
            too_many(who, 10, 300)
            return error("Wrong password", 401)

@app.errorhandler(413)
def too_large(_e):
    return error("File is too large for this route", 413)

def body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}

@app.get("/api/admin")
def dashboard():
    with lock:
        try:
            flush_last_seen()
        except Exception:
            app.logger.exception("flush_last_seen failed")
        reload()
        devices = [device_public(i, d) for i, d in data["devices"].items()]
        payload = dict(
            has_key=bool(data["key"]),
            settings=data["settings"],
            devices=devices,
            methods=list(METHODS),
            asr_options=list(ASR_OPTIONS),
            high_lat=list(HIGH_LAT),
        )
    return jsonify(payload)

@app.post("/api/admin/config")
def configure():
    d = body()
    with lock:
        reload()
        key = str(d.get("api_key", "")).strip()
        if key:
            data["key"] = fernet.encrypt(key.encode()).decode()     # never sent back
        for name in SETTINGS:
            value = str(d.get(name, "")).strip()
            if value:
                data["settings"][name] = value[:4000]
        save()
    return jsonify(ok=True)

def _encrypt_device_token(token: str) -> str:
    return fernet.encrypt(token.encode()).decode()


def _decrypt_device_token(token_enc):
    if not token_enc:
        return None
    try:
        return fernet.decrypt(token_enc.encode()).decode()
    except Exception:
        return None


def _store_device_token(pid, token, name=None):
    """Persist hash + encrypted token in JSON store and Neon (admin can re-copy later)."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    token_enc = _encrypt_device_token(token)
    with lock:
        reload()
        if pid not in data["devices"]:
            return False, "Unknown device"
        if name is not None:
            data["devices"][pid]["name"] = name
        data["devices"][pid]["hash"] = token_hash
        data["devices"][pid]["token_enc"] = token_enc
        data["devices"][pid] = normalize_device(data["devices"][pid])
        save()
    if app_db and app_db.available():
        try:
            app_db.execute(
                """UPDATE devices_meta SET token_hash=%s, token_enc=%s WHERE product_id=%s""",
                (token_hash, token_enc, pid),
            )
        except Exception:
            try:
                app_db.execute(
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS token_enc TEXT NOT NULL DEFAULT ''"
                )
                app_db.execute(
                    """UPDATE devices_meta SET token_hash=%s, token_enc=%s WHERE product_id=%s""",
                    (token_hash, token_enc, pid),
                )
            except Exception:
                app.logger.exception("token_enc persist failed")
    return True, None


@app.post("/api/admin/devices")
def add_device():
    name = str(body().get("name", "")).strip()[:60]
    if not name:
        return error("Enter a device name", 400)
    pid, token = "QP-" + secrets.token_hex(4).upper(), secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    token_enc = _encrypt_device_token(token)
    with lock:
        reload()
        data["devices"][pid] = normalize_device({
            **DEVICE_DEFAULTS,
            "name": name,
            "hash": token_hash,
        })
        data["devices"][pid]["hash"] = token_hash
        data["devices"][pid]["token_enc"] = token_enc
        save()
    claim = ""
    claim_url = ""
    sticker = ""
    sticker_url = ""
    wifi_qr = "WIFI:S:Quran Player;T:nopass;;"
    if app_db and app_db.available():
        try:
            claim = app_db.new_claim_code()
            sticker = app_db.new_sticker_code()
            settings = {k: v for k, v in DEVICE_DEFAULTS.items()}
            app_db.execute(
                """INSERT INTO devices_meta
                   (product_id, name, token_hash, token_enc, claim_code_hash, claim_code_hint,
                    settings_json, sticker_code_hash, sticker_code_plain)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (product_id) DO UPDATE SET
                     name=EXCLUDED.name, token_hash=EXCLUDED.token_hash,
                     token_enc=EXCLUDED.token_enc,
                     claim_code_hash=EXCLUDED.claim_code_hash, claim_code_hint=EXCLUDED.claim_code_hint,
                     sticker_code_hash=COALESCE(NULLIF(devices_meta.sticker_code_hash,''), EXCLUDED.sticker_code_hash),
                     sticker_code_plain=COALESCE(NULLIF(devices_meta.sticker_code_plain,''), EXCLUDED.sticker_code_plain)""",
                (pid, name, token_hash, token_enc, app_db.hashlib_sha(claim), claim[:4] + "…",
                 json.dumps(settings), app_db.hashlib_sha(sticker), sticker),
            )
            claim_url = app_db.claim_qr_url(claim)
            sticker_url = app_db.sticker_qr_url(sticker)
            wifi_qr = app_db.wifi_setup_qr_payload()
            app_db.audit("admin", "add_device", pid)
        except Exception:
            app.logger.exception("devices_meta insert failed")
            try:
                for stmt in (
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS token_enc TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS sticker_code_hash TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS sticker_code_plain TEXT NOT NULL DEFAULT ''",
                ):
                    app_db.execute(stmt)
            except Exception:
                pass
    return jsonify(
        product_id=pid, token=token, claim_code=claim, claim_url=claim_url, qr_text=claim_url,
        sticker_code=sticker, sticker_url=sticker_url, wifi_qr=wifi_qr,
    )


@app.get("/api/admin/devices/<pid>/credentials")
def device_credentials(pid):
    """Admin-only: Product ID + Device Token for Arduino paste (token stays available)."""
    token = None
    with lock:
        reload()
        if pid not in data["devices"]:
            return error("Unknown device", 404)
        enc = data["devices"][pid].get("token_enc") or ""
        token = _decrypt_device_token(enc)
    if not token and app_db and app_db.available():
        try:
            row = app_db.execute(
                "SELECT token_enc FROM devices_meta WHERE product_id=%s", (pid,), fetch="one",
            )
            if row and row[0]:
                token = _decrypt_device_token(row[0])
                if token:
                    with lock:
                        reload()
                        if pid in data["devices"]:
                            data["devices"][pid]["token_enc"] = row[0]
                            save()
        except Exception:
            app.logger.exception("credentials db read failed")
    return jsonify(
        product_id=pid,
        token=token or "",
        has_token=bool(token),
        arduino=(
            f'#define PRODUCT_ID   "{pid}"\n#define DEVICE_TOKEN "{token}"'
            if token else f'#define PRODUCT_ID   "{pid}"\n#define DEVICE_TOKEN "PASTE_DEVICE_TOKEN_HERE"'
        ),
    )


@app.post("/api/admin/devices/<pid>/credentials")
def device_credentials_set(pid):
    """Save a pasted token (legacy devices) or regenerate a new one."""
    d = body()
    regenerate = bool(d.get("regenerate"))
    pasted = str(d.get("token") or "").strip()
    with lock:
        reload()
        if pid not in data["devices"]:
            return error("Unknown device", 404)
    if regenerate:
        token = secrets.token_urlsafe(32)
    elif pasted:
        if len(pasted) < 16 or len(pasted) > 200:
            return error("Token looks invalid", 400)
        token = pasted
    else:
        return error("Provide token or regenerate=true", 400)
    ok, err = _store_device_token(pid, token)
    if not ok:
        return error(err or "Failed", 400)
    if app_db and app_db.available():
        try:
            app_db.audit("admin", "device_credentials_set", pid)
        except Exception:
            pass
    return jsonify(ok=True, product_id=pid, token=token, has_token=True,
                   arduino=f'#define PRODUCT_ID   "{pid}"\n#define DEVICE_TOKEN "{token}"')


def _ensure_sticker(pid: str, *, replace: bool = False) -> dict:
    """Return sticker fields; create if missing. Never returns device token."""
    if not app_db or not app_db.available():
        return {
            "product_id": pid,
            "wifi_qr": "WIFI:S:Quran Player;T:nopass;;",
            "wifi_label": "1. Scan to connect Wi-Fi",
            "sticker_code": "",
            "sticker_url": "",
            "app_label": "2. Scan to open app",
        }
    try:
        app_db.execute(
            "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS sticker_code_hash TEXT NOT NULL DEFAULT ''"
        )
        app_db.execute(
            "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS sticker_code_plain TEXT NOT NULL DEFAULT ''"
        )
    except Exception:
        pass
    row = app_db.execute(
        "SELECT sticker_code_plain, owner_user_id FROM devices_meta WHERE product_id=%s",
        (pid,), fetch="one",
    )
    if not row:
        return {"product_id": pid, "error": "Unknown device"}
    code = (row[0] or "").strip().upper()
    if replace or not code:
        code = app_db.new_sticker_code()
        app_db.execute(
            """UPDATE devices_meta SET sticker_code_hash=%s, sticker_code_plain=%s
               WHERE product_id=%s""",
            (app_db.hashlib_sha(code), code, pid),
        )
        app_db.audit("admin", "sticker_replace" if replace else "sticker_create", pid)
    return {
        "product_id": pid,
        "wifi_qr": app_db.wifi_setup_qr_payload(),
        "wifi_hint": "Use when the device shows Wi-Fi Setup. If the page does not open, go to 192.168.4.1",
        "wifi_label": "1. Scan to connect Wi-Fi",
        "sticker_code": code,
        "sticker_url": app_db.sticker_qr_url(code),
        "app_label": "2. Scan to open app",
        "linked": bool(row[1]),
    }


@app.get("/api/admin/devices/<pid>/stickers")
def device_stickers(pid):
    """Admin-only sticker payloads (no DEVICE_TOKEN)."""
    with lock:
        reload()
        if pid not in data["devices"]:
            return error("Unknown device", 404)
    out = _ensure_sticker(pid, replace=False)
    if out.get("error"):
        return error(out["error"], 404)
    return jsonify(out)


@app.post("/api/admin/devices/<pid>/stickers/replace")
def device_stickers_replace(pid):
    """Admin replaces a leaked permanent sticker code."""
    with lock:
        reload()
        if pid not in data["devices"]:
            return error("Unknown device", 404)
    out = _ensure_sticker(pid, replace=True)
    return jsonify(ok=True, **out)


@app.post("/api/admin/devices/stickers/batch")
def device_stickers_batch():
    """Admin: stickers for many product IDs (print sheet). No tokens."""
    d = body()
    ids = d.get("product_ids") or d.get("ids") or []
    if not isinstance(ids, list) or not ids:
        return error("Provide product_ids[]", 400)
    items = []
    for raw in ids[:100]:
        pid = str(raw or "").strip().upper()
        if not pid:
            continue
        with lock:
            reload()
            if pid not in data["devices"]:
                continue
        items.append(_ensure_sticker(pid, replace=False))
    return jsonify(items=items, wifi_qr="WIFI:S:Quran Player;T:nopass;;")


@app.post("/api/admin/devices/<pid>/settings")
def device_settings(pid):
    cleaned, err = validate_device_settings(body())
    if err:
        return error(err, 400)
    with lock:
        reload()
        if pid not in data["devices"]:
            return error("Unknown device", 404)
        dev = data["devices"][pid]
        for key, value in cleaned.items():
            dev[key] = value
        dev["config_version"] = int(dev.get("config_version", 1)) + 1
        data["devices"][pid] = normalize_device(dev)
        save()
        out = device_public(pid, data["devices"][pid])
    return jsonify(ok=True, device=out)

@app.delete("/api/admin/devices/<pid>")
def remove_device(pid):
    with lock:
        reload()
        existed = data["devices"].pop(pid, None) is not None
        last_seen.pop(pid, None)
        save()
    if not existed:
        return error("Unknown device", 404)
    return jsonify(ok=True)

@app.post("/api/admin/test")
def test_chat():
    text = str(body().get("text", "")).strip()[:300]
    return jsonify(answer=chat(text)) if text else error("Type something", 400)

@app.post("/api/admin/speak")
def test_speak():
    text = str(body().get("text", "")).strip()[:900]
    return Response(tts(text), mimetype="audio/mpeg") if text else error("Type something", 400)

# ---------- GitHub Pages content (docs/ only) ----------
import github_ops as gh
import storage
from storage.base import StorageError

publish_jobs = {}
publish_lock = threading.Lock()

def need_github():
    if not gh.configured():
        return error("Set GITHUB_TOKEN, GITHUB_REPO and GITHUB_BRANCH on Render", 503)
    return None

def _audio_provider(form_or_body=None):
    raw = ""
    if form_or_body is not None:
        if hasattr(form_or_body, "get"):
            raw = form_or_body.get("provider") or form_or_body.get("audio_provider") or ""
        elif isinstance(form_or_body, dict):
            raw = form_or_body.get("provider") or form_or_body.get("audio_provider") or ""
    try:
        return storage.resolve_provider(str(raw), data.get("settings"))
    except StorageError as ex:
        raise ValueError(str(ex)) from ex

def _ingest_audio(*, file_storage=None, link: str = "", provider: str,
                  docs_rel: str, object_key: str,
                  max_bytes: int = 5 * 1024 * 1024, max_kbps: int | None = None):
    """Upload a file to a provider, or validate a pasted HTTPS MP3 link."""
    link = (link or "").strip()
    if link:
        return storage.register_link(link, max_kbps=max_kbps)
    if not file_storage:
        raise StorageError("Choose an MP3 file or paste an HTTPS audio link")
    raw = file_storage.read()
    return storage.upload_bytes(
        raw, provider=provider, docs_rel=docs_rel, object_key=object_key,
        max_bytes=max_bytes, max_kbps=max_kbps,
    )

@app.get("/api/admin/storage")
def storage_status():
    from storage.base import PROVIDERS
    return jsonify(
        default=storage.default_provider(data.get("settings")),
        providers=storage.providers_status(),
        options=list(PROVIDERS),
    )

@app.post("/api/admin/storage")
def storage_set_default():
    from storage.base import PROVIDERS
    provider = str(body().get("audio_provider") or body().get("provider") or "").strip().lower()
    if provider not in PROVIDERS:
        return error("audio_provider must be github, cloudinary, or s3", 400)
    with lock:
        reload()
        data["settings"]["audio_provider"] = provider
        save()
    return jsonify(ok=True, default=provider)

@app.post("/api/admin/storage/test")
def storage_test():
    provider = str(body().get("provider") or "").strip().lower()
    try:
        result = storage.test_provider(provider)
    except StorageError as ex:
        return error(str(ex), 400)
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(result)

@app.get("/api/admin/content/adhan")
def adhan_status():
    if (e := need_github()):
        return e
    try:
        media = storage.load_media()
    except Exception as ex:
        return error(str(ex), 502)
    out = {}
    for kind, name in (("adhan", "adhan.mp3"), ("fajr", "fajr.mp3")):
        path = "website/docs/adhan/" + name
        try:
            info = gh.get_file(path)
        except Exception as ex:
            return error(str(ex), 502)
        entry = (media.get("adhan") or {}).get(kind) or {}
        play = storage.public_play_url(entry, f"adhan/{name}", int(media.get("version") or 0))
        out[name] = {
            "path": path,
            "present": bool(info) or bool(entry.get("url")),
            "size": entry.get("size") or (info or {}).get("size", 0),
            "sha": ((info or {}).get("sha") or "")[:12],
            "url": play,
            "source": entry.get("provider") or ("github" if info else ""),
            "key": entry.get("key") or "",
            "github_file": bool(info),
        }
    return jsonify(files=out, media_version=media.get("version", 0),
                   default_provider=storage.default_provider(data.get("settings")))

@app.post("/api/admin/content/adhan")
def adhan_upload():
    if (e := need_github()):
        return e
    kind = str(request.form.get("kind", "")).strip().lower()
    if kind not in ("adhan", "fajr"):
        return error("kind must be adhan or fajr", 400)
    try:
        provider = _audio_provider(request.form)
        old = storage.load_media()
        old_entry = (old.get("adhan") or {}).get(kind)
        stored = _ingest_audio(
            file_storage=request.files.get("file"),
            link=str(request.form.get("link", "")),
            provider=provider,
            docs_rel=f"adhan/{kind}.mp3",
            object_key=storage.object_key_for("adhan", f"{kind}.mp3"),
            max_bytes=5 * 1024 * 1024,
            max_kbps=None,
        )
        media = dict(old)
        adhan = dict(media.get("adhan") or {})
        adhan[kind] = storage.entry_from_stored(stored)
        media["adhan"] = adhan
        storage.save_media(media, f"Update adhan/{kind} audio source")
    except (StorageError, ValueError) as ex:
        return error(str(ex), 400)
    except Exception as ex:
        return error(str(ex), 502)
    if old_entry and (old_entry.get("key") != stored.key or old_entry.get("provider") != stored.provider):
        try:
            storage.delete_stored(old_entry)
        except Exception:
            app.logger.exception("adhan old delete failed")
    return jsonify(ok=True, kind=kind, source=stored.meta(), media_version=media.get("version"))

SALAWAT_MP3_MAX = 150 * 1024


def _salawat_voice_url(idx: dict, vid: str) -> str | None:
    if not vid:
        return None
    entry = (idx.get("voices") or {}).get(vid) or {}
    ver = int(idx.get("version") or 0)
    return storage.public_play_url(entry, f"salawat/{vid}.mp3", ver)


@app.get("/api/admin/content/salawat")
def salawat_status():
    if (e := need_github()):
        return e
    try:
        idx = gh.load_salawat_index()
    except Exception as ex:
        return error(str(ex), 502)
    voices = []
    default_id = str(idx.get("default") or "")
    for vid, entry in sorted((idx.get("voices") or {}).items()):
        if not isinstance(entry, dict):
            continue
        path = f"website/docs/salawat/{vid}.mp3"
        try:
            info = gh.get_file(path)
        except Exception:
            info = None
        play = _salawat_voice_url(idx, vid)
        voices.append({
            "id": vid,
            "default": vid == default_id,
            "path": path,
            "present": bool(info) or bool(entry.get("url")),
            "size": entry.get("size") or (info or {}).get("size", 0),
            "sha": ((info or {}).get("sha") or "")[:12],
            "url": play,
            "source": entry.get("provider") or ("github" if info else ""),
            "key": entry.get("key") or "",
        })
    return jsonify(
        index=idx,
        voices=voices,
        default=default_id,
        media_version=idx.get("version", 1),
        default_provider=storage.default_provider(data.get("settings")),
    )


@app.post("/api/admin/content/salawat")
def salawat_upload():
    """Single Salawat clip — fixed id \"salawat\". Publish MP3 to GitHub before salawat.json."""
    if (e := need_github()):
        return e
    # Keep one audio only. Accept legacy id/kind but always store as "salawat".
    vid = "salawat"
    docs_rel = f"salawat/{vid}.mp3"
    max_kb = SALAWAT_MP3_MAX // 1024
    try:
        idx = gh.load_salawat_index()
        old_voices = dict(idx.get("voices") or {})
        old_entry = old_voices.get(vid)
        link = str(request.form.get("link", "")).strip()
        # Device reads from GitHub Pages — force file uploads onto github.
        if link:
            stored = _ingest_audio(
                file_storage=None,
                link=link,
                provider="github",
                docs_rel=docs_rel,
                object_key=storage.object_key_for("salawat", f"{vid}.mp3"),
                max_bytes=SALAWAT_MP3_MAX,
                max_kbps=None,
            )
        else:
            stored = _ingest_audio(
                file_storage=request.files.get("file"),
                link="",
                provider="github",
                docs_rel=docs_rel,
                object_key=storage.object_key_for("salawat", f"{vid}.mp3"),
                max_bytes=SALAWAT_MP3_MAX,
                max_kbps=None,
            )
            # Confirm the MP3 is actually in the repo before touching salawat.json.
            raw = gh.get_file_bytes(f"website/docs/{docs_rel}")
            if not raw or len(raw) < 64 or not gh.looks_like_mp3(raw):
                raise StorageError(
                    f"Salawat MP3 did not publish to GitHub (allowed max {max_kb} KB)."
                )
        entry = storage.entry_from_stored(stored)
        play = storage.public_play_url(entry, docs_rel, int(idx.get("version") or 0) + 1)
        if not play or not str(play).startswith("https://"):
            raise StorageError(
                f"Salawat public URL missing after upload (allowed max {max_kb} KB)."
            )
        # For pasted links, probe before writing json (uploads already verified in-repo).
        if link:
            from storage.link_fetch import probe_playable_mp3

            ok, err = probe_playable_mp3(play)
            if not ok:
                raise StorageError(
                    f"{err or 'Salawat audio not playable'}. Allowed max {max_kb} KB."
                )
        if entry.get("url") != play:
            entry = dict(entry)
            entry["url"] = play
        # Drop any older multi-voice entries so the index stays one clip.
        removed_others = []
        for oid, oentry in list(old_voices.items()):
            if oid == vid:
                continue
            removed_others.append((oid, oentry))
        idx["voices"] = {vid: entry}
        idx["default"] = vid
        gh.save_salawat_index(idx, "Set salawat audio")
        # Best-effort: remove old MP3 blobs from the repo for retired voice ids.
        if removed_others:
            changes = {f"website/docs/salawat/{oid}.mp3": None for oid, _ in removed_others}
            try:
                gh.atomic_update(changes, "Remove old salawat voices")
            except Exception:
                app.logger.exception("salawat old voice file cleanup failed")
            for _, oentry in removed_others:
                try:
                    storage.delete_stored(oentry)
                except Exception:
                    app.logger.exception("salawat old voice storage cleanup failed")
    except (StorageError, ValueError) as ex:
        return error(f"{ex} (Salawat max {max_kb} KB)", 400)
    except Exception as ex:
        return error(f"{ex} (Salawat max {max_kb} KB)", 502)
    if old_entry and (
        old_entry.get("key") != stored.key or old_entry.get("provider") != stored.provider
    ):
        try:
            storage.delete_stored(old_entry)
        except Exception:
            app.logger.exception("salawat old delete failed")
    return jsonify(ok=True, id=vid, source=stored.meta(), url=play, version=idx.get("version"))


@app.delete("/api/admin/content/salawat/<vid>")
def salawat_delete(vid):
    if (e := need_github()):
        return e
    vid = str(vid or "").strip().lower()
    if not gh.salawat_id_ok(vid):
        return error("Not found", 404)
    try:
        idx = gh.load_salawat_index()
        voices = dict(idx.get("voices") or {})
        removed = voices.pop(vid, None)
        if not removed:
            return error("Not found", 404)
        if str(idx.get("default") or "") == vid:
            idx["default"] = ""
        idx["voices"] = voices
        idx["version"] = int(idx.get("version") or 0) + 1
        raw = json.dumps(idx, ensure_ascii=True, separators=(",", ":")).encode()
        changes: dict[str, bytes | None] = {
            gh.SALAWAT_JSON: raw,
            f"website/docs/salawat/{vid}.mp3": None,
        }
        sha = gh.atomic_update(changes, f"Remove salawat {vid}")
        storage.delete_stored(removed)
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(ok=True, commit=sha, version=idx.get("version"))


@app.post("/api/admin/content/salawat/default")
def salawat_set_default():
    if (e := need_github()):
        return e
    vid = str((body() or {}).get("id") or "").strip().lower()
    if not vid:
        return error("id required", 400)
    if not gh.salawat_id_ok(vid):
        return error("invalid id", 400)
    try:
        idx = gh.load_salawat_index()
        if vid not in (idx.get("voices") or {}):
            return error("Voice not uploaded", 404)
        idx["default"] = vid
        gh.save_salawat_index(idx, f"Set default salawat {vid}")
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(ok=True, default=vid, version=idx.get("version"))


@app.get("/api/device/salawat/audio")
def device_salawat_audio():
    pid = device_id(persist_seen=False)
    if not pid:
        return error("Bad device login", 401)
    try:
        idx = gh.load_salawat_index()
    except Exception:
        return error("Salawat unavailable", 503)
    req_id = str(request.args.get("id") or "").strip().lower()
    voices = idx.get("voices") or {}
    default_id = str(idx.get("default") or "")
    # One clip: prefer explicit id, else default, else fixed "salawat".
    vid = req_id if req_id and req_id not in ("default",) else default_id
    if not vid or vid not in voices:
        vid = "salawat" if "salawat" in voices else (next(iter(voices), "") if voices else "")
    if not vid or vid not in voices:
        return error("Not found", 404)
    entry = idx["voices"][vid]
    url = _salawat_voice_url(idx, vid)
    if not url:
        return error("Not found", 404)
    if request.args.get("bin") == "1":
        path = f"website/docs/salawat/{vid}.mp3"
        raw = gh.get_file_bytes(path)
        if not raw and entry.get("url"):
            try:
                from storage.link_fetch import fetch_direct_mp3, assert_safe_url
                assert_safe_url(str(entry["url"]))
                raw = fetch_direct_mp3(str(entry["url"]))
            except Exception:
                raw = None
        if not raw:
            return redirect(url, code=302)
        if len(raw) > SALAWAT_MP3_MAX:
            return error("File too large", 413)
        return Response(raw, mimetype="audio/mpeg")
    return jsonify(url=url, id=vid, size=int(entry.get("size") or 0), version=int(idx.get("version") or 0))

@app.get("/api/admin/content/huruf")
def huruf_status():
    if (e := need_github()):
        return e
    try:
        media = storage.load_media()
    except Exception as ex:
        return error(str(ex), 502)
    huruf_map = media.get("huruf") or {}
    slots = []
    for i, name in enumerate(gh.HURUF_NAMES, start=1):
        stem = f"{i:02d}"
        path = f"website/docs/huruf/{stem}.mp3"
        try:
            info = gh.get_file(path)
        except Exception as ex:
            return error(str(ex), 502)
        entry = huruf_map.get(stem) or {}
        play = storage.public_play_url(entry, f"huruf/{stem}.mp3", int(media.get("version") or 0))
        slots.append({
            "n": i, "name": name, "path": path,
            "present": bool(info) or bool(entry.get("url")),
            "size": entry.get("size") or (info or {}).get("size", 0),
            "sha": ((info or {}).get("sha") or "")[:12],
            "url": play,
            "source": entry.get("provider") or ("github" if info else ""),
            "key": entry.get("key") or "",
        })
    return jsonify(slots=slots, media_version=media.get("version", 0),
                   default_provider=storage.default_provider(data.get("settings")))

@app.post("/api/admin/content/huruf")
def huruf_upload():
    if (e := need_github()):
        return e
    try:
        n = int(request.form.get("n", "0"))
    except ValueError:
        return error("n must be 1..28", 400)
    if n < 1 or n > 28:
        return error("n must be 1..28", 400)
    stem = f"{n:02d}"
    try:
        provider = _audio_provider(request.form)
        old = storage.load_media()
        old_entry = (old.get("huruf") or {}).get(stem)
        stored = _ingest_audio(
            file_storage=request.files.get("file"),
            link=str(request.form.get("link", "")),
            provider=provider,
            docs_rel=f"huruf/{stem}.mp3",
            object_key=storage.object_key_for("huruf", f"{stem}.mp3"),
            max_bytes=5 * 1024 * 1024,
            max_kbps=None,
        )
        media = dict(old)
        huruf = dict(media.get("huruf") or {})
        huruf[stem] = storage.entry_from_stored(stored)
        media["huruf"] = huruf
        storage.save_media(media, f"Update huruf/{stem} audio source")
    except (StorageError, ValueError) as ex:
        return error(str(ex), 400)
    except Exception as ex:
        return error(str(ex), 502)
    if old_entry and (old_entry.get("key") != stored.key or old_entry.get("provider") != stored.provider):
        try:
            storage.delete_stored(old_entry)
        except Exception:
            app.logger.exception("huruf old delete failed")
    return jsonify(ok=True, n=n, name=gh.HURUF_NAMES[n - 1], source=stored.meta(),
                   media_version=media.get("version"))

@app.post("/api/admin/content/huruf/links/preview")
def huruf_links_preview():
    """Parse bulk letter links without downloading (preview only)."""
    if (e := need_github()):
        return e
    text = str(body().get("text") or "")
    rows, errors = storage.parse_huruf_link_lines(text)
    return jsonify(ok=not errors, rows=rows, errors=errors, count=len(rows))

@app.post("/api/admin/content/huruf/links")
def huruf_links_save():
    """Verify each HTTPS MP3, then write all links into docs/media.json in one commit."""
    if (e := need_github()):
        return e
    d = body()
    text = str(d.get("text") or "")
    rows = d.get("rows")
    if isinstance(rows, list) and rows:
        from storage.link_fetch import assert_safe_url
        parsed = []
        errors = []
        for r in rows:
            try:
                n = int(r.get("n"))
                url = str(r.get("url") or "").strip()
                if n < 1 or n > 28:
                    errors.append(f"Bad letter number {n}")
                    continue
                assert_safe_url(url)
                parsed.append({"n": n, "id": f"{n:02d}", "name": gh.HURUF_NAMES[n - 1], "url": url})
            except Exception as ex:
                errors.append(str(ex))
        if errors:
            return error("; ".join(errors[:5]), 400)
        rows = parsed
    else:
        rows, errors = storage.parse_huruf_link_lines(text)
        if errors:
            return jsonify(ok=False, errors=errors), 400
    if not rows:
        return error("No links to save", 400)
    try:
        old = storage.load_media()
        huruf = dict(old.get("huruf") or {})
        verified = []
        for r in rows:
            stored = storage.register_link(r["url"], max_kbps=None)
            entry = storage.entry_from_stored(stored)
            huruf[r["id"]] = entry
            verified.append({"n": r["n"], "id": r["id"], "name": r["name"], "url": stored.url, "size": stored.size})
        media = dict(old)
        media["huruf"] = huruf
        # Publish list only after all links verified.
        sha = storage.save_media(media, f"Set Huruf audio links ({len(verified)} letters)")
    except StorageError as ex:
        return error(str(ex), 400)
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(ok=True, commit=sha, count=len(verified), rows=verified,
                   media_version=media.get("version"))

def _job_new(kind):
    jid = secrets.token_hex(8)
    with publish_lock:
        publish_jobs[jid] = {
            "kind": kind, "status": "running", "progress": "starting",
            "done": 0, "total": 0, "error": "", "ok": False,
        }
    return jid

def _job_set(jid, **kw):
    with publish_lock:
        if jid in publish_jobs:
            publish_jobs[jid].update(kw)

@app.get("/api/admin/jobs/<jid>")
def job_status(jid):
    with publish_lock:
        job = publish_jobs.get(jid)
    if not job:
        return error("Unknown job", 404)
    return jsonify(job)

def _pro_content_counts(kind: str) -> dict:
    out = {"db_items": 0, "db_with_mp3": 0, "pages_items": 0}
    if app_db and app_db.available():
        try:
            row = app_db.execute(
                "SELECT COUNT(*), COUNT(mp3) FROM pro_content WHERE kind=%s", (kind,), fetch="one",
            )
            if row:
                out["db_items"] = int(row[0] or 0)
                out["db_with_mp3"] = int(row[1] or 0)
        except Exception:
            pass
    try:
        if kind == "hadith":
            idx = gh.load_hadith_index() if gh else {}
            out["pages_items"] = int((idx or {}).get("count") or 0)
        elif kind == "qa":
            idx = gh.load_qa_index() if gh else {}
            topics = (idx or {}).get("topics") or []
            out["pages_items"] = sum(int(t.get("count") or 0) for t in topics)
    except Exception:
        pass
    return out


def _import_hadith_existing_job(jid):
    """Copy website/docs/hadith JSON+MP3 into pro_content — no TTS."""
    try:
        if not app_db or not app_db.available():
            raise RuntimeError("DATABASE_URL required")
        if not gh.configured():
            raise RuntimeError("Set GITHUB_TOKEN, GITHUB_REPO and GITHUB_BRANCH on Render")
        raw_idx = gh.get_file_bytes("website/docs/hadith/index.json")
        if not raw_idx:
            raise RuntimeError("website/docs/hadith/index.json missing")
        idx = json.loads(raw_idx.decode("utf-8"))
        items = idx.get("items") or []
        total = len(items)
        _job_set(jid, progress="importing hadith", total=total, done=0)
        meta = []
        for i, it in enumerate(items):
            num = int(it.get("number") or 0)
            if num <= 0:
                continue
            stem = f"{num:03d}"
            jpath = f"website/docs/hadith/{stem}.json"
            mpath = f"website/docs/hadith/{stem}.mp3"
            jraw = gh.get_file_bytes(jpath)
            if not jraw:
                continue
            obj = json.loads(jraw.decode("utf-8"))
            obj["url"] = f"/api/device/content/hadith/{stem}.mp3"
            mp3 = gh.get_file_bytes(mpath)
            body = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
            app_db.execute(
                """INSERT INTO pro_content (kind, item_key, json_body, mp3, updated_at)
                   VALUES ('hadith', %s, %s, %s, NOW())
                   ON CONFLICT (kind, item_key) DO UPDATE
                   SET json_body=EXCLUDED.json_body,
                       mp3=COALESCE(EXCLUDED.mp3, pro_content.mp3),
                       updated_at=NOW()""",
                (f"{stem}.json", body, mp3),
            )
            meta.append({"number": num, "title": obj.get("title") or it.get("title") or "", "file": stem})
            _job_set(jid, progress=f"imported {i + 1}/{total}", done=i + 1)
        version = int(time.time())
        index = {"version": version, "count": len(meta), "items": meta, "pro": True, "imported": True}
        app_db.execute(
            """INSERT INTO pro_content_index (kind, index_json, version, updated_at)
               VALUES ('hadith', %s, %s, NOW())
               ON CONFLICT (kind) DO UPDATE
               SET index_json=EXCLUDED.index_json, version=EXCLUDED.version, updated_at=NOW()""",
            (json.dumps(index), version),
        )
        note = "Public Pages files kept — remove only after you verify"
        if len(meta) == 0:
            note = "Imported 0 items — check website/docs/hadith/index.json and JSON files on GitHub"
        _job_set(jid, status="done", ok=True, progress="done", done=len(meta),
                 version=version, imported=len(meta), count=len(meta), note=note,
                 error=None if meta else "No hadith items imported")
    except Exception as ex:
        app.logger.exception("hadith import failed")
        _job_set(jid, status="error", error=str(ex), progress="failed")


def _import_qa_existing_job(jid):
    """Copy website/docs/qa JSON+MP3 into pro_content — no TTS."""
    try:
        if not app_db or not app_db.available():
            raise RuntimeError("DATABASE_URL required")
        if not gh.configured():
            raise RuntimeError("Set GITHUB_TOKEN, GITHUB_REPO and GITHUB_BRANCH on Render")
        raw_idx = gh.get_file_bytes("website/docs/qa/index.json")
        if not raw_idx:
            raise RuntimeError("website/docs/qa/index.json missing")
        idx = json.loads(raw_idx.decode("utf-8"))
        topics = idx.get("topics") or []
        total = sum(int(t.get("count") or 0) for t in topics)
        _job_set(jid, progress="importing qa", total=max(total, 1), done=0)
        done = 0
        out_topics = []
        for t in topics:
            tid = str(t.get("id") or "").strip()
            if not tid:
                continue
            count = int(t.get("count") or 0)
            kept = 0
            for n in range(1, count + 1):
                stem = f"{n:03d}"
                jpath = f"website/docs/qa/{tid}/{stem}.json"
                mpath = f"website/docs/qa/{tid}/{stem}.mp3"
                jraw = gh.get_file_bytes(jpath)
                if not jraw:
                    continue
                obj = json.loads(jraw.decode("utf-8"))
                obj["url"] = f"/api/device/content/qa/{tid}/{stem}.mp3"
                mp3 = gh.get_file_bytes(mpath)
                body = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
                key = f"{tid}/{stem}.json"
                app_db.execute(
                    """INSERT INTO pro_content (kind, item_key, json_body, mp3, updated_at)
                       VALUES ('qa', %s, %s, %s, NOW())
                       ON CONFLICT (kind, item_key) DO UPDATE
                       SET json_body=EXCLUDED.json_body,
                           mp3=COALESCE(EXCLUDED.mp3, pro_content.mp3),
                           updated_at=NOW()""",
                    (key, body, mp3),
                )
                kept += 1
                done += 1
                _job_set(jid, progress=f"imported {done}/{total}", done=done)
            if kept:
                out_topics.append({"id": tid, "name": t.get("name") or tid, "count": kept})
        version = int(time.time())
        index = {"version": version, "topics": out_topics, "pro": True, "imported": True}
        app_db.execute(
            """INSERT INTO pro_content_index (kind, index_json, version, updated_at)
               VALUES ('qa', %s, %s, NOW())
               ON CONFLICT (kind) DO UPDATE
               SET index_json=EXCLUDED.index_json, version=EXCLUDED.version, updated_at=NOW()""",
            (json.dumps(index), version),
        )
        _job_set(jid, status="done", ok=True, progress="done", done=done,
                 version=version, imported=done, note="Public Pages files kept — remove only after you verify")
    except Exception as ex:
        app.logger.exception("qa import failed")
        _job_set(jid, status="error", error=str(ex), progress="failed")


@app.get("/api/admin/hadith")
def hadith_list():
    counts = _pro_content_counts("hadith")
    if app_db and app_db.available():
        try:
            row = app_db.execute(
                "SELECT index_json FROM pro_content_index WHERE kind='hadith'", fetch="one",
            )
            if row:
                return jsonify(index=json.loads(row[0]), counts=counts)
        except Exception:
            app.logger.exception("hadith index load failed")
    if (e := need_github()):
        return e
    try:
        idx = gh.load_hadith_index()
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(index=idx, counts=counts)


@app.post("/api/admin/hadith/import-existing")
def hadith_import_existing():
    """Import existing docs/hadith JSON+MP3 into Neon. No TTS. Does not delete Pages files."""
    if not app_db or not app_db.available():
        return error("DATABASE_URL required", 503)
    if (e := need_github()):
        return e
    jid = _job_new("hadith-import")
    threading.Thread(target=_import_hadith_existing_job, args=(jid,), daemon=True).start()
    return jsonify(job_id=jid)

@app.post("/api/admin/hadith/preview")
def hadith_preview():
    f = request.files.get("file")
    if not f:
        return error("Choose an .xlsx file", 400)
    raw = f.read()
    if len(raw) > 20 * 1024 * 1024:
        return error("Excel file too large (max 20 MB)", 400)
    rows, errors = gh.parse_hadith_xlsx(raw)
    return jsonify(ok=not errors, rows=rows, errors=errors, count=len(rows))

def _publish_hadith(jid, rows):
    try:
        _job_set(jid, progress="loading live index", total=len(rows))
        old = gh.load_hadith_index()
        old_map = {int(it.get("number")): it for it in old.get("items", []) if "number" in it}
        provider = storage.default_provider(data.get("settings"))
        files = {}
        version = int(old.get("version") or 0) + 1
        items_meta = []
        old_audio = []
        for i, row in enumerate(rows):
            num = int(row["number"])
            stem = f"{num:03d}"
            json_obj = {"number": num, "title": row["title"], "text": row["text"], "source": row["source"]}
            prev = old_map.get(num)
            reuse = prev and prev.get("hash") == row["hash"]
            mp3_path = f"website/docs/hadith/{stem}.mp3"
            audio_meta = {}
            if reuse and prev.get("url") and prev.get("provider") == provider:
                json_obj["url"] = prev["url"]
                audio_meta = {"provider": prev.get("provider"), "key": prev.get("key") or "", "url": prev["url"]}
                if provider == "github":
                    existing = gh.get_file_bytes(mp3_path)
                    if existing:
                        files[mp3_path] = existing
                _job_set(jid, progress=f"reuse {i + 1}/{len(rows)}", done=i + 1)
            else:
                if reuse and provider == "github":
                    existing = gh.get_file_bytes(mp3_path)
                    if existing:
                        files[mp3_path] = existing
                        _job_set(jid, progress=f"reuse {i + 1}/{len(rows)}", done=i + 1)
                        reuse = True
                    else:
                        reuse = False
                if not reuse or (reuse and provider != "github" and not json_obj.get("url")):
                    reuse = False
                if not reuse:
                    _job_set(jid, progress=f"TTS {i + 1}/{len(rows)}", done=i)
                    speak = row["title"] + ". " + row["text"]
                    if row.get("source"):
                        speak += ". Source: " + row["source"]
                    for attempt in range(3):
                        try:
                            mp3 = tts(speak[:4000])
                            break
                        except Exception:
                            if attempt == 2:
                                raise
                            time.sleep(1 + attempt)
                            _job_set(jid, progress=f"TTS retry {i + 1}/{len(rows)}")
                    stored = storage.upload_bytes(
                        mp3, provider=provider, docs_rel=f"hadith/{stem}.mp3",
                        object_key=storage.object_key_for("hadith", f"{stem}.mp3"),
                        max_bytes=5 * 1024 * 1024, max_kbps=None,
                    )
                    json_obj["url"] = stored.url
                    audio_meta = stored.meta()
                    if provider == "github":
                        # put_file already wrote; keep blob in tree via get
                        existing = gh.get_file_bytes(mp3_path)
                        if existing:
                            files[mp3_path] = existing
                    if prev:
                        old_audio.append(prev)
                    _job_set(jid, progress=f"TTS done {i + 1}/{len(rows)}", done=i + 1)
            json_bytes = json.dumps(json_obj, ensure_ascii=True, separators=(",", ":")).encode()
            files[f"website/docs/hadith/{stem}.json"] = json_bytes
            meta = {"number": num, "title": row["title"], "hash": row["hash"], "file": stem}
            meta.update({k: audio_meta[k] for k in ("provider", "key", "url") if audio_meta.get(k)})
            items_meta.append(meta)
            # Mid-save every 10 so a long TTS run does not lose everything on failure.
            if (i + 1) % 10 == 0:
                idx = {"version": version, "count": len(items_meta), "items": items_meta}
                files["website/docs/hadith/index.json"] = json.dumps(idx, ensure_ascii=True, indent=2).encode()
                _job_set(jid, progress=f"saved {i + 1}/{len(rows)}", done=i + 1)
                gh.atomic_update(dict(files), f"Hadith progress {i + 1}/{len(rows)}")
        index = {"version": version, "count": len(items_meta), "items": items_meta}
        files["website/docs/hadith/index.json"] = json.dumps(index, ensure_ascii=True, indent=2).encode()
        _job_set(jid, progress="committing to GitHub")
        sha = gh.atomic_replace("website/docs/hadith/", files, f"Publish hadith v{version} ({len(rows)} items)")
        for old_meta in old_audio:
            try:
                storage.delete_stored(old_meta)
            except Exception:
                app.logger.exception("hadith old audio delete failed")
        _job_set(jid, status="done", ok=True, progress="done", done=len(rows), commit=sha, version=version)
    except Exception as ex:
        app.logger.exception("hadith publish failed")
        try:
            if files:
                index = {"version": version, "count": len(items_meta), "items": items_meta}
                files["website/docs/hadith/index.json"] = json.dumps(index, ensure_ascii=True, indent=2).encode()
                gh.atomic_update(dict(files), f"Hadith partial save ({len(items_meta)} items)")
        except Exception:
            app.logger.exception("hadith partial save failed")
        _job_set(jid, status="error", error=str(ex), progress="failed")

def _publish_hadith_pro(jid, rows):
    """TTS + store Hadith in Neon (authenticated device API). Public GitHub copy cleared."""
    try:
        if not app_db or not app_db.available():
            raise RuntimeError("DATABASE_URL required for Pro Hadith publishing")
        version = int(time.time())
        items_meta = []
        total = len(rows)
        _job_set(jid, progress="publishing to secure store", total=total)
        for i, row in enumerate(rows):
            num = int(row["number"])
            stem = f"{num:03d}"
            json_obj = {"number": num, "title": row["title"], "text": row["text"], "source": row["source"]}
            _job_set(jid, progress=f"TTS {i + 1}/{total}", done=i)
            speak = row["title"] + ". " + row["text"]
            if row.get("source"):
                speak += ". Source: " + row["source"]
            mp3 = None
            for attempt in range(3):
                try:
                    mp3 = tts(speak[:4000])
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(1 + attempt)
            body = json.dumps(json_obj, ensure_ascii=True, separators=(",", ":"))
            app_db.execute(
                """INSERT INTO pro_content (kind, item_key, json_body, mp3, updated_at)
                   VALUES ('hadith', %s, %s, %s, NOW())
                   ON CONFLICT (kind, item_key) DO UPDATE
                   SET json_body=EXCLUDED.json_body, mp3=EXCLUDED.mp3, updated_at=NOW()""",
                (f"{stem}.json", body, mp3),
            )
            items_meta.append({"number": num, "title": row["title"], "file": stem, "hash": row.get("hash")})
            _job_set(jid, progress=f"saved {i + 1}/{total}", done=i + 1)
        index = {"version": version, "count": len(items_meta), "items": items_meta, "pro": True}
        app_db.execute(
            """INSERT INTO pro_content_index (kind, index_json, version, updated_at)
               VALUES ('hadith', %s, %s, NOW())
               ON CONFLICT (kind) DO UPDATE
               SET index_json=EXCLUDED.index_json, version=EXCLUDED.version, updated_at=NOW()""",
            (json.dumps(index), version),
        )
        # Remove public Pages copy (old Git history may retain files).
        if GITHUB_TOKEN:
            try:
                stub = {"version": version, "count": 0, "items": [], "moved": "pro_api"}
                gh.atomic_replace(
                    "website/docs/hadith/",
                    {"website/docs/hadith/index.json": json.dumps(stub, indent=2).encode()},
                    f"Move hadith behind Pro API v{version}",
                )
            except Exception:
                app.logger.exception("hadith public clear failed")
        _job_set(jid, status="done", ok=True, progress="done", done=total, version=version)
    except Exception as ex:
        app.logger.exception("hadith pro publish failed")
        _job_set(jid, status="error", error=str(ex), progress="failed")

@app.post("/api/admin/hadith/publish")
def hadith_publish():
    d = body()
    rows = d.get("rows")
    if not isinstance(rows, list) or not rows:
        return error("rows required", 400)
    jid = _job_new("hadith")
    # Prefer secure Neon store; fall back to legacy GitHub only if DB unavailable.
    if app_db and app_db.available():
        threading.Thread(target=_publish_hadith_pro, args=(jid, rows), daemon=True).start()
    else:
        if (e := need_github()):
            return e
        threading.Thread(target=_publish_hadith, args=(jid, rows), daemon=True).start()
    return jsonify(job_id=jid)

@app.delete("/api/admin/hadith")
def hadith_delete():
    empty = {"version": int(time.time()), "count": 0, "items": []}
    if app_db and app_db.available():
        try:
            app_db.execute("DELETE FROM pro_content WHERE kind='hadith'")
            app_db.execute(
                """INSERT INTO pro_content_index (kind, index_json, version, updated_at)
                   VALUES ('hadith', %s, %s, NOW())
                   ON CONFLICT (kind) DO UPDATE SET index_json=EXCLUDED.index_json,
                     version=EXCLUDED.version, updated_at=NOW()""",
                (json.dumps(empty), empty["version"]),
            )
        except Exception as ex:
            return error(str(ex), 502)
    if GITHUB_TOKEN:
        try:
            gh.atomic_replace(
                "website/docs/hadith/",
                {"website/docs/hadith/index.json": json.dumps(empty, indent=2).encode()},
                "Clear hadith list",
            )
        except Exception as ex:
            return error(str(ex), 502)
    return jsonify(ok=True)

@app.get("/api/admin/qa")
def qa_list():
    counts = _pro_content_counts("qa")
    if app_db and app_db.available():
        try:
            row = app_db.execute(
                "SELECT index_json FROM pro_content_index WHERE kind='qa'", fetch="one",
            )
            if row:
                return jsonify(index=json.loads(row[0]), counts=counts)
        except Exception:
            app.logger.exception("qa index load failed")
    if (e := need_github()):
        return e
    try:
        idx = gh.load_qa_index()
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(index=idx, counts=counts)


@app.post("/api/admin/qa/import-existing")
def qa_import_existing():
    """Import existing docs/qa JSON+MP3 into Neon. No TTS. Does not delete Pages files."""
    if not app_db or not app_db.available():
        return error("DATABASE_URL required", 503)
    if (e := need_github()):
        return e
    jid = _job_new("qa-import")
    threading.Thread(target=_import_qa_existing_job, args=(jid,), daemon=True).start()
    return jsonify(job_id=jid)


@app.post("/api/admin/qa/preview")
def qa_preview():
    f = request.files.get("file")
    if not f:
        return error("Choose an .xlsx file", 400)
    raw = f.read()
    if len(raw) > 20 * 1024 * 1024:
        return error("Excel file too large (max 20 MB)", 400)
    rows, errors = gh.parse_qa_xlsx(raw)
    return jsonify(ok=not errors, rows=rows, errors=errors, count=len(rows))

def _publish_qa(jid, rows):
    """TTS + upload Q&A. Saves to GitHub every 10 items so large batches survive mid-job failures."""
    files = {}
    pending = {}
    version = 1
    done = 0
    topics_order = []
    processed = {}
    topic_names = {}

    def partial_index():
        topics_meta = [{"id": tid, "name": topic_names[tid], "count": processed[tid]}
                       for tid, _ in topics_order if processed.get(tid)]
        return {"version": version, "topics": topics_meta}

    def flush(msg):
        nonlocal pending
        if not pending and "website/docs/qa/index.json" not in files:
            return None
        idx_bytes = json.dumps(partial_index(), ensure_ascii=True, indent=2).encode()
        pending["website/docs/qa/index.json"] = idx_bytes
        files["website/docs/qa/index.json"] = idx_bytes
        _job_set(jid, progress=msg, done=done)
        sha = gh.atomic_update(pending, msg)
        pending = {}
        return sha

    try:
        _job_set(jid, progress="loading live index", total=len(rows))
        old = gh.load_qa_index()
        old_hash = {}
        for t in old.get("topics", []):
            tid = t.get("id")
            for n in range(1, int(t.get("count") or 0) + 1):
                path = f"website/docs/qa/{tid}/{n:03d}.json"
                raw = gh.get_file_bytes(path)
                if not raw:
                    continue
                obj = json.loads(raw.decode())
                h = gh.row_hash(tid, obj.get("question", ""), obj.get("answer", ""), obj.get("source", ""))
                old_hash[(tid, n)] = h
        by_topic = {}
        for row in rows:
            tid = row["topic_id"]
            if tid not in by_topic:
                by_topic[tid] = []
                topics_order.append((tid, row["topic"]))
                topic_names[tid] = row["topic"]
                processed[tid] = 0
            by_topic[tid].append(row)
        version = int(old.get("version") or 0) + 1
        for tid, _tname in topics_order:
            items = by_topic[tid]
            for n, row in enumerate(items, start=1):
                done += 1
                json_obj = {"question": row["question"], "answer": row["answer"], "source": row["source"]}
                json_bytes = json.dumps(json_obj, ensure_ascii=True, separators=(",", ":")).encode()
                stem = f"{n:03d}"
                json_path = f"website/docs/qa/{tid}/{stem}.json"
                mp3_path = f"website/docs/qa/{tid}/{stem}.mp3"
                reuse = old_hash.get((tid, n)) == row["hash"]
                mp3 = None
                if reuse:
                    mp3 = gh.get_file_bytes(mp3_path)
                    if not mp3:
                        reuse = False
                if reuse:
                    _job_set(jid, progress=f"reuse {done}/{len(rows)}", done=done)
                else:
                    _job_set(jid, progress=f"TTS {done}/{len(rows)}", done=done - 1)
                    speak = row["question"].rstrip(".?") + "? ... " + row["answer"]
                    mp3 = tts(speak[:4000])
                    _job_set(jid, progress=f"TTS done {done}/{len(rows)}", done=done)
                files[json_path] = json_bytes
                files[mp3_path] = mp3
                pending[json_path] = json_bytes
                pending[mp3_path] = mp3
                processed[tid] = n
                if done % 10 == 0:
                    flush(f"saved {done}/{len(rows)}")
        _job_set(jid, progress="finalizing on GitHub", done=done)
        files["website/docs/qa/index.json"] = json.dumps(
            {"version": version, "topics": [
                {"id": tid, "name": topic_names[tid], "count": len(by_topic[tid])}
                for tid, _ in topics_order
            ]},
            ensure_ascii=True, indent=2,
        ).encode()
        sha = gh.atomic_replace("website/docs/qa/", files, f"Publish Q&A v{version} ({len(rows)} items)")
        _job_set(jid, status="done", ok=True, progress="done", done=len(rows), commit=sha, version=version)
    except Exception as ex:
        app.logger.exception("qa publish failed")
        try:
            if files:
                flush(f"partial save after error ({done}/{len(rows)})")
        except Exception:
            app.logger.exception("qa partial save failed")
        _job_set(jid, status="error", error=str(ex), progress="failed", done=done)

def _publish_qa_pro(jid, rows):
    """TTS + store Q&A in Neon; clear public GitHub Pages copy."""
    try:
        if not app_db or not app_db.available():
            raise RuntimeError("DATABASE_URL required for Pro Q&A publishing")
        version = int(time.time())
        by_topic = {}
        topics_order = []
        topic_names = {}
        for row in rows:
            tid = row["topic_id"]
            if tid not in by_topic:
                by_topic[tid] = []
                topics_order.append(tid)
                topic_names[tid] = row["topic"]
            by_topic[tid].append(row)
        total = len(rows)
        done = 0
        _job_set(jid, progress="publishing to secure store", total=total)
        for tid in topics_order:
            for n, row in enumerate(by_topic[tid], start=1):
                done += 1
                json_obj = {"question": row["question"], "answer": row["answer"], "source": row["source"]}
                body = json.dumps(json_obj, ensure_ascii=True, separators=(",", ":"))
                _job_set(jid, progress=f"TTS {done}/{total}", done=done - 1)
                speak = row["question"].rstrip(".?") + "? ... " + row["answer"]
                mp3 = tts(speak[:4000])
                key = f"{tid}/{n:03d}.json"
                app_db.execute(
                    """INSERT INTO pro_content (kind, item_key, json_body, mp3, updated_at)
                       VALUES ('qa', %s, %s, %s, NOW())
                       ON CONFLICT (kind, item_key) DO UPDATE
                       SET json_body=EXCLUDED.json_body, mp3=EXCLUDED.mp3, updated_at=NOW()""",
                    (key, body, mp3),
                )
                _job_set(jid, progress=f"saved {done}/{total}", done=done)
        index = {
            "version": version,
            "pro": True,
            "topics": [{"id": tid, "name": topic_names[tid], "count": len(by_topic[tid])}
                       for tid in topics_order],
        }
        app_db.execute(
            """INSERT INTO pro_content_index (kind, index_json, version, updated_at)
               VALUES ('qa', %s, %s, NOW())
               ON CONFLICT (kind) DO UPDATE
               SET index_json=EXCLUDED.index_json, version=EXCLUDED.version, updated_at=NOW()""",
            (json.dumps(index), version),
        )
        if GITHUB_TOKEN:
            try:
                stub = {"version": version, "topics": [], "moved": "pro_api"}
                gh.atomic_replace(
                    "website/docs/qa/",
                    {"website/docs/qa/index.json": json.dumps(stub, indent=2).encode()},
                    f"Move Q&A behind Pro API v{version}",
                )
            except Exception:
                app.logger.exception("qa public clear failed")
        _job_set(jid, status="done", ok=True, progress="done", done=total, version=version)
    except Exception as ex:
        app.logger.exception("qa pro publish failed")
        _job_set(jid, status="error", error=str(ex), progress="failed")

@app.post("/api/admin/qa/publish")
def qa_publish():
    rows = body().get("rows")
    if not isinstance(rows, list) or not rows:
        return error("rows required", 400)
    jid = _job_new("qa")
    if app_db and app_db.available():
        threading.Thread(target=_publish_qa_pro, args=(jid, rows), daemon=True).start()
    else:
        if (e := need_github()):
            return e
        threading.Thread(target=_publish_qa, args=(jid, rows), daemon=True).start()
    return jsonify(job_id=jid)

@app.delete("/api/admin/qa")
def qa_delete():
    empty = {"version": int(time.time()), "topics": []}
    if app_db and app_db.available():
        try:
            app_db.execute("DELETE FROM pro_content WHERE kind='qa'")
            app_db.execute(
                """INSERT INTO pro_content_index (kind, index_json, version, updated_at)
                   VALUES ('qa', %s, %s, NOW())
                   ON CONFLICT (kind) DO UPDATE SET index_json=EXCLUDED.index_json,
                     version=EXCLUDED.version, updated_at=NOW()""",
                (json.dumps(empty), empty["version"]),
            )
        except Exception as ex:
            return error(str(ex), 502)
    if GITHUB_TOKEN:
        try:
            gh.atomic_replace(
                "website/docs/qa/",
                {"website/docs/qa/index.json": json.dumps(empty, indent=2).encode()},
                "Clear Q&A list",
            )
        except Exception as ex:
            return error(str(ex), 502)
    return jsonify(ok=True)

# ---------- Songs (Arabic Songs) ----------
song_batches = {}

def _songs_storage_payload(stats=None):
    stats = stats or gh.website_docs_stats()
    docs = int(stats["docs_bytes"])
    return {
        "docs_bytes": docs,
        "docs_files": stats["docs_files"],
        "songs_bytes": stats["songs_bytes"],
        "warn_bytes": gh.DOCS_WARN_BYTES,
        "block_bytes": gh.DOCS_BLOCK_BYTES,
        "near_limit": docs >= gh.DOCS_WARN_BYTES,
        "blocked": docs >= gh.DOCS_BLOCK_BYTES,
    }

@app.post("/api/admin/songs/links/preview")
def songs_links_preview():
    """Parse bulk song links without downloading (preview only)."""
    if (e := need_github()):
        return e
    text = str(body().get("text") or "")
    rows, errors = storage.parse_song_link_lines(text)
    return jsonify(ok=not errors, rows=rows, errors=errors, count=len(rows))


@app.post("/api/admin/songs/links")
def songs_links_save():
    """Verify HTTPS MP3 links and append them to the songs library in one commit."""
    if (e := need_github()):
        return e
    d = body()
    text = str(d.get("text") or "")
    rows = d.get("rows")
    if isinstance(rows, list) and rows:
        parsed = []
        errors = []
        for i, r in enumerate(rows, start=1):
            title = str((r or {}).get("title") or "").strip()
            artist = str((r or {}).get("artist") or "").strip()
            url = str((r or {}).get("url") or "").strip()
            if (err := gh.song_title_ok(title)):
                errors.append(f"Row {i}: {err}")
                continue
            if (err := gh.song_artist_ok(artist)):
                errors.append(f"Row {i}: {err}")
                continue
            try:
                from storage.link_fetch import assert_safe_url
                assert_safe_url(url)
            except Exception as ex:
                errors.append(f"Row {i}: {ex}")
                continue
            parsed.append({"title": title, "artist": artist, "url": url})
        if errors:
            return error("; ".join(errors[:8]), 400)
        rows = parsed
    else:
        rows, errors = storage.parse_song_link_lines(text)
        if errors:
            return jsonify(ok=False, errors=errors), 400
    if not rows:
        return error("No links to save", 400)
    try:
        verified = []
        for r in rows:
            stored = storage.register_link(r["url"], max_kbps=gh.SONG_MP3_MAX_KBPS)
            verified.append({
                "title": r["title"], "artist": r.get("artist") or "",
                "provider": stored.provider, "url": stored.url, "key": "",
                "size": stored.size, "sha": "",
            })
        idx, songs = gh.load_songs_list()
        old_count = len(songs)
        nid = gh.next_song_id(songs)
        added = []
        changes = {}
        store_items = [it for it in (idx.get("items") or []) if isinstance(it, dict)]
        for it in verified:
            sid = f"s{nid:04d}"
            nid += 1
            song = {
                "id": sid, "title": it["title"], "artist": it.get("artist") or "",
                "url": it["url"], "provider": it.get("provider") or "link",
            }
            songs.append(song)
            store_items.append({
                "id": sid, "provider": song["provider"], "key": "", "size": it.get("size") or 0,
            })
            added.append({"id": sid, "title": song["title"], "url": song["url"]})
        version = int(idx.get("version") or 0) + 1
        pages = gh.build_song_pages(songs)
        changes.update(pages)
        changes.update(gh.songs_page_deletes(old_count, len(songs)))
        index = {
            "version": version, "count": len(songs), "pageSize": gh.SONGS_PAGE_SIZE,
            "items": store_items,
        }
        changes[gh.SONGS_PREFIX + "index.json"] = json.dumps(
            index, ensure_ascii=True, separators=(",", ":")
        ).encode()
        sha = gh.atomic_update(changes, f"Add song links v{version} (+{len(added)})")
    except StorageError as ex:
        return error(str(ex), 400)
    except Exception as ex:
        app.logger.exception("songs links save failed")
        return error(str(ex), 502)
    return jsonify(ok=True, commit=sha, version=version, count=len(songs), added=added)


@app.get("/api/admin/songs")
def songs_list():
    if (e := need_github()):
        return e
    try:
        idx, songs = gh.load_songs_list()
        stats = gh.website_docs_stats()
        # per-file sizes from tree
        sizes = {}
        ref = gh.api("GET", f"git/ref/heads/{gh.GITHUB_BRANCH}")
        if ref.ok:
            commit = gh.api("GET", f"git/commits/{ref.json()['object']['sha']}")
            if commit.ok:
                tree = gh.api("GET", f"git/trees/{commit.json()['tree']['sha']}", params={"recursive": "1"})
                if tree.ok:
                    for item in tree.json().get("tree", []):
                        path = item.get("path", "")
                        if path.startswith(gh.SONGS_PREFIX) and path.endswith(".mp3"):
                            sizes[path.rsplit("/", 1)[-1].removesuffix(".mp3")] = int(item.get("size") or 0)
        for s in songs:
            if not s.get("size"):
                s["size"] = sizes.get(s["id"], 0)
            if not s.get("url"):
                s["url"] = f"{DEFAULT_CONTENT_URL}/songs/{s['id']}.mp3?v={idx.get('version') or 0}"
            s["source"] = s.get("provider") or "github"
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(index=idx, songs=songs, storage=_songs_storage_payload(stats),
                   max_mb=10, max_kbps=gh.SONG_MP3_MAX_KBPS,
                   default_provider=storage.default_provider(data.get("settings")))

@app.post("/api/admin/songs/batch/start")
def songs_batch_start():
    if (e := need_github()):
        return e
    try:
        stats = gh.website_docs_stats()
    except Exception as ex:
        return error(str(ex), 502)
    try:
        provider = _audio_provider(body() if request.is_json else request.form)
    except ValueError as ex:
        return error(str(ex), 400)
    if provider == "github" and stats["docs_bytes"] >= gh.DOCS_BLOCK_BYTES:
        return error(
            f"Storage full: website/docs is over {gh.DOCS_BLOCK_BYTES // (1024 * 1024)} MB. "
            "Delete songs or other content before uploading.",
            400,
        )
    bid = secrets.token_hex(8)
    with publish_lock:
        song_batches[bid] = {
            "items": [], "status": "open", "created": time.time(), "provider": provider,
            "error": "", "warning": (
                f"Warning: website/docs is over {gh.DOCS_WARN_BYTES // (1024 * 1024)} MB"
                if stats["docs_bytes"] >= gh.DOCS_WARN_BYTES else ""
            ),
        }
    return jsonify(batch_id=bid, provider=provider, storage=_songs_storage_payload(stats),
                   warning=song_batches[bid]["warning"])

@app.post("/api/admin/songs/batch/<bid>/file")
def songs_batch_file(bid):
    """Validate one MP3 or paste-link; stage for one Git commit of the song list."""
    if (e := need_github()):
        return e
    with publish_lock:
        batch = song_batches.get(bid)
    if not batch or batch.get("status") != "open":
        return error("Unknown or closed upload batch", 404)
    title = str(request.form.get("title", "")).strip()
    artist = str(request.form.get("artist", "")).strip()
    if (err := gh.song_title_ok(title)):
        return error(err, 400)
    if (err := gh.song_artist_ok(artist)):
        return error(err, 400)
    provider = batch.get("provider") or storage.default_provider(data.get("settings"))
    link = str(request.form.get("link", "")).strip()
    try:
        if link:
            stored = storage.register_link(link, max_kbps=gh.SONG_MP3_MAX_KBPS)
            item = {
                "client_id": str(request.form.get("client_id", ""))[:40],
                "title": title, "artist": artist,
                "provider": stored.provider, "url": stored.url, "key": "",
                "size": stored.size, "sha": "",
            }
        elif provider == "github":
            f = request.files.get("file")
            if not f:
                raise StorageError("Choose an MP3 file or paste an HTTPS audio link")
            cleaned, errors = gh.validate_song_mp3(f.read())
            if errors:
                raise StorageError(errors[0])
            stats = gh.website_docs_stats()
            pending = sum(it.get("size", 0) for it in batch["items"]) + len(cleaned)
            if stats["docs_bytes"] + pending > gh.DOCS_BLOCK_BYTES:
                raise StorageError(
                    f"Upload blocked: this file would push website/docs over "
                    f"{gh.DOCS_BLOCK_BYTES // (1024 * 1024)} MB"
                )
            blob_sha = gh.create_blob(cleaned)
            item = {
                "client_id": str(request.form.get("client_id", ""))[:40],
                "title": title, "artist": artist,
                "provider": "github", "url": "", "key": "",
                "size": len(cleaned), "sha": blob_sha,
            }
        else:
            stored = _ingest_audio(
                file_storage=request.files.get("file"),
                link="",
                provider=provider,
                docs_rel="songs/_unused.mp3",
                object_key=storage.object_key_for("songs", f"pending-{secrets.token_hex(4)}.mp3"),
                max_bytes=gh.SONG_MP3_MAX_BYTES,
                max_kbps=gh.SONG_MP3_MAX_KBPS,
            )
            item = {
                "client_id": str(request.form.get("client_id", ""))[:40],
                "title": title, "artist": artist,
                "provider": stored.provider, "url": stored.url, "key": stored.key,
                "size": stored.size, "sha": "",
            }
    except (StorageError, ValueError) as ex:
        return error(str(ex), 400)
    except Exception as ex:
        return error(str(ex), 502)
    with publish_lock:
        batch = song_batches.get(bid)
        if not batch or batch.get("status") != "open":
            return error("Batch closed", 404)
        batch["items"].append(item)
        n = len(batch["items"])
    return jsonify(ok=True, index=n - 1, size=item["size"],
                   source={"provider": item["provider"], "url": item.get("url") or "", "key": item.get("key") or ""},
                   warning="")

@app.post("/api/admin/songs/batch/<bid>/commit")
def songs_batch_commit(bid):
    if (e := need_github()):
        return e
    with publish_lock:
        batch = song_batches.get(bid)
        if not batch or batch.get("status") != "open":
            return error("Unknown or closed upload batch", 404)
        items = list(batch["items"])
        batch["status"] = "committing"
    if not items:
        with publish_lock:
            if bid in song_batches:
                song_batches[bid]["status"] = "open"
        return error("No files in this batch", 400)
    try:
        idx, songs = gh.load_songs_list()
        old_count = len(songs)
        nid = gh.next_song_id(songs)
        added = []
        changes = {}
        store_items = [it for it in (idx.get("items") or []) if isinstance(it, dict)]
        for it in items:
            sid = f"s{nid:04d}"
            nid += 1
            song = {"id": sid, "title": it["title"], "artist": it.get("artist") or ""}
            if it.get("url"):
                song["url"] = it["url"]
            elif it.get("sha"):
                song["url"] = f"{DEFAULT_CONTENT_URL}/songs/{sid}.mp3"
            if it.get("provider"):
                song["provider"] = it["provider"]
            if it.get("key"):
                song["key"] = it["key"]
            if it.get("sha"):
                changes[f"{gh.SONGS_PREFIX}{sid}.mp3"] = it["sha"]
                song["key"] = f"{gh.SONGS_PREFIX}{sid}.mp3"
            songs.append(song)
            store_items.append({
                "id": sid, "provider": song.get("provider") or "github",
                "key": song.get("key") or "", "size": it.get("size") or 0,
            })
            added.append(sid)
        version = int(idx.get("version") or 0) + 1
        pages = gh.build_song_pages(songs)
        changes.update(pages)
        changes.update(gh.songs_page_deletes(old_count, len(songs)))
        index = {
            "version": version, "count": len(songs), "pageSize": gh.SONGS_PAGE_SIZE,
            "items": store_items,
        }
        changes[gh.SONGS_PREFIX + "index.json"] = json.dumps(index, ensure_ascii=True, separators=(",", ":")).encode()
        sha = gh.atomic_update(changes, f"Add songs v{version} (+{len(added)})")
        with publish_lock:
            if bid in song_batches:
                song_batches[bid]["status"] = "done"
                song_batches[bid]["commit"] = sha
        return jsonify(ok=True, commit=sha, version=version, count=len(songs), added=added)
    except Exception as ex:
        app.logger.exception("songs batch commit failed")
        with publish_lock:
            if bid in song_batches:
                song_batches[bid]["status"] = "open"
                song_batches[bid]["error"] = str(ex)
        return error(str(ex), 502)

@app.delete("/api/admin/songs/batch/<bid>")
def songs_batch_cancel(bid):
    with publish_lock:
        song_batches.pop(bid, None)
    return jsonify(ok=True)

@app.patch("/api/admin/songs/<sid>")
def songs_edit(sid):
    if (e := need_github()):
        return e
    if not re.fullmatch(r"s\d{4}", sid):
        return error("Bad song id", 400)
    d = body()
    title = str(d.get("title", "")).strip()
    artist = str(d.get("artist", "")).strip()
    if (err := gh.song_title_ok(title)):
        return error(err, 400)
    if (err := gh.song_artist_ok(artist)):
        return error(err, 400)
    try:
        idx, songs = gh.load_songs_list()
        found = False
        for s in songs:
            if s["id"] == sid:
                s["title"], s["artist"] = title, artist
                found = True
                break
        if not found:
            return error("Song not found", 404)
        version = int(idx.get("version") or 0) + 1
        changes = gh.build_song_pages(songs)
        changes[gh.SONGS_PREFIX + "index.json"] = json.dumps(
            {"version": version, "count": len(songs), "pageSize": gh.SONGS_PAGE_SIZE},
            ensure_ascii=True, separators=(",", ":"),
        ).encode()
        sha = gh.atomic_update(changes, f"Edit song {sid} v{version}")
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(ok=True, commit=sha, version=version)

@app.post("/api/admin/songs/reorder")
def songs_reorder():
    if (e := need_github()):
        return e
    order = body().get("ids")
    if not isinstance(order, list) or not order:
        return error("ids required", 400)
    try:
        idx, songs = gh.load_songs_list()
        by_id = {s["id"]: s for s in songs}
        if sorted(order) != sorted(by_id.keys()):
            return error("ids must match the full song list", 400)
        songs = [by_id[i] for i in order]
        version = int(idx.get("version") or 0) + 1
        changes = gh.build_song_pages(songs)
        changes.update(gh.songs_page_deletes(len(by_id), len(songs)))
        changes[gh.SONGS_PREFIX + "index.json"] = json.dumps(
            {"version": version, "count": len(songs), "pageSize": gh.SONGS_PAGE_SIZE},
            ensure_ascii=True, separators=(",", ":"),
        ).encode()
        sha = gh.atomic_update(changes, f"Reorder songs v{version}")
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(ok=True, commit=sha, version=version)

@app.delete("/api/admin/songs/<sid>")
def songs_delete(sid):
    if (e := need_github()):
        return e
    if not re.fullmatch(r"s\d{4}", sid):
        return error("Bad song id", 400)
    try:
        idx, songs = gh.load_songs_list()
        old_count = len(songs)
        removed = next((s for s in songs if s["id"] == sid), None)
        songs = [s for s in songs if s["id"] != sid]
        if len(songs) == old_count:
            return error("Song not found", 404)
        version = int(idx.get("version") or 0) + 1
        store_items = [it for it in (idx.get("items") or []) if it.get("id") != sid]
        changes = gh.build_song_pages(songs)
        changes.update(gh.songs_page_deletes(old_count, len(songs)))
        changes[f"{gh.SONGS_PREFIX}{sid}.mp3"] = None
        changes[gh.SONGS_PREFIX + "index.json"] = json.dumps(
            {"version": version, "count": len(songs), "pageSize": gh.SONGS_PAGE_SIZE, "items": store_items},
            ensure_ascii=True, separators=(",", ":"),
        ).encode()
        sha = gh.atomic_update(changes, f"Delete song {sid} v{version}")
        if removed:
            try:
                storage.delete_stored(removed)
            except Exception:
                app.logger.exception("song storage delete failed")
    except Exception as ex:
        return error(str(ex), 502)
    return jsonify(ok=True, commit=sha, version=version, count=len(songs))

# ---------- ESP32 ----------
def _parse_device_auth():
    pid = (request.headers.get("X-Product-ID") or "").strip()
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    else:
        token = auth.strip()
    return pid, token

def _token_ok(dev, token: str) -> bool:
    expected = str((dev or {}).get("hash") or "")
    got = hashlib.sha256(token.encode()).hexdigest()
    return bool(dev) and len(expected) == len(got) and hmac.compare_digest(expected, got)

def _auth_device_unlocked(persist_seen=False):
    """Authenticate device. Caller must hold lock. Fast path avoids DB on every hello."""
    global _seen_dirty, _seen_flush_at
    pid, token = _parse_device_auth()
    if not pid or not token:
        return None
    d = data["devices"].get(pid)
    if not _token_ok(d, token):
        # Newly added device / other worker — refresh once, then retry.
        try:
            reload()
        except Exception:
            app.logger.exception("device auth reload failed")
            return None
        d = data["devices"].get(pid)
        if not _token_ok(d, token):
            return None
    if persist_seen:
        last_seen[pid] = time.time()
        _seen_dirty = True
        # Persist in the background so ESP32 hello stays fast (Render/Neon can be slow).
        now = time.time()
        if now - _seen_flush_at >= 15:
            _seen_flush_at = now
            threading.Thread(target=_flush_seen_bg, daemon=True).start()
    return pid

def _flush_seen_bg():
    try:
        with lock:
            flush_last_seen()
    except Exception:
        app.logger.exception("background last_seen flush failed")

def device_id(persist_seen=False):
    with lock:
        return _auth_device_unlocked(persist_seen)

@app.post("/api/device/hello")
def hello():
    body = request.get_json(silent=True) or {}
    with lock:
        pid = _auth_device_unlocked(persist_seen=True)
        if not pid:
            return error("Bad device login", 401)
        data["devices"][pid] = normalize_device(data["devices"][pid])
        payload = hello_payload(data["devices"][pid], pid)
    # Mirror last_seen + optional Wi-Fi/light status from device (never log passwords).
    if app_db and app_db.available():
        try:
            app_db.execute(
                "UPDATE devices_meta SET last_seen_at=NOW() WHERE product_id=%s", (pid,),
            )
            meta = app_db.execute(
                "SELECT settings_json FROM devices_meta WHERE product_id=%s", (pid,), fetch="one",
            )
            sj = {}
            if meta and meta[0]:
                try:
                    sj = json.loads(meta[0] or "{}")
                except Exception:
                    sj = {}
            if isinstance(body, dict):
                if "ssid" in body:
                    sj["wifi_ssid"] = str(body.get("ssid") or "")[:64]
                if "rssi" in body:
                    try:
                        sj["wifi_rssi"] = int(body.get("rssi") or 0)
                    except Exception:
                        pass
                if "wifi" in body:
                    sj["wifi_status"] = str(body.get("wifi") or "")[:24]
                sj["wifi_updated_at"] = int(time.time())
                # Device reports applied companion version after a successful sync.
                if "companion_ver" in body or "companion_version" in body:
                    try:
                        import companion as companion_mod
                        aver = int(body.get("companion_ver") or body.get("companion_version") or 0)
                        if aver > 0:
                            companion_mod.set_applied(pid, aver)
                            sj["companion_applied_version"] = aver
                            sj["companion_applied_at"] = int(time.time())
                    except Exception:
                        app.logger.exception("hello companion applied failed")
                # Light: newest timestamp wins between device report and stored companion.
                try:
                    import companion as companion_mod
                    raw = companion_mod.load_raw(pid)
                    dev_light = body.get("light")
                    dev_ts = int(body.get("light_ts") or 0)
                    cur_ts = int(raw.get("light_ts") or 0)
                    want = 1 if dev_light else 0
                    cur_light = 1 if int(raw.get("light") if raw.get("light") is not None else 1) else 0
                    if dev_light is not None and (dev_ts > cur_ts or (dev_ts == cur_ts and want != cur_light)):
                        companion_mod.save_companion(
                            pid,
                            {"light": want, "light_ts": dev_ts or int(time.time())},
                            actor="device",
                        )
                        raw = companion_mod.load_raw(pid)
                    payload["light"] = 1 if int(raw.get("light") if raw.get("light") is not None else 1) else 0
                    payload["light_ts"] = int(raw.get("light_ts") or 0)
                except Exception:
                    app.logger.exception("hello light sync failed")
                app_db.execute(
                    "UPDATE devices_meta SET settings_json=%s WHERE product_id=%s",
                    (json.dumps(sj), pid),
                )
            # Deliver one pending Wi-Fi command (password decrypted once; then deleted).
            try:
                app_db.execute(
                    "DELETE FROM device_wifi_cmd WHERE expires_at < NOW()",
                )
                row = app_db.execute(
                    """SELECT op, ssid, pass_enc FROM device_wifi_cmd
                       WHERE product_id=%s AND expires_at >= NOW()""",
                    (pid,), fetch="one",
                )
                if row:
                    cmd = {"op": row[0], "ssid": row[1] or ""}
                    if row[2]:
                        try:
                            cmd["pass"] = fernet.decrypt(row[2].encode()).decode()
                        except Exception:
                            cmd["pass"] = ""
                    payload["wifi_cmd"] = cmd
                    app_db.execute(
                        "DELETE FROM device_wifi_cmd WHERE product_id=%s", (pid,),
                    )
            except Exception:
                app.logger.exception("hello wifi_cmd deliver failed")
        except Exception:
            pass
    return jsonify(payload)

@app.post("/api/device/ask")
def ask():
    pid = device_id(persist_seen=True)
    if not pid:
        return error("Bad device login", 401)
    if app_db and app_db.available():
        try:
            from user_app import device_has_pro
            if not device_has_pro(pid):
                return jsonify(error="pro_required", message="This is for Pro"), 402
            plan = app_db.plan_row()
            lim = int(plan.get("ai_daily_limit") or 40)
            if too_many("ai_day:" + pid, lim, 86400):
                return error("Daily AI limit reached", 429)
        except Exception:
            app.logger.exception("pro check failed")
            return jsonify(error="pro_required", message="This is for Pro"), 402
    if too_many("min:" + pid, 10, 60) or too_many("day:" + pid, 200, 86400):
        return error("Limit reached", 429)
    audio = request.get_data()
    if audio[:4] != b"fLaC":
        return error("Bad audio", 400)
    question = openai("/audio/transcriptions", data={"model": data["settings"]["stt_model"], "language": "en"},
                      files={"file": ("q.flac", audio, "audio/flac")}).json().get("text", "").strip()[:300]
    if not question:
        return error("Didn't catch that", 422)
    answer = chat(question)
    audio_id = ""
    try:
        sound = tts(answer)
        audio_id = str(int(time.time() * 1000))
        audio_store[pid] = (audio_id, sound)                         # latest answer only
    except AIError:
        pass                                                         # still show the text
    return jsonify(question=question, answer=answer, audio_id=audio_id)

def _device_lite_ascii(s: str, cap: int) -> str:
    """[FIX-A3] strip non-ASCII (Arabic blows 4KB as \\uXXXX) and cap length."""
    out = []
    for ch in str(s or ""):
        o = ord(ch)
        if 32 <= o < 127:
            out.append(ch)
        elif ch in "\n\t":
            out.append(" ")
        # skip other unicode
        if len(out) >= cap:
            break
    return "".join(out).strip()


def _compact_pro_index(kind: str, raw) -> bytes:
    """[FIX-A3] tiny index: ids/numbers/names only, max 64, no pretty-print."""
    try:
        if isinstance(raw, (bytes, bytearray, memoryview)):
            obj = json.loads(bytes(raw).decode("utf-8", errors="replace"))
        elif isinstance(raw, str):
            obj = json.loads(raw)
        else:
            obj = raw if isinstance(raw, dict) else {}
    except Exception:
        obj = {}
    ver = int(obj.get("version") or 1)
    if kind == "hadith":
        items = []
        for it in (obj.get("items") or [])[:64]:
            if not isinstance(it, dict):
                continue
            try:
                n = int(it.get("number") or 0)
            except (TypeError, ValueError):
                n = 0
            if n > 0:
                items.append({"number": n})
        body = {"version": ver, "count": len(items), "items": items}
    else:
        topics = []
        for t in (obj.get("topics") or [])[:64]:
            if not isinstance(t, dict):
                continue
            tid = _device_lite_ascii(t.get("id") or "", 24)
            if not tid:
                continue
            try:
                cnt = int(t.get("count") or 0)
            except (TypeError, ValueError):
                cnt = 0
            topics.append({
                "id": tid,
                "name": _device_lite_ascii(t.get("name") or tid, 28) or tid,
                "count": max(0, cnt),
            })
        body = {"version": ver, "topics": topics, "count": len(topics)}
    return json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _compact_pro_item(kind: str, raw) -> bytes:
    """[FIX-A3] item payload ≤ ~3.5KB — ASCII translation only, capped text."""
    try:
        if isinstance(raw, (bytes, bytearray, memoryview)):
            obj = json.loads(bytes(raw).decode("utf-8", errors="replace"))
        elif isinstance(raw, str):
            obj = json.loads(raw)
        else:
            obj = raw if isinstance(raw, dict) else {}
    except Exception:
        obj = {}
    url = str(obj.get("url") or "")[:220]
    if kind == "hadith":
        text = obj.get("text") or obj.get("meaning") or obj.get("translation") or ""
        body = {
            "title": _device_lite_ascii(obj.get("title") or "", 48),
            "text": _device_lite_ascii(text, 1400),
            "source": _device_lite_ascii(obj.get("source") or "", 40),
        }
        if url:
            body["url"] = url
    else:
        body = {
            "question": _device_lite_ascii(obj.get("question") or "", 400),
            "answer": _device_lite_ascii(obj.get("answer") or obj.get("text") or "", 1400),
            "source": _device_lite_ascii(obj.get("source") or "", 40),
        }
        if url:
            body["url"] = url
    raw_out = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(raw_out) > 3500:
        # emergency shrink text/answer
        if kind == "hadith":
            body["text"] = body.get("text", "")[:900]
        else:
            body["answer"] = body.get("answer", "")[:900]
        raw_out = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return raw_out


@app.get("/api/device/content/<kind>/<path:item>")
def device_pro_content(kind, item):
    """Authenticated Hadith/Q&A JSON or MP3 (Pro only). kind=hadith|qa"""
    pid = device_id(persist_seen=True)
    if not pid:
        return error("Bad device login", 401)
    if kind not in ("hadith", "qa"):
        return error("Not found", 404)
    if app_db and app_db.available():
        from user_app import device_has_pro
        if not device_has_pro(pid):
            return jsonify(error="pro_required", message="This is for Pro"), 402
        if item == "index.json":
            idx = app_db.execute(
                "SELECT index_json FROM pro_content_index WHERE kind=%s", (kind,), fetch="one",
            )
            # [FIX-A1/A3] 200 + empty index (not 404→ambiguous Empty); compact schema
            raw = idx[0] if idx else (
                b'{"version":1,"count":0,"items":[]}' if kind == "hadith"
                else b'{"version":1,"topics":[],"count":0}'
            )
            body = _compact_pro_index(kind, raw)
            resp = Response(body, mimetype="application/json")
            resp.headers["Content-Length"] = str(len(body))
            return resp
        want_mp3 = item.endswith(".mp3") or request.args.get("bin") == "1"
        key = item
        if want_mp3 and item.endswith(".mp3"):
            key = item[:-4] + ".json"
        elif not item.endswith(".json"):
            key = item + ".json"
        row = app_db.execute(
            "SELECT json_body, mp3 FROM pro_content WHERE kind=%s AND item_key=%s",
            (kind, key), fetch="one",
        )
        if row:
            if want_mp3:
                if row[1]:
                    return Response(bytes(row[1]), mimetype="audio/mpeg")
                return error("Not found", 404)
            body = _compact_pro_item(kind, row[0])
            resp = Response(body, mimetype="application/json")
            resp.headers["Content-Length"] = str(len(body))
            return resp
        # missing item → honest empty-ish JSON (device shows Empty/No content)
        empty = _compact_pro_item(kind, {})
        resp = Response(empty, status=404, mimetype="application/json")
        resp.headers["Content-Length"] = str(len(empty))
        return resp
    return error("Not found", 404)

@app.get("/api/device/companion")
def device_companion():
    """Compact Islamic Companion settings (~2 KB). Device downloads only when version changes."""
    pid = device_id(persist_seen=True)
    if not pid:
        return error("Bad device login", 401)
    try:
        import companion as companion_mod
        ver = companion_mod.version_of(pid)
        # Tiny response when device already has this version (saves TLS + RAM).
        want = request.args.get("v", type=int)
        if want is not None and int(want) == int(ver):
            raw = json.dumps(
                {"companion_version": ver, "unchanged": 1},
                separators=(",", ":"), ensure_ascii=True,
            )
            return Response(raw, mimetype="application/json")
        payload = companion_mod.build_payload(pid, include_days=True)
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        return Response(raw, mimetype="application/json")
    except Exception:
        app.logger.exception("companion payload failed")
        return error("Companion unavailable", 503)


@app.get("/api/device/pro-status")
def device_pro_status():
    pid = device_id(persist_seen=False)
    if not pid:
        return error("Bad device login", 401)
    pro = False
    if app_db and app_db.available():
        from user_app import device_has_pro
        pro = device_has_pro(pid)
    return jsonify(pro=1 if pro else 0)

@app.get("/api/device/audio/<audio_id>")
def get_audio(audio_id):
    pid = device_id(persist_seen=False)
    saved = audio_store.get(pid)
    if not pid or not saved or saved[0] != audio_id:
        return error("Not found", 404)
    return Response(saved[1], mimetype="audio/mpeg")
