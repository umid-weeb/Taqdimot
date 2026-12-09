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

from bot import ai, config, db as dbm, designs, images, mesh3d, quiz  # noqa: E402
from bot.handler import handle_update        # noqa: E402
from bot.tg import Telegram                  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("buyurtma")


async def run_polling(stop: asyncio.Event | None = None) -> None:
    if not config.TELEGRAM_BOT_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN bo'sh — .env ga qo'ying. Bot ishga tushmadi.")
        return
    await dbm.init_db()
    async with dbm.Session() as db:          # admin paneldagi AI sozlamalarini keshga yuklash
        await ai.refresh_from_db(db)
    images.set_stock_keys(config.UNSPLASH_ACCESS_KEY, config.PEXELS_API_KEY)  # ixtiyoriy stock foto
    mesh3d.warm_all_async(designs.keys())    # 3D karusel animatsiyalari fon thread'da (bir marta)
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
        try:
            while not (stop and stop.is_set()):
                r = await tg.call("getUpdates", offset=offset, timeout=25,
                                  allowed_updates=["message", "callback_query", "poll_answer"])
                if not r.get("ok"):
                    await asyncio.sleep(3)
                    continue
                for upd in r.get("result", []):
                    offset = upd["update_id"] + 1
                    await handle_update(tg, upd)
        finally:
            sched_stop.set()
            sched.cancel()
    log.info("Bot to'xtadi.")


if __name__ == "__main__":
    try:
        asyncio.run(run_polling())
    except KeyboardInterrupt:
        pass
