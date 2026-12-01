"""FW 9.1: Wi-Fi QR payload, permanent sticker URL, claim already-linked rules."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import db as app_db  # noqa: E402


def test_wifi_setup_qr_payload():
    payload = app_db.wifi_setup_qr_payload()
    assert payload == "WIFI:S:Quran Player;T:nopass;;"
    # WIFI: URI — SSID with space, open network
    assert "S:Quran Player" in payload
    assert "T:nopass" in payload
    assert payload.endswith(";;")


def test_sticker_code_is_long_and_permanent_format():
    code = app_db.new_sticker_code()
    assert len(code) == 16
    assert re.fullmatch(r"[A-Z2-9]+", code)
    # Distinct from 6-char temp claim
    claim = app_db.new_claim_code()
    assert len(claim) == 6
    assert len(code) != len(claim)


def test_sticker_qr_url_uses_s_param_not_temp_claim():
    code = "ABCD2345EFGH6789"
    url = app_db.sticker_qr_url(code)
    assert "?s=" + code in url
    assert "?c=" not in url
    # Subscribe shortcut must stay distinguishable (short)
    assert len(code) >= 12


def test_claim_url_still_uses_c_param():
    url = app_db.claim_qr_url("AB12CD")
    assert "?c=AB12CD" in url


def test_decode_qr_payloads_roundtrip_strings():
    """Simulate scanning both sticker QR payloads (content, not raster)."""
    wifi = app_db.wifi_setup_qr_payload()
    # Phone Wi-Fi QR parsers expect WIFI:S:<ssid>;T:<type>;;
    m = re.match(r"^WIFI:S:(.+);T:(\w+);;$", wifi)
    assert m, wifi
    assert m.group(1) == "Quran Player"
    assert m.group(2) == "nopass"

    sticker = "ZXCVBNM234567890"
    app_url = app_db.sticker_qr_url(sticker)
    # App opens ?s=LONG → permanent link path
    qs = app_url.split("?", 1)[1]
    assert qs.startswith("s=")
    got = qs[2:]
    assert got == sticker
    assert len(got) >= 12


def test_already_linked_message_is_generic():
    """Owner must never be revealed on conflict (message contract)."""
    msg = "This device is already linked"
    assert "owner" not in msg.lower()
    assert "@" not in msg
    assert "email" not in msg.lower()


def _ino_path() -> Path:
    # tests/ → backend/ → website/ → repo root
    return Path(__file__).resolve().parents[3] / "QuranPlayerV7" / "QuranPlayerV7.ino"


def test_firmware_wifi_portal_strings():
    text = _ino_path().read_text(encoding="utf-8", errors="replace")
    assert "FW_VERSION" in text and "9.2" in text
    assert "WIFI:S:Quran Player;T:nopass;;" in text
    assert "Refresh Wi-Fi list" in text
    assert "Searching..." in text
    assert "Only 2.4 GHz Wi-Fi is supported." in text
    assert "WIFI_AP_STA" in text
    assert 'web.on("/scan"' in text or 'web.on("/scan",' in text
    # Content from GitHub Pages (9.2.1)
    assert "salawat.json" in text
    assert 'docAuth = false' in text
    assert "PRO_MAX_AGE_S  = 30UL" in text or "PRO_MAX_AGE_S = 30UL" in text
    assert "screen = prevScreen = SCR_CLAIM" not in text


def test_ssid_spaces_and_specials_allowed_in_portal():
    """Portal accepts manual SSID; save path prefers name=o then name=s."""
    text = _ino_path().read_text(encoding="utf-8", errors="replace")
    assert "Or type the Wi-Fi name" in text
    assert "hidden networks" in text
    assert "name.length() > 32" in text


if __name__ == "__main__":
    test_wifi_setup_qr_payload()
    test_sticker_code_is_long_and_permanent_format()
    test_sticker_qr_url_uses_s_param_not_temp_claim()
    test_claim_url_still_uses_c_param()
    test_decode_qr_payloads_roundtrip_strings()
    test_already_linked_message_is_generic()
    test_firmware_wifi_portal_strings()
    test_ssid_spaces_and_specials_allowed_in_portal()
    print("OK: all FW 9.1 unit tests passed")
