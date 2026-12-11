"""Seed GitHub Pages teach catalog + first lessons (reviewed=false)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs" / "teach"

SCREENS = [
    {"id": "faith", "title": "Faith", "icon": "F", "type": "TEXT", "order": 1},
    {"id": "pillars", "title": "Five Pillars", "icon": "5", "type": "TEXT", "order": 2},
    {"id": "prayer_g", "title": "Prayer guide", "icon": "P", "type": "TEXT", "order": 3},
    {"id": "ramadan_g", "title": "Ramadan", "icon": "R", "type": "TEXT", "order": 4},
    {"id": "hajj", "title": "Hajj & Umrah", "icon": "H", "type": "TEXT", "order": 5},
    {"id": "calendar", "title": "Islamic calendar", "icon": "C", "type": "TEXT", "order": 6},
    {"id": "prophets", "title": "Prophets", "icon": "N", "type": "TEXT", "order": 7},
    {"id": "manners", "title": "Manners", "icon": "M", "type": "TEXT", "order": 8},
    {"id": "family", "title": "Family", "icon": "Y", "type": "TEXT", "order": 9},
    {"id": "janazah", "title": "Janazah", "icon": "J", "type": "TEXT", "order": 10},
    {"id": "quran_b", "title": "Quran basics", "icon": "Q", "type": "TEXT", "order": 11},
    {"id": "quiz", "title": "Quiz", "icon": "?", "type": "TEXT", "order": 12},
    {"id": "newmuslim", "title": "New Muslim", "icon": "U", "type": "TEXT", "order": 13},
    {"id": "lectures", "title": "Lectures", "icon": "L", "type": "AUDIO", "order": 14},
    {"id": "daily", "title": "Daily lesson", "icon": "D", "type": "TEXT", "order": 15},
]

# Well-known, high-level summaries only. reviewed=false. Empty where unsure.
LESSONS: dict[str, list[dict]] = {
    "faith": [
        {
            "id": "001",
            "title": "Meaning of Islam",
            "pages": [
                "Islam means peaceful submission to Allah alone.",
                "A Muslim is one who accepts this and follows the Prophet Muhammad (peace be upon him).",
            ],
        },
        {
            "id": "002",
            "title": "Six articles of faith",
            "pages": [
                "Iman includes belief in Allah, His angels, His books, His messengers, the Last Day, and divine decree (qadar).",
                "These are well-known pillars of creed taught across mainstream Sunni scholarship.",
            ],
        },
        {
            "id": "003",
            "title": "The Shahada",
            "pages": [
                "The testimony of faith: there is no god but Allah, and Muhammad is the Messenger of Allah.",
                "It is the door of Islam. Learn it carefully with a teacher when you can.",
            ],
        },
    ],
    "pillars": [
        {
            "id": "001",
            "title": "The Five Pillars",
            "pages": [
                "1) Shahada  2) Salah  3) Zakat  4) Sawm (Ramadan)  5) Hajj for those able.",
                "These five are the famous pillars reported in authentic hadith.",
            ],
        },
    ],
    "prayer_g": [
        {
            "id": "001",
            "title": "Wudu overview",
            "pages": [
                "Wudu is washing for prayer: face, arms to the elbows, wipe the head, wash the feet.",
                "Details of order and what breaks wudu differ by school. Confirm with a local scholar.",
            ],
        },
        {
            "id": "002",
            "title": "Salah is on time",
            "pages": [
                "Pray the five daily prayers in their times. The device shows times for your location.",
                "If you are learning, start with the obligatory prayers and ask a teacher for the postures.",
            ],
        },
        {
            "id": "003",
            "title": "Ghusl and tayammum",
            "pages": [
                "Ghusl is a full ritual bath when required. Tayammum is a dry purification when water cannot be used.",
                "This lesson is a reminder only. Leave empty ruling details — ask a qualified teacher.",
            ],
        },
    ],
    "ramadan_g": [
        {
            "id": "001",
            "title": "What is Ramadan?",
            "pages": [
                "Ramadan is the ninth Hijri month. Muslims fast from dawn (Fajr) until sunset (Maghrib).",
                "Fasting means no food, drink, or marital relations from dawn to sunset, with known exceptions.",
            ],
        },
        {
            "id": "002",
            "title": "Suhoor and iftar",
            "pages": [
                "Suhoor is the pre-dawn meal. Iftar is breaking the fast at Maghrib.",
                "The device can remind you near Fajr and Maghrib when Ramadan mode is on.",
            ],
        },
    ],
    "hajj": [
        {
            "id": "001",
            "title": "What is Hajj?",
            "pages": [
                "Hajj is the pilgrimage to Makkah in Dhul-Hijjah, required once in a lifetime for those who are able.",
                "Umrah is a lesser pilgrimage that can be done more often. Learn the rites from a reliable guide.",
            ],
        },
    ],
    "calendar": [
        {
            "id": "001",
            "title": "Hijri months",
            "pages": [
                "The Islamic year has 12 lunar months. Ramadan is month 9. Dhul-Hijjah is month 12.",
                "Special days include the two Eids. Local moon sighting may affect the exact dates.",
            ],
        },
    ],
    "prophets": [
        {
            "id": "001",
            "title": "Belief in the messengers",
            "pages": [
                "Muslims believe in all prophets Allah sent, including Nuh, Ibrahim, Musa, Isa, and Muhammad (peace be upon them).",
                "Muhammad is the final messenger. Stories of prophets are in the Quran — read with a teacher.",
            ],
        },
    ],
    "manners": [
        {
            "id": "001",
            "title": "Good character",
            "pages": [
                "The Prophet (peace be upon him) was sent to perfect good character.",
                "Speak truthfully, keep promises, be gentle with parents and neighbours.",
            ],
        },
    ],
    "family": [
        {
            "id": "001",
            "title": "Parents and kindness",
            "pages": [
                "The Quran commands kindness to parents. Do not say even 'uff' to them in anger.",
                "Family rights are detailed in Islamic teaching — seek a local scholar for family rulings.",
            ],
        },
    ],
    "janazah": [
        {
            "id": "001",
            "title": "Remembering death",
            "pages": [
                "Remembering death softens the heart. Prepare with prayer, repentance, and good deeds.",
                "Funeral rites (janazah) have specific steps. Ask your community for practical guidance.",
            ],
        },
    ],
    "quran_b": [
        {
            "id": "001",
            "title": "What is the Quran?",
            "pages": [
                "The Quran is the word of Allah revealed to Prophet Muhammad (peace be upon him).",
                "Listen often. This player can play recitation. Learn tajweed with a qualified teacher.",
            ],
        },
    ],
    "quiz": [
        {
            "id": "001",
            "title": "Starter quiz note",
            "pages": [
                "Open the Q&A screen for question banks already on the device content.",
                "More kid-friendly quizzes can be added here by Admin later.",
            ],
        },
    ],
    "newmuslim": [
        {
            "id": "001",
            "title": "First steps",
            "pages": [
                "Welcome. Learn the Shahada, how to purify, and how to pray step by step with a mentor.",
                "Do not rush complex rulings. Focus on prayer, cleanliness, and good company.",
            ],
        },
    ],
    "lectures": [],  # AUDIO placeholders — empty until Admin adds links
    "daily": [
        {
            "id": "001",
            "title": "Begin with Bismillah",
            "pages": [
                "Start your day in the name of Allah. Pray on time and keep your tongue gentle.",
            ],
        },
        {
            "id": "002",
            "title": "Gratitude",
            "pages": [
                "Say alhamdulillah for what you have. Gratitude is a path to more blessing.",
            ],
        },
    ],
}

EMPTY_REPORT = [
    "lectures (no audio links yet)",
    "ghusl/tayammum detailed rulings (overview only)",
    "40 Nawawi full set (use Hadith screen / add later)",
    "99 Names full set (use existing Names screen)",
    "adhkar morning/evening full sets (use Azkar screen)",
]


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    screens = []
    for s in SCREENS:
        screens.append({**s, "hidden": False, "reviewed": False})
    write_json(ROOT / "screens.json", {"version": 1, "screens": screens})

    for sid, lessons in LESSONS.items():
        items = []
        for les in lessons:
            body = {
                "id": les["id"],
                "title": les["title"],
                "lang": "en",
                "reviewed": False,
                "pages": les.get("pages") or [],
                "audio": les.get("audio") or "",
            }
            write_json(ROOT / sid / f"{les['id']}.json", body)
            items.append({"id": les["id"], "title": les["title"], "type": "TEXT" if body["pages"] else "AUDIO"})
        write_json(
            ROOT / sid / "index.json",
            {"version": 1, "screen": sid, "count": len(items), "items": items},
        )
        if not lessons:
            (ROOT / sid).mkdir(parents=True, exist_ok=True)
            write_json(
                ROOT / sid / "index.json",
                {"version": 1, "screen": sid, "count": 0, "items": [], "empty": True},
            )

    write_json(ROOT / "EMPTY.md.json", {"empty_or_stub": EMPTY_REPORT})
    print("seeded", ROOT)


if __name__ == "__main__":
    main()
