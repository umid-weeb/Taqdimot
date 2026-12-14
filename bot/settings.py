"""Admin paneldan boshqariladigan sozlamalar — yagona, turlangan ro'yxat.

Har bir sozlama `Spec` bilan e'lon qilinadi (kalit, nom, tur, standart, chegaralar, guruh). Admin
panel shu ro'yxatdan avtomatik quriladi, shuning uchun yangi sozlama qo'shish = bitta qator.
Qiymatlar `settings` jadvalida `cfg:<kalit>` ko'rinishida saqlanadi (migratsiya shart emas).

10k foydalanuvchi: har so'rovda DB'ga bormaslik uchun 15 s o'qish-keshi (pricing bilan bir xil).
Yozilganda kesh darhol bo'shatiladi.
"""
from __future__ import annotations

import html
import time
from dataclasses import dataclass

from . import db as dbm


@dataclass(frozen=True)
class Spec:
    key: str
    label: str
    kind: str            # int | bool | str
    default: object
    lo: int = 0
    hi: int = 0
    group: str = ""
    hint: str = ""


# Guruhlar: admin panelda bo'lim nomlari (tartib shu).
GROUPS: list[tuple[str, str]] = [
    ("ref", "🎁 Referal"),
    ("limits", "📏 Son chegaralari"),
    ("quiz", "🧠 Quiz"),
    ("svc", "🧩 Xizmatlar (yoqish/o'chirish)"),
    ("ev", "🔔 Admin xabarnomalari"),
    ("pay", "💳 To'lov (chek) limitlari"),
    ("misc", "⚙️ Boshqa"),
]

# Son so'raladigan xizmatlar: xizmat kaliti -> (birlik, standart, min, max).
COUNTED: dict[str, tuple[str, int, int, int]] = {
    "slides:taqdimot": ("slayd", 10, 5, 20),
    "slides:pro": ("slayd", 10, 5, 20),
    "slides:3d": ("slayd", 10, 5, 20),
    "tool:quiz": ("savol", 10, 5, 30),
    "tool:krosvord": ("so'z", 10, 6, 16),
    "tool:infografika": ("fakt", 5, 3, 6),
    "tool:insho": ("so'z", 400, 250, 1000),
    "doc:referat": ("bet", 12, 8, 20),
    "doc:mustaqil_ish": ("bet", 10, 6, 20),
    "doc:kurs_ishi": ("bet", 30, 25, 45),
    "doc:diplom": ("bet", 60, 50, 80),
    "doc:maqola": ("bet", 8, 5, 10),
    "doc:tezis": ("bet", 2, 1, 3),
}

# Admin xabarnomasi bo'ladigan hodisalar.
EVENTS: list[tuple[str, str]] = [
    ("quiz_start", "Quiz boshlandi (guruh/shaxsiy)"),
    ("gen_done", "Ish yaratildi (taqdimot, hujjat, test...) — fayli bilan"),
    ("rating", "Foydalanuvchi ishni baholadi (⭐ va izoh)"),
    ("signup", "Yangi foydalanuvchi ro'yxatdan o'tdi"),
    ("referral", "Referal orqali qo'shildi"),
    ("topup", "Balans to'ldirildi"),
    ("payment", "Chek orqali to'lov: yangi ariza / tasdiq / rad"),
    ("refund", "Pul qaytarildi (xato tufayli)"),
    ("group", "Bot guruhga qo'shildi/chiqarildi"),
    ("error", "Texnik xato"),
]

# Yoqib/o'chiriladigan xizmatlar (menyu kaliti -> nom). Narxlar ro'yxatidan farqli: quiz yechish ham bor.
SERVICES: list[tuple[str, str]] = [
    ("slides:taqdimot", "🖥️ Taqdimot"), ("slides:pro", "💼 Professional slayd"), ("slides:3d", "🧊 3D taqdimot"),
    ("tool:quiz", "🧠 Quiz / Test"), ("tool:krosvord", "🧩 Krosvord"), ("tool:infografika", "📊 Infografika"),
    ("tool:insho", "🖊️ Insho"), ("doc:mustaqil_ish", "📑 Mustaqil ish"), ("doc:referat", "🗒️ Referat"),
    ("doc:kurs_ishi", "📘 Kurs ishi"), ("doc:diplom", "🎓 Diplom ishi"), ("doc:maqola", "📰 Maqola"),
    ("doc:tezis", "📌 Tezis"),
]


def _build() -> list[Spec]:
    from . import config
    out = [
        Spec("ref:enabled", "Referal tizimi", "bool", True, group="ref"),
        Spec("ref:bonus", "Taklif qilganga bonus (so'm)", "int", config.REFERRAL_BONUS, 0, 1_000_000, "ref"),
        Spec("ref:welcome", "Yangi do'stga bonus (so'm)", "int", config.REFERRAL_WELCOME, 0, 1_000_000, "ref"),
        Spec("quiz:time", "Guruhda har savolga vaqt (s)", "int", 30, 10, 300, "quiz"),
        Spec("quiz:max_q", "Bitta testda eng ko'p savol", "int", 50, 5, 100, "quiz"),
        Spec("ev:log_chat", "Xabarnomalar uchun chat/kanal ID (bo'sh = adminlarga)", "str", "", group="ev",
             hint="Masalan -1001234567890. Bot u yerda admin bo'lishi kerak. «-» = tozalash."),
        Spec("pay:min", "Eng kam to'lov summasi (so'm)", "int", 5_000, 1_000, 10_000_000, "pay"),
        Spec("pay:max", "Eng ko'p to'lov summasi (so'm)", "int", 2_000_000, 1_000, 50_000_000, "pay"),
        Spec("pay:daily", "Bir foydalanuvchi kuniga nechta ariza", "int", 3, 1, 50, "pay"),
        Spec("pay:starter", "Boshlang'ich balans — yangi foydalanuvchiga (so'm)", "int", 0, 0, 1_000_000, "pay",
             hint="Ro'yxatdan o'tganda (telefon yuborganda) bir marta beriladi. 0 = berilmaydi."),
        Spec("misc:menu_push", "Yangilanishdan keyin menyuni faol foydalanuvchilarga yuborish", "bool", True,
             group="misc", hint="Ovozsiz xabar, sekin tarqatiladi. Qolganlar keyingi bosishda oladi."),
        Spec("misc:menu_push_days", "Menyu yuboriladigan faollik oynasi (kun)", "int", 30, 1, 365, "misc"),
        Spec("misc:menu_push_rate", "Menyu yuborish tezligi (xabar/soniya)", "int", 15, 1, 25, "misc"),
        Spec("misc:docx_kb", "Yuklanadigan .docx hajmi (KB)", "int", 2048, 100, 10_000, "misc"),
        Spec("misc:topup_contact", "To'ldirish uchun murojaat (@username)", "str", config.TOPUP_CONTACT, group="misc",
             hint="Masalan @admin. «-» = tozalash."),
    ]
    for key, (unit, d, lo, hi) in COUNTED.items():
        name = dict(SERVICES).get(key, key)
        out.append(Spec(f"min:{key}", f"{name}: eng kam {unit}", "int", lo, 1, 1000, "limits"))
        out.append(Spec(f"max:{key}", f"{name}: eng ko'p {unit}", "int", hi, 1, 1000, "limits"))
    for key, name in SERVICES:
        out.append(Spec(f"svc:{key}", name, "bool", True, group="svc"))
    for key, name in EVENTS:
        out.append(Spec(f"ev:{key}", name, "bool", True, group="ev"))
    return out


SPECS: list[Spec] = _build()
BY_KEY: dict[str, Spec] = {s.key: s for s in SPECS}

_cache: dict[str, object] = {}
_cache_at = 0.0
_TTL = 15.0


def invalidate() -> None:
    global _cache_at
    _cache.clear()
    _cache_at = 0.0


def parse(spec: Spec, raw) -> object:
    """Matnni sozlama turiga o'giradi. Yaroqsiz bo'lsa ValueError (xabari foydalanuvchiga ko'rsatiladi)."""
    s = str(raw if raw is not None else "").strip()
    if spec.kind == "bool":
        if s.lower() in ("1", "on", "true", "ha", "yes"):
            return True
        if s.lower() in ("0", "off", "false", "yo'q", "no"):
            return False
        raise ValueError("on yoki off bo'lishi kerak")
    if spec.kind == "int":
        t = s.replace(" ", "").replace(" ", "").replace("_", "")
        if not t.lstrip("-").isdigit():
            raise ValueError("butun son bo'lishi kerak")
        v = int(t)
        if v < spec.lo or v > spec.hi:
            raise ValueError(f"{spec.lo} dan {spec.hi} gacha bo'lishi kerak")
        return v
    return "" if s == "-" else s[:200]


def _dump(spec: Spec, value) -> str:
    if spec.kind == "bool":
        return "on" if value else "off"
    return str(value)


async def get_all(db) -> dict[str, object]:
    global _cache_at
    now = time.monotonic()
    if _cache and now - _cache_at < _TTL:
        return dict(_cache)
    out: dict[str, object] = {}
    rows = (await db.scalars(dbm.select(dbm.Setting).where(dbm.Setting.key.like("cfg:%")))).all()
    stored = {r.key[4:]: r.value for r in rows}
    for spec in SPECS:
        if spec.key in stored:
            try:
                out[spec.key] = parse(spec, stored[spec.key]) if spec.kind != "str" else stored[spec.key]
                continue
            except ValueError:
                pass
        out[spec.key] = spec.default
    _cache.clear()
    _cache.update(out)
    _cache_at = now
    return dict(out)


async def get(db, key: str):
    return (await get_all(db)).get(key, BY_KEY[key].default if key in BY_KEY else None)


async def set_value(db, key: str, raw) -> object:
    """Qiymatni tekshirib saqlaydi va qaytaradi. Noma'lum kalit / yaroqsiz qiymat -> ValueError."""
    spec = BY_KEY.get(key)
    if spec is None:
        raise ValueError("noma'lum sozlama")
    value = raw if (spec.kind == "bool" and isinstance(raw, bool)) else parse(spec, raw)
    if key.startswith("min:") or key.startswith("max:"):
        svc = key[4:]
        cur = await get_all(db)
        lo = value if key.startswith("min:") else cur[f"min:{svc}"]
        hi = value if key.startswith("max:") else cur[f"max:{svc}"]
        if lo > hi:
            raise ValueError(f"eng kam ({lo}) eng ko'pdan ({hi}) katta bo'lmasin")
    if key in ("pay:min", "pay:max"):
        cur = await get_all(db)
        lo = value if key == "pay:min" else cur["pay:min"]
        hi = value if key == "pay:max" else cur["pay:max"]
        if lo > hi:
            raise ValueError(f"eng kam summa ({lo}) eng ko'pdan ({hi}) katta bo'lmasin")
    await dbm.set_setting(db, f"cfg:{key}", _dump(spec, value))
    await db.commit()
    invalidate()
    return value


async def toggle(db, key: str) -> bool:
    return bool(await set_value(db, key, not bool(await get(db, key))))


async def count_range(db, service: str) -> tuple[int, int, int, str]:
    """(min, max, standart, birlik) — son so'raladigan xizmat uchun."""
    unit, d, _lo, _hi = COUNTED[service]
    cur = await get_all(db)
    lo, hi = int(cur[f"min:{service}"]), int(cur[f"max:{service}"])
    return lo, hi, max(lo, min(hi, d)), unit


async def service_on(db, service: str) -> bool:
    key = f"svc:{service}"
    return bool(await get(db, key)) if key in BY_KEY else True


def show(spec: Spec, value) -> str:
    if spec.kind == "bool":
        return "🟢 yoqilgan" if value else "🔴 o'chiq"
    if spec.kind == "str":
        return f"<code>{html.escape(str(value), quote=False)}</code>" if value else "—"
    return f"{value:,}".replace(",", " ")
