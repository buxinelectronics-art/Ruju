"""Publish free/Pro content lists to GitHub Pages (website/docs/). No secrets in payloads."""
from __future__ import annotations

import json
import logging
from typing import Any

import github_ops as gh

log = logging.getLogger("ruju.pages_publish")

SITE = "https://buxinelectronics-art.github.io/Ruju"
MAX_INDEX_BYTES = 3800


def _dumps(obj: Any) -> bytes:
    raw = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return raw


def _commit(files: dict[str, bytes], message: str) -> str:
    if not files:
        return "nothing to publish"
    if not gh.configured():
        raise RuntimeError("Set GITHUB_TOKEN, GITHUB_REPO and GITHUB_BRANCH on Render")
    # Allow new trees under website/docs/
    for path in files:
        if not path.startswith("website/docs/"):
            raise ValueError(f"path not allowed: {path}")
        if ".." in path.split("/"):
            raise ValueError("path not allowed")
    return gh.atomic_update(files, message)


def publish_azkar_from_rows(rows: list[dict], *, version: int = 1) -> str:
    """rows: {id, session, title, reciter, url/audio_url, enabled?}"""
    by_sess: dict[str, list[dict]] = {}
    files: dict[str, bytes] = {}
    for r in rows:
        sid = int(r.get("id") or 0)
        if sid <= 0:
            continue
        sess = str(r.get("session") or "general").strip().lower() or "general"
        url = str(r.get("url") or r.get("audio_url") or "").strip()
        if not url:
            continue
        title = str(r.get("title") or r.get("reciter") or f"Azkar {sid}")[:48]
        reciter = str(r.get("reciter") or "")[:40]
        by_sess.setdefault(sess, []).append({"id": sid})
        item = {"id": sid, "session": sess, "title": title, "reciter": reciter, "url": url}
        files[f"website/docs/azkar/{sid}.json"] = _dumps(item)
    for sess, items in by_sess.items():
        payload = {"version": int(version), "session": sess, "count": len(items), "items": items[:64]}
        raw = _dumps(payload)
        if len(raw) > MAX_INDEX_BYTES:
            payload["items"] = items[:32]
            payload["count"] = len(payload["items"])
            raw = _dumps(payload)
        files[f"website/docs/azkar/{sess}/index.json"] = raw
    return _commit(files, f"Publish azkar lists v{version} ({len(files)} files)")


def publish_dua_from_rows(rows: list[dict], *, version: int = 1) -> str:
    items = []
    files: dict[str, bytes] = {}
    for r in rows:
        sid = int(r.get("id") or 0)
        if sid <= 0:
            continue
        url = str(r.get("url") or r.get("audio_url") or "").strip()
        if not url:
            continue
        title = str(r.get("title") or f"Dua {sid}")[:48]
        items.append({"id": sid})
        files[f"website/docs/dua/{sid}.json"] = _dumps({"id": sid, "title": title, "url": url})
    idx = {"version": int(version), "count": len(items), "items": items[:64]}
    files["website/docs/dua/index.json"] = _dumps(idx)
    return _commit(files, f"Publish dua lists v{version}")


def publish_names_from_rows(rows: list[dict], *, version: int = 1) -> str:
    items = []
    files: dict[str, bytes] = {}
    for r in rows:
        sid = int(r.get("id") or 0)
        if sid <= 0:
            continue
        url = str(r.get("url") or r.get("audio_url") or "").strip()
        if not url:
            continue
        title = str(r.get("title") or r.get("translit") or f"Name {sid}")[:48]
        items.append({"id": sid})
        files[f"website/docs/names99/{sid}.json"] = _dumps({"id": sid, "title": title, "url": url})
    idx = {"version": int(version), "count": len(items), "items": items[:99]}
    files["website/docs/names99/index.json"] = _dumps(idx)
    return _commit(files, f"Publish 99 Names lists v{version}")


def publish_salawat_url(url: str, *, version: int | None = None) -> str:
    url = (url or "").strip()
    if not url.startswith("https://"):
        raise ValueError("Salawat URL must be https://")
    existing = {}
    try:
        raw = gh.get_file_bytes("website/docs/salawat.json")
        if raw:
            existing = json.loads(raw.decode("utf-8"))
    except Exception:
        existing = {}
    ver = int(version or (int(existing.get("version") or 0) + 1))
    payload = {
        "version": ver,
        "default": "salawat",
        "voices": {"salawat": {"provider": "link", "url": url, "size": int((existing.get("voices") or {}).get("salawat", {}).get("size") or 0)}},
    }
    return _commit({"website/docs/salawat.json": _dumps(payload)}, f"Publish salawat.json v{ver}")


def publish_seed_azkar_makkah() -> str:
    """Static seed so devices work before Admin DB publish."""
    from azkar_ext import MAKKAH_LIVE_BASE, MAKKAH_LIVE_SEED, _map_session

    rows = []
    for num, sess_label, title, reciter, fname, enabled in MAKKAH_LIVE_SEED:
        if not enabled:
            continue
        sess = _map_session(sess_label) or "general"
        rows.append({
            "id": num,
            "session": sess,
            "title": title,
            "reciter": reciter,
            "url": MAKKAH_LIVE_BASE + fname,
        })
    return publish_azkar_from_rows(rows, version=1)


def publish_all_from_db(db) -> dict[str, Any]:
    """Export Neon content → GitHub Pages. Never writes tokens/secrets."""
    out: dict[str, Any] = {"ok": True, "parts": {}}
    if not gh.configured():
        return {"ok": False, "error": "Set GITHUB_TOKEN, GITHUB_REPO and GITHUB_BRANCH on Render"}
    if not db or not db.available():
        try:
            out["parts"]["azkar_seed"] = publish_seed_azkar_makkah()
        except Exception as ex:
            out["parts"]["azkar_seed"] = f"error: {ex}"
        out["ok"] = False
        out["error"] = "Database unavailable — published seed azkar only"
        return out

    # Azkar
    try:
        rows = db.execute(
            """SELECT id, session, title, reciter, audio_url FROM azkar_items
               WHERE COALESCE(audio_url,'') <> '' ORDER BY id""",
            fetch="all",
        ) or []
        mapped = [
            {"id": r[0], "session": r[1], "title": r[2] or "", "reciter": r[3] or "", "url": r[4]}
            for r in rows
        ]
        if not mapped:
            out["parts"]["azkar"] = publish_seed_azkar_makkah()
        else:
            ver = 1
            try:
                v = db.execute("SELECT version FROM azkar_meta WHERE id=1", fetch="one")
                ver = int(v[0] or 1) if v else 1
            except Exception:
                pass
            out["parts"]["azkar"] = publish_azkar_from_rows(mapped, version=ver)
    except Exception as ex:
        out["parts"]["azkar"] = f"error: {ex}"
        out["ok"] = False

    # Dua
    try:
        rows = db.execute(
            """SELECT id, title, audio_url FROM dua_items
               WHERE COALESCE(audio_url,'') <> '' ORDER BY id""",
            fetch="all",
        ) or []
        mapped = [{"id": r[0], "title": r[1] or "", "url": r[2]} for r in rows]
        out["parts"]["dua"] = publish_dua_from_rows(mapped, version=1) if mapped else "skipped (empty)"
    except Exception as ex:
        out["parts"]["dua"] = f"error: {ex}"
        out["ok"] = False

    # 99 Names
    try:
        rows = db.execute(
            """SELECT id, COALESCE(NULLIF(title,''), translit), audio_url FROM names99_items
               WHERE COALESCE(audio_url,'') <> '' ORDER BY id""",
            fetch="all",
        ) or []
        mapped = [{"id": r[0], "title": r[1] or "", "url": r[2]} for r in rows]
        out["parts"]["names99"] = publish_names_from_rows(mapped, version=1) if mapped else "skipped (empty)"
    except Exception as ex:
        out["parts"]["names99"] = f"error: {ex}"
        out["ok"] = False

    # Hadith / QA — prefer existing github_ops publishers if available
    try:
        import app as app_mod
        # Re-publish from DB via existing helpers when present
        if hasattr(app_mod, "hadith_publish_from_db"):
            out["parts"]["hadith"] = app_mod.hadith_publish_from_db()
        else:
            out["parts"]["hadith"] = "kept existing Pages files (use Admin Hadith Publish)"
    except Exception as ex:
        out["parts"]["hadith"] = f"error: {ex}"

    try:
        out["parts"]["qa"] = "kept existing Pages files (use Admin Q&A Publish)"
    except Exception as ex:
        out["parts"]["qa"] = f"error: {ex}"

    # Salawat: keep URL if permanent; flag expired hosts
    try:
        raw = gh.get_file_bytes("website/docs/salawat.json")
        if raw:
            obj = json.loads(raw.decode("utf-8"))
            url = (((obj.get("voices") or {}).get("salawat") or {}).get("url") or "")
            if "zobj.net" in url or "special=" in url:
                out["parts"]["salawat"] = (
                    "error: Salawat link looks temporary/expired — paste a permanent "
                    "https://…mp3 in Admin Salawat or upload the file"
                )
                out["ok"] = False
            else:
                out["parts"]["salawat"] = "ok (existing salawat.json)"
        else:
            out["parts"]["salawat"] = "missing salawat.json"
            out["ok"] = False
    except Exception as ex:
        out["parts"]["salawat"] = f"error: {ex}"

    out["parts"]["media"] = "ok (existing media.json on Pages)"
    out["parts"]["songs"] = "ok (existing songs/ on Pages)"

    # Shop + subscription catalogs (public prices/media only)
    try:
        import pages_catalog as pc
        plan = db.plan_row()
        # Attach JSON columns if present on plan_row
        try:
            media = db.execute(
                "SELECT shop_media_json, shop_box_contents_json FROM plan_settings WHERE id=1",
                fetch="one",
            )
            if media:
                import json as _json
                if media[0]:
                    plan["shop_media"] = _json.loads(media[0])
                if media[1]:
                    plan["shop_box_contents"] = _json.loads(media[1])
        except Exception:
            pass
        cat = pc.publish_catalogs(plan)
        out["parts"]["shop_catalog"] = cat.get("message") or "Published to GitHub"
        out["parts"]["plans_catalog"] = cat.get("plans") or "ok"
    except Exception as ex:
        out["parts"]["shop_catalog"] = f"error: {ex}"
        out["ok"] = False

    if out["ok"]:
        out["message"] = "Published to GitHub"
    else:
        out.setdefault("error", "Some parts failed — see parts")
    return out
