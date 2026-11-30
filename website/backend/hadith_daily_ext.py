"""Daily Hadith (Pro) — user/device APIs, favourites, history, cycle state."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request

import db

bp = Blueprint("hadith_daily_ext", __name__)

TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _err(message: str, code: int = 400):
    from app import error
    return error(message, code)


def _require_db():
    if not db.available():
        raise RuntimeError("DATABASE_URL required")


def _norm_time(raw: str) -> str | None:
    m = TIME_RE.match(str(raw or "").strip())
    if not m:
        return None
    h, mn = int(m.group(1)), int(m.group(2))
    if h < 0 or h > 23 or mn < 0 or mn > 59:
        return None
    return f"{h:02d}:{mn:02d}"


def normalize_hadith_daily(hd: dict | None) -> dict[str, Any]:
    from companion import DEFAULT_COMPANION
    base = dict(DEFAULT_COMPANION.get("hadith_daily") or {"count": 1, "times": []})
    if not isinstance(hd, dict):
        return base
    cnt = int(hd.get("count", base.get("count", 1)) or 0)
    cnt = max(0, min(5, cnt))
    times: list[str] = []
    for t in hd.get("times") or []:
        nt = _norm_time(str(t))
        if nt and nt not in times:
            times.append(nt)
        if len(times) >= 5:
            break
    times.sort()
    return {"count": cnt, "times": times}


def _hadith_index() -> dict[str, Any]:
    if not db.available():
        return {"version": 0, "count": 0, "items": []}
    row = db.execute(
        "SELECT index_json FROM pro_content_index WHERE kind='hadith'", fetch="one",
    )
    if not row or not row[0]:
        return {"version": 0, "count": 0, "items": []}
    try:
        idx = json.loads(row[0] or "{}")
    except Exception:
        return {"version": 0, "count": 0, "items": []}
    if not isinstance(idx, dict):
        return {"version": 0, "count": 0, "items": []}
    items = idx.get("items") if isinstance(idx.get("items"), list) else []
    return {
        "version": int(idx.get("version") or 0),
        "count": int(idx.get("count") or len(items)),
        "items": items,
    }


def _catalog_numbers(idx: dict) -> list[int]:
    out: list[int] = []
    for it in idx.get("items") or []:
        if not isinstance(it, dict):
            continue
        try:
            n = int(it.get("number") or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            out.append(n)
    return sorted(set(out))


def _title_for(idx: dict, number: int) -> str:
    for it in idx.get("items") or []:
        if int(it.get("number") or 0) == number:
            return str(it.get("title") or "")[:120]
    return ""


def _load_cycle(product_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT seen_json FROM device_hadith_state WHERE product_id=%s",
        (product_id,), fetch="one",
    )
    if not row or not row[0]:
        return {"seen": []}
    try:
        obj = json.loads(row[0] or "{}")
        return obj if isinstance(obj, dict) else {"seen": []}
    except Exception:
        return {"seen": []}


def _save_cycle(product_id: str, state: dict[str, Any]) -> None:
    raw = json.dumps(state, separators=(",", ":"), ensure_ascii=True)
    db.execute(
        """INSERT INTO device_hadith_state (product_id, seen_json, updated_at)
           VALUES (%s, %s, NOW())
           ON CONFLICT (product_id) DO UPDATE
           SET seen_json=EXCLUDED.seen_json, updated_at=NOW()""",
        (product_id, raw),
    )


def _pick_numbers(product_id: str, need: int, catalog: list[int]) -> list[int]:
    if need <= 0 or not catalog:
        return []
    state = _load_cycle(product_id)
    seen = {int(x) for x in (state.get("seen") or []) if int(x) > 0}
    picks: list[int] = []
    for _ in range(need):
        nxt = None
        for n in catalog:
            if n not in seen:
                nxt = n
                break
        if nxt is None:
            seen = set()
            nxt = catalog[0]
        picks.append(nxt)
        seen.add(nxt)
    state["seen"] = sorted(seen)
    _save_cycle(product_id, state)
    return picks


def _device_tz(product_id: str) -> ZoneInfo:
    try:
        row = db.execute(
            "SELECT settings_json FROM devices_meta WHERE product_id=%s",
            (product_id,), fetch="one",
        )
        if row and row[0]:
            sj = json.loads(row[0] or "{}")
            tz = str(sj.get("timezone") or "").strip()
            if tz:
                return ZoneInfo(tz)
    except Exception:
        pass
    return ZoneInfo("UTC")


def _today_key(tz: ZoneInfo) -> str:
    return datetime.now(tz).strftime("%Y-%m-%d")


def _day_state(product_id: str, tz: ZoneInfo) -> dict[str, Any]:
    state = _load_cycle(product_id)
    day = _today_key(tz)
    if state.get("day") != day:
        state["day"] = day
        state["picks"] = []
        state["fired_slots"] = 0
        _save_cycle(product_id, state)
    return state


def _ensure_today_picks(product_id: str, count: int, catalog: list[int], tz: ZoneInfo) -> list[int]:
    state = _day_state(product_id, tz)
    picks = state.get("picks") or []
    if not isinstance(picks, list):
        picks = []
    picks = [int(x) for x in picks if int(x) > 0]
    if len(picks) < count:
        extra = _pick_numbers(product_id, count - len(picks), catalog)
        picks.extend(extra)
        state = _load_cycle(product_id)
        state["picks"] = picks[:count]
        state["day"] = _today_key(tz)
        _save_cycle(product_id, state)
        picks = state["picks"]
    return picks[:count]


def _owned_pid(user_id: int, pid: str | None) -> str | None:
    if not pid:
        row = db.execute(
            """SELECT product_id FROM devices_meta WHERE owner_user_id=%s
               ORDER BY product_id LIMIT 1""",
            (user_id,), fetch="one",
        )
        return str(row[0]) if row else None
    row = db.execute(
        "SELECT product_id FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
        (pid, user_id), fetch="one",
    )
    return str(row[0]) if row else None


def _user_any_pro(user_id: int) -> bool:
    rows = db.execute(
        "SELECT product_id, plan, plan_expires_at, trial_ends_at FROM devices_meta WHERE owner_user_id=%s",
        (user_id,), fetch="all",
    ) or []
    from user_app import device_has_pro
    for r in rows:
        if device_has_pro(str(r[0])):
            return True
    return False


def _device_settings_block(pid: str) -> dict[str, Any]:
    import companion as companion_mod
    raw = companion_mod.load_raw(pid)
    return normalize_hadith_daily(raw.get("hadith_daily"))


@bp.get("/api/user/hadith/daily")
def user_hadith_daily():
    from user_app import device_has_pro
    user, _ = __import__("user_app", fromlist=["_user_by_session"])._user_by_session()
    if not user:
        return _err("Login required", 401)
    _require_db()
    pid = str(request.args.get("pid") or "").strip()
    pid = _owned_pid(int(user["id"]), pid or None)
    if not pid:
        return _err("Device not found", 404)
    settings = _device_settings_block(pid)
    idx = _hadith_index()
    catalog = _catalog_numbers(idx)
    pro = device_has_pro(pid)
    pro_required = not pro
    if settings["count"] <= 0 or not catalog or pro_required:
        return jsonify(
            pro_required=pro_required,
            product_id=pid,
            settings=settings,
            version=idx.get("version", 0),
            date=_today_key(_device_tz(pid)),
            items=[],
            times=settings.get("times") or [],
        )
    tz = _device_tz(pid)
    picks = _ensure_today_picks(pid, settings["count"], catalog, tz)
    items = [
        {"number": n, "title": _title_for(idx, n)}
        for n in picks
    ]
    return jsonify(
        pro_required=False,
        product_id=pid,
        settings=settings,
        version=idx.get("version", 0),
        date=_today_key(tz),
        items=items,
        times=settings.get("times") or [],
    )


@bp.get("/api/user/hadith/item/<int:number>")
def user_hadith_item(number: int):
    user, _ = __import__("user_app", fromlist=["_user_by_session"])._user_by_session()
    if not user:
        return _err("Login required", 401)
    if number < 1 or number > 9999:
        return _err("Invalid number", 400)
    _require_db()
    if not _user_any_pro(int(user["id"])):
        return jsonify(error="pro_required", message="Pro required"), 402
    key = f"{number:03d}.json"
    row = db.execute(
        "SELECT json_body FROM pro_content WHERE kind='hadith' AND item_key=%s",
        (key,), fetch="one",
    )
    if not row or not row[0]:
        return _err("Not found", 404)
    try:
        payload = json.loads(row[0])
    except Exception:
        return _err("Bad content", 500)
    if not isinstance(payload, dict):
        return _err("Not found", 404)
    return jsonify(payload)


@bp.route("/api/user/hadith/favourites", methods=["GET", "POST"])
def user_hadith_favourites_route():
    if request.method == "GET":
        user, _ = __import__("user_app", fromlist=["_user_by_session"])._user_by_session()
        if not user:
            return _err("Login required", 401)
        _require_db()
        rows = db.execute(
            """SELECT number, created_at FROM hadith_favourites
               WHERE user_id=%s ORDER BY created_at DESC""",
            (int(user["id"]),), fetch="all",
        ) or []
        return jsonify(numbers=[int(r[0]) for r in rows])
    user, sess = __import__("user_app", fromlist=["_user_by_session"])._user_by_session()
    if not user:
        return _err("Login required", 401)
    import hmac
    token = request.headers.get("X-CSRF-Token") or (request.get_json(silent=True) or {}).get("csrf") or ""
    if not sess or not hmac.compare_digest(str(token), str(sess["csrf"])):
        return _err("Bad CSRF token", 403)
    _require_db()
    d = request.get_json(silent=True) or {}
    try:
        number = int(d.get("number") or 0)
    except (TypeError, ValueError):
        return _err("number required", 400)
    if number < 1:
        return _err("Invalid number", 400)
    uid = int(user["id"])
    exists = db.execute(
        "SELECT 1 FROM hadith_favourites WHERE user_id=%s AND number=%s",
        (uid, number), fetch="one",
    )
    if exists:
        db.execute("DELETE FROM hadith_favourites WHERE user_id=%s AND number=%s", (uid, number))
        fav = False
    else:
        db.execute(
            "INSERT INTO hadith_favourites (user_id, number) VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (uid, number),
        )
        fav = True
    return jsonify(ok=True, number=number, favourite=fav)


@bp.get("/api/user/hadith/history")
def user_hadith_history_list():
    user, _ = __import__("user_app", fromlist=["_user_by_session"])._user_by_session()
    if not user:
        return _err("Login required", 401)
    _require_db()
    try:
        limit = min(100, max(1, int(request.args.get("limit") or 50)))
    except (TypeError, ValueError):
        limit = 50
    rows = db.execute(
        """SELECT number, product_id, created_at FROM hadith_history
           WHERE user_id=%s ORDER BY created_at DESC LIMIT %s""",
        (int(user["id"]), limit), fetch="all",
    ) or []
    return jsonify(history=[{
        "number": int(r[0]),
        "product_id": r[1] or "",
        "created_at": r[2].isoformat() if r[2] else None,
    } for r in rows])


@bp.post("/api/user/hadith/history")
def user_hadith_history_add():
    user, sess = __import__("user_app", fromlist=["_user_by_session"])._user_by_session()
    if not user:
        return _err("Login required", 401)
    import hmac
    token = request.headers.get("X-CSRF-Token") or (request.get_json(silent=True) or {}).get("csrf") or ""
    if not sess or not hmac.compare_digest(str(token), str(sess["csrf"])):
        return _err("Bad CSRF token", 403)
    _require_db()
    d = request.get_json(silent=True) or {}
    try:
        number = int(d.get("number") or 0)
    except (TypeError, ValueError):
        return _err("number required", 400)
    if number < 1:
        return _err("Invalid number", 400)
    pid = str(d.get("product_id") or "").strip()
    if pid:
        owned = db.execute(
            "SELECT 1 FROM devices_meta WHERE product_id=%s AND owner_user_id=%s",
            (pid, int(user["id"])), fetch="one",
        )
        if not owned:
            pid = ""
    db.execute(
        "INSERT INTO hadith_history (user_id, number, product_id) VALUES (%s,%s,%s)",
        (int(user["id"]), number, pid or None),
    )
    return jsonify(ok=True)


@bp.get("/api/device/hadith/daily")
def device_hadith_daily():
    from app import device_id
    from user_app import device_has_pro
    pid = device_id(persist_seen=True)
    if not pid:
        return _err("Bad device login", 401)
    if not db.available():
        return jsonify(numbers=[], count=0, pro=0)
    settings = _device_settings_block(pid)
    idx = _hadith_index()
    catalog = _catalog_numbers(idx)
    pro = device_has_pro(pid)
    if settings["count"] <= 0 or not catalog or not pro:
        return jsonify(
            numbers=[],
            count=0,
            pro=1 if pro else 0,
            settings=settings,
            date=_today_key(_device_tz(pid)),
        )
    tz = _device_tz(pid)
    now = datetime.now(tz)
    hm = now.strftime("%H:%M")
    times = list(settings.get("times") or [])
    state = _day_state(pid, tz)
    picks = _ensure_today_picks(pid, settings["count"], catalog, tz)
    fired = int(state.get("fired_slots") or 0)
    out_nums: list[int] = []
    for i, t in enumerate(times[: settings["count"]]):
        if t == hm and i < len(picks) and not (fired & (1 << i)):
            out_nums.append(picks[i])
            fired |= 1 << i
    if out_nums:
        state["fired_slots"] = fired
        state["picks"] = picks
        state["day"] = _today_key(tz)
        _save_cycle(pid, state)
    return jsonify(
        numbers=out_nums,
        count=settings["count"],
        pro=1,
        settings=settings,
        picks=picks,
        date=_today_key(tz),
        now=hm,
    )