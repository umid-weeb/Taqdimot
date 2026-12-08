"""Buyurtmachi menyusi — skrinshotlarda belgilangan (✓) funksiyalar.

Har bir funksiya: {key, label}. key generatsiya bosqichida OsonSlayd servisiga
ulanadi (keyingi bosqich). Hozir tanlanganda "tez orada" deb javob beradi.
"""
from __future__ import annotations

from typing import Dict, List

# Kategoriya -> (sarlavha, funksiyalar)
CATEGORIES: Dict[str, tuple[str, List[dict]]] = {
    "slides": ("📊 Taqdimotlar", [
        {"key": "slides:taqdimot", "label": "📊 Taqdimot (Slayd)"},
        {"key": "slides:3d", "label": "🧊 3D taqdimot"},
        {"key": "slides:pro", "label": "🖼 Professional slayd"},
    ]),
    "docs": ("📄 Ilmiy ishlar", [
        {"key": "doc:mustaqil_ish", "label": "📄 Mustaqil ish"},
        {"key": "doc:referat", "label": "📝 Referat"},
        {"key": "doc:kurs_ishi", "label": "📘 Kurs ishi"},
        {"key": "doc:diplom", "label": "🎓 Diplom ishi"},
        {"key": "doc:maqola", "label": "🔬 Maqola"},
        {"key": "doc:tezis", "label": "🎤 Tezis"},
    ]),
    "tools": ("🧰 Vositalar", [
        {"key": "tool:quiz", "label": "🎮 Quiz / Test"},
        {"key": "tool:krosvord", "label": "🧩 Krosvord"},
        {"key": "tool:infografika", "label": "📊 Infografika"},
        {"key": "tool:insho", "label": "✍️ Insho / Essey"},
    ]),
}

UTILITY: List[dict] = [
    {"key": "u:files", "label": "📁 Mening fayllarim"},
    {"key": "u:balance", "label": "💰 Balans"},
    {"key": "u:free", "label": "🆓 Bepul olish"},
    {"key": "u:settings", "label": "⚙️ Sozlamalar"},
]

# key -> label (barcha funksiyalar), tez qidirish uchun
ALL: Dict[str, str] = {}
for _title, _items in CATEGORIES.values():
    for _it in _items:
        ALL[_it["key"]] = _it["label"]
for _it in UTILITY:
    ALL[_it["key"]] = _it["label"]


def _rows(items: List[dict], per_row: int = 2) -> list:
    rows, row = [], []
    for it in items:
        row.append({"text": it["label"], "callback_data": f"act:{it['key']}"})
        if len(row) == per_row:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def main_keyboard() -> dict:
    """Bosh menyu: kategoriyalar + utility tugmalari."""
    rows = [[{"text": title, "callback_data": f"cat:{cat}"}]
            for cat, (title, _items) in CATEGORIES.items()]
    rows += _rows(UTILITY, per_row=2)
    return {"inline_keyboard": rows}


def category_keyboard(cat: str) -> dict | None:
    data = CATEGORIES.get(cat)
    if data is None:
        return None
    rows = _rows(data[1], per_row=1)
    rows.append([{"text": "⬅️ Orqaga", "callback_data": "home"}])
    return {"inline_keyboard": rows}


def label_of(key: str) -> str:
    return ALL.get(key, key)
