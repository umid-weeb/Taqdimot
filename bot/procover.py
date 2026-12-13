"""Professional tarif muqovalari — har art-direction yo'nalishiga o'z kompozitsiyasi.

Karusel namunasi ham, .pptx muqovasi ham shu renderer (designs.cover_png yo'naltiradi),
shuning uchun mijoz tanlagan ko'rinish = fayldagi muqova. Shriftlar repo ichida
(assets/fonts, OFL) — AWS'da ham aynan shunday chiqadi. Bezak sharlar, gradient yozuvlar,
«26 dizayn» nishonlari yo'q: tipografika, panjara, haqiqiy rasm va bo'sh joy.
"""
from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from . import bundles
from .textcut import cut

W, H = 1920, 1080
FONTS = Path(__file__).resolve().parent / "assets" / "fonts"
RGB = tuple[int, int, int]

_BOLDER = {"Barlow-Regular.ttf": "Barlow-SemiBold.ttf", "FiraSans-Regular.ttf": "FiraSans-SemiBold.ttf",
           "IBMPlexMono-Regular.ttf": "IBMPlexMono-Medium.ttf"}


@lru_cache(maxsize=256)
def _font(name: str, size: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(str(FONTS / name), int(size))
    except OSError:
        from .designs import _sans
        return _sans(int(size), True)


def _c(h: str) -> RGB:
    h = (h or "000000").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _wrap(dr, text: str, font, max_w: float) -> list[str]:
    lines, cur = [], ""
    for w in (text or "").split():
        t = f"{cur} {w}".strip()
        if dr.textlength(t, font=font) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _clip(dr, lines: list[str], font, max_w: float, n: int) -> list[str]:
    """n qatordan oshsa — so'z chegarasida to'xtaydi, «…» qo'yilmaydi."""
    return lines[:n]


def _fit_lines(dr, text: str, font, w: float, n: int, lh: float):
    """Shu balandlikka (n qator) sig'adigan shrift: avval 72 % gacha kichrayadi, keyin oxirgi jumlalar
    tashlanadi; baribir sig'masa so'z chegarasida to'xtaydi. Hech qachon «…» va yarim so'z emas."""
    import re as _re
    from PIL import ImageFont
    height = n * font.size * lh
    path, size0 = getattr(font, "path", ""), font.size
    f, size = font, font.size
    while True:
        allowed = max(1, int(height // (size * lh) + 1e-6))
        lines = _wrap(dr, text, f, w)
        if len(lines) <= allowed:
            return f, lines
        if not path or size <= size0 * 0.72:
            break
        size -= 2
        f = ImageFont.truetype(path, size)
    parts = _re.split(r"(?<=[.!?])\s+", (text or "").strip())
    while len(parts) > 1:
        parts.pop()
        lines = _wrap(dr, " ".join(parts), f, w)
        if len(lines) <= allowed:
            return f, lines
    return f, [ln.rstrip(" ,;:-–—") for ln in lines[:allowed]]


def _fit(dr, text: str, fname: str, w: float, start: int, minimum: int, lines: int):
    size = start
    while size > minimum:
        f = _font(fname, size)
        if len(_wrap(dr, text, f, w)) <= lines and all(dr.textlength(x, font=f) <= w for x in _wrap(dr, text, f, w)):
            return f
        size -= 4
    return _font(fname, minimum)


def _block(dr, x, y, w, text, font, fill, *, lh=1.2, n=4, align="left") -> float:
    font, lines = _fit_lines(dr, text, font, w, n, lh)
    step = font.size * lh
    for i, ln in enumerate(lines):
        tx = x if align == "left" else x + (w - dr.textlength(ln, font=font)) / 2
        dr.text((tx, y + i * step), ln, font=font, fill=fill)
    return y + len(lines) * step


def _tracked(dr, xy, text: str, font, fill, track: float = 4, align: str = "left", width: float = 0) -> float:
    total = sum(dr.textlength(ch, font=font) + track for ch in text) - track
    x, y = xy
    if align == "center":
        x += (width - total) / 2
    elif align == "right":
        x += width - total
    for ch in text:
        dr.text((x, y), ch, font=font, fill=fill)
        x += dr.textlength(ch, font=font) + track
    return total


def _photo(data: bytes | None, w: int, h: int, treat: str, ink: RGB, accent: RGB, paper: RGB):
    """Rasmni proporsiyasini saqlab kesadi (yuqori qism saqlanadi) va yo'nalish tusiga keltiradi."""
    if not data:
        return None
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(data))
        im.draft("RGB", (w * 2, h * 2))
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            base = Image.new("RGBA", im.size, paper + (255,))
            im = Image.alpha_composite(base, im)
        im = im.convert("RGB")
    except Exception:  # noqa: BLE001 — o'qilmaydigan rasm: kompozitsiya rasmsiz
        return None
    if im.width < 200 or im.height < 150:
        return None
    im = ImageOps.fit(im, (w, h), Image.LANCZOS, centering=(0.5, 0.32))
    if treat == "duotone":
        # soya = to'qroq rang, yorug' = ochroq rang (qorong'i yo'nalishda ham to'g'ri)
        lo, hi = sorted((ink, paper), key=lambda c: sum(c))
        g = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1)
        im = Image.blend(im, ImageOps.colorize(g, lo, _mix(hi, accent, 0.25)), 0.5)
    elif treat == "sepia":
        g = ImageOps.grayscale(im)
        im = Image.blend(im, ImageOps.colorize(g, (44, 32, 20), (238, 224, 198)), 0.7)
    elif treat == "ink":
        im = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1).convert("RGB")
    elif treat == "tint":
        im = Image.blend(im, Image.new("RGB", im.size, accent), 0.12)
    return im


class _Ctx:
    def __init__(self, b: dict, title: str, subtitle: str, agenda, total, image):
        from PIL import Image, ImageDraw
        p = bundles.palette(b.get("id", "")) or b.get("palette") or {}
        self.bg, self.ink, self.muted = _c(p.get("bg")), _c(p.get("fg")), _c(p.get("muted"))
        self.surface, self.accent, self.accent2 = _c(p.get("card_bg")), _c(p.get("accent")), _c(p.get("accent2"))
        f = b.get("fonts") or {}
        self.tf, self.bf = f.get("display", "DMSerifDisplay-Regular.ttf"), f.get("sans", "Barlow-Regular.ttf")
        self.bfb = _BOLDER.get(self.bf, self.bf)
        self.treat = (b.get("design") or {}).get("image", "plain")
        self.title = (title or "Taqdimot").strip()
        sub = (subtitle or "").strip()
        self.sub_full = sub
        # qisqa subtitle — yuqoridagi kicker bo'ladi (pastda takrorlanmaydi); uzuni — pastda matn
        if sub and len(sub) <= 38:
            self.kicker, self.subtitle = sub.upper(), ""
        else:
            self.kicker, self.subtitle = "TAQDIMOT", sub
        self.agenda = [str(a).strip() for a in (agenda or []) if str(a).strip()][:3]
        self.n = int(total or 0)
        self.count = f"{self.n} SLAYD" if self.n else "TAQDIMOT"
        self.image = image
        self.img = Image.new("RGB", (W, H), self.bg)
        self.dr = ImageDraw.Draw(self.img, "RGBA")

    def photo(self, w, h):
        return _photo(self.image, int(w), int(h), self.treat, self.ink, self.accent, self.bg)


# ------------------------------------------------------------ kompozitsiyalar
def _editorial(c: _Ctx):
    dr = c.dr
    x = 120
    _tracked(dr, (x, 72), c.kicker, _font(c.bfb, 24), c.muted, 4)
    _tracked(dr, (x, 72), c.count, _font(c.bfb, 24), c.muted, 4, "right", W - 240)
    dr.line([x, 116, W - 120, 116], fill=c.ink, width=2)
    ph = c.photo(620, 760)
    tw = 960 if ph else 1500
    if ph:
        c.img.paste(ph, (W - 120 - 620, 170))
        dr.line([W - 740, 948, W - 120, 948], fill=_mix(c.bg, c.ink, 0.35), width=1)
    ft = _fit(dr, c.title, c.tf, tw, 150, 72, 3)
    y = _block(dr, x, 190, tw, c.title, ft, c.ink, lh=1.06, n=3) + 34
    dr.line([x, y, x + 90, y], fill=c.accent, width=5)
    if c.subtitle:
        y = _block(dr, x, y + 34, min(tw, 900), c.subtitle, _font(c.bf, 36), c.muted, lh=1.35, n=2)
    ay = max(850, y + 50)
    if c.agenda and ay <= 880:
        cw = (tw - 60) / 3
        for i, a in enumerate(c.agenda):
            ax = x + i * (cw + 30)
            dr.text((ax, ay), f"{i + 1:02d}", font=_font(c.tf, 40), fill=c.accent)
            _block(dr, ax, ay + 55, cw, a, _font(c.bf, 26), c.ink, lh=1.3, n=2)


def _swiss(c: _Ctx):
    dr = c.dr
    grid = _mix(c.bg, c.ink, 0.07)
    for i in range(1, 12):
        gx = 120 + i * (W - 240) / 12
        dr.line([gx, 0, gx, H], fill=grid, width=1)
    dr.rectangle([120, 96, 200, 176], fill=c.accent)
    _tracked(dr, (232, 120), c.kicker, _font(c.bfb, 26), c.ink, 3)
    ph = c.photo(400, 400)
    tw = 1180 if ph else 1560
    if ph:
        c.img.paste(ph, (W - 120 - 400, 96))
    ft = _fit(dr, c.title, c.tf, tw, 132, 70, 3)
    _block(dr, 120, 260, tw, c.title, ft, c.ink, lh=1.04, n=3)
    dr.line([120, 790, W - 120, 790], fill=c.ink, width=3)
    items = c.agenda or [c.count.title()]
    cw = (W - 240) / 3
    for i, a in enumerate(items):
        ax = 120 + i * cw
        dr.text((ax, 816), f"{i + 1:02d}", font=_font(c.tf, 56), fill=c.accent)
        _block(dr, ax, 900, cw - 50, a, _font(c.bf, 28), c.ink, lh=1.3, n=3)


def _journal(c: _Ctx):
    dr = c.dr
    x = 120
    _tracked(dr, (x, 70), "ILMIY TAQDIMOT", _font(c.bfb, 24), c.accent, 5)
    _tracked(dr, (x, 70), c.count, _font(c.bfb, 24), c.muted, 4, "right", W - 240)
    dr.line([x, 112, W - 120, 112], fill=c.ink, width=3)
    dr.line([x, 120, W - 120, 120], fill=c.ink, width=1)
    ph = c.photo(560, 470)
    tw = 1000 if ph else 1500
    ft = _fit(dr, c.title, c.tf, tw, 112, 66, 3)
    y = _block(dr, x, 180, tw, c.title, ft, c.ink, lh=1.1, n=3) + 40
    if c.sub_full:
        bh = 170
        dr.rectangle([x, y, x + tw, y + bh], fill=c.surface)
        dr.rectangle([x, y, x + 8, y + bh], fill=c.accent)
        _tracked(dr, (x + 40, y + 26), "ANNOTATSIYA", _font(c.bfb, 22), c.muted, 4)
        _block(dr, x + 40, y + 66, tw - 80, c.sub_full, _font(c.bf, 30), c.ink, lh=1.35, n=2)
        y += bh + 40
    if c.agenda:
        _tracked(dr, (x, max(y, 760)), "MUNDARIJA", _font(c.bfb, 22), c.muted, 4)
        for i, a in enumerate(c.agenda):
            yy = max(y, 760) + 48 + i * 52
            dr.text((x, yy), f"{i + 1}.", font=_font(c.tf, 30), fill=c.accent)
            _block(dr, x + 54, yy + 2, tw - 54, a, _font(c.bf, 28), c.ink, n=1)
    if ph:
        fx, fy = W - 120 - 560, 180
        dr.rectangle([fx - 1, fy - 1, fx + 561, fy + 471], outline=_mix(c.bg, c.ink, 0.3), width=1)
        c.img.paste(ph, (fx, fy))
        _block(dr, fx, fy + 490, 560, "1-rasm. " + (c.agenda[0] if c.agenda else c.title), _font(c.bf, 22),
               c.muted, lh=1.35, n=2)


def _museum(c: _Ctx):
    dr = c.dr
    ph = c.photo(640, 430)
    if ph:
        fw, fh = 640 + 96, 430 + 96
        fx, fy = (W - fw) // 2, 70
        dr.rectangle([fx, fy, fx + fw, fy + fh], fill=c.surface)
        dr.rectangle([fx + 47, fy + 47, fx + fw - 47, fy + fh - 47], outline=_mix(c.surface, c.ink, 0.25), width=1)
        c.img.paste(ph, (fx + 48, fy + 48))
        y = fy + fh + 50
        start, lines = 86, 2
    else:
        y = 300
        start, lines = 128, 3
    _tracked(dr, (0, y), c.kicker, _font(c.bfb, 24), c.accent, 6, "center", W)
    ft = _fit(dr, c.title, c.tf, 1400, start, 56, lines)
    y2 = _block(dr, 260, y + 54, 1400, c.title, ft, c.ink, lh=1.12, n=lines, align="center") + 26
    dr.line([W / 2 - 160, y2, W / 2 - 20, y2], fill=c.accent, width=2)
    dr.line([W / 2 + 20, y2, W / 2 + 160, y2], fill=c.accent, width=2)
    dr.ellipse([W / 2 - 5, y2 - 5, W / 2 + 5, y2 + 5], fill=c.accent)
    if c.agenda:
        txt = "   ·   ".join(c.agenda)
        _block(dr, 260, y2 + 34, 1400, txt, _font(c.bf, 28), c.muted, lh=1.4, n=2, align="center")


def _cinematic(c: _Ctx):
    from PIL import Image, ImageDraw
    dr = c.dr
    ph = c.photo(1150, H)
    if ph:
        c.img.paste(ph, (W - 1150, 0))
        fade = Image.linear_gradient("L").rotate(90).resize((700, H))     # chapdan o'ngga
        c.img.paste(Image.new("RGB", (700, H), c.bg), (W - 1150, 0), Image.eval(fade, lambda v: 255 - v))
        shade = Image.linear_gradient("L").resize((W, 420))
        c.img.paste(Image.new("RGB", (W, 420), c.bg), (0, H - 420), Image.eval(shade, lambda v: int(v * 0.85)))
        dr = c.dr = ImageDraw.Draw(c.img, "RGBA")
    x = 120
    tw = 980 if ph else 1500
    ft = _fit(dr, c.title.upper(), c.tf, tw, 170, 84, 3)
    lines = _clip(dr, _wrap(dr, c.title.upper(), ft, tw), ft, tw, 3)
    top = 640 - len(lines) * ft.size * 0.98
    dr.line([x, top - 50, x + 120, top - 50], fill=c.accent, width=5)
    _tracked(dr, (x + 150, top - 64), c.kicker, _font(c.bfb, 24), c.muted, 5)
    for i, ln in enumerate(lines):
        dr.text((x, top + i * ft.size * 0.98), ln, font=ft, fill=c.ink)
    if c.agenda:
        ax = x
        for i, a in enumerate(c.agenda):
            label = f"{i + 1:02d}  {cut(a, 34, sentence=False)}"
            f = _font(c.bf, 26)
            dr.text((ax, 900), label, font=f, fill=_mix(c.ink, c.bg, 0.15))
            ax += dr.textlength(label, font=f) + 44
            if i < len(c.agenda) - 1:
                dr.line([ax - 22, 902, ax - 22, 930], fill=c.accent, width=2)
    _tracked(dr, (x, 980), c.count, _font(c.bfb, 22), c.muted, 5)


def _consulting(c: _Ctx):
    dr = c.dr
    split = 1240
    dr.rectangle([split, 0, W, H], fill=c.surface)
    x = 160
    dr.rectangle([120, 220, 128, 560], fill=c.accent)
    _tracked(dr, (x, 140), c.kicker, _font(c.bfb, 24), c.accent, 4)
    ft = _fit(dr, c.title, c.tf, split - x - 120, 104, 60, 4)
    y = _block(dr, x, 210, split - x - 120, c.title, ft, c.ink, lh=1.1, n=4) + 40
    if c.subtitle:
        _block(dr, x, y, split - x - 160, c.subtitle, _font(c.bf, 32), c.muted, lh=1.4, n=3)
    dr.line([120, 980, split - 80, 980], fill=_mix(c.bg, c.ink, 0.2), width=1)
    _tracked(dr, (120, 1000), c.count, _font(c.bfb, 22), c.muted, 4)
    rx, rw = split + 90, W - split - 180
    ph = c.photo(W - split, 420)
    ry = 120
    if ph:
        c.img.paste(ph, (split, 0))
        ry = 500
    _tracked(dr, (rx, ry), "ASOSIY SAVOLLAR", _font(c.bfb, 22), c.muted, 4)
    yy = ry + 56
    for i, a in enumerate(c.agenda or [c.title]):
        dr.text((rx, yy), f"{i + 1:02d}", font=_font(c.tf, 38), fill=c.accent)
        yy = _block(dr, rx + 80, yy + 4, rw - 80, a, _font(c.bf, 28), c.ink, lh=1.35, n=2) + 30
        dr.line([rx, yy - 14, rx + rw, yy - 14], fill=_mix(c.surface, c.ink, 0.15), width=1)


def _lab(c: _Ctx):
    dr = c.dr
    g = _mix(c.bg, c.accent, 0.10)
    for gx in range(0, W, 60):
        dr.line([gx, 0, gx, H], fill=g, width=1)
    for gy in range(0, H, 60):
        dr.line([0, gy, W, gy], fill=g, width=1)
    x = 120
    _tracked(dr, (x, 110), "// " + c.kicker.lower(), _font(c.bf, 26), c.accent, 1)
    ph = c.photo(600, 600)
    tw = 1000 if ph else 1480
    ft = _fit(dr, c.title, c.tf, tw, 120, 66, 4)
    y = _block(dr, x, 190, tw, c.title, ft, c.ink, lh=1.08, n=4) + 50
    for i, a in enumerate(c.agenda):
        dr.text((x, y + i * 50), f"[{i + 1:02d}]  {cut(a, 60, sentence=False)}", font=_font(c.bf, 26), fill=_mix(c.ink, c.bg, 0.2))
    _tracked(dr, (x, 990), f"{c.count}  ·  OSONSLAYD PRO", _font(c.bf, 22), c.muted, 2)
    if ph:
        fx, fy = W - 120 - 600, 200
        c.img.paste(ph, (fx, fy))
        t, L = 4, 46
        for (cx, cy, sx, sy) in ((fx - 16, fy - 16, 1, 1), (fx + 616, fy - 16, -1, 1),
                                 (fx - 16, fy + 616, 1, -1), (fx + 616, fy + 616, -1, -1)):
            dr.line([cx, cy, cx + sx * L, cy], fill=c.accent, width=t)
            dr.line([cx, cy, cx, cy + sy * L], fill=c.accent, width=t)
        dr.text((fx, fy + 640), "FIG. 01", font=_font(c.bf, 22), fill=c.muted)


def _organic(c: _Ctx):
    from PIL import Image, ImageDraw
    dr = c.dr
    ax0, ay0, ax1, ay1 = 1160, 120, 1760, 980
    mask = Image.new("L", (ax1 - ax0, ay1 - ay0), 0)
    md = ImageDraw.Draw(mask)
    r = (ax1 - ax0) // 2
    md.ellipse([0, 0, ax1 - ax0, 2 * r], fill=255)
    md.rectangle([0, r, ax1 - ax0, ay1 - ay0], fill=255)
    ph = c.photo(ax1 - ax0, ay1 - ay0)
    if ph:
        c.img.paste(ph, (ax0, ay0), mask)
    else:
        c.img.paste(Image.new("RGB", mask.size, c.surface), (ax0, ay0), mask)
        letter = c.title[:1].upper()
        f = _font(c.tf, 420)
        lw = dr.textlength(letter, font=f)
        dr.text((ax0 + (ax1 - ax0 - lw) / 2, ay0 + 230), letter, font=f, fill=c.accent)
    x, tw = 120, 940
    _tracked(dr, (x, 150), c.kicker, _font(c.bfb, 24), c.accent2, 4)
    ft = _fit(dr, c.title, c.tf, tw, 124, 66, 4)
    y = _block(dr, x, 210, tw, c.title, ft, c.ink, lh=1.1, n=4) + 40
    dr.line([x, y, x + 70, y], fill=c.accent, width=4)
    yy = y + 50
    for a in c.agenda:
        if yy > 900:
            break
        dr.ellipse([x, yy + 10, x + 14, yy + 24], fill=c.accent)
        yy = _block(dr, x + 40, yy, tw - 40, a, _font(c.bf, 30), c.ink, lh=1.3, n=2) + 22
    _tracked(dr, (x, 990), c.count, _font(c.bfb, 22), c.muted, 4)


_COMPOSE = {"editorial": _editorial, "swiss": _swiss, "journal": _journal, "museum": _museum,
            "cinematic": _cinematic, "consulting": _consulting, "lab": _lab, "organic": _organic}


def cover_png(b: dict, title: str, subtitle: str = "", agenda=None, total: int | None = None,
              image: bytes | None = None) -> bytes:
    c = _Ctx(b, title, subtitle, agenda, total, image)
    _COMPOSE.get(b.get("direction", ""), _editorial)(c)
    buf = io.BytesIO()
    c.img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
