"""Taqdimot dizaynlari karuseli — 26 mavzuga mos bundle ustida.

Har bir dizayn `bundles` registridan keladi (palitra + shrift pari + `design`
genlari). Karusel preview'i endi shunchaki qayta ranglangan bir xil shablon
EMAS: har bundle o'z genlari bo'yicha HAQIQIY namuna muqova slayd sifatida
chiziladi — cover uslubi, frame, texture foni, header/card urg'usi, display
shriftga mos tipografika va `image` genига mos stilizatsiyalangan rasm bloki
(sepia/duotone/tint/ink) + `piece` bezak motivi. Natija pptx_build.build(...)
beradigan real .pptx ko'rinishiga mos keladi.

Preview'lar `data/previews/<id>@<VER>.png` da keshlanadi; VER o'zgarsa eski
fayllar avtomatik tozalanadi.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from . import bundles, config

log = logging.getLogger("buyurtma.designs")

PREVIEW_DIR = config.DATA_DIR / "previews"
PREVIEW_DIR.mkdir(exist_ok=True)

DEFAULT_KEY = "minimal"

# Preview render uslubi o'zgarganda bu raqamni oshiring — eski keshlar tozalanadi.
RENDER_VERSION = 3

# 16:9 kanvas. Superselektsiya (sc) ingichka chiziqlarni tiniq qiladi.
W, H = 960, 540
SC = 2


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
    """Bundle palitra + genlaridan hosilangan ranglar (pptx_v2.Theme yengil varianti)."""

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
        # genlar
        self.texture = d.get("texture", "none")
        self.frame = d.get("frame", "none")
        self.image = d.get("image", "plain")
        self.cover = d.get("cover", "plain")
        self.header = d.get("header", "index")
        self.card_style = d.get("card", "soft")
        self.ink = d.get("ink", "none")
        self.piece = (bundles.get(key) or {}).get("piece", "flow")
        self.font = (bundles.get(key) or {}).get("fonts", {}).get("display", "Inter")


# ============================================================ fonts
_FONT_DIRS = (
    "/System/Library/Fonts/Supplemental/",
    "/System/Library/Fonts/",
    "/Library/Fonts/",
    "/usr/share/fonts/truetype/dejavu/",
    "/usr/share/fonts/truetype/liberation/",
)

# Bundle display shrifti -> xarakteriga mos haqiqiy shrift fayllari (birinchi topilgani).
_FONT_MAP = {
    "Source Serif 4": ["Georgia Bold.ttf", "Georgia.ttf", "DejaVuSerif-Bold.ttf"],
    "Lora": ["PTSerif.ttc", "Georgia.ttf", "DejaVuSerif.ttf"],
    "Spectral": ["Iowan Old Style.ttc", "Charter.ttc", "Georgia.ttf"],
    "Alegreya": ["Charter.ttc", "PTSerif.ttc", "Georgia.ttf"],
    "EB Garamond": ["Cochin.ttc", "Hoefler Text.ttc", "Baskerville.ttc"],
    "Cormorant Garamond": ["Didot.ttc", "Hoefler Text.ttc", "Baskerville.ttc"],
    "Inter": ["HelveticaNeue.ttc", "Helvetica.ttc", "DejaVuSans-Bold.ttf"],
    "IBM Plex Sans": ["Helvetica.ttc", "HelveticaNeue.ttc", "DejaVuSans.ttf"],
    "Commissioner": ["GillSans.ttc", "HelveticaNeue.ttc", "DejaVuSans.ttf"],
    "Onest": ["HelveticaNeue.ttc", "Helvetica.ttc", "DejaVuSans.ttf"],
    "Nunito": ["GillSans.ttc", "HelveticaNeue.ttc", "DejaVuSans.ttf"],
    "Montserrat": ["Futura.ttc", "GillSans.ttc", "DejaVuSans-Bold.ttf"],
    "Oswald": ["Impact.ttf", "Futura.ttc", "DejaVuSans-Bold.ttf"],
    "Playpen Sans": ["Bradley Hand Bold.ttf", "Chalkboard.ttc", "DejaVuSans.ttf"],
}
_SANS = ["HelveticaNeue.ttc", "Helvetica.ttc", "Arial.ttf", "DejaVuSans.ttf"]
_SANS_BOLD = ["Arial Bold.ttf", "HelveticaNeue.ttc", "Helvetica.ttc", "DejaVuSans-Bold.ttf"]
_MONO = ["Menlo.ttc", "Andale Mono.ttf", "Courier New.ttf", "Courier.ttc", "DejaVuSansMono.ttf"]


@lru_cache(maxsize=256)
def _load(names: tuple, size: int):
    from PIL import ImageFont
    for base in _FONT_DIRS:
        for name in names:
            try:
                return ImageFont.truetype(base + name, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _display_font(pal: "Pal", size: int):
    return _load(tuple(_FONT_MAP.get(pal.font, _SANS_BOLD)), size)


def _sans(size: int, bold: bool = False):
    return _load(tuple(_SANS_BOLD if bold else _SANS), size)


def _mono(size: int):
    return _load(tuple(_MONO), size)


def _is_serif(pal: "Pal") -> bool:
    return pal.font in ("Source Serif 4", "Lora", "Spectral", "Alegreya", "EB Garamond", "Cormorant Garamond")


def _is_hand(pal: "Pal") -> bool:
    return pal.font == "Playpen Sans"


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


def _text(draw, xy, text, font, fill, *, max_w=None, anchor="la"):
    draw.text(xy, text, font=font, fill=fill, anchor=anchor)


# ============================================================ texture ground
def _texture_layer(pal: "Pal"):
    """design.texture ni yarim-shaffof qatlam sifatida chizadi (pptx_v2 _texture_png yengil varianti)."""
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
            gap = step * SC
            for off in range(-H * SC, W * SC, gap):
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
    """design piece bezak motivini rasm bloki ichiga chizadi (soddalashtirilgan vektor)."""
    import math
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
        for _ in range(14):
            px = x0 + rnd.random() * bw
            py = y0 + rnd.random() * bh
            r = rnd.uniform(3, 9) * SC
            dr.ellipse([px - r, py - r, px + r, py + r], fill=(c if rnd.random() > 0.5 else c2))
    elif p == "strata":
        for i in range(6):
            yy = y0 + bh * (i + 1) / 7
            amp = bh * 0.04
            pts = [(x0 + t / 40 * bw, yy + math.sin(t / 6 + i) * amp) for t in range(41)]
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


# ============================================================ image block
def _image_block(dr, box, pal: "Pal"):
    """design.image genига mos stilizatsiyalangan "foto" bloki (X qutisi o'rniga).

    Treatment tonlari pptx_v2 _treat_image mantig'iga mos: sepia/duotone/tint/ink/plain.
    Ichida piece motivi chiziladi — shunda blok real rasmdek, lekin dizaynni ko'rsatadi."""
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = [int(v * SC) for v in box]
    bw, bh = x1 - x0, y1 - y0
    if bw <= 0 or bh <= 0:
        return
    treat = pal.image

    # tonal juftlik (yuqori -> past gradient)
    if treat == "sepia":
        top = _mix(pal.card, (112, 74, 38), 0.55)
        bot = _mix(pal.fg, (60, 38, 18), 0.4)
        motif = _mix((232, 205, 160), pal.accent, 0.3)
    elif treat == "duotone":
        top = _mix(pal.accent, pal.bg, 0.30) if pal.light else _mix(pal.accent, pal.fg, 0.25)
        bot = _mix(pal.accent, pal.fg, 0.55) if pal.light else pal.bg
        motif = pal.bg if pal.light else _mix(pal.accent, pal.bg, 0.6)
    elif treat == "tint":
        top = _mix(pal.card, pal.accent, 0.14)
        bot = _mix(pal.muted, pal.fg, 0.30)
        motif = pal.accent
    elif treat == "ink":
        top = pal.bg
        bot = _mix(pal.bg, pal.fg, 0.12)
        motif = pal.fg
    else:  # plain
        top = pal.card
        bot = _mix(pal.card, pal.bg, 0.55)
        motif = _mix(pal.accent, pal.card, 0.35)

    panel = Image.new("RGB", (bw, bh), top)
    pd = ImageDraw.Draw(panel)
    for yy in range(bh):
        t = yy / max(1, bh - 1)
        pd.line([(0, yy), (bw, yy)], fill=_mix(top, bot, t))
    # motif
    _piece_motif(pd, (0, 0, bw, bh), pal, motif, alpha=0.85 if treat != "ink" else 0.6)

    # yumaloq burchak maskasi (card uslubiga qarab radius)
    rad = {"soft": 18, "outline": 10, "accent_top": 14, "numbered": 14, "sketch": 6}.get(pal.card_style, 16) * SC
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=rad, fill=255)
    dr._image.paste(panel, (x0, y0), mask)  # type: ignore[attr-defined]

    # frame / card urg'usi
    if pal.card_style == "accent_top":
        dr.rounded_rectangle([x0, y0, x1, y0 + 6 * SC], radius=rad, fill=pal.accent + (255,))
    outline = pal.accent if treat in ("plain",) else _mix(pal.fg, pal.bg, 0.25)
    dr.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=rad, outline=outline + (210,),
                         width=max(1, int((1.4 if pal.card_style == "outline" else 1) * SC)))


# ============================================================ frame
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
        dr.rounded_rectangle([30 * s, 30 * s, (W - 30) * s, (H - 30) * s], radius=4 * s,
                             outline=col, width=max(1, int(s)))
    else:  # double
        dr.rectangle([26 * s, 26 * s, (W - 26) * s, (H - 26) * s], outline=col, width=max(1, int(s)))
        inner = _mix(pal.bg, pal.fg, 0.1) + (255,)
        dr.rectangle([32 * s, 32 * s, (W - 32) * s, (H - 32) * s], outline=inner, width=max(1, int(0.8 * s)))


# ============================================================ cover layouts
def _agenda(dr, pal: "Pal", items, x, y, step=52):
    """Reja qatorlari — header genига qarab raqam/eyebrow/rail uslubida."""
    num_font = _mono(int(15 * SC))
    body_font = _sans(int(16 * SC))
    for i, it in enumerate(items[:3]):
        yy = y + i * step
        if pal.header == "rail":
            dr.rectangle([(x - 14) * SC, yy * SC, (x - 10) * SC, (yy + 30) * SC], fill=pal.accent + (255,))
        if pal.header in ("eyebrow", "split"):
            _text(dr, ((x) * SC, yy * SC), f"{i + 1:02d}", num_font, pal.accent + (255,))
            tx = x + 34
        else:
            dr.ellipse([x * SC, yy * SC, (x + 24) * SC, (yy + 24) * SC], fill=pal.accent + (255,))
            _text(dr, ((x + 7) * SC, (yy + 3) * SC), f"{i + 1}", _mono(int(14 * SC)), pal.on_accent + (255,))
            tx = x + 36
        _text(dr, (tx * SC, (yy + 1) * SC), it, body_font, pal.fg + (255,))


def _draw_cover(dr, pal: "Pal", name: str, blurb: str):
    """Muqova slaydini cover genига qarab chizadi (pptx_v2 title_slide'ga mos)."""
    cover = pal.cover
    title = name
    sub = (blurb or "Taqdimot dizayni")[:46]
    meta_line = "Namuna slayd · OsonSlayd"
    count = f"26 {''}dizayn"
    acc = pal.accent + (255,)
    fg = pal.fg + (255,)
    muted = pal.muted + (255,)
    big = _display_font(pal, int(58 * SC))
    med = _display_font(pal, int(44 * SC))
    sub_font = _sans(int(19 * SC))
    meta_font = _sans(int(14 * SC))
    cnt_font = _mono(int(15 * SC))

    def title_block(x, y, w, font, color=fg, center=False, light_on_dark=False):
        lines = _wrap(dr, title, font, int(w * SC))[:2]
        asc = font.getbbox("Ag")[3]
        for i, ln in enumerate(lines):
            if center:
                tw = dr.textlength(ln, font=font)
                dr.text(((x + w / 2) * SC - tw / 2, (y + i * (asc / SC + 6)) * SC), ln, font=font, fill=color)
            else:
                dr.text((x * SC, (y + i * (asc / SC + 6)) * SC), ln, font=font, fill=color)
        return y + len(lines) * (asc / SC + 6)

    # --- cover branches ---
    if cover == "dark_panel":
        deep = _mix(pal.accent, (0, 0, 0), 0.62)
        pw = int(W * 0.52)
        dr.rectangle([0, 0, pw * SC, H * SC], fill=deep + (255,))
        yb = title_block(44, 150, 0.40 * W, big, color=(255, 255, 255, 255))
        dr.rectangle([44 * SC, (yb + 14) * SC, (44 + 70) * SC, (yb + 19) * SC], fill=acc)
        _text(dr, (44 * SC, (yb + 34) * SC), sub, sub_font, (219, 219, 219, 255), max_w=int((0.40 * W) * SC))
        _image_block(dr, (pw + 28, 120, W - 44, H - 90), pal)
        _text(dr, ((pw + 40) * SC, (H - 54) * SC), meta_line, meta_font, muted)
        return
    if cover == "split":
        bw = int(W * 0.38)
        _image_block(dr, (0, 0, bw, H), pal)
        x = bw + 56
        yb = title_block(x, 170, W - x - 44, med)
        _text(dr, (x * SC, (yb + 18) * SC), sub, sub_font, muted)
        _text(dr, (x * SC, (H - 54) * SC), meta_line, meta_font, muted)
        _text(dr, ((W - 150) * SC, (H - 54) * SC), count, cnt_font, muted)
        return
    if cover == "band":
        bh = 150
        dr.rectangle([0, 0, W * SC, bh * SC], fill=acc)
        title_block(48, 40, W - 96, med, color=pal.on_accent + (255,))
        _image_block(dr, (W * 0.52, bh + 26, W - 44, H - 44), pal)
        _agenda(dr, pal, _plan_items(), 56, bh + 50)
        _text(dr, ((W - 150) * SC, (H - 46) * SC), count, cnt_font, muted)
        return
    if cover == "poster":
        dr.rectangle([48 * SC, 60 * SC, (48 + 120) * SC, 68 * SC], fill=acc)
        yb = title_block(48, 92, W - 96, _display_font(pal, int(66 * SC)))
        _text(dr, (48 * SC, (yb + 16) * SC), sub, sub_font, muted)
        _image_block(dr, (W * 0.5, H * 0.52, W - 44, H - 44), pal)
        _text(dr, (48 * SC, (H - 46) * SC), meta_line, meta_font, muted)
        return
    if cover == "editorial":
        dr.rectangle([48 * SC, 48 * SC, (W - 48) * SC, 50 * SC], fill=fg)
        _text(dr, (48 * SC, 62 * SC), meta_line, meta_font, muted)
        _text(dr, ((W - 190) * SC, 62 * SC), count, cnt_font, acc)
        yb = title_block(48, 150, W * 0.56, _display_font(pal, int(60 * SC)))
        _text(dr, (48 * SC, (yb + 16) * SC), sub, sub_font, muted)
        _image_block(dr, (W * 0.60, 150, W - 48, H - 130), pal)
        _agenda(dr, pal, _plan_items(), 56, H - 160, step=44)
        return
    if cover == "spot":
        _image_block(dr, (0, 0, W, H), pal)
        # markazda och panel + sarlavha
        dr.rounded_rectangle([W * 0.14 * SC, H * 0.30 * SC, W * 0.86 * SC, H * 0.72 * SC],
                             radius=20 * SC, fill=pal.bg + (235,))
        yb = title_block(W * 0.14 + 20, H * 0.36, W * 0.72 - 40, med, center=True)
        dr.rectangle([(W / 2 - 36) * SC, (yb + 10) * SC, (W / 2 + 36) * SC, (yb + 14) * SC], fill=acc)
        tw = dr.textlength(sub, font=sub_font)
        dr.text(((W / 2) * SC - tw / 2, (yb + 26) * SC), sub, font=sub_font, fill=muted)
        return
    if cover == "center":
        if pal.ink == "none":
            dr.rectangle([(W / 2 - 60) * SC, 150 * SC, (W / 2 + 60) * SC, 152 * SC], fill=acc)
        yb = title_block(W * 0.14, 180, W * 0.72, med, center=True)
        dr.rectangle([(W / 2 - 60) * SC, (yb + 12) * SC, (W / 2 + 60) * SC, (yb + 15) * SC], fill=acc)
        tw = dr.textlength(sub, font=sub_font)
        dr.text(((W / 2) * SC - tw / 2, (yb + 28) * SC), sub, font=sub_font, fill=muted)
        _image_block(dr, (W * 0.30, yb + 68, W * 0.70, H - 56), pal)
        return
    if cover == "panel":
        dr.rectangle([0, 0, 10 * SC, H * SC], fill=acc)
        yb = title_block(48, 120, W * 0.52, big)
        dr.rectangle([48 * SC, (yb + 14) * SC, (48 + 64) * SC, (yb + 19) * SC], fill=acc)
        _text(dr, (48 * SC, (yb + 34) * SC), sub, sub_font, muted)
        _image_block(dr, (W * 0.56, 110, W - 44, H - 70), pal)
        _agenda(dr, pal, _plan_items(), 56, yb + 78)
        return
    # plain (default)
    if pal.ink == "none":
        dr.rectangle([48 * SC, 130 * SC, (48 + 64) * SC, 134 * SC], fill=acc)
    yb = title_block(48, 148, W * 0.54, big)
    if pal.ink != "none":
        dr.rectangle([48 * SC, (yb + 10) * SC, min((48 + 320), W * 0.54 + 48) * SC, (yb + 13) * SC], fill=acc)
    _text(dr, (48 * SC, (yb + 22) * SC), sub, sub_font, muted)
    _image_block(dr, (W * 0.58, 130, W - 44, H - 60), pal)
    _agenda(dr, pal, _plan_items(), 56, yb + 70)
    _text(dr, ((W - 150) * SC, (H - 46) * SC), count, cnt_font, muted)


def _plan_items() -> list[str]:
    return ["Kirish va maqsad", "Asosiy tahlil", "Xulosa"]


# ============================================================ compose
def _render_preview(key: str, path: Path) -> None:
    from PIL import Image, ImageDraw
    pal = Pal(key)
    base = Image.new("RGBA", (W * SC, H * SC), pal.bg + (255,))
    # 1) texture ground
    base = Image.alpha_composite(base, _texture_layer(pal))
    dr = ImageDraw.Draw(base)
    dr._image = base  # type: ignore[attr-defined]  # _image_block paste uchun
    # 2) cover (sarlavha + rasm bloki + reja)
    b = bundles.get(key) or {}
    _draw_cover(dr, pal, b.get("name", "Dizayn"), b.get("blurb") or "")
    # 3) frame
    _frame_layer(dr, pal)
    # downscale -> tiniq
    out = base.convert("RGB").resize((W, H), Image.LANCZOS)
    out.save(path, "PNG")


# ============================================================ cache + public
def _clean_stale() -> None:
    """Joriy RENDER_VERSION'ga mos kelmaydigan eski preview fayllarini o'chiradi."""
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
