"""Audio storage facade: GitHub | Cloudinary | S3 | pasted HTTPS link."""
from __future__ import annotations

import json
import re
from typing import Any

import github_ops as gh
from storage import cloudinary_store, github_store, s3_store
from storage.base import LINK_PROVIDER, PROVIDERS, StoredAudio, StorageError
from storage.link_fetch import fetch_direct_mp3, assert_safe_url

MEDIA_PATH = "website/docs/media.json"


def providers_status() -> list[dict]:
    return [github_store.status(), cloudinary_store.status(), s3_store.status()]


def default_provider(settings: dict | None) -> str:
    p = str((settings or {}).get("audio_provider") or "github").strip().lower()
    return p if p in PROVIDERS else "github"


def resolve_provider(requested: str | None, settings: dict | None) -> str:
    raw = str(requested or "").strip().lower()
    if raw in ("", "default"):
        return default_provider(settings)
    if raw not in PROVIDERS:
        raise StorageError("provider must be github, cloudinary, or s3")
    return raw


def test_provider(provider: str) -> dict:
    provider = resolve_provider(provider, {"audio_provider": provider})
    if provider == "github":
        return github_store.test_connection()
    if provider == "cloudinary":
        return cloudinary_store.test_connection()
    if provider == "s3":
        return s3_store.test_connection()
    raise StorageError("Unknown provider")


def _validate_bytes(data: bytes, *, max_bytes: int, max_kbps: int | None) -> bytes:
    if max_kbps is not None:
        cleaned, errors = gh.validate_song_mp3(data)
        if errors:
            raise StorageError(errors[0])
        return cleaned
    if len(data) < 500:
        raise StorageError("File is too small")
    if len(data) > max_bytes:
        raise StorageError(f"File is too large (max {max_bytes // (1024 * 1024)} MB)")
    cleaned = gh.strip_id3(data)
    if not gh.looks_like_mp3(cleaned if cleaned else data):
        raise StorageError("File does not look like an MP3")
    return cleaned if len(cleaned) >= 64 else data


def upload_bytes(
    data: bytes,
    *,
    provider: str,
    docs_rel: str,
    object_key: str,
    max_bytes: int = 5 * 1024 * 1024,
    max_kbps: int | None = None,
) -> StoredAudio:
    cleaned = _validate_bytes(data, max_bytes=max_bytes, max_kbps=max_kbps)
    if provider == "github":
        return github_store.upload(cleaned, docs_rel)
    if provider == "cloudinary":
        return cloudinary_store.upload(cleaned, object_key.replace(".", "_"))
    if provider == "s3":
        return s3_store.upload(cleaned, object_key)
    raise StorageError("Unknown provider")


def register_link(url: str, *, max_kbps: int | None = None) -> StoredAudio:
    """Validate a permanent HTTPS MP3 link via headers only (no full download / no bitrate cap).

    Uploads still use upload_bytes() with safe size/bitrate limits.
    """
    from storage.link_fetch import probe_playable_mp3, LINK_PROBE_MAX_BYTES

    assert_safe_url(url)
    ok, err = probe_playable_mp3(url)
    if not ok:
        raise StorageError(err or "Not a playable MP3")
    # Size unknown without Content-Length; store 0 (device streams the URL).
    _ = max_kbps  # ignored for links (long audio allowed)
    _ = LINK_PROBE_MAX_BYTES
    return StoredAudio(provider=LINK_PROVIDER, url=url.strip(), key="", size=0)


def delete_stored(meta: dict | None) -> None:
    """Delete provider-owned object. Pasted links are never deleted remotely."""
    if not meta or not isinstance(meta, dict):
        return
    provider = str(meta.get("provider") or "")
    key = str(meta.get("key") or "")
    if provider == LINK_PROVIDER or not key:
        return
    if provider == "github":
        github_store.delete(key)
    elif provider == "cloudinary":
        cloudinary_store.delete(key)
    elif provider == "s3":
        s3_store.delete(key)


def load_media() -> dict[str, Any]:
    raw = gh.get_file_bytes(MEDIA_PATH)
    if not raw:
        return {"version": 0, "adhan": {}, "huruf": {}}
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        return {"version": 0, "adhan": {}, "huruf": {}}
    if not isinstance(obj, dict):
        return {"version": 0, "adhan": {}, "huruf": {}}
    obj.setdefault("version", 0)
    obj.setdefault("adhan", {})
    obj.setdefault("huruf", {})
    return obj


def save_media(media: dict[str, Any], message: str) -> str:
    media = dict(media)
    media["version"] = int(media.get("version") or 0) + 1
    raw = json.dumps(media, ensure_ascii=True, separators=(",", ":")).encode()
    if len(raw) > 4000:
        raise StorageError("media.json would exceed 4000 bytes; use shorter URLs")
    return gh.atomic_update({MEDIA_PATH: raw}, message)


def entry_from_stored(stored: StoredAudio) -> dict[str, Any]:
    return stored.meta()


def public_play_url(entry: dict | None, fallback_rel: str, version: int = 0) -> str | None:
    if entry and entry.get("url"):
        return str(entry["url"])
    if fallback_rel:
        base = github_store.public_url_for_docs_path(fallback_rel)
        return f"{base}?v={version}" if version else base
    return None


_SAFE_KEY = re.compile(r"^[a-zA-Z0-9_./-]{1,120}$")


def object_key_for(kind: str, name: str) -> str:
    key = f"ruju/{kind}/{name}".replace("//", "/")
    if not _SAFE_KEY.match(key):
        raise StorageError("Bad storage object key")
    return key


def parse_huruf_link_lines(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse lines like '01 https://…/alif.mp3'. Preview only — does not download."""
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[str] = set()
    if not (text or "").strip():
        return [], ["Paste at least one line: NN https://…mp3"]
    for i, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(\d{1,2})\s+(https://\S+)$", line, re.I)
        if not m:
            errors.append(f"Line {i}: use format NN https://…mp3 (got: {line[:60]})")
            continue
        n = int(m.group(1))
        url = m.group(2).strip()
        if n < 1 or n > 28:
            errors.append(f"Line {i}: letter number must be 01..28")
            continue
        stem = f"{n:02d}"
        if stem in seen:
            errors.append(f"Line {i}: duplicate letter {stem}")
            continue
        seen.add(stem)
        try:
            assert_safe_url(url)
        except StorageError as ex:
            errors.append(f"Line {i} ({stem}): {ex}")
            continue
        name = gh.HURUF_NAMES[n - 1]
        rows.append({"n": n, "id": stem, "name": name, "url": url})
    if not rows and not errors:
        errors.append("No valid letter links found")
    return rows, errors


def _title_from_song_url(url: str) -> str:
    from urllib.parse import urlparse, unquote
    path = unquote(urlparse(url).path or "")
    name = path.rsplit("/", 1)[-1] if path else ""
    name = re.sub(r"\.mp3$", "", name, flags=re.I)
    name = re.sub(r"[_\-]+", " ", name).strip()
    name = re.sub(r"[^A-Za-z0-9 .'\-,!?()]", "", name).strip()
    if not name or not re.search(r"[A-Za-z]", name):
        name = "Song"
    return name[:60]


def parse_song_link_lines(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse bulk song links. Formats (one per line):
    Title | Artist | https://…mp3
    Title | https://…mp3
    https://…mp3
    """
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    if not (text or "").strip():
        return [], ["Paste at least one line: Title | Artist | https://…mp3"]
    for i, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Prefer pipe-separated fields; also accept a lone URL.
        url = ""
        title = ""
        artist = ""
        if "|" in line:
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 3:
                title, artist, url = parts[0], parts[1], parts[2]
            elif len(parts) == 2:
                a, b = parts
                if b.lower().startswith("https://"):
                    title, url = a, b
                elif a.lower().startswith("https://"):
                    url, title = a, b
                else:
                    errors.append(f"Line {i}: need a https://…mp3 URL (got: {line[:60]})")
                    continue
            else:
                errors.append(f"Line {i}: use Title | Artist | https://…mp3")
                continue
        else:
            m = re.search(r"(https://\S+)", line, re.I)
            if not m:
                errors.append(f"Line {i}: missing https://…mp3 URL")
                continue
            url = m.group(1).strip()
            before = line[: m.start()].strip(" -|")
            title = before
        url = url.split()[0].strip()
        try:
            assert_safe_url(url)
        except StorageError as ex:
            errors.append(f"Line {i}: {ex}")
            continue
        if not title:
            title = _title_from_song_url(url)
        if (err := gh.song_title_ok(title)):
            errors.append(f"Line {i}: {err}")
            continue
        if (err := gh.song_artist_ok(artist)):
            errors.append(f"Line {i}: {err}")
            continue
        rows.append({"title": title.strip(), "artist": (artist or "").strip(), "url": url})
    if len(rows) > 200:
        errors.append("Max 200 song links per paste")
        rows = rows[:200]
    if not rows and not errors:
        errors.append("No valid song links found")
    return rows, errors
