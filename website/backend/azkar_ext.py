"""Daily Azkar — Neon-backed admin + user/device APIs (free on device)."""
from __future__ import annotations

import json
from typing import Any

from flask import Blueprint, Response, jsonify, request

import db

try:
    import github_ops as gh
    import storage
except Exception:
    gh = None  # type: ignore
    storage = None  # type: ignore

bp = Blueprint("azkar_ext", __name__)

SESSIONS = ("morning", "afternoon", "night", "after_prayer", "waking")


def _err(message: str, code: int = 400):
    from app import error
    return error(message, code)


def _session_ok(s: str) -> bool:
    return s in SESSIONS


def _bump_version() -> int:
    row = db.execute(
        """UPDATE azkar_meta SET version=version+1, updated_at=NOW() WHERE id=1
           RETURNING version""",
        fetch="one",
    )
    return int(row[0]) if row else 1


def _version() -> int:
    row = db.execute("SELECT version FROM azkar_meta WHERE id=1", fetch="one")
    return int(row[0] or 1) if row else 1


def _title(translit: str) -> str:
    t = (translit or "").strip().split("\n")[0]
    return (t[:56] or "Azkar").strip()


def _audio_url(row: tuple) -> str:
    url = str(row[8] or "").strip()
    if url:
        return url
    if storage and row[9] and row[10]:
        entry = {"provider": row[9], "key": row[10], "url": ""}
        return str(storage.public_play_url(entry, f"azkar/{row[0]}.mp3", _version()) or "")
    return ""


def _row_dict(row: tuple) -> dict[str, Any]:
    return {
        "id": row[0],
        "session": row[1],
        "sort_order": row[2],
        "arabic": row[3] or "",
        "translit": row[4] or "",
        "meaning": row[5] or "",
        "repeat_count": int(row[6] or 1),
        "source": row[7] or "",
        "audio_url": row[8] or "",
        "audio_provider": row[9] or "",
        "audio_key": row[10] or "",
        "created_at": row[11].isoformat() if len(row) > 11 and row[11] else None,
    }


def _compact(row: tuple) -> dict[str, Any]:
    return {
        "id": row[0],
        "title": _title(row[4]),
        "translit": (row[4] or "")[:240],
        "meaning": (row[5] or "")[:400],
        "repeat": int(row[6] or 1),
        "source": (row[7] or "")[:160],
        "url": _audio_url(row),
    }


def _require_db():
    if not db.available():
        raise RuntimeError("DATABASE_URL required")


def _validate_fields(d: dict) -> dict:
    session = str(d.get("session") or "").strip().lower()
    if not _session_ok(session):
        raise ValueError(f"session must be one of: {', '.join(SESSIONS)}")
    repeat = int(d.get("repeat_count") or d.get("repeat") or 1)
    repeat = max(1, min(repeat, 999))
    return {
        "session": session,
        "arabic": str(d.get("arabic") or "")[:8000],
        "translit": str(d.get("translit") or "")[:4000],
        "meaning": str(d.get("meaning") or "")[:8000],
        "repeat_count": repeat,
        "source": str(d.get("source") or "")[:300],
    }


@bp.get("/api/admin/azkar")
def admin_list():
    _require_db()
    session = str(request.args.get("session") or "").strip().lower()
    if session and not _session_ok(session):
        return _err("Invalid session")
    if session:
        rows = db.execute(
            """SELECT id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                      audio_url, audio_provider, audio_key, created_at
               FROM azkar_items WHERE session=%s ORDER BY sort_order, id""",
            (session,), fetch="all",
        ) or []
    else:
        rows = db.execute(
            """SELECT id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                      audio_url, audio_provider, audio_key, created_at
               FROM azkar_items ORDER BY session, sort_order, id""",
            fetch="all",
        ) or []
    return jsonify(version=_version(), items=[_row_dict(r) for r in rows])


@bp.post("/api/admin/azkar")
def admin_create():
    _require_db()
    d = request.get_json(silent=True) or {}
    try:
        fields = _validate_fields(d)
    except ValueError as ex:
        return _err(str(ex))
    mx = db.execute(
        "SELECT COALESCE(MAX(sort_order), -1) FROM azkar_items WHERE session=%s",
        (fields["session"],), fetch="one",
    )
    sort_order = int(mx[0] or -1) + 1
    row = db.execute(
        """INSERT INTO azkar_items
           (session, sort_order, arabic, translit, meaning, repeat_count, source)
           VALUES (%s,%s,%s,%s,%s,%s,%s)
           RETURNING id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                     audio_url, audio_provider, audio_key, created_at""",
        (
            fields["session"], sort_order,
            fields["arabic"], fields["translit"], fields["meaning"],
            fields["repeat_count"], fields["source"],
        ),
        fetch="one",
    )
    ver = _bump_version()
    db.audit("admin", "azkar_create", f"{row[0]}:{fields['session']}")
    return jsonify(ok=True, version=ver, item=_row_dict(row))


@bp.patch("/api/admin/azkar/<int:item_id>")
def admin_patch(item_id: int):
    _require_db()
    cur = db.execute(
        """SELECT id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                  audio_url, audio_provider, audio_key, created_at
           FROM azkar_items WHERE id=%s""",
        (item_id,), fetch="one",
    )
    if not cur:
        return _err("Not found", 404)
    d = dict(request.get_json(silent=True) or {})
    if request.form:
        for k in request.form:
            if k != "file":
                d[k] = request.form[k]
    session = str(d.get("session") or cur[1]).strip().lower()
    if not _session_ok(session):
        return _err("Invalid session")
    arabic = str(d.get("arabic", cur[3]) or "")
    translit = str(d.get("translit", cur[4]) or "")
    meaning = str(d.get("meaning", cur[5]) or "")
    source = str(d.get("source", cur[7]) or "")
    repeat_count = max(1, min(int(d.get("repeat_count", cur[6]) or 1), 999))
    audio_url, audio_provider, audio_key = cur[8], cur[9], cur[10]
    if request.files.get("file") or request.form.get("link"):
        from app import _ingest_audio, _audio_provider
        try:
            provider = _audio_provider(request.form)
            stem = f"{item_id:05d}"
            stored = _ingest_audio(
                file_storage=request.files.get("file"),
                link=str(request.form.get("link") or ""),
                provider=provider,
                docs_rel=f"azkar/{stem}.mp3",
                object_key=storage.object_key_for("azkar", f"{stem}.mp3"),
                max_bytes=5 * 1024 * 1024,
                max_kbps=None,
            )
            play = storage.public_play_url(stored.meta(), f"azkar/{stem}.mp3", _version())
            audio_url = play or ""
            audio_provider = stored.provider
            audio_key = stored.key
        except Exception as ex:
            return _err(str(ex))
    db.execute(
        """UPDATE azkar_items SET session=%s, arabic=%s, translit=%s, meaning=%s,
           repeat_count=%s, source=%s, audio_url=%s, audio_provider=%s, audio_key=%s
           WHERE id=%s""",
        (
            session, arabic, translit, meaning, repeat_count, source,
            audio_url, audio_provider, audio_key, item_id,
        ),
    )
    ver = _bump_version()
    row = db.execute(
        """SELECT id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                  audio_url, audio_provider, audio_key, created_at
           FROM azkar_items WHERE id=%s""",
        (item_id,), fetch="one",
    )
    db.audit("admin", "azkar_patch", str(item_id))
    return jsonify(ok=True, version=ver, item=_row_dict(row))


@bp.delete("/api/admin/azkar/<int:item_id>")
def admin_delete(item_id: int):
    _require_db()
    row = db.execute("SELECT id FROM azkar_items WHERE id=%s", (item_id,), fetch="one")
    if not row:
        return _err("Not found", 404)
    db.execute("DELETE FROM azkar_items WHERE id=%s", (item_id,))
    ver = _bump_version()
    db.audit("admin", "azkar_delete", str(item_id))
    return jsonify(ok=True, version=ver)


@bp.post("/api/admin/azkar/reorder")
def admin_reorder():
    _require_db()
    d = request.get_json(silent=True) or {}
    session = str(d.get("session") or "").strip().lower()
    ids = d.get("ids") or d.get("order") or []
    if not _session_ok(session):
        return _err("Invalid session")
    if not isinstance(ids, list) or not ids:
        return _err("ids required")
    for i, raw_id in enumerate(ids):
        try:
            iid = int(raw_id)
        except (TypeError, ValueError):
            return _err("ids must be integers")
        db.execute(
            "UPDATE azkar_items SET sort_order=%s WHERE id=%s AND session=%s",
            (i, iid, session),
        )
    ver = _bump_version()
    return jsonify(ok=True, version=ver)


@bp.post("/api/admin/azkar/import-excel")
def admin_import_excel():
    _require_db()
    if not gh:
        return _err("Excel import unavailable", 503)
    raw = b""
    if request.files.get("file"):
        raw = request.files["file"].read()
    elif request.data:
        raw = request.data
    if not raw:
        d = request.get_json(silent=True) or {}
        rows = d.get("rows")
        if isinstance(rows, list):
            return _import_rows(rows)
        return _err("Upload an .xlsx file")
    rows, errors = gh.parse_azkar_xlsx(raw)
    if errors:
        return jsonify(ok=False, errors=errors)
    if not rows:
        return _err("No rows found")
    return _import_rows(rows)


def _import_rows(rows: list[dict]) -> Any:
    _require_db()
    added = 0
    for r in rows:
        fields = _validate_fields(r)
        mx = db.execute(
            "SELECT COALESCE(MAX(sort_order), -1) FROM azkar_items WHERE session=%s",
            (fields["session"],), fetch="one",
        )
        sort_order = int(mx[0] or -1) + 1
        db.execute(
            """INSERT INTO azkar_items
               (session, sort_order, arabic, translit, meaning, repeat_count, source)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (
                fields["session"], sort_order,
                fields["arabic"], fields["translit"], fields["meaning"],
                fields["repeat_count"], fields["source"],
            ),
        )
        added += 1
    ver = _bump_version()
    db.audit("admin", "azkar_import", str(added))
    return jsonify(ok=True, version=ver, added=added)


def fetch_session_items(session: str, *, include_arabic: bool) -> list[dict]:
    if not db.available():
        return []
    rows = db.execute(
        """SELECT id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                  audio_url, audio_provider, audio_key, created_at
           FROM azkar_items WHERE session=%s ORDER BY sort_order, id""",
        (session,), fetch="all",
    ) or []
    out = []
    for r in rows:
        item = _compact(r)
        if include_arabic:
            item["arabic"] = r[3] or ""
        out.append(item)
    return out


@bp.get("/api/device/azkar/index")
def device_azkar_index():
    from app import device_id
    pid = device_id(persist_seen=True)
    if not pid:
        return _err("Bad device login", 401)
    if not db.available():
        raw = json.dumps({"version": 0, "sessions": {}}, separators=(",", ":"))
        return Response(raw, mimetype="application/json")
    session = str(request.args.get("session") or "").strip().lower()
    ver = _version()
    if session:
        if not _session_ok(session):
            return _err("Invalid session")
        items = fetch_session_items(session, include_arabic=False)
        payload = {
            "version": ver,
            "session": session,
            "count": len(items),
            "items": items,
        }
    else:
        sessions: dict[str, Any] = {}
        for s in SESSIONS:
            items = fetch_session_items(s, include_arabic=False)
            if items:
                sessions[s] = {"count": len(items), "items": items}
        payload = {"version": ver, "sessions": sessions}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return Response(raw, mimetype="application/json")


@bp.get("/api/device/azkar/<int:item_id>")
def device_azkar_item(item_id: int):
    from app import device_id
    pid = device_id(persist_seen=True)
    if not pid:
        return _err("Bad device login", 401)
    if not db.available():
        return _err("Not found", 404)
    row = db.execute(
        """SELECT id, session, sort_order, arabic, translit, meaning, repeat_count, source,
                  audio_url, audio_provider, audio_key, created_at
           FROM azkar_items WHERE id=%s""",
        (item_id,), fetch="one",
    )
    if not row:
        return _err("Not found", 404)
    payload = {
        "id": row[0],
        "session": row[1],
        "title": _title(row[4]),
        "translit": row[4] or "",
        "meaning": row[5] or "",
        "repeat": int(row[6] or 1),
        "source": row[7] or "",
        "url": _audio_url(row),
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return Response(raw, mimetype="application/json")