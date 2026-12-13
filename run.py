"""Buyurtma bot — ishga tushirgich (long-polling).

    cd buyurtma && python run.py

TELEGRAM_BOT_TOKEN `.env` dan o'qiladi. Sayt yo'q — faqat shu jarayon.
"""
from __future__ import annotations

import asyncio
import logging
import sys

# `bot` paketini topish uchun (buyurtma/ ildizi)
sys.path.insert(0, __file__.rsplit("/", 1)[0])

from bot import ai, config, db as dbm, canvas3d, designs, images, menusync, quiz  # noqa: E402
from bot.handler import handle_update        # noqa: E402
from bot.tg import Telegram                  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx INFO har so'rov URL'ini yozadi — unda bot tokeni va AI kaliti bor; logga tushmasin.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("buyurtma")


# ------------------------------------------------------------------ parallel dispatch
# Avval update'lar ketma-ket `await` qilinardi: bitta generatsiya (1–3 daqiqa) butun botni
# to'xtatib qo'yardi. Endi har update alohida task: TURLI chatlar parallel, BITTA chat
# ichida esa tartib saqlanadi (GEN/JOB holati, «mavzu yozing» oqimi buzilmasin).
MAX_CONCURRENT = 64                     # bir vaqtda faol ishlov beriladigan update'lar
_SEM = asyncio.Semaphore(MAX_CONCURRENT)
_CHAT_LOCKS: dict[str, asyncio.Lock] = {}
_CHAT_WAITERS: dict[str, int] = {}
_TASKS: set[asyncio.Task] = set()


def _chat_of(upd: dict) -> str:
    """Update'ning chat/user kaliti — shu kalit bo'yicha ketma-ketlik saqlanadi."""
    if "message" in upd:
        return str((upd["message"].get("chat") or {}).get("id", ""))
    if "callback_query" in upd:
        cq = upd["callback_query"]
        chat = ((cq.get("message") or {}).get("chat") or {}).get("id")
        return str(chat if chat is not None else (cq.get("from") or {}).get("id", ""))
    if "my_chat_member" in upd:
        return str((upd["my_chat_member"].get("chat") or {}).get("id", ""))
    if "poll_answer" in upd:
        return "u" + str((upd["poll_answer"].get("user") or {}).get("id", ""))
    return ""


async def _dispatch(tg: Telegram, upd: dict) -> None:
    key = _chat_of(upd) or f"upd{upd.get('update_id')}"
    lock = _CHAT_LOCKS.setdefault(key, asyncio.Lock())
    _CHAT_WAITERS[key] = _CHAT_WAITERS.get(key, 0) + 1
    try:
        async with lock:                 # bitta chat — qat'iy tartib
            async with _SEM:             # umumiy yuk chegarasi
                await handle_update(tg, upd)
    except Exception:  # noqa: BLE001 — bitta update xatosi pollingni to'xtatmasin
        log.exception("update %s ishlovida xato", upd.get("update_id"))
    finally:
        _CHAT_WAITERS[key] -= 1
        if _CHAT_WAITERS[key] <= 0:      # bo'sh lock'larni tozalash (xotira o'smasin)
            _CHAT_WAITERS.pop(key, None)
            _CHAT_LOCKS.pop(key, None)


def _spawn(tg: Telegram, upd: dict) -> None:
    t = asyncio.create_task(_dispatch(tg, upd))
    _TASKS.add(t)                        # GC task'ni yo'qotmasin
    t.add_done_callback(_TASKS.discard)


async def run_polling(stop: asyncio.Event | None = None) -> None:
    if not config.TELEGRAM_BOT_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN bo'sh — .env ga qo'ying. Bot ishga tushmadi.")
        return
    await dbm.init_db()
    async with dbm.Session() as db:          # admin paneldagi AI sozlamalarini keshga yuklash
        await ai.refresh_from_db(db)
    images.set_stock_keys(config.UNSPLASH_ACCESS_KEY, config.PEXELS_API_KEY)  # ixtiyoriy stock foto
    canvas3d.warm_all_async(designs.keys())    # 3D karusel animatsiyalari fon thread'da (bir marta)
    async with Telegram() as tg:
        me = await tg.get_me()
        if not me.get("ok"):
            log.error("getMe xato: %s — token noto'g'ri bo'lishi mumkin.", me.get("description"))
            return
        uname = me["result"].get("username")
        log.info("Bot @%s ishga tushdi (polling). Egalar: %s", uname, ", ".join(config.ADMIN_CHAT_IDS) or "yo'q")
        offset = 0
        await tg.call("deleteWebhook", drop_pending_updates=False)
        sched_stop = stop or asyncio.Event()
        sched = asyncio.create_task(quiz.scheduler(tg, sched_stop))   # guruh test deadline'lari
        # yangi menyu faol foydalanuvchilarga ovozsiz va sekin (≈15/s) — /start bosish shart emas
        rollout = asyncio.create_task(menusync.rollout(tg))
        try:
            while not (stop and stop.is_set()):
                r = await tg.call("getUpdates", offset=offset, timeout=25,
                                  allowed_updates=["message", "callback_query", "poll_answer", "my_chat_member"])
                if not r.get("ok"):
                    await asyncio.sleep(3)
                    continue
                for upd in r.get("result", []):
                    offset = upd["update_id"] + 1
                    _spawn(tg, upd)
        finally:
            sched_stop.set()
            sched.cancel()
            rollout.cancel()
            if _TASKS:                   # to'xtashda boshlangan ishlar tugashini qisqa kutamiz
                await asyncio.wait(list(_TASKS), timeout=30)
    log.info("Bot to'xtadi.")


if __name__ == "__main__":
    try:
        asyncio.run(run_polling())
    except KeyboardInterrupt:
        pass
