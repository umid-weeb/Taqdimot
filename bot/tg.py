"""Telegram Bot API — kichik, mustaqil mijoz (httpx). Flood-control (429) ni hurmat qiladi."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from bot import config

log = logging.getLogger("buyurtma.tg")
API = "https://api.telegram.org/bot{token}/{method}"


class Telegram:
    def __init__(self, token: str | None = None) -> None:
        self.token = token or config.TELEGRAM_BOT_TOKEN
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "Telegram":
        self._client = httpx.AsyncClient(timeout=40)
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._client is not None:
            await self._client.aclose()

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=40)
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
                           parse_mode: str = "HTML", disable_preview: bool = True) -> dict:
        p: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode,
                             "disable_web_page_preview": disable_preview}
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
