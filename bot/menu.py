"""Buyurtmachi menyusi — skrinshotlardagidek, tekis 2 ustunli chiroyli tugmalar.

Belgilangan (✓) funksiyalar: taqdimotlar, ilmiy ishlar, quiz/krosvord/infografika/insho,
fayllar, balans. Generatsiya keyingi bosqichda OsonSlayd servislariga ulanadi.
"""
from __future__ import annotations

from typing import Dict, List

# Bosh menyu — tartib skrinshotdagidek (2 ustun)
FUNCTIONS: List[dict] = [
    {"key": "slides:taqdimot", "label": "📊 Taqdimot (Slayd)"},
    {"key": "slides:3d", "label": "🧊 3D taqdimot"},
    {"key": "slides:pro", "label": "🖼 Professional slayd"},
    {"key": "tool:quiz", "label": "🎮 Quiz / Test"},
    {"key": "tool:krosvord", "label": "🧩 Krosvord"},
    {"key": "tool:infografika", "label": "📈 Infografika"},
    {"key": "tool:insho", "label": "✍️ Insho / Essey"},
    {"key": "doc:mustaqil_ish", "label": "📄 Mustaqil ish"},
    {"key": "doc:referat", "label": "📝 Referat"},
    {"key": "doc:kurs_ishi", "label": "📘 Kurs ishi"},
    {"key": "doc:diplom", "label": "🎓 Diplom ishi"},
    {"key": "doc:maqola", "label": "🔬 Maqola"},
    {"key": "doc:tezis", "label": "🎤 Tezis"},
    {"key": "u:files", "label": "📁 Mening fayllarim"},
    {"key": "u:balance", "label": "💰 Balans"},
    {"key": "u:free", "label": "🆓 Bepul olish"},
]
SETTINGS = {"key": "u:settings", "label": "⚙️ Sozlamalar"}

ALL: Dict[str, str] = {it["key"]: it["label"] for it in FUNCTIONS}
ALL[SETTINGS["key"]] = SETTINGS["label"]


def main_keyboard(is_admin: bool = False) -> dict:
    """Tekis 2 ustunli grid + Sozlamalar; admin bo'lsa pastda boshqaruv tugmasi."""
    rows: list = []
    row: list = []
    for it in FUNCTIONS:
        row.append({"text": it["label"], "callback_data": f"act:{it['key']}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": SETTINGS["label"], "callback_data": f"act:{SETTINGS['key']}"}])
    if is_admin:
        rows.append([{"text": "🛠 Admin panel", "callback_data": "openadmin"}])
    return {"inline_keyboard": rows}


def label_of(key: str) -> str:
    return ALL.get(key, key)
