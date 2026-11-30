"""Compact prayer-time calculator (MWL / ISNA / Egypt / UmmAlQura / Karachi).
Server-side only — device may also compute locally. Used for 7-day offline packs.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


def _deg(x: float) -> float:
    return math.degrees(x)


def _rad(x: float) -> float:
    return math.radians(x)


def _norm360(x: float) -> float:
    return x % 360.0


def _julian(d: date) -> float:
    a = (14 - d.month) // 12
    y = d.year + 4800 - a
    m = d.month + 12 * a - 3
    return d.day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045


def _sun_position(jd: float) -> tuple[float, float]:
    d = jd - 2451545.0
    g = _norm360(357.529 + 0.98560028 * d)
    q = _norm360(280.459 + 0.98564736 * d)
    l = _norm360(q + 1.915 * math.sin(_rad(g)) + 0.020 * math.sin(_rad(2 * g)))
    e = 23.439 - 0.00000036 * d
    ra = _deg(math.atan2(math.cos(_rad(e)) * math.sin(_rad(l)), math.cos(_rad(l)))) / 15.0
    if ra < 0:
        ra += 24
    decl = _deg(math.asin(math.sin(_rad(e)) * math.sin(_rad(l))))
    return ra, decl


def _hour_angle(lat: float, decl: float, angle: float) -> float:
    # angle degrees below horizon (e.g. 18 for Fajr)
    x = (math.sin(_rad(-angle)) - math.sin(_rad(lat)) * math.sin(_rad(decl))) / (
        math.cos(_rad(lat)) * math.cos(_rad(decl))
    )
    x = max(-1.0, min(1.0, x))
    return _deg(math.acos(x)) / 15.0


def _method_angles(method: str) -> tuple[float, float, float]:
    m = (method or "MWL").lower()
    if m in ("isna",):
        return 15.0, 1.0, 15.0  # fajr, maghrib delay unused, isha
    if m in ("egypt", "egyptian"):
        return 19.5, 1.0, 17.5
    if m in ("ummalqura", "umm", "makkah"):
        return 18.5, 1.0, 90.0  # isha = 90 min after maghrib sentinel
    if m in ("karachi",):
        return 18.0, 1.0, 18.0
    return 18.0, 1.0, 17.0  # MWL


def _asr_factor(asr: str) -> float:
    return 2.0 if (asr or "").lower().startswith("hana") else 1.0


def _fmt_min(mins: float) -> str:
    m = int(round(mins)) % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def times_for_day(
    d: date,
    *,
    lat: float,
    lon: float,
    tz_name: str,
    method: str = "MWL",
    asr: str = "Shafi",
    adj: dict[str, int] | None = None,
) -> dict[str, str]:
    """Return local clock strings for one civil day."""
    adj = adj or {}
    fajr_a, _, isha_a = _method_angles(method)
    jd = _julian(d) - lon / (15.0 * 24.0)
    ra, decl = _sun_position(jd)
    # transit (solar noon) approximate in hours UTC offset handled via zone
    try:
        zi = ZoneInfo(tz_name) if tz_name else timezone.utc
    except Exception:
        zi = timezone.utc
    # Equation of time / noon: use longitude + RA
    # Midday UTC hours:
    noon_utc = (12.0 - lon / 15.0)  # rough; refine with RA later if needed
    # Better: midday local ≈ 12 + (timezone offset) — compute via sample
    sample = datetime(d.year, d.month, d.day, 12, 0, tzinfo=zi)
    off_h = sample.utcoffset().total_seconds() / 3600.0 if sample.utcoffset() else 0.0
    # Solar noon in local hours
    eqt = ra / 15.0  # coarse
    noon = 12 + off_h - lon / 15.0  # local civil approx
    # Use classic hour-angle offsets from noon
    sunrise_ha = _hour_angle(lat, decl, 0.833)
    fajr_ha = _hour_angle(lat, decl, fajr_a)
    # Asr
    af = _asr_factor(asr)
    abs_lat_decl = abs(lat - decl)
    asr_ang = _deg(math.atan(1.0 / (af + math.tan(_rad(abs_lat_decl)))))
    asr_ha = _hour_angle(lat, decl, asr_ang)

    fajr = noon - fajr_ha
    sunrise = noon - sunrise_ha
    dhuhr = noon
    asr_t = noon + asr_ha
    maghrib = noon + sunrise_ha
    if isha_a >= 90:
        isha = maghrib + 1.5  # 90 minutes
    else:
        isha_ha = _hour_angle(lat, decl, isha_a)
        isha = noon + isha_ha

    def apply(name: str, hours: float) -> str:
        mins = hours * 60.0 + float(adj.get(name, 0) or 0)
        return _fmt_min(mins)

    return {
        "date": d.isoformat(),
        "fajr": apply("fajr", fajr),
        "sunrise": apply("sunrise", sunrise),
        "dhuhr": apply("dhuhr", dhuhr),
        "asr": apply("asr", asr_t),
        "maghrib": apply("maghrib", maghrib),
        "isha": apply("isha", isha),
    }


def pack_days(
    *,
    lat: float,
    lon: float,
    tz_name: str,
    method: str = "MWL",
    asr: str = "Shafi",
    adj: dict[str, int] | None = None,
    days: int = 7,
    start: date | None = None,
) -> list[dict[str, Any]]:
    start = start or datetime.now(ZoneInfo(tz_name) if tz_name else timezone.utc).date()
    out = []
    for i in range(max(1, min(days, 14))):
        out.append(times_for_day(start + timedelta(days=i), lat=lat, lon=lon,
                                 tz_name=tz_name, method=method, asr=asr, adj=adj))
    return out
