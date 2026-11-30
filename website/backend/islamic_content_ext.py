"""Admin + user + device APIs for Dua and 99 Names — audio-first (text fields optional/legacy)."""
from __future__ import annotations

from datetime import date
from typing import Any

from flask import Blueprint, Response, g, jsonify, request

import db
from user_app import require_csrf, require_user

bp = Blueprint("islamic_content_ext", __name__)


def _err(message: str, code: int = 400):
    from app import error
    return error(message, code)


def _require_db():
    if not db.available():
        raise RuntimeError("DATABASE_URL required")


def ensure_audio_columns() -> None:
    if not db.available():
        return
    for stmt in (
        "ALTER TABLE dua_items ADD COLUMN IF NOT EXISTS audio_url TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE names99_items ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE names99_items ADD COLUMN IF NOT EXISTS audio_url TEXT NOT NULL DEFAULT ''",
    ):
        try:
            db.execute(stmt)
        except Exception:
            pass


def _row_dua(row: tuple) -> dict[str, Any]:
    # id, sort_order, title, arabic, translit, meaning, source, [audio_url]
    return {
        "id": row[0],
        "sort_order": row[1],
        "title": row[2] or "",
        "arabic": row[3] or "",
        "translit": row[4] or "",
        "meaning": row[5] or "",
        "source": row[6] or "",
        "audio_url": (row[7] if len(row) > 7 else "") or "",
        "url": (row[7] if len(row) > 7 else "") or "",
    }


def _row_name(row: tuple) -> dict[str, Any]:
    # id, sort_order, number, arabic, translit, meaning, source, [title], [audio_url]
    title = ""
    audio = ""
    if len(row) > 8:
        title = row[7] or ""
        audio = row[8] or ""
    elif len(row) > 7:
        # migrated mid-way
        title = row[7] or ""
    if not title:
        title = (row[4] or row[3] or f"Name {row[2]}")[:80]
    return {
        "id": row[0],
        "sort_order": row[1],
        "number": int(row[2] or 0),
        "arabic": row[3] or "",
        "translit": row[4] or "",
        "meaning": row[5] or "",
        "source": row[6] or "",
        "title": title,
        "audio_url": audio,
        "url": audio,
    }


def _validate_audio_fields(d: dict) -> dict:
    title = str(d.get("title") or "")[:200]
    audio_url = str(d.get("audio_url") or d.get("url") or "").strip()[:500]
    sort_order = d.get("sort_order")
    try:
        sort_order = int(sort_order) if sort_order is not None and str(sort_order) != "" else None
    except (TypeError, ValueError):
        sort_order = None
    return {
        "title": title,
        # Keep legacy text if sent; never invent; never require.
        "arabic": str(d.get("arabic") or "")[:8000],
        "translit": str(d.get("translit") or "")[:4000],
        "meaning": str(d.get("meaning") or "")[:8000],
        "source": str(d.get("source") or "")[:300],
        "audio_url": audio_url,
        "sort_order": sort_order,
    }


def _device_auth_pid():
    try:
        from app import device_id
        return device_id(persist_seen=True)
    except Exception:
        return None


def _empty_index():
    return jsonify(version=1, count=0, items=[], empty=True, message="Add in Admin")


def _check_url_if_present(url: str) -> str | None:
    if not url:
        return None
    from storage.link_fetch import probe_playable_mp3
    ok, err = probe_playable_mp3(url)
    return None if ok else (err or "Not a playable MP3")


# Device compact indexes (audio-only payloads).
@bp.get("/api/device/content/dua/index")
@bp.get("/api/device/dua/index")
def device_dua_index():
    if not _device_auth_pid():
        return _err("Bad device login", 401)
    if not db.available():
        return _empty_index()
    ensure_audio_columns()
    rows = db.execute(
        """SELECT id, title, audio_url FROM dua_items
           WHERE COALESCE(audio_url,'') <> '' OR COALESCE(title,'') <> ''
           ORDER BY sort_order, id LIMIT 64""",
        fetch="all",
    ) or []
    items = [{"id": r[0], "title": (r[1] or "Dua")[:48], "url": r[2] or ""} for r in rows]
    return jsonify(version=1, count=len(items), items=items, empty=len(items) == 0)


@bp.get("/api/device/content/dua/<int:item_id>")
@bp.get("/api/device/dua/<int:item_id>")
def device_dua_item(item_id: int):
    if not _device_auth_pid():
        return _err("Bad device login", 401)
    if not db.available():
        return _err("Not found", 404)
    ensure_audio_columns()
    row = db.execute(
        "SELECT id, title, audio_url FROM dua_items WHERE id=%s",
        (item_id,), fetch="one",
    )
    if not row:
        return _err("Not found", 404)
    return jsonify(id=row[0], title=(row[1] or "Dua")[:48], url=row[2] or "")


@bp.get("/api/device/content/names99/index")
@bp.get("/api/device/names99/index")
def device_names_index():
    if not _device_auth_pid():
        return _err("Bad device login", 401)
    if not db.available():
        return _empty_index()
    ensure_audio_columns()
    rows = db.execute(
        """SELECT id, number, title, translit, arabic, audio_url
           FROM names99_items ORDER BY sort_order, number, id LIMIT 99""",
        fetch="all",
    ) or []
    items = []
    for r in rows:
        title = (r[2] or r[3] or r[4] or f"Name {r[1]}")[:48]
        items.append({
            "id": r[0],
            "number": int(r[1] or 0),
            "title": title,
            "url": r[5] or "",
        })
    return jsonify(version=1, count=len(items), items=items, empty=len(items) == 0)


@bp.get("/api/device/content/names99/<int:item_id>")
@bp.get("/api/device/names99/<int:item_id>")
def device_names_item(item_id: int):
    if not _device_auth_pid():
        return _err("Bad device login", 401)
    if not db.available():
        return _err("Not found", 404)
    ensure_audio_columns()
    row = db.execute(
        """SELECT id, number, title, translit, arabic, audio_url
           FROM names99_items WHERE id=%s""",
        (item_id,), fetch="one",
    )
    if not row:
        return _err("Not found", 404)
    title = (row[2] or row[3] or row[4] or f"Name {row[1]}")[:48]
    return jsonify(id=row[0], number=int(row[1] or 0), title=title, url=row[5] or "")


@bp.get("/api/device/content/ayah/index")
def device_ayah_index():
    if not _device_auth_pid():
        return _err("Bad device login", 401)
    if not db.available():
        return _empty_index()
    row = db.execute(
        "SELECT surah, ayah, arabic, translit, meaning, source FROM ayah_daily_meta WHERE id=1",
        fetch="one",
    )
    if not row or not (row[2] or row[4]):
        return _empty_index()
    return jsonify(
        version=1, count=1, empty=False,
        items=[{
            "number": 1, "surah": int(row[0] or 0), "ayah": int(row[1] or 0),
            "arabic": row[2] or "", "translit": row[3] or "",
            "meaning": row[4] or "", "source": row[5] or "",
        }],
    )


# ---------- user ----------

@bp.get("/api/user/dua")
@require_user
def user_dua():
    if not db.available():
        return jsonify(items=[], count=0)
    ensure_audio_columns()
    rows = db.execute(
        """SELECT id, sort_order, title, arabic, translit, meaning, source, audio_url
           FROM dua_items ORDER BY sort_order, id""",
        fetch="all",
    ) or []
    items = [_row_dua(r) for r in rows]
    return jsonify(items=items, count=len(items))


@bp.get("/api/user/names99")
@require_user
def user_names99():
    if not db.available():
        return jsonify(items=[], count=0)
    ensure_audio_columns()
    rows = db.execute(
        """SELECT id, sort_order, number, arabic, translit, meaning, source, title, audio_url
           FROM names99_items ORDER BY sort_order, number, id""",
        fetch="all",
    ) or []
    items = [_row_name(r) for r in rows]
    return jsonify(items=items, count=len(items))


@bp.get("/api/user/daily-ayah")
@require_user
def user_daily_ayah():
    if not db.available():
        return jsonify(item=None, configured=False)
    row = db.execute(
        """SELECT surah, ayah, arabic, translit, meaning, source, updated_at
           FROM ayah_daily_meta WHERE id=1""",
        fetch="one",
    )
    if not row or not (row[2] or row[4] or row[5]):
        return jsonify(item=None, configured=False)
    return jsonify(
        configured=True,
        item={
            "surah": int(row[0] or 0),
            "ayah": int(row[1] or 0),
            "arabic": row[2] or "",
            "translit": row[3] or "",
            "meaning": row[4] or "",
            "source": row[5] or "",
            "updated_at": row[6].isoformat() if row[6] else None,
        },
    )


@bp.get("/api/user/prayer-log")
@require_user
def user_prayer_log_get():
    day = str(request.args.get("date") or date.today().isoformat())[:10]
    if not db.available():
        return jsonify(date=day, prayers={n: False for n in ("fajr", "dhuhr", "asr", "maghrib", "isha")})
    row = db.execute(
        """SELECT fajr, dhuhr, asr, maghrib, isha
           FROM prayer_logs WHERE user_id=%s AND log_date=%s""",
        (g.user["id"], day),
        fetch="one",
    )
    if not row:
        return jsonify(
            date=day,
            prayers={n: False for n in ("fajr", "dhuhr", "asr", "maghrib", "isha")},
        )
    keys = ("fajr", "dhuhr", "asr", "maghrib", "isha")
    return jsonify(date=day, prayers={k: bool(row[i]) for i, k in enumerate(keys)})


@bp.put("/api/user/prayer-log")
@require_user
@require_csrf
def user_prayer_log_put():
    _require_db()
    d = request.get_json(silent=True) or {}
    day = str(d.get("date") or date.today().isoformat())[:10]
    prayers = d.get("prayers") if isinstance(d.get("prayers"), dict) else {}
    vals = {k: bool(prayers.get(k)) for k in ("fajr", "dhuhr", "asr", "maghrib", "isha")}
    db.execute(
        """INSERT INTO prayer_logs (user_id, log_date, fajr, dhuhr, asr, maghrib, isha, updated_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,NOW())
           ON CONFLICT (user_id, log_date) DO UPDATE SET
             fajr=EXCLUDED.fajr, dhuhr=EXCLUDED.dhuhr, asr=EXCLUDED.asr,
             maghrib=EXCLUDED.maghrib, isha=EXCLUDED.isha, updated_at=NOW()""",
        (g.user["id"], day, vals["fajr"], vals["dhuhr"], vals["asr"], vals["maghrib"], vals["isha"]),
    )
    return jsonify(ok=True, date=day, prayers=vals)


@bp.get("/api/user/tasbih/history")
@require_user
def user_tasbih_history():
    if not db.available():
        return jsonify(items=[])
    rows = db.execute(
        """SELECT id, count, target, label, created_at FROM tasbih_history
           WHERE user_id=%s ORDER BY created_at DESC LIMIT 50""",
        (g.user["id"],),
        fetch="all",
    ) or []
    return jsonify(items=[{
        "id": r[0],
        "count": int(r[1] or 0),
        "target": int(r[2] or 0),
        "label": r[3] or "",
        "created_at": r[4].isoformat() if r[4] else None,
    } for r in rows])


@bp.post("/api/user/tasbih/history")
@require_user
@require_csrf
def user_tasbih_add():
    _require_db()
    d = request.get_json(silent=True) or {}
    count = max(0, min(99999, int(d.get("count") or 0)))
    target = max(1, min(99999, int(d.get("target") or 33)))
    label = str(d.get("label") or "")[:80]
    row = db.execute(
        """INSERT INTO tasbih_history (user_id, count, target, label)
           VALUES (%s,%s,%s,%s) RETURNING id""",
        (g.user["id"], count, target, label),
        fetch="one",
    )
    return jsonify(ok=True, id=int(row[0]) if row else 0)


# ---------- admin CRUD (audio-first) ----------

@bp.post("/api/admin/content/check-url")
def admin_check_audio_url():
    d = request.get_json(silent=True) or {}
    url = str(d.get("url") or d.get("audio_url") or "").strip()
    from storage.link_fetch import probe_playable_mp3
    ok, err = probe_playable_mp3(url)
    if not ok:
        return _err(err or "Not a playable MP3", 400)
    return jsonify(ok=True, url=url)


@bp.get("/api/media/proxy")
@bp.options("/api/media/proxy")
def media_proxy():
    """Stream a verified HTTPS MP3 for browser preview (CORS-friendly, follows redirects)."""
    if request.method == "OPTIONS":
        resp = Response(status=204)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Range, Content-Type"
        return resp
    url = str(request.args.get("url") or "").strip()
    if not url:
        return _err("url required", 400)
    from storage.link_fetch import assert_safe_url
    from storage.base import StorageError
    try:
        current = assert_safe_url(url)
    except StorageError as ex:
        return _err(str(ex), 400)
    try:
        import requests as req
        r = req.get(
            current,
            timeout=40,
            stream=True,
            allow_redirects=True,
            headers={
                "User-Agent": "RujuMediaProxy/1.0",
                "Accept": "*/*",
                "Referer": "",
            },
        )
    except Exception as ex:
        return _err(f"Could not fetch audio: {ex}", 502)
    if r.status_code not in (200, 206):
        r.close()
        return _err(f"Upstream HTTP {r.status_code}", 502)
    ctype = (r.headers.get("Content-Type") or "audio/mpeg").split(";")[0].strip()
    if "text/html" in ctype or "application/json" in ctype:
        r.close()
        return _err("Upstream is not audio", 400)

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


@bp.get("/api/admin/dua")
def admin_dua_list():
    _require_db()
    ensure_audio_columns()
    rows = db.execute(
        """SELECT id, sort_order, title, arabic, translit, meaning, source, audio_url
           FROM dua_items ORDER BY sort_order, id""",
        fetch="all",
    ) or []
    return jsonify(items=[_row_dua(r) for r in rows], count=len(rows))


@bp.post("/api/admin/dua")
def admin_dua_create():
    _require_db()
    ensure_audio_columns()
    d = request.get_json(silent=True) or {}
    fields = _validate_audio_fields(d)
    if not fields["title"]:
        return _err("Title required")
    if (err := _check_url_if_present(fields["audio_url"])):
        return _err(err)
    row = db.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM dua_items", fetch="one")
    order = fields["sort_order"] if fields["sort_order"] is not None else int(row[0] if row else 1)
    ins = db.execute(
        """INSERT INTO dua_items (sort_order, title, arabic, translit, meaning, source, audio_url)
           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            order, fields["title"], fields["arabic"], fields["translit"],
            fields["meaning"], fields["source"], fields["audio_url"],
        ),
        fetch="one",
    )
    db.audit("admin", "dua_create", str(ins[0] if ins else ""))
    return jsonify(ok=True, id=int(ins[0]) if ins else 0)


@bp.patch("/api/admin/dua/<int:iid>")
def admin_dua_patch(iid):
    _require_db()
    ensure_audio_columns()
    d = request.get_json(silent=True) or {}
    # Multipart file upload path
    if request.files.get("file") or request.form:
        for k in request.form:
            if k != "file":
                d[k] = request.form[k]
    fields = _validate_audio_fields(d)
    if request.files.get("file"):
        from app import _ingest_audio, _audio_provider
        import storage
        try:
            provider = _audio_provider(request.form)
            stored = _ingest_audio(
                file_storage=request.files.get("file"),
                link="",
                provider=provider,
                docs_rel=f"dua/{iid:05d}.mp3",
                object_key=storage.object_key_for("dua", f"{iid:05d}.mp3"),
                max_bytes=10 * 1024 * 1024,
                max_kbps=None,
            )
            play = storage.public_play_url(stored.meta(), f"dua/{iid:05d}.mp3", 1)
            fields["audio_url"] = play or fields["audio_url"]
        except Exception as ex:
            return _err(str(ex))
    elif fields["audio_url"]:
        if (err := _check_url_if_present(fields["audio_url"])):
            return _err(err)
    cur = db.execute(
        "SELECT title, arabic, translit, meaning, source, audio_url, sort_order FROM dua_items WHERE id=%s",
        (iid,), fetch="one",
    )
    if not cur:
        return _err("Not found", 404)
    title = fields["title"] or cur[0]
    arabic = fields["arabic"] if "arabic" in d else cur[1]
    translit = fields["translit"] if "translit" in d else cur[2]
    meaning = fields["meaning"] if "meaning" in d else cur[3]
    source = fields["source"] if "source" in d else cur[4]
    audio = fields["audio_url"] if ("audio_url" in d or "url" in d or request.files.get("file")) else cur[5]
    order = fields["sort_order"] if fields["sort_order"] is not None else cur[6]
    db.execute(
        """UPDATE dua_items SET sort_order=%s, title=%s, arabic=%s, translit=%s,
           meaning=%s, source=%s, audio_url=%s WHERE id=%s""",
        (order, title, arabic, translit, meaning, source, audio, iid),
    )
    db.audit("admin", "dua_patch", str(iid))
    return jsonify(ok=True)


@bp.delete("/api/admin/dua/<int:iid>")
def admin_dua_delete(iid):
    _require_db()
    db.execute("DELETE FROM dua_items WHERE id=%s", (iid,))
    db.audit("admin", "dua_delete", str(iid))
    return jsonify(ok=True)


@bp.get("/api/admin/names99")
def admin_names_list():
    _require_db()
    ensure_audio_columns()
    rows = db.execute(
        """SELECT id, sort_order, number, arabic, translit, meaning, source, title, audio_url
           FROM names99_items ORDER BY sort_order, number, id""",
        fetch="all",
    ) or []
    return jsonify(items=[_row_name(r) for r in rows], count=len(rows))


@bp.post("/api/admin/names99")
def admin_names_create():
    _require_db()
    ensure_audio_columns()
    d = request.get_json(silent=True) or {}
    fields = _validate_audio_fields(d)
    num = max(0, min(99, int(d.get("number") or 0)))
    title = fields["title"] or (fields["translit"] or f"Name {num}")[:200]
    if not title:
        return _err("Title required")
    if (err := _check_url_if_present(fields["audio_url"])):
        return _err(err)
    row = db.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM names99_items", fetch="one")
    order = fields["sort_order"] if fields["sort_order"] is not None else int(row[0] if row else 1)
    ins = db.execute(
        """INSERT INTO names99_items
           (sort_order, number, arabic, translit, meaning, source, title, audio_url)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            order, num, fields["arabic"], fields["translit"], fields["meaning"],
            fields["source"], title, fields["audio_url"],
        ),
        fetch="one",
    )
    db.audit("admin", "names99_create", str(ins[0] if ins else ""))
    return jsonify(ok=True, id=int(ins[0]) if ins else 0)


@bp.patch("/api/admin/names99/<int:iid>")
def admin_names_patch(iid):
    _require_db()
    ensure_audio_columns()
    d = request.get_json(silent=True) or {}
    if request.files.get("file") or request.form:
        for k in request.form:
            if k != "file":
                d[k] = request.form[k]
    fields = _validate_audio_fields(d)
    if request.files.get("file"):
        from app import _ingest_audio, _audio_provider
        import storage
        try:
            provider = _audio_provider(request.form)
            stored = _ingest_audio(
                file_storage=request.files.get("file"),
                link="",
                provider=provider,
                docs_rel=f"names99/{iid:05d}.mp3",
                object_key=storage.object_key_for("names99", f"{iid:05d}.mp3"),
                max_bytes=20 * 1024 * 1024,
                max_kbps=None,
            )
            play = storage.public_play_url(stored.meta(), f"names99/{iid:05d}.mp3", 1)
            fields["audio_url"] = play or fields["audio_url"]
        except Exception as ex:
            return _err(str(ex))
    elif fields["audio_url"]:
        if (err := _check_url_if_present(fields["audio_url"])):
            return _err(err)
    cur = db.execute(
        """SELECT sort_order, number, arabic, translit, meaning, source, title, audio_url
           FROM names99_items WHERE id=%s""",
        (iid,), fetch="one",
    )
    if not cur:
        return _err("Not found", 404)
    order = fields["sort_order"] if fields["sort_order"] is not None else cur[0]
    num = int(d["number"]) if "number" in d and str(d.get("number") or "").strip() != "" else cur[1]
    arabic = fields["arabic"] if "arabic" in d else cur[2]
    translit = fields["translit"] if "translit" in d else cur[3]
    meaning = fields["meaning"] if "meaning" in d else cur[4]
    source = fields["source"] if "source" in d else cur[5]
    title = fields["title"] or cur[6] or translit or f"Name {num}"
    audio = fields["audio_url"] if ("audio_url" in d or "url" in d or request.files.get("file")) else cur[7]
    db.execute(
        """UPDATE names99_items SET sort_order=%s, number=%s, arabic=%s, translit=%s,
           meaning=%s, source=%s, title=%s, audio_url=%s WHERE id=%s""",
        (order, num, arabic, translit, meaning, source, title, audio, iid),
    )
    db.audit("admin", "names99_patch", str(iid))
    return jsonify(ok=True)


@bp.delete("/api/admin/names99/<int:iid>")
def admin_names_delete(iid):
    _require_db()
    db.execute("DELETE FROM names99_items WHERE id=%s", (iid,))
    db.audit("admin", "names99_delete", str(iid))
    return jsonify(ok=True)
