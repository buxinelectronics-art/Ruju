"""Neon Postgres schema + helpers. Extends the existing `store` JSON blob safely."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

DATABASE_URL = os.getenv("DATABASE_URL", "")

_lock = threading.Lock()
_migrated = False
_payment_schema_ok = False
_payment_schema_lock = threading.Lock()


class DatabaseUnavailable(Exception):
    """Safe client-facing DB error — never includes host, password, or URL."""

    def __init__(self, message: str = "Database unavailable, try again"):
        super().__init__(message)


def _redact_db_text(msg: str) -> str:
    import re

    msg = str(msg or "")
    msg = re.sub(r"postgres(?:ql)?://[^\s\"']+", "[redacted]", msg, flags=re.I)
    msg = re.sub(r"password=[^\s\"']+", "password=[redacted]", msg, flags=re.I)
    msg = re.sub(r"ep-[a-z0-9.-]+", "[db-host]", msg, flags=re.I)
    msg = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[ip]", msg)
    msg = re.sub(r"[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){4,}", "[addr]", msg, flags=re.I)
    if "statement_timeout" in msg:
        return "unsupported startup parameter (use connect without options on Neon pooler)"
    if "Network is unreachable" in msg:
        return "network unreachable (often secondary to a bad startup parameter)"
    return msg[:400]


def _safe_db_log(ex: BaseException, step: str = "") -> None:
    """Log a redacted DB error (no DATABASE_URL, password, host, or IP)."""
    import logging

    msg = _redact_db_text(str(ex) or type(ex).__name__)
    prefix = f"[{step}] " if step else ""
    logging.getLogger("ruju.db").error("database error: %s%s", prefix, msg)


def _client_db_message(ex: BaseException, step: str) -> str:
    """Safe, specific Admin-facing message. Generic phrase only for true connect failures."""
    raw = (str(ex) or type(ex).__name__).lower()
    step = (step or "query").replace("_", " ")
    if any(x in raw for x in ("could not connect", "connection refused", "timeout expired",
                               "server closed the connection", "network unreachable",
                               "name or service not known", "ssl connection")):
        return "Database unavailable, try again"
    if "does not exist" in raw and "column" in raw:
        return f"Database schema missing a column during {step} — migration may still be running; wait and retry"
    if "does not exist" in raw and "relation" in raw:
        return f"Database table missing during {step} — migration may still be running; wait and retry"
    safe = _redact_db_text(str(ex) or type(ex).__name__)
    return f"Database error during {step}: {safe}"


# Additive payment/billing columns — safe to run many times.
# Includes older plan_settings columns plan_row() needs (grace_days, shop_*, flags).
_PAYMENT_SCHEMA_STMTS = (
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS grace_days INT NOT NULL DEFAULT 3",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS modem_enabled BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_enabled BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_product_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_name TEXT NOT NULL DEFAULT 'Ruju Quran Player'",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_description TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_price_gmd NUMERIC(12,2) NOT NULL DEFAULT 4500",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_price_usd NUMERIC(12,2) NOT NULL DEFAULT 79",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_enabled BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS payment_mode TEXT NOT NULL DEFAULT 'test'",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_sandbox_product_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_sandbox_plan_monthly_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_sandbox_plan_yearly_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_live_product_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_live_plan_monthly_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_live_plan_yearly_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_media_json TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_box_contents_json TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS pro_mode TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'test'",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'test'",
    "ALTER TABLE shop_orders ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'test'",
    "ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'test'",
    "ALTER TABLE webhook_events ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT ''",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS store (
  id INT PRIMARY KEY,
  data TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_users (
  id BIGSERIAL PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL DEFAULT '',
  country TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  lat DOUBLE PRECISION,
  lon DOUBLE PRECISION,
  timezone TEXT NOT NULL DEFAULT '',
  prayer_method TEXT NOT NULL DEFAULT '',
  password_hash TEXT,
  google_sub TEXT UNIQUE,
  email_verified BOOLEAN NOT NULL DEFAULT FALSE,
  verify_token TEXT,
  reset_token TEXT,
  reset_expires TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  deleted_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS user_sessions (
  id TEXT PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  csrf TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS devices_meta (
  product_id TEXT PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  token_hash TEXT NOT NULL DEFAULT '',
  claim_code_hash TEXT NOT NULL DEFAULT '',
  claim_code_hint TEXT NOT NULL DEFAULT '',
  owner_user_id BIGINT REFERENCES app_users(id) ON DELETE SET NULL,
  claimed_at TIMESTAMPTZ,
  plan TEXT NOT NULL DEFAULT 'free',
  plan_expires_at TIMESTAMPTZ,
  trial_used BOOLEAN NOT NULL DEFAULT FALSE,
  trial_ends_at TIMESTAMPTZ,
  cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
  last_seen_at TIMESTAMPTZ,
  settings_json TEXT NOT NULL DEFAULT '{}',
  config_version INT NOT NULL DEFAULT 1,
  companion_json TEXT NOT NULL DEFAULT '{}',
  companion_version INT NOT NULL DEFAULT 1,
  companion_updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS companion_defaults (
  id INT PRIMARY KEY DEFAULT 1,
  defaults_json TEXT NOT NULL DEFAULT '{}',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS device_claim_attempts (
  id BIGSERIAL PRIMARY KEY,
  product_id TEXT,
  claim_code_hint TEXT,
  ip TEXT,
  user_id BIGINT,
  ok BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS device_temp_claims (
  product_id TEXT PRIMARY KEY,
  code_hash TEXT NOT NULL,
  code_plain TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_settings (
  id INT PRIMARY KEY DEFAULT 1,
  business_country TEXT NOT NULL DEFAULT 'GM',
  trial_days INT NOT NULL DEFAULT 7,
  modem_monthly_gmd NUMERIC(12,2) NOT NULL DEFAULT 150,
  modem_yearly_gmd NUMERIC(12,2) NOT NULL DEFAULT 1500,
  paypal_monthly_usd NUMERIC(12,2) NOT NULL DEFAULT 4.99,
  paypal_yearly_usd NUMERIC(12,2) NOT NULL DEFAULT 49.99,
  pro_features_json TEXT NOT NULL DEFAULT '["ai","hadith","qa"]',
  ai_daily_limit INT NOT NULL DEFAULT 40,
  paypal_plan_monthly_id TEXT NOT NULL DEFAULT '',
  paypal_plan_yearly_id TEXT NOT NULL DEFAULT '',
  grace_days INT NOT NULL DEFAULT 3,
  modem_enabled BOOLEAN NOT NULL DEFAULT TRUE,
  paypal_enabled BOOLEAN NOT NULL DEFAULT TRUE,
  paypal_product_id TEXT NOT NULL DEFAULT '',
  shop_name TEXT NOT NULL DEFAULT 'Ruju Quran Player',
  shop_description TEXT NOT NULL DEFAULT 'A calm Quran player for the home. Includes the device, USB cable, and quick start guide.',
  shop_price_gmd NUMERIC(12,2) NOT NULL DEFAULT 4500,
  shop_price_usd NUMERIC(12,2) NOT NULL DEFAULT 79,
  shop_enabled BOOLEAN NOT NULL DEFAULT TRUE,
  shop_media_json TEXT NOT NULL DEFAULT '[]',
  shop_box_contents_json TEXT NOT NULL DEFAULT '[]',
  payment_mode TEXT NOT NULL DEFAULT 'test',
  paypal_sandbox_product_id TEXT NOT NULL DEFAULT '',
  paypal_sandbox_plan_monthly_id TEXT NOT NULL DEFAULT '',
  paypal_sandbox_plan_yearly_id TEXT NOT NULL DEFAULT '',
  paypal_live_product_id TEXT NOT NULL DEFAULT '',
  paypal_live_plan_monthly_id TEXT NOT NULL DEFAULT '',
  paypal_live_plan_yearly_id TEXT NOT NULL DEFAULT '',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS shop_orders (
  id TEXT PRIMARY KEY,
  customer_name TEXT NOT NULL,
  customer_phone TEXT NOT NULL DEFAULT '',
  customer_address TEXT NOT NULL DEFAULT '',
  quantity INT NOT NULL DEFAULT 1,
  provider TEXT NOT NULL,
  amount NUMERIC(12,2) NOT NULL,
  currency TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  fulfillment TEXT NOT NULL DEFAULT 'new',
  provider_ref TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES app_users(id),
  product_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  period TEXT NOT NULL,
  amount NUMERIC(12,2) NOT NULL,
  currency TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  provider_ref TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS subscriptions (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES app_users(id),
  product_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  provider_sub_id TEXT,
  period TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  current_period_end TIMESTAMPTZ,
  cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS payments (
  id BIGSERIAL PRIMARY KEY,
  order_id TEXT REFERENCES orders(id),
  user_id BIGINT REFERENCES app_users(id),
  product_id TEXT,
  provider TEXT NOT NULL,
  provider_payment_id TEXT,
  amount NUMERIC(12,2) NOT NULL,
  currency TEXT NOT NULL,
  status TEXT NOT NULL,
  raw_json TEXT NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS webhook_events (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  event_type TEXT NOT NULL,
  processed BOOLEAN NOT NULL DEFAULT FALSE,
  raw_json TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_log (
  id BIGSERIAL PRIMARY KEY,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pro_content (
  kind TEXT NOT NULL,
  item_key TEXT NOT NULL,
  json_body TEXT NOT NULL,
  mp3 BYTEA,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (kind, item_key)
);

CREATE TABLE IF NOT EXISTS pro_content_index (
  kind TEXT PRIMARY KEY,
  index_json TEXT NOT NULL,
  version INT NOT NULL DEFAULT 1,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS azkar_items (
  id BIGSERIAL PRIMARY KEY,
  session TEXT NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  arabic TEXT NOT NULL DEFAULT '',
  translit TEXT NOT NULL DEFAULT '',
  meaning TEXT NOT NULL DEFAULT '',
  repeat_count INT NOT NULL DEFAULT 1,
  source TEXT NOT NULL DEFAULT '',
  audio_url TEXT NOT NULL DEFAULT '',
  audio_provider TEXT NOT NULL DEFAULT '',
  audio_key TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  title TEXT NOT NULL DEFAULT '',
  reciter TEXT NOT NULL DEFAULT '',
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  item_number INT NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS azkar_meta (
  id INT PRIMARY KEY DEFAULT 1,
  version INT NOT NULL DEFAULT 1,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_azkar_session ON azkar_items(session, sort_order);

CREATE TABLE IF NOT EXISTS hadith_favourites (
  user_id BIGINT NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  number INT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, number)
);

CREATE TABLE IF NOT EXISTS hadith_history (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  number INT NOT NULL,
  product_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS device_hadith_state (
  product_id TEXT PRIMARY KEY REFERENCES devices_meta(product_id) ON DELETE CASCADE,
  seen_json TEXT NOT NULL DEFAULT '{}',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_hadith_history_user ON hadith_history(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS dua_items (
  id BIGSERIAL PRIMARY KEY,
  sort_order INT NOT NULL DEFAULT 0,
  title TEXT NOT NULL DEFAULT '',
  arabic TEXT NOT NULL DEFAULT '',
  translit TEXT NOT NULL DEFAULT '',
  meaning TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS names99_items (
  id BIGSERIAL PRIMARY KEY,
  sort_order INT NOT NULL DEFAULT 0,
  number INT NOT NULL DEFAULT 0,
  arabic TEXT NOT NULL DEFAULT '',
  translit TEXT NOT NULL DEFAULT '',
  meaning TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ayah_daily_meta (
  id INT PRIMARY KEY DEFAULT 1,
  surah INT NOT NULL DEFAULT 0,
  ayah INT NOT NULL DEFAULT 0,
  arabic TEXT NOT NULL DEFAULT '',
  translit TEXT NOT NULL DEFAULT '',
  meaning TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS prayer_logs (
  user_id BIGINT NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  log_date DATE NOT NULL,
  fajr BOOLEAN NOT NULL DEFAULT FALSE,
  dhuhr BOOLEAN NOT NULL DEFAULT FALSE,
  asr BOOLEAN NOT NULL DEFAULT FALSE,
  maghrib BOOLEAN NOT NULL DEFAULT FALSE,
  isha BOOLEAN NOT NULL DEFAULT FALSE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, log_date)
);

CREATE TABLE IF NOT EXISTS tasbih_history (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  count INT NOT NULL DEFAULT 0,
  target INT NOT NULL DEFAULT 33,
  label TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tasbih_history_user ON tasbih_history(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS device_wifi_cmd (
  product_id TEXT PRIMARY KEY,
  op TEXT NOT NULL,
  ssid TEXT NOT NULL DEFAULT '',
  pass_enc TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  expires_at TIMESTAMPTZ NOT NULL,
  result TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_devices_owner ON devices_meta(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id);
"""


def available() -> bool:
    return bool(DATABASE_URL)


@contextmanager
def connect() -> Iterator[Any]:
    import psycopg
    # Neon pooled URLs reject startup "options" (e.g. statement_timeout). Use connect_timeout only.
    try:
        conn = psycopg.connect(DATABASE_URL, connect_timeout=10)
    except Exception as ex:
        _safe_db_log(ex, "connect")
        raise DatabaseUnavailable("Database unavailable, try again") from None
    try:
        with conn:
            yield conn
    except DatabaseUnavailable:
        raise
    except Exception:
        # Query/runtime errors: leave for execute()/caller (do not mask as connect failure).
        raise


def execute(sql: str, args: tuple = (), fetch: str | None = None, step: str = "query"):
    if not DATABASE_URL:
        raise DatabaseUnavailable("Database unavailable, try again")
    try:
        with connect() as conn:
            cur = conn.execute(sql, args)
            if fetch == "one":
                return cur.fetchone()
            if fetch == "all":
                return cur.fetchall()
            return None
    except DatabaseUnavailable:
        raise
    except Exception as ex:
        _safe_db_log(ex, step)
        raise DatabaseUnavailable(_client_db_message(ex, step)) from None


def ensure_payment_schema() -> dict[str, Any]:
    """Add payment_mode / plan-ID columns if missing. Safe to run many times. Never deletes data."""
    import logging
    global _payment_schema_ok
    log = logging.getLogger("ruju.db")
    out: dict[str, Any] = {"ok": True, "applied": 0, "errors": []}
    if not DATABASE_URL:
        out["ok"] = False
        out["errors"].append("DATABASE_URL not set")
        return out
    with _payment_schema_lock:
        if _payment_schema_ok:
            return {"ok": True, "applied": 0, "errors": [], "cached": True}
    try:
        with connect() as conn:
            # Ensure shop_orders exists before ALTER … ADD mode on it.
            try:
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS shop_orders (
                      id TEXT PRIMARY KEY,
                      customer_name TEXT NOT NULL,
                      customer_phone TEXT NOT NULL DEFAULT '',
                      customer_address TEXT NOT NULL DEFAULT '',
                      quantity INT NOT NULL DEFAULT 1,
                      provider TEXT NOT NULL,
                      amount NUMERIC(12,2) NOT NULL,
                      currency TEXT NOT NULL,
                      status TEXT NOT NULL DEFAULT 'pending',
                      fulfillment TEXT NOT NULL DEFAULT 'new',
                      provider_ref TEXT,
                      metadata_json TEXT NOT NULL DEFAULT '{}',
                      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )"""
                )
            except Exception as ex:
                _safe_db_log(ex, "ensure_payment:create_shop_orders")
                out["ok"] = False
                out["errors"].append(_client_db_message(ex, "create_shop_orders"))
            for stmt in _PAYMENT_SCHEMA_STMTS:
                short = (
                    stmt.split("ADD COLUMN IF NOT EXISTS")[-1].strip()[:60]
                    if "ADD COLUMN" in stmt
                    else stmt[:60]
                )
                try:
                    conn.execute(stmt)
                    out["applied"] += 1
                except Exception as ex:
                    # Missing table on a brand-new partial DB: log and continue.
                    _safe_db_log(ex, f"ensure_payment:{short}")
                    out["ok"] = False
                    out["errors"].append(_client_db_message(ex, short))
        log.info("ensure_payment_schema applied=%s ok=%s", out["applied"], out["ok"])
        if out.get("ok"):
            with _payment_schema_lock:
                _payment_schema_ok = True
    except DatabaseUnavailable as ex:
        out["ok"] = False
        out["errors"].append(str(ex))
    except Exception as ex:
        _safe_db_log(ex, "ensure_payment_schema")
        out["ok"] = False
        out["errors"].append(_client_db_message(ex, "ensure_payment_schema"))
    return out


def executemany_script(script: str):
    with connect() as conn:
        conn.execute(script)


def migrate(existing_store: dict | None = None) -> None:
    """Idempotent schema create + one-time import of devices from JSON store."""
    import logging
    global _migrated
    log = logging.getLogger("ruju.db")
    with _lock:
        if _migrated:
            return
        if not DATABASE_URL:
            _migrated = True
            log.warning("migrate skipped: DATABASE_URL not set")
            return
        try:
            with connect() as conn:
                conn.execute(SCHEMA)
                row = conn.execute("SELECT 1 FROM plan_settings WHERE id=1").fetchone()
                if not row:
                    conn.execute("INSERT INTO plan_settings (id) VALUES (1)")
                # Safe additive columns (idempotent).
                for stmt in (
                    "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS city TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS lat DOUBLE PRECISION",
                    "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS lon DOUBLE PRECISION",
                    "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS prayer_method TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE device_claim_attempts ADD COLUMN IF NOT EXISTS user_id BIGINT",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS companion_json TEXT NOT NULL DEFAULT '{}'",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS companion_version INT NOT NULL DEFAULT 1",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS companion_updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS token_enc TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS sticker_code_hash TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE devices_meta ADD COLUMN IF NOT EXISTS sticker_code_plain TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS grace_days INT NOT NULL DEFAULT 3",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS modem_enabled BOOLEAN NOT NULL DEFAULT TRUE",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_enabled BOOLEAN NOT NULL DEFAULT TRUE",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS paypal_product_id TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_name TEXT NOT NULL DEFAULT 'Ruju Quran Player'",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_description TEXT NOT NULL DEFAULT 'A calm Quran player for the home. Includes the device, USB cable, and quick start guide.'",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_price_gmd NUMERIC(12,2) NOT NULL DEFAULT 4500",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_price_usd NUMERIC(12,2) NOT NULL DEFAULT 79",
                    "ALTER TABLE plan_settings ADD COLUMN IF NOT EXISTS shop_enabled BOOLEAN NOT NULL DEFAULT TRUE",
                    # Create shop_orders before payment ALTERs that add mode on it.
                    """CREATE TABLE IF NOT EXISTS shop_orders (
                      id TEXT PRIMARY KEY,
                      customer_name TEXT NOT NULL,
                      customer_phone TEXT NOT NULL DEFAULT '',
                      customer_address TEXT NOT NULL DEFAULT '',
                      quantity INT NOT NULL DEFAULT 1,
                      provider TEXT NOT NULL,
                      amount NUMERIC(12,2) NOT NULL,
                      currency TEXT NOT NULL,
                      status TEXT NOT NULL DEFAULT 'pending',
                      fulfillment TEXT NOT NULL DEFAULT 'new',
                      provider_ref TEXT,
                      metadata_json TEXT NOT NULL DEFAULT '{}',
                      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )""",
                    *_PAYMENT_SCHEMA_STMTS,
                ):
                    try:
                        conn.execute(stmt)
                    except Exception as col_ex:
                        _safe_db_log(col_ex, "migrate_alter")
                for stmt in (
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_sticker_hash "
                    "ON devices_meta (sticker_code_hash) WHERE sticker_code_hash <> ''",
                ):
                    try:
                        conn.execute(stmt)
                    except Exception as idx_ex:
                        _safe_db_log(idx_ex)
                try:
                    row = conn.execute("SELECT 1 FROM azkar_meta WHERE id=1").fetchone()
                    if not row:
                        conn.execute("INSERT INTO azkar_meta (id) VALUES (1)")
                except Exception as az_ex:
                    _safe_db_log(az_ex)
                for stmt in (
                    "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS reciter TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT TRUE",
                    "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS item_number INT NOT NULL DEFAULT 0",
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_azkar_audio_url_uq "
                    "ON azkar_items (audio_url) WHERE audio_url <> ''",
                    "ALTER TABLE dua_items ADD COLUMN IF NOT EXISTS audio_url TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE names99_items ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE names99_items ADD COLUMN IF NOT EXISTS audio_url TEXT NOT NULL DEFAULT ''",
                ):
                    try:
                        conn.execute(stmt)
                    except Exception as col_ex:
                        _safe_db_log(col_ex)
                try:
                    import azkar_ext
                    azkar_ext.seed_makkah_live_if_needed()
                except Exception as seed_ex:
                    _safe_db_log(seed_ex)
                try:
                    row = conn.execute("SELECT 1 FROM ayah_daily_meta WHERE id=1").fetchone()
                    if not row:
                        conn.execute("INSERT INTO ayah_daily_meta (id) VALUES (1)")
                except Exception as ay_ex:
                    _safe_db_log(ay_ex)
                try:
                    row = conn.execute("SELECT 1 FROM companion_defaults WHERE id=1").fetchone()
                    if not row:
                        conn.execute(
                            "INSERT INTO companion_defaults (id, defaults_json) VALUES (1, %s)",
                            (
                                json.dumps({
                                    "salawat_on": True,
                                    "salawat_every_min": 5,
                                    "salawat_quiet_start": 0,
                                    "salawat_quiet_end": 0,
                                    "daily_hadith_count": 1,
                                }),
                            ),
                        )
                except Exception as cd_ex:
                    _safe_db_log(cd_ex)
                # Import devices from legacy JSON blob once.
                if existing_store and isinstance(existing_store.get("devices"), dict):
                    for pid, dev in existing_store["devices"].items():
                        exists = conn.execute(
                            "SELECT 1 FROM devices_meta WHERE product_id=%s", (pid,)
                        ).fetchone()
                        if exists:
                            continue
                        settings = {
                            k: v for k, v in (dev or {}).items() if k not in ("name", "hash")
                        }
                        claim = new_claim_code()
                        conn.execute(
                            """INSERT INTO devices_meta
                               (product_id, name, token_hash, claim_code_hash, claim_code_hint,
                                settings_json, config_version)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (
                                pid,
                                str(dev.get("name") or "")[:60],
                                str(dev.get("hash") or ""),
                                _hash(claim),
                                claim[:4] + "…",
                                json.dumps(settings),
                                int(dev.get("config_version") or 1),
                            ),
                        )
                        conn.execute(
                            "INSERT INTO audit_log (actor, action, detail) VALUES (%s,%s,%s)",
                            ("system", "migrate_claim", f"{pid}:{claim}"),
                        )
                seen = existing_store.get("last_seen") if existing_store else None
                if isinstance(seen, dict):
                    for pid, ts in seen.items():
                        try:
                            conn.execute(
                                "UPDATE devices_meta SET last_seen_at=to_timestamp(%s) WHERE product_id=%s",
                                (float(ts), pid),
                            )
                        except Exception:
                            pass
            _migrated = True
            log.info("database migrate OK")
        except DatabaseUnavailable as ex:
            # Do not permanently block the app — next request can retry ensure_payment_schema.
            log.error("database migrate FAILED (connect): %s", str(ex))
            _migrated = False
        except Exception as ex:
            _safe_db_log(ex, "migrate")
            log.error("database migrate FAILED: %s", _redact_db_text(str(ex)))
            _migrated = False


def _hash(value: str) -> str:
    return hashlib_sha(value)


def hashlib_sha(value: str) -> str:
    import hashlib
    return hashlib.sha256(value.encode()).hexdigest()


def site_url() -> str:
    """GitHub Pages site root (no /app). Used for claim QR ?c=CODE (53 chars with 6-char code)."""
    return (
        os.getenv("SITE_URL")
        or "https://buxinelectronics-art.github.io/Ruju"
    ).rstrip("/")


def app_url() -> str:
    """User PWA base (GitHub Pages /app)."""
    return (os.getenv("APP_URL") or f"{site_url()}/app").rstrip("/")


def claim_qr_url(code: str) -> str:
    """Temporary on-device QR: APP site root + ?c=CODE. Never put the device token here."""
    code = (code or "").strip().upper()
    return f"{site_url()}/?c={code}"


def sticker_qr_url(code: str) -> str:
    """Permanent printed sticker QR — long code, not the temp claim."""
    code = (code or "").strip().upper()
    return f"{site_url()}/?s={code}"


def wifi_setup_qr_payload() -> str:
    """Phone joins open hotspot 'Quran Player' (no password)."""
    return "WIFI:S:Quran Player;T:nopass;;"


def new_claim_code() -> str:
    # 6-char QR-friendly code (unambiguous charset). Fits
    # https://buxinelectronics-art.github.io/Ruju/?c=XXXXXX at 53 bytes (QR v3 L).
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def new_sticker_code() -> str:
    """Long permanent sticker code (16 chars) — unique per device until admin replaces."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(16))


def audit(actor: str, action: str, detail: str = "") -> None:
    if not DATABASE_URL:
        return
    try:
        execute(
            "INSERT INTO audit_log (actor, action, detail) VALUES (%s,%s,%s)",
            (actor[:80], action[:80], detail[:2000]),
        )
    except Exception:
        pass


def plan_row() -> dict[str, Any]:
    # Ensure new payment columns exist (idempotent). Ignore soft failures and fall back.
    try:
        ensure_payment_schema()
    except Exception:
        pass
    row = None
    try:
        row = execute(
            """SELECT business_country, trial_days, modem_monthly_gmd, modem_yearly_gmd,
                      paypal_monthly_usd, paypal_yearly_usd, pro_features_json, ai_daily_limit,
                      paypal_plan_monthly_id, paypal_plan_yearly_id,
                      COALESCE(grace_days, 3), COALESCE(modem_enabled, TRUE), COALESCE(paypal_enabled, TRUE),
                      COALESCE(paypal_product_id, ''),
                      COALESCE(shop_name, 'Ruju Quran Player'),
                      COALESCE(shop_description, ''),
                      COALESCE(shop_price_gmd, 4500), COALESCE(shop_price_usd, 79),
                      COALESCE(shop_enabled, TRUE),
                      COALESCE(shop_media_json, '[]'),
                      COALESCE(shop_box_contents_json, '[]'),
                      COALESCE(payment_mode, 'test'),
                      COALESCE(paypal_sandbox_product_id, ''),
                      COALESCE(paypal_sandbox_plan_monthly_id, ''),
                      COALESCE(paypal_sandbox_plan_yearly_id, ''),
                      COALESCE(paypal_live_product_id, ''),
                      COALESCE(paypal_live_plan_monthly_id, ''),
                      COALESCE(paypal_live_plan_yearly_id, '')
               FROM plan_settings WHERE id=1""",
            fetch="one",
            step="plan_row",
        )
    except DatabaseUnavailable:
        # Older schema / mid-migration — read legacy columns only.
        row = execute(
            """SELECT business_country, trial_days, modem_monthly_gmd, modem_yearly_gmd,
                      paypal_monthly_usd, paypal_yearly_usd, pro_features_json, ai_daily_limit,
                      paypal_plan_monthly_id, paypal_plan_yearly_id,
                      COALESCE(grace_days, 3), COALESCE(modem_enabled, TRUE), COALESCE(paypal_enabled, TRUE),
                      COALESCE(paypal_product_id, ''),
                      COALESCE(shop_name, 'Ruju Quran Player'),
                      COALESCE(shop_description, ''),
                      COALESCE(shop_price_gmd, 4500), COALESCE(shop_price_usd, 79),
                      COALESCE(shop_enabled, TRUE)
               FROM plan_settings WHERE id=1""",
            fetch="one",
            step="plan_row_legacy",
        )
        if row:
            # Pad to new shape with defaults
            row = tuple(row) + ("[]", "[]", "test", "", "", "", "", "", "")
    defaults = {
        "business_country": "GM",
        "trial_days": 7,
        "modem_monthly_gmd": 150.0,
        "modem_yearly_gmd": 1500.0,
        "paypal_monthly_usd": 4.99,
        "paypal_yearly_usd": 49.99,
        "pro_features": ["ai", "hadith", "qa"],
        "ai_daily_limit": 40,
        "paypal_plan_monthly_id": "",
        "paypal_plan_yearly_id": "",
        "grace_days": 3,
        "modem_enabled": True,
        "paypal_enabled": True,
        "paypal_product_id": "",
        "shop_name": "Ruju Quran Player",
        "shop_description": (
            "A calm Quran player for the home. Includes the device, USB cable, and quick start guide."
        ),
        "shop_price_gmd": 4500.0,
        "shop_price_usd": 79.0,
        "shop_enabled": True,
        "shop_media": [],
        "shop_box_contents": [
            "Quran Player device", "USB cable", "Quick start guide",
        ],
        "payment_mode": "test",
        "paypal_sandbox_product_id": "",
        "paypal_sandbox_plan_monthly_id": "",
        "paypal_sandbox_plan_yearly_id": "",
        "paypal_live_product_id": "",
        "paypal_live_plan_monthly_id": "",
        "paypal_live_plan_yearly_id": "",
        "modem_renewal_mode": "manual_period",
    }
    if not row:
        return defaults
    d = {
        "business_country": row[0],
        "trial_days": int(row[1] or 0),
        "modem_monthly_gmd": float(row[2]),
        "modem_yearly_gmd": float(row[3]),
        "paypal_monthly_usd": float(row[4]),
        "paypal_yearly_usd": float(row[5]),
        "ai_daily_limit": int(row[7] or 40),
        "paypal_plan_monthly_id": row[8] or "",
        "paypal_plan_yearly_id": row[9] or "",
        "grace_days": int(row[10] or 3),
        "modem_enabled": bool(row[11]),
        "paypal_enabled": bool(row[12]),
        "paypal_product_id": row[13] or "",
        "shop_name": row[14] or "Ruju Quran Player",
        "shop_description": row[15] or "",
        "shop_price_gmd": float(row[16] or 0),
        "shop_price_usd": float(row[17] or 0),
        "shop_enabled": bool(row[18]),
        "payment_mode": "live" if str(row[21] or "test").lower() == "live" else "test",
        "paypal_sandbox_product_id": row[22] or "",
        "paypal_sandbox_plan_monthly_id": row[23] or "",
        "paypal_sandbox_plan_yearly_id": row[24] or "",
        "paypal_live_product_id": row[25] or "",
        "paypal_live_plan_monthly_id": row[26] or "",
        "paypal_live_plan_yearly_id": row[27] or "",
        "modem_renewal_mode": "manual_period",
    }
    # Migrate legacy single plan IDs into sandbox slots once.
    if not d["paypal_sandbox_plan_monthly_id"] and d["paypal_plan_monthly_id"]:
        d["paypal_sandbox_plan_monthly_id"] = d["paypal_plan_monthly_id"]
    if not d["paypal_sandbox_plan_yearly_id"] and d["paypal_plan_yearly_id"]:
        d["paypal_sandbox_plan_yearly_id"] = d["paypal_plan_yearly_id"]
    if not d["paypal_sandbox_product_id"] and d["paypal_product_id"]:
        d["paypal_sandbox_product_id"] = d["paypal_product_id"]
    # Active-mode aliases for older callers.
    if d["payment_mode"] == "live":
        d["paypal_plan_monthly_id"] = d["paypal_live_plan_monthly_id"]
        d["paypal_plan_yearly_id"] = d["paypal_live_plan_yearly_id"]
        d["paypal_product_id"] = d["paypal_live_product_id"]
    else:
        d["paypal_plan_monthly_id"] = d["paypal_sandbox_plan_monthly_id"]
        d["paypal_plan_yearly_id"] = d["paypal_sandbox_plan_yearly_id"]
        d["paypal_product_id"] = d["paypal_sandbox_product_id"]
    try:
        d["pro_features"] = json.loads(row[6] or "[]")
    except Exception:
        d["pro_features"] = ["ai", "hadith", "qa"]
    try:
        d["shop_media"] = json.loads(row[19] or "[]")
    except Exception:
        d["shop_media"] = []
    try:
        box = json.loads(row[20] or "[]")
        d["shop_box_contents"] = box if isinstance(box, list) and box else defaults["shop_box_contents"]
    except Exception:
        d["shop_box_contents"] = defaults["shop_box_contents"]
    return d
