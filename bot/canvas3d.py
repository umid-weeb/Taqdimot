"""3D tarif — Prezi uslubidagi tuval (canvas) taqdimot.

Prezi Craft'dagi «kamera tuval bo'ylab uchadi, kattalashadi va kichrayadi» effekti
PowerPoint'da Morph bilan aynan qayta yaratiladi:

* Har slayd kartasi bitta katta tuvalda turadi. Har bir PPTX slaydda HAMMA kartalar
  bor (`!!card{j}` nomli rasmlar), faqat «kamera» boshqa kartaga qaratilgan: joriy
  karta ekranni to'ldiradi, qolganlari ekran tashqarisida. Morph bir xil nomli
  obyektlarni juftlab, o'lcham va joyini silliq o'zgartiradi = kamera uchishi.
* Boshida «uy» ko'rinishi (butun tuval), keyin muqovaga zoom-in; qator almashganda
  avtomatik «waypoint» slayd (advTm=0) — kamera uzoqlashib, keyingi kartaga yaqinlashadi
  (Prezi'ning o'ziga xos zoom-out → zoom-in harakati). Oxirida yana uy ko'rinishi.
* Haqiqiy 3D model (Poly Haven, CC0, `assets/models3d`) har slaydda `!!Model3D` nomi
  bilan turadi: kartaning model zonasiga o'tadi, aylanadi, kattalashadi — Morph uni
  ham silliq animatsiya qiladi. Matn hech qachon model ustiga tushmaydi.
* Telegram 3D karuseli uchun xuddi shu uchish MP4 qilib render qilinadi.

Og'ir 3D render runtime'da YO'Q: modellar oldindan three.js (PBR) bilan 72 burchakdan
render qilingan (`assets/models3d/frames/*.webp`). Bot faqat kadrlarni yig'adi — kichik
AWS serverda GPU/OpenGL kerak emas.
"""
from __future__ import annotations

import io
import json
import logging
import math
import os
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import bundles, config, pptx_v2
from .textcut import cut
from .designs import DEFAULT_KEY, Pal, _lum, _mix

log = logging.getLogger("buyurtma.canvas3d")

ASSETS = Path(__file__).resolve().parent / "assets"
MODELS_DIR = ASSETS / "models3d"
FRAMES_DIR = MODELS_DIR / "frames"
FONTS_DIR = ASSETS / "fonts"
ANIM_VERSION = 3
ANIM_DIR = config.DATA_DIR / "anim3d"
ANIM_DIR.mkdir(exist_ok=True)

CW, CH = 1920, 1080                     # karta render o'lchami (px)
RGB = tuple[int, int, int]


# ============================================================ shriftlar (repo ichida, AWS'da ham bir xil)
@lru_cache(maxsize=256)
def _font(kind: str, size: int):
    from PIL import ImageFont
    files = {"serif": "IBMPlexSerif-Medium.ttf", "serif_sb": "IBMPlexSerif-SemiBold.ttf",
             "sans": "Barlow-Regular.ttf", "sans_md": "Barlow-Medium.ttf", "sans_sb": "Barlow-SemiBold.ttf"}
    try:
        return ImageFont.truetype(str(FONTS_DIR / files[kind]), int(size))
    except OSError:
        from .designs import _sans
        return _sans(int(size), kind.endswith(("sb", "md")))


_FALLBACK_FACE = {"Barlow-Regular.ttf": "FiraSans-Regular.ttf", "Barlow-Medium.ttf": "FiraSans-Medium.ttf",
                  "Barlow-SemiBold.ttf": "FiraSans-SemiBold.ttf"}


@lru_cache(maxsize=32)
def _cmap(path: str) -> frozenset:
    try:
        from fontTools.ttLib import TTFont
        return frozenset(TTFont(path).getBestCmap() or ())
    except Exception:  # noqa: BLE001 — tekshirib bo'lmasa, shriftga ishonamiz
        return frozenset()


@lru_cache(maxsize=256)
def _face(path: str, size: int):
    from PIL import ImageFont
    return ImageFont.truetype(path, int(size))


def _glyph_safe(font, text: str):
    """Shriftda harf bo'lmasa (Barlow'da kirill yo'q — ▮▮▮ chiqardi) o'sha qalinlikdagi Fira Sans'ga o'tadi."""
    path = getattr(font, "path", "") or ""
    cm = _cmap(path) if path else frozenset()
    if not cm or all(ord(ch) in cm or ch.isspace() for ch in text or ""):
        return font
    name = Path(path).name
    alt = FONTS_DIR / _FALLBACK_FACE.get(name, "FiraSans-Regular.ttf")
    try:
        return _face(str(alt), font.size)
    except OSError:
        return font


def _wrap(dr, text: str, font, max_w: float) -> list[str]:
    words, lines, cur = (text or "").split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if dr.textlength(t, font=font) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _clip_lines(dr, lines: list[str], font, max_w: float, n: int) -> list[str]:
    """n qatordan oshsa — so'z chegarasida to'xtaydi, «…» qo'yilmaydi (slaydda kesilgan matn ko'rinmasin)."""
    return lines[:n]


def _fit_block(dr, text: str, font, w: float, max_lines: int, lh: float):
    """Matn shu balandlikka (max_lines × qator) sig'adigan shrift va qatorlar: avval shrift kichrayadi
    (72 % gacha), keyin ham sig'masa oxirgi to'liq jumlalar olib tashlanadi — hech qachon «…» emas."""
    import re as _re
    font = _glyph_safe(font, text)
    height = max_lines * font.size * lh
    path, size0 = getattr(font, "path", ""), font.size
    size, f = size0, font
    while True:
        allowed = max(1, int(height // (size * lh) + 1e-6))
        lines = _wrap(dr, text, f, w)
        if len(lines) <= allowed:
            return f, lines
        if not path or size <= size0 * 0.72:
            break
        size -= 2
        f = _face(path, size)
    parts = _re.split(r"(?<=[.!?])\s+", (text or "").strip())
    while len(parts) > 1:
        parts.pop()
        lines = _wrap(dr, " ".join(parts), f, w)
        if len(lines) <= allowed:
            return f, lines
    return f, lines[:allowed]


def _tracked(dr, xy, text: str, font, fill, track: float) -> float:
    """Harflar orasi kengaytirilgan matn (Prezi kicker'lari). Qaytaradi: kenglik."""
    x, y = xy
    font = _glyph_safe(font, text)
    for ch in text:
        dr.text((x, y), ch, font=font, fill=fill)
        x += dr.textlength(ch, font=font) + track
    return x - xy[0]


def _tracked_fit(dr, xy, text: str, font, fill, track: float, max_w: float) -> float:
    """Kicker/ustun yorlig'i bir qatorda: sig'masa shrift kichrayadi (75 % gacha), keyin so'z chegarasida
    qisqaradi — harf o'rtasida («MUHITL») kesilmaydi."""
    text = (text or "").strip()
    font = _glyph_safe(font, text)
    path, size = getattr(font, "path", ""), font.size

    def width(t, f):
        return sum(dr.textlength(ch, font=f) + track for ch in t) - track if t else 0

    f = font
    while path and width(text, f) > max_w and f.size > size * 0.75:
        f = _face(path, f.size - 1)
    words = text.split()
    while len(words) > 1 and width(" ".join(words), f) > max_w:
        words.pop()
    out = " ".join(words).rstrip(" ,;:·-–—")
    if out.count("(") > out.count(")"):    # yopilmagan qavs («GAZ GIGANTLARI (YUPITER») — qavs ichi tashlanadi
        out = out[:out.rfind("(")].rstrip(" ,;:·-–—") or out
    return _tracked(dr, xy, out, f, fill, track)


def _block(dr, x, y, w, text, font, fill, *, lh=1.42, max_lines=6) -> float:
    """Ko'p qatorli matn bloki (sig'masa shrift kichrayadi). Qaytaradi: tugagan y."""
    f, lines = _fit_block(dr, text, font, w, max_lines, lh)
    step = f.size * lh
    for i, ln in enumerate(lines):
        dr.text((x, y + i * step), ln, font=f, fill=fill)
    return y + len(lines) * step


def _fit_title(dr, text, w, start, minimum, max_lines, kind="serif"):
    size = start
    while size > minimum:
        f = _font(kind, size)
        if len(_wrap(dr, text, f, w)) <= max_lines:
            return f
        size -= 4
    return _font(kind, minimum)


# ============================================================ ko'rinish (bundle palitrasidan)
@dataclass
class Look:
    dark: RGB
    cream: RGB
    accent: RGB
    panel: RGB              # model sahnasi foni (karta ichidagi «rasm ramkasi»)
    ink_d: RGB = (244, 242, 236)
    sub_d: RGB = (172, 168, 160)
    ink_c: RGB = (34, 34, 32)
    sub_c: RGB = (110, 108, 102)
    rule_d: RGB = (70, 70, 66)
    rule_c: RGB = (214, 210, 200)
    canvas: RGB = (30, 30, 29)


def look_of(key: str) -> Look:
    pal = Pal(key if bundles.is_known(key) else DEFAULT_KEY)
    dark = pal.dark_field()
    if _lum(dark) > 0.22:
        dark = _mix(dark, (0, 0, 0), 0.45)
    # och kartalar ham oq emas: dizaynning rangli fonidan (bot/ground.py) — qorong'i dizaynda aksent tusidan
    from . import ground
    cream = pal.bg if pal.light else ground._rgb(ground.tint("%02X%02X%02X" % tuple(pal.accent)))
    acc = pal.accent
    if _lum(acc) < 0.28:                                    # to'q fonda ham ko'rinsin
        acc = _mix(acc, (255, 255, 255), 0.3)
    ink_c = pal.fg if pal.light and _lum(pal.fg) < 0.3 else (34, 34, 32)
    return Look(dark=dark, cream=cream, accent=acc, panel=_mix(dark, acc, 0.22),
                ink_c=ink_c, sub_c=_mix(ink_c, cream, 0.42), rule_d=_mix(dark, (255, 255, 255), 0.14),
                rule_c=_mix(cream, ink_c, 0.14), canvas=_mix(dark, (0, 0, 0), 0.2))


# ============================================================ kartalar
@dataclass
class Card:
    kind: str                       # cover | columns | bignum | textimage | closing
    img: object                     # PIL RGB, CW×CH
    zone: tuple[float, float, float, float]   # model zonasi (x, y, w, h) — karta ulushlarida
    notes: str = ""
    photo: bool = False             # zonada haqiqiy rasm — bu kartada 3D model chizilmaydi


def _put_photo(card: Card, data: bytes, credit: str = "") -> bool:
    """Mavzuga oid rasmni karta zonasiga (cover-crop) joylaydi, pastida litsenziya muallifi."""
    from PIL import Image, ImageDraw, ImageOps
    try:
        ph = Image.open(io.BytesIO(data))
        ph.load()
        ph = ph.convert("RGB")
    except Exception:  # noqa: BLE001 — buzilgan rasm: model qoladi
        return False
    from PIL import ImageStat
    st = ImageStat.Stat(ph.convert("L").resize((64, 64)))
    if st.mean[0] < 22 or st.stddev[0] < 12:   # deyarli qora/bir xil rasm (kosmos fon) — model yaxshiroq
        return False
    zx, zy, zw, zh = card.zone
    x0, y0 = int(zx * CW) + 6, int(zy * CH) + 6
    w, h = int(zw * CW) - 12, int(zh * CH) - 12
    if w < 200 or h < 150:
        return False
    card.img.paste(ImageOps.fit(ph, (w, h), Image.LANCZOS, centering=(0.5, 0.42)), (x0, y0))
    dr = ImageDraw.Draw(card.img)
    if credit:
        f = _glyph_safe(_font("sans", 20), credit)
        text = cut(credit, 90, sentence=False)
        tw = dr.textlength(text, font=f)
        dr.rectangle([x0 + w - tw - 24, y0 + h - 34, x0 + w, y0 + h], fill=(18, 18, 18))
        dr.text((x0 + w - tw - 12, y0 + h - 30), text, font=f, fill=(225, 225, 225))
    card.photo = True
    return True


def _panel(img, box, top: RGB, bot: RGB, *, dots: RGB | None = None):
    """Model sahnasi: yumshoq vertikal gradient + nuqtali to'r + pol soyasi."""
    from PIL import Image, ImageDraw, ImageFilter
    x0, y0, x1, y1 = (int(v) for v in box)
    w, h = x1 - x0, y1 - y0
    grad = Image.linear_gradient("L").resize((w, h))
    a = Image.new("RGB", (w, h), top)
    b = Image.new("RGB", (w, h), bot)
    panel = Image.composite(b, a, grad)
    if dots:
        d = ImageDraw.Draw(panel)
        step = 34
        for yy in range(step // 2, h, step):
            for xx in range(step // 2, w, step):
                d.ellipse([xx - 1.6, yy - 1.6, xx + 1.6, yy + 1.6], fill=dots)
    # pol soyasi (model shu yerda turadi)
    sh = Image.new("L", (w, h), 0)
    sw, shh = w * 0.5, h * 0.07
    cy = h * 0.86
    ImageDraw.Draw(sh).ellipse([w / 2 - sw / 2, cy - shh / 2, w / 2 + sw / 2, cy + shh / 2], fill=120)
    sh = sh.filter(ImageFilter.GaussianBlur(h * 0.03))
    panel.paste(Image.new("RGB", (w, h), _mix(bot, (0, 0, 0), 0.55)), (0, 0), sh)
    img.paste(panel, (x0, y0))


def _gold_bar(dr, look: Look):
    dr.rectangle([0, 0, 9, CH], fill=look.accent)


def card_cover(look: Look, kicker: str, title: str, subtitle: str) -> Card:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.dark)
    dr = ImageDraw.Draw(img)
    split = int(CW * 0.55)
    _panel(img, (split, 0, CW, CH), _mix(look.panel, (255, 255, 255), 0.06), _mix(look.panel, (0, 0, 0), 0.25),
           dots=_mix(look.panel, (255, 255, 255), 0.1))
    x, w = 120, split - 220
    _tracked_fit(dr, (x, 250), (kicker or "TAQDIMOT").upper(), _font("sans_md", 27), look.sub_d, 4, w)
    ft = _fit_title(dr, title, w, 132, 70, 3)
    y = _block(dr, x, 312, w, title, ft, look.ink_d, lh=1.12, max_lines=4)
    y += 46
    dr.line([x, y, x + w * 0.72, y], fill=look.rule_d, width=2)
    _block(dr, x, y + 40, w * 0.9, subtitle, _font("sans", 36), look.sub_d, lh=1.4, max_lines=3)
    return Card("cover", img, (split / CW, 0.04, 1 - split / CW, 0.92))


def card_columns(look: Look, kicker: str, title: str, cols: list[tuple[str, str]]) -> Card:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.cream)
    dr = ImageDraw.Draw(img)
    _gold_bar(dr, look)
    x, w = 120, CW - 240
    _tracked_fit(dr, (x, 96), (kicker or "").upper(), _font("sans_md", 25), look.sub_c, 4, w)
    ft = _fit_title(dr, title, w, 70, 50, 2)
    y = _block(dr, x, 138, w, title, ft, look.ink_c, lh=1.15, max_lines=3) + 34
    dr.line([x, y, x + w, y], fill=look.rule_c, width=2)
    cols = [c for c in cols if (c[0] or c[1])][:4] or [("", "")]
    n = len(cols)
    gap = 64
    cw = (w - gap * (n - 1)) / n
    y0 = y + 46
    bottom = y0
    for i, (lab, txt) in enumerate(cols):
        cx = x + i * (cw + gap)
        _tracked_fit(dr, (cx, y0), (lab or f"{i + 1:02d}").upper(), _font("sans_md", 25), look.sub_c, 3, cw)
        bottom = max(bottom, _block(dr, cx, y0 + 50, cw, txt, _font("sans", 32), look.ink_c, lh=1.45,
                                    max_lines=7 if n >= 3 else 8))
    zy = bottom + 44
    zh = CH - 80 - zy
    zone_box = (x, zy, x + w, CH - 80)
    _panel(img, zone_box, _mix(look.cream, look.accent, 0.10), _mix(look.cream, look.dark, 0.14),
           dots=_mix(look.cream, look.dark, 0.18))
    return Card("columns", img, (x / CW, zy / CH, w / CW, max(zh, 1) / CH))


def card_bignum(look: Look, kicker: str, title: str, number: str, caption: str, paragraph: str) -> Card:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.dark)
    dr = ImageDraw.Draw(img)
    x = 120
    zx = int(CW * 0.62)
    _panel(img, (zx, 0, CW, CH), _mix(look.dark, look.accent, 0.10), _mix(look.dark, (0, 0, 0), 0.3),
           dots=_mix(look.dark, (255, 255, 255), 0.08))
    _tracked_fit(dr, (x, 96), (kicker or "").upper(), _font("sans_md", 25), look.sub_d, 4, zx - x - 120)
    ft = _fit_title(dr, title, zx - x - 120, 70, 48, 2)
    y = _block(dr, x, 138, zx - x - 120, title, ft, look.ink_d, lh=1.15, max_lines=3) + 56
    num = (number or "").strip()[:8] or "—"
    nf = _font("serif", 250)
    while dr.textlength(num, font=nf) > CW * 0.24 and nf.size > 110:
        nf = _font("serif", nf.size - 10)
    dr.text((x, y - nf.size * 0.12), num, font=nf, fill=look.ink_d)
    y2 = y + nf.size * 1.02
    dr.line([x, y2, x + 70, y2], fill=look.accent, width=4)
    _block(dr, x, y2 + 34, CW * 0.26, caption, _font("sans", 31), look.sub_d, lh=1.45, max_lines=5)
    px = int(max(CW * 0.355, x + dr.textlength(num, font=nf) + 80))
    _block(dr, px, y + 12, zx - px - 70, paragraph, _font("sans", 30), _mix(look.ink_d, look.dark, 0.18),
           lh=1.5, max_lines=11)
    return Card("bignum", img, (zx / CW, 0.06, 1 - zx / CW, 0.9))


def card_textimage(look: Look, kicker: str, title: str, paragraph: str, label: str, points: list[str]) -> Card:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.cream)
    dr = ImageDraw.Draw(img)
    _gold_bar(dr, look)
    x, w = 120, int(CW * 0.48)
    _tracked(dr, (x, 96), (kicker or "").upper()[:40], _font("sans_md", 25), look.sub_c, 4)
    ft = _fit_title(dr, title, w, 70, 48, 2)
    y = _block(dr, x, 138, w, title, ft, look.ink_c, lh=1.15, max_lines=3) + 52
    y = _block(dr, x, y, w, paragraph, _font("sans", 32), look.ink_c, lh=1.5, max_lines=7) + 46
    if points:
        _tracked_fit(dr, (x, y), (label or "ASOSIY NUQTALAR").upper(), _font("sans_md", 25), look.sub_c, 3, w)
        y += 52
        bf = _font("sans", 30)
        for i, pt in enumerate(points[:4]):
            if y > CH - 120:
                break
            dr.rectangle([x, y + 15, x + 14, y + 18], fill=look.accent)
            y = _block(dr, x + 34, y, w - 34, pt, bf, look.ink_c, lh=1.42, max_lines=3) + 16
    zx0, zx1 = int(CW * 0.6), CW - 120
    _panel(img, (zx0, 120, zx1, CH - 120), _mix(look.cream, look.accent, 0.12), _mix(look.cream, look.dark, 0.16),
           dots=_mix(look.cream, look.dark, 0.18))
    return Card("textimage", img, (zx0 / CW, 120 / CH, (zx1 - zx0) / CW, (CH - 240) / CH))


def card_references(look: Look, title: str, items: list[str]) -> Card:
    """«Foydalanilgan adabiyotlar»: raqamlangan manbalar, kichikroq shrift; o'ngda model zonasi."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.cream)
    dr = ImageDraw.Draw(img)
    _gold_bar(dr, look)
    x, w = 120, int(CW * 0.52)
    _tracked(dr, (x, 96), "ADABIYOTLAR", _font("sans_md", 25), look.sub_c, 4)
    ft = _fit_title(dr, title, w, 64, 44, 2)
    y = _block(dr, x, 138, w, title, ft, look.ink_c, lh=1.15, max_lines=3) + 44
    bf, nf = _font("sans", 25), _font("sans_md", 25)
    for i, it in enumerate(items[:6]):
        if y > CH - 110:
            break
        dr.text((x, y), f"{i + 1}.", font=nf, fill=look.accent)
        y = _block(dr, x + 44, y, w - 44, it.replace("№", "No."), bf, look.ink_c, lh=1.35, max_lines=4) + 14
    zx0, zx1 = int(CW * 0.64), CW - 120
    _panel(img, (zx0, 120, zx1, CH - 120), _mix(look.cream, look.accent, 0.12), _mix(look.cream, look.dark, 0.16),
           dots=_mix(look.cream, look.dark, 0.18))
    return Card("textimage", img, (zx0 / CW, 120 / CH, (zx1 - zx0) / CW, (CH - 240) / CH))


def card_outline(look: Look, title: str, items: list[str]) -> Card:
    """«Reja»: raqamlangan bo'limlar (oltitadan ko'p bo'lsa ikki ustun); o'ngda model zonasi."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.cream)
    dr = ImageDraw.Draw(img)
    _gold_bar(dr, look)
    x, w = 120, int(CW * 0.52)
    ft = _fit_title(dr, title, w, 72, 48, 1)
    top = _block(dr, x, 110, w, title, ft, look.ink_c, lh=1.1, max_lines=1) + 56
    lst = [i for i in items if i][:18]
    cols = 1 if len(lst) <= 8 else 2
    rows = max(1, (len(lst) + cols - 1) // cols)
    gap = 40
    cw = (w - gap * (cols - 1)) // cols
    bottom = CH - 110
    slot = min((bottom - top) / rows, 110)
    size = 30 if cols == 1 else 24
    bf, nf = _font("serif", size), _font("sans_md", size)
    for i, it in enumerate(lst):
        col, row = divmod(i, rows)
        ix, iy = x + col * (cw + gap), int(top + row * slot)
        dr.text((ix, iy), f"{i + 1:02d}", font=nf, fill=look.accent)
        _block(dr, ix + int(size * 1.9), iy, cw - int(size * 1.9), it, bf, look.ink_c, lh=1.2, max_lines=2)
        if row < rows - 1:
            ly = int(iy + slot - 14)
            dr.line([ix, ly, ix + cw, ly], fill=_mix(look.cream, look.dark, 0.18), width=1)
    zx0, zx1 = int(CW * 0.64), CW - 120
    _panel(img, (zx0, 120, zx1, CH - 120), _mix(look.cream, look.accent, 0.12), _mix(look.cream, look.dark, 0.16),
           dots=_mix(look.cream, look.dark, 0.18))
    return Card("outline", img, (zx0 / CW, 120 / CH, (zx1 - zx0) / CW, (CH - 240) / CH))


def card_chart(look: Look, kicker: str, title: str, chart: dict) -> Card:
    """Gorizontal ustunli diagramma (birinchi seriya) + o'ngda model zonasi."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.cream)
    dr = ImageDraw.Draw(img)
    _gold_bar(dr, look)
    x, w = 120, int(CW * 0.5)
    _tracked(dr, (x, 96), (kicker or "").upper()[:40], _font("sans_md", 25), look.sub_c, 4)
    ft = _fit_title(dr, title, w, 70, 48, 2)
    y = _block(dr, x, 138, w, title, ft, look.ink_c, lh=1.15, max_lines=3) + 40
    cats = list(chart.get("categories") or [])[:6]
    ser = (chart.get("series") or [{}])[0]
    vals = list(ser.get("values") or [])[:len(cats)]
    unit = str(chart.get("unit") or "")
    if chart.get("title"):
        _tracked_fit(dr, (x, y), str(chart["title"]).upper(), _font("sans_md", 24), look.sub_c, 3, w)
        y += 54
    vmax = max([v for v in vals if isinstance(v, (int, float))] or [1]) or 1
    lab_w = int(w * 0.34)
    bar_w = w - lab_w - 150
    rows = max(1, len(vals))
    step = min(96, (CH - 150 - y) / rows)
    lf, vf = _font("sans", 29), _font("sans_sb", 30)
    for i, (c, v) in enumerate(zip(cats, vals)):
        yy = y + i * step
        lab = _clip_lines(dr, _wrap(dr, str(c), lf, lab_w - 20), lf, lab_w - 20, 1)[0] if str(c) else ""
        dr.text((x, yy + step * 0.5 - 18), lab, font=_glyph_safe(lf, lab), fill=look.ink_c)
        bw = max(6, bar_w * (float(v) / vmax))
        bh = min(34, step * 0.5)
        by = yy + step * 0.5 - bh / 2
        dr.rectangle([x + lab_w, by, x + lab_w + bar_w, by + bh], fill=look.rule_c)
        fill = look.accent if i == 0 else _mix(look.accent, look.cream, 0.35)
        dr.rectangle([x + lab_w, by, x + lab_w + bw, by + bh], fill=fill)
        num = f"{v:g}{unit}" if isinstance(v, (int, float)) else str(v)
        dr.text((x + lab_w + bar_w + 22, yy + step * 0.5 - 19), num[:10], font=vf, fill=look.ink_c)
    if chart.get("source"):
        src = cut("Manba: " + str(chart["source"]), 80, sentence=False)
        dr.text((x, CH - 110), src, font=_glyph_safe(_font("sans", 24), src), fill=look.sub_c)
    zx0, zx1 = int(CW * 0.66), CW - 120
    _panel(img, (zx0, 160, zx1, CH - 160), _mix(look.cream, look.accent, 0.12), _mix(look.cream, look.dark, 0.16),
           dots=_mix(look.cream, look.dark, 0.18))
    return Card("chart", img, (zx0 / CW, 160 / CH, (zx1 - zx0) / CW, (CH - 320) / CH))


def card_quote(look: Look, kicker: str, title: str, text: str, author: str) -> Card:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.dark)
    dr = ImageDraw.Draw(img)
    x = 120
    zx = int(CW * 0.64)
    _panel(img, (zx, 0, CW, CH), _mix(look.dark, look.accent, 0.10), _mix(look.dark, (0, 0, 0), 0.3),
           dots=_mix(look.dark, (255, 255, 255), 0.08))
    _tracked_fit(dr, (x, 96), (kicker or "IQTIBOS").upper(), _font("sans_md", 25), look.sub_d, 4, zx - x - 120)
    _block(dr, x, 138, zx - x - 120, title, _fit_title(dr, title, zx - x - 120, 60, 44, 2), look.sub_d,
           lh=1.15, max_lines=3)
    dr.text((x - 8, 250), "\u201c", font=_font("serif", 220), fill=look.accent)
    w = zx - x - 140
    ft = _fit_title(dr, text, w, 64, 40, 6)
    y = _block(dr, x, 450, w, text, ft, look.ink_d, lh=1.3, max_lines=6) + 40
    dr.line([x, y, x + 70, y], fill=look.accent, width=4)
    who = cut(author or "", 70, sentence=False)
    dr.text((x, y + 28), who, font=_glyph_safe(_font("sans_md", 31), who), fill=look.sub_d)
    return Card("quote", img, (zx / CW, 0.08, 1 - zx / CW, 0.84))


def card_closing(look: Look, title: str, subtitle: str, items: list[str]) -> Card:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (CW, CH), look.cream)
    dr = ImageDraw.Draw(img)
    split = int(CW * 0.6)
    dr.rectangle([0, 0, split, CH], fill=look.dark)
    zx0 = int(CW * 0.37)
    _panel(img, (zx0, 0, split, CH), _mix(look.dark, look.accent, 0.08), _mix(look.dark, (0, 0, 0), 0.28))
    x, w = 120, zx0 - 170
    ft = _fit_title(dr, title, w, 76, 50, 4)
    y = _block(dr, x, 300, w, title, ft, look.ink_d, lh=1.18, max_lines=4) + 40
    dr.line([x, y, x + 90, y], fill=look.accent, width=4)
    _block(dr, x, y + 36, w, subtitle, _font("sans", 32), look.sub_d, lh=1.4, max_lines=3)
    rx, rw = split + 90, CW - split - 180
    _tracked(dr, (rx, 250), "ASOSIY XULOSALAR", _font("sans_md", 25), look.sub_c, 4)
    yy = 320
    for i, it in enumerate([t for t in items if t][:4]):
        dr.text((rx, yy), f"{i + 1:02d}", font=_font("serif_sb", 34), fill=look.accent)
        yy = _block(dr, rx + 74, yy + 2, rw - 74, it, _font("sans", 31), look.ink_c, lh=1.4, max_lines=5) + 34
    return Card("closing", img, (zx0 / CW, 0.08, (split - zx0) / CW, 0.84))


# ============================================================ deck -> kartalar
def _label(s: str, n: int = 40) -> str:
    return cut(s or "", n, sentence=False)


def cards_from_deck(deck: dict, bundle_id: str, images: dict | None = None) -> list[Card]:
    """deck -> kartalar. images (url -> bayt) berilsa, kontent kartalarining har 3 tasidan 2 tasida zonaga
    mavzuga oid haqiqiy rasm qo'yiladi; qolganlarida, muqova va yakunda — 3D model."""
    from .pptx_v2 import layout_of, parse
    look = look_of(bundle_id)
    images = images or {}
    content_n = 0
    slides = [s for s in (deck.get("slides") or []) if isinstance(s, dict)]
    deck_title = str(deck.get("title") or "")
    total = len(slides)
    out: list[Card] = []
    for idx, raw in enumerate(slides):
        p = parse(raw)
        layout = layout_of(str(raw.get("layout") or ""), p, idx, total)
        title = p["title"] or deck_title
        kicker = p["subtitle"] if (p["subtitle"] and len(p["subtitle"]) <= 40) else f"BO'LIM {idx:02d}"
        notes = str(raw.get("notes") or "")[:8000]
        if layout == "title" or idx == 0:
            sub = p["subtitle"] or " · ".join(p["agenda"][:3])
            if deck.get("author"):
                sub = f"Tayyorladi: {cut(deck['author'], 60, sentence=False)}"
            kick = cut(deck.get("subtitle") or deck.get("kicker") or "Taqdimot", 60, sentence=False)
            c = card_cover(look, kick, title, sub)
        elif raw.get("outline"):
            c = card_outline(look, title, p["texts"])
        elif raw.get("references"):
            c = card_references(look, title, p["texts"])
        elif layout == "closing":
            items = p["texts"][:4] or [a for a in p["agenda"]][:4]
            c = card_closing(look, title or "Rahmat", p["subtitle"], items)
        elif p.get("quote"):
            q = p["quote"]
            c = card_quote(look, kicker, title, q.get("text") or "",
                           (q.get("author") or "") + (f", {q['role']}" if q.get("role") else ""))
        elif p["stats"] and not p["cards"]:
            st = p["stats"]
            rest = "  ".join(f"{s.get('val', '')} — {s.get('lbl', '')}." for s in st[1:4])
            c = card_bignum(look, kicker, title, str(st[0].get("val", "")), str(st[0].get("lbl", "")),
                            (rest + " " + " ".join(p["texts"][:2])).strip())
        elif p["charts"]:
            c = card_chart(look, kicker, title, p["charts"][0])
        elif p["cards"]:
            c = card_columns(look, kicker, title, [(_label(x.get("title", "")), x.get("body") or "") for x in p["cards"]])
        elif p["quadrants"]:
            c = card_columns(look, kicker, title, [(_label(q.get("title", "")), "; ".join(q.get("items") or []))
                                                   for q in p["quadrants"]])
        elif p["steps"]:
            c = card_columns(look, kicker, title, [(f"{s['num']:02d} · {_label(s['title'], 22)}", s.get("desc", ""))
                                                   for s in p["steps"]])
        elif p["events"]:
            c = card_columns(look, kicker, title, [(_label(e.get("date", ""), 16), (e.get("title", "") + ". "
                                                    + e.get("desc", "")).strip(" .") + ".") for e in p["events"]])
        elif p["table"]:
            t = p["table"]
            cols, rows = t["columns"], t["rows"]
            c = card_columns(look, kicker, title, [(_label(h, 24), " · ".join(r[k] for r in rows[:4] if r[k]))
                                                   for k, h in enumerate(cols)])
        else:
            texts = p["texts"] or [title]
            c = card_textimage(look, kicker, title, texts[0], "ASOSIY NUQTALAR", texts[1:5])
        c.notes = notes
        if c.kind in ("columns", "textimage", "bignum", "chart", "quote") and not raw.get("references"):
            img = next((i for i in p["images"] if images.get(i["url"]) and not i.get("background")), None)
            if img and content_n % 3 != 2:
                _put_photo(c, images[img["url"]], img.get("attribution") or img.get("caption") or "")
            content_n += 1
        out.append(c)
    return out


# ============================================================ 3D model kutubxonasi
@lru_cache(maxsize=1)
def _manifest() -> list[dict]:
    try:
        return json.loads((MODELS_DIR / "manifest.json").read_text())["models"]
    except (OSError, ValueError, KeyError):
        return []


_BUNDLE_MODEL = {
    "atlas": "vintage_microscope", "tibbiyot": "medical_box", "formula": "bunsen_burner",
    "kod": "circuit_board", "grafit": "classic_laptop", "tungi": "seadogs_compass",
    "bozor": "CashRegister_01", "startap": "vintage_binocular", "kontrast": "Megaphone_01",
    "yashil": "potted_plant_02", "huquq": "marble_bust_01", "daftar": "book_encyclopedia_set_01",
    "jurnal": "vintage_video_camera", "qum": "antique_ceramic_vase_01", "sahna": "Ukulele_01",
    "ustoz": "standing_chalkboard_01", "muhandis": "drill_press_01", "minimal": "pocket_watch",
    "mono": "chess_set", "kafedra": "magnifying_glass_01", "doska": "standing_chalkboard_01",
    "bor": "standing_chalkboard_01", "katak": "binder_notebook", "akvarel": "potted_plant_02",
    "gazeta": "binder_notebook", "eskiz": "marble_bust_01",
}
_DEFAULT_MODEL = "book_encyclopedia_set_01"


def model_ids() -> list[str]:
    return [m["id"] for m in _manifest() if (FRAMES_DIR / f"{m['id']}.webp").exists()]


def pick_model(bundle_id: str, topic: str = "") -> str:
    """Mavzu so'zlari model teglariga mos kelsa — o'sha; aks holda dizaynning modeli."""
    ok = set(model_ids())
    joined = bundles.normalize(topic or "")
    words = joined.split()
    best, score = "", 0
    for m in _manifest():
        if m["id"] not in ok:
            continue
        s = sum(1 for t in m.get("tags", []) if t and bundles._hits(words, joined, bundles.normalize(t)))
        if s > score:
            best, score = m["id"], s
    if best:
        return best
    # Teg topilmadi: dizaynning o'z modeli faqat dizayn shu mavzuga kalit so'z bilan mos kelgan bo'lsa
    # (masalan «bozor» → kassa). Umumiy (zaxira) dizayn tanlangan bo'lsa — neytral kitob, shaxmat emas
    # («Quyosh tizimi» → shaxmat taxtasi chiqardi).
    matched = bundles.is_known(bundle_id) and bundle_id in bundles.scores(topic or "")
    mid = _BUNDLE_MODEL.get(bundle_id, _DEFAULT_MODEL) if matched else _DEFAULT_MODEL
    return mid if mid in ok else (_DEFAULT_MODEL if _DEFAULT_MODEL in ok else (next(iter(ok)) if ok else ""))


@lru_cache(maxsize=4)
def _frames(mid: str) -> tuple:
    """72 burchakli kadrlar (har 5°) — xotirada siqilgan PNG baytlari (~10 MB/model,
    xom RGBA bo'lsa ~57 MB bo'lardi). Kerakli kadr har safar ochiladi (~3 ms)."""
    from PIL import Image
    im = Image.open(FRAMES_DIR / f"{mid}.webp")
    out = []
    for i in range(getattr(im, "n_frames", 1)):
        im.seek(i)
        b = io.BytesIO()
        im.convert("RGBA").save(b, "PNG", compress_level=1)
        out.append(b.getvalue())
    return tuple(out)


def _frame(mid: str, i: int):
    from PIL import Image
    fr = _frames(mid)
    return Image.open(io.BytesIO(fr[i % len(fr)])).convert("RGBA")


def model_view(mid: str, yaw_deg: float, size: int):
    """Berilgan burchakdagi model (RGBA, size×size). Qo'shni kadrlar aralashtiriladi — silliq."""
    from PIL import Image
    n = len(_frames(mid))
    pos = (yaw_deg % 360) / 360 * n
    i0 = int(pos) % n
    t = pos - int(pos)
    a = _frame(mid, i0)
    if t > 0.02:
        a = Image.blend(a, _frame(mid, i0 + 1), t)
    return a.resize((size, size), Image.LANCZOS) if size != a.width else a


def glb_bytes(mid: str) -> bytes:
    return (MODELS_DIR / f"{mid}.glb").read_bytes()


# ============================================================ tuval geometriyasi
@dataclass
class Canvas:
    pos: list[tuple[float, float]]          # har karta chap-yuqori burchagi (karta-birlikda: eni = 1)
    cols: int
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1
    rows: list[int] = field(default_factory=list)


ASPECT = CH / CW
GAP = 0.1


def layout_canvas(n: int) -> Canvas:
    rows_n = 2 if n == 4 else max(1, math.ceil(n / 5))
    cols = max(1, math.ceil(n / rows_n))           # qatorlar teng: 11 -> 4+4+3
    pos, rows = [], []
    for j in range(n):
        r, c = divmod(j, cols)
        pos.append((c * (1 + GAP), r * (ASPECT + GAP * 1.6)))
        rows.append(r)
    x1 = max(p[0] for p in pos) + 1
    y1 = max(p[1] for p in pos) + ASPECT
    return Canvas(pos, cols, (0.0, 0.0, x1, y1), rows)


def _home_cam(cv: Canvas) -> tuple[float, float, float]:
    """Uy ko'rinishi: tuval ekranning chap 66% ga sig'adi (o'ngda 3D model). (ox, oy, scale)."""
    x0, y0, x1, y1 = cv.bbox
    s = min(0.62 / (x1 - x0), 0.66 * ASPECT / (y1 - y0))
    ox = x0 - (0.05 / s)
    oy = y0 - ((ASPECT - (y1 - y0) * s) / 2 + 0.03) / s
    return ox, oy, s


HOME_ZONE = (0.69, 0.16, 0.29, 0.72)        # uy ko'rinishida model zonasi (ekran ulushlari)


# ============================================================ PPTX (Morph kamera)
_MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_AM3D_NS = "http://schemas.microsoft.com/office/drawing/2017/model3d"
_MODEL3D_REL = "http://schemas.microsoft.com/office/2017/06/relationships/model3d"
_GLB_CT = "model/gltf.binary"
_AM3D_ONE = 1_000_000
_AM3D_EMU_PER_M = 36_000_000
_AM3D_FOV = 2_700_000
_AM3D_LIGHTS = (
    ((100000, 75000, 50000), 9765625, (21959998, 70920001, 16344003)),
    ((40000, 60000, 95000), 12250000, (-37964106, 51130435, 57631972)),
    ((86837, 72700, 100000), 3125000, (-37739122, 58056624, -34769649)),
)
SW, SH = 12192000, 6858000                  # 16:9 slayd (EMU)


def _morph_xml(*, auto: bool, dur: int) -> str:
    from pptx.oxml.ns import nsdecls
    adv = ' advClick="0" advTm="0"' if auto else ""
    return (f'<mc:AlternateContent xmlns:mc="{_MC_NS}" {nsdecls("p")}>'
            '<mc:Choice xmlns:p159="http://schemas.microsoft.com/office/powerpoint/2015/09/main" Requires="p159">'
            f'<p:transition spd="slow"{adv} xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main" '
            f'p14:dur="{dur}"><p159:morph option="byObject"/></p:transition></mc:Choice>'
            f'<mc:Fallback><p:transition spd="slow"{adv}><p:fade/></p:transition></mc:Fallback>'
            '</mc:AlternateContent>')


def _glb_bounds(glb: bytes):
    """GLB POSITION accessor min/max — PowerPoint ramkalashi uchun (node transformlari hisobga olinmaydi)."""
    import struct
    jl = struct.unpack("<I", glb[12:16])[0]
    js = json.loads(glb[20:20 + jl])
    lo, hi = [1e9] * 3, [-1e9] * 3
    for mesh in js.get("meshes", []):
        for pr in mesh.get("primitives", []):
            acc = js["accessors"][pr["attributes"]["POSITION"]]
            if "min" in acc and "max" in acc:
                lo = [min(a, b) for a, b in zip(lo, acc["min"])]
                hi = [max(a, b) for a, b in zip(hi, acc["max"])]
    if lo[0] > hi[0]:
        return [-0.5] * 3, [0.5] * 3
    return lo, hi


def _add_model3d(slide, part_cache: dict, mid: str, x: int, y: int, size: int, ax: float, ay: float, sid: int) -> None:
    """am3d:model3d (PowerPoint 2019/365) + shu burchakdagi render zaxira sifatida."""
    from pptx.opc.package import Part
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls
    pkg = slide.part.package
    if "glb" not in part_cache:
        glb = glb_bytes(mid)
        part_cache["glb"] = Part(pkg.next_partname("/ppt/media/model3d%d.glb"), _GLB_CT, pkg, glb)
        part_cache["bounds"] = _glb_bounds(glb)
    lo, hi = part_cache["bounds"]
    rid_m = slide.part.relate_to(part_cache["glb"], _MODEL3D_REL)
    buf = io.BytesIO()
    model_view(mid, ay, 448).save(buf, "PNG")
    _, rid_p = slide.part.get_or_add_image_part(io.BytesIO(buf.getvalue()))
    size3 = [b - a for a, b in zip(lo, hi)]
    center = [(b + a) / 2 for a, b in zip(lo, hi)]
    mx = max(size3) or 1.0
    radius = math.sqrt(sum((s / 2) ** 2 for s in size3)) / mx or 1.0
    cam_z = round(radius / math.sin(math.radians(_AM3D_FOV / 60000 / 2)) * _AM3D_EMU_PER_M)
    mpu = (_AM3D_ONE, round(mx * _AM3D_ONE)) if mx >= 1 else (round(_AM3D_ONE / mx), _AM3D_ONE)
    dx, dy, dz = (round(-c / mx * _AM3D_EMU_PER_M) for c in center)
    lights = "".join(
        f'<am3d:ptLight rad="0"><am3d:clr><a:scrgbClr r="{c[0]}" g="{c[1]}" b="{c[2]}"/></am3d:clr>'
        f'<am3d:intensity n="{i}" d="{_AM3D_ONE}"/><am3d:pos x="{p[0]}" y="{p[1]}" z="{p[2]}"/></am3d:ptLight>'
        for c, i, p in _AM3D_LIGHTS)
    model = (
        f'<am3d:model3d r:embed="{rid_m}">'
        f'<am3d:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{size}" cy="{size}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></am3d:spPr>'
        f'<am3d:camera><am3d:pos x="0" y="0" z="{cam_z}"/><am3d:up dx="0" dy="{_AM3D_EMU_PER_M}" dz="0"/>'
        f'<am3d:lookAt x="0" y="0" z="0"/><am3d:perspective fov="{_AM3D_FOV}"/></am3d:camera>'
        f'<am3d:trans><am3d:meterPerModelUnit n="{mpu[0]}" d="{mpu[1]}"/><am3d:preTrans dx="{dx}" dy="{dy}" dz="{dz}"/>'
        f'<am3d:scale><am3d:sx n="{_AM3D_ONE}" d="{_AM3D_ONE}"/><am3d:sy n="{_AM3D_ONE}" d="{_AM3D_ONE}"/>'
        f'<am3d:sz n="{_AM3D_ONE}" d="{_AM3D_ONE}"/></am3d:scale>'
        f'<am3d:rot ax="{round(ax * 60000)}" ay="{round(ay * 60000)}" az="0"/>'
        '<am3d:postTrans dx="0" dy="0" dz="0"/></am3d:trans>'
        f'<am3d:raster rName="Office3DRenderer" rVer="16.0.8326"><am3d:blip r:embed="{rid_p}"/></am3d:raster>'
        f'<am3d:objViewport viewportSz="{size}"/>'
        '<am3d:ambientLight><am3d:clr><a:scrgbClr r="50000" g="50000" b="50000"/></am3d:clr>'
        f'<am3d:illuminance n="500000" d="{_AM3D_ONE}"/></am3d:ambientLight>{lights}</am3d:model3d>')
    xml = (
        f'<mc:AlternateContent xmlns:mc="{_MC_NS}" {nsdecls("p", "a", "r")}>'
        f'<mc:Choice xmlns:am3d="{_AM3D_NS}" Requires="am3d"><p:graphicFrame><p:nvGraphicFramePr>'
        f'<p:cNvPr id="{sid}" name="!!Model3D" descr="3D model"/><p:cNvGraphicFramePr>'
        '<a:graphicFrameLocks noChangeAspect="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
        f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{size}" cy="{size}"/></p:xfrm>'
        f'<a:graphic><a:graphicData uri="{_AM3D_NS}">{model}</a:graphicData></a:graphic></p:graphicFrame>'
        '</mc:Choice><mc:Fallback><p:pic><p:nvPicPr>'
        f'<p:cNvPr id="{sid}" name="!!Model3D" descr="3D model"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/>'
        '</p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rid_p}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{size}" cy="{size}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic></mc:Fallback></mc:AlternateContent>')
    slide.shapes._spTree.append(parse_xml(xml))


def _canvas_bg(look: Look, cv: Canvas, title: str, subtitle: str):
    """Tuval foni (kamera bilan birga zoom bo'ladi): nuqtali to'r, oltin yo'l chizig'i, sarlavha."""
    from PIL import Image, ImageDraw
    m = 0.9
    x0, y0, x1, y1 = cv.bbox[0] - m, cv.bbox[1] - m * 1.1, cv.bbox[2] + m, cv.bbox[3] + m
    W = 3600
    k = W / (x1 - x0)
    H = int((y1 - y0) * k)
    img = Image.new("RGB", (W, H), look.canvas)
    dr = ImageDraw.Draw(img, "RGBA")
    step = 46
    dot = _mix(look.canvas, (255, 255, 255), 0.13)
    for yy in range(0, H, step):
        for xx in range(0, W, step):
            dr.ellipse([xx - 1.8, yy - 1.8, xx + 1.8, yy + 1.8], fill=dot)
    # kartalar ortidagi oltin «yo'l» (Prezi timeline)
    for r in sorted(set(cv.rows)):
        js = [j for j, rr in enumerate(cv.rows) if rr == r]
        yy = (cv.pos[js[0]][1] + ASPECT / 2 - y0) * k
        xa = (cv.pos[js[0]][0] - 0.25 - x0) * k
        xb = (cv.pos[js[-1]][0] + 1.25 - x0) * k
        dr.line([xa, yy, xb, yy], fill=look.accent + (200,), width=8)
        dr.ellipse([xa - 14, yy - 14, xa + 14, yy + 14], fill=look.accent)
    lx = (cv.bbox[0] - x0) * k
    tf = _glyph_safe(_font("serif", int(0.22 * k)), title or "")
    max_w = (cv.bbox[2] - cv.bbox[0]) * k
    head = (title or "").strip()
    while dr.textlength(head, font=tf) > max_w and tf.size > 0.13 * k:   # butun sarlavha sig'sin
        tf = _face(tf.path, tf.size - 2)
    words = head.split()
    while len(words) > 1 and dr.textlength(" ".join(words), font=tf) > max_w:
        words.pop()
    head = " ".join(words).rstrip(" :,;-–—")
    dr.text((lx, (cv.bbox[1] - y0) * k - 0.42 * k), head, font=tf, fill=(244, 242, 236))
    _tracked_fit(dr, (lx, (cv.bbox[1] - y0) * k - 0.56 * k), (subtitle or "OSONSLAYD 3D").upper(),
                 _font("sans_md", int(0.05 * k)), _mix(look.accent, (255, 255, 255), 0.2), 6, max_w)
    return img, (x0, y0, x1, y1)


def build_pptx(deck: dict, bundle_id: str, topic: str = "") -> bytes:
    """deck JSON -> Prezi uslubidagi .pptx (Morph kamera + haqiqiy 3D model)."""
    from pptx import Presentation
    from pptx.oxml import parse_xml
    look = look_of(bundle_id)
    try:   # mavzuga oid rasmlar (slides._enrich_images topgan) — 3D'da ham kontent slaydlarida ko'rinsin
        imgs = pptx_v2._prefetch([s for s in (deck.get("slides") or []) if isinstance(s, dict)])
    except Exception:  # noqa: BLE001 — rasm ixtiyoriy
        imgs = {}
    cards = cards_from_deck(deck, bundle_id, imgs)
    if not cards:
        raise ValueError("bo'sh deck")
    deck_title = str(deck.get("title") or "")
    mid = pick_model(bundle_id, f"{topic} {deck_title}")
    cv = layout_canvas(len(cards))
    bg_img, bg_box = _canvas_bg(look, cv, deck_title, str(deck.get("subtitle") or ""))

    def png(img) -> bytes:
        b = io.BytesIO()
        img.save(b, "PNG", optimize=True)
        return b.getvalue()

    bg_bytes = io.BytesIO()
    bg_img.save(bg_bytes, "JPEG", quality=86)

    def jpg(img) -> bytes:
        b = io.BytesIO()
        img.save(b, "JPEG", quality=88, optimize=True)
        return b.getvalue()

    card_bytes = [jpg(c.img) if c.photo else png(c.img) for c in cards]   # rasmli karta PNG'da juda og'ir

    prs = Presentation()
    prs.slide_width, prs.slide_height = SW, SH
    blank = prs.slide_layouts[6]
    part_cache: dict = {}

    # kamera ketma-ketligi: uy -> muqova -> ... (qator almashganda waypoint) -> yakun -> uy
    shots: list[tuple[str, int]] = [("home", -1)]
    for j in range(len(cards)):
        if j > 0 and cv.rows[j] != cv.rows[j - 1]:
            shots.append(("waypoint", -1))
        shots.append(("card", j))
    shots.append(("home", -1))
    hx, hy, hs = _home_cam(cv)

    for si, (kind, j) in enumerate(shots):
        slide = prs.slides.add_slide(blank)
        slide.background.fill.solid()
        from pptx.dml.color import RGBColor
        slide.background.fill.fore_color.rgb = RGBColor(*look.canvas)
        if kind == "card":
            ox, oy, s = cv.pos[j][0], cv.pos[j][1], 1.0
        else:
            ox, oy, s = hx, hy, hs

        def place(cx, cy, w, h):
            return (round((cx - ox) * s * SW), round((cy - oy) * s * SW), round(w * s * SW), round(h * s * SW))

        X, Y, Wd, Hd = place(bg_box[0], bg_box[1], bg_box[2] - bg_box[0], bg_box[3] - bg_box[1])
        pic = slide.shapes.add_picture(io.BytesIO(bg_bytes.getvalue()), X, Y, Wd, Hd)
        pic.name = "!!canvas"
        for k, cb in enumerate(card_bytes):
            X, Y, Wd, Hd = place(cv.pos[k][0], cv.pos[k][1], 1.0, ASPECT)
            pic = slide.shapes.add_picture(io.BytesIO(cb), X, Y, Wd, Hd)
            pic.name = f"!!card{k}"
        # 3D model: joriy kartaning zonasi (yoki uy ko'rinishida o'ng tomon)
        if mid and not (kind == "card" and cards[j].photo):
            if kind == "card":
                zx, zy, zw, zh = cards[j].zone
                zx, zy, zw, zh = zx, zy * ASPECT, zw, zh * ASPECT     # karta ulushi -> slayd-birlik
            else:
                zx, zy, zw, zh = HOME_ZONE[0], HOME_ZONE[1] * ASPECT, HOME_ZONE[2], HOME_ZONE[3] * ASPECT
            side = min(zw, zh) * 0.94
            mx_, my_ = zx + (zw - side) / 2, zy + (zh - side) / 2
            ay = (25 + si * 52) % 360
            ax = 8 if si % 2 else -6
            _add_model3d(slide, part_cache, mid, round(mx_ * SW), round(my_ * SW), round(side * SW),
                         ax, ay, slide.shapes._next_shape_id)
        try:
            slide._element.append(parse_xml(_morph_xml(auto=(kind == "waypoint"), dur=1400 if kind != "card" else 1200)))
        except Exception:  # noqa: BLE001
            pass
        if kind == "card" and cards[j].notes:
            slide.notes_slide.notes_text_frame.text = cards[j].notes
    out = io.BytesIO()
    pptx_v2.fix_notes_master(prs)
    prs.save(out)
    return out.getvalue()


# ============================================================ Telegram karusel: tuval uchishi MP4
OUT_W, OUT_H, FPS = 960, 540, 24


def _sample_cards(key: str) -> list[Card]:
    m = bundles.get(key) or {}
    look = look_of(key)
    name = str(m.get("name") or "3D dizayn")
    return [
        card_cover(look, f"3D · {name}", "Taqdimotingiz shunday ko'rinadi", str(m.get("blurb") or "")),
        card_columns(look, "TUZILMA", "Muammo, yechim va natija",
                     [("Muammo", "Mavzuning asosiy savoli aniq qo'yiladi."),
                      ("Yechim", "Har bir bo'lim dalil va misol bilan ochiladi."),
                      ("Natija", "Xulosa tinglovchi yodida qoladi.")]),
        card_bignum(look, "RAQAMLAR", "Asosiy ko'rsatkich", "2026", "Muhim sana yoki raqam katta qilib ko'rsatiladi.",
                    "Har slaydda kamera keyingi bo'limga uchib o'tadi, 3D model esa aylanib matnga joy beradi."),
        card_textimage(look, "3D MODEL", "Har bo'limda jonli obyekt",
                       "PowerPoint 2019/365 da modelni sichqoncha bilan aylantirish mumkin.",
                       "TAQDIMOTDA", ["Tuval bo'ylab silliq zoom", "Morph o'tishlar", "Mavzuga mos model"]),
    ]


def _ease(t: float) -> float:
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def render_flight(key: str, out_path: Path) -> bool:
    """Karusel MP4: uy -> muqova -> kartalar (Prezi «zoom dip» bilan) -> uy."""
    from PIL import Image
    cards = _sample_cards(key)
    look = look_of(key)
    mid = pick_model(key)
    cv = layout_canvas(len(cards))
    U = OUT_W                                           # karta-birlik -> px (zoom=1 da karta ekran eni)
    margin = 0.9
    x0, y0 = cv.bbox[0] - margin, cv.bbox[1] - margin
    x1, y1 = cv.bbox[2] + margin, cv.bbox[3] + margin
    mos = Image.new("RGB", (int((x1 - x0) * U), int((y1 - y0) * U)), look.canvas)
    from PIL import ImageDraw
    dr = ImageDraw.Draw(mos)
    dot = _mix(look.canvas, (255, 255, 255), 0.13)
    for yy in range(0, mos.height, 24):
        for xx in range(0, mos.width, 24):
            dr.point((xx, yy), fill=dot)
    for j, c in enumerate(cards):
        im = c.img.resize((U, round(U * ASPECT)), Image.LANCZOS)
        mos.paste(im, (round((cv.pos[j][0] - x0) * U), round((cv.pos[j][1] - y0) * U)))
    hx, hy, hs = _home_cam(cv)
    home = (hx + 0.5 / hs, hy + ASPECT / 2 / hs, hs)        # (markaz x, markaz y, zoom)

    def card_cam(j):
        return (cv.pos[j][0] + 0.5, cv.pos[j][1] + ASPECT / 2, 1.0)

    def model_rect(cam, on_card: int | None):
        """Model kvadrati ekranda (px): kartada — karta zonasi (kamera bilan birga); uyda — HOME_ZONE."""
        if on_card is None:
            zx, zy, zw, zh = HOME_ZONE
            zx, zy, zw, zh = zx * OUT_W, zy * OUT_H, zw * OUT_W, zh * OUT_H
        else:
            cx, cy, s = cam
            zx_, zy_, zw_, zh_ = cards[on_card].zone
            zx = (cv.pos[on_card][0] + zx_ - cx) * s * U + OUT_W / 2
            zy = (cv.pos[on_card][1] + zy_ * ASPECT - cy) * s * U + OUT_H / 2
            zw, zh = zw_ * s * U, zh_ * ASPECT * s * U
        side = min(zw, zh) * 0.94
        return zx + (zw - side) / 2, zy + (zh - side) / 2, side

    # kalit kadrlar: (kamera, qaysi karta (None = uy), ushlab turish soniyasi)
    keys = [(home, None, 0.9)] + [(card_cam(j), j, 0.8) for j in range(len(cards))] + [(home, None, 0.7)]
    move = 1.1
    frames_spec = []
    for k in range(len(keys)):
        cam, on, hold = keys[k]
        frames_spec += [(cam, model_rect(cam, on))] * int(hold * FPS)
        if k + 1 < len(keys):
            (c0, j0, _), (c1, j1, _) = keys[k], keys[k + 1]
            n = int(move * FPS)
            for i in range(1, n + 1):
                t = _ease(i / n)
                dip = 1 - 0.42 * math.sin(math.pi * t) if c0[2] == c1[2] else 1.0   # Prezi: uzoqlashib-yaqinlashish
                s = (c0[2] + (c1[2] - c0[2]) * t) * dip
                cam = (c0[0] + (c1[0] - c0[0]) * t, c0[1] + (c1[1] - c0[1]) * t, s)
                # model ikkala zona orasida, lekin har biri JORIY kamera bilan — tuvalga yopishgan
                r0, r1 = model_rect(cam, j0), model_rect(cam, j1)
                frames_spec.append((cam, tuple(a + (b - a) * t for a, b in zip(r0, r1))))

    ff = shutil.which("ffmpeg")
    if not ff:
        log.warning("ffmpeg yo'q — 3D karusel animatsiyasi yaratilmaydi")
        return False
    tmp = out_path.with_suffix(".tmp.mp4")
    cmd = [ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{OUT_W}x{OUT_H}",
           "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "22",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        for fi, (cam, rect) in enumerate(frames_spec):
            cx, cy, s = cam
            a = 1 / (s * U)
            c = (cx - x0) * U - OUT_W / 2 * a * U
            f_ = (cy - y0) * U - OUT_H / 2 * a * U
            frame = mos.transform((OUT_W, OUT_H), Image.AFFINE, (a * U, 0, c, 0, a * U, f_),
                                  resample=Image.BILINEAR, fillcolor=look.canvas)
            if mid:
                mx, my, side = rect
                side_i = max(8, int(side))
                mv = model_view(mid, 20 + fi * (360 / (FPS * 9)), side_i)
                frame.paste(mv, (int(mx), int(my)), mv)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        err = proc.stderr.read()
        if proc.wait(timeout=180) != 0:
            log.warning("ffmpeg xato: %s", err[-300:])
            tmp.unlink(missing_ok=True)
            return False
        os.replace(tmp, out_path)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("karusel MP4 yaratilmadi: %s", exc)
        tmp.unlink(missing_ok=True)
        return False


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def anim_cache_key(key: str) -> str:
    bid = key if bundles.is_known(key) else DEFAULT_KEY
    return f"{bid}@{ANIM_VERSION}"


def anim_path(key: str):
    """Karusel MP4 yo'li (yo'q bo'lsa yaratadi). Bloklovchi — asyncio.to_thread bilan."""
    bid = key if bundles.is_known(key) else DEFAULT_KEY
    out = ANIM_DIR / f"{bid}@{ANIM_VERSION}.mp4"
    if out.exists():
        return out
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(bid, threading.Lock())
    with lock:
        if out.exists():
            return out
        try:
            return out if render_flight(bid, out) else None
        except Exception:  # noqa: BLE001
            log.exception("3D karusel yaratilmadi: %s", bid)
            return None


def warm_all_async(keys: list[str]) -> None:
    def _run():
        try:
            for f in ANIM_DIR.iterdir():
                if f"@{ANIM_VERSION}." not in f.name or ".tmp." in f.name:
                    f.unlink(missing_ok=True)
        except OSError:
            pass
        for k in keys:
            anim_path(k)
        _frames.cache_clear()
        log.info("3D tuval animatsiyalari tayyor: %d ta", len(keys))
    threading.Thread(target=_run, name="canvas3d-warm", daemon=True).start()
