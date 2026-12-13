"""Pastki menyu (reply-keyboard) har yangilanishdan keyin foydalanuvchilarda o'zi yangilanadi.

Muammo: reply-keyboard foydalanuvchining Telegram ilovasida saqlanadi va faqat bot yangi klaviatura
yuborganda o'zgaradi — avval bu faqat /start da bo'lardi, shuning uchun har deploydan keyin mijozlarga
«/start bosing» deyish kerak edi.

Yechim (egasi tasdiqlagan «2-yo'l», 2026-12-14):
  1. Versiya — klaviaturaning o'zidan hash (`version_of`): tugma qo'shilsa/o'zgarsa versiya o'zi o'zgaradi,
     qo'lda raqam oshirish shart emas. Foydalanuvchida oxirgi yuborilgan versiya `users.menu_ver` da.
  2. Ko'rinmas yangilash (`KbTG`): eskirgan foydalanuvchi biror narsa bossa, yangi menyu botning shu
     update'dagi birinchi ODDIY javobiga (reply_markup'siz xabar) ilinadi — qo'shimcha xabar yo'q.
  3. Sekin tarqatish (`rollout`): bot ishga tushgach, faqat faol (so'nggi N kun) va eskirgan
     foydalanuvchilarga OVOZSIZ (disable_notification) xabar bilan, ≈15 ta/soniya (Telegram 30/s
     chegarasidan ancha past — OTP/to'lov/generatsiya javoblari kechikmaydi). Holat bazada — qayta ishga
     tushsa yangilanganlarni o'tkazib, qolganidan davom etadi.
Admin panel ichidagi admin (`panel` klaviaturasi) bosh menyu bilan almashtirilmaydi.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from . import admin, config, db as dbm, menu, settings

log = logging.getLogger("buyurtma.menusync")

FRESH: set[str] = set()      # shu jarayonda joriy versiyada ekani tasdiqlangan chat_id'lar (DB so'rovisiz)
PUSH_TEXT = "🏠 Bosh menyu"
_GONE = ("blocked", "deactivated", "chat not found", "kicked", "user is deactivated")
_sleep = asyncio.sleep       # testlar almashtiradi


def _keyboards() -> dict[str, dict]:
    return {"main": menu.main_keyboard(False), "main_a": menu.main_keyboard(True), "panel": admin.panel_keyboard()}


def _hash(kb: dict) -> str:
    return hashlib.sha1(json.dumps(kb, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]


def current(kind: str) -> str:
    return f"{kind}:{_hash(_keyboards()[kind])}"


def keyboard(kind: str) -> dict:
    return _keyboards()[kind]


def version_of(markup: dict | None) -> str:
    """Yuborilayotgan reply_markup qaysi menyu: «kind:hash», klaviatura olib tashlansa «none», boshqa — ""."""
    if not markup:
        return ""
    if markup.get("remove_keyboard"):
        return "none"
    if not markup.get("keyboard"):
        return ""
    for kind, kb in _keyboards().items():
        if kb == markup:
            return f"{kind}:{_hash(kb)}"
    return ""                # boshqa reply-keyboard (masalan telefon so'rash) — menyu emas


def kind_of(stored: str, is_admin: bool) -> str:
    """Qaysi menyu bo'lishi kerak: admin panel ichida bo'lsa — panel, aks holda bosh menyu (admin varianti)."""
    if (stored or "").startswith("panel:") and is_admin:
        return "panel"
    return "main_a" if is_admin else "main"


def expected(stored: str, is_admin: bool) -> str:
    """Foydalanuvchida bo'lishi kerak bo'lgan versiya ("" = tegilmaydi: klaviatura ataylab olingan)."""
    if stored == "none":
        return ""
    return current(kind_of(stored, is_admin))


class KbTG:
    """Telegram mijozi ustidagi yupqa qobiq (bitta update uchun): eskirgan foydalanuvchiga yangi menyu
    birinchi oddiy javobga ilinadi; shu chatga yuborilgan har qanday menyu versiyasi eslab qolinadi."""

    def __init__(self, tg, chat_id: str, kind: str | None):
        self._tg = tg
        self.chat_id = str(chat_id)
        self.kind = kind             # None — ilinmaydi (faqat kuzatiladi)
        self.sent_ver = ""

    def __getattr__(self, name):
        return getattr(self._tg, name)

    async def send_message(self, chat_id, text, *, reply_markup=None, **kw):
        if str(chat_id) == self.chat_id:
            if reply_markup is None and self.kind and not self.sent_ver:
                reply_markup = keyboard(self.kind)
            v = version_of(reply_markup)
            res = await self._tg.send_message(chat_id, text, reply_markup=reply_markup, **kw)
            if v and res.get("ok"):
                self.sent_ver = v
            return res
        return await self._tg.send_message(chat_id, text, reply_markup=reply_markup, **kw)


async def wrap(tg, db, chat_id: str, chat_type: str | None) -> KbTG | None:
    """Shaxsiy chat uchun qobiq (guruh — None). Ro'yxatdan o'tmagan / bloklangan foydalanuvchiga
    menyu ilinmaydi; yangi bo'lsa ham yuborilgan menyu versiyasi kuzatiladi."""
    if chat_type != "private" or not chat_id:
        return None
    cid = str(chat_id)
    if cid in FRESH:
        return KbTG(tg, cid, None)
    u = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == cid))).first()
    if u is None or not u.phone or u.is_blocked:
        return KbTG(tg, cid, None)
    is_adm = await admin.is_admin(db, cid)
    want = expected(u.menu_ver or "", is_adm)
    if not want or (u.menu_ver or "") == want:
        FRESH.add(cid)
        return KbTG(tg, cid, None)
    return KbTG(tg, cid, kind_of(u.menu_ver or "", is_adm))


async def record(db, proxy: KbTG | None) -> None:
    """Update oxirida: yuborilgan menyu versiyasini saqlaydi."""
    if proxy is None:
        return
    proxy.kind = None             # update tugadi: fon vazifalari keyinroq menyu ilmasin (versiya saqlanmaydi)
    if not proxy.sent_ver:
        return
    await db.execute(update(dbm.User).where(dbm.User.chat_id == proxy.chat_id).values(menu_ver=proxy.sent_ver))
    await db.commit()
    if proxy.sent_ver == "none" or proxy.sent_ver.startswith("panel:"):
        FRESH.discard(proxy.chat_id)          # holat o'zgaradi — keyingi safar qayta tekshiriladi
    else:
        FRESH.add(proxy.chat_id)


async def rollout(tg, *, delay: float = 30.0, batch: int = 200) -> dict:
    """Deploydan keyin: faol va eskirgan foydalanuvchilarga ovozsiz yangi menyu, sekin (settings tezligi)."""
    stats = {"sent": 0, "gone": 0, "failed": 0}
    if delay:
        await _sleep(delay)                   # ishga tushish yuklamasi tarqalsin
    async with dbm.Session() as db:
        if not await settings.get(db, "misc:menu_push"):
            return stats
        days = int(await settings.get(db, "misc:menu_push_days"))
        rate = max(1, int(await settings.get(db, "misc:menu_push_rate")))
        admins = set(config.ADMIN_CHAT_IDS) | set(await dbm.get_admins(db))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    last_id = 0
    while True:
        async with dbm.Session() as db:      # qisqa tranzaksiyalar: ulanish uzoq ushlanmaydi
            rows = (await db.execute(
                select(dbm.User.id, dbm.User.chat_id, dbm.User.menu_ver)
                .where(dbm.User.id > last_id, dbm.User.is_blocked.is_(False), dbm.User.is_stopped.is_(False),
                       dbm.User.phone != "", dbm.User.last_seen >= since)
                .order_by(dbm.User.id).limit(batch))).all()
        if not rows:
            break
        for uid, cid, stored in rows:
            last_id = uid
            stored = stored or ""
            is_adm = cid in admins
            kind = kind_of(stored, is_adm)
            want = expected(stored, is_adm)
            if not want or kind == "panel" or stored == want or cid in FRESH:
                continue
            await _sleep(1 / rate)
            try:                          # bitta xato (masalan «database is locked») butun tarqatishni to'xtatmasin
                res = await tg.send_message(cid, PUSH_TEXT, reply_markup=keyboard(kind), disable_notification=True)
                async with dbm.Session() as db:
                    if res.get("ok"):
                        await db.execute(update(dbm.User).where(dbm.User.id == uid).values(menu_ver=want))
                        stats["sent"] += 1
                        FRESH.add(cid)
                    elif any(g in str(res.get("description", "")).lower() for g in _GONE):
                        await db.execute(update(dbm.User).where(dbm.User.id == uid).values(is_stopped=True))
                        stats["gone"] += 1
                    else:
                        stats["failed"] += 1
                    await db.commit()
            except Exception:  # noqa: BLE001
                log.exception("menyu rollout: %s ga yuborishda xato", cid)
                stats["failed"] += 1
    log.info("menyu rollout: %s", stats)
    return stats
