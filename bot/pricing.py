"""Xizmat narxlari (so'm; 1 kredit = 1 so'm) — admin panelda o'zgartiriladi, DB (Setting) da saqlanadi.

Standart narxlar `DEFAULTS` da (egasi qarori, 2026-12-09). Admin istalgan xizmatga boshqa narx
yoki 0 (tekin) qo'yadi — u `Setting` jadvalida `price:<xizmat_kaliti>` kalitida saqlanadi va
standartdan ustun turadi (migratsiya shart emas).

10k foydalanuvchi uchun qisqa (15s) o'qish-keshi (read-through); balansdan yechish
ATOMIK — `UPDATE users SET balance=balance-p WHERE chat_id=? AND balance>=p` —
shuning uchun bir vaqtda ikki so'rov kelsa ham balans manfiyga tushmaydi (no TOCTOU).
"""
from __future__ import annotations

import time

from sqlalchemy import update

from . import db as dbm

# Narx qo'yiladigan xizmatlar — admin panelida shu tartibda ko'rinadi.
# Quiz: faqat «📝 Test yaratish» (AI test tuzadi) pullik; tayyor testni yechish va guruh testi bepul.
SERVICES: list[tuple[str, str]] = [
    ("slides:taqdimot", "🖥️ Taqdimot (Slayd)"),
    ("slides:pro", "💼 Professional slayd"),
    ("slides:3d", "🧊 3D taqdimot"),
    ("tool:quiz", "🧠 Test yaratish (Quiz)"),
    ("tool:krosvord", "🧩 Krosvord"),
    ("tool:infografika", "📊 Infografika"),
    ("tool:insho", "🖊️ Insho / Essey"),
    ("doc:mustaqil_ish", "📑 Mustaqil ish"),
    ("doc:referat", "🗒️ Referat"),
    ("doc:kurs_ishi", "📘 Kurs ishi"),
    ("doc:diplom", "🎓 Diplom ishi"),
    ("doc:maqola", "📰 Maqola"),
    ("doc:tezis", "📌 Tezis"),
]
SERVICE_KEYS: set[str] = {k for k, _ in SERVICES}
LABELS: dict[str, str] = {k: lbl for k, lbl in SERVICES}
DEFAULT_PRICE = 0
CURRENCY = "so'm"
# Egasi belgilagan narxlar (so'm). AI xarajati (Gemini Flash, ~10–60 ming token) bitta ish uchun
# taxminan 100–1 500 so'm — narxlar uni bir necha barobar qoplaydi (tahlil: commit xabarida).
DEFAULTS: dict[str, int] = {
    "slides:taqdimot": 3000, "slides:pro": 5000, "slides:3d": 7000,
    "tool:quiz": 1000, "tool:krosvord": 1000, "tool:infografika": 2000, "tool:insho": 8000,
    "doc:mustaqil_ish": 8000, "doc:referat": 7000, "doc:kurs_ishi": 9000,
    "doc:diplom": 10000, "doc:maqola": 10000, "doc:tezis": 4000,
}


def fmt(amount: int) -> str:
    """3000 → «3 000 so'm» (o'qilishi oson, tor bo'shliq bilan)."""
    return f"{int(amount):,}".replace(",", "\u202f") + f" {CURRENCY}"


_cache: dict[str, int] = {}
_cache_at: float = 0.0
_TTL = 15.0


def _pk(key: str) -> str:
    return f"price:{key}"


def _as_int(raw) -> int:
    try:
        return max(0, int(str(raw).strip()))
    except (ValueError, TypeError):
        return DEFAULT_PRICE


def label_of(key: str) -> str:
    return LABELS.get(key, key)


def invalidate() -> None:
    """Keshni bo'shatadi (narx o'zgarganda chaqiriladi)."""
    global _cache_at
    _cache.clear()
    _cache_at = 0.0


async def get_all(db) -> dict[str, int]:
    """Barcha xizmat narxlari (read-through kesh, 15s)."""
    global _cache_at
    now = time.monotonic()
    if _cache and now - _cache_at < _TTL:
        return dict(_cache)
    out: dict[str, int] = {}
    for k, _ in SERVICES:
        raw = await dbm.get_setting(db, _pk(k), "")
        out[k] = _as_int(raw) if str(raw).strip() != "" else DEFAULTS.get(k, DEFAULT_PRICE)
    _cache.clear()
    _cache.update(out)
    _cache_at = now
    return dict(out)


async def get_price(db, key: str) -> int:
    return (await get_all(db)).get(key, DEFAULT_PRICE)


async def set_price(db, key: str, value) -> int:
    """Narxni o'rnatadi (0 = tekin). Qaytaradi: saqlangan qiymat."""
    val = max(0, int(value))
    await dbm.set_setting(db, _pk(key), str(val))
    await db.commit()
    invalidate()
    return val


async def _balance(db, chat_id: str) -> int:
    u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == str(chat_id)))).first()
    return (u.balance or 0) if u else 0


async def charge(db, chat_id: str, key: str) -> tuple[bool, int, int]:
    """Narx > 0 bo'lsa balansdan ATOMIK yechadi.

    Qaytaradi: (ok, price, balance). ok=False => mablag' yetmadi (hech narsa
    yechilmadi). Narx = 0 => (True, 0, joriy_balans) — hech narsa yechmaydi."""
    price = await get_price(db, key)
    if price <= 0:
        return True, 0, await _balance(db, chat_id)
    res = await db.execute(
        update(dbm.User)
        .where(dbm.User.chat_id == str(chat_id), dbm.User.balance >= price)
        .values(balance=dbm.User.balance - price))
    ok = res.rowcount == 1
    if ok:
        dbm.ledger(db, chat_id, "charge", -price, key)
    await db.commit()
    return ok, price, await _balance(db, chat_id)


async def refund(db, chat_id: str, amount: int, key: str = "") -> None:
    """Yechilgan summani qaytaradi (generatsiya muvaffaqiyatsiz bo'lsa)."""
    if not amount or amount <= 0:
        return
    await db.execute(
        update(dbm.User).where(dbm.User.chat_id == str(chat_id))
        .values(balance=dbm.User.balance + int(amount)))
    dbm.ledger(db, chat_id, "refund", int(amount), key)
    await db.commit()


async def topup(db, chat_id: str, amount: int, by: str = "") -> tuple[bool, int]:
    """Admin balansni o'zgartiradi (+ to'ldirish, − tuzatish). ATOMIK; balans manfiyga tushmaydi.

    Qaytaradi: (ok, yangi_balans). ok=False => foydalanuvchi yo'q yoki balans yetmaydi."""
    amount = int(amount)
    res = await db.execute(
        update(dbm.User)
        .where(dbm.User.chat_id == str(chat_id), dbm.User.balance + amount >= 0)
        .values(balance=dbm.User.balance + amount))
    ok = res.rowcount == 1
    if ok:
        dbm.ledger(db, chat_id, "topup", amount, note=f"admin {by}" if by else "")
    await db.commit()
    return ok, await _balance(db, chat_id)


async def credit(db, chat_id: str, amount: int, kind: str, note: str = "") -> None:
    """Bonus qo'shadi (referal) — ATOMIK UPDATE, jurnal bilan. Commit chaqiruvchida."""
    if amount <= 0:
        return
    await db.execute(update(dbm.User).where(dbm.User.chat_id == str(chat_id))
                     .values(balance=dbm.User.balance + int(amount)))
    dbm.ledger(db, chat_id, kind, int(amount), note=note)
