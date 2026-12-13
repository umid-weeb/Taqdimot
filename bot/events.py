"""Admin xabarnomalari — yagona joy.

`fire(tg, event, text)` — fon vazifa: foydalanuvchi oqimini HECH QACHON kutdirmaydi va buzmaydi.
Har hodisa admin panelda alohida yoqiladi/o'chiriladi (`ev:<hodisa>`). `ev:log_chat` berilgan bo'lsa
hamma xabar o'sha chat/kanalga ketadi (adminlarning shaxsiy chati to'lib ketmasin); aks holda .env va
paneldagi barcha adminlarga.
"""
from __future__ import annotations

import asyncio
import html
import re
import logging

from . import config, db as dbm, settings

log = logging.getLogger("buyurtma.events")

_TASKS: set[asyncio.Task] = set()


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


_TAG = re.compile(r"<[^>]*>")


def clip(text: str, limit: int) -> str:
    """HTML matnni Telegram chegarasiga xavfsiz qisqartiradi. Oddiy `[:n]` teg yoki `&amp;` ni
    yarmidan kesib, xabarni rad ettirardi (fayl yetkazilmay qolardi). Sig'sa — o'zgarmaydi;
    sig'masa — teglar olib tashlanib, oddiy matn qisqartiriladi va qayta escape qilinadi."""
    if len(text) <= limit:
        return text
    plain = html.unescape(_TAG.sub("", text))
    out = esc(plain)
    while len(out) > limit:
        plain = plain[:max(0, len(plain) - max(1, len(out) - limit))]
        out = esc(plain.rstrip() + "…")
    return out


def who(frm: dict | None, fallback_id: str = "") -> str:
    """Foydalanuvchi: «Ism (@username) · id» ko'rinishida, HTML xavfsiz."""
    frm = frm or {}
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x).strip() or "—"
    uname = f" (@{frm['username']})" if frm.get("username") else ""
    uid = frm.get("id") or fallback_id
    return f"{esc(name)}{esc(uname)} · <code>{esc(uid)}</code>"


async def who_by_id(chat_id: str) -> str:
    try:
        async with dbm.Session() as db:
            u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == str(chat_id)))).first()
    except Exception:  # noqa: BLE001
        u = None
    if u is None:
        return f"<code>{esc(chat_id)}</code>"
    uname = f" (@{u.username})" if u.username else ""
    return f"{esc(u.name or '—')}{esc(uname)} · <code>{esc(chat_id)}</code>"


async def targets(db) -> list[str]:
    log_chat = str(await settings.get(db, "ev:log_chat") or "").strip()
    if log_chat:
        return [log_chat]
    return sorted(set(config.ADMIN_CHAT_IDS) | set(await dbm.get_admins(db)))


async def _send_one(tg, cid: str, text: str, file: tuple[str, str] | None) -> dict:
    if file and file[0]:
        method, field = ("sendPhoto", "photo") if file[1] == "photo" else ("sendDocument", "document")
        r = await tg.call(method, chat_id=cid, **{field: file[0]}, caption=clip(text, 1024), parse_mode="HTML")
        if (r or {}).get("ok"):
            return r
        log.warning("xabarnoma fayli yuborilmadi (%s): %s", cid, (r or {}).get("description"))
    return await tg.send_message(cid, text)


async def send(tg, event: str, text: str, file: tuple[str, str] | None = None) -> int:
    """Hodisani darhol yuboradi (await qilinadi). Qaytaradi: nechta chatga yetdi."""
    try:
        async with dbm.Session() as db:
            key = f"ev:{event}"
            if key in settings.BY_KEY and not await settings.get(db, key):
                return 0
            chats = await targets(db)
    except Exception:  # noqa: BLE001 — DB band bo'lsa ham .env adminlari xabar oladi
        log.exception("xabarnoma sozlamasi o'qilmadi")
        chats = sorted(config.ADMIN_CHAT_IDS)
    n = 0
    for cid in chats:
        try:
            r = await _send_one(tg, cid, text, file)
            n += 1 if (r or {}).get("ok") else 0
        except Exception:  # noqa: BLE001
            log.warning("xabarnoma yuborilmadi: %s", cid)
    return n


def fire(tg, event: str, text: str, file: tuple[str, str] | None = None) -> None:
    """Fon vazifa sifatida yuboradi (kutmaydi). `file` = (file_id, "document"|"photo") — xabar shu fayl
    bilan (izoh sifatida) ketadi, admin ishni o'zi ochib sifatini ko'radi."""
    try:
        t = asyncio.get_running_loop().create_task(send(tg, event, text, file))
    except RuntimeError:
        return
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


async def drain() -> None:
    """Testlar va to'xtash uchun: boshlangan xabarnomalar tugashini kutadi."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)
