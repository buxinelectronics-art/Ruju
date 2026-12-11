"""Islamic teaching screens/lessons — stored & served from GitHub Pages (not Render)."""
from __future__ import annotations

import json
import threading
from typing import Any

from flask import Blueprint, jsonify, request

import db

bp = Blueprint("teach_ext", __name__)

DOCS_TEACH = "website/docs/teach"
SCREENS_PATH = f"{DOCS_TEACH}/screens.json"

# Must match companion UI_MENU_OPTIONAL teach ids + firmware keys.
TEACH_SCREEN_IDS = (
    "faith", "pillars", "prayer_g", "ramadan_g", "hajj", "calendar", "prophets",
    "manners", "family", "janazah", "quran_b", "quiz", "newmuslim", "lectures", "daily",
)


def _err(msg: str, code: int = 400):
    return jsonify(error=msg), code


def _gh():
    import github_ops as gh
    if not gh.configured():
        raise RuntimeError("GitHub not configured")
    return gh


def _load_screens() -> dict[str, Any]:
    gh = _gh()
    raw = gh.get_file_bytes(SCREENS_PATH)
    if not raw:
        return {"version": 1, "screens": []}
    try:
        obj = json.loads(raw.decode("utf-8"))
        return obj if isinstance(obj, dict) else {"version": 1, "screens": []}
    except Exception:
        return {"version": 1, "screens": []}


def _save_screens(obj: dict[str, Any], message: str) -> None:
    gh = _gh()
    data = json.dumps(obj, ensure_ascii=True, indent=2).encode("utf-8") + b"\n"
    gh.put_file(SCREENS_PATH, data, message)


def _lesson_path(screen_id: str, lesson_id: str) -> str:
    sid = "".join(c for c in screen_id if c.isalnum() or c in "_-")[:32]
    lid = "".join(c for c in lesson_id if c.isalnum() or c in "_-")[:32]
    return f"{DOCS_TEACH}/{sid}/{lid}.json"


def _index_path(screen_id: str) -> str:
    sid = "".join(c for c in screen_id if c.isalnum() or c in "_-")[:32]
    return f"{DOCS_TEACH}/{sid}/index.json"


def _rebuild_index(screen_id: str) -> None:
    gh = _gh()
    prefix = f"{DOCS_TEACH}/{screen_id}/"
    items = []
    try:
        paths = gh.list_prefix(prefix)
    except Exception:
        paths = []
    for path in sorted(paths):
        if path.endswith("/index.json") or not path.endswith(".json"):
            continue
        raw = gh.get_file_bytes(path)
        if not raw:
            continue
        try:
            les = json.loads(raw.decode("utf-8"))
        except Exception:
            continue
        if not isinstance(les, dict):
            continue
        lid = str(les.get("id") or path.rsplit("/", 1)[-1].replace(".json", ""))
        items.append({
            "id": lid,
            "title": str(les.get("title") or lid)[:80],
            "type": "AUDIO" if (les.get("audio") and not les.get("pages")) else "TEXT",
            "reviewed": bool(les.get("reviewed")),
        })
    idx = {"version": 1, "screen": screen_id, "count": len(items), "items": items}
    gh.put_file(
        _index_path(screen_id),
        json.dumps(idx, ensure_ascii=True, indent=2).encode("utf-8") + b"\n",
        f"teach: index {screen_id}",
    )


@bp.get("/api/admin/teach/screens")
def admin_screens_get():
    try:
        return jsonify(ok=True, catalog=_load_screens(), teach_ids=list(TEACH_SCREEN_IDS))
    except Exception as ex:
        return _err(str(ex), 502)


@bp.put("/api/admin/teach/screens")
def admin_screens_put():
    """Replace screens catalog and publish to GitHub Pages immediately."""
    d = request.get_json(silent=True) or {}
    screens = d.get("screens")
    if not isinstance(screens, list):
        return _err("screens array required")
    clean = []
    seen = set()
    for i, s in enumerate(screens):
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip().lower()[:32]
        if not sid or sid in seen:
            continue
        if sid not in TEACH_SCREEN_IDS:
            continue
        seen.add(sid)
        clean.append({
            "id": sid,
            "title": str(s.get("title") or sid)[:48],
            "icon": str(s.get("icon") or sid[:1].upper())[:4],
            "type": "AUDIO" if str(s.get("type") or "").upper() == "AUDIO" else "TEXT",
            "hidden": bool(s.get("hidden")),
            "order": int(s.get("order") if s.get("order") is not None else i + 1),
            "reviewed": bool(s.get("reviewed")),
        })
    clean.sort(key=lambda x: x["order"])
    obj = {"version": int(d.get("version") or 1) + 0, "screens": clean}
    obj["version"] = max(1, int(obj.get("version") or 1))
    try:
        _save_screens(obj, "teach: update screens catalog")
        if db.available():
            db.audit("admin", "teach_screens", f"n={len(clean)}")
        return jsonify(ok=True, catalog=obj, published=True)
    except Exception as ex:
        return _err(str(ex), 502)


@bp.get("/api/admin/teach/<screen_id>/lessons")
def admin_lessons_list(screen_id: str):
    try:
        gh = _gh()
        raw = gh.get_file_bytes(_index_path(screen_id))
        if not raw:
            return jsonify(ok=True, screen=screen_id, count=0, items=[])
        idx = json.loads(raw.decode("utf-8"))
        return jsonify(ok=True, screen=screen_id, **(idx if isinstance(idx, dict) else {}))
    except Exception as ex:
        return _err(str(ex), 502)


@bp.get("/api/admin/teach/<screen_id>/lessons/<lesson_id>")
def admin_lesson_get(screen_id: str, lesson_id: str):
    try:
        gh = _gh()
        raw = gh.get_file_bytes(_lesson_path(screen_id, lesson_id))
        if not raw:
            return _err("Not found", 404)
        return jsonify(ok=True, lesson=json.loads(raw.decode("utf-8")))
    except Exception as ex:
        return _err(str(ex), 502)


@bp.put("/api/admin/teach/<screen_id>/lessons/<lesson_id>")
def admin_lesson_put(screen_id: str, lesson_id: str):
    """Save one small lesson JSON to GitHub Pages (fire-and-forget index rebuild)."""
    d = request.get_json(silent=True) or {}
    pages = d.get("pages") if isinstance(d.get("pages"), list) else []
    pages_clean = []
    for p in pages[:12]:
        t = str(p or "").strip()
        if t:
            pages_clean.append(t[:900])  # keep each page small for ESP32
    lesson = {
        "id": lesson_id[:32],
        "title": str(d.get("title") or lesson_id)[:80],
        "lang": str(d.get("lang") or "en")[:8],
        "reviewed": bool(d.get("reviewed")),
        "pages": pages_clean,
        "audio": str(d.get("audio") or d.get("audio_url") or "").strip()[:500],
    }
    try:
        gh = _gh()
        gh.put_file(
            _lesson_path(screen_id, lesson_id),
            json.dumps(lesson, ensure_ascii=True, indent=2).encode("utf-8") + b"\n",
            f"teach: lesson {screen_id}/{lesson_id}",
        )
        # Rebuild index in background so the HTTP response returns quickly.
        threading.Thread(target=_rebuild_index, args=(screen_id,), daemon=True).start()
        if db.available():
            db.audit("admin", "teach_lesson", f"{screen_id}/{lesson_id}")
        return jsonify(ok=True, lesson=lesson, published=True)
    except Exception as ex:
        return _err(str(ex), 502)


@bp.delete("/api/admin/teach/<screen_id>/lessons/<lesson_id>")
def admin_lesson_delete(screen_id: str, lesson_id: str):
    try:
        gh = _gh()
        # GitHub delete via put empty is not allowed; use API delete if available.
        info = gh.get_file(_lesson_path(screen_id, lesson_id))
        if not info:
            return _err("Not found", 404)
        # github_ops may not expose delete — hide by empty pages + title
        lesson = {
            "id": lesson_id[:32], "title": "(removed)", "lang": "en",
            "reviewed": False, "pages": [], "audio": "", "hidden": True,
        }
        gh.put_file(
            _lesson_path(screen_id, lesson_id),
            json.dumps(lesson, ensure_ascii=True, indent=2).encode("utf-8") + b"\n",
            f"teach: hide {screen_id}/{lesson_id}",
        )
        threading.Thread(target=_rebuild_index, args=(screen_id,), daemon=True).start()
        return jsonify(ok=True)
    except Exception as ex:
        return _err(str(ex), 502)


@bp.post("/api/admin/teach/publish")
def admin_teach_publish():
    """Re-publish screens.json (idempotent bump) — content already on Pages."""
    try:
        cat = _load_screens()
        cat["version"] = int(cat.get("version") or 1) + 1
        _save_screens(cat, "teach: publish bump")
        return jsonify(ok=True, catalog=cat, published=True)
    except Exception as ex:
        return _err(str(ex), 502)
