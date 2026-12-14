"""Qat'iy soxta Telegram — E2E testlar uchun.

Haqiqiy Bot API rad etadigan narsalarni shu yerda ham rad etamiz (AssertionError), aks holda
«yashil» test prod'da ishlamaydigan xabarni o'tkazib yuboradi:
  • matn ≤ 4096, izoh (caption) ≤ 1024 belgi (teglarsiz hisoblanadi);
  • HTML: faqat Telegram qo'llaydigan teglar, juft yopilgan; teg bo'lmagan «<» — xato
    (foydalanuvchi ismi/mavzusi escape qilinmasa, Telegram «can't parse entities» deydi);
  • inline tugma: matn bo'sh emas, callback_data ≤ 64 bayt, yoki url.
"""
from __future__ import annotations

import re

_TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "a", "tg-spoiler",
         "blockquote", "span"}
_TAG_RE = re.compile(r"<(/?)([a-zA-Z-]+)(\s[^<>]*)?>")


def check_html(text: str) -> str:
    """Teglarni tekshiradi; teglarsiz matnni qaytaradi."""
    stack: list[str] = []
    pos = 0
    plain = []
    for m in _TAG_RE.finditer(text):
        chunk = text[pos:m.start()]
        assert "<" not in chunk, f"escape qilinmagan <: {text!r}"
        plain.append(chunk)
        closing, tag = m.group(1), m.group(2).lower()
        assert tag in _TAGS, f"Telegram qo'llamaydigan teg <{tag}>: {text!r}"
        if closing:
            assert stack and stack[-1] == tag, f"teg noto'g'ri yopilgan </{tag}>: {text!r}"
            stack.pop()
        else:
            stack.append(tag)
        pos = m.end()
    tail = text[pos:]
    assert "<" not in tail, f"escape qilinmagan <: {text!r}"
    plain.append(tail)
    assert not stack, f"yopilmagan teg {stack}: {text!r}"
    return "".join(plain)


def check_markup(rm) -> None:
    if not rm:
        return
    for row in rm.get("inline_keyboard") or []:
        for b in row:
            assert b.get("text"), f"bo'sh tugma: {b}"
            if "callback_data" in b:
                assert len(b["callback_data"].encode()) <= 64, f"callback_data > 64 bayt: {b['callback_data']}"
            else:
                assert b.get("url"), f"tugmada na callback_data, na url: {b}"


def _guard(fn):
    """Qoidabuzarlik Telegram'dagidek 400 javob bo'ladi va `errors` ga yoziladi: `handle_update` xatolarni
    yutib yuborgani uchun AssertionError ko'tarish yetarli emas — testlar `tg.errors` bo'sh ekanini tekshiradi."""
    import functools

    @functools.wraps(fn)
    async def wrap(self, *a, **k):
        try:
            return await fn(self, *a, **k)
        except AssertionError as e:
            self.errors.append(f"{fn.__name__}: {e}")
            return {"ok": False, "error_code": 400, "description": f"Bad Request: {e}"}
    return wrap


class StrictTG:
    def __init__(self):
        self.errors: list[str] = []
        self.sent: list[dict] = []       # hamma chiquvchi chaqiruvlar
        self.files: dict[str, bytes] = {}
        self.fail_for: dict[str, dict] = {}   # chat_id -> soxta xato javobi
        self._mid = 100

    # ------------------------------------------------------------ yordamchilar
    def _next(self) -> int:
        self._mid += 1
        return self._mid

    def _rec(self, kind: str, chat_id, **kw) -> dict:
        cid = str(chat_id)
        if cid in self.fail_for:
            self.sent.append({"kind": kind, "chat": cid, "failed": True, **kw})
            return dict(self.fail_for[cid])
        mid = self._next()
        self.sent.append({"kind": kind, "chat": cid, "mid": mid, **kw})
        return {"ok": True, "result": {"message_id": mid, "chat": {"id": chat_id}}}

    def texts(self, chat=None) -> list[str]:
        return [s.get("text") or s.get("caption") or "" for s in self.sent
                if (chat is None or s["chat"] == str(chat)) and not s.get("failed")]

    def last(self, chat, kind=None) -> dict:
        for s in reversed(self.sent):
            if s["chat"] == str(chat) and (kind is None or s["kind"] == kind):
                return s
        raise AssertionError(f"{chat} ga {kind or 'xabar'} yuborilmagan")

    def buttons(self, chat) -> list[str]:
        """Oxirgi inline klaviaturadagi callback_data lar."""
        for s in reversed(self.sent):
            rm = s.get("reply_markup") or {}
            if s["chat"] == str(chat) and rm.get("inline_keyboard"):
                return [b.get("callback_data") or b.get("url") for row in rm["inline_keyboard"] for b in row]
        return []

    def has(self, chat, fragment: str) -> bool:
        """Bo'shliq turlari (pricing.fmt dagi tor bo'shliq) farqlanmaydi."""
        norm = (lambda x: x.replace("\u202f", " ").replace("\xa0", " "))
        return any(norm(fragment) in norm(t) for t in self.texts(chat))

    def clear(self) -> None:
        self.sent.clear()

    # ------------------------------------------------------------ Bot API
    @_guard
    async def send_message(self, chat_id, text, *, reply_markup=None, parse_mode="HTML", disable_preview=True,
                           disable_notification=False):
        assert isinstance(text, str) and text.strip(), "bo'sh xabar"
        plain = check_html(text) if parse_mode == "HTML" else text
        assert len(plain) <= 4096, f"matn {len(plain)} > 4096"
        check_markup(reply_markup)
        return self._rec("message", chat_id, text=text, reply_markup=reply_markup,
                         disable_notification=disable_notification)

    @_guard
    async def edit_message(self, chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
        plain = check_html(text)
        assert len(plain) <= 4096, f"matn {len(plain)} > 4096"
        check_markup(reply_markup)
        return self._rec("edit", chat_id, text=text, reply_markup=reply_markup, edit_of=message_id)

    @_guard
    async def answer_callback(self, callback_id, text="", alert=False):
        assert len(text) <= 200, "callback javobi > 200"
        self.sent.append({"kind": "answer", "chat": "-", "text": text, "alert": alert, "cq": callback_id})
        return {"ok": True}

    @_guard
    async def _media(self, kind, chat_id, caption="", reply_markup=None, **kw):
        if caption:
            plain = check_html(caption)
            assert len(plain) <= 1024, f"caption {len(plain)} > 1024"
        check_markup(reply_markup)
        data = kw.get("data")
        if isinstance(data, (bytes, bytearray)):   # Bot API: yuklanadigan fayl ≤ 50 MB (rasm ≤ 10 MB)
            assert len(data) <= (10 if kind == "photo" else 50) * 1024 * 1024, f"{kind} {len(data)} bayt — juda katta"
        res = self._rec(kind, chat_id, caption=caption, reply_markup=reply_markup, **kw)
        if res.get("ok"):
            res["result"][{"photo": "photo", "document": "document", "animation": "animation"}.get(kind, "document")] = (
                [{"file_id": f"F{res['result']['message_id']}"}] if kind == "photo"
                else {"file_id": f"F{res['result']['message_id']}"})
        return res

    async def send_photo(self, chat_id, photo, caption="", reply_markup=None):
        return await self._media("photo", chat_id, caption, reply_markup, data=photo)

    async def send_document(self, chat_id, content, filename, caption="", reply_markup=None):
        return await self._media("document", chat_id, caption, reply_markup, data=content, filename=filename)

    async def edit_message_media(self, chat_id, message_id, photo, caption="", reply_markup=None):
        return await self._media("photo", chat_id, caption, reply_markup, data=photo)

    async def send_animation(self, chat_id, animation, caption="", reply_markup=None, filename="a.mp4"):
        return await self._media("animation", chat_id, caption, reply_markup, data=animation)

    async def edit_message_animation(self, chat_id, message_id, animation, caption="", reply_markup=None,
                                     filename="a.mp4"):
        return await self._media("animation", chat_id, caption, reply_markup, data=animation)

    async def delete_message(self, chat_id, message_id):
        res = self._rec("delete", chat_id, del_of=message_id)
        return {"ok": True, "result": True} if res.get("ok") else res

    async def get_me(self):
        return {"ok": True, "result": {"id": 1, "username": "test_bot"}}

    async def download_file(self, file_id, max_bytes=2 * 1024 * 1024):
        data = self.files.get(file_id)
        return data if data is not None and len(data) <= max_bytes else None

    @_guard
    async def call(self, method, **p):
        if method == "sendPoll":
            assert len(p["question"]) <= 300 and all(len(o) <= 100 for o in p["options"])
            res = self._rec("poll", p["chat_id"], question=p["question"])
            if res.get("ok"):
                res["result"]["poll"] = {"id": f"poll{res['result']['message_id']}"}
            return res
        if method == "copyMessage":
            check_markup(p.get("reply_markup"))
            return self._rec("copy", p["chat_id"], src=(p["from_chat_id"], p["message_id"]))
        if method in ("sendPhoto", "sendDocument"):
            cap = p.get("caption") or ""
            if cap:
                assert len(check_html(cap)) <= 1024, f"caption > 1024"
            check_markup(p.get("reply_markup"))
            return self._rec(method, p["chat_id"], caption=cap, reply_markup=p.get("reply_markup"),
                             file=p.get("photo") or p.get("document"))
        if method == "editMessageCaption":
            cap = p.get("caption") or ""
            assert len(check_html(cap) if p.get("parse_mode") else cap) <= 1024, "caption > 1024"
            check_markup(p.get("reply_markup"))
            return self._rec("caption", p["chat_id"], caption=cap, reply_markup=p.get("reply_markup"),
                             edit_of=p.get("message_id"))
        if method == "editMessageMedia":           # file_id bilan (bayt yuklamasdan) almashtirish
            media = p.get("media") or {}
            assert isinstance(media, dict) and media.get("media"), "media obyekt bo'lishi kerak"
            check_markup(p.get("reply_markup"))
            res = self._rec("media_edit", p["chat_id"], caption=media.get("caption", ""), file=media["media"],
                            reply_markup=p.get("reply_markup"), edit_of=p.get("message_id"))
            if res.get("ok"):
                res["result"]["photo"] = [{"file_id": media["media"]}]
            return res
        if method == "editMessageReplyMarkup":
            check_markup(p.get("reply_markup"))
            return self._rec("markup", p["chat_id"], reply_markup=p.get("reply_markup"), edit_of=p.get("message_id"))
        if method == "editMessageText":           # entities bilan (parse_mode'siz) tahrirlash
            assert p.get("text", "").strip() and len(p["text"]) <= 4096
            return self._rec("edit", p["chat_id"], text=p["text"], entities=p.get("entities"),
                             edit_of=p.get("message_id"))
        if method == "getChatMember":
            return {"ok": True, "result": {"status": "member"}}
        return {"ok": True, "result": {}}


# ---------------------------------------------------------------- update quruvchilar
_UID = [5000]


def user(uid, first="Ali", last="Valiyev", username="ali"):
    return {"id": int(uid), "first_name": first, "last_name": last, "username": username, "is_bot": False}


def msg(chat_id, text="", *, frm=None, chat_type="private", title="", **extra):
    _UID[0] += 1
    chat = {"id": int(chat_id), "type": chat_type}
    if title:
        chat["title"] = title
    m = {"message_id": _UID[0], "chat": chat, "from": frm or user(chat_id), "text": text}
    m.update(extra)
    return {"update_id": _UID[0], "message": m}


def cb(chat_id, data, *, frm=None, chat_type="private", title=""):
    _UID[0] += 1
    chat = {"id": int(chat_id), "type": chat_type}
    if title:
        chat["title"] = title
    return {"update_id": _UID[0], "callback_query": {"id": f"cq{_UID[0]}", "data": data, "from": frm or user(chat_id),
                                                     "message": {"message_id": 1, "chat": chat}}}
