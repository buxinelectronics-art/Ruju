"""Convert IANA / offset inputs to POSIX TZ strings for ESP32 setenv(TZ).

ESP32 newlib understands POSIX TZ (e.g. GMT0, IST-5:30, CST6CDT,M3.2.0,M11.1.0).
IANA names like Africa/Banjul are NOT understood and silently become UTC.
"""
from __future__ import annotations

# Common zones used by the app city list / phones. Values are POSIX TZ strings.
_IANA_POSIX: dict[str, str] = {
    "UTC": "GMT0",
    "Etc/UTC": "GMT0",
    "Etc/GMT": "GMT0",
    "Africa/Banjul": "GMT0",
    "Africa/Dakar": "GMT0",
    "Africa/Abidjan": "GMT0",
    "Africa/Accra": "GMT0",
    "Africa/Lagos": "WAT-1",
    "Africa/Cairo": "EET-2EEST,M4.5.5/0,M10.5.4/24",
    "Africa/Johannesburg": "SAST-2",
    "Africa/Nairobi": "EAT-3",
    "Europe/London": "GMT0BST,M3.5.0/1,M10.5.0",
    "Europe/Paris": "CET-1CEST,M3.5.0,M10.5.0/3",
    "Europe/Berlin": "CET-1CEST,M3.5.0,M10.5.0/3",
    "Europe/Istanbul": "TRT-3",
    "Asia/Dubai": "GST-4",
    "Asia/Karachi": "PKT-5",
    "Asia/Kolkata": "IST-5:30",
    "Asia/Calcutta": "IST-5:30",
    "Asia/Dhaka": "BST-6",
    "Asia/Jakarta": "WIB-7",
    "Asia/Bangkok": "ICT-7",
    "Asia/Shanghai": "CST-8",
    "Asia/Singapore": "SGT-8",
    "Asia/Tokyo": "JST-9",
    "Asia/Riyadh": "AST-3",
    "Asia/Makassar": "WITA-8",
    "Australia/Sydney": "AEST-10AEDT,M10.1.0,M4.1.0/3",
    "America/New_York": "EST5EDT,M3.2.0,M11.1.0",
    "America/Chicago": "CST6CDT,M3.2.0,M11.1.0",
    "America/Denver": "MST7MDT,M3.2.0,M11.1.0",
    "America/Los_Angeles": "PST8PDT,M3.2.0,M11.1.0",
    "America/Toronto": "EST5EDT,M3.2.0,M11.1.0",
    "Pacific/Auckland": "NZST-12NZDT,M9.5.0,M4.1.0/3",
}


def offset_min_to_posix(utc_offset_min: int) -> str:
    """utc_offset_min = minutes east of UTC (e.g. India +330). POSIX sign is inverted."""
    try:
        off = int(utc_offset_min)
    except (TypeError, ValueError):
        return "GMT0"
    if off < -14 * 60 or off > 14 * 60:
        return "GMT0"
    # POSIX: local = UTC + (-sign)*|offset|  →  for UTC+5:30 use GMT-5:30
    sign = "-" if off >= 0 else "+"
    abs_m = abs(off)
    h, m = divmod(abs_m, 60)
    if m:
        return f"GMT{sign}{h}:{m:02d}"
    if h == 0:
        return "GMT0"
    return f"GMT{sign}{h}"


def looks_posix(tz: str) -> bool:
    s = (tz or "").strip()
    if not s or len(s) > 40 or any(c in s for c in " \t\r\n\"'"):
        return False
    if "/" in s:  # IANA
        return False
    return True


def to_posix(timezone: str | None, utc_offset_min: int | None = None) -> str:
    """Return a POSIX TZ string safe for ESP32 (max 40 chars, no spaces)."""
    raw = str(timezone or "").strip()
    if looks_posix(raw):
        return raw[:40]
    if raw in _IANA_POSIX:
        return _IANA_POSIX[raw]
    # Try without spaces / common aliases
    key = raw.replace(" ", "_")
    if key in _IANA_POSIX:
        return _IANA_POSIX[key]
    if utc_offset_min is not None:
        return offset_min_to_posix(utc_offset_min)
    return "GMT0"
