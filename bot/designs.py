"""Taqdimot dizaynlari karuseli — 26 mavzuga mos bundle ustida.

Preview endi jasur, editorial/poster uslubidagi muqova: to'liq-bleed rang
maydonlari va "foto" panellari, ulkan tipografika, yirik index raqamlar,
badge'lar — "oq fon + bitta shape" EMAS. Har bundle o'z genlari (palitra,
display shrift, cover, texture, image, piece) bo'yicha 6 arxetipdan biriga
taqsimlanadi va pptx_v2 real .pptx cover'i shu ko'rinishga mos keladi.

Preview'lar `data/previews/<id>@<VER>.png` da keshlanadi; VER o'zgarsa eski
fayllar avtomatik tozalanadi.
"""
from __future__ import annotations

import contextvars
import io as _io
import logging
import threading
import os
import math
from functools import lru_cache
from pathlib import Path

from . import bundles, config
from .textcut import cut

log = logging.getLogger("buyurtma.designs")

PREVIEW_DIR = config.DATA_DIR / "previews"
PREVIEW_DIR.mkdir(exist_ok=True)

DEFAULT_KEY = "minimal"
RENDER_VERSION = 5  # rangli fon (bot/ground.py) — eski oq preview keshi yangilanadi

W, H = 960, 540
SC = 2
PAD = 56


# ============================================================ registry fasad
def _order() -> list[str]:
    ids = bundles.ids()
    front = [DEFAULT_KEY] if DEFAULT_KEY in ids else []
    return front + [i for i in ids if i not in front]


def keys() -> list[str]:
    return _order()


def count() -> int:
    return len(bundles.ids())


def meta(key: str) -> dict:
    b = bundles.get(key) or bundles.get(DEFAULT_KEY) or {}
    return {"key": b.get("id", DEFAULT_KEY), "name": b.get("name", "Dizayn"), "tag": (b.get("blurb") or "")[:80]}


def get(key: str | None) -> dict:
    return bundles.get(key) if bundles.is_known(key) else (bundles.get(DEFAULT_KEY) or {})


# ============================================================ colour helpers
def _hex3(c: str) -> tuple[int, int, int]:
    c = (c or "").lstrip("#")
    if len(c) < 6:
        c = (c + "000000")[:6]
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _mix(a: tuple, b: tuple, t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _lum(c: tuple) -> float:
    r, g, b = c
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def _is_light(c: tuple) -> bool:
    return _lum(c) > 0.6


class Pal:
    """Bundle palitra + genlaridan hosilangan ranglar."""

    def __init__(self, key: str):
        p = bundles.palette(key) or {}
        d = (bundles.get(key) or {}).get("design") or {}
        self.bg = _hex3(p.get("bg", "FFFFFF"))
        self.fg = _hex3(p.get("fg", "111827"))
        self.accent = _hex3(p.get("accent", "2F6FED"))
        self.card = _hex3(p.get("card_bg", "F2F4F7"))
        self.muted = _hex3(p.get("muted", "5B6472"))
        self.light = _is_light(self.bg)
        self.accent2 = _hex3(p["accent2"]) if p.get("accent2") else _mix(self.accent, self.fg, 0.45)
        self.border = _mix(self.card, self.fg, 0.20 if self.light else 0.16)
        self.on_accent = (11, 11, 15) if _is_light(self.accent) else (255, 255, 255)
        self.texture = d.get("texture", "none")
        self.frame = d.get("frame", "none")
        self.image = d.get("image", "plain")
        self.cover = d.get("cover", "plain")
        self.header = d.get("header", "index")
        self.card_style = d.get("card", "soft")
        self.ink = d.get("ink", "none")
        self.piece = (bundles.get(key) or {}).get("piece", "flow")
        self.font = (bundles.get(key) or {}).get("fonts", {}).get("display", "Inter")

    def dark_field(self) -> tuple[int, int, int]:
        """Jasur hero uchun chuqur, qora-yaqin maydon rangi (har doim qorong'i)."""
        cand = _mix(self.fg, (0, 0, 0), 0.12)
        if _lum(cand) > 0.30:
            cand = _mix(self.accent, (0, 0, 0), 0.70)
        if _lum(cand) > 0.30:
            cand = (14, 16, 22)
        return cand

    def title_on_dark(self) -> tuple[int, int, int]:
        """Qorong'i fonda o'qiladigan, lekin vivid accent sarlavha rangi."""
        if _lum(self.accent) < 0.5:
            return _mix(self.accent, (255, 255, 255), 0.5)
        return _mix(self.accent, (255, 255, 255), 0.12)

    def photo_tone(self) -> str:
        return {"sepia": "sepia", "ink": "ink", "duotone": "duotone", "tint": "duotone"}.get(self.image, "duotone")


# ============================================================ fonts
_FONT_DIRS = (
    "/System/Library/Fonts/Supplemental/", "/System/Library/Fonts/", "/Library/Fonts/",
    "/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/truetype/liberation/",
)
# "fayl" yoki "fayl:index" (TTC ichidagi bold yuzni tanlash uchun).
_FONT_MAP = {
    "Source Serif 4": ["Georgia Bold.ttf", "Georgia.ttf", "DejaVuSerif-Bold.ttf"],
    "Lora": ["PTSerif.ttc:1", "PTSerif.ttc", "Georgia Bold.ttf", "DejaVuSerif-Bold.ttf"],
    "Spectral": ["Iowan Old Style.ttc:1", "Charter.ttc:1", "Georgia Bold.ttf"],
    "Alegreya": ["Charter.ttc:1", "PTSerif.ttc:1", "Georgia Bold.ttf"],
    "EB Garamond": ["Cochin.ttc:1", "Hoefler Text.ttc:1", "Baskerville.ttc:1"],
    "Cormorant Garamond": ["Didot.ttc:1", "Hoefler Text.ttc:1", "Baskerville.ttc:1"],
    "Inter": ["HelveticaNeue.ttc:1", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"],
    "IBM Plex Sans": ["Helvetica.ttc:1", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"],
    "Commissioner": ["GillSans.ttc:1", "HelveticaNeue.ttc:1", "Arial Bold.ttf"],
    "Onest": ["HelveticaNeue.ttc:1", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"],
    "Nunito": ["Avenir Next.ttc", "GillSans.ttc:1", "Arial Bold.ttf"],
    "Montserrat": ["Avenir Next.ttc", "Futura.ttc", "Arial Bold.ttf"],
    "Oswald": ["Impact.ttf", "Futura.ttc", "DejaVuSans-Bold.ttf"],
    "Playpen Sans": ["Bradley Hand Bold.ttf", "Chalkboard.ttc:1", "DejaVuSans-Bold.ttf"],
}
_SANS = ["HelveticaNeue.ttc", "Helvetica.ttc", "Arial.ttf", "DejaVuSans.ttf"]
_SANS_BOLD = ["HelveticaNeue.ttc:1", "Arial Bold.ttf", "Helvetica.ttc:1", "DejaVuSans-Bold.ttf"]
_MONO = ["Menlo.ttc", "Andale Mono.ttf", "Courier New.ttf", "Courier.ttc", "DejaVuSansMono.ttf"]


@lru_cache(maxsize=512)
def _load(names: tuple, size: int):
    from PIL import ImageFont
    for base in _FONT_DIRS:
        for spec in names:
            name, _, idx = spec.partition(":")
            try:
                return ImageFont.truetype(base + name, size, index=int(idx) if idx else 0)
            except (OSError, ValueError):
                continue
    return ImageFont.load_default()


def _display_font(pal: "Pal", size: int):
    return _load(tuple(_FONT_MAP.get(pal.font, _SANS_BOLD)), int(size))


def _sans(size: int, bold: bool = False):
    return _load(tuple(_SANS_BOLD if bold else _SANS), int(size))


def _mono(size: int):
    return _load(tuple(_MONO), int(size))


# ============================================================ text utils
def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    words = (text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _fit_font(pal, draw, text, max_w, start, min_size, display=True):
    """Bir qatorga sig'adigan eng katta shrift (ulkan sarlavhalar uchun)."""
    size = start
    while size > min_size:
        f = _display_font(pal, size * SC) if display else _sans(size * SC, True)
        if draw.textlength(text, font=f) <= max_w * SC:
            return f, size
        size -= 3
    return (_display_font(pal, min_size * SC) if display else _sans(min_size * SC, True)), min_size


def _title(dr, pal, text, x, y, w, start, color, *, lh=0.94, maxlines=3, min_size=34):
    """Ulkan sarlavha — avtomatik o'lcham + o'rash."""
    f, size = _fit_font(pal, dr, (text or "")[:40], w, start, min_size)
    lines = _wrap(dr, text, f, int(w * SC))
    if len(lines) > maxlines:
        f, size = _fit_font(pal, dr, text, w, start, min_size)
        lines = _wrap(dr, text, f, int(w * SC))[:maxlines]
    asc = f.getbbox("Ag")[3] / SC
    for i, ln in enumerate(lines[:maxlines]):
        dr.text((x * SC, (y + i * asc * lh) * SC), ln, font=f, fill=color + (255,))
    return y + len(lines[:maxlines]) * asc * lh


def _kicker(dr, text, x, y, color, size=14):
    # so'z o'rtasidan kesilmaydi («…KURS ISHI HIMOYAS» bo'lmasin)
    dr.text((x * SC, y * SC), cut((text or "").upper(), 40, sentence=False), font=_mono(size * SC), fill=color + (255,))


def _plan() -> list[str]:
    return ["Kirish va maqsad", "Asosiy tahlil", "Natija va xulosa"]


# ============================================================ texture ground
def _texture_layer(pal: "Pal"):
    from PIL import Image, ImageDraw
    name = pal.texture
    im = Image.new("RGBA", (W * SC, H * SC), (0, 0, 0, 0))
    if name == "none":
        return im
    dr = ImageDraw.Draw(im)
    fr, fg, fb = pal.fg
    ar, ag, ab = pal.accent
    k = 1.0 if pal.light else 1.35

    def ink(a):
        return (fr, fg, fb, min(255, round(255 * a * k)))

    def acc(a):
        return (ar, ag, ab, min(255, round(255 * a * k)))

    def grid(step, color, width=1, diag=0):
        w = max(1, width * SC)
        if diag == 0:
            for x in range(0, W * SC + 1, step * SC):
                dr.line([(x, 0), (x, H * SC)], fill=color, width=w)
            for y in range(0, H * SC + 1, step * SC):
                dr.line([(0, y), (W * SC, y)], fill=color, width=w)
        else:
            for off in range(-H * SC, W * SC, step * SC):
                dr.line([(off, 0), (off + H * SC * diag, H * SC)], fill=color, width=w)

    if name == "engrave":
        grid(7, ink(0.05), 1, diag=1)
        grid(9, ink(0.03), 1, diag=-1)
    elif name == "canvas":
        grid(6, ink(0.045), 1)
    elif name == "grid":
        grid(48, ink(0.05), 1)
    elif name == "graph":
        grid(24, acc(0.06), 1)
        grid(120, acc(0.12), 1)
    elif name == "blueprint":
        grid(32, ink(0.08), 1)
        grid(160, acc(0.22), 1)
    elif name == "dots":
        for x in range(0, W * SC, 34 * SC):
            for y in range(0, H * SC, 34 * SC):
                dr.ellipse([x, y, x + 3 * SC, y + 3 * SC], fill=ink(0.1))
    elif name == "topo":
        cx, cy = int(W * SC * 0.72), int(H * SC * 0.5)
        for i in range(9):
            r = (70 + i * 92) * SC
            dr.ellipse([cx - r, cy - r * 0.82, cx + r, cy + r * 0.82], outline=ink(0.055), width=SC)
    elif name == "scanline":
        for y in range(0, H * SC, 4 * SC):
            dr.line([(0, y), (W * SC, y)], fill=ink(0.05), width=SC)
    elif name == "notebook":
        r2, g2, b2 = pal.accent2
        grid(24, (r2, g2, b2, 41), 1)
        dr.line([(40 * SC, 0), (40 * SC, H * SC)], fill=acc(0.45), width=2 * SC)
    elif name in ("paper", "plaster", "newsprint", "whiteboard", "chalk", "watercolor", "soft"):
        try:
            noise = Image.effect_noise((W * SC, H * SC), 22).convert("L")
            base = (255, 255, 255) if name == "chalk" else (fr, fg, fb)
            alpha = {"paper": 0.05, "plaster": 0.06, "newsprint": 0.06, "whiteboard": 0.03,
                     "chalk": 0.07, "watercolor": 0.045, "soft": 0.05}[name]
            tint = Image.new("RGBA", (W * SC, H * SC), base + (0,))
            a = int(255 * alpha)
            tint.putalpha(noise.point(lambda v: int(abs(v - 128) / 128 * a)))
            im = Image.alpha_composite(im, tint)
            if name == "newsprint":
                nd = ImageDraw.Draw(im)
                for x in range(0, W * SC, 6 * SC):
                    for y in range(0, H * SC, 6 * SC):
                        nd.ellipse([x + 2 * SC, y + 2 * SC, x + 4 * SC, y + 4 * SC], fill=ink(0.05))
        except Exception:  # noqa: BLE001
            pass
    return im


# ============================================================ piece motif
def _piece_motif(dr, box, pal: "Pal", col, alpha=0.9):
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    c = col + (int(255 * alpha),)
    c2 = pal.accent2 + (int(255 * alpha * 0.75),)
    p = pal.piece

    def L(a, b, w=2):
        dr.line([a, b], fill=c, width=max(1, int(w * SC)))

    if p == "rays":
        for i in range(11):
            ang = -math.pi / 2 + (i - 5) * 0.22
            L((cx, y1), (cx + math.cos(ang) * bw, y1 + math.sin(ang) * bh), 1.6)
    elif p == "constellation":
        import random
        rnd = random.Random(7)
        pts = [(x0 + rnd.random() * bw, y0 + rnd.random() * bh) for _ in range(9)]
        for i in range(len(pts) - 1):
            L(pts[i], pts[i + 1], 1)
        for px, py in pts:
            dr.ellipse([px - 3 * SC, py - 3 * SC, px + 3 * SC, py + 3 * SC], fill=c)
    elif p == "halftone":
        for gx in range(6):
            for gy in range(4):
                px = x0 + bw * (gx + 0.5) / 6
                py = y0 + bh * (gy + 0.5) / 4
                r = (2 + gx * 0.9) * SC
                dr.ellipse([px - r, py - r, px + r, py + r], fill=c)
    elif p == "girih":
        step = bw / 5
        for i in range(6):
            x = x0 + i * step
            L((x, y0), (cx, cy), 1)
            L((x, y1), (cx, cy), 1)
        dr.ellipse([cx - bw * 0.14, cy - bw * 0.14, cx + bw * 0.14, cy + bw * 0.14], outline=c, width=2 * SC)
    elif p == "terrazzo":
        import random
        rnd = random.Random(11)
        for _ in range(16):
            px = x0 + rnd.random() * bw
            py = y0 + rnd.random() * bh
            r = rnd.uniform(3, 9) * SC
            dr.ellipse([px - r, py - r, px + r, py + r], fill=(c if rnd.random() > 0.5 else c2))
    elif p == "strata":
        for i in range(6):
            yy = y0 + bh * (i + 1) / 7
            pts = [(x0 + t / 40 * bw, yy + math.sin(t / 6 + i) * bh * 0.04) for t in range(41)]
            dr.line(pts, fill=(c if i % 2 == 0 else c2), width=max(1, int(1.6 * SC)))
    elif p == "contour":
        for i in range(6):
            r = (bw * 0.1) + i * bw * 0.07
            dr.ellipse([cx - r, cy - r * 0.8, cx + r, cy + r * 0.8], outline=c, width=max(1, int(1.3 * SC)))
    elif p == "bauhaus":
        dr.ellipse([x0 + bw * 0.1, y0 + bh * 0.15, x0 + bw * 0.5, y0 + bh * 0.75], fill=c)
        dr.rectangle([x0 + bw * 0.45, y0 + bh * 0.3, x0 + bw * 0.85, y0 + bh * 0.85], fill=c2)
        L((x0 + bw * 0.1, y1 - bh * 0.1), (x1 - bw * 0.1, y0 + bh * 0.1), 2)
    elif p == "brush":
        for i in range(4):
            yy = y0 + bh * (i + 1) / 5
            dr.line([(x0 + bw * 0.1, yy), (x1 - bw * 0.1, yy + (i - 2) * bh * 0.03)],
                    fill=(c if i % 2 else c2), width=max(2, int((5 - i) * SC)))
    elif p == "aurora":
        for i in range(5):
            yy = y0 + bh * (0.25 + i * 0.12)
            pts = [(x0 + t / 40 * bw, yy + math.sin(t / 7 + i * 1.3) * bh * 0.08) for t in range(41)]
            dr.line(pts, fill=(c if i % 2 == 0 else c2), width=max(1, int(2 * SC)))
    else:  # flow
        pts = [(x0 + t / 50 * bw, cy + math.sin(t / 8) * bh * 0.22) for t in range(51)]
        dr.line(pts, fill=c, width=max(2, int(2.4 * SC)))
        pts2 = [(x0 + t / 50 * bw, cy + math.cos(t / 9) * bh * 0.16) for t in range(51)]
        dr.line(pts2, fill=c2, width=max(1, int(1.8 * SC)))


# ============================================================ full-bleed photo
# Muqova uchun haqiqiy mavzu rasmi (hero). cover_png o'rnatadi; _photo uni motiv o'rniga qo'yadi.
# Karusel preview'ida rasm yo'q — u yerda dizayn motivi ko'rinadi.
_HERO: contextvars.ContextVar = contextvars.ContextVar("cover_hero", default=None)


def _hero_photo(base, rect, pal: "Pal", data: bytes) -> bool:
    """Rasmni panelga cover-crop qilib qo'yadi. To'liq fonda sarlavha o'qilishi uchun qoraytiriladi."""
    from PIL import Image
    try:
        im = Image.open(_io.BytesIO(data))
        im.load()
        im = im.convert("RGB")
    except Exception:  # noqa: BLE001 — o'qib bo'lmaydigan rasm: motiv qoladi
        return False
    x0, y0, x1, y1 = [int(v * SC) for v in rect]
    bw, bh = x1 - x0, y1 - y0
    if bw <= 2 or bh <= 2 or im.width < 64 or im.height < 64:
        return False
    r = max(bw / im.width, bh / im.height)
    im = im.resize((max(bw, int(im.width * r + 1)), max(bh, int(im.height * r + 1))), Image.LANCZOS)
    left, top = (im.width - bw) // 2, int((im.height - bh) * 0.3)
    im = im.crop((left, top, left + bw, top + bh))
    full = bw >= base.width * 0.9 and bh >= base.height * 0.9
    im = Image.blend(im, Image.new("RGB", im.size, pal.dark_field()), 0.52 if full else 0.08)
    base.paste(im, (x0, y0))
    return True


def _photo(base, rect, pal: "Pal", tone: str = "", motif_alpha: float = 0.9):
    """To'liq-bleed "foto" paneli: duotone/sepia/ink gradient + yirik piece motivi + vignette.

    pptx_v2 ham aynan shu PNG panelini baka qiladi (hero rasm topilmasa), shunda
    preview real .pptx ga mos tushadi."""
    from PIL import Image, ImageDraw, ImageFilter
    hero = _HERO.get()
    if hero and _hero_photo(base, rect, pal, hero):
        return
    tone = tone or pal.photo_tone()
    x0, y0, x1, y1 = [int(v * SC) for v in rect]
    bw, bh = x1 - x0, y1 - y0
    if bw <= 2 or bh <= 2:
        return
    if tone == "sepia":
        top = _mix(pal.card, (120, 80, 42), 0.6)
        bot = _mix(pal.fg, (54, 32, 14), 0.5)
        motif = _mix((235, 208, 162), pal.accent, 0.35)
    elif tone == "accent":
        top = _mix(pal.accent, (255, 255, 255), 0.12)
        bot = _mix(pal.accent, (0, 0, 0), 0.45)
        motif = _mix(pal.accent, (255, 255, 255), 0.6)
    elif tone == "ink":
        top = _mix(pal.fg, pal.bg, 0.08)
        bot = pal.fg
        motif = _mix(pal.bg, pal.accent, 0.4)
    else:  # duotone
        top = _mix(pal.accent, pal.bg, 0.30) if pal.light else _mix(pal.accent, pal.fg, 0.30)
        bot = _mix(pal.accent, (0, 0, 0), 0.55)
        motif = _mix(pal.accent, (255, 255, 255), 0.55)
    panel = Image.new("RGB", (bw, bh), top)
    pd = ImageDraw.Draw(panel)
    for yy in range(bh):
        pd.line([(0, yy), (bw, yy)], fill=_mix(top, bot, yy / max(1, bh - 1)))
    _piece_motif(pd, (bw * 0.08, bh * 0.08, bw * 0.92, bh * 0.92), pal, motif, alpha=motif_alpha)
    vig = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(vig).rectangle([0, 0, bw, bh], outline=255, width=int(min(bw, bh) * 0.12))
    panel = Image.composite(Image.new("RGB", (bw, bh), bot), panel, vig.filter(ImageFilter.GaussianBlur(bw * 0.04)))
    base.paste(panel, (x0, y0))


# ============================================================ archetypes
def _statement(dr, base, pal, title, subtitle, agenda, lab):
    """Dark hero: ulkan accent sarlavha + o'ngda to'liq-bleed foto + yirik index."""
    deep = pal.dark_field()
    dr.rectangle([0, 0, W * SC, H * SC], fill=deep + (255,))
    _photo(base, (W * 0.60, 0, W, H), pal)
    dr.text((PAD * SC, (PAD - 24) * SC), lab["index"], font=_display_font(pal, 150 * SC),
            fill=_mix(deep, pal.accent, 0.32) + (255,))
    _kicker(dr, (subtitle or "namuna"), PAD, H * 0.46, _mix(pal.accent, (255, 255, 255), 0.25))
    _title(dr, pal, title, PAD - 4, H * 0.50, W * 0.54, 80, pal.title_on_dark(), maxlines=2, min_size=40)
    dr.rectangle([PAD * SC, (H - 70) * SC, (PAD + 70) * SC, (H - 66) * SC], fill=pal.accent + (255,))
    _kicker(dr, lab["foot"], PAD, H - 56, (188, 190, 196), size=12)


def _editorial(dr, base, pal, title, subtitle, agenda, lab):
    """Light editorial: rule + kicker/index + ulkan serif sarlavha + foto band + reja."""
    dr.rectangle([0, 0, W * SC, H * SC], fill=pal.bg + (255,))
    dr.rectangle([PAD * SC, PAD * SC, (W - PAD) * SC, (PAD + 2) * SC], fill=pal.fg + (255,))
    _kicker(dr, (subtitle or "namuna slayd"), PAD, PAD + 12, pal.muted)
    dr.text(((W - PAD - 80) * SC, (PAD + 10) * SC), lab["count"], font=_mono(14 * SC), fill=pal.accent + (255,))
    _title(dr, pal, title, PAD, PAD + 58, W * 0.50, 72, pal.fg, maxlines=3, min_size=34)
    _photo(base, (W * 0.60, PAD + 52, W, H * 0.74), pal)
    nf = _mono(14 * SC)
    yf = _sans(16 * SC)
    for i, it in enumerate((agenda or _plan())[:3]):
        yy = H - 150 + i * 36
        dr.text((PAD * SC, yy * SC), f"{i + 1:02d}", font=nf, fill=pal.accent + (255,))
        dr.text(((PAD + 34) * SC, yy * SC), cut(it or "", 40, sentence=False), font=yf, fill=pal.fg + (255,))


def _field_split(dr, base, pal, title, subtitle, agenda, lab):
    """Rang-maydon split: chapda to'liq accent maydon + on-accent sarlavha, o'ngda foto."""
    fw = int(W * 0.46)
    dr.rectangle([0, 0, fw * SC, H * SC], fill=pal.accent + (255,))
    _photo(base, (fw, 0, W, H), pal)
    on = pal.on_accent
    _kicker(dr, (subtitle or "namuna"), PAD, PAD + 8, _mix(on, pal.accent, 0.25))
    dr.rectangle([PAD * SC, (PAD + 36) * SC, (PAD + 54) * SC, (PAD + 40) * SC], fill=on + (255,))
    _title(dr, pal, title, PAD, H * 0.40, fw - PAD - 16, 66, on, maxlines=3, min_size=34)
    dr.text((PAD * SC, (H - 54) * SC), lab["foot"], font=_mono(13 * SC),
            fill=_mix(on, pal.accent, 0.3) + (255,))


def _masthead(dr, base, pal, title, subtitle, agenda, lab):
    """Masthead band: tepa 44% accent + ulkan sarlavha, pastda foto + raqam badge."""
    bh = int(H * 0.44)
    dr.rectangle([0, 0, W * SC, bh * SC], fill=pal.accent + (255,))
    _photo(base, (0, bh, W, H), pal)
    on = pal.on_accent
    _kicker(dr, (subtitle or "namuna"), PAD, PAD - 6, _mix(on, pal.accent, 0.25))
    _title(dr, pal, title, PAD, PAD + 16, W - 2 * PAD, 74, on, maxlines=2, min_size=40)
    bw2 = 150
    dr.rectangle([(W - PAD - bw2) * SC, (bh - 44) * SC, (W - PAD) * SC, (bh + 44) * SC], fill=pal.bg + (255,))
    dr.text(((W - PAD - bw2 + 18) * SC, (bh - 34) * SC), lab["badge_num"],
            font=_display_font(pal, 52 * SC), fill=pal.fg + (255,))
    dr.text(((W - PAD - bw2 + 18) * SC, (bh + 20) * SC), lab["badge_txt"], font=_mono(12 * SC), fill=pal.muted + (255,))


def _monument(dr, base, pal, title, subtitle, agenda, lab):
    """Monument center: to'liq-bleed xira foto fon + markazda ulkan sarlavha, ikki rule."""
    dr.rectangle([0, 0, W * SC, H * SC], fill=pal.bg + (255,))
    _photo(base, (0, 0, W, H), pal, motif_alpha=0.6)
    panel = base.crop((int(W * 0.10 * SC), int(H * 0.24 * SC), int(W * 0.90 * SC), int(H * 0.76 * SC)))
    from PIL import Image
    tint = Image.new("RGB", panel.size, pal.bg)
    panel = Image.blend(panel, tint, 0.82)
    base.paste(panel, (int(W * 0.10 * SC), int(H * 0.24 * SC)))
    dr.line([((W / 2 - 42) * SC, (H * 0.30) * SC), ((W / 2 + 42) * SC, (H * 0.30) * SC)],
            fill=pal.accent + (255,), width=3 * SC)
    f, size = _fit_font(pal, dr, (title or "")[:30], W * 0.70, 62, 36)
    lines = _wrap(dr, title, f, int(W * 0.68 * SC))[:2]
    asc = f.getbbox("Ag")[3] / SC
    y = H * 0.37
    for ln in lines:
        tw = dr.textlength(ln, font=f)
        dr.text(((W / 2) * SC - tw / 2, y * SC), ln, font=f, fill=pal.fg + (255,))
        y += asc * 0.98
    sf = _sans(17 * SC)
    sub = cut(subtitle or "", 48, sentence=False)
    tw = dr.textlength(sub, font=sf)
    dr.text(((W / 2) * SC - tw / 2, (y + 10) * SC), sub, font=sf, fill=pal.muted + (255,))
    _kicker(dr, lab["mono_tag"], W / 2 - 40, H * 0.68, pal.accent, size=12)


def _poster(dr, base, pal, title, subtitle, agenda, lab):
    """Poster: ulkan sarlavha tepada + katta watermark index + pastki-o'ngda foto."""
    dr.rectangle([0, 0, W * SC, H * SC], fill=pal.bg + (255,))
    dr.text(((W - 300) * SC, (H - 300) * SC), lab["index"], font=_display_font(pal, 230 * SC),
            fill=_mix(pal.bg, pal.fg, 0.08) + (255,))
    _photo(base, (W * 0.52, H * 0.46, W, H), pal)
    dr.rectangle([PAD * SC, (PAD + 6) * SC, (PAD + 120) * SC, (PAD + 14) * SC], fill=pal.accent + (255,))
    _title(dr, pal, title, PAD, PAD + 28, W * 0.72, 94, pal.fg, maxlines=2, min_size=44)
    _kicker(dr, (subtitle or ""), PAD, H * 0.42, pal.muted)
    dr.text((PAD * SC, (H - 52) * SC), lab["foot"], font=_mono(13 * SC), fill=pal.muted + (255,))


# cover gen -> arxetip
_ARCH = {
    "dark_panel": _statement, "spot": _statement,
    "editorial": _editorial,
    "split": _field_split, "panel": _field_split,
    "band": _masthead,
    "center": _monument,
    "poster": _poster, "plain": _poster,
}
# qaysi arxetiplar ustiga tekstura/ramka yarashadi (light paper covers)
_PAPER_ARCH = {_editorial, _monument, _poster}


# ============================================================ frame (paper covers)
def _frame_layer(dr, pal: "Pal"):
    style = pal.frame
    if style == "none":
        return
    col = _mix(pal.bg, pal.fg, 0.2) + (255,)
    s = SC
    if style == "rule":
        dr.line([(56 * s, 40 * s), ((W - 56) * s, 40 * s)], fill=col, width=max(1, int(1.1 * s)))
    elif style in ("board", "wood"):
        rim, edge = ((185, 190, 196), (142, 148, 155)) if style == "board" else ((122, 86, 52), (90, 62, 37))
        dr.rectangle([7 * s, 7 * s, (W - 7) * s, (H - 7) * s], outline=rim + (255,), width=int(10 * s))
        dr.rectangle([14 * s, 14 * s, (W - 14) * s, (H - 14) * s], outline=edge + (255,), width=max(1, int(s)))
    elif style == "inset":
        dr.rounded_rectangle([30 * s, 30 * s, (W - 30) * s, (H - 30) * s], radius=4 * s, outline=col, width=max(1, int(s)))
    else:  # double
        dr.rectangle([26 * s, 26 * s, (W - 26) * s, (H - 26) * s], outline=col, width=max(1, int(s)))
        dr.rectangle([32 * s, 32 * s, (W - 32) * s, (H - 32) * s],
                     outline=_mix(pal.bg, pal.fg, 0.1) + (255,), width=max(1, int(0.8 * s)))


# ============================================================ compose
def archetype_of(key: str):
    """Shu bundle qaysi cover arxetipiga tushishini qaytaradi (pptx_v2 ham ishlatadi)."""
    return _ARCH.get((bundles.get(key) or {}).get("design", {}).get("cover", "plain"), _poster)


_PREVIEW_LAB = {"index": "01", "count": "01 / 26", "badge_num": "26", "badge_txt": "DIZAYN",
                "foot": "OsonSlayd · 26 dizayn", "mono_tag": "OsonSlayd"}


def _compose(key: str, title: str, subtitle: str, agenda, lab: dict):
    """Muqovani to'liq-o'lchamda (W*SC × H*SC) chizadi — preview ham, pptx ham shuni ishlatadi."""
    from PIL import Image, ImageDraw
    pal = Pal(key)
    fn = archetype_of(key)
    base = Image.new("RGB", (W * SC, H * SC), pal.bg)
    if fn in _PAPER_ARCH and pal.texture != "none":
        base = Image.alpha_composite(base.convert("RGBA"), _texture_layer(pal)).convert("RGB")
    dr = ImageDraw.Draw(base, "RGBA")
    fn(dr, base, pal, title or "Taqdimot", subtitle or "", agenda, lab)
    if fn in _PAPER_ARCH:
        _frame_layer(dr, pal)
    return base


def motif_png(key: str, variant: int = 0, w: int = 1200, h: int = 900) -> bytes:
    """Rasm topilmagan slayd uchun dizaynga mos vizual (JPEG): dizaynning o'z rangi va motivi
    (rays, girih, strata…) — bo'sh oq joy emas. `variant` ohangni almashtiradi (ketma-ket slaydlar
    bir xil ko'rinmasin). pptx_v2 uni oddiy rasm kabi o'ng ustunga yoki rasm joyiga qo'yadi."""
    import io
    from PIL import Image
    pal = Pal(key if bundles.get(key) else DEFAULT_KEY)
    tones = [pal.photo_tone(), "accent", "duotone", "ink"]
    base = Image.new("RGB", (w * SC, h * SC), pal.bg)
    _photo(base, (0, 0, w, h), pal, tones[variant % len(tones)])
    buf = io.BytesIO()
    base.resize((w, h), Image.LANCZOS).save(buf, "JPEG", quality=86)
    return buf.getvalue()


def cover_png(key: str, title: str, subtitle: str = "", agenda=None, total: int | None = None,
              image: bytes | None = None) -> bytes:
    """Real .pptx muqovasi uchun PNG (1920×1080) — karusel preview'i bilan AYNAN bir renderer.

    Shu funksiyani pptx_v2 muqova slaydiga to'liq-bleed rasm sifatida qo'yadi, demak
    mijoz karuselda ko'rgan dizayn va yuklab olgan fayl muqovasi bir xil bo'ladi."""
    import io
    b = bundles.get(key) or {}
    if b.get("direction"):
        # Professional tarif: AI art-direktor yo'nalishi — o'z muqova kompozitsiyasi (bot/procover.py)
        from . import procover
        return procover.cover_png(b, title, subtitle, agenda, total, image=image)
    n = int(total or 0)
    lab = {"index": "01",
           "count": f"01 / {n:02d}" if n else "01",
           "badge_num": f"{n:02d}" if n else "01",
           "badge_txt": "SLAYD",
           # pastki satr kichik sarlavhani takrorlamaydi (u yuqorida kicker sifatida bor)
           "foot": f"Taqdimot · {n} slayd" if n else "Taqdimot",
           "mono_tag": "Taqdimot"}
    buf = io.BytesIO()
    token = _HERO.set(image)
    try:
        _compose(key if bundles.is_known(key) else DEFAULT_KEY, title, subtitle, agenda, lab).save(buf, "PNG")
    finally:
        _HERO.reset(token)
    return buf.getvalue()


def _render_preview(key: str, path: Path) -> None:
    from PIL import Image
    b = bundles.get(key) or {}
    img = _compose(key, b.get("name", "Dizayn"), b.get("blurb") or "", _plan(), _PREVIEW_LAB)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    img.resize((W, H), Image.LANCZOS).save(tmp, "PNG")
    os.replace(tmp, path)          # atomik: parallel o'quvchi chala faylni ko'rmaydi


# ============================================================ cache + public
def _clean_stale() -> None:
    try:
        for f in PREVIEW_DIR.glob("*.png"):
            if not f.name.endswith(f"@{RENDER_VERSION}.png"):
                f.unlink(missing_ok=True)
    except OSError:
        pass


_CLEANED = False


def preview_path(key: str) -> Path:
    global _CLEANED
    if not _CLEANED:
        _clean_stale()
        _CLEANED = True
    bid = key if bundles.is_known(key) else DEFAULT_KEY
    path = PREVIEW_DIR / f"{bid}@{RENDER_VERSION}.png"
    if not path.exists():
        try:
            _render_preview(bid, path)
        except Exception:  # noqa: BLE001
            log.exception("namuna rasm yaratilmadi: %s", bid)
    return path


def preview_bytes(key: str) -> bytes | None:
    try:
        return preview_path(key).read_bytes()
    except OSError:
        return None


_ASSET_PREVIEWS = Path(__file__).resolve().parent / "assets" / "previews"


def strip_bytes(key: str) -> bytes | None:
    """Tanlash oynasidagi namuna: haqiqiy fayldan muqova + 3 ichki slayd (tools/deck_review/oddiy_previews.py,
    Keynote'da oldindan chizilgan). Lenta yo'q bo'lsa — eski sintetik muqova."""
    bid = key if bundles.is_known(key) else DEFAULT_KEY
    try:
        return (_ASSET_PREVIEWS / f"oddiy-{bid}.jpg").read_bytes()
    except OSError:
        return preview_bytes(bid)
