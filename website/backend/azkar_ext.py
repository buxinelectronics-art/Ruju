"""Daily Azkar — Neon-backed admin + user/device APIs (free on device)."""
from __future__ import annotations

import csv
import io
import json
import re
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

SESSIONS = ("morning", "afternoon", "night", "after_prayer", "waking", "general")

SESSION_ALIASES = {
    "morning": "morning",
    "evening": "afternoon",
    "afternoon": "afternoon",
    "night": "night",
    "before sleep": "night",
    "before_sleep": "night",
    "beforesleep": "night",
    "waking": "waking",
    "waking up": "waking",
    "wakingup": "waking",
    "general": "general",
    "day and night": "general",
    "after prayer": "after_prayer",
    "after_prayer": "after_prayer",
    "afterprayer": "after_prayer",
}

# id, session, sort_order, arabic, translit, meaning, repeat_count, source,
# audio_url, audio_provider, audio_key, created_at, title, reciter, enabled, item_number
COLS = (
    "id, session, sort_order, arabic, translit, meaning, repeat_count, source, "
    "audio_url, audio_provider, audio_key, created_at, title, reciter, enabled, item_number"
)

MAKKAH_LIVE_BASE = "https://archive.org/download/makkah-live.-net-athkar-01/"
MAKKAH_LIVE_SEED = [
    # number, session_label, title, reciter, file, enabled
    (1, "Waking Up", "When You Wake Up", "Mishary Al-Afasy", "MakkahLive.Net_athkar_01.mp3", True),
    (2, "General", "Adhkar of Day and Night", "Nasser Al-Qatami", "MakkahLive.Net_athkar_02.mp3", False),
    (3, "Morning", "Morning Adhkar", "Mishary Al-Afasy", "MakkahLive.Net_athkar_03.mp3", True),
    (4, "Evening", "Evening Adhkar", "Mishary Al-Afasy", "MakkahLive.Net_athkar_04.mp3", True),
    (5, "Morning", "Morning Adhkar", "Fares Abbad", "MakkahLive.Net_athkar_05.mp3", False),
    (6, "Evening", "Evening Adhkar", "Fares Abbad", "MakkahLive.Net_athkar_06.mp3", False),
    (7, "Morning", "Morning Adhkar", "Muhammad Jibril", "MakkahLive.Net_athkar_07.mp3", False),
    (8, "Evening", "Evening Adhkar", "Muhammad Jibril", "MakkahLive.Net_athkar_08.mp3", False),
    (9, "Morning", "Morning Adhkar", "Unknown", "MakkahLive.Net_athkar_09.mp3", False),
    (10, "Evening", "Evening Adhkar", "Unknown", "MakkahLive.Net_athkar_10.mp3", False),
    (11, "Before Sleep", "Before Sleep Adhkar", "Mishary Al-Afasy", "MakkahLive.Net_athkar_11.mp3", True),
]


def _err(message: str, code: int = 400):
    from app import error
    return error(message, code)


def _try_publish_pages() -> dict:
    """Best-effort GitHub Pages publish after Admin edits (never blocks secrets)."""
    try:
        import pages_publish as pp
        from app import app_db
        rows = db.execute(
            """SELECT id, session, title, reciter, audio_url FROM azkar_items
               WHERE COALESCE(audio_url,'') <> '' ORDER BY id""",
            fetch="all",
        ) or []
        mapped = [
            {"id": r[0], "session": r[1], "title": r[2] or "", "reciter": r[3] or "", "url": r[4]}
            for r in rows
        ]
        ver = _version()
        if not mapped:
            msg = pp.publish_seed_azkar_makkah()
        else:
            msg = pp.publish_azkar_from_rows(mapped, version=ver)
        return {"published": True, "message": "Published to GitHub", "detail": msg}
    except Exception as ex:
        return {"published": False, "error": str(ex)}


def _session_ok(s: str) -> bool:
    return s in SESSIONS


def _map_session(raw: str) -> str | None:
    key = re.sub(r"\s+", " ", (raw or "").strip().lower())
    key2 = key.replace("_", " ").replace("-", " ")
    compact = re.sub(r"[^a-z]", "", key2)
    if key in SESSION_ALIASES:
        return SESSION_ALIASES[key]
    if key2 in SESSION_ALIASES:
        return SESSION_ALIASES[key2]
    if compact in SESSION_ALIASES:
        return SESSION_ALIASES[compact]
    return None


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


def _display_title(title: str, translit: str) -> str:
    t = (title or "").strip()
    if t:
        return t[:80]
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


def _row_get(row: tuple, idx: int, default=None):
    return row[idx] if len(row) > idx else default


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
        "title": (_row_get(row, 12) or "") or "",
        "reciter": (_row_get(row, 13) or "") or "",
        "enabled": bool(_row_get(row, 14, True)),
        "item_number": int(_row_get(row, 15) or 0),
    }


def _compact(row: tuple) -> dict[str, Any]:
    """Device/app payload — audio-only (keep small for ESP32 4 KB buffer)."""
    title = _display_title(_row_get(row, 12) or "", row[4] or "")
    reciter = str(_row_get(row, 13) or "")[:40]
    return {
        "id": row[0],
        "title": title[:48],
        "reciter": reciter,
        "enabled": bool(_row_get(row, 14, True)),
        "item_number": int(_row_get(row, 15) or 0),
        "url": _audio_url(row),
    }


def _require_db():
    if not db.available():
        raise RuntimeError("DATABASE_URL required")


def _db_or_err():
    if not db.available():
        return _err("Database not configured (DATABASE_URL)", 503)
    return None


def _validate_fields(d: dict, *, require_session: bool = True) -> dict:
    session = str(d.get("session") or "").strip().lower()
    if require_session and not _session_ok(session):
        raise ValueError(f"session must be one of: {', '.join(SESSIONS)}")
    repeat_raw = d.get("repeat_count", d.get("repeat", None))
    if repeat_raw is None or str(repeat_raw).strip() == "":
        repeat = 1
    else:
        repeat = max(1, min(int(repeat_raw), 999))
    enabled = d.get("enabled", True)
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() not in ("0", "false", "no", "off")
    item_number = int(d.get("item_number") or d.get("number") or 0)
    return {
        "session": session if _session_ok(session) else session,
        "arabic": str(d.get("arabic") or "")[:8000],
        "translit": str(d.get("translit") or "")[:4000],
        "meaning": str(d.get("meaning") or "")[:8000],
        "repeat_count": repeat,
        "source": str(d.get("source") or "")[:300],
        "title": str(d.get("title") or "")[:200],
        "reciter": str(d.get("reciter") or "")[:120],
        "enabled": bool(enabled),
        "item_number": max(0, min(item_number, 99999)),
        "audio_url": str(d.get("audio_url") or d.get("url") or "").strip()[:500],
    }


def ensure_columns() -> None:
    """Idempotent additive columns + indexes for bulk audio-link imports."""
    if not db.available():
        return
    for stmt in (
        "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS reciter TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE azkar_items ADD COLUMN IF NOT EXISTS item_number INT NOT NULL DEFAULT 0",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_azkar_audio_url_uq "
        "ON azkar_items (audio_url) WHERE audio_url <> ''",
    ):
        try:
            db.execute(stmt)
        except Exception:
            pass


def seed_makkah_live_if_needed() -> dict[str, int]:
    """Upsert the 11 Makkah Live archive.org links (URL only, no download/TTS)."""
    ensure_columns()
    if not db.available():
        return {"upserted": 0}
    upserted = 0
    for num, sess_label, title, reciter, fname, enabled in MAKKAH_LIVE_SEED:
        session = _map_session(sess_label)
        if not session:
            continue
        url = MAKKAH_LIVE_BASE + fname
        existing = db.execute(
            "SELECT id FROM azkar_items WHERE audio_url=%s", (url,), fetch="one",
        )
        source = "Makkah Live (makkahlive.net)"
        if existing:
            db.execute(
                """UPDATE azkar_items SET session=%s, title=%s, reciter=%s, enabled=%s,
                   item_number=%s, source=%s, audio_url=%s
                   WHERE id=%s""",
                (session, title, reciter, enabled, num, source, url, existing[0]),
            )
        else:
            mx = db.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM azkar_items WHERE session=%s",
                (session,), fetch="one",
            )
            sort_order = int(mx[0] or -1) + 1
            db.execute(
                """INSERT INTO azkar_items
                   (session, sort_order, arabic, translit, meaning, repeat_count, source,
                    audio_url, title, reciter, enabled, item_number)
                   VALUES (%s,%s,'','','',1,%s,%s,%s,%s,%s,%s)""",
                (session, sort_order, source, url, title, reciter, enabled, num),
            )
        upserted += 1
    if upserted:
        _bump_version()
        try:
            db.audit("system", "azkar_seed_makkah_live", str(upserted))
        except Exception:
            pass
    return {"upserted": upserted}


def _parse_bulk_line(line: str, line_no: int) -> dict[str, Any]:
    raw = (line or "").strip()
    if not raw or raw.startswith("#"):
        return {"skip": True}
    if "|" in raw:
        parts = [p.strip() for p in raw.split("|")]
    elif "\t" in raw:
        parts = [p.strip() for p in raw.split("\t")]
    else:
        parts = [p.strip() for p in next(csv.reader([raw]))]
    while parts and not parts[-1]:
        parts.pop()
    if len(parts) < 2:
        return {"ok": False, "line": line_no, "error": "Need number | session | title | reciter | audio URL"}
    number_s = parts[0]
    if number_s.lower() in ("number", "no", "#") and len(parts) > 1 and "session" in parts[1].lower():
        return {"skip": True}
    try:
        number = int(re.sub(r"[^\d]", "", number_s) or "0")
    except ValueError:
        return {"ok": False, "line": line_no, "error": "Invalid number"}

    url = next((p for p in reversed(parts[1:]) if p.startswith("https://")), "")
    mid = [p for p in parts[1:] if p != url]
    session_s = "general"
    title = ""
    reciter = ""
    if mid and _map_session(mid[0]):
        session_s = mid[0]
        mid = mid[1:]
    if len(mid) >= 2:
        title, reciter = mid[0], mid[1]
    elif len(mid) == 1:
        title = mid[0]
    else:
        title = f"Adhkar {number}"

    session = _map_session(session_s)
    if not session:
        return {"ok": False, "line": line_no, "error": f"Unknown session '{session_s}'"}
    if not url.startswith("https://"):
        return {"ok": False, "line": line_no, "error": "audio URL must be https:// (same line or next line)"}
    if any(x in url for x in (" ", "\n", "\r")):
        return {"ok": False, "line": line_no, "error": "audio URL has whitespace"}
    return {
        "ok": True,
        "line": line_no,
        "item_number": number,
        "session": session,
        "session_label": session_s,
        "title": (title or f"Adhkar {number}")[:200],
        "reciter": (reciter or "")[:120],
        "audio_url": url[:500],
        "source": "Makkah Live (makkahlive.net)" if "makkahlive" in url.lower() or "archive.org" in url.lower() else "",
        "enabled": True,
        "arabic": "",
        "translit": "",
        "meaning": "",
        "repeat_count": 1,
    }


def _merge_bulk_continuation_lines(text: str) -> str:
    """Join a metadata line with a following bare https:// URL line."""
    lines = (text or "").splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        cur = lines[i].rstrip()
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if (
            cur.strip()
            and not cur.strip().startswith("#")
            and "https://" not in cur
            and nxt.startswith("https://")
        ):
            out.append(cur.rstrip(" |") + " | " + nxt)
            i += 2
            continue
        out.append(cur)
        i += 1
    return "\n".join(out)


def _parse_bulk_text(text: str) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    errors: list[str] = []
    merged = _merge_bulk_continuation_lines(text)
    for i, line in enumerate(merged.splitlines(), 1):
        parsed = _parse_bulk_line(line, i)
        if parsed.get("skip"):
            continue
        if not parsed.get("ok"):
            errors.append(f"Line {i}: {parsed.get('error') or 'Invalid'}")
            continue
        rows.append(parsed)
    # duplicate URLs inside the paste
    seen: dict[str, int] = {}
    for r in rows:
        u = r["audio_url"]
        if u in seen:
            errors.append(f"Line {r['line']}: duplicate audio URL (also line {seen[u]})")
        else:
            seen[u] = r["line"]
    return rows, errors


def _preview_enrich(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        existing = None
        if db.available() and r.get("audio_url"):
            existing = db.execute(
                "SELECT id, session, title, enabled FROM azkar_items WHERE audio_url=%s",
                (r["audio_url"],), fetch="one",
            )
        item = dict(r)
        item["action"] = "update" if existing else "create"
        if existing:
            item["existing_id"] = existing[0]
            item["existing_session"] = existing[1]
        out.append(item)
    return out


def _upsert_audio_row(fields: dict) -> str:
    """Insert or update by audio_url. Never downloads audio."""
    url = fields["audio_url"]
    if not url:
        raise ValueError("audio_url required")
    existing = db.execute(
        "SELECT id FROM azkar_items WHERE audio_url=%s", (url,), fetch="one",
    )
    if existing:
        db.execute(
            """UPDATE azkar_items SET session=%s, title=%s, reciter=%s, enabled=%s,
               item_number=%s, source=CASE WHEN %s='' THEN source ELSE %s END,
               arabic=CASE WHEN %s='' THEN arabic ELSE %s END,
               translit=CASE WHEN %s='' THEN translit ELSE %s END,
               meaning=CASE WHEN %s='' THEN meaning ELSE %s END,
               repeat_count=%s, audio_url=%s
               WHERE id=%s""",
            (
                fields["session"], fields["title"], fields["reciter"], fields["enabled"],
                fields["item_number"],
                fields["source"], fields["source"],
                fields["arabic"], fields["arabic"],
                fields["translit"], fields["translit"],
                fields["meaning"], fields["meaning"],
                fields["repeat_count"], url, existing[0],
            ),
        )
        return "updated"
    mx = db.execute(
        "SELECT COALESCE(MAX(sort_order), -1) FROM azkar_items WHERE session=%s",
        (fields["session"],), fetch="one",
    )
    sort_order = int(mx[0] or -1) + 1
    db.execute(
        """INSERT INTO azkar_items
           (session, sort_order, arabic, translit, meaning, repeat_count, source,
            audio_url, title, reciter, enabled, item_number)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            fields["session"], sort_order,
            fields["arabic"], fields["translit"], fields["meaning"],
            fields["repeat_count"], fields["source"], url,
            fields["title"], fields["reciter"], fields["enabled"], fields["item_number"],
        ),
    )
    return "created"


@bp.get("/api/admin/azkar")
def admin_list():
    _require_db()
    ensure_columns()
    session = str(request.args.get("session") or "").strip().lower()
    if session and not _session_ok(session):
        return _err("Invalid session")
    if session:
        rows = db.execute(
            f"""SELECT {COLS} FROM azkar_items WHERE session=%s
                ORDER BY enabled DESC, item_number, sort_order, id""",
            (session,), fetch="all",
        ) or []
    else:
        rows = db.execute(
            f"""SELECT {COLS} FROM azkar_items
                ORDER BY session, enabled DESC, item_number, sort_order, id""",
            fetch="all",
        ) or []
    return jsonify(version=_version(), sessions=list(SESSIONS), items=[_row_dict(r) for r in rows])


@bp.post("/api/admin/azkar")
def admin_create():
    _require_db()
    ensure_columns()
    d = request.get_json(silent=True) or {}
    try:
        fields = _validate_fields(d)
    except ValueError as ex:
        return _err(str(ex))
    if not _session_ok(fields["session"]):
        return _err("Invalid session")
    # Deduplicate by audio URL when provided (update in place — no download)
    if fields["audio_url"]:
        from storage.link_fetch import probe_playable_mp3
        ok, err = probe_playable_mp3(fields["audio_url"])
        if not ok:
            return _err(err or "Not a playable MP3", 400)
        existing = db.execute(
            "SELECT id FROM azkar_items WHERE audio_url=%s", (fields["audio_url"],), fetch="one",
        )
        if existing:
            fields["audio_url"] = fields["audio_url"]
            action = _upsert_audio_row(fields)
            ver = _bump_version()
            row = db.execute(
                f"SELECT {COLS} FROM azkar_items WHERE audio_url=%s",
                (fields["audio_url"],), fetch="one",
            )
            db.audit("admin", "azkar_upsert", f"{row[0]}:{action}")
            return jsonify(ok=True, version=ver, item=_row_dict(row))
    mx = db.execute(
        "SELECT COALESCE(MAX(sort_order), -1) FROM azkar_items WHERE session=%s",
        (fields["session"],), fetch="one",
    )
    sort_order = int(mx[0] or -1) + 1
    row = db.execute(
        f"""INSERT INTO azkar_items
           (session, sort_order, arabic, translit, meaning, repeat_count, source,
            audio_url, title, reciter, enabled, item_number)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           RETURNING {COLS}""",
        (
            fields["session"], sort_order,
            fields["arabic"], fields["translit"], fields["meaning"],
            fields["repeat_count"], fields["source"], fields["audio_url"],
            fields["title"], fields["reciter"], fields["enabled"], fields["item_number"],
        ),
        fetch="one",
    )
    ver = _bump_version()
    db.audit("admin", "azkar_create", f"{row[0]}:{fields['session']}")
    pub = _try_publish_pages()
    return jsonify(ok=True, version=ver, item=_row_dict(row), github=pub)


@bp.patch("/api/admin/azkar/<int:item_id>")
def admin_patch(item_id: int):
    _require_db()
    ensure_columns()
    cur = db.execute(
        f"SELECT {COLS} FROM azkar_items WHERE id=%s",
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
    title = str(d.get("title", _row_get(cur, 12) or "") or "")
    reciter = str(d.get("reciter", _row_get(cur, 13) or "") or "")
    enabled = d.get("enabled", _row_get(cur, 14, True))
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() not in ("0", "false", "no", "off")
    item_number = int(d.get("item_number", d.get("number", _row_get(cur, 15) or 0)) or 0)
    repeat_count = max(1, min(int(d.get("repeat_count", cur[6]) or 1), 999))
    audio_url, audio_provider, audio_key = cur[8], cur[9], cur[10]

    # Direct URL store (no download) — preferred for link-only updates
    if "audio_url" in d and not request.files.get("file") and not request.form.get("link"):
        audio_url = str(d.get("audio_url") or "").strip()
        audio_provider, audio_key = "", ""
        if audio_url:
            from storage.link_fetch import probe_playable_mp3
            ok, err = probe_playable_mp3(audio_url)
            if not ok:
                return _err(err or "Not a playable MP3", 400)
    elif request.files.get("file") or request.form.get("link"):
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

    if audio_url:
        clash = db.execute(
            "SELECT id FROM azkar_items WHERE audio_url=%s AND id<>%s",
            (audio_url, item_id), fetch="one",
        )
        if clash:
            return _err(f"Duplicate audio URL (item {clash[0]})")

    db.execute(
        """UPDATE azkar_items SET session=%s, arabic=%s, translit=%s, meaning=%s,
           repeat_count=%s, source=%s, audio_url=%s, audio_provider=%s, audio_key=%s,
           title=%s, reciter=%s, enabled=%s, item_number=%s
           WHERE id=%s""",
        (
            session, arabic, translit, meaning, repeat_count, source,
            audio_url, audio_provider, audio_key,
            title, reciter, bool(enabled), item_number, item_id,
        ),
    )
    ver = _bump_version()
    row = db.execute(
        f"SELECT {COLS} FROM azkar_items WHERE id=%s",
        (item_id,), fetch="one",
    )
    db.audit("admin", "azkar_patch", str(item_id))
    pub = _try_publish_pages()
    return jsonify(ok=True, version=ver, item=_row_dict(row), github=pub)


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


@bp.post("/api/admin/azkar/bulk-preview")
def admin_bulk_preview():
    try:
        d = request.get_json(silent=True) or {}
        text = str(d.get("text") or "")
        if request.files.get("file"):
            raw = request.files["file"].read()
            name = (request.files["file"].filename or "").lower()
            try:
                text = raw.decode("utf-8-sig")
            except Exception:
                text = raw.decode("latin-1", errors="replace")
            if name.endswith(".xlsx") and gh:
                return jsonify(
                    ok=False,
                    error="Excel for bulk link import must be CSV/text: number|session|title|reciter|audio URL",
                    errors=["Excel for bulk link import must be CSV/text: number|session|title|reciter|audio URL"],
                    rows=[],
                )
        if not (text or "").strip():
            return jsonify(
                ok=False,
                error="Paste at least one line: number | session | title | reciter | https://…mp3",
                errors=["Paste at least one line: number | session | title | reciter | https://…mp3"],
                rows=[],
                count=0,
            )
        rows, errors = _parse_bulk_text(text)
        preview = []
        if not errors and db.available():
            try:
                ensure_columns()
                preview = _preview_enrich(rows)
            except Exception:
                preview = [{**r, "action": "create"} for r in rows]
        elif not errors:
            preview = [{**r, "action": "create"} for r in rows]
        err0 = errors[0] if errors else None
        return jsonify(
            ok=not errors,
            error=err0,
            errors=errors,
            count=len(rows),
            rows=preview,
        )
    except Exception as ex:
        return _err(f"Bulk preview failed: {ex}", 500)


@bp.post("/api/admin/azkar/bulk-save")
def admin_bulk_save():
    if (e := _db_or_err()):
        return e
    try:
        ensure_columns()
        d = request.get_json(silent=True) or {}
        rows_in = d.get("rows")
        text = str(d.get("text") or "")
        if isinstance(rows_in, list) and rows_in:
            rows, errors = [], []
            for i, raw in enumerate(rows_in, 1):
                if not isinstance(raw, dict):
                    errors.append(f"Row {i}: invalid")
                    continue
                session = _map_session(str(raw.get("session") or "")) or str(raw.get("session") or "").strip().lower()
                if not _session_ok(session):
                    errors.append(f"Row {i}: invalid session")
                    continue
                url = str(raw.get("audio_url") or raw.get("url") or "").strip()
                if not url.startswith("https://"):
                    errors.append(f"Row {i}: https audio URL required")
                    continue
                try:
                    fields = _validate_fields({**raw, "session": session, "audio_url": url})
                except ValueError as ex:
                    errors.append(f"Row {i}: {ex}")
                    continue
                rows.append(fields)
        else:
            parsed, errors = _parse_bulk_text(text)
            rows = []
            for p in parsed:
                try:
                    rows.append(_validate_fields(p))
                except ValueError as ex:
                    errors.append(f"Line {p.get('line')}: {ex}")
        if errors:
            return jsonify(ok=False, error=errors[0], errors=errors), 400
        if not rows:
            return _err("No rows to save")
        created = updated = 0
        for fields in rows:
            action = _upsert_audio_row(fields)
            if action == "created":
                created += 1
            else:
                updated += 1
        ver = _bump_version()
        db.audit("admin", "azkar_bulk_save", f"c={created},u={updated}")
        return jsonify(ok=True, version=ver, created=created, updated=updated, saved=created + updated)
    except Exception as ex:
        return _err(f"Bulk save failed: {ex}", 500)


@bp.post("/api/admin/azkar/bulk-action")
def admin_bulk_action():
    _require_db()
    ensure_columns()
    d = request.get_json(silent=True) or {}
    action = str(d.get("action") or "").strip().lower()
    ids = d.get("ids") or []
    if not isinstance(ids, list) or not ids:
        return _err("ids required")
    try:
        id_list = [int(x) for x in ids]
    except (TypeError, ValueError):
        return _err("ids must be integers")
    if action in ("enable", "disable"):
        en = action == "enable"
        for iid in id_list:
            db.execute("UPDATE azkar_items SET enabled=%s WHERE id=%s", (en, iid))
    elif action == "delete":
        for iid in id_list:
            db.execute("DELETE FROM azkar_items WHERE id=%s", (iid,))
    elif action == "move":
        session = str(d.get("session") or "").strip().lower()
        if not _session_ok(session):
            return _err("Invalid session")
        for iid in id_list:
            db.execute("UPDATE azkar_items SET session=%s WHERE id=%s", (session, iid))
    else:
        return _err("action must be enable, disable, move, or delete")
    ver = _bump_version()
    db.audit("admin", "azkar_bulk_action", f"{action}:{len(id_list)}")
    return jsonify(ok=True, version=ver, count=len(id_list))


@bp.post("/api/admin/azkar/seed-makkah-live")
def admin_seed_makkah_live():
    """Import the 11 Makkah Live archive.org links (URL only)."""
    _require_db()
    result = seed_makkah_live_if_needed()
    # Apply enabled flags from seed (re-run sets them)
    return jsonify(ok=True, version=_version(), **result)


@bp.post("/api/admin/azkar/check-url")
def admin_check_url():
    """Validate a pasted audio URL is a playable MP3 (follows redirects)."""
    d = request.get_json(silent=True) or {}
    url = str(d.get("url") or d.get("audio_url") or "").strip()
    from storage.link_fetch import probe_playable_mp3
    ok, err = probe_playable_mp3(url)
    if not ok:
        return _err(err or "Not a playable MP3", 400)
    return jsonify(ok=True, url=url)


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
    ensure_columns()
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
               (session, sort_order, arabic, translit, meaning, repeat_count, source,
                title, reciter, enabled, item_number)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                fields["session"], sort_order,
                fields["arabic"], fields["translit"], fields["meaning"],
                fields["repeat_count"], fields["source"],
                fields["title"], fields["reciter"], fields["enabled"], fields["item_number"],
            ),
        )
        added += 1
    ver = _bump_version()
    db.audit("admin", "azkar_import", str(added))
    return jsonify(ok=True, version=ver, added=added)


def fetch_session_items(session: str, *, include_arabic: bool) -> list[dict]:
    if not db.available():
        return []
    ensure_columns()
    rows = db.execute(
        f"""SELECT {COLS} FROM azkar_items WHERE session=%s
            ORDER BY enabled DESC, item_number, sort_order, id""",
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
    ensure_columns()
    session = str(request.args.get("session") or "").strip().lower()
    ver = _version()
    if session:
        if not _session_ok(session):
            return _err("Invalid session")
        items = fetch_session_items(session, include_arabic=False)
        # [FIX-A3] device-lite: id (+ optional title) only in index; cap 64; no Arabic
        lite = [{"id": int(it["id"])} for it in items[:64] if it.get("id")]
        payload = {
            "version": ver,
            "session": session,
            "count": len(lite),
            "items": lite,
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
    ensure_columns()
    row = db.execute(
        f"SELECT {COLS} FROM azkar_items WHERE id=%s",
        (item_id,), fetch="one",
    )
    if not row:
        return _err("Not found", 404)
    payload = {
        "id": row[0],
        "session": row[1],
        "title": _display_title(_row_get(row, 12) or "", row[4] or "")[:48],
        "reciter": str(_row_get(row, 13) or "")[:40],
        "enabled": bool(_row_get(row, 14, True)),
        "url": _audio_url(row),
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return Response(raw, mimetype="application/json")
