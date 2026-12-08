"""OsonSlayd hamkorlik ulanishi — har bir ro'yxatdan o'tgan userni OsonSlayd bazasiga yuboradi.

Fire-and-forget: ro'yxatdan o'tishni HECH QACHON bloklamaydi yoki buzmaydi. Sozlanmagan
(URL yoki token yo'q) bo'lsa — to'liq no-op, bot mustaqil ishlayveradi.

OsonSlayd ingest endpoint (rejalashtirilgan):
  POST {PARTNER_INGEST_URL}   (masalan https://api.osonslayd.uz/api/v1/partner/ingest/user)
  header: X-Partner-Token: <PARTNER_INGEST_TOKEN>
  body:   {source, telegram_id, name, username, phone, registered_at}
OsonSlayd tomoni userni telegram_id bo'yicha upsert qiladi (yo'q bo'lsa yaratadi).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import httpx

from . import config

log = logging.getLogger("buyurtma.partner")


def enabled() -> bool:
    return bool(config.PARTNER_INGEST_URL and config.PARTNER_INGEST_TOKEN)


async def _post(payload: dict) -> None:
    try:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.post(config.PARTNER_INGEST_URL, json=payload,
                             headers={"X-Partner-Token": config.PARTNER_INGEST_TOKEN,
                                      "User-Agent": "BuyurtmaBot/1.0"})
            if r.status_code >= 300:
                log.info("partner ingest %s: %s", r.status_code, (r.text or "")[:200])
    except Exception as exc:  # noqa: BLE001 — mirror ixtiyoriy, hech qachon ro'yxatni buzmaydi
        log.info("partner ingest failed: %s", exc)


def mirror_user(*, telegram_id, name: str = "", username: str = "", phone: str = "") -> None:
    """Ro'yxatdan o'tgan userni OsonSlayd bazasiga yuboradi (fon vazifa, bloklanmaydi)."""
    if not enabled():
        return
    payload = {
        "source": config.PARTNER_SOURCE,
        "telegram_id": str(telegram_id),
        "name": (name or "").strip()[:200],
        "username": (username or "").lstrip("@").strip()[:64],
        "phone": (phone or "").strip()[:32],
        "registered_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        asyncio.get_running_loop().create_task(_post(payload))
    except RuntimeError:  # ishlaydigan loop yo'q — e'tiborsiz (hech qachon bo'lmaydi)
        log.debug("no running loop for partner mirror")
