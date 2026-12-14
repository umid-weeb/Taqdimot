"""Dizayn tanlash galereyasi: bir sahifada 2 ustunli 6 ta raqamli muqova + ko'rinadigan namuna lentalari.

Egasi talabi (2026-12-14): dizayn tanlash «interaktiv, ko'zga yoqadigan» bo'lsin. Avval 26 ta dizaynni
bittalab ◀️▶️ bilan varaqlash kerak edi. Endi:
  1) galereya — 6 ta dizayn muqovasi raqamlari bilan bitta rasmda; raqamni bosish → shu dizayn;
  2) dizayn sahifasi — haqiqiy fayldan olingan muqova + 3 ichki slayd (tools/deck_review/*_previews.py,
     Keynote'da oldindan chizilgan; serverda slayd renderer yo'q).
Rasmlar diskda keshlanadi, Telegram'ga esa bir marta yuklanadi — keyin file_id bilan (10k foydalanuvchiga
bir zumda, server trafigi va CPU sarflanmaydi). file_id eskirsa bayt bilan qayta yuklanadi.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

from . import config, db as dbm

log = logging.getLogger("buyurtma.gallery")

PER_PAGE = 6
VERSION = 3
_ASSETS = Path(__file__).resolve().parent / "assets"
_FILE_IDS: dict[str, str] = {}


def pages(total: int) -> int:
    return max(1, (total + PER_PAGE - 1) // PER_PAGE)


def _font(name: str, size: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(str(_ASSETS / "fonts" / name), size)
    except OSError:
        return ImageFont.load_default()


def cover_of(strip: bytes):
    """Namuna lentasining yuqori qismi (16:9 muqova)."""
    from PIL import Image
    im = Image.open(io.BytesIO(strip)).convert("RGB")
    h = round(im.width * 9 / 16)
    return im.crop((0, 0, im.width, min(h, im.height)))


def grid_jpeg(items: list[tuple[int, str, bytes]], title: str) -> bytes:
    """items: (raqam, nom, namuna lentasi baytlari). 3 ustunli to'r, har katakda muqova, raqam va nom."""
    from PIL import Image, ImageDraw
    # Telefonda rasm ~360 px kenglikda ko'rinadi: 2 ustun, yirik raqam va nom (o'qiladigan bo'lsin)
    cols, W, gap, pad = 2, 1280, 24, 32
    tw = (W - 2 * pad - (cols - 1) * gap) // cols
    th = round(tw * 9 / 16)
    label_h = 70
    rows = max(1, (len(items) + cols - 1) // cols)
    head = 104
    H = head + rows * (th + label_h + gap) + pad - gap
    bg, ink, muted = (21, 23, 28), (240, 241, 243), (190, 195, 205)
    board = Image.new("RGB", (W, H), bg)
    dr = ImageDraw.Draw(board)
    dr.text((pad, 30), title, font=_font("Barlow-SemiBold.ttf", 48), fill=ink)
    num_f, name_f = _font("Barlow-SemiBold.ttf", 44), _font("FiraSans-Medium.ttf", 38)
    for i, (num, name, strip) in enumerate(items):
        x = pad + (i % cols) * (tw + gap)
        y = head + (i // cols) * (th + label_h + gap)
        try:
            board.paste(cover_of(strip).resize((tw, th), Image.LANCZOS), (x, y))
        except Exception:  # noqa: BLE001 — bitta buzuq namuna butun galereyani to'xtatmasin
            dr.rectangle((x, y, x + tw, y + th), fill=(40, 43, 50))
        dr.rectangle((x, y, x + tw - 1, y + th - 1), outline=(60, 64, 72))
        # raqam — muqova ostida, nom yonida (muqova sarlavhasini yopmaydi); tugmadagi raqam bilan bir xil
        s = str(num)
        by = y + th + 10
        bw = 30 + 26 * len(s)
        dr.rounded_rectangle((x, by, x + bw, by + 54), radius=12, fill=(255, 255, 255))
        dr.text((x + bw / 2, by + 27), s, font=num_f, fill=(17, 19, 24), anchor="mm")
        nm = name
        while nm and dr.textlength(nm, font=name_f) > tw - bw - 20:
            nm = nm[:-2]
        dr.text((x + bw + 16, by + 27), nm if nm == name else nm.rstrip() + "…", font=name_f, fill=muted,
                anchor="lm")
    buf = io.BytesIO()
    board.save(buf, "JPEG", quality=84, optimize=True)
    return buf.getvalue()


@lru_cache(maxsize=64)
def _digest(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:12]


def cached_grid(name: str, items: list[tuple[int, str, bytes]], title: str) -> bytes:
    """Diskda keshlangan galereya (kalit namunalar mazmunidan — namuna o'zgarsa yangilanadi)."""
    key = _digest(b"".join(_digest(s).encode() + n.encode() for _, n, s in items) + title.encode())
    path = config.DATA_DIR / "previews" / f"grid-{name}-{key}@{VERSION}.jpg"
    try:
        return path.read_bytes()
    except OSError:
        pass
    data = grid_jpeg(items, title)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError:
        log.warning("galereya keshi yozilmadi: %s", path)
    return data


def _photo_id(res: dict) -> str:
    r = (res or {}).get("result")
    photos = r.get("photo") if isinstance(r, dict) else None
    return photos[-1].get("file_id", "") if photos else ""


async def show(tg, chat_id: str, data: bytes, caption: str, kb: dict, message_id: int | None = None) -> dict:
    """Rasmni yuboradi yoki shu xabarda almashtiradi; Telegram file_id bilan keshlaydi."""
    ck = "ph:" + _digest(data)
    fid = _FILE_IDS.get(ck)
    if not fid:
        async with dbm.Session() as db:
            fid = await dbm.get_setting(db, ck, "")
        if fid:
            _FILE_IDS[ck] = fid
    if fid:
        if message_id:
            res = await tg.call("editMessageMedia", chat_id=chat_id, message_id=message_id,
                                media={"type": "photo", "media": fid, "caption": caption, "parse_mode": "HTML"},
                                reply_markup=kb)
        else:
            res = await tg.call("sendPhoto", chat_id=chat_id, photo=fid, caption=caption, parse_mode="HTML",
                                reply_markup=kb)
        if res.get("ok") or "not modified" in str(res.get("description", "")):
            return res
        log.info("galereya file_id eskirgan (%s): %s", ck, res.get("description"))
        _FILE_IDS.pop(ck, None)
    if message_id:
        res = await tg.edit_message_media(chat_id, message_id, data, caption, kb)
    else:
        res = await tg.send_photo(chat_id, data, caption, kb)
    new = _photo_id(res) if res.get("ok") else ""
    if new:
        _FILE_IDS[ck] = new
        try:
            async with dbm.Session() as db:
                await dbm.set_setting(db, ck, new)
                await db.commit()
        except Exception:  # noqa: BLE001 — kesh yozilmasa ham rasm yetdi
            log.warning("galereya file_id saqlanmadi: %s", ck)
    return res
