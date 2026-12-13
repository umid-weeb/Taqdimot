"""Telegram Bot API — kichik, mustaqil mijoz (httpx). Flood-control (429) ni hurmat qiladi."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from bot import config

log = logging.getLogger("buyurtma.tg")
API = "https://api.telegram.org/bot{token}/{method}"


def _new_client() -> httpx.AsyncClient:
    # httpx standarti bo'sh ulanishni 5 s da yopadi: foydalanuvchi savolni 5 s dan ortiq o'ylasa,
    # keyingi sendPoll yangi TLS ulanish ochardi (o'lchov: ~115 ms o'rniga ~340 ms).
    # 60 s ushlab turamiz; server yopgan ulanishni httpcore qayta ishlatmaydi.
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=60)
    return httpx.AsyncClient(timeout=40, limits=limits)


class Telegram:
    def __init__(self, token: str | None = None) -> None:
        self.token = token or config.TELEGRAM_BOT_TOKEN
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "Telegram":
        self._client = _new_client()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._client is not None:
            await self._client.aclose()

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = _new_client()
        return self._client

    async def call(self, method: str, **params: Any) -> dict:
        """Bitta API chaqiruvi. 429 (flood) bo'lsa retry_after kutib qayta uradi.
        Natijani dict qaytaradi: {ok, result|description}. Hech qachon exception tashlamaydi."""
        url = API.format(token=self.token, method=method)
        for attempt in range(4):
            try:
                r = await self.client.post(url, json=params)
                data = r.json()
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("tg %s xato: %s", method, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if data.get("ok"):
                return data
            if r.status_code == 429:
                wait = float((data.get("parameters") or {}).get("retry_after", 1)) + 0.5
                log.info("tg flood: %.1fs kutilyapti", wait)
                await asyncio.sleep(wait)
                continue
            # 403 = foydalanuvchi botni bloklagan; yuqoriga xabar beramiz, qayta urmaymiz.
            return data
        return {"ok": False, "description": "tg: urinishlar tugadi"}

    async def send_message(self, chat_id: str | int, text: str, *, reply_markup: dict | None = None,
                           parse_mode: str = "HTML", disable_preview: bool = True,
                           disable_notification: bool = False) -> dict:
        p: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode,
                             "disable_web_page_preview": disable_preview}
        if disable_notification:
            p["disable_notification"] = True
        if reply_markup is not None:
            p["reply_markup"] = reply_markup
        return await self.call("sendMessage", **p)

    async def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> dict:
        return await self.call("answerCallbackQuery", callback_query_id=callback_id,
                               text=text, show_alert=alert)

    async def edit_message(self, chat_id: str | int, message_id: int, text: str,
                           reply_markup: dict | None = None, parse_mode: str = "HTML") -> dict:
        p: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text,
                             "parse_mode": parse_mode, "disable_web_page_preview": True}
        if reply_markup is not None:
            p["reply_markup"] = reply_markup
        return await self.call("editMessageText", **p)

    async def get_me(self) -> dict:
        return await self.call("getMe")

    async def delete_message(self, chat_id: str | int, message_id: int) -> dict:
        return await self.call("deleteMessage", chat_id=chat_id, message_id=message_id)

    async def send_photo(self, chat_id: str | int, photo: bytes, caption: str = "",
                         reply_markup: dict | None = None) -> dict:
        """Rasm yuborish (multipart)."""
        import json as _j
        url = API.format(token=self.token, method="sendPhoto")
        data = {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"}
        if reply_markup is not None:
            data["reply_markup"] = _j.dumps(reply_markup)
        try:
            resp = await self.client.post(url, data=data, files={"photo": ("preview.png", photo, "image/png")})
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("sendPhoto xato: %s", exc)
            return {"ok": False, "description": str(exc)}

    async def edit_message_media(self, chat_id: str | int, message_id: int, photo: bytes,
                                 caption: str = "", reply_markup: dict | None = None) -> dict:
        """Xabardagi rasmni almashtirish (karusel ◀️▶️)."""
        import json as _j
        url = API.format(token=self.token, method="editMessageMedia")
        media = {"type": "photo", "media": "attach://photo", "caption": caption, "parse_mode": "HTML"}
        data = {"chat_id": str(chat_id), "message_id": str(message_id), "media": _j.dumps(media)}
        if reply_markup is not None:
            data["reply_markup"] = _j.dumps(reply_markup)
        try:
            resp = await self.client.post(url, data=data, files={"photo": ("preview.png", photo, "image/png")})
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("editMessageMedia xato: %s", exc)
            return {"ok": False, "description": str(exc)}

    async def send_animation(self, chat_id: str | int, animation: bytes | str, caption: str = "",
                             reply_markup: dict | None = None, filename: str = "preview.mp4") -> dict:
        """Animatsiya (MP4/GIF) yuborish. `animation` — bayt (yuklash) yoki Telegram file_id
        (qayta yuklamasdan, bir zumda)."""
        import json as _j
        url = API.format(token=self.token, method="sendAnimation")
        data = {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"}
        if reply_markup is not None:
            data["reply_markup"] = _j.dumps(reply_markup)
        try:
            if isinstance(animation, str):
                resp = await self.client.post(url, data={**data, "animation": animation})
            else:
                mime = "image/gif" if filename.endswith(".gif") else "video/mp4"
                resp = await self.client.post(url, data=data, files={"animation": (filename, animation, mime)})
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("sendAnimation xato: %s", exc)
            return {"ok": False, "description": str(exc)}

    async def edit_message_animation(self, chat_id: str | int, message_id: int, animation: bytes | str,
                                     caption: str = "", reply_markup: dict | None = None,
                                     filename: str = "preview.mp4") -> dict:
        """Karusel xabaridagi media'ni animatsiyaga almashtirish (bayt yoki file_id)."""
        import json as _j
        url = API.format(token=self.token, method="editMessageMedia")
        media = {"type": "animation", "caption": caption, "parse_mode": "HTML",
                 "media": animation if isinstance(animation, str) else "attach://anim"}
        data = {"chat_id": str(chat_id), "message_id": str(message_id), "media": _j.dumps(media)}
        if reply_markup is not None:
            data["reply_markup"] = _j.dumps(reply_markup)
        try:
            if isinstance(animation, str):
                resp = await self.client.post(url, data=data)
            else:
                mime = "image/gif" if filename.endswith(".gif") else "video/mp4"
                resp = await self.client.post(url, data=data, files={"anim": (filename, animation, mime)})
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("editMessageMedia(animation) xato: %s", exc)
            return {"ok": False, "description": str(exc)}

    async def send_document(self, chat_id: str | int, content: bytes, filename: str,
                            caption: str = "") -> dict:
        """Fayl (bayt) yuborish — multipart. 429 bo'lsa bir marta kutib qayta uradi."""
        url = API.format(token=self.token, method="sendDocument")
        for attempt in range(3):
            try:
                resp = await self.client.post(
                    url,
                    data={"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"},
                    files={"document": (filename, content,
                                        "application/vnd.openxmlformats-officedocument.presentationml.presentation")},
                )
                data = resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("sendDocument xato: %s", exc)
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if data.get("ok"):
                return data
            if resp.status_code == 429:
                await asyncio.sleep(float((data.get("parameters") or {}).get("retry_after", 1)) + 0.5)
                continue
            return data
        return {"ok": False, "description": "sendDocument: urinishlar tugadi"}

    async def download_file(self, file_id: str, max_bytes: int = 2 * 1024 * 1024) -> bytes | None:
        """getFile + faylni yuklab olish. Katta bo'lsa None."""
        r = await self.call("getFile", file_id=file_id)
        if not r.get("ok"):
            return None
        fp = (r.get("result") or {}).get("file_path")
        if not fp:
            return None
        url = f"https://api.telegram.org/file/bot{self.token}/{fp}"
        try:
            resp = await self.client.get(url)
            if resp.status_code != 200 or len(resp.content) > max_bytes:
                return None
            return resp.content
        except httpx.HTTPError as exc:
            log.warning("fayl yuklash xato: %s", exc)
            return None
