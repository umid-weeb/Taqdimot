"""3D taqdimot dvigateli — sof PIL bilan "baked" 2.5D/izometrik sahnalar.

Faqat `slides:3d` tarifida ishlatiladi. Har bir og'ir slayd to'liq-bleed
1920×1080 PNG bo'lib pishiriladi: perspektiv pol to'ri, qatlamli parallaks fon,
ekstruziya (chuqurlik yuzali) panellar + tushgan soyalar, glassmorphism kartalar,
3D stat-minoralar va suzuvchi raqam chiplari. pptx_v2 bu PNG'ni slaydga
to'liq-bleed rasm qilib qo'yadi.

python-pptx native (tahrirlanadigan) 3D bermaydi — buni ochiq aytamiz: 3D effekt
yuqori sifatli rasm sifatida beriladi, bu muqova (designs.cover_png) bilan aynan
bir xil, halol yondashuv. Shakllar determinik (kalit bo'yicha urug'langan), shu
bois bir xil mavzu+dizayn uchun natija takrorlanadi va keshlanadi.
"""
from __future__ import annotations

import io
import logging
import math
import random

from . import bundles
from .designs import (DEFAULT_KEY, SC, H, Pal, W, _display_font, _lum, _mix,
                      _mono, _sans, _wrap)

log = logging.getLogger("buyurtma.threed")

DW, DH = W * SC, H * SC   # qurilma piksellari: 1920 × 1080
PAD = 72 * SC
RENDER_VERSION = 1


# ============================================================ rang yordamchilari
def _bright_accent(pal: "Pal") -> tuple[int, int, int]:
    """Qorong'i sahnada ko'rinadigan, jonli accent (kerak bo'lsa yoritiladi)."""
    if _lum(pal.accent) < 0.45:
        return _mix(pal.accent, (255, 255, 255), 0.42)
    return pal.accent


def _accent2(pal: "Pal") -> tuple[int, int, int]:
    if _lum(pal.accent2) < 0.40:
        return _mix(pal.accent2, (255, 255, 255), 0.38)
    return pal.accent2


# ============================================================ shrift yordamchilari
def _fit(pal, dr, text, max_w, start_px, min_px, display=True, bold=True):
    """Device-px'da: max_w ga sig'adigan eng katta shrift."""
    size = int(start_px)
    step = max(2 * SC, int(start_px * 0.05))
    while size > min_px:
        f = _display_font(pal, size) if display else _sans(size, bold)
        if dr.textlength(text, font=f) <= max_w:
            return f, size
        size -= step
    f = _display_font(pal, int(min_px)) if display else _sans(int(min_px), bold)
    return f, int(min_px)


def _title(dr, pal, text, x, y, w, start_px, color, *, lh=0.95, maxlines=3, min_px=None):
    """Ulkan ko'p qatorli sarlavha — device-px."""
    min_px = min_px or int(32 * SC)
    f, _ = _fit(pal, dr, (text or "Taqdimot")[:36], w, start_px, min_px)
    lines = _wrap(dr, text, f, int(w))
    if len(lines) > maxlines:
        f, _ = _fit(pal, dr, text, w, start_px, min_px)
        lines = _wrap(dr, text, f, int(w))[:maxlines]
    asc = f.getbbox("Ag")[3]
    for i, ln in enumerate(lines[:maxlines]):
        dr.text((x, y + i * asc * lh), ln, font=f, fill=color + (255,))
    return y + len(lines[:maxlines]) * asc * lh


def _kicker(dr, text, x, y, color, px=None):
    px = px or int(15 * SC)
    dr.text((x, y), (text or "").upper()[:46], font=_mono(px), fill=color + (255,))


# ============================================================ 3D sahna
class Scene:
    """Bitta 3D slayd kanvasi — fon, pol, ekstruziya bloklari, shisha panellar."""

    def __init__(self, key: str):
        from PIL import Image, ImageDraw
        self.pal = Pal(key if bundles.is_known(key) else DEFAULT_KEY)
        self.rnd = random.Random(abs(hash(key)) & 0xFFFF)
        self.img = Image.new("RGBA", (DW, DH), self.pal.dark_field() + (255,))
        self.dr = ImageDraw.Draw(self.img, "RGBA")
        self.ink = (236, 238, 243)
        self.sub = (176, 182, 196)
        self.acc = _bright_accent(self.pal)
        self.acc2 = _accent2(self.pal)
        self.floor_y = int(DH * 0.62)
        self._build_bg()

    # ---------- fon: gradient + glow + perspektiv pol + zarralar ----------
    def _build_bg(self) -> None:
        from PIL import Image, ImageDraw, ImageFilter
        pal = self.pal
        base = pal.dark_field()
        top = _mix(base, self.acc, 0.14)
        mid = _mix(base, (0, 0, 0), 0.10)
        bot = _mix(base, (0, 0, 0), 0.40)
        for yy in range(DH):
            t = yy / (DH - 1)
            col = _mix(top, mid, min(1.0, t * 1.6)) if t < 0.5 else _mix(mid, bot, (t - 0.5) * 2)
            self.dr.line([(0, yy), (DW, yy)], fill=col + (255,))
        # yuqori markaziy accent glow
        glow = Image.new("RGBA", (DW, DH), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gx, gy, r = int(DW * 0.72), int(DH * 0.18), int(DW * 0.34)
        gd.ellipse([gx - r, gy - r, gx + r, gy + r], fill=self.acc + (70,))
        self.img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(DW * 0.06)))
        self._floor()
        self._particles()

    def _floor(self) -> None:
        hy = self.floor_y
        grid = _mix(self.acc, self.pal.dark_field(), 0.45)
        vx, vy = DW * 0.5, hy
        for i in range(-11, 12):
            bx = DW * 0.5 + i * (DW * 0.115)
            self.dr.line([(bx, DH), (vx, vy)], fill=grid + (46,), width=SC)
        for k in range(1, 10):
            t = k / 10
            ry = hy + (DH - hy) * (t ** 1.7)
            a = int(60 * (1 - t))
            self.dr.line([(0, ry), (DW, ry)], fill=grid + (a,), width=SC)
        # ufq chizig'i
        self.dr.line([(0, hy), (DW, hy)], fill=_mix(self.acc, (255, 255, 255), 0.2) + (60,), width=SC)

    def _particles(self) -> None:
        for _ in range(26):
            px = self.rnd.random() * DW
            py = self.rnd.random() * self.floor_y
            r = self.rnd.uniform(1.2, 4.0) * SC
            a = int(self.rnd.uniform(28, 90))
            col = self.acc if self.rnd.random() > 0.5 else (255, 255, 255)
            self.dr.ellipse([px - r, py - r, px + r, py + r], fill=col + (a,))

    # ---------- soya ----------
    def shadow(self, box, blur=22, alpha=130, grow=10 * SC, oy=20 * SC, radius=18 * SC) -> None:
        from PIL import Image, ImageDraw, ImageFilter
        x0, y0, x1, y1 = box
        layer = Image.new("RGBA", (DW, DH), (0, 0, 0, 0))
        ImageDraw.Draw(layer).rounded_rectangle(
            [x0 - grow, y0 - grow + oy, x1 + grow, y1 + grow + oy], radius=radius, fill=(0, 0, 0, alpha))
        self.img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)))

    # ---------- panel gradienti (arzon, element o'lchamida) ----------
    def _panel_grad(self, box, top, bot, radius) -> None:
        from PIL import Image, ImageDraw
        x0, y0, x1, y1 = [int(v) for v in box]
        bw, bh = x1 - x0, y1 - y0
        if bw <= 1 or bh <= 1:
            return
        strip = Image.new("RGB", (1, bh))
        sd = ImageDraw.Draw(strip)
        for yy in range(bh):
            sd.point((0, yy), fill=_mix(top, bot, yy / max(1, bh - 1)))
        strip = strip.resize((bw, bh))
        mask = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=radius, fill=255)
        self.img.paste(strip, (x0, y0), mask)

    # ---------- ekstruziya bloki (haqiqiy chuqurlik yuzasi) ----------
    def block(self, box, color, *, depth=22 * SC, radius=14 * SC, shadow=True, sheen=True) -> None:
        x0, y0, x1, y1 = [int(v) for v in box]
        ox, oy = int(depth * 0.8), -int(depth * 0.8)   # yuqori-o'ngga izometrik
        if shadow:
            self.shadow((x0, y0, x1, y1), radius=radius)
        top_face = _mix(color, (255, 255, 255), 0.16)
        side_face = _mix(color, (0, 0, 0), 0.42)
        # yon (o'ng) yuza
        self.dr.polygon([(x1, y0), (x1 + ox, y0 + oy), (x1 + ox, y1 + oy), (x1, y1)], fill=side_face + (255,))
        # ustki yuza
        self.dr.polygon([(x0, y0), (x0 + ox, y0 + oy), (x1 + ox, y0 + oy), (x1, y0)], fill=top_face + (255,))
        # old yuza (gradient)
        self._panel_grad((x0, y0, x1, y1), _mix(color, (255, 255, 255), 0.08),
                         _mix(color, (0, 0, 0), 0.14), radius)
        if sheen:
            self.dr.line([(x0 + radius, y0 + SC), (x1 - radius, y0 + SC)],
                         fill=_mix(color, (255, 255, 255), 0.55) + (150,), width=SC)

    # ---------- glassmorphism panel ----------
    def glass(self, box, *, radius=20 * SC, tint=None, alpha=140, border=True, shadow=True) -> None:
        from PIL import Image, ImageDraw, ImageFilter
        x0, y0, x1, y1 = [int(v) for v in box]
        bw, bh = x1 - x0, y1 - y0
        if bw <= 2 or bh <= 2:
            return
        if shadow:
            self.shadow((x0, y0, x1, y1), blur=26, alpha=110, radius=radius)
        tint = tint or _mix(self.pal.card, self.pal.dark_field(), 0.35)
        region = self.img.crop((x0, y0, x1, y1)).filter(ImageFilter.GaussianBlur(16)).convert("RGBA")
        region.alpha_composite(Image.new("RGBA", (bw, bh), tint + (alpha,)))
        mask = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=radius, fill=255)
        self.img.paste(region, (x0, y0), mask)
        if border:
            self.dr.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=radius,
                                      outline=_mix(tint, (255, 255, 255), 0.5) + (95,), width=SC)
            self.dr.line([(x0 + radius, y0 + SC), (x1 - radius, y0 + SC)], fill=(255, 255, 255, 70), width=SC)

    # ---------- suzuvchi raqam chipi ----------
    def chip(self, cx, cy, text, color, px=None) -> None:
        px = px or int(30 * SC)
        f = _display_font(self.pal, px)
        tw = self.dr.textlength(text, font=f)
        pad = int(18 * SC)
        w2 = tw / 2 + pad
        h2 = px * 0.62 + pad * 0.5
        self.block((cx - w2, cy - h2, cx + w2, cy + h2), color, depth=12 * SC, radius=int(h2))
        self.dr.text((cx - tw / 2, cy - px * 0.62), text, font=f,
                     fill=(self.pal.on_accent if _lum(color) > 0.55 else (255, 255, 255)) + (255,))

    # ---------- 3D stat-minora ----------
    def tower(self, cx, base_y, w, height, color, val, lbl) -> None:
        x0, x1 = cx - w / 2, cx + w / 2
        y0, y1 = base_y - height, base_y
        self.block((x0, y0, x1, y1), color, depth=16 * SC, radius=10 * SC)
        vf, _ = _fit(self.pal, self.dr, str(val)[:8], w * 1.5, int(52 * SC), int(26 * SC))
        vw = self.dr.textlength(str(val)[:8], font=vf)
        self.dr.text((cx - vw / 2, y0 - vf.getbbox("Ag")[3] - 10 * SC), str(val)[:8], font=vf, fill=self.ink + (255,))
        lf = _sans(int(17 * SC), True)
        for i, ln in enumerate(_wrap(self.dr, (lbl or "")[:44], lf, w + 40 * SC)[:2]):
            lw = self.dr.textlength(ln, font=lf)
            self.dr.text((cx - lw / 2, y1 + (14 + i * 22) * SC), ln, font=lf, fill=self.sub + (255,))

    def to_png(self) -> bytes:
        from PIL import Image, ImageDraw, ImageFilter
        # yengil vignette
        vig = Image.new("L", (DW, DH), 0)
        ImageDraw.Draw(vig).rectangle([0, 0, DW, DH], outline=255, width=int(DH * 0.16))
        dark = Image.new("RGBA", (DW, DH), (0, 0, 0, 120))
        self.img.alpha_composite(Image.composite(
            dark, Image.new("RGBA", (DW, DH), (0, 0, 0, 0)), vig.filter(ImageFilter.GaussianBlur(DW * 0.05))))
        buf = io.BytesIO()
        self.img.convert("RGB").save(buf, "PNG")
        return buf.getvalue()


# ============================================================ umumiy bo'laklar
def _footer(sc: "Scene", idx: int, total: int, brand: str) -> None:
    y = DH - 46 * SC
    sc.dr.text((PAD, y), (brand or "OsonSlayd")[:40], font=_mono(int(13 * SC)), fill=sc.sub + (200,))
    tag = f"{idx + 1:02d} / {total:02d}" if total else f"{idx + 1:02d}"
    tw = sc.dr.textlength(tag, font=_mono(int(13 * SC)))
    sc.dr.text((DW - PAD - tw, y), tag, font=_mono(int(13 * SC)), fill=sc.acc + (220,))


def _header(sc: "Scene", title: str, idx: int, subtitle: str = "") -> int:
    """Tepada ixcham shisha strip + index chip + sarlavha. Kontent boshlanish Y ni qaytaradi."""
    top = PAD - 12 * SC
    bh = 108 * SC
    sc.glass((PAD, top, DW - PAD, top + bh), radius=22 * SC, alpha=120)
    sc.chip(PAD + 54 * SC, top + bh / 2, f"{idx + 1:02d}", sc.acc, px=int(27 * SC))
    tx = PAD + 122 * SC
    if subtitle:
        _kicker(sc.dr, subtitle, tx, top + 22 * SC, sc.acc, px=int(13 * SC))
        _title(sc.dr, sc.pal, title, tx, top + 44 * SC, DW - tx - PAD, int(46 * SC), sc.ink,
               maxlines=1, min_px=int(24 * SC))
    else:
        _title(sc.dr, sc.pal, title, tx, top + 28 * SC, DW - tx - PAD, int(50 * SC), sc.ink,
               maxlines=2, min_px=int(24 * SC))
    return int(top + bh + 34 * SC)


# ============================================================ layoutlar
def _render_cover(sc: "Scene", title, subtitle, agenda, total, hero: bool = False) -> None:
    """hero=True: o'ng tomon haqiqiy 3D model (mesh3d / am3d:model3d) uchun bo'sh qoldiriladi."""
    pal = sc.pal
    if not hero:
        # orqa fonda ulkan 3D index "01"
        big = _display_font(pal, int(360 * SC))
        sc.dr.text((DW * 0.52, DH * 0.30), "01", font=big, fill=_mix(pal.dark_field(), sc.acc, 0.22) + (255,))
    # markaziy shisha hero panel
    px0, py0, px1, py1 = PAD, int(DH * 0.26), int(DW * (0.6 if hero else 0.66)), int(DH * 0.78)
    sc.glass((px0, py0, px1, py1), radius=28 * SC, alpha=120)
    # accent ekstruziya tagbar
    sc.block((px0 + 44 * SC, py0 + 60 * SC, px0 + 150 * SC, py0 + 72 * SC), sc.acc, depth=10 * SC, radius=6 * SC)
    _kicker(sc.dr, (subtitle or "taqdimot"), px0 + 44 * SC, py0 + 92 * SC, sc.acc)
    _title(sc.dr, pal, title, px0 + 42 * SC, py0 + 128 * SC, (px1 - px0) - 84 * SC, int(96 * SC),
           sc.ink, maxlines=3, min_px=int(40 * SC))
    # suzuvchi reja chiplari
    items = (agenda or ["Kirish", "Tahlil", "Xulosa"])[:3]
    if hero:
        # model o'ngda — reja panel ostida bir qatorda
        x = px0 + 8 * SC
        for i, it in enumerate(items):
            sc.chip(x + 22 * SC, DH * 0.855, f"{i + 1:02d}", sc.acc2 if i % 2 else sc.acc, px=int(18 * SC))
            lbl = (it or "")[:22]
            f = _sans(int(17 * SC), True)
            sc.dr.text((x + 56 * SC, DH * 0.855 - 12 * SC), lbl, font=f, fill=sc.ink + (235,))
            x += 56 * SC + sc.dr.textlength(lbl, font=f) + 40 * SC
        items = []
    for i, it in enumerate(items):
        sc.chip(DW * 0.80, DH * (0.34 + i * 0.16), f"{i + 1:02d}", sc.acc2 if i % 2 else sc.acc, px=int(24 * SC))
        sc.dr.text((DW * 0.80 + 60 * SC, DH * (0.34 + i * 0.16) - 14 * SC), (it or "")[:24],
                   font=_sans(int(19 * SC), True), fill=sc.ink + (235,))
    n = int(total or 0)
    _footer(sc, 0, n, (subtitle or "OsonSlayd")[:40])


def _render_stats(sc: "Scene", title, idx, total, stats, brand) -> None:
    _header(sc, title, idx)
    floor = int(DH * 0.84)
    items = stats[:4] or [{"val": "—", "lbl": ""}]
    n = len(items)
    gap = (DW - 2 * PAD) / n
    maxh = DH * 0.34
    cols = [sc.acc, sc.acc2, _mix(sc.acc, sc.acc2, 0.5), _mix(sc.acc, (255, 255, 255), 0.25)]
    for i, s in enumerate(items):
        cx = PAD + gap * (i + 0.5)
        h = maxh * (0.62 + 0.38 * ((i % 3) / 2))
        sc.tower(cx, floor, min(gap * 0.46, 150 * SC), h, cols[i % len(cols)], s.get("val", ""), s.get("lbl", ""))
    _footer(sc, idx, total, brand)


def _render_cards(sc: "Scene", title, idx, total, cards, brand) -> None:
    y0 = _header(sc, title, idx)
    items = cards[:4]
    n = len(items)
    cols = 2 if n >= 2 else 1
    rows = math.ceil(n / cols)
    gx, gy = 36 * SC, 32 * SC
    cw = (DW - 2 * PAD - (cols - 1) * gx) / cols
    avail = (DH - 70 * SC) - y0
    ch = (avail - (rows - 1) * gy) / rows
    compact = rows >= 2            # 3-4 karta: past bo'ladi -> ixchamroq tipografika
    t_px = int(26 * SC) if compact else int(36 * SC)
    t_lines = 1 if compact else 2
    b_px = int(16 * SC) if compact else int(20 * SC)
    pad = 28 * SC
    for i, card in enumerate(items):
        r, c = divmod(i, cols)
        x = PAD + c * (cw + gx)
        y = y0 + r * (ch + gy) + (18 * SC if c % 2 else 0)   # parallaks siljish
        sc.glass((x, y, x + cw, y + ch), radius=22 * SC, alpha=135)
        sc.block((x + pad, y + 22 * SC, x + pad + 58 * SC, y + 32 * SC),
                 sc.acc if i % 2 == 0 else sc.acc2, depth=8 * SC, radius=6 * SC)
        ty = _title(sc.dr, sc.pal, card.get("title", ""), x + pad, y + 44 * SC, cw - 2 * pad,
                    t_px, sc.ink, maxlines=t_lines, min_px=int(18 * SC))
        bf = _sans(b_px)
        lh = bf.getbbox("Ag")[3] * 1.22
        byy = ty + 10 * SC
        for ln in _wrap(sc.dr, card.get("body", "")[:300], bf, cw - 2 * pad):
            if byy + lh > y + ch - 18 * SC:
                break
            sc.dr.text((x + pad, byy), ln, font=bf, fill=sc.sub + (255,))
            byy += lh
    _footer(sc, idx, total, brand)


def _render_matrix(sc: "Scene", title, idx, total, quads, brand) -> None:
    """2×2 — har katak: rangli sarlavha tasmasi + ostida item ro'yxati (SWOT uchun)."""
    y0 = _header(sc, title, idx)
    quads = (quads or [])[:4] or [{"title": "", "items": []}]
    gx, gy = 30 * SC, 24 * SC
    cw = (DW - 2 * PAD - gx) / 2
    avail = (DH - 52 * SC) - y0
    ch = (avail - gy) / 2
    cols = [sc.acc, sc.acc2, _mix(sc.acc, sc.acc2, 0.5), _mix(sc.acc, (255, 255, 255), 0.25)]
    itf = _sans(int(18 * SC))
    iasc = itf.getbbox("Ag")[3]
    for i, q in enumerate(quads):
        r, c = divmod(i, 2)
        x = PAD + c * (cw + gx)
        y = y0 + r * (ch + gy)
        sc.glass((x, y, x + cw, y + ch), radius=20 * SC, alpha=128)
        band = 42 * SC
        sc._panel_grad((x, y, x + cw, y + band), cols[i % 4], _mix(cols[i % 4], (0, 0, 0), 0.22), 20 * SC)
        on = sc.pal.on_accent if _lum(cols[i % 4]) > 0.55 else (255, 255, 255)
        sc.dr.text((x + 26 * SC, y + 8 * SC), (q.get("title", "") or "")[:30],
                   font=_sans(int(22 * SC), True), fill=on + (255,))
        iy = y + band + 16 * SC
        for it in (q.get("items") or [])[:3]:
            if iy + iasc > y + ch - 14 * SC:
                break
            sc.dr.ellipse([x + 28 * SC, iy + 8 * SC, x + 36 * SC, iy + 16 * SC], fill=cols[i % 4] + (255,))
            line = _wrap(sc.dr, str(it)[:70], itf, cw - 68 * SC)[:1]
            sc.dr.text((x + 48 * SC, iy), line[0] if line else "", font=itf, fill=sc.ink + (235,))
            iy += iasc * 1.32
    _footer(sc, idx, total, brand)


def _render_bullets(sc: "Scene", title, idx, total, texts, brand) -> None:
    y0 = _header(sc, title, idx)
    items = [t for t in texts if t][:5] or ["—"]
    gap = 24 * SC
    avail = (DH - 70 * SC) - y0
    bh = min(120 * SC, (avail - (len(items) - 1) * gap) / len(items))
    for i, t in enumerate(items):
        y = y0 + i * (bh + gap)
        off = (len(items) - i) * 10 * SC   # yuqoridagilar ko'proq oldinga chiqadi (parallaks)
        x = PAD + off
        sc.block((x, y, DW - PAD, y + bh), _mix(sc.pal.card, sc.pal.dark_field(), 0.30),
                 depth=14 * SC, radius=16 * SC)
        sc.chip(x + 52 * SC, y + bh / 2, f"{i + 1:02d}", sc.acc if i % 2 == 0 else sc.acc2, px=int(22 * SC))
        tf = _sans(int(23 * SC), True)
        lines = _wrap(sc.dr, str(t)[:200], tf, DW - PAD - x - 150 * SC)[:2]
        ty = y + bh / 2 - len(lines) * tf.getbbox("Ag")[3] / 2
        for ln in lines:
            sc.dr.text((x + 120 * SC, ty), ln, font=tf, fill=sc.ink + (255,))
            ty += tf.getbbox("Ag")[3]
    _footer(sc, idx, total, brand)


def _render_closing(sc: "Scene", title, subtitle, idx, total, brand, hero: bool = False) -> None:
    # markaziy ulkan 3D shisha plastina (hero=True: chapga suriladi, o'ngda 3D model)
    px0, py0, px1, py1 = ((int(DW * 0.06), int(DH * 0.30), int(DW * 0.6), int(DH * 0.70)) if hero
                          else (int(DW * 0.14), int(DH * 0.30), int(DW * 0.86), int(DH * 0.70)))
    mid = (px0 + px1) / 2
    f, _ = _fit(sc.pal, sc.dr, (title or "Rahmat")[:30], px1 - px0 - 100 * SC, int(92 * SC), int(44 * SC))
    lines = _wrap(sc.dr, title or "Rahmat", f, px1 - px0 - 100 * SC)[:2]
    lh = f.getbbox("Ag")[3] * 0.98
    title_end = py0 + 100 * SC + len(lines) * lh
    if subtitle:                                   # izoh sarlavha ostiga sig'sin — panel kerak bo'lsa cho'ziladi
        py1 = max(py1, int(title_end + 100 * SC))
    sc.glass((px0, py0, px1, py1), radius=30 * SC, alpha=130)
    sc.block((mid - 60 * SC, py0 + 56 * SC, mid + 60 * SC, py0 + 68 * SC),
             sc.acc, depth=10 * SC, radius=6 * SC)
    for i, ln in enumerate(lines):
        lw = sc.dr.textlength(ln, font=f)
        sc.dr.text((mid - lw / 2, py0 + 100 * SC + i * lh), ln, font=f, fill=sc.ink + (255,))
    if subtitle:
        sf = _sans(int(22 * SC))
        sub = subtitle[:60]
        while len(sub) > 8 and sc.dr.textlength(sub, font=sf) > (px1 - px0) - 90 * SC:
            sub = sub[:-2].rstrip() + "…"
        sw = sc.dr.textlength(sub, font=sf)
        sc.dr.text((mid - sw / 2, py1 - 70 * SC), sub, font=sf, fill=sc.sub + (255,))
    _footer(sc, idx, total, brand)


# ============================================================ moslovchilar
def _step_lines(p: dict) -> list[str]:
    """steps/flowchart -> raqamli matn qatorlari."""
    out = []
    for s in (p.get("steps") or [])[:5]:
        desc = s.get("desc", "")
        out.append(f"{s.get('title', '')}" + (f" — {desc}" if desc else ""))
    return out


def _event_lines(p: dict) -> list[str]:
    """timeline/events -> sana + sarlavha qatorlari."""
    out = []
    for e in (p.get("events") or [])[:5]:
        date = e.get("date", "")
        out.append((f"{date} — " if date else "") + e.get("title", ""))
    return out


# ============================================================ ommaviy API
def cover_png(key: str, title: str, subtitle: str = "", agenda=None, total: int | None = None,
              hero: bool = False) -> bytes:
    """3D muqova (1920×1080 PNG) — tekis `designs.cover_png` dan farqli, alohida sahna."""
    sc = Scene(key)
    _render_cover(sc, title or "Taqdimot", subtitle or "", agenda, total, hero=hero)
    return sc.to_png()


def slide_png(key: str, layout: str, p: dict, idx: int, total: int, deck_title: str = "",
              hero: bool = False) -> bytes | None:
    """Kontent slaydini to'liq 3D PNG qilib pishiradi. Qo'llab-quvvatlanmaydigan
    (jadval/grafik/xronologiya/matritsa/...) layoutlar uchun None qaytaradi —
    u holda pptx_v2 native (o'qiladigan) render'ga tushadi."""
    try:
        sc = Scene(key)
        brand = (p.get("subtitle") or deck_title or "OsonSlayd")[:40]
        title = p.get("title") or deck_title or ""
        if layout == "closing":
            _render_closing(sc, title or "Rahmat e'tiboringiz uchun", p.get("subtitle") or "", idx, total, brand,
                            hero=hero)
        elif layout == "stat_grid" or (p.get("stats") and not p.get("cards")):
            _render_stats(sc, title, idx, total, p.get("stats") or [], brand)
        elif (layout == "matrix" or p.get("quadrants")) and not p.get("cards"):
            _render_matrix(sc, title, idx, total, p.get("quadrants") or [], brand)
        elif layout in ("two_column",) or p.get("cards"):
            _render_cards(sc, title, idx, total, p.get("cards") or [], brand)
        elif p.get("quote"):
            q = p["quote"]
            by = q.get("author", "") + (f" · {q['role']}" if q.get("role") else "")
            _render_closing(sc, q.get("text", "") or title, by, idx, total, brand)
        elif p.get("steps"):
            _render_bullets(sc, title, idx, total, _step_lines(p), brand)
        elif p.get("events"):
            _render_bullets(sc, title, idx, total, _event_lines(p), brand)
        elif p.get("texts"):
            _render_bullets(sc, title, idx, total, p.get("texts") or [], brand)
        else:
            return None   # jadval/grafik — native (o'qiladigan) render'ga qoldiriladi
        return sc.to_png()
    except Exception as exc:  # noqa: BLE001 — bitta yomon slayd butun deckni yo'qotmasin
        log.info("3D slayd %d (%s) fallback: %s", idx + 1, layout, exc)
        return None
