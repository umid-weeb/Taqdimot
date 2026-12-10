"""Titul varaq ma'lumotlari — bir marta so'raladi, foydalanuvchida saqlanadi
(plan/akademik-ishlar-standartlari.md §10, P0-5).

Foydalanuvchi har maydonni yangi qatorda yozadi; «Fakultet: ...» kabi yorliqli qatorlar
ham tushuniladi. Keraksiz maydon «-» bilan o'tkaziladi.
"""
from __future__ import annotations

import html
import json
import re

FIELDS = [
    ("otm", "OTM nomi", ("otm", "universitet", "institut", "oliygoh", "вуз", "university")),
    ("fakultet", "Fakultet", ("fakultet", "факультет", "faculty")),
    ("kafedra", "Kafedra", ("kafedra", "кафедра", "department")),
    ("yonalish", "Ta'lim yo'nalishi", ("yo'nalish", "yonalish", "ta'lim", "направление", "programme", "mutaxassislik")),
    ("fan", "Fan nomi", ("fan", "дисциплина", "предмет", "subject")),
    ("guruh", "Guruh", ("guruh", "группа", "group")),
    ("fio", "F.I.Sh. (sizning)", ("f.i.sh", "fish", "fio", "ism", "talaba", "фио", "студент", "name", "bajardi")),
    ("rahbar", "Ilmiy rahbar (daraja, F.I.Sh.)",
     ("rahbar", "ilmiy", "руководитель", "научный", "supervisor", "tekshirdi", "o'qituvchi")),
    ("shahar", "Shahar", ("shahar", "город", "city")),
]
MAX = 140

PROMPT = (
    "🎓 <b>Titul varaq uchun ma'lumotlar</b>\n"
    "Har birini <b>yangi qatorda</b> yozing (keraksizini «-» qiling):\n"
    + "\n".join(f"{i}. {label}" for i, (_, label, _) in enumerate(FIELDS, 1))
    + "\n\nNamuna:\n<code>Toshkent davlat iqtisodiyot universiteti\nRaqamli iqtisodiyot\nIqtisodiy informatika\n"
      "60411200 – Iqtisodiyot\nRaqamli iqtisodiyot asoslari\nRI-21\nKarimov Aziz Botirovich\n"
      "i.f.n., dots. Rahimova N.\nToshkent</code>\n\n"
      "Bir marta yozasiz — keyingi ishlarda o'zi qo'yiladi (⚙️ Sozlamalar → 🎓 Titul)."
)


def _clean(v: str) -> str:
    v = re.sub(r"[<>\x00-\x1f]", "", v).strip().strip("«»\"'").strip()
    return "" if v in ("-", "—", "–", ".") else v[:MAX]


def parse(text: str) -> dict:
    lines = [x.strip() for x in str(text or "").replace("\r", "").split("\n") if x.strip()]
    if len(lines) == 1 and ";" in lines[0]:
        lines = [x.strip() for x in lines[0].split(";")]
    out: dict[str, str] = {}
    free: list[str] = []
    for line in lines[:20]:
        line = re.sub(r"^\s*\d{1,2}[.)]\s*", "", line)      # «1. ...» raqami
        m = re.match(r"^([^:]{2,30}):\s*(.*)$", line)
        if m:
            label = m.group(1).strip().lower()
            key = next((k for k, _, syn in FIELDS if any(label.startswith(s) for s in syn)), None)
            if key:
                out[key] = _clean(m.group(2))
                continue
        free.append(line)
    # yorliqsiz qatorlar — hali to'ldirilmagan maydonlarga tartib bilan
    rest = [k for k, _, _ in FIELDS if k not in out]
    for k, v in zip(rest, free):
        out[k] = _clean(v)
    return {k: v for k, v in out.items() if v}


def merge(old: dict, text: str) -> dict:
    """Sozlamalardagi tahrir: hamma qator yorliqli bo'lsa («Shahar: Samarqand») — faqat shu
    maydonlar yangilanadi; yorliqsiz to'liq ro'yxat yuborilsa — hammasi almashadi."""
    new = parse(text)
    lines = [x for x in str(text or "").split("\n") if x.strip()]
    labelled = bool(lines) and all(re.match(r"^\s*(\d{1,2}[.)]\s*)?[^:]{2,30}:", x) for x in lines)
    return {**(old or {}), **new} if labelled else new


def dumps(info: dict) -> str:
    return json.dumps({k: v for k, v in (info or {}).items() if k in dict((f[0], 1) for f in FIELDS) and v},
                      ensure_ascii=False)


def loads(raw: str | None) -> dict:
    try:
        d = json.loads(raw or "{}")
        return {k: str(v)[:MAX] for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}
    except ValueError:
        return {}


def show(info: dict) -> str:
    if not info:
        return "— (kiritilmagan)"
    return "\n".join(f"• {label}: <b>{html.escape(info[k])}</b>" for k, label, _ in FIELDS if info.get(k))
