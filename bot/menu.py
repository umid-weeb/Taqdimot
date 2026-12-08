"""Buyurtmachi menyusi — doimiy pastki NAVIGATSIYA tugmalari (reply-keyboard), 2 ustun.

SlaydTop namunasidagidek: tugmalar pastda doimiy turadi, bosilganda matn yuboradi.
handler matnni `LABELS` orqali `key` ga xaritalaydi (act: callback emas).
"""
from __future__ import annotations

from typing import Dict, List

# Bosh menyu — tartib skrinshotdagidek (2 ustun)
FUNCTIONS: List[dict] = [
    {"key": "slides:taqdimot", "label": "🖥️ Taqdimot (Slayd)"},
    {"key": "slides:3d", "label": "🧊 3D taqdimot"},
    {"key": "slides:pro", "label": "💼 Professional slayd"},
    {"key": "tool:quiz", "label": "🧠 Quiz / Test"},
    {"key": "tool:krosvord", "label": "🧩 Krosvord"},
    {"key": "tool:infografika", "label": "📊 Infografika"},
    {"key": "tool:insho", "label": "🖊️ Insho / Essey"},
    {"key": "doc:mustaqil_ish", "label": "📑 Mustaqil ish"},
    {"key": "doc:referat", "label": "🗒️ Referat"},
    {"key": "doc:kurs_ishi", "label": "📘 Kurs ishi"},
    {"key": "doc:diplom", "label": "🎓 Diplom ishi"},
    {"key": "doc:maqola", "label": "📰 Maqola"},
    {"key": "doc:tezis", "label": "📌 Tezis"},
    {"key": "u:files", "label": "🗂️ Mening fayllarim"},
    {"key": "u:balance", "label": "🪙 Balans"},
    {"key": "u:free", "label": "🎁 Bepul olish"},
]
SETTINGS = {"key": "u:settings", "label": "⚙️ Sozlamalar"}
ADMIN_LABEL = "🧰 Admin panel"

ALL: Dict[str, str] = {it["key"]: it["label"] for it in FUNCTIONS}
ALL[SETTINGS["key"]] = SETTINGS["label"]

# teskari xarita: tugma matni -> key (navigatsiya tugmalari matn yuboradi)
LABELS: Dict[str, str] = {label: key for key, label in ALL.items()}


def main_keyboard(is_admin: bool = False) -> dict:
    """Doimiy pastki navigatsiya paneli (reply-keyboard), 2 ustun."""
    rows: list = []
    row: list = []
    for it in FUNCTIONS:
        row.append({"text": it["label"]})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": SETTINGS["label"]}])
    if is_admin:
        rows.append([{"text": ADMIN_LABEL}])
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


def key_for_label(text: str) -> str | None:
    """Navigatsiya tugmasi matnidan key (yo'q bo'lsa None)."""
    return LABELS.get((text or "").strip())


def label_of(key: str) -> str:
    return ALL.get(key, key)
