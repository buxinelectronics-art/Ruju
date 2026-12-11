"""User PWA routes: auth, devices, claim, subscribe, payments, legal, webhooks."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any

import requests
from flask import (
    Blueprint, current_app, g, jsonify, make_response, redirect, request,
)
from werkzeug.security import check_password_hash, generate_password_hash

import billing
import db

bp = Blueprint("user_app", __name__)

PUBLIC_URL = lambda: (os.getenv("PUBLIC_URL") or "").rstrip("/")
# GitHub Pages: site root for QR (?c=), /app for the PWA.
SITE_URL = lambda: db.site_url()
APP_URL = lambda: db.app_url()
GOOGLE_CLIENT_ID = lambda: (os.getenv("GOOGLE_CLIENT_ID") or "").strip()
SMTP_FROM = lambda: (os.getenv("SMTP_FROM") or os.getenv("MAIL_FROM") or "").strip()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SESSION_DAYS = 30

# Optional hook set by app.py to sync device name into the legacy JSON store.
_sync_device_name = None


def set_device_name_sync(fn):
    global _sync_device_name
    _sync_device_name = fn


def _now():
    return datetime.now(timezone.utc)


def _json_error(msg, code=400):
    return jsonify(error=msg), code


def _cookie_secure():
    return True


def _set_session_cookie(resp, sid: str):
    # SameSite=None so GitHub Pages → Render can keep a cookie when the browser allows it.
    # Primary cross-origin auth is still the session_token header (browsers block many 3P cookies).
    resp.set_cookie(
        "ruju_sid", sid,
        httponly=True, samesite="None", secure=_cookie_secure(),
        max_age=SESSION_DAYS * 86400, path="/",
    )


def _clear_session_cookie(resp):
    resp.set_cookie(
        "ruju_sid", "", expires=0, path="/",
        httponly=True, samesite="None", secure=_cookie_secure(),
    )


def _session_id_from_request() -> str:
    # Cross-origin (GitHub Pages → Render): Authorization / X-Ruju-Session only.
    # Do not use cookies — browsers block many third-party cookies.
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.headers.get("X-Ruju-Session") or "").strip()


def _user_by_session():
    sid = _session_id_from_request()
    if not sid or not db.available():
        return None, None
    row = db.execute(
        """SELECT s.id, s.csrf, s.expires_at, u.id, u.email, u.name, u.country, u.city,
                  u.address, u.email_verified, u.google_sub, u.lat, u.lon, u.timezone,
                  u.prayer_method
           FROM user_sessions s JOIN app_users u ON u.id=s.user_id
           WHERE s.id=%s AND u.deleted_at IS NULL""",
        (sid,), fetch="one",
    )
    if not row:
        return None, None
    exp = row[2]
    if exp and exp.replace(tzinfo=timezone.utc) < _now():
        db.execute("DELETE FROM user_sessions WHERE id=%s", (sid,))
        return None, None
    email = row[4] or ""
    is_guest = _is_guest_email(email)
    needs = False if is_guest else not (row[6] and row[7] and row[8])  # country, city, address
    user = {
        "id": row[3],
        # Never show synthetic guest emails in the app.
        "email": "" if is_guest else email,
        "name": row[5] if not is_guest else (row[5] or "Guest"),
        "country": row[6] or "",
        "city": row[7] or "", "address": row[8] or "",
        "email_verified": bool(row[9]), "google_sub": row[10],
        "lat": row[11], "lon": row[12], "timezone": row[13] or "",
        "prayer_method": row[14] or "",
        "needs_profile": needs, "need_profile": needs,
        "is_guest": is_guest,
    }
    return user, {"id": row[0], "csrf": row[1]}


def _is_guest_email(email: str) -> bool:
    return str(email or "").lower().endswith("@guest.ruju.local")


def require_user(fn):
    @wraps(fn)
    def wrap(*a, **k):
        user, sess = _user_by_session()
        if not user:
            return _json_error("Login required", 401)
        g.user = user
        g.session = sess
        return fn(*a, **k)
    return wrap


def require_csrf(fn):
    @wraps(fn)
    def wrap(*a, **k):
        token = request.headers.get("X-CSRF-Token") or (request.get_json(silent=True) or {}).get("csrf") or ""
        if not g.session or not hmac.compare_digest(str(token), str(g.session["csrf"])):
            return _json_error("Bad CSRF token", 403)
        return fn(*a, **k)
    return wrap


def _create_session(user_id: int):
    sid = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    exp = _now() + timedelta(days=SESSION_DAYS)
    db.execute(
        "INSERT INTO user_sessions (id, user_id, csrf, expires_at) VALUES (%s,%s,%s,%s)",
        (sid, user_id, csrf, exp),
    )
    return sid, csrf


def _send_mail(to: str, subject: str, body: str) -> bool:
    """Best-effort SMTP. If not configured, log link for admin/dev."""
    host = (os.getenv("SMTP_HOST") or "").strip()
    if not host:
        current_app.logger.warning("EMAIL (no SMTP) to=%s subject=%s body=%s", to, subject, body[:500])
        return False
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = SMTP_FROM() or "noreply@ruju.local"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    port = int(os.getenv("SMTP_PORT") or "587")
    user = os.getenv("SMTP_USER") or ""
    password = os.getenv("SMTP_PASSWORD") or ""
    with smtplib.SMTP(host, port, timeout=20) as s:
        s.starttls()
        if user:
            s.login(user, password)
        s.send_message(msg)
    return True


def _device_online(last_seen) -> bool:
    if not last_seen:
        return False
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=timezone.utc)
    return (_now() - last_seen).total_seconds() < 660


def _grace_days() -> int:
    try:
        return max(0, min(30, int((db.plan_row() or {}).get("grace_days") or 3)))
    except Exception:
        return 3


def _effective_plan(dev: dict) -> tuple[str, Any]:
    plan = (dev.get("plan") or "free").lower()
    exp = dev.get("plan_expires_at")
    trial_end = dev.get("trial_ends_at")
    grace = timedelta(days=_grace_days())
    if plan == "pro" and exp:
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp + grace > _now():
            return "pro", exp
        return "free", exp
    if trial_end:
        if trial_end.tzinfo is None:
            trial_end = trial_end.replace(tzinfo=timezone.utc)
        if trial_end + grace > _now():
            return "pro", trial_end
    return "free", exp


def device_has_pro(product_id: str) -> bool:
    if not db.available():
        return False
    row = db.execute(
        "SELECT plan, plan_expires_at, trial_ends_at, COALESCE(pro_mode,'') FROM devices_meta WHERE product_id=%s",
        (product_id,), fetch="one",
    )
    if not row:
        return False
    plan, exp = _effective_plan({"plan": row[0], "plan_expires_at": row[1], "trial_ends_at": row[2]})
    if plan != "pro":
        return False
    # Test payments never grant real (live) Pro and vice versa.
    try:
        import billing
        active = billing.payment_mode()
    except Exception:
        active = "test"
    pro_mode = (row[3] or active or "test").lower()
    if pro_mode not in ("test", "live"):
        pro_mode = active
    return pro_mode == active


def extend_pro(product_id: str, days: int, user_id: int | None = None, mode: str | None = None):
    try:
        import billing
        active = billing.payment_mode()
    except Exception:
        active = "test"
    pay_mode = (mode or active or "test").lower()
    if pay_mode not in ("test", "live"):
        pay_mode = active
    row = db.execute(
        "SELECT plan_expires_at, COALESCE(pro_mode,'') FROM devices_meta WHERE product_id=%s",
        (product_id,), fetch="one",
    )
    base = _now()
    if row and row[0]:
        cur = row[0]
        if cur.tzinfo is None:
            cur = cur.replace(tzinfo=timezone.utc)
        # Only extend from current end if same mode Pro is already active.
        same_mode = (row[1] or "") == pay_mode or not row[1]
        if same_mode and cur > base:
            base = cur
    new_exp = base + timedelta(days=days)
    db.execute(
        """UPDATE devices_meta SET plan='pro', plan_expires_at=%s, pro_mode=%s,
           cancel_at_period_end=FALSE, owner_user_id=COALESCE(owner_user_id,%s)
           WHERE product_id=%s""",
        (new_exp, pay_mode, user_id, product_id),
    )
    return new_exp


# ---------- pages ----------
@bp.get("/app")
@bp.get("/app/")
@bp.get("/app/<path:filename>")
def app_page(filename=None):
    # Frontend lives on GitHub Pages; keep /app on Render as a redirect.
    return redirect(APP_URL() + "/", code=302)


@bp.get("/c/<code>")
def claim_redirect(code):
    # Legacy Render short link → GitHub Pages root ?c= (preferred QR target).
    code = re.sub(r"[^A-Za-z0-9]", "", code)[:6].upper()
    return redirect(db.claim_qr_url(code) if code else APP_URL() + "/", code=302)


@bp.get("/legal/<page>")
def legal(page):
    if page not in ("privacy", "terms", "refund"):
        return _json_error("Not found", 404)
    return redirect(f"{APP_URL()}/legal/{page}.html", code=302)


@bp.get("/pay/success")
def pay_success():
    order = str(request.args.get("order") or "")
    # Shop one-time PayPal: capture on return if still pending.
    if order.startswith("shop_"):
        try:
            _maybe_capture_shop_paypal(order)
        except Exception:
            current_app.logger.exception("shop paypal capture")
        return redirect(f"{db.site_url()}/shop/thanks.html?order={order}", code=302)
    return redirect(f"{APP_URL()}/#/subscribe?paid=1&order={order}", code=302)


@bp.get("/pay/cancel")
def pay_cancel():
    return redirect(f"{APP_URL()}/#/subscribe?cancelled=1", code=302)


# ---------- auth API ----------
@bp.get("/api/user/me")
def me():
    user, sess = _user_by_session()
    if not user:
        return jsonify(user=None)
    return jsonify(
        user=user,
        csrf=sess["csrf"],
        session_token=sess["id"],
        plans=db.plan_row(),
        providers=billing.provider_status(),
    )


@bp.post("/api/user/guest")
def guest_open():
    """Open the app with no email/password — anonymous session on this phone."""
    if not db.available():
        return _json_error("Database not configured", 503)
    user, sess = _user_by_session()
    if user and sess:
        return make_response(jsonify(
            ok=True, csrf=sess["csrf"], session_token=sess["id"], user=user,
        ))
    tok = secrets.token_hex(16)
    email = f"guest_{tok}@guest.ruju.local"
    name = "Guest"
    db.execute(
        """INSERT INTO app_users (email, name, email_verified, password_hash)
           VALUES (%s, %s, TRUE, NULL)""",
        (email, name),
    )
    row = db.execute("SELECT id FROM app_users WHERE email=%s", (email,), fetch="one")
    if not row:
        return _json_error("Could not open app session", 500)
    sid, csrf = _create_session(row[0])
    user = {
        "id": row[0], "email": "", "name": name, "country": "", "city": "",
        "address": "", "email_verified": True, "lat": None, "lon": None,
        "timezone": "", "prayer_method": "",
        "needs_profile": False, "need_profile": False, "is_guest": True,
    }
    db.audit("user", "guest_open", str(row[0]))
    return make_response(jsonify(ok=True, csrf=csrf, session_token=sid, user=user))


@bp.post("/api/user/register")
def register():
    if not db.available():
        return _json_error("Database not configured", 503)
    d = request.get_json(silent=True) or {}
    name = str(d.get("name") or "").strip()[:80]
    email = str(d.get("email") or "").strip().lower()[:120]
    country = str(d.get("country") or "").strip()[:80]
    city = str(d.get("city") or "").strip()[:80]
    address = str(d.get("address") or "").strip()[:240]
    password = str(d.get("password") or "")
    lat = d.get("lat")
    lon = d.get("lon")
    timezone_name = str(d.get("timezone") or "").strip()[:80]
    prayer_method = str(d.get("prayer_method") or "").strip()[:40]
    try:
        lat_f = float(lat) if lat is not None and lat != "" else None
        lon_f = float(lon) if lon is not None and lon != "" else None
    except (TypeError, ValueError):
        return _json_error("Invalid latitude/longitude")
    if not name or not EMAIL_RE.match(email) or len(password) < 8:
        return _json_error("Name, valid email and password (8+) required")
    if not country or not city or not address:
        return _json_error("Country, city and address required")
    if db.execute("SELECT 1 FROM app_users WHERE email=%s", (email,), fetch="one"):
        return _json_error("Email already registered", 409)
    vtok = secrets.token_urlsafe(24)
    db.execute(
        """INSERT INTO app_users
           (email,name,country,city,address,lat,lon,timezone,prayer_method,password_hash,verify_token)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (email, name, country, city, address, lat_f, lon_f, timezone_name, prayer_method,
         generate_password_hash(password), vtok),
    )
    row = db.execute("SELECT id FROM app_users WHERE email=%s", (email,), fetch="one")
    link = f"{APP_URL()}/#/verify?token={vtok}"
    _send_mail(email, "Verify your Ruju email", f"Open this link to verify:\n{link}\n")
    sid, csrf = _create_session(row[0])
    user = {
        "id": row[0], "email": email, "name": name, "country": country, "city": city,
        "address": address, "lat": lat_f, "lon": lon_f, "timezone": timezone_name,
        "prayer_method": prayer_method, "email_verified": False,
        "needs_profile": False, "need_profile": False,
    }
    resp = make_response(jsonify(ok=True, csrf=csrf, session_token=sid, user=user))
    db.audit("user", "register", email)
    return resp


@bp.post("/api/user/login")
def login():
    d = request.get_json(silent=True) or {}
    email = str(d.get("email") or "").strip().lower()
    password = str(d.get("password") or "")
    row = db.execute(
        """SELECT id,password_hash,name,country,city,address,email_verified,lat,lon,timezone,prayer_method
           FROM app_users WHERE email=%s AND deleted_at IS NULL""",
        (email,), fetch="one",
    )
    if not row or not row[1] or not check_password_hash(row[1], password):
        return _json_error("Wrong email or password", 401)
    sid, csrf = _create_session(row[0])
    needs = not (row[3] and row[4] and row[5])
    user = {
        "id": row[0], "email": email, "name": row[2], "country": row[3] or "",
        "city": row[4] or "", "address": row[5] or "", "email_verified": bool(row[6]),
        "lat": row[7], "lon": row[8], "timezone": row[9] or "",
        "prayer_method": row[10] or "",
        "needs_profile": needs, "need_profile": needs,
    }
    return make_response(jsonify(ok=True, csrf=csrf, session_token=sid, user=user))


@bp.post("/api/user/logout")
@require_user
def logout():
    db.execute("DELETE FROM user_sessions WHERE id=%s", (g.session["id"],))
    return jsonify(ok=True)


@bp.post("/api/user/verify-email")
def verify_email():
    token = str((request.get_json(silent=True) or {}).get("token") or "")
    if not token:
        return _json_error("token required")
    db.execute(
        "UPDATE app_users SET email_verified=TRUE, verify_token=NULL WHERE verify_token=%s",
        (token,),
    )
    return jsonify(ok=True)


@bp.post("/api/user/forgot-password")
def forgot():
    email = str((request.get_json(silent=True) or {}).get("email") or "").strip().lower()
    row = db.execute("SELECT id FROM app_users WHERE email=%s AND deleted_at IS NULL", (email,), fetch="one")
    if row:
        tok = secrets.token_urlsafe(24)
        db.execute(
            "UPDATE app_users SET reset_token=%s, reset_expires=%s WHERE id=%s",
            (tok, _now() + timedelta(hours=2), row[0]),
        )
        link = f"{APP_URL()}/#/reset?token={tok}"
        _send_mail(email, "Reset your Ruju password", f"Reset link (2 hours):\n{link}\n")
    return jsonify(ok=True)  # do not reveal whether email exists


@bp.post("/api/user/reset-password")
def reset_password():
    d = request.get_json(silent=True) or {}
    token = str(d.get("token") or "")
    password = str(d.get("password") or "")
    if len(password) < 8:
        return _json_error("Password must be 8+ characters")
    row = db.execute(
        "SELECT id, reset_expires FROM app_users WHERE reset_token=%s",
        (token,), fetch="one",
    )
    if not row:
        return _json_error("Invalid token", 400)
    exp = row[1]
    if not exp or exp.replace(tzinfo=timezone.utc) < _now():
        return _json_error("Token expired", 400)
    db.execute(
        "UPDATE app_users SET password_hash=%s, reset_token=NULL, reset_expires=NULL WHERE id=%s",
        (generate_password_hash(password), row[0]),
    )
    return jsonify(ok=True)


@bp.post("/api/user/google")
def google_login():
    cred = str((request.get_json(silent=True) or {}).get("credential") or "")
    cid = GOOGLE_CLIENT_ID()
    if not cid:
        return _json_error("Google Sign-In not configured", 503)
    # Verify token with Google tokeninfo (simple, server-side)
    r = requests.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": cred}, timeout=15)
    if not r.ok:
        return _json_error("Invalid Google token", 401)
    info = r.json()
    if info.get("aud") != cid:
        return _json_error("Google audience mismatch", 401)
    if info.get("email_verified") not in (True, "true"):
        return _json_error("Google email not verified", 401)
    email = (info.get("email") or "").lower()
    sub = info.get("sub") or ""
    name = (info.get("name") or email.split("@")[0])[:80]
    row = db.execute(
        """SELECT id,name,country,city,address,email_verified,lat,lon,timezone,prayer_method
           FROM app_users WHERE google_sub=%s OR email=%s""",
        (sub, email), fetch="one",
    )
    if row:
        db.execute(
            "UPDATE app_users SET google_sub=COALESCE(google_sub,%s), email_verified=TRUE WHERE id=%s",
            (sub, row[0]),
        )
        uid = row[0]
        need_profile = not (row[2] and row[3] and row[4])
        user = {
            "id": uid, "email": email, "name": row[1] or name,
            "country": row[2] or "", "city": row[3] or "", "address": row[4] or "",
            "email_verified": True, "lat": row[6], "lon": row[7],
            "timezone": row[8] or "", "prayer_method": row[9] or "",
            "need_profile": need_profile, "needs_profile": need_profile,
        }
    else:
        db.execute(
            """INSERT INTO app_users (email,name,google_sub,email_verified)
               VALUES (%s,%s,%s,TRUE)""",
            (email, name, sub),
        )
        uid = db.execute("SELECT id FROM app_users WHERE email=%s", (email,), fetch="one")[0]
        user = {
            "id": uid, "email": email, "name": name, "country": "", "city": "",
            "address": "", "email_verified": True, "lat": None, "lon": None,
            "timezone": "", "prayer_method": "",
            "need_profile": True, "needs_profile": True,
        }
    sid, csrf = _create_session(uid)
    return make_response(jsonify(ok=True, csrf=csrf, session_token=sid, user=user))


@bp.post("/api/user/time-sync")
@require_user
@require_csrf
def time_sync():
    """Owner app only: push phone clock + offset→POSIX TZ. Admin never calls this."""
    d = request.get_json(silent=True) or {}
    try:
        from tz_posix import to_posix
    except Exception:
        return _json_error("Timezone helper missing", 500)
    iana = str(d.get("timezone") or d.get("iana") or "").strip()[:80]
    mode = str(d.get("mode") or "auto").strip().lower()
    if mode not in ("auto", "manual"):
        mode = "auto"
    try:
        off = int(d.get("utc_offset_min")) if d.get("utc_offset_min") is not None else None
    except (TypeError, ValueError):
        off = None
    try:
        epoch = int(d.get("epoch") or d.get("phone_epoch") or 0)
    except (TypeError, ValueError):
        epoch = 0
    # Manual mode may send a chosen IANA name; still convert via offset when present.
    posix = to_posix(iana, off)
    lat_f = lon_f = None
    if d.get("latitude") is not None or d.get("lat") is not None:
        try:
            lat_f = float(d.get("latitude", d.get("lat")))
        except (TypeError, ValueError):
            lat_f = None
    if d.get("longitude") is not None or d.get("lon") is not None:
        try:
            lon_f = float(d.get("longitude", d.get("lon")))
        except (TypeError, ValueError):
            lon_f = None
    if lat_f is not None and lon_f is not None:
        db.execute(
            "UPDATE app_users SET timezone=%s, lat=%s, lon=%s WHERE id=%s",
            (iana or posix, lat_f, lon_f, g.user["id"]),
        )
    else:
        db.execute(
            "UPDATE app_users SET timezone=%s WHERE id=%s",
            (iana or posix, g.user["id"]),
        )
    only_pid = str(d.get("product_id") or d.get("pid") or "").strip()
    rows = db.execute(
        "SELECT product_id, settings_json, config_version FROM devices_meta WHERE owner_user_id=%s",
        (g.user["id"],), fetch="all",
    ) or []
    updated = 0
    skipped_manual = 0
    changed = []
    for r in rows:
        pid, raw, cfgv = r[0], r[1], r[2]
        if only_pid and pid != only_pid:
            continue
        try:
            sj = json.loads(raw or "{}")
        except Exception:
            sj = {}
        prev_tz = str(sj.get("timezone") or "")
        # Auto sync must not overwrite a user-locked manual timezone
        if mode == "auto" and str(sj.get("timezone_mode") or "auto") == "manual":
            if epoch > 1700000000:
                sj["phone_epoch"] = epoch
                ver = int(cfgv or 1) + 1
                db.execute(
                    "UPDATE devices_meta SET settings_json=%s, config_version=%s WHERE product_id=%s",
                    (json.dumps(sj), ver, pid),
                )
            skipped_manual += 1
            continue
        sj["timezone_mode"] = mode
        sj["timezone"] = posix
        sj["timezone_iana"] = iana
        if off is not None:
            sj["utc_offset_min"] = off
        if epoch > 1700000000:
            sj["phone_epoch"] = epoch
        if lat_f is not None and lon_f is not None:
            sj["latitude"] = lat_f
            sj["longitude"] = lon_f
        ver = int(cfgv or 1) + 1
        db.execute(
            "UPDATE devices_meta SET settings_json=%s, config_version=%s WHERE product_id=%s",
            (json.dumps(sj), ver, pid),
        )
        updated += 1
        if prev_tz and prev_tz != posix:
            changed.append({"product_id": pid, "from": prev_tz, "to": posix})
    return jsonify(
        ok=True, timezone_posix=posix, timezone_iana=iana, mode=mode,
        devices=updated, skipped_manual=skipped_manual, changed=changed,
        phone_epoch=epoch if epoch > 1700000000 else 0,
    )


@bp.patch("/api/user/me")
@require_user
@require_csrf
def patch_me():
    d = request.get_json(silent=True) or {}
    name = str(d.get("name") or g.user["name"]).strip()[:80]
    country = str(d.get("country") or g.user.get("country") or "").strip()[:80]
    city = str(d.get("city") or g.user.get("city") or "").strip()[:80]
    address = str(d.get("address") or g.user.get("address") or "").strip()[:240]
    timezone_name = str(d.get("timezone") or g.user.get("timezone") or "").strip()[:80]
    prayer_method = str(d.get("prayer_method") or g.user.get("prayer_method") or "").strip()[:40]
    lat_f, lon_f = g.user.get("lat"), g.user.get("lon")
    if "lat" in d:
        try:
            lat_f = float(d["lat"]) if d["lat"] not in (None, "") else None
        except (TypeError, ValueError):
            return _json_error("Invalid latitude")
    if "lon" in d:
        try:
            lon_f = float(d["lon"]) if d["lon"] not in (None, "") else None
        except (TypeError, ValueError):
            return _json_error("Invalid longitude")
    if not g.user.get("is_guest") and (not country or not city or not address):
        return _json_error("Country, city and address required")
    db.execute(
        """UPDATE app_users SET name=%s, country=%s, city=%s, address=%s,
           lat=%s, lon=%s, timezone=%s, prayer_method=%s WHERE id=%s""",
        (name, country, city, address, lat_f, lon_f, timezone_name, prayer_method, g.user["id"]),
    )
    user = {
        **g.user, "name": name, "country": country, "city": city, "address": address,
        "lat": lat_f, "lon": lon_f, "timezone": timezone_name, "prayer_method": prayer_method,
        "needs_profile": False, "need_profile": False,
        "is_guest": bool(g.user.get("is_guest")),
    }
    return jsonify(ok=True, user=user)


@bp.delete("/api/user/me")
@require_user
@require_csrf
def delete_me():
    # Soft-delete; unlink devices first if renew cancelled
    rows = db.execute(
        "SELECT product_id, cancel_at_period_end, plan, plan_expires_at FROM devices_meta WHERE owner_user_id=%s",
        (g.user["id"],), fetch="all",
    ) or []
    for r in rows:
        plan, exp = _effective_plan({"plan": r[2], "plan_expires_at": r[3], "trial_ends_at": None})
        if plan == "pro" and not r[1]:
            return _json_error("Cancel auto-renewal on all devices before deleting your account")
    db.execute("UPDATE devices_meta SET owner_user_id=NULL WHERE owner_user_id=%s", (g.user["id"],))
    db.execute("UPDATE app_users SET deleted_at=NOW(), email=email||'.deleted.'||id::text WHERE id=%s", (g.user["id"],))
    db.execute("DELETE FROM user_sessions WHERE user_id=%s", (g.user["id"],))
    return jsonify(ok=True)


@bp.get("/api/user/plans")
def plans():
    plan = db.plan_row() if db.available() else {}
    providers = billing.provider_status()
    # Honour admin On/Off switches (secrets alone are not enough).
    if providers.get("modempay"):
        providers["modempay"] = dict(providers["modempay"])
        providers["modempay"]["enabled"] = bool(plan.get("modem_enabled", True))
        providers["modempay"]["configured"] = bool(
            providers["modempay"].get("configured") and providers["modempay"]["enabled"]
        )
        providers["modempay"]["renewal_mode"] = "manual_period"
    if providers.get("paypal"):
        providers["paypal"] = dict(providers["paypal"])
        providers["paypal"]["enabled"] = bool(plan.get("paypal_enabled", True))
        providers["paypal"]["configured"] = bool(
            providers["paypal"].get("configured") and providers["paypal"]["enabled"]
        )
        providers["paypal"]["renewal_mode"] = "automatic"
    return jsonify(
        plans=plan,
        providers=providers,
        benefits=[
            "Ustaz AI answers on your device",
            "Hadith library on the device",
            "Q&A on the device",
        ],
        modem_note=(
            "Modem Pay buys 30 days (or 365 for yearly). We remind you before it ends so you can renew."
        ),
        paypal_note="PayPal renews automatically every period until you cancel.",
    )


# ---------- devices ----------
@bp.get("/api/user/devices")
@require_user
def list_devices():
    rows = db.execute(
        """SELECT product_id, name, plan, plan_expires_at, trial_ends_at, cancel_at_period_end,
                  last_seen_at, claimed_at
           FROM devices_meta WHERE owner_user_id=%s ORDER BY claimed_at DESC NULLS LAST""",
        (g.user["id"],), fetch="all",
    ) or []
    out = []
    for r in rows:
        plan, exp = _effective_plan({"plan": r[2], "plan_expires_at": r[3], "trial_ends_at": r[4]})
        out.append({
            "id": r[0], "name": r[1], "plan": plan,
            "plan_expires_at": exp.isoformat() if exp else None,
            "cancel_at_period_end": bool(r[5]),
            "online": _device_online(r[6]),
            "claimed_at": r[7].isoformat() if r[7] else None,
        })
    return jsonify(devices=out)


@bp.post("/api/user/devices/claim")
@require_user
@require_csrf
def claim_device():
    d = request.get_json(silent=True) or {}
    pid = str(d.get("product_id") or "").strip().upper()
    # Temporary on-device code (?c=) or permanent sticker (?s=)
    code = str(
        d.get("sticker_code") or d.get("claim_code") or d.get("code") or ""
    ).strip().upper()
    code = re.sub(r"[^A-Z0-9]", "", code)
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    uid = g.user["id"]
    # Strict rate limits: per IP, per account, overall.
    ip_n = db.execute(
        "SELECT COUNT(*) FROM device_claim_attempts WHERE ip=%s AND created_at > NOW() - INTERVAL '15 minutes'",
        (ip,), fetch="one",
    )
    if ip_n and ip_n[0] >= 12:
        return _json_error("Too many claim attempts from this network. Wait 15 minutes.", 429)
    user_n = db.execute(
        "SELECT COUNT(*) FROM device_claim_attempts WHERE user_id=%s AND created_at > NOW() - INTERVAL '15 minutes'",
        (uid,), fetch="one",
    )
    if user_n and user_n[0] >= 8:
        return _json_error("Too many claim attempts on this account. Wait 15 minutes.", 429)
    all_n = db.execute(
        "SELECT COUNT(*) FROM device_claim_attempts WHERE created_at > NOW() - INTERVAL '15 minutes'",
        fetch="one",
    )
    if all_n and all_n[0] >= 200:
        return _json_error("Claim temporarily unavailable. Try again later.", 429)
    is_sticker = len(code) >= 12
    if not is_sticker and len(code) != 6:
        db.execute(
            "INSERT INTO device_claim_attempts (product_id, claim_code_hint, ip, user_id, ok) VALUES (%s,%s,%s,%s,FALSE)",
            (pid or None, code[:4], ip, uid),
        )
        return _json_error("Enter the claim code from the device or scan the sticker QR")

    code_hash = db.hashlib_sha(code)
    row = None
    # 1) Permanent sticker (printed) — preferred for packaging
    if is_sticker:
        row = db.execute(
            """SELECT product_id, name, owner_user_id, trial_used FROM devices_meta
               WHERE sticker_code_hash=%s""",
            (code_hash,), fetch="one",
        )
        if pid and row and row[0] != pid:
            row = None
    # 2) Temp QR claim (10 min) — on-device screen
    if not row and not is_sticker:
        temp = db.execute(
            "SELECT product_id FROM device_temp_claims WHERE code_hash=%s AND expires_at > NOW()",
            (code_hash,), fetch="one",
        )
        if temp:
            row = db.execute(
                "SELECT product_id, name, owner_user_id, trial_used FROM devices_meta WHERE product_id=%s",
                (temp[0],), fetch="one",
            )
    # 3) Legacy permanent 6-char claim_code_hash on devices_meta
    if not row and not is_sticker:
        q = "SELECT product_id, name, owner_user_id, trial_used FROM devices_meta WHERE claim_code_hash=%s"
        args: tuple = (code_hash,)
        if pid:
            q += " AND product_id=%s"
            args = (code_hash, pid)
        row = db.execute(q, args, fetch="one")
    db.execute(
        "INSERT INTO device_claim_attempts (product_id, claim_code_hint, ip, user_id, ok) VALUES (%s,%s,%s,%s,%s)",
        (pid or (row[0] if row else None), code[:4], ip, uid, bool(row)),
    )
    if not row:
        return _json_error("Wrong code or Device ID", 404)
    # Already linked: never reveal owner; no takeover
    if row[2] and row[2] != uid:
        return _json_error("This device is already linked", 409)
    if row[2] and row[2] == uid:
        return jsonify(ok=True, already_linked=True, device={"id": row[0], "name": row[1]})

    plan = db.plan_row()
    trial_days = int(plan.get("trial_days") or 0)
    trial_ends = None
    trial_used = bool(row[3])
    if trial_days > 0 and not trial_used:
        trial_ends = _now() + timedelta(days=trial_days)
        trial_used = True

    # Apply owner location to device settings when available.
    settings_extra = {}
    if g.user.get("lat") is not None and g.user.get("lon") is not None:
        settings_extra = {
            "latitude": float(g.user["lat"]),
            "longitude": float(g.user["lon"]),
            "timezone": g.user.get("timezone") or "",
            "method": g.user.get("prayer_method") or "",
        }

    db.execute(
        """UPDATE devices_meta SET owner_user_id=%s, claimed_at=COALESCE(claimed_at,NOW()),
           trial_used=%s, trial_ends_at=COALESCE(trial_ends_at,%s) WHERE product_id=%s""",
        (uid, trial_used, trial_ends, row[0]),
    )
    if settings_extra:
        try:
            meta = db.execute(
                "SELECT settings_json, config_version FROM devices_meta WHERE product_id=%s",
                (row[0],), fetch="one",
            )
            cur = json.loads(meta[0] or "{}") if meta else {}
            for k, v in settings_extra.items():
                if v != "" and v is not None:
                    cur[k] = v
            ver = int((meta[1] if meta else 1) or 1) + 1
            db.execute(
                "UPDATE devices_meta SET settings_json=%s, config_version=%s WHERE product_id=%s",
                (json.dumps(cur), ver, row[0]),
            )
        except Exception:
            current_app.logger.exception("claim location sync failed")
    db.execute("DELETE FROM device_temp_claims WHERE product_id=%s", (row[0],))
    db.audit(f"user:{uid}", "claim_device", row[0])
    return jsonify(ok=True, device={
        "id": row[0], "name": row[1],
        "trial_ends_at": trial_ends.isoformat() if trial_ends else None,
    })


@bp.patch("/api/user/devices/<pid>")
@require_user
@require_csrf
def rename_device(pid):
    name = str((request.get_json(silent=True) or {}).get("name") or "").strip()[:60]
    if not name:
        return _json_error("Name required")
    owned = db.execute(
        "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not owned:
        return _json_error("Device not found", 404)
    db.execute(
        "UPDATE devices_meta SET name=%s WHERE product_id=%s AND owner_user_id=%s",
        (name, pid, g.user["id"]),
    )
    if _sync_device_name:
        try:
            _sync_device_name(pid, name)
        except Exception:
            current_app.logger.exception("legacy rename sync failed")
    return jsonify(ok=True)


@bp.delete("/api/user/devices/<pid>")
@require_user
@require_csrf
def unlink_device(pid):
    row = db.execute(
        "SELECT cancel_at_period_end, plan, plan_expires_at, trial_ends_at FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not row:
        return _json_error("Device not found", 404)
    plan, exp = _effective_plan({"plan": row[1], "plan_expires_at": row[2], "trial_ends_at": row[3]})
    if plan == "pro" and not row[0]:
        return _json_error(
            "Cancel auto-renewal before removing this device. "
            "Remaining paid time stays on the device until it expires; after unlink you cannot manage renewals.",
            400,
        )
    # Cancel PayPal if any
    sub = db.execute(
        "SELECT provider_sub_id, provider FROM subscriptions WHERE product_id=%s AND status='active' ORDER BY id DESC LIMIT 1",
        (pid,), fetch="one",
    )
    if sub and sub[1] == "paypal" and sub[0]:
        try:
            from billing import paypal as pp
            pp.cancel_subscription(billing.payment_mode(), sub[0], "Device unlinked")
        except Exception:
            current_app.logger.exception("paypal cancel on unlink")
    code = db.new_claim_code()
    db.execute(
        """UPDATE devices_meta SET owner_user_id=NULL,
           claim_code_hash=%s, claim_code_hint=%s
           WHERE product_id=%s AND owner_user_id=%s""",
        (db.hashlib_sha(code), code[:4] + "…", pid, g.user["id"]),
    )
    db.execute(
        """INSERT INTO device_temp_claims (product_id, code_hash, code_plain, expires_at)
           VALUES (%s,%s,%s,NOW()+INTERVAL '10 minutes')
           ON CONFLICT (product_id) DO UPDATE
           SET code_hash=EXCLUDED.code_hash, code_plain=EXCLUDED.code_plain,
               expires_at=EXCLUDED.expires_at""",
        (pid, db.hashlib_sha(code), code),
    )
    db.execute(
        "UPDATE subscriptions SET status='cancelled', cancel_at_period_end=TRUE WHERE product_id=%s AND status='active'",
        (pid,),
    )
    db.audit(f"user:{g.user['id']}", "unlink_device", pid)
    return jsonify(ok=True)


@bp.get("/api/user/devices/<pid>/companion")
@require_user
def get_companion(pid):
    owned = db.execute(
        "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not owned:
        return _json_error("Device not found", 404)
    import companion as companion_mod
    payload = companion_mod.build_payload(pid, include_days=True)
    return jsonify(companion=companion_mod.enrich_app_payload(pid, payload))


@bp.get("/api/user/azkar")
@require_user
def user_azkar():
    session = str(request.args.get("session") or "morning").strip().lower()
    import azkar_ext
    if session not in azkar_ext.SESSIONS:
        return _json_error("Invalid session", 400)
    if not db.available():
        return jsonify(version=0, session=session, count=0, items=[])
    items = azkar_ext.fetch_session_items(session, include_arabic=True)
    return jsonify(
        version=azkar_ext._version(),
        session=session,
        count=len(items),
        items=items,
    )


@bp.get("/api/user/salawat/voices")
@require_user
def user_salawat_voices():
    try:
        import github_ops as gh_mod
        if not gh_mod.configured():
            return jsonify(voices=[], default="", version=1)
        idx = gh_mod.load_salawat_index()
        default_id = str(idx.get("default") or "")
        voices = []
        for vid, entry in sorted((idx.get("voices") or {}).items()):
            if not isinstance(entry, dict):
                continue
            voices.append({
                "id": vid,
                "size": int(entry.get("size") or 0),
                "default": vid == default_id,
            })
        return jsonify(voices=voices, default=default_id, version=int(idx.get("version") or 1))
    except Exception as ex:
        current_app.logger.exception("salawat voices")
        return _json_error(str(ex), 502)


@bp.patch("/api/user/devices/<pid>/companion")
@require_user
@require_csrf
def patch_companion(pid):
    owned = db.execute(
        "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not owned:
        return _json_error("Device not found", 404)
    d = request.get_json(silent=True) or {}
    patch = d.get("companion") if isinstance(d.get("companion"), dict) else d
    import companion as companion_mod
    try:
        payload = companion_mod.save_companion(pid, patch, actor=f"user:{g.user['id']}")
    except ValueError as e:
        return _json_error(str(e))
    # Mirror prayer on/off into legacy hello fields for older firmware.
    try:
        prayers = (payload.get("prayers") or {})
        sj_row = db.execute(
            "SELECT settings_json, config_version FROM devices_meta WHERE product_id=%s",
            (pid,), fetch="one",
        )
        sj = json.loads(sj_row[0] or "{}") if sj_row else {}
        for name, key in (
            ("fajr", "prayer_fajr"), ("dhuhr", "prayer_dhuhr"), ("asr", "prayer_asr"),
            ("maghrib", "prayer_maghrib"), ("isha", "prayer_isha"),
        ):
            block = prayers.get(name) or {}
            if "on" in block:
                sj[key] = 1 if block.get("on") else 0
            if block.get("adj") is not None:
                sj[f"adj_{name}"] = int(block.get("adj") or 0)
            if block.get("manual"):
                sj[f"manual_{name}"] = block.get("manual")
            else:
                sj.pop(f"manual_{name}", None)
        # [FIX-B5] prayer mode for hello / firmware
        any_manual = any((prayers.get(n) or {}).get("manual") for n in
                         ("fajr", "dhuhr", "asr", "maghrib", "isha"))
        sj["prayer_mode"] = "manual" if any_manual else "auto"
        ver = int((sj_row[1] if sj_row else 1) or 1) + 1
        db.execute(
            "UPDATE devices_meta SET settings_json=%s, config_version=%s WHERE product_id=%s",
            (json.dumps(sj), ver, pid),
        )
        # Also update in-memory device store prayer flags when possible.
        if _sync_device_name:
            pass
    except Exception:
        current_app.logger.exception("companion mirror to settings failed")
    return jsonify(ok=True, companion=payload, sent_to_device=True)


@bp.post("/api/user/devices/<pid>/companion/copy")
@require_user
@require_csrf
def copy_companion(pid):
    owned = db.execute(
        "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not owned:
        return _json_error("Device not found", 404)
    d = request.get_json(silent=True) or {}
    ui_only = d.get("ui_only", True)
    if isinstance(ui_only, str):
        ui_only = ui_only.lower() not in ("0", "false", "no")
    import companion as companion_mod
    try:
        result = companion_mod.copy_companion_to_other_devices(
            pid, g.user["id"], ui_only=bool(ui_only),
        )
    except LookupError:
        return _json_error("Device not found", 404)
    except RuntimeError as e:
        return _json_error(str(e), 503)
    except ValueError as e:
        return _json_error(str(e))
    payload = companion_mod.enrich_app_payload(
        pid, companion_mod.build_payload(pid, include_days=True),
    )
    return jsonify(
        ok=True,
        companion=payload,
        copied_to=result.get("copied_to") or [],
        count=result.get("count") or 0,
        sent_to_device=True,
    )


@bp.post("/api/user/devices/<pid>/companion/silent")
@require_user
@require_csrf
def companion_silent_hour(pid):
    owned = db.execute(
        "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not owned:
        return _json_error("Device not found", 404)
    import companion as companion_mod
    until = int(time.time()) + 3600
    try:
        payload = companion_mod.save_companion(pid, {"silent_until": until}, actor=f"user:{g.user['id']}")
    except ValueError as e:
        return _json_error(str(e))
    return jsonify(ok=True, companion=payload, silent_until=until, sent_to_device=True)


def _owned_device_or_404(pid: str):
    return db.execute(
        "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )


@bp.get("/api/user/devices/<pid>/wifi")
@require_user
def device_wifi_status(pid):
    """Owner-only Wi-Fi status from last device hello (no passwords)."""
    if not _owned_device_or_404(pid):
        return _json_error("Device not found", 404)
    row = db.execute(
        "SELECT settings_json, last_seen_at FROM devices_meta WHERE product_id=%s",
        (pid,), fetch="one",
    )
    sj = {}
    if row and row[0]:
        try:
            sj = json.loads(row[0] or "{}")
        except Exception:
            sj = {}
    online = _device_online(row[1] if row else None)
    status = str(sj.get("wifi_status") or ("offline" if not online else "unknown"))
    return jsonify(
        online=online,
        ssid=str(sj.get("wifi_ssid") or ""),
        rssi=int(sj.get("wifi_rssi") or 0) if sj.get("wifi_rssi") is not None else None,
        status=status,
        last_seen_at=row[1].isoformat() if row and row[1] else None,
        wifi_updated_at=sj.get("wifi_updated_at"),
        can_control=online and status == "online",
        saved_hint=str(sj.get("wifi_ssid") or ""),
        timezone=str(sj.get("timezone") or ""),
        timezone_iana=str(sj.get("timezone_iana") or ""),
        timezone_mode=str(sj.get("timezone_mode") or "auto"),
        utc_offset_min=sj.get("utc_offset_min"),
    )


@bp.post("/api/user/devices/<pid>/wifi")
@require_user
@require_csrf
def device_wifi_command(pid):
    """Queue Wi-Fi op for next hello. Password encrypted at rest; never logged or returned."""
    if not _owned_device_or_404(pid):
        return _json_error("Device not found", 404)
    d = request.get_json(silent=True) or {}
    op = str(d.get("op") or "").strip().lower()
    if op not in ("switch", "add", "disconnect"):
        return _json_error("op must be switch, add, or disconnect")
    row = db.execute(
        "SELECT settings_json, last_seen_at FROM devices_meta WHERE product_id=%s",
        (pid,), fetch="one",
    )
    if not _device_online(row[1] if row else None):
        return _json_error(
            "Device is offline. Change Wi-Fi on the device: Settings > Wi-Fi.",
            409,
        )
    sj = {}
    if row and row[0]:
        try:
            sj = json.loads(row[0] or "{}")
        except Exception:
            sj = {}
    if str(sj.get("wifi_status") or "") != "online":
        return _json_error(
            "Device has no internet. Use Settings > Wi-Fi on the device.",
            409,
        )
    ssid = str(d.get("ssid") or "").strip()[:32]
    password = str(d.get("password") or "")[:64]
    if op in ("switch", "add") and not ssid:
        return _json_error("ssid required")
    if op == "add" and not password:
        return _json_error("password required for add")
    pass_enc = None
    if password:
        from app import fernet
        pass_enc = fernet.encrypt(password.encode()).decode()
        password = ""  # drop plaintext ASAP
    try:
        db.execute(
            """INSERT INTO device_wifi_cmd (product_id, op, ssid, pass_enc, expires_at)
               VALUES (%s,%s,%s,%s,NOW()+INTERVAL '10 minutes')
               ON CONFLICT (product_id) DO UPDATE
               SET op=EXCLUDED.op, ssid=EXCLUDED.ssid, pass_enc=EXCLUDED.pass_enc,
                   created_at=NOW(), expires_at=EXCLUDED.expires_at, result=''""",
            (pid, op, ssid, pass_enc),
        )
    except Exception:
        return _json_error("Could not queue Wi-Fi command", 500)
    return jsonify(ok=True, queued=True, op=op, ssid=ssid if op != "disconnect" else "",
                   expires_minutes=10, sent_to_device=True)


@bp.post("/api/user/devices/<pid>/subscribe")
@require_user
@require_csrf
def subscribe(pid):
    d = request.get_json(silent=True) or {}
    provider = str(d.get("provider") or "").lower()
    period = str(d.get("period") or "monthly").lower()
    if provider not in ("modempay", "paypal"):
        return _json_error("provider must be modempay or paypal")
    if period not in ("monthly", "yearly"):
        return _json_error("period must be monthly or yearly")
    row = db.execute(
        "SELECT product_id FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not row:
        return _json_error("Device not found", 404)
    # Prevent double active sub
    active = db.execute(
        "SELECT 1 FROM subscriptions WHERE product_id=%s AND status='active' AND cancel_at_period_end=FALSE",
        (pid,), fetch="one",
    )
    if active and provider == "paypal":
        return _json_error("This device already has an active auto-renewing subscription")

    plan = db.plan_row()
    if provider == "modempay" and not plan.get("modem_enabled", True):
        return _json_error("Modem Pay is turned off right now. Try PayPal or check back later.", 503)
    if provider == "paypal" and not plan.get("paypal_enabled", True):
        return _json_error("PayPal is turned off right now. Try Modem Pay or check back later.", 503)
    if provider == "modempay":
        amount = plan["modem_monthly_gmd"] if period == "monthly" else plan["modem_yearly_gmd"]
        currency = "GMD"
    else:
        amount = plan["paypal_monthly_usd"] if period == "monthly" else plan["paypal_yearly_usd"]
        currency = "USD"

    st = billing.provider_status()
    if provider == "modempay" and not st["modempay"]["configured"]:
        return _json_error(st["modempay"]["message"] or "Modem Pay unavailable", 503)
    if provider == "paypal" and not st["paypal"]["configured"]:
        return _json_error(st["paypal"]["message"] or "PayPal unavailable", 503)

    order_id = "ord_" + secrets.token_hex(8)
    base = PUBLIC_URL() or request.url_root.rstrip("/")
    db.execute(
        """INSERT INTO orders (id,user_id,product_id,provider,period,amount,currency,status,metadata_json)
           VALUES (%s,%s,%s,%s,%s,%s,%s,'pending',%s)""",
        (order_id, g.user["id"], pid, provider, period, amount, currency,
         json.dumps({"app": "ruju"})),
    )
    try:
        checkout = billing.create_checkout(
            provider=provider, order_id=order_id, amount=amount, currency=currency,
            period=period, user_email=g.user["email"], user_name=g.user["name"],
            product_id=pid,
            return_url=f"{base}/pay/success?order={order_id}",
            cancel_url=f"{base}/pay/cancel?order={order_id}",
        )
    except Exception as ex:
        db.execute("UPDATE orders SET status='failed', updated_at=NOW() WHERE id=%s", (order_id,))
        return _json_error(str(ex), 502)
    db.execute(
        "UPDATE orders SET provider_ref=%s, updated_at=NOW() WHERE id=%s",
        (checkout.get("provider_ref") or "", order_id),
    )
    return jsonify(ok=True, order_id=order_id, checkout_url=checkout["checkout_url"])


@bp.post("/api/user/devices/<pid>/cancel")
@require_user
@require_csrf
def cancel_renew(pid):
    row = db.execute(
        "SELECT product_id FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, g.user["id"]), fetch="one",
    )
    if not row:
        return _json_error("Device not found", 404)
    db.execute(
        "UPDATE devices_meta SET cancel_at_period_end=TRUE WHERE product_id=%s",
        (pid,),
    )
    sub = db.execute(
        "SELECT id, provider, provider_sub_id FROM subscriptions WHERE product_id=%s AND status='active' ORDER BY id DESC LIMIT 1",
        (pid,), fetch="one",
    )
    if sub:
        db.execute(
            "UPDATE subscriptions SET cancel_at_period_end=TRUE, updated_at=NOW() WHERE id=%s",
            (sub[0],),
        )
        if sub[1] == "paypal" and sub[2]:
            try:
                from billing import paypal as pp
                pp.cancel_subscription(billing.payment_mode(), sub[2], "User cancelled renewal")
                db.execute("UPDATE subscriptions SET status='cancelled' WHERE id=%s", (sub[0],))
            except Exception as ex:
                return _json_error(f"Marked local cancel; PayPal: {ex}", 502)
    return jsonify(ok=True, message="Access continues until the paid period ends.")


@bp.get("/api/user/payments")
@require_user
def user_payments():
    rows = db.execute(
        """SELECT id, order_id, product_id, provider, amount, currency, status, created_at
           FROM payments WHERE user_id=%s ORDER BY id DESC LIMIT 100""",
        (g.user["id"],), fetch="all",
    ) or []
    out = []
    for r in rows:
        out.append({
            "id": r[0], "order_id": r[1], "product_id": r[2], "provider": r[3],
            "amount": float(r[4]), "currency": r[5], "status": r[6],
            "created_at": r[7].isoformat() if r[7] else None,
        })
    return jsonify(payments=out)


# ---------- webhooks ----------
@bp.post("/api/webhooks/modempay")
def webhook_modem():
    raw = request.get_data()
    sig = request.headers.get("x-modem-signature", "")
    detected = billing.verify_modem_signature_detect(raw, sig)
    if not detected:
        return "Invalid signature", 400
    try:
        event = json.loads(raw.decode("utf-8"))
    except Exception:
        return "Bad JSON", 400
    eid = str((event.get("payload") or {}).get("id") or "") + ":" + str(event.get("event") or "")
    if not eid.strip(":"):
        eid = "modem:" + hashlib.sha256(raw).hexdigest()[:32]
    if db.execute("SELECT 1 FROM webhook_events WHERE id=%s", (eid,), fetch="one"):
        return "", 200
    db.execute(
        "INSERT INTO webhook_events (id, provider, event_type, raw_json, mode) VALUES (%s,'modempay',%s,%s,%s)",
        (eid, str(event.get("event") or ""), raw.decode("utf-8", "replace"), detected),
    )
    ev = event.get("event") or ""
    payload = event.get("payload") or event.get("data") or {}
    if isinstance(payload.get("metadata"), dict):
        payload["metadata"]["mode"] = payload["metadata"].get("mode") or detected
    if ev in ("charge.succeeded", "payment.succeeded", "paymentrequest.success", "payment_intent.succeeded"):
        meta = payload.get("metadata") or {}
        if meta.get("app") == "ruju-shop":
            _activate_shop_modem(payload, detected)
        else:
            _activate_modem_charge(payload, detected)
    elif ev in ("charge.failed", "charge.cancelled", "payment.failed", "payment.cancelled"):
        _modem_fail(payload, ev)
    elif ev in ("charge.refunded", "payment.refunded"):
        _modem_refund(payload)
    db.execute("UPDATE webhook_events SET processed=TRUE WHERE id=%s", (eid,))
    return "", 200


def _modem_fail(payload: dict, ev: str):
    meta = payload.get("metadata") or {}
    if meta.get("app") != "ruju":
        return
    order_id = meta.get("order_id")
    if not order_id:
        return
    db.execute(
        "UPDATE orders SET status=%s, updated_at=NOW() WHERE id=%s AND status='pending'",
        ("failed" if "fail" in ev else "cancelled", order_id),
    )


def _modem_refund(payload: dict):
    meta = payload.get("metadata") or {}
    if meta.get("app") != "ruju":
        return
    order_id = meta.get("order_id")
    amount = float(payload.get("amount") or 0)
    currency = str(payload.get("currency") or "GMD").upper()
    db.execute(
        """INSERT INTO payments (order_id,product_id,provider,provider_payment_id,amount,currency,status,raw_json)
           VALUES (%s,%s,'modempay',%s,%s,%s,'refunded',%s)""",
        (order_id, meta.get("product_id"), str(payload.get("id") or ""), amount, currency, json.dumps(payload)),
    )
    if order_id:
        order = db.execute(
            "SELECT product_id FROM orders WHERE id=%s", (order_id,), fetch="one",
        )
        if order:
            db.execute(
                "UPDATE devices_meta SET plan='free', plan_expires_at=NOW() WHERE product_id=%s",
                (order[0],),
            )


def _activate_modem_charge(payload: dict, mode: str = "test"):
    meta = payload.get("metadata") or {}
    if meta.get("app") != "ruju":
        return
    pay_mode = str(meta.get("mode") or mode or "test")
    product_id = str(meta.get("product_id") or "")
    period = str(meta.get("period") or "monthly")
    user_id = meta.get("user_id")
    try:
        user_id = int(user_id) if user_id not in (None, "") else None
    except Exception:
        user_id = None
    order_id = meta.get("order_id")
    amount = float(payload.get("amount") or 0)
    currency = str(payload.get("currency") or "GMD").upper()
    pay_id = str(payload.get("id") or "")
    if pay_id and db.execute(
        "SELECT 1 FROM payments WHERE provider='modempay' AND provider_payment_id=%s AND status='succeeded'",
        (pay_id,), fetch="one",
    ):
        return

    # Pages-first path: metadata alone (no prior orders row).
    if product_id and (not order_id or str(order_id).startswith("pages_")):
        days = 365 if period == "yearly" else 30
        extend_pro(product_id, days, user_id, mode=pay_mode)
        db.execute(
            """INSERT INTO payments (user_id,product_id,provider,provider_payment_id,amount,currency,status,raw_json,mode)
               VALUES (%s,%s,'modempay',%s,%s,%s,'succeeded',%s,%s)""",
            (user_id, product_id, pay_id, amount, currency, json.dumps(payload), pay_mode),
        )
        if user_id:
            db.execute(
                """INSERT INTO subscriptions (user_id,product_id,provider,period,status,current_period_end,cancel_at_period_end,mode)
                   VALUES (%s,%s,'modempay',%s,'active',NOW()+(%s||' days')::interval,TRUE,%s)""",
                (user_id, product_id, period, str(days), pay_mode),
            )
        return

    if not order_id:
        return
    order = db.execute(
        "SELECT id,user_id,product_id,period,amount,currency,status FROM orders WHERE id=%s",
        (order_id,), fetch="one",
    )
    if not order or order[6] == "paid":
        return
    if abs(amount - float(order[4])) > 0.01 or currency != str(order[5]).upper():
        db.audit("webhook", "modem_amount_mismatch", f"{order_id}:{amount}:{currency}")
        return
    days = 30 if order[3] == "monthly" else 365
    extend_pro(order[2], days, order[1], mode=pay_mode)
    db.execute("UPDATE orders SET status='paid', mode=%s, updated_at=NOW() WHERE id=%s", (pay_mode, order_id))
    db.execute(
        """INSERT INTO payments (order_id,user_id,product_id,provider,provider_payment_id,amount,currency,status,raw_json,mode)
           VALUES (%s,%s,%s,'modempay',%s,%s,%s,'succeeded',%s,%s)""",
        (order_id, order[1], order[2], pay_id, amount, currency, json.dumps(payload), pay_mode),
    )
    db.execute(
        """INSERT INTO subscriptions (user_id,product_id,provider,period,status,current_period_end,cancel_at_period_end,mode)
           VALUES (%s,%s,'modempay',%s,'active',NOW()+(%s||' days')::interval,TRUE,%s)""",
        (order[1], order[2], order[3], str(days), pay_mode),
    )


@bp.post("/api/webhooks/paypal")
def webhook_paypal():
    body = request.get_json(silent=True) or {}
    hmap = {k: request.headers.get(k) for k in (
        "PAYPAL-AUTH-ALGO", "PAYPAL-CERT-URL", "PAYPAL-TRANSMISSION-ID",
        "PAYPAL-TRANSMISSION-SIG", "PAYPAL-TRANSMISSION-TIME",
    )}
    detected = billing.verify_paypal_webhook_detect(hmap, body)
    if not detected:
        return "Invalid signature", 400
    eid = str(body.get("id") or "")
    if not eid:
        return "Missing id", 400
    if db.execute("SELECT 1 FROM webhook_events WHERE id=%s", (eid,), fetch="one"):
        return "", 200
    db.execute(
        "INSERT INTO webhook_events (id, provider, event_type, raw_json, mode) VALUES (%s,'paypal',%s,%s,%s)",
        (eid, str(body.get("event_type") or ""), json.dumps(body), detected),
    )
    et = body.get("event_type") or ""
    resource = body.get("resource") or {}
    if et in ("BILLING.SUBSCRIPTION.ACTIVATED", "PAYMENT.SALE.COMPLETED"):
        _activate_paypal(resource, et, detected)
    elif et in ("CHECKOUT.ORDER.APPROVED", "CHECKOUT.ORDER.COMPLETED", "PAYMENT.CAPTURE.COMPLETED"):
        _activate_shop_paypal(resource, et, detected)
    elif et in ("BILLING.SUBSCRIPTION.CANCELLED", "BILLING.SUBSCRIPTION.SUSPENDED", "BILLING.SUBSCRIPTION.EXPIRED"):
        _paypal_status(resource, et)
    elif et in ("PAYMENT.SALE.REFUNDED", "PAYMENT.SALE.REVERSED", "PAYMENT.CAPTURE.REFUNDED"):
        _paypal_refund(resource)
    db.execute("UPDATE webhook_events SET processed=TRUE WHERE id=%s", (eid,))
    return "", 200


def _activate_paypal(resource: dict, et: str, mode: str = "test"):
    custom = str(resource.get("custom_id") or resource.get("custom") or "")
    pay_mode = mode or "test"
    product_id = ""
    period = "monthly"
    user_id = None
    order_id = ""
    # Pages custom_id: ruju:pid:period:userId:ref
    if custom.startswith("ruju:") and custom.count(":") >= 3:
        parts = custom.split(":")
        if len(parts) >= 4 and parts[1] and parts[2] in ("monthly", "yearly"):
            product_id = parts[1]
            period = parts[2]
            try:
                user_id = int(parts[3]) if parts[3] not in ("", "0") else None
            except Exception:
                user_id = None
            order_id = parts[4] if len(parts) > 4 else ""
        else:
            order_id = parts[1] if len(parts) > 1 else ""
    elif custom.startswith("ruju:"):
        order_id = custom.split(":", 1)[1]

    pay_id = str(resource.get("id") or "")
    if pay_id and db.execute(
        "SELECT 1 FROM payments WHERE provider='paypal' AND provider_payment_id=%s AND status='succeeded'",
        (pay_id,), fetch="one",
    ):
        return

    if product_id:
        days = 365 if period == "yearly" else 30
        extend_pro(product_id, days, user_id, mode=pay_mode)
        amount = float((resource.get("amount") or {}).get("total") or (resource.get("amount") or {}).get("value") or 0)
        currency = (resource.get("amount") or {}).get("currency") or (resource.get("amount") or {}).get("currency_code") or "USD"
        db.execute(
            """INSERT INTO payments (user_id,product_id,provider,provider_payment_id,amount,currency,status,raw_json,mode)
               VALUES (%s,%s,'paypal',%s,%s,%s,'succeeded',%s,%s)""",
            (user_id, product_id, pay_id, amount, currency, json.dumps(resource), pay_mode),
        )
        sub_id = resource.get("id") if et.startswith("BILLING") else resource.get("billing_agreement_id")
        if sub_id and user_id:
            db.execute(
                """INSERT INTO subscriptions (user_id,product_id,provider,provider_sub_id,period,status,current_period_end,mode)
                   VALUES (%s,%s,'paypal',%s,%s,'active',NOW()+(%s||' days')::interval,%s)""",
                (user_id, product_id, sub_id, period, str(days), pay_mode),
            )
        return

    if not order_id and "billing_agreement_id" in resource:
        sub_id = resource.get("billing_agreement_id")
        sub = db.execute(
            "SELECT product_id, user_id, period FROM subscriptions WHERE provider_sub_id=%s ORDER BY id DESC LIMIT 1",
            (sub_id,), fetch="one",
        )
        if sub:
            days = 30 if sub[2] == "monthly" else 365
            extend_pro(sub[0], days, sub[1], mode=pay_mode)
            amount = float((resource.get("amount") or {}).get("total") or 0)
            currency = (resource.get("amount") or {}).get("currency") or "USD"
            db.execute(
                """INSERT INTO payments (user_id,product_id,provider,provider_payment_id,amount,currency,status,raw_json,mode)
                   VALUES (%s,%s,'paypal',%s,%s,%s,'succeeded',%s,%s)""",
                (sub[1], sub[0], pay_id, amount, currency, json.dumps(resource), pay_mode),
            )
            return
    if not order_id:
        return
    order = db.execute(
        "SELECT id,user_id,product_id,period,amount,currency,status FROM orders WHERE id=%s",
        (order_id,), fetch="one",
    )
    if not order:
        return
    days = 30 if order[3] == "monthly" else 365
    extend_pro(order[2], days, order[1], mode=pay_mode)
    db.execute("UPDATE orders SET status='paid', mode=%s, updated_at=NOW() WHERE id=%s", (pay_mode, order_id))
    sub_id = resource.get("id") if et.startswith("BILLING") else resource.get("billing_agreement_id")
    if sub_id:
        db.execute(
            """INSERT INTO subscriptions (user_id,product_id,provider,provider_sub_id,period,status,current_period_end,mode)
               VALUES (%s,%s,'paypal',%s,%s,'active',NOW()+(%s||' days')::interval,%s)""",
            (order[1], order[2], sub_id, order[3], str(days), pay_mode),
        )
    amount = float(order[4])
    db.execute(
        """INSERT INTO payments (order_id,user_id,product_id,provider,provider_payment_id,amount,currency,status,raw_json,mode)
           VALUES (%s,%s,%s,'paypal',%s,%s,%s,'succeeded',%s,%s)""",
        (order_id, order[1], order[2], pay_id, amount, order[5], json.dumps(resource), pay_mode),
    )


def _paypal_status(resource: dict, et: str):
    sub_id = resource.get("id")
    if not sub_id:
        return
    status = "cancelled" if "CANCEL" in et or "EXPIRED" in et else "suspended"
    db.execute(
        "UPDATE subscriptions SET status=%s, cancel_at_period_end=TRUE, updated_at=NOW() WHERE provider_sub_id=%s",
        (status, sub_id),
    )
    row = db.execute(
        "SELECT product_id FROM subscriptions WHERE provider_sub_id=%s ORDER BY id DESC LIMIT 1",
        (sub_id,), fetch="one",
    )
    if row:
        db.execute(
            "UPDATE devices_meta SET cancel_at_period_end=TRUE WHERE product_id=%s",
            (row[0],),
        )


def _paypal_refund(resource: dict):
    db.execute(
        """INSERT INTO payments (provider,provider_payment_id,amount,currency,status,raw_json)
           VALUES ('paypal',%s,%s,%s,'refunded',%s)""",
        (
            str(resource.get("id") or ""),
            float((resource.get("amount") or {}).get("total") or 0),
            (resource.get("amount") or {}).get("currency") or "USD",
            json.dumps(resource),
        ),
    )


# ---------- shop (one-time device purchase) + renewal helpers ----------
def _activate_shop_modem(payload: dict, mode: str = "test"):
    meta = payload.get("metadata") or {}
    if meta.get("app") != "ruju-shop":
        return
    order_id = meta.get("order_id")
    if not order_id:
        return
    pay_mode = str(meta.get("mode") or mode or "test")
    amount = float(payload.get("amount") or 0)
    currency = str(payload.get("currency") or "GMD").upper()
    pay_id = str(payload.get("id") or "")
    order = db.execute(
        "SELECT id,amount,currency,status FROM shop_orders WHERE id=%s",
        (order_id,), fetch="one",
    )
    if order and order[3] == "paid":
        return
    if order:
        if abs(amount - float(order[1])) > 0.01 or currency != str(order[2]).upper():
            db.audit("webhook", "shop_modem_amount_mismatch", f"{order_id}:{amount}")
            return
        db.execute(
            "UPDATE shop_orders SET status='paid', mode=%s, updated_at=NOW() WHERE id=%s",
            (pay_mode, order_id),
        )
    else:
        db.execute(
            """INSERT INTO shop_orders
               (id,customer_name,customer_phone,customer_address,quantity,provider,
                amount,currency,status,fulfillment,provider_ref,metadata_json,mode)
               VALUES (%s,%s,%s,%s,%s,'modempay',%s,%s,'paid','new',%s,%s,%s)""",
            (
                order_id,
                str(meta.get("customer_name") or "Shop customer"),
                str(meta.get("customer_phone") or ""),
                str(meta.get("customer_address") or ""),
                max(1, int(meta.get("quantity") or 1)),
                amount, currency, pay_id, json.dumps(meta), pay_mode,
            ),
        )
    db.execute(
        """INSERT INTO payments (provider,provider_payment_id,amount,currency,status,raw_json,mode)
           VALUES ('modempay',%s,%s,%s,'succeeded',%s,%s)""",
        (pay_id, amount, currency, json.dumps(payload), pay_mode),
    )
    db.audit("webhook", "shop_paid_modem", f"{order_id}:{pay_mode}")


def _activate_shop_paypal(resource: dict, et: str, mode: str = "test"):
    custom = ""
    for unit in resource.get("purchase_units") or []:
        custom = str(unit.get("custom_id") or "")
        if custom:
            break
    if not custom:
        custom = str(resource.get("custom_id") or "")
    if not custom.startswith("ruju-shop:"):
        return
    order_id = custom.split(":", 1)[1]
    pay_mode = mode or "test"
    amount_obj = resource.get("amount") or {}
    if not amount_obj and (resource.get("purchase_units") or []):
        amount_obj = (resource.get("purchase_units") or [{}])[0].get("amount") or {}
    amount = float(amount_obj.get("value") or amount_obj.get("total") or 0)
    currency = str(amount_obj.get("currency_code") or amount_obj.get("currency") or "USD").upper()
    pay_id = str(resource.get("id") or "")
    order = db.execute(
        "SELECT id,amount,currency,status,provider_ref FROM shop_orders WHERE id=%s",
        (order_id,), fetch="one",
    )
    if order and order[3] == "paid":
        return
    # Capture if approved but not yet completed.
    if order and et == "CHECKOUT.ORDER.APPROVED" and order[4]:
        try:
            from billing import paypal as pp
            pp.capture_order(pay_mode, order[4])
        except Exception:
            current_app.logger.exception("paypal shop capture from webhook")
            return
    if order:
        db.execute(
            "UPDATE shop_orders SET status='paid', mode=%s, updated_at=NOW() WHERE id=%s",
            (pay_mode, order_id),
        )
    else:
        db.execute(
            """INSERT INTO shop_orders
               (id,customer_name,customer_phone,customer_address,quantity,provider,
                amount,currency,status,fulfillment,provider_ref,metadata_json,mode)
               VALUES (%s,'Shop customer','','',1,'paypal',%s,%s,'paid','new',%s,%s,%s)""",
            (order_id, amount, currency, pay_id, json.dumps({"custom": custom}), pay_mode),
        )
    db.execute(
        """INSERT INTO payments (provider,provider_payment_id,amount,currency,status,raw_json,mode)
           VALUES ('paypal',%s,%s,%s,'succeeded',%s,%s)""",
        (pay_id, amount, currency, json.dumps(resource), pay_mode),
    )
    db.audit("webhook", "shop_paid_paypal", f"{order_id}:{pay_mode}")


def _maybe_capture_shop_paypal(order_id: str):
    order = db.execute(
        "SELECT id,status,provider,provider_ref FROM shop_orders WHERE id=%s",
        (order_id,), fetch="one",
    )
    if not order or order[1] == "paid":
        return
    if order[2] != "paypal" or not order[3]:
        return
    from billing import paypal as pp
    data = pp.capture_order(billing.payment_mode(), order[3])
    status = str(data.get("status") or "").upper()
    if status in ("COMPLETED", "APPROVED"):
        db.execute(
            "UPDATE shop_orders SET status='paid', updated_at=NOW() WHERE id=%s",
            (order_id,),
        )


@bp.get("/api/shop/catalog")
def shop_catalog():
    """Public catalog for the GitHub Pages shop (prices from server only)."""
    if not db.available():
        return jsonify(error="Please wait a moment, getting ready"), 503
    plan = db.plan_row()
    if not plan.get("shop_enabled", True):
        return jsonify(error="Shop is temporarily closed"), 503
    providers = billing.provider_status()
    modem_ok = bool(plan.get("modem_enabled", True) and providers.get("modempay", {}).get("configured"))
    paypal_ok = bool(plan.get("paypal_enabled", True) and providers.get("paypal", {}).get("configured"))
    return jsonify(
        ok=True,
        name=plan.get("shop_name") or "Ruju Quran Player",
        description=plan.get("shop_description") or "",
        price_gmd=float(plan.get("shop_price_gmd") or 0),
        price_usd=float(plan.get("shop_price_usd") or 0),
        currency_gmd="GMD",
        currency_usd="USD",
        providers={
            "modempay": {"enabled": modem_ok, "label": "Modem Pay"},
            "paypal": {"enabled": paypal_ok, "label": "PayPal"},
        },
        mode=billing.payment_mode(),
        box_contents=["Quran Player device", "USB cable", "Quick start guide"],
    )


@bp.post("/api/shop/checkout")
def shop_checkout():
    """Create a one-time checkout. Amount always taken from admin prices."""
    if not db.available():
        return jsonify(error="Please wait a moment, getting ready"), 503
    d = request.get_json(silent=True) or {}
    plan = db.plan_row()
    if not plan.get("shop_enabled", True):
        return _json_error("Shop is temporarily closed", 503)
    provider = str(d.get("provider") or "").lower()
    if provider not in ("modempay", "paypal"):
        return _json_error("Choose PayPal or Modem Pay")
    if provider == "modempay" and not plan.get("modem_enabled", True):
        return _json_error("Modem Pay is unavailable right now")
    if provider == "paypal" and not plan.get("paypal_enabled", True):
        return _json_error("PayPal is unavailable right now")
    name = str(d.get("name") or "").strip()[:80]
    phone = str(d.get("phone") or "").strip()[:40]
    address = str(d.get("address") or "").strip()[:400]
    try:
        qty = max(1, min(10, int(d.get("quantity") or 1)))
    except (TypeError, ValueError):
        qty = 1
    if not name or not phone or not address:
        return _json_error("Please fill in your name, phone and delivery address")
    unit = float(plan["shop_price_gmd"] if provider == "modempay" else plan["shop_price_usd"])
    amount = round(unit * qty, 2)
    currency = "GMD" if provider == "modempay" else "USD"
    order_id = "shop_" + secrets.token_hex(8)
    base = PUBLIC_URL() or request.url_root.rstrip("/")
    db.execute(
        """INSERT INTO shop_orders
           (id,customer_name,customer_phone,customer_address,quantity,provider,amount,currency,status,fulfillment,metadata_json)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'pending','new',%s)""",
        (order_id, name, phone, address, qty, provider, amount, currency,
         json.dumps({"app": "ruju-shop"})),
    )
    try:
        checkout = billing.create_shop_checkout(
            provider=provider, order_id=order_id, amount=amount, currency=currency,
            customer_email=str(d.get("email") or "shop@ruju.app"),
            customer_name=name, quantity=qty,
            return_url=f"{base}/pay/success?order={order_id}",
            cancel_url=f"{db.site_url()}/shop/?cancelled=1",
        )
    except Exception as ex:
        db.execute("UPDATE shop_orders SET status='failed', updated_at=NOW() WHERE id=%s", (order_id,))
        return _json_error(str(ex), 502)
    db.execute(
        "UPDATE shop_orders SET provider_ref=%s, updated_at=NOW() WHERE id=%s",
        (checkout.get("provider_ref") or "", order_id),
    )
    return jsonify(ok=True, order_id=order_id, checkout_url=checkout["checkout_url"])


@bp.get("/api/shop/orders/<oid>")
def shop_order_status(oid):
    oid = str(oid or "").strip()
    row = db.execute(
        "SELECT id,status,fulfillment,amount,currency,quantity FROM shop_orders WHERE id=%s",
        (oid,), fetch="one",
    )
    if not row:
        return _json_error("Order not found", 404)
    return jsonify(
        order_id=row[0], status=row[1], fulfillment=row[2],
        amount=float(row[3]), currency=row[4], quantity=int(row[5]),
        paid=row[1] == "paid",
    )


@bp.get("/api/user/subscription-status")
@require_user
def subscription_status():
    """Pro status + renewal reminders for the app (7/3/1 days before Modem period ends)."""
    rows = db.execute(
        """SELECT product_id, name, plan, plan_expires_at, trial_ends_at, cancel_at_period_end,
                  COALESCE(pro_mode,'')
           FROM devices_meta WHERE owner_user_id=%s ORDER BY claimed_at DESC NULLS LAST""",
        (g.user["id"],), fetch="all",
    ) or []
    devices = []
    any_pro = False
    reminders = []
    now = _now()
    active_mode = billing.payment_mode()
    for r in rows:
        plan, exp = _effective_plan({"plan": r[2], "plan_expires_at": r[3], "trial_ends_at": r[4]})
        pro_mode = (r[6] or active_mode or "test").lower()
        is_pro = plan == "pro" and pro_mode == active_mode
        any_pro = any_pro or is_pro
        days_left = None
        if exp:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            days_left = int((exp - now).total_seconds() // 86400)
        # Modem Pay: period purchase (no auto card renew). Remind at 7, 3, 1 days.
        if is_pro and days_left is not None and days_left in (7, 3, 1, 0):
            reminders.append({
                "product_id": r[0],
                "name": r[1],
                "days_left": max(0, days_left),
                "message": (
                    "Subscription ended — renew to use AI"
                    if days_left <= 0
                    else f"Your Pro access ends in {max(0, days_left)} day(s). Renew now so you keep AI."
                ),
            })
        if not is_pro and r[2] == "pro" and pro_mode == active_mode:
            reminders.append({
                "product_id": r[0],
                "name": r[1],
                "days_left": 0,
                "message": "Subscription ended, renew to use AI",
            })
        devices.append({
            "id": r[0], "name": r[1], "plan": "pro" if is_pro else "free",
            "plan_expires_at": exp.isoformat() if exp else None,
            "cancel_at_period_end": bool(r[5]),
            "days_left": days_left,
            "you_are_pro": is_pro,
            "pro_mode": pro_mode,
        })
    return jsonify(
        any_pro=any_pro, devices=devices, reminders=reminders,
        grace_days=_grace_days(), mode=active_mode,
        modem_renewal_mode="manual_period",
    )
