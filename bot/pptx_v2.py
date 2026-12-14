"""Slide Schema v2 → .pptx that looks like the web renderer (plan TASK-010).

Coordinates are the renderer's stage pixels: a 1280×720 stage is exactly a
13.333×7.5 in slide at 96 dpi, so every offset in
`frontend/src/features/presentation/SlideRenderer.tsx` carries over 1:1 and
font sizes convert at 0.75 pt/px. Charts and tables are native PowerPoint
objects (editable, data inside), not pictures.

v1 decks (card/step/stat only) go through the same code: the parser below
reads both shapes, like `parseSlide` in schema.ts does on the client.
"""
from __future__ import annotations

import io
import re
import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Emu, Pt

from .images import safe_download_image
from .textcut import cut

log = logging.getLogger("buyurtma.pptx")

W, H = 1280, 720
PAD_X, PAD_TOP, PAD_BOTTOM, FOOT_H, HEAD_H = 72, 56, 40, 28, 132
BODY_Y = PAD_TOP + HEAD_H + 20
BODY_H = H - BODY_Y - FOOT_H - PAD_BOTTOM - 20
BODY_W = W - PAD_X * 2
FOOT_Y = H - PAD_BOTTOM - FOOT_H

# Arial exists in PowerPoint (Win/Mac), Keynote, Google Slides and WPS, so the
# file looks the same on every machine a student opens it on; its digits are
# tabular. Display text gets the renderer's negative tracking instead.
SANS = MONO = "Arial"
# Headings use the deck's design-bundle font for PowerPoint (Arial or Georgia —
# both ship with Windows and macOS and carry oʻ/gʻ and Uzbek Cyrillic).
DISPLAY = "@display"

LABELS = {
    "uz": {"source": "Manba", "estimate": "taxminiy ma'lumot", "slides": "slayd",
           "thanks": "E'tiboringiz uchun rahmat!", "questions": "Savollaringiz bo'lsa, marhamat"},
    "ru": {"source": "Источник", "estimate": "оценочные данные", "slides": "слайдов",
           "thanks": "Спасибо за внимание!", "questions": "Готов ответить на вопросы"},
    "en": {"source": "Source", "estimate": "estimate", "slides": "slides",
           "thanks": "Thank you!", "questions": "Questions are welcome"},
}


def px(v: float) -> Emu:
    return Emu(int(round(v * 9525)))


def fpt(v_px: float) -> Pt:
    return Pt(round(v_px * 0.75, 1))


def _hex(c: str) -> str:
    return c.lstrip("#").upper()[:6]


def _mix(a: str, b: str, t: float) -> str:
    """Blend hex `a` toward `b` by t — same series ramp as themes.ts."""
    pa = [int(_hex(a)[i:i + 2], 16) for i in (0, 2, 4)]
    pb = [int(_hex(b)[i:i + 2], 16) for i in (0, 2, 4)]
    return "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(pa, pb))


def _is_light(c: str) -> bool:
    r, g, b = (int(_hex(c)[i:i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


def _rgb3(h: str) -> tuple:
    h = _hex(h)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _mix3(a: str, b: str, t: float) -> tuple:
    pa, pb = _rgb3(a), _rgb3(b)
    return tuple(round(x + (y - x) * t) for x, y in zip(pa, pb))


class Theme:
    def __init__(self, pal: Dict[str, str], display_font: str = "Arial", design: Optional[Dict[str, str]] = None):
        self.display = display_font
        d = design or {}
        self.texture = d.get("texture", "none")
        self.frame = d.get("frame", "none")
        self.image_treat = d.get("image", "plain")
        self.transition = d.get("transition", "fade")
        self.cover = d.get("cover", "plain")
        self.header = d.get("header", "index")
        self.card_style = d.get("card", "soft")
        self.ink = d.get("ink", "none")
        # Professional: art-direktor uslubining ichki slayd kompozitsiyasi (bot/prokit.py). Statik
        # (Oddiy) va 3D dizaynlarida yo'q — ular klassik layoutlarda qoladi.
        self.kit = d.get("kit", "")
        self.bg, self.fg, self.accent = _hex(pal["bg"]), _hex(pal["fg"]), _hex(pal["accent"])
        self.card, self.muted = _hex(pal.get("card_bg", "16182E")), _hex(pal.get("muted", "94A3B8"))
        self.light = _is_light(self.bg)
        # the hand-drawn templates' second marker colour (themes.ts accent2)
        self.accent2 = _hex(pal["accent2"]) if pal.get("accent2") else _mix(self.accent, self.fg, 0.45)
        self.border = _mix(self.card, self.fg, 0.20 if self.light else 0.14)
        self.accent_soft = _mix(self.bg, self.accent, 0.16)
        self.on_accent = "0B0B0F" if _is_light(self.accent) else "FFFFFF"
        self.series = [self.accent, _mix(self.accent, self.fg, 0.45), self.muted, _mix(self.accent, self.bg, 0.45),
                       _mix(self.accent, self.fg, 0.75), _mix(self.muted, self.bg, 0.4), _mix(self.accent, self.muted, 0.5),
                       _mix(self.fg, self.bg, 0.55)]


def rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h)


# --------------------------------------------------------------- texture bake
_TEX_CACHE: "OrderedDict[str, bytes]" = OrderedDict()   # LRU: AI art-direktor palitralari cheksiz o'smasin
_TEX_MAX = 48


def _texture_png(theme: "Theme") -> Optional[bytes]:
    """The bundle's ground, drawn once as a translucent PNG to lay under a slide.

    Matches frontend/src/features/presentation/Backdrop.tsx so the download
    keeps the look. Cached per (texture, palette)."""
    name = theme.texture
    if name == "none":
        return None
    key = f"{name}:{theme.bg}:{theme.fg}:{theme.accent}:{theme.light}"
    if key in _TEX_CACHE:
        _TEX_CACHE.move_to_end(key)
        return _TEX_CACHE[key] or None
    from PIL import Image, ImageDraw
    sc = 2  # supersample for crisp thin lines
    im = Image.new("RGBA", (W * sc, H * sc), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    fr, fg, fb = _rgb3(theme.fg)
    ar, ag, ab = _rgb3(theme.accent)
    k = 1.0 if theme.light else 1.35

    def ink(a: float):
        return (fr, fg, fb, min(255, round(255 * a * k)))

    def acc(a: float):
        return (ar, ag, ab, min(255, round(255 * a * k)))

    def lines(step, color, width=1, diag=0):
        w = width * sc
        if diag == 0:
            for x in range(0, W * sc + 1, step * sc):
                dr.line([(x, 0), (x, H * sc)], fill=color, width=w)
            for y in range(0, H * sc + 1, step * sc):
                dr.line([(0, y), (W * sc, y)], fill=color, width=w)
        else:  # diagonal hatch
            gap = step * sc
            for off in range(-H * sc, W * sc, gap):
                dr.line([(off, 0), (off + H * sc * diag, H * sc)], fill=color, width=w)

    if name == "engrave":
        lines(7, ink(0.05), 1, diag=1)
        lines(9, ink(0.03), 1, diag=-1)
    elif name == "canvas":
        lines(6, ink(0.045), 1)
    elif name == "grid":
        lines(48, ink(0.05), 1)
    elif name == "graph":
        lines(24, acc(0.06), 1)
        lines(120, acc(0.12), 1)
    elif name == "blueprint":
        lines(32, ink(0.08), 1)
        lines(160, acc(0.22), 1)
    elif name == "dots":
        for x in range(0, W * sc, 34 * sc):
            for y in range(0, H * sc, 34 * sc):
                dr.ellipse([x, y, x + 2.6 * sc, y + 2.6 * sc], fill=ink(0.1))
    elif name == "topo":
        cx, cy = int(W * sc * 0.72), int(H * sc * 0.5)
        for i in range(9):
            r = (70 + i * 92) * sc
            dr.ellipse([cx - r, cy - r * 0.82, cx + r, cy + r * 0.82], outline=ink(0.055), width=sc)
    elif name == "scanline":
        for y in range(0, H * sc, 4 * sc):
            dr.line([(0, y), (W * sc, y)], fill=ink(0.05), width=sc)
        dr.rectangle([(W - 220) * sc, 0, W * sc, H * sc], fill=acc(0.04))
    elif name in ("paper", "plaster"):
        noise = Image.effect_noise((W * sc, H * sc), 22).convert("L")
        tint = Image.new("RGBA", (W * sc, H * sc), (fr, fg, fb, 0))
        a = int(255 * (0.05 if theme.light else 0.07))
        tint.putalpha(noise.point(lambda v: int(abs(v - 128) / 128 * a)))
        im = Image.alpha_composite(im, tint)
    elif name in ("whiteboard", "chalk", "newsprint", "watercolor"):
        # Grain in the board's own ink (chalk dust is white on the dark board).
        noise = Image.effect_noise((W * sc, H * sc), 22).convert("L")
        base = (255, 255, 255) if name == "chalk" else (fr, fg, fb)
        tint = Image.new("RGBA", (W * sc, H * sc), base + (0,))
        a = int(255 * {"whiteboard": 0.03, "chalk": 0.07, "newsprint": 0.06, "watercolor": 0.045}[name])
        tint.putalpha(noise.point(lambda v: int(abs(v - 128) / 128 * a)))
        im = Image.alpha_composite(im, tint)
        if name == "newsprint":  # the faint halftone screen
            dots = ImageDraw.Draw(im)
            step = 6 * sc
            for x in range(0, W * sc, step):
                for y in range(0, H * sc, step):
                    dots.ellipse([x + 2 * sc, y + 2 * sc, x + 3.6 * sc, y + 3.6 * sc], fill=ink(0.05))
        if name == "watercolor":
            from PIL import ImageFilter
            wash = Image.new("RGBA", (W * sc, H * sc), (0, 0, 0, 0))
            wd = ImageDraw.Draw(wash)
            r2, g2, b2 = _rgb3(theme.accent2)
            wd.ellipse([(W - 320) * sc, -110 * sc, (W + 200) * sc, 190 * sc], fill=(ar, ag, ab, 18))
            wd.ellipse([-190 * sc, (H - 150) * sc, 270 * sc, (H + 90) * sc], fill=(r2, g2, b2, 18))
            im = Image.alpha_composite(im, wash.filter(ImageFilter.GaussianBlur(28 * sc)))
    elif name == "notebook":
        r2, g2, b2 = _rgb3(theme.accent2)
        lines(24, (r2, g2, b2, 41), 1)
        dr.line([(40 * sc, 0), (40 * sc, H * sc)], fill=acc(0.45), width=2 * sc)
    elif name == "soft":
        grad = Image.new("L", (W, H), 0)
        gd = ImageDraw.Draw(grad)
        for i in range(60, 0, -1):
            gd.ellipse([-W + i * 20, -H + i * 14, i * 22, i * 16], fill=int(255 * (1 - i / 60) * 0.5))
        wash = Image.new("RGBA", (W, H), (ar, ag, ab, int(255 * (0.05 if theme.light else 0.08))))
        wash.putalpha(grad.resize((W, H)))
        im = Image.alpha_composite(im.resize((W, H)), wash).resize((W * sc, H * sc))

    im = im.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    out = buf.getvalue()
    _TEX_CACHE[key] = out
    while len(_TEX_CACHE) > _TEX_MAX:
        _TEX_CACHE.popitem(last=False)
    return out


def _hex3(t3: tuple) -> str:
    return "".join(f"{max(0, min(255, c)):02X}" for c in t3)


def _frame(slide, theme: "Theme") -> None:
    """The thin editorial border some bundles carry (Backdrop.tsx Frame)."""
    style = theme.frame
    if style == "none":
        return
    col = _hex3(_mix3(theme.bg, theme.fg, 0.2))
    try:
        if style == "rule":
            ln = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, px(56), px(40), px(W - 56), px(40))
            ln.line.color.rgb = rgb(col)
            ln.line.width = Pt(1.1)
            return
        if style in ("board", "wood"):
            rim, edge = ("B9BEC4", "8E949B") if style == "board" else ("7A5634", "5A3E25")
            box = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(7), px(7), px(W - 14), px(H - 14))
            box.fill.background()
            box.line.color.rgb = rgb(rim)
            box.line.width = Pt(10.5)
            box.shadow.inherit = False
            inner = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(14), px(14), px(W - 28), px(H - 28))
            inner.fill.background()
            inner.line.color.rgb = rgb(edge)
            inner.line.width = Pt(0.9)
            inner.shadow.inherit = False
            return
        margins = [26, 32] if style == "double" else [30]
        for mi, m in enumerate(margins):
            box = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(m), px(m), px(W - m * 2), px(H - m * 2))
            box.fill.background()
            box.line.color.rgb = rgb(col if mi == 0 else _hex3(_mix3(theme.bg, theme.fg, 0.1)))
            box.line.width = Pt(1.0 if mi == 0 else 0.6)
            box.shadow.inherit = False
    except Exception as exc:  # noqa: BLE001
        log.info("pptx frame skipped: %s", exc)


def _transition_xml(kind: str) -> str:
    """Bundle transition → the PowerPoint 2007 transition that moves the same
    way as the web presenter's pageVariants, so it reopens in PowerPoint,
    Keynote and LibreOffice: push = both pages move, slide = the new page
    comes in over the old one, reveal = a curtain wipe, anything else fades."""
    return {
        "push": '<p:push dir="l"/>',
        "slide": '<p:cover dir="l"/>',
        "reveal": '<p:wipe dir="l"/>',
    }.get(kind, "<p:fade/>")


# Card over photo, shared with SlideRenderer's BackgroundLayer: the photo shows
# at full strength around an inset page-colour panel that carries the content.
# 0.92 keeps body text ≥ 7:1 and muted text ≥ 4.5:1 over the worst photo pixel
# in every bundle (tests/test_export_pptx_v2.py checks it).
BG_INSET, BG_RADIUS, BG_PANEL_ALPHA = 28, 18, 0.92


def _set_alpha(parent, alpha: float) -> None:
    """Give the solidFill colour under `parent` (a:spPr fill or a:ln) an alpha."""
    clr = parent.find(qn("a:solidFill")).find(qn("a:srgbClr"))
    clr.append(parse_xml(f'<a:alpha {nsdecls("a")} val="{round(alpha * 100000)}"/>'))


def _background(slide, theme: "Theme", data: Optional[bytes], texture: Optional[bytes], credit: str = "") -> bool:
    """Lay a slide's background photo: the treated photo full-bleed, then the
    inset panel with the bundle texture clipped to it, and the photo's credit
    on the strip under the panel. Returns False when the photo is unusable, so
    the caller lays the plain textured ground instead."""
    if not data:
        return False
    try:
        from pptx.parts.image import Image as PImage
        treated = _treat_image(data, theme)
        iw, ih = PImage.from_blob(treated).size
        if not (iw and ih):
            return False
        pic = slide.shapes.add_picture(io.BytesIO(treated), 0, 0, px(W), px(H))
        img_r, box_r = iw / ih, W / H
        if img_r > box_r:
            pic.crop_left = pic.crop_right = (1 - box_r / img_r) / 2
        else:
            pic.crop_top = pic.crop_bottom = (1 - img_r / box_r) / 2
    except Exception as exc:  # noqa: BLE001 — a background is a nicety, never fatal
        log.info("pptx background skipped: %s", exc)
        return False
    pw, ph = W - 2 * BG_INSET, H - 2 * BG_INSET
    radius = BG_RADIUS / min(pw, ph)
    try:
        panel = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, px(BG_INSET), px(BG_INSET), px(pw), px(ph))
        panel.adjustments[0] = radius
        panel.fill.solid()
        panel.fill.fore_color.rgb = rgb(theme.bg)
        _set_alpha(panel.fill._xPr, BG_PANEL_ALPHA)
        panel.line.color.rgb = rgb(theme.fg)
        panel.line.width = Pt(0.75)
        _set_alpha(panel._element.spPr.find(qn("a:ln")), 0.1)
        panel.shadow.inherit = False  # an empty effectLst; give it one soft lift
        panel._element.spPr.find(qn("a:effectLst")).append(parse_xml(
            f'<a:outerShdw {nsdecls("a")} blurRad="381000" dist="114300" dir="5400000" algn="t" rotWithShape="0">'
            f'<a:srgbClr val="000000"><a:alpha val="{30000 if theme.light else 45000}"/></a:srgbClr></a:outerShdw>'))
    except Exception as exc:  # noqa: BLE001
        log.info("pptx background panel skipped: %s", exc)
    if texture:
        try:  # the bundle's ground, on the panel only, still aligned with every other slide's
            tex = slide.shapes.add_picture(io.BytesIO(texture), px(BG_INSET), px(BG_INSET), px(pw), px(ph))
            tex.crop_left = tex.crop_right = BG_INSET / W
            tex.crop_top = tex.crop_bottom = BG_INSET / H
            tex.auto_shape_type = MSO_SHAPE.ROUNDED_RECTANGLE
            geom = tex._element.spPr.find(qn("a:prstGeom"))
            if geom.find(qn("a:avLst")) is None:
                geom.append(parse_xml(f'<a:avLst {nsdecls("a")}/>'))
            geom.find(qn("a:avLst")).append(parse_xml(f'<a:gd {nsdecls("a")} name="adj" fmla="val {round(radius * 100000)}"/>'))
        except Exception as exc:  # noqa: BLE001
            log.info("pptx background texture skipped: %s", exc)
    if credit:
        try:  # a dark pill keeps the credit readable on any photo
            credit = credit[:80]
            cw = min(560, 18 + len(credit) * 6.6)
            pill = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, px(W - BG_INSET - cw), px(H - 23), px(cw), px(18))
            pill.adjustments[0] = 0.5
            pill.line.fill.background()
            pill.shadow.inherit = False
            pill.fill.solid()
            pill.fill.fore_color.rgb = RGBColor(0, 0, 0)
            _set_alpha(pill.fill._xPr, 0.45)
            tf = pill.text_frame
            tf.word_wrap = False
            tf.margin_left = tf.margin_right = px(8)
            tf.margin_top = tf.margin_bottom = 0
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            run = tf.paragraphs[0].add_run()
            run.text = credit
            run.font.name = SANS
            run.font.size = Pt(8)
            run.font.color.rgb = RGBColor(0xEB, 0xEB, 0xEB)
        except Exception as exc:  # noqa: BLE001
            log.info("pptx background credit skipped: %s", exc)
    return True


def _web_light(bg: str) -> bool:
    """themes.ts `isLight`: WCAG relative luminance of the ground above 0.4."""
    def lin(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb3(bg)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) > 0.4


# CSS filter functions as 3×3 colour matrices (Filter Effects Level 1, applied in sRGB).
def _m_sepia(a: float) -> tuple:
    k = 1 - a
    return (0.393 + 0.607 * k, 0.769 - 0.769 * k, 0.189 - 0.189 * k,
            0.349 - 0.349 * k, 0.686 + 0.314 * k, 0.168 - 0.168 * k,
            0.272 - 0.272 * k, 0.534 - 0.534 * k, 0.131 + 0.869 * k)


def _m_saturate(s: float) -> tuple:
    return (0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s,
            0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s,
            0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s)


def _m_grayscale(a: float) -> tuple:
    k = 1 - a
    return (0.2126 + 0.7874 * k, 0.7152 - 0.7152 * k, 0.0722 - 0.0722 * k,
            0.2126 - 0.2126 * k, 0.7152 + 0.2848 * k, 0.0722 - 0.0722 * k,
            0.2126 - 0.2126 * k, 0.7152 - 0.7152 * k, 0.0722 + 0.9278 * k)


def _matrix(img, m: tuple):
    return img.convert("RGB", (m[0], m[1], m[2], 0, m[3], m[4], m[5], 0, m[6], m[7], m[8], 0))


def _lut(img, fn):
    """Per-channel tone curve; `fn(channel, v01) -> v01`."""
    table = [max(0, min(255, round(fn(c, i / 255) * 255))) for c in range(3) for i in range(256)]
    return img.point(table)


def _contrast(c: float):
    return lambda _ch, v: (v - 0.5) * c + 0.5


def _brightness(b: float):
    return lambda _ch, v: v * b


def _soft_light(color: str):
    s = [x / 255 for x in _rgb3(color)]

    def fn(ch, b):
        cs = s[ch]
        if cs <= 0.5:
            return b - (1 - 2 * cs) * b * (1 - b)
        d = ((16 * b - 12) * b + 4) * b if b <= 0.25 else b ** 0.5
        return b + (2 * cs - 1) * (d - b)
    return fn


def _darken(color: str):
    s = [x / 255 for x in _rgb3(color)]
    return lambda ch, b: min(b, s[ch])


def _lighten(color: str):
    s = [x / 255 for x in _rgb3(color)]
    return lambda ch, b: max(b, s[ch])


TREAT_STRENGTH = 0.25   # dizayn ohangining ulushi (0 — tabiiy rasm, 1 — to'liq sepia/duotone)


def _treat_image(data: bytes, theme: "Theme") -> bytes:
    """The bundle's photo treatment (the treatment.tsx filter chain and blend
    layers), mixed back over the original at TREAT_STRENGTH so the photo
    keeps its natural colour with only a hint of the design's tone."""
    treat = theme.image_treat
    if treat not in ("sepia", "duotone", "tint"):
        return data
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.load()
        if img.mode in ("RGBA", "LA", "P"):
            # shaffof PNG (sxema/SVG nusxasi): oq qog'ozga qo'yiladi — convert("RGB") foni qora qilardi
            rgba = img.convert("RGBA")
            paper = Image.new("RGB", rgba.size, (255, 255, 255))
            paper.paste(rgba, mask=rgba.getchannel("A"))
            img = paper
        img = img.convert("RGB")
        orig = img
        light = _web_light(theme.bg)
        if treat == "sepia":
            img = _matrix(img, _m_sepia(0.7))
            img = _matrix(img, _m_saturate(1.15))
            img = _lut(img, _contrast(1.04))
            img = _lut(img, _brightness(1.02))
            img = _lut(img, _soft_light(theme.accent))
            img = _lut(img, _darken(theme.card if light else _mix(theme.fg, theme.bg, 0.2)))
        elif treat == "duotone":
            img = _matrix(img, _m_grayscale(1))
            img = _lut(img, _contrast(1.08))
            img = _lut(img, _lighten(_mix(theme.accent, theme.fg, 0.2) if light else theme.bg))
            img = _lut(img, _darken(theme.bg if light else _mix(theme.accent, theme.fg, 0.45)))
        else:  # tint
            img = _matrix(img, _m_grayscale(0.4))
            img = _lut(img, _contrast(1.03))
            img = _matrix(img, _m_saturate(0.9))
            img = _lut(img, _soft_light(theme.accent))
        # buyurtma: rasm tabiiy rangida qoladi, dizayn ohangi faqat yengil (to'liq sepia/duotone real
        # renderlarda rasmni xira va «eski» ko'rsatdi, 2026-12-14)
        img = Image.blend(orig, img, TREAT_STRENGTH)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88, optimize=True)
        return buf.getvalue()
    except Exception as exc:  # noqa: BLE001 — never lose the image to a treatment error
        log.info("pptx image treatment skipped: %s", exc)
        return data


def _ink_blend(data: bytes, theme: "Theme") -> bytes:
    """A hand-drawn template's drawing laid into the slide's ground, as the page
    draws it (treatment.tsx, mix-blend-mode): multiplied onto a light board, so
    its white paper disappears, screened onto a dark one, so its dark ground
    does. Against the flat ground colour; the texture over it is faint."""
    try:
        from PIL import Image, ImageChops
        img = Image.open(io.BytesIO(data))
        img.load()
        img = img.convert("RGB")
        ground = Image.new("RGB", img.size, _rgb3(theme.bg))
        out = ImageChops.multiply(img, ground) if theme.light else ImageChops.screen(img, ground)
        buf = io.BytesIO()
        out.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception as exc:  # noqa: BLE001 — never lose the picture to a blend error
        log.info("pptx ink blend skipped: %s", exc)
        return data


def _is_drawing(url: str) -> bool:
    """A picture our image model drew (image_gen), not a found photo (treatment.tsx isDrawing)."""
    return bool(re.search(r"/illustrations/[0-9a-f]{64}\.png", url or ""))


def _picture_alpha(pic, opacity: float) -> None:
    """A picture drawn at `opacity` (a:alphaModFix on its blip)."""
    try:
        blip = pic._element.find(qn("p:blipFill")).find(qn("a:blip"))
        blip.append(parse_xml(f'<a:alphaModFix {nsdecls("a")} amt="{round(max(0.0, min(1.0, opacity)) * 100000)}"/>'))
    except Exception as exc:  # noqa: BLE001
        log.info("pptx picture alpha skipped: %s", exc)


# ----------------------------------------------------------------- parse
def _s(v, n: int = 400) -> str:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    return cut(v.strip().lstrip("-•* "), n) if isinstance(v, str) else ""   # so'z o'rtasida kesilmaydi


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        import re
        m = re.search(r"-?\d+(?:[.,]\d+)?", v.replace(" ", "").replace(" ", ""))
        if m:
            return float(m.group(0).replace(",", "."))
    return None


def parse(slide: dict) -> dict:
    p = {"title": "", "subtitle": "", "texts": [], "cards": [], "steps": [], "stats": [], "charts": [], "events": [],
         "table": None, "quote": None, "quadrants": [], "images": [], "agenda": []}
    words: List[dict] = []
    for e in slide.get("elements") or []:
        if not isinstance(e, dict):
            continue
        t = e.get("type")
        if t == "text" or (not t and isinstance(e.get("text"), str) and not e.get("card_title")):
            text = _s(e.get("text"), 1200)
            if not text:
                continue
            big = ((e.get("style") or {}).get("fontSize") or 0) >= 30
            if (e.get("role") == "title" or big) and not p["title"]:
                p["title"] = cut(text, 300)
            elif e.get("role") == "subtitle" and not p["subtitle"]:
                p["subtitle"] = cut(text, 300)
            elif e.get("role") == "agenda":
                p["agenda"] += [ln for ln in (_s(x, 120) for x in text.split("\n")) if ln][:3]
            else:
                p["texts"] += [ln for ln in (_s(x, 300) for x in text.split("\n")) if ln]
        elif t == "card" or e.get("card_title") or e.get("card_body"):
            title, body = _s(e.get("card_title"), 60), _s(e.get("card_body") or e.get("text"), 420)
            if title or body:
                p["cards"].append({"title": title, "body": body, "column": e.get("column")})
        elif t == "step" or e.get("step_title"):
            title = _s(e.get("step_title") or e.get("text"), 50)
            if title:
                p["steps"].append({"num": int(_num(e.get("step_num")) or len(p["steps"]) + 1), "title": title,
                                   "desc": _s(e.get("step_desc"), 260)})
        elif t == "stat" or e.get("stat_val"):
            val = _s(e.get("stat_val"), 16)
            if val and not any(ch.isdigit() for ch in val):
                # «Yagona», «Yuzlab» — raqam emas: katta raqam kartasida bo'sh ko'rinadi (pastda kartaga o'tadi)
                words.append({"title": val, "body": _s(e.get("stat_lbl"), 260)})
            elif val:
                p["stats"].append({"val": val, "lbl": _s(e.get("stat_lbl"), 80), "source": _s(e.get("source"), 80),
                                   "estimate": e.get("is_estimate") is True})
        elif t == "chart":
            c = _chart(e)
            if c:
                p["charts"].append(c)
        elif t == "event":
            title = _s(e.get("title"), 50)
            if title:
                p["events"].append({"date": _s(e.get("date"), 16), "title": title, "desc": _s(e.get("desc"), 260)})
        elif t == "table" and not p["table"]:
            cols = [_s(c, 30) for c in (e.get("columns") or [])][:4]
            rows = [[_s(c, 60) for c in r] for r in (e.get("rows") or []) if isinstance(r, list)]
            rows = [r for r in rows if len(r) == len(cols)][:6]
            if len(cols) >= 2 and rows:
                p["table"] = {"columns": cols, "rows": rows}
        elif t == "quote" and not p["quote"]:
            text = _s(e.get("text"), 240)
            if text:
                p["quote"] = {"text": text, "author": _s(e.get("author"), 60), "role": _s(e.get("author_role"), 60)}
        elif t == "quadrant" and len(p["quadrants"]) < 4:
            items = [_s(x, 90) for x in (e.get("items") or []) if _s(x, 90)][:4]
            title = _s(e.get("title"), 40)
            if title or items:
                p["quadrants"].append({"tag": _s(e.get("tag"), 3) or title[:1], "title": title, "items": items})
        elif t == "image" and e.get("role") != "picture" and str(e.get("url") or "").startswith("https://"):
            p["images"].append({"url": e["url"], "caption": _s(e.get("caption"), 120), "hero": e.get("role") == "hero",
                                "background": e.get("role") == "background",
                                "attribution": _s(e.get("attribution"), 160), "license": _s(e.get("license"), 40)})
    if not p["title"]:
        p["title"] = _s(slide.get("title"), 300)
    # so'zli «raqam»lar: raqamli statistika bo'lmasa kartaga aylanadi; bo'lsa raqam kartasida qoladi
    # (stat_grid slaydi faqat stats'ni chizadi — kartaga o'tgan bo'lsa yo'qolardi)
    if words and not p["stats"]:
        p["cards"].extend(words)
    else:
        p["stats"].extend({"val": w["title"], "lbl": cut(w["body"], 80), "source": "", "estimate": False}
                          for w in words)
    return p


def _chart(e: dict) -> Optional[dict]:
    ctype = e.get("chart_type") if e.get("chart_type") in ("bar", "column", "line", "pie", "donut") else "column"
    cats = [_s(c, 24) for c in (e.get("categories") or [])][:8]
    if len(cats) < 2:
        return None
    series = []
    for s in (e.get("series") or [])[:3]:
        if not isinstance(s, dict):
            continue
        vals = [_num(v) for v in (s.get("values") or [])]
        if len(vals) == len(cats) and all(v is not None for v in vals):
            series.append({"name": _s(s.get("name"), 30) or f"#{len(series) + 1}", "values": vals})
    if ctype in ("pie", "donut"):
        series = series[:1]
        if series and any(v < 0 for v in series[0]["values"]):
            return None
    if not series:
        return None
    return {"type": ctype, "title": _s(e.get("title"), 80), "unit": _s(e.get("unit"), 12), "categories": cats,
            "series": series, "source": _s(e.get("source"), 80), "estimate": e.get("is_estimate") is True or not _s(e.get("source"))}


# The Gamma-style structures (2026-11-18) are drawn by the page, whose snapshot is
# the usual download; this server fallback lays each out as its nearest classic.
_NEAREST = {"image_split": "image_showcase", "image_overlay": "image_showcase", "big_number": "stat_grid",
            "icon_grid": "bento_cards", "numbered_list": "bento_cards", "accent_side": "bento_cards",
            "statement": "bento_cards", "versus": "two_column"}


def layout_of(declared: str, p: dict, index: int, total: int) -> str:
    """Mirror of resolveLayout() in schema.ts."""
    declared = _NEAREST.get(declared, declared)
    content_imgs = [i for i in p["images"] if not i.get("background")]
    has = {
        "title": True, "closing": True,
        "hero_image": any(i["hero"] for i in content_imgs) or (index == 0 and bool(content_imgs)),
        "chart_focus": bool(p["charts"]), "timeline": len(p["events"]) >= 2, "comparison_table": bool(p["table"]),
        "quote": bool(p["quote"]), "flowchart": len(p["steps"]) >= 2, "stat_grid": bool(p["stats"]),
        "image_showcase": bool(content_imgs), "two_column": any(c.get("column") for c in p["cards"]),
        "bento_cards": bool(p["cards"] or p["texts"]),
        "matrix": len(p["quadrants"]) >= 3, "pyramid": bool(p["subtitle"]) and len(p["cards"]) >= 2,
    }
    if declared in has and has[declared]:
        return declared
    if index == 0:
        return "hero_image" if has["hero_image"] else "title"
    for name in ("matrix", "chart_focus", "timeline", "comparison_table", "quote", "flowchart", "stat_grid",
                 "image_showcase", "two_column"):
        if has[name]:
            return name
    return "closing" if index == total - 1 and total > 1 else "bento_cards"


# ------------------------------------------------------------- primitives
class Canvas:
    def __init__(self, slide, theme: Theme, images: Dict[str, bytes], labels: Dict[str, str]):
        self.slide, self.t, self.images, self.l = slide, theme, images, labels

    def text(self, x, y, w, h, text, size, color, *, font=SANS, bold=False, italic=False,
             align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, spacing: Optional[float] = None):
        box = self.slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = anchor
        para = tf.paragraphs[0]
        para.alignment = align
        if spacing:
            para.line_spacing = spacing
        # eng uzun so'z quti kengligiga sig'masa — so'z bo'linmasin («konsolidatsi/ya»), shrift kichrayadi
        longest = max((len(wd) for wd in str(text).split()), default=0)
        em = EM_BOLD if bold else EM_BODY
        if longest and longest * size * em > w > 0:
            size = max(size * 0.6, w / (longest * em))
        run = para.add_run()
        run.text = text
        f = run.font
        f.size, f.bold, f.italic, f.name = fpt(size), bold, italic, (self.t.display if font == DISPLAY else font)
        f.color.rgb = rgb(color)
        if bold and size >= 24:
            # tracking in 1/100 pt: about -0.025em, as on the web stage
            run._r.get_or_add_rPr().set("spc", str(int(-0.025 * size * 0.75 * 100)))
        return box

    def rect(self, x, y, w, h, fill: Optional[str], line: Optional[str] = None, *, rounded=True, shape=None):
        kind = shape or (MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE)
        s = self.slide.shapes.add_shape(kind, px(x), px(y), px(w), px(h))
        if kind == MSO_SHAPE.ROUNDED_RECTANGLE:
            s.adjustments[0] = min(0.5, 14 / max(1, min(w, h)))
        if fill:
            s.fill.solid()
            s.fill.fore_color.rgb = rgb(fill)
        else:
            s.fill.background()
        if line:
            s.line.color.rgb = rgb(line)
            s.line.width = Pt(0.75)
        else:
            s.line.fill.background()
        s.shadow.inherit = False
        return s

    def card(self, x, y, w, h):
        return self.rect(x, y, w, h, self.t.card, self.t.border)

    def bar(self, x, y, w, h, color):
        return self.rect(x, y, w, h, color, rounded=False)

    def line(self, x1, y1, x2, y2, color, width=1.5, dash=False):
        c = self.slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, px(x1), px(y1), px(x2), px(y2))
        c.line.color.rgb = rgb(color)
        c.line.width = Pt(width)
        if dash:
            from pptx.enum.dml import MSO_LINE
            c.line.dash_style = MSO_LINE.DASH
        return c

    def picture(self, url: str, x, y, w, h, cover=True) -> bool:
        data = self.images.get(url)
        if not data:
            return False
        try:
            from pptx.parts.image import Image as PImage
            iw, ih = PImage.from_blob(data).size
            if not iw or not ih:
                return False
            if self.t.image_treat == "ink" and _is_drawing(url):
                # a hand-drawn template's own drawing: whole, laid into the board
                data, cover = _ink_blend(data, self.t), False
            if cover:
                data = _treat_image(data, self.t)
                pic = self.slide.shapes.add_picture(io.BytesIO(data), px(x), px(y), px(w), px(h))
                img_r, box_r = iw / ih, w / h
                if img_r > box_r:
                    cut = (1 - box_r / img_r) / 2
                    pic.crop_left = pic.crop_right = cut
                else:
                    # vertikal kesish: yuqori qism (yuzlar, obyekt boshi) saqlanadi — 30/70
                    cut = 1 - img_r / box_r
                    pic.crop_top, pic.crop_bottom = cut * 0.3, cut * 0.7
            else:
                scale = min(w / iw, h / ih)
                fw, fh = iw * scale, ih * scale
                self.slide.shapes.add_picture(io.BytesIO(data), px(x + (w - fw) / 2), px(y + (h - fh) / 2), px(fw), px(fh))
            return True
        except Exception as exc:  # noqa: BLE001 — unsupported format (webp…) → no picture
            log.info("pptx picture skipped (%s): %s", url[:60], exc)
            return False


def _no_frame(chart) -> None:
    """Transparent chart area without the default border, so the chart sits
    on the slide like the web one instead of in a white box."""
    space = chart._chartSpace
    old = space.find(qn("c:spPr"))
    if old is not None:
        space.remove(old)
    sp = parse_xml(f'<c:spPr {nsdecls("c", "a")}><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>')
    space.find(qn("c:chart")).addnext(sp)
    plot_area = space.find(qn("c:chart")).find(qn("c:plotArea"))
    old = plot_area.find(qn("c:spPr"))
    if old is not None:
        plot_area.remove(old)
    inner = parse_xml(f'<c:spPr {nsdecls("c", "a")}><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>')
    ext = plot_area.find(qn("c:extLst"))
    ext.addprevious(inner) if ext is not None else plot_area.append(inner)


# ---------------------------------------------------------------- layouts
def header(c: Canvas, p: dict, index: int, layout: str) -> None:
    """The title block in the template's header style (SlideRenderer Header).
    `split` (a title column beside the body) is the web stage's layout; here it
    is the eyebrow form above a full-width body, so every block keeps its size."""
    t = c.t
    subtitle = p["subtitle"] if layout != "pyramid" else ""
    if t.header == "rail":
        c.bar(PAD_X - 34, PAD_TOP + 30, 4, H - PAD_TOP - 30 - PAD_BOTTOM - FOOT_H - 10, t.accent)
    if t.header in ("eyebrow", "split"):
        label = cut(subtitle, 110).upper() if subtitle else f"{index + 1:02d}"
        c.text(PAD_X, PAD_TOP + 34, BODY_W, 22, label, 14, t.accent, font=SANS if subtitle else MONO, bold=True)
    else:
        c.text(PAD_X, PAD_TOP + 34, 40, 22, f"{index + 1:02d}", 15, t.accent, font=MONO, bold=True)
        c.bar(PAD_X + 40, PAD_TOP + 45, 28, 2, _mix(t.bg, t.accent, 0.6))
        if subtitle:
            c.text(PAD_X + 80, PAD_TOP + 34, 900, 22, cut(subtitle, 110), 15, t.muted)
    size = 36 if len(p["title"]) > 60 else 44
    c.text(PAD_X, PAD_TOP + 62, BODY_W, HEAD_H - 62, p["title"], size, t.fg, font=DISPLAY, bold=True, anchor=MSO_ANCHOR.BOTTOM, spacing=1.0)
    if t.ink != "none":  # the marker underline of the hand-drawn templates
        c.bar(PAD_X, PAD_TOP + HEAD_H + 4, min(520, 120 + len(p["title"]) * 9), 3, t.accent)


def footer(c: Canvas, index: int, total: int, deck_title: str) -> None:
    c.text(PAD_X, FOOT_Y + 6, 800, 20, cut(deck_title, 120), 13, c.t.muted)
    c.text(W - PAD_X - 200, FOOT_Y + 6, 200, 20, f"{index + 1:02d} / {total:02d}", 13, c.t.muted, font=MONO, align=PP_ALIGN.RIGHT)


def side_notes(c: Canvas, p: dict, x, y, w, h, max_n: int) -> None:
    notes = [(cd["title"], cd["body"]) for cd in p["cards"]] + [("", tx) for tx in p["texts"]]
    notes = notes[:max_n]
    if not notes:
        return
    slot = h / len(notes)
    for i, (title, body) in enumerate(notes):
        ny = y + i * slot + max(0, (slot - 120) / 2)
        c.bar(x, ny, 2, 110, c.t.accent if i == 0 else c.t.border)
        ty = ny
        if title:
            c.text(x + 20, ty, w - 20, 32, title, 22, c.t.fg, font=DISPLAY, bold=True)
            ty += 36
        if body:
            c.text(x + 20, ty, w - 20, 110 - (ty - ny), body, 17, c.t.muted, spacing=1.15)


def cards_grid(c: Canvas, cards: List[dict], x=PAD_X, y=BODY_Y, w=BODY_W, h=BODY_H) -> None:
    """Kartalar: shrift va karta balandligi kontentga qarab — bo'sh quti ham, toshgan matn ham yo'q."""
    lst = cards[:6]
    n = len(lst)
    if not n:
        return
    cols = n if n <= 2 else (2 if n == 4 else 3)
    rows = (n + cols - 1) // cols
    gap = 20
    cw = (w - gap * (cols - 1)) / cols
    avail = (h - gap * (rows - 1)) / rows
    inner = cw - 56
    ts = 28 if n <= 3 else 24 if n <= 4 else 21
    top = 64 if c.t.card_style == "numbered" else 50      # aksent belgisi / raqam ostidan
    # uzun karta sarlavhasi (60 belgigacha) 2 qatorga sig'masa shrift kichrayadi — kesilmaydi
    ts = fit([cd["title"] for cd in lst], inner, (3 if n <= 3 else 2) * ts * 1.2, ts, 17, em=EM_BOLD, spacing=1.0)
    t_h = max(text_h(cd["title"], inner, ts, em=EM_BOLD, spacing=1.0) for cd in lst)
    body_room = avail - top - t_h - 12 - 26
    # matn hech qachon sarlavhadan katta bo'lmaydi (ierarxiya)
    bs = fit([cd["body"] for cd in lst], inner, body_room, min(24 if n <= 3 else 21 if n <= 4 else 18, ts - 3), 15)
    need = top + t_h + 12 + max(text_h(cd["body"], inner, bs) for cd in lst) + 30
    ch = max(min(avail, need), 150)
    oy = y + (h - (ch * rows + gap * (rows - 1))) / 2
    for i, cd in enumerate(lst):
        cx, cy = x + (i % cols) * (cw + gap), oy + (i // cols) * (ch + gap)
        style = c.t.card_style
        if style == "outline":
            c.rect(cx, cy, cw, ch, None, c.t.border, rounded=False)
        elif style == "sketch":
            c.rect(cx, cy, cw, ch, None, c.t.accent2, rounded=False)
        elif style == "accent_top":
            c.rect(cx, cy, cw, ch, c.t.card, None, rounded=False)
            c.bar(cx, cy, cw, 3, c.t.accent)
        elif style == "numbered":
            c.bar(cx, cy, cw, 1, c.t.border)
        else:
            c.card(cx, cy, cw, ch)
        if style == "numbered":
            c.text(cx, cy + 14, 120, 40, f"{i + 1:02d}", 34, c.t.accent, font=DISPLAY, bold=True)
        else:
            c.bar(cx + 28, cy + 26, 32, 4, c.t.accent)
        ty = cy + top
        if cd["title"]:
            c.text(cx + 28, ty, inner, t_h + 6, cd["title"], ts, c.t.fg, font=DISPLAY, bold=True, spacing=1.0)
            ty += t_h + 12
        if cd["body"]:
            c.text(cx + 28, ty, inner, cy + ch - ty - 16, cd["body"], bs, c.t.muted, spacing=1.15)


def bullets(c: Canvas, items: List[str], x=PAD_X, y=BODY_Y, w=BODY_W, h=BODY_H, size=24) -> None:
    lst = items[:6]
    if not lst:
        return
    longest = max(len(i) for i in lst)
    # Short points keep their 80 px rhythm; long ones ("Ko'p" text) share the whole height in smaller type.
    slot = h / len(lst) if longest > 90 else min(80, h / len(lst))
    if longest > 90:
        size = min(size, 17 if longest > 160 else 19)
    oy = y + (h - slot * len(lst)) / 2
    for i, item in enumerate(lst):
        c.text(x, oy + i * slot + 5, 40, 24, f"{i + 1:02d}", 16, c.t.accent, font=MONO, bold=True)
        c.text(x + 48, oy + i * slot, w - 48, slot - 6, item, size, c.t.fg, spacing=1.1)


def outline_list(c: Canvas, items: List[str], x=PAD_X, y=BODY_Y, w=BODY_W, h=BODY_H) -> None:
    """«Reja» slaydi: raqamlangan bo'limlar ro'yxati, qatorlar orasida ingichka chiziq. Oltitagacha
    band — bitta ustun, ko'p bo'lsa ikki ustun; shrift hamma band sig'adigan eng katta o'lchamda."""
    lst = [i for i in items if i][:18]
    n = len(lst)
    if not n:
        return
    cols = 1 if n <= 6 else 2
    rows = (n + cols - 1) // cols
    gap = 48
    cw = (w - gap * (cols - 1)) / cols
    slot = min(h / rows, 78)
    num_w = 64 if cols == 1 else 52
    size = fit(lst, cw - num_w, slot - 14, 28 if cols == 1 else 22, 14, spacing=1.05)
    oy = y + (h - slot * rows) / 2
    for i, item in enumerate(lst):
        col, row = divmod(i, rows)
        ix, iy = x + col * (cw + gap), oy + row * slot
        c.text(ix, iy, num_w, slot, f"{i + 1:02d}", size, c.t.accent, font=MONO, bold=True, anchor=MSO_ANCHOR.MIDDLE)
        c.text(ix + num_w, iy, cw - num_w, slot, item, size, c.t.fg, font=DISPLAY, anchor=MSO_ANCHOR.MIDDLE,
               spacing=1.05)
        if row < rows - 1:
            c.bar(ix, iy + slot - 1, cw, 1, c.t.border)


def chart_block(c: Canvas, ch: dict, x, y, w, h) -> None:
    t = c.t
    top = y
    if ch["title"]:
        c.text(x, y, w, 26, ch["title"] + (f", {ch['unit']}" if ch["unit"] else ""), 17, t.fg, font=DISPLAY, bold=True)
        top += 34
    foot = 0  # no source / estimate footnote under charts
    kind = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS,
            "pie": XL_CHART_TYPE.PIE, "donut": XL_CHART_TYPE.DOUGHNUT}[ch["type"]]
    data = CategoryChartData()
    data.categories = ch["categories"]
    for s in ch["series"]:
        data.add_series(s["name"], s["values"])
    gf = c.slide.shapes.add_chart(kind, px(x), px(top), px(w), px(h - (top - y) - foot), data)
    chart = gf.chart
    _no_frame(chart)
    chart.font.size = Pt(11)
    chart.font.name = SANS
    chart.font.color.rgb = rgb(t.muted)
    round_ = ch["type"] in ("pie", "donut")
    chart.has_legend = round_ or len(ch["series"]) > 1
    if chart.has_legend:
        # Right is the default; writing it explicitly yields XML that macOS
        # Quick Look / Keynote preview refuse to draw at all.
        if not round_:
            chart.legend.position = XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(11)
        chart.legend.font.color.rgb = rgb(t.fg)
    plot = chart.plots[0]
    if round_:
        plot.vary_by_categories = True
        series = plot.series[0]
        for j, _ in enumerate(ch["categories"]):
            pt_ = series.points[j]
            pt_.format.fill.solid()
            pt_.format.fill.fore_color.rgb = rgb(t.series[j % len(t.series)])
            pt_.format.line.color.rgb = rgb(t.bg)
        plot.has_data_labels = True
        plot.data_labels.show_percentage = True
        plot.data_labels.show_value = False
        plot.data_labels.number_format = "0%"
        plot.data_labels.number_format_is_linked = False
        plot.data_labels.font.size = Pt(11)
        plot.data_labels.font.color.rgb = rgb(t.fg)
    else:
        if hasattr(plot, "gap_width"):
            plot.gap_width = 60
        for i, series in enumerate(plot.series):
            color = rgb(t.series[i % len(t.series)])
            if ch["type"] == "line":
                series.format.line.color.rgb = color
                series.format.line.width = Pt(2.5)
                series.smooth = False
                series.marker.format.fill.solid()
                series.marker.format.fill.fore_color.rgb = color
                series.marker.format.line.color.rgb = color
            else:
                series.format.fill.solid()
                series.format.fill.fore_color.rgb = color
        if len(ch["series"]) == 1:
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.font.size = Pt(11)
            dl.font.color.rgb = rgb(t.fg)
            dl.number_format = "#,##0.##"
            dl.number_format_is_linked = False
            if ch["type"] != "line":
                dl.position = XL_LABEL_POSITION.OUTSIDE_END
        va, ca = chart.value_axis, chart.category_axis
        va.has_major_gridlines = True
        va.major_gridlines.format.line.color.rgb = rgb(_mix(t.bg, t.fg, 0.1))
        va.format.line.fill.background()
        va.tick_labels.font.size = Pt(10)
        va.tick_labels.font.color.rgb = rgb(t.muted)
        ca.format.line.color.rgb = rgb(_mix(t.bg, t.fg, 0.2))
        ca.tick_labels.font.size = Pt(11)
        ca.tick_labels.font.color.rgb = rgb(t.fg)


def timeline(c: Canvas, events: List[dict], bx: float = PAD_X, bw: float = BODY_W) -> None:
    lst = events[:6]
    n = len(lst)
    col = bw / n
    axis_y = BODY_Y + 130
    c.bar(bx + col / 2, axis_y - 1, col * (n - 1), 2, _mix(c.t.bg, c.t.accent, 0.5))
    for i, ev in enumerate(lst):
        cx = bx + col * i + col / 2
        c.text(cx - col / 2 + 8, axis_y - 66, col - 16, 34, ev["date"], 24, c.t.accent, font=MONO, bold=True, align=PP_ALIGN.CENTER)
        c.rect(cx - 9, axis_y - 9, 18, 18, c.t.bg, c.t.accent, shape=MSO_SHAPE.OVAL).line.width = Pt(2)
        c.text(cx - col / 2 + 10, axis_y + 34, col - 20, 56, ev["title"], 20, c.t.fg, font=DISPLAY, bold=True, align=PP_ALIGN.CENTER)
        if ev["desc"]:
            c.text(cx - col / 2 + 10, axis_y + 96, col - 20, 150, ev["desc"], 15, c.t.muted, align=PP_ALIGN.CENTER, spacing=1.15)


def table(c: Canvas, tb: dict, bx: float = PAD_X, bw: float = BODY_W) -> None:
    t = c.t
    cols, rows = tb["columns"], tb["rows"]
    row_h = min(64, BODY_H / (len(rows) + 1))
    shape = c.slide.shapes.add_table(len(rows) + 1, len(cols), px(bx), px(BODY_Y), px(bw), px(row_h * (len(rows) + 1)))
    tbl = shape.table
    # drop the built-in style so our fills are what you see
    tbl_pr = shape._element.graphic.graphicData.tbl.tblPr
    tbl_pr.set("bandRow", "0")
    tbl_pr.set("firstRow", "0")
    for r in range(len(rows) + 1):
        tbl.rows[r].height = px(row_h)
        for k in range(len(cols)):
            cell = tbl.cell(r, k)
            head = r == 0
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(t.accent if head else (t.card if r % 2 else t.bg))
            cell.margin_left = cell.margin_right = px(18)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            para = tf.paragraphs[0]
            run = para.add_run()
            run.text = cols[k] if head else rows[r - 1][k]
            run.font.size = fpt(16 if head else 17)
            run.font.bold = head or k == 0
            run.font.name = t.display if head or k == 0 else SANS
            run.font.color.rgb = rgb(t.on_accent if head else t.fg)


def flow(c: Canvas, steps: List[dict], bx: float = PAD_X, bw: float = BODY_W) -> None:
    lst = steps[:5]
    n = len(lst)
    gap = 20
    w = (bw - gap * (n - 1)) / n
    inner = w - 40
    ts = fit([st["title"] for st in lst], inner, 3 * 22 * 1.2, 22 if n <= 3 else 20, 13, em=EM_BOLD, spacing=1.0)
    t_h = max(text_h(st["title"], inner, ts, em=EM_BOLD, spacing=1.0) for st in lst)
    room = BODY_H - 78 - 22 - t_h - 14 - 24
    ds = fit([st["desc"] for st in lst], inner, room, 19 if n <= 3 else 17, 12)
    card_h = max(90, min(BODY_H - 78, 22 + t_h + 14 + max(text_h(st["desc"], inner, ds) for st in lst) + 26))
    top = BODY_Y + max(0, (BODY_H - 78 - card_h) / 2)
    c.line(bx + w / 2, top + 28, bx + bw - w / 2, top + 28, c.t.accent, 1.5, dash=True)
    for i, st in enumerate(lst):
        x = bx + i * (w + gap)
        circle = c.rect(x + w / 2 - 28, top, 56, 56, c.t.bg, c.t.accent, shape=MSO_SHAPE.OVAL)
        circle.line.width = Pt(2)
        c.text(x + w / 2 - 28, top, 56, 56, f"{st['num']:02d}", 22, c.t.accent, font=MONO, bold=True,
               align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        c.card(x, top + 78, w, card_h)
        c.text(x + 20, top + 100, inner, t_h + 6, st["title"], ts, c.t.fg, font=DISPLAY, bold=True, spacing=1.0)
        if st["desc"]:
            c.text(x + 20, top + 100 + t_h + 14, inner, card_h - t_h - 50, st["desc"], ds, c.t.muted, spacing=1.15)


def stat_grid(c: Canvas, stats: List[dict], bx: float = PAD_X, bw: float = BODY_W) -> None:
    lst = stats[:4]
    n = len(lst)
    gap = 20
    w = min((bw - gap * (n - 1)) / n, 520)        # bitta-ikkita raqam butun kenglikka cho'zilmaydi
    x0 = bx + (bw - (w * n + gap * (n - 1))) / 2
    inner = w - 56
    longest = max(len(s["val"]) for s in lst)
    size = min(96 if n == 1 else 84 if n == 2 else 68 if n == 3 else 56, int(inner / (0.7 * max(1, longest))))
    ls = fit([s["lbl"] for s in lst], inner, 120, 22 if n <= 3 else 19, 16)
    lbl_h = max(text_h(s["lbl"], inner, ls) for s in lst)
    h = 40 + size * 1.25 + 18 + lbl_h + 40
    top = BODY_Y + max(0, (BODY_H - h) / 2 - 10)
    for i, s in enumerate(lst):
        x = x0 + i * (w + gap)
        c.card(x, top, w, h)
        c.text(x + 28, top + 36, inner, size * 1.3, s["val"], size, c.t.accent, font=MONO, bold=True)
        c.text(x + 28, top + 40 + size * 1.25 + 18, inner, lbl_h + 10, s["lbl"], ls, c.t.fg, spacing=1.15)


def _est_lines(text: str, w: float, size: float, em: float) -> int:
    """Taxminiy qator soni (so'z bo'yicha o'rash): em — belgining o'rtacha kengligi / shrift o'lchami."""
    per = max(8, int(w / (size * em)))
    lines, cur = 1, 0
    for word in str(text).split():
        add = len(word) + (1 if cur else 0)
        if cur + add > per:
            lines, cur = lines + 1, len(word)
        else:
            cur += add
    return lines


# Arial'ning o'rtacha belgi kengligi (shrift o'lchamiga nisbatan): oddiy matn ~0.5, qalin sarlavha ~0.56.
# Keynote render bilan tekshirilgan (tools/deck_review); biroz zaxira bilan — toshib chiqmasin.
EM_BODY, EM_BOLD = 0.52, 0.58


def text_h(text: str, w: float, size: float, *, em: float = EM_BODY, spacing: float = 1.15) -> float:
    """Matn bloki balandligi (px): qatorlar × qator balandligi."""
    return _est_lines(text, w, size, em) * size * 1.2 * spacing if text else 0.0


def fit(texts, w: float, h: float, size: float, min_size: float, *, em: float = EM_BODY,
        spacing: float = 1.15) -> float:
    """Hamma matn (bitta o'lcham bilan) h ga sig'adigan eng katta shrift — bir xil kartalar bir xil o'lchamda."""
    texts = [t for t in (texts if isinstance(texts, (list, tuple)) else [texts]) if t]
    s = size
    while s > min_size and any(text_h(t, w, s, em=em, spacing=spacing) > h for t in texts):
        s -= 1
    return s


def two_column(c: Canvas, cards: List[dict], bx: float = PAD_X, bw: float = BODY_W) -> None:
    left = [cd for cd in cards if cd.get("column") != "right"][:3]
    right = [cd for cd in cards if cd.get("column") == "right"][:3]
    if not right:
        half = (len(left) + 1) // 2
        left, right = left[:half], left[half:]
    w = (bw - 80) / 2
    inner = w - 64
    items = left + right
    per = max(len(left), len(right), 1)
    room = (BODY_H - 56) / per
    t_hs = {id(cd): min(2, _est_lines(cd["title"], inner, 23, EM_BOLD)) * 30 if cd["title"] else 0 for cd in items}
    bs = fit([cd["body"] for cd in items], inner, room - max(t_hs.values(), default=0) - 30, 21, 12)

    def item_h(cd):
        return t_hs[id(cd)] + (8 + text_h(cd["body"], inner, bs) if cd["body"] else 0)

    def cols_h():
        return [sum(item_h(cd) for cd in lst) + 28 * max(0, len(lst) - 1) for lst in (left, right)]

    while bs > 12 and max(cols_h()) + 64 > BODY_H:   # ustun to'liq sig'sin (bir nechta karta bo'lsa)
        bs -= 1
    col_h = cols_h()
    card_h = min(BODY_H, max(col_h) + 64)
    top = BODY_Y + (BODY_H - card_h) / 2
    for k, (lst, tone) in enumerate(((left, c.t.accent), (right, c.t.muted))):
        x = bx + k * (w + 80)
        c.card(x, top, w, card_h)
        c.bar(x, top, w, 3, tone)
        y = top + 32
        for cd in lst:
            head = t_hs[id(cd)]
            if cd["title"]:
                c.text(x + 32, y, inner, head + 4, cd["title"], 23, c.t.fg, font=DISPLAY, bold=True, spacing=0.95)
            if cd["body"]:
                bh = text_h(cd["body"], inner, bs)
                c.text(x + 32, y + head + 8, inner, bh + 8, cd["body"], bs, c.t.muted, spacing=1.15)
            y += item_h(cd) + 28
    pill = c.rect(bx + bw / 2 - 26, top + card_h / 2 - 18, 52, 36, c.t.bg, c.t.border, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
    pill.adjustments[0] = 0.5
    c.text(bx + bw / 2 - 26, top + card_h / 2 - 18, 52, 36, "vs", 15, c.t.muted, font=MONO, bold=True,
           align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)


def matrix(c: Canvas, quads: List[dict], bx: float = PAD_X, bw: float = BODY_W) -> None:
    gap = 16
    w, h = (bw - gap) / 2, (BODY_H - gap) / 2
    for i, q in enumerate(quads[:4]):
        x, y = bx + (i % 2) * (w + gap), BODY_Y + (i // 2) * (h + gap)
        tone = c.t.accent if i % 2 == 0 else c.t.muted
        c.card(x, y, w, h)
        c.bar(x, y, 3, h, tone)
        c.text(x + 28, y, 70, h, q["tag"], 64, tone, font=MONO, bold=True, anchor=MSO_ANCHOR.MIDDLE)
        c.text(x + 110, y + 26, w - 140, 34, q["title"], 24, c.t.fg, font=DISPLAY, bold=True)
        box = c.text(x + 110, y + 66, w - 140, h - 80, "", 17, c.t.muted)
        tf = box.text_frame
        for k, item in enumerate(q["items"]):
            para = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
            para.space_after = Pt(4)
            mark = para.add_run()
            mark.text = "▪  "
            mark.font.size, mark.font.color.rgb = fpt(14), rgb(tone)
            run = para.add_run()
            run.text = item
            run.font.size, run.font.name = fpt(17), SANS
            run.font.color.rgb = rgb(c.t.muted)


def pyramid(c: Canvas, thesis: str, cards: List[dict], bx: float = PAD_X, bw: float = BODY_W) -> None:
    pillars = cards[:4]
    n = len(pillars)
    th_w, th_h = min(900, bw), 84
    top = BODY_Y + 20
    box = c.rect(bx + (bw - th_w) / 2, top, th_w, th_h, c.t.accent_soft, c.t.accent)
    box.line.width = Pt(1.25)
    c.text(bx + (bw - th_w) / 2 + 30, top, th_w - 60, th_h, thesis, 26, c.t.fg, font=DISPLAY, bold=True,
           align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    gap = 20
    w = (bw - gap * (n - 1)) / n
    mid = top + th_h + 26
    p_top = top + th_h + 52
    centres = [bx + i * (w + gap) + w / 2 for i in range(n)]
    c.line(bx + bw / 2, top + th_h, bx + bw / 2, mid, c.t.accent)
    if n > 1:
        c.line(centres[0], mid, centres[-1], mid, c.t.accent)
    for i, cd in enumerate(pillars):
        x = bx + i * (w + gap)
        c.line(centres[i], mid, centres[i], p_top, c.t.accent)
        c.card(x, p_top, w, BODY_Y + BODY_H - p_top)
        c.bar(x, p_top, w, 3, c.t.accent)
        c.text(x + 26, p_top + 22, 60, 22, f"{i + 1:02d}", 15, c.t.muted, font=MONO, bold=True)
        if cd["title"]:
            c.text(x + 26, p_top + 52, w - 52, 60, cd["title"], 23, c.t.fg, font=DISPLAY, bold=True)
        if cd["body"]:
            c.text(x + 26, p_top + 118, w - 52, BODY_Y + BODY_H - p_top - 130, cd["body"], 17, c.t.muted, spacing=1.15)


def image_with_notes(c: Canvas, p: dict) -> None:
    img = next((i for i in p["images"] if not i["hero"] and not i.get("background")), None)
    if not img:  # a background-only slide never reaches here, but never crash
        if p["cards"]:
            cards_grid(c, p["cards"])
        else:
            bullets(c, p["texts"])
        return
    iw = BODY_W * 1.15 / 2.15 - 22
    shown = c.picture(img["url"], PAD_X, BODY_Y, iw, BODY_H - 24, cover=True)
    if shown:
        cap = img["caption"] or ""
        if img["attribution"]:
            cap = (cap + " · " if cap else "") + img["attribution"] + (f", {img['license']}" if img["license"] else "")
        c.text(PAD_X, BODY_Y + BODY_H - 18, iw, 18, cut(cap, 150), 11, c.t.muted, italic=True)
        side_notes(c, p, PAD_X + iw + 44, BODY_Y, BODY_W - iw - 44, BODY_H, 3)
    elif p["cards"]:
        cards_grid(c, p["cards"])
    else:
        bullets(c, p["texts"])


# ----------------------------------------------------------------- slides
def _agenda(c: Canvas, items: List[str], y: float, num: str, ink: str, step: int = 390) -> None:
    """The cover's agenda — the first section titles, so it is not bare
    (mirrors SlideRenderer Agenda). Two lines at most, clear of the meta line
    under it; on a photo cover a narrower `step` keeps it on the dark side."""
    for i, a in enumerate(items[:3]):
        ax = PAD_X + 24 + i * step
        c.text(ax, y, 40, 24, f"{i + 1:02d}", 15, num, font=MONO, bold=True)
        c.text(ax + 34, y, step - 50, 48, a, 16, ink, spacing=1.1)


def title_slide(c: Canvas, p: dict, total: int) -> None:
    """The cover in the template's cover style (SlideRenderer TitleSlide)."""
    t = c.t
    cover = t.cover
    size = 60 if len(p["title"]) > 50 else 76
    meta = " · ".join(p["texts"][:2])
    count = f"{total:02d} {c.l['slides']}"
    if cover == "editorial":
        c.bar(PAD_X + 8, PAD_TOP + 8, W - 2 * (PAD_X + 8), 2, t.fg)
        if meta:
            c.text(PAD_X + 8, PAD_TOP + 22, 900, 24, meta, 15, t.muted)
        c.text(W - PAD_X - 208, PAD_TOP + 22, 200, 24, count, 15, t.accent, font=MONO, bold=True, align=PP_ALIGN.RIGHT)
        big = 72 if len(p["title"]) > 40 else 88
        top = 330 if p["subtitle"] else 400
        c.text(PAD_X + 8, top - 160, W - 2 * (PAD_X + 8), 300, p["title"], big, t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=0.92)
        if p["subtitle"]:
            c.text(PAD_X + 8, top + 150, 900, 70, p["subtitle"], 24, t.muted, spacing=1.15)
        _agenda(c, p["agenda"], H - PAD_BOTTOM - 64, t.accent, t.muted)
        return
    if cover == "dark_panel":
        # the title in white on a deep shade of the accent (SlideRenderer dark_panel)
        deep = _mix(t.accent, "000000", 0.62)
        pw = round(W * 0.52)
        c.bar(0, 0, pw, H, deep)
        c.text(PAD_X + 8, 170, pw - PAD_X - 64, 300, p["title"], 52 if len(p["title"]) > 40 else 62, "FFFFFF",
               font=DISPLAY, bold=True, spacing=0.95, anchor=MSO_ANCHOR.BOTTOM)
        c.bar(PAD_X + 8, 492, 88, 5, t.accent)
        if p["subtitle"]:
            c.text(PAD_X + 8, 516, pw - PAD_X - 64, 90, p["subtitle"], 22, "DBDBDB", spacing=1.15)
        if meta:
            c.text(pw + 48, H - PAD_BOTTOM - 40, W - pw - 48 - PAD_X - 210, 24, meta, 16, t.muted)
        c.text(W - PAD_X - 200, H - PAD_BOTTOM - 40, 200, 24, count, 16, t.muted, font=MONO, align=PP_ALIGN.RIGHT)
        return
    if cover in ("spot", "poster"):
        x, w = PAD_X + 24, W - 2 * (PAD_X + 24)
        if cover == "spot":
            c.text(x, 210, w, 230, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=0.95,
                   align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.BOTTOM)
            c.bar(W / 2 - 36, 466, 72, 4, t.accent)
            if p["subtitle"]:
                c.text(x + 100, 490, w - 200, 70, p["subtitle"], 24, t.muted, spacing=1.15, align=PP_ALIGN.CENTER)
        else:
            c.bar(x, PAD_TOP + 24, 120, 8, t.accent)
            big = 76 if len(p["title"]) > 40 else 96
            top = 300 if p["subtitle"] else 360
            c.text(x, top - 160, w, 300, p["title"], big, t.fg, font=DISPLAY, bold=True, spacing=0.92, anchor=MSO_ANCHOR.BOTTOM)
            if p["subtitle"]:
                c.text(x, top + 150, 900, 70, p["subtitle"], 24, t.muted, spacing=1.15)
        if meta:
            c.text(PAD_X + 24, H - PAD_BOTTOM - 40, 900, 24, meta, 16, t.muted)
        c.text(W - PAD_X - 224, H - PAD_BOTTOM - 40, 200, 24, count, 16, t.muted, font=MONO, align=PP_ALIGN.RIGHT)
        return
    if cover == "center":
        x, w = PAD_X + 24, W - 2 * (PAD_X + 24)
        if t.ink == "none":
            c.bar(W / 2 - 60, 196, 120, 1.5, t.accent)
        c.text(x, 220, w, 230, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=0.95,
               align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        c.bar(W / 2 - 60, 462, 120, 1.5 if t.ink == "none" else 3, t.accent)
        if p["subtitle"]:
            c.text(x + 100, 482, w - 200, 70, p["subtitle"], 24, t.accent2 if t.ink != "none" else t.muted,
                   spacing=1.15, align=PP_ALIGN.CENTER)
        _agenda(c, p["agenda"], 584, t.accent, t.muted)
    elif cover == "split":
        # colour only on the block; the title sits on the page beside it
        c.bar(0, 0, round(W * 0.38), H, t.accent)
        x = round(W * 0.38) + 64
        c.text(x, 200, W - x - PAD_X, 260, p["title"], size - 8, t.fg, font=DISPLAY, bold=True, spacing=0.95,
               anchor=MSO_ANCHOR.BOTTOM)
        if p["subtitle"]:
            c.text(x, 480, W - x - PAD_X, 80, p["subtitle"], 24, t.muted, spacing=1.15)
        if meta:
            c.text(x, H - PAD_BOTTOM - 40, W - x - PAD_X - 210, 24, meta, 16, t.muted)
        c.text(W - PAD_X - 200, H - PAD_BOTTOM - 40, 200, 24, count, 16, t.muted, font=MONO, align=PP_ALIGN.RIGHT)
        return
    else:
        if t.ink == "none":
            c.bar(PAD_X + 24, 210, 64, 4, t.accent)
        c.text(PAD_X + 24, 240, 1000, 240, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=0.95)
        if t.ink != "none":
            c.bar(PAD_X + 24, 476, min(720, 160 + len(p["title"]) * 12), 3, t.accent)
        if p["subtitle"]:
            c.text(PAD_X + 24, 490, 860, 80, p["subtitle"], 26, t.muted, spacing=1.15)
        _agenda(c, p["agenda"], 584, t.accent, t.muted)
    if meta:
        c.text(PAD_X + 24, H - PAD_BOTTOM - 40, 900, 24, meta, 16, t.muted)
    c.text(W - PAD_X - 224, H - PAD_BOTTOM - 40, 200, 24, count, 16, t.muted, font=MONO, align=PP_ALIGN.RIGHT)


def _hero_jpeg(data: bytes) -> Optional[bytes]:
    """Cover-crop to 16:9 at 1920×1080 and bake in the web hero's scrim
    (black 0.78 → 0.55 at 45% → 0.10, left to right). Baking it into the
    pixels is the only way it looks the same in PowerPoint, Keynote, Google
    Slides and Quick Look — transparent shapes and gradient stops do not."""
    from PIL import Image

    img = Image.open(io.BytesIO(data)).convert("RGB")
    tw, th = 1920, 1080
    scale = max(tw / img.width, th / img.height)
    img = img.resize((max(tw, round(img.width * scale)), max(th, round(img.height * scale))), Image.LANCZOS)
    left, top = (img.width - tw) // 2, (img.height - th) // 2
    img = img.crop((left, top, left + tw, top + th))

    def opacity(f: float) -> float:
        return 0.78 - 0.23 * f / 0.45 if f <= 0.45 else 0.55 - 0.45 * (f - 0.45) / 0.55

    ramp = Image.new("L", (tw, 1))
    ramp.putdata([round(255 * opacity(x / (tw - 1))) for x in range(tw)])
    img = Image.composite(Image.new("RGB", (tw, th)), img, ramp.resize((tw, th)))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue()


def hero_slide(c: Canvas, p: dict) -> bool:
    img = next((i for i in p["images"] if i["hero"] and not i.get("background")), next((i for i in p["images"] if not i.get("background")), None))
    data = c.images.get(img["url"]) if img else None
    if not data:
        return False
    if c.t.image_treat == "ink":
        # A hand-drawn template: the drawing on the board beside the title, no photo scrim.
        if not c.picture(img["url"], W / 2 - 20, PAD_TOP + 16, W / 2 - PAD_X + 20, H - PAD_TOP - PAD_BOTTOM - 32, cover=False):
            return False
        size = 50 if len(p["title"]) > 40 else 62
        c.text(PAD_X + 16, 150, W / 2 - PAD_X - 50, 260, p["title"], size, c.t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=1.0)
        c.bar(PAD_X + 16, 420, min(500, 140 + len(p["title"]) * 9), 3, c.t.accent)
        if p["subtitle"]:
            c.text(PAD_X + 16, 440, W / 2 - PAD_X - 50, 90, p["subtitle"], 22, c.t.accent2, spacing=1.15)
        return True
    try:
        baked = _hero_jpeg(data)
    except Exception as exc:  # noqa: BLE001 — unreadable image → plain title slide
        log.info("hero image unusable (%s): %s", img["url"][:60], exc)
        return False
    c.slide.shapes.add_picture(io.BytesIO(baked), 0, 0, px(W), px(H))
    lift = 74 if p["agenda"] else 0  # the agenda takes the bottom; title and subtitle move up
    c.bar(PAD_X + 24, 330 - lift, 64, 4, c.t.accent)
    size = 60 if len(p["title"]) > 50 else 76
    c.text(PAD_X + 24, 350 - lift, 1000, 200, p["title"], size, "FFFFFF", font=DISPLAY, bold=True, anchor=MSO_ANCHOR.BOTTOM, spacing=0.95)
    if p["subtitle"]:
        c.text(PAD_X + 24, 565 - lift, 950, 80, p["subtitle"], 26, "D9D9D9", spacing=1.15)
    _agenda(c, p["agenda"], 600, "FFFFFF", "D9D9D9", step=280)
    if img["attribution"]:
        note = img["attribution"] + (f" · {img['license']}" if img["license"] else "")
        c.text(W - 520, H - 30, 500, 18, cut(note, 120), 11, "BFBFBF", align=PP_ALIGN.RIGHT)
    return True


_GENERIC_QUOTE_TITLES = {"iqtibos", "sitata", "quote", "цитата", "fikr", "hikmatli soz", "hikmatli so'z"}


def quote_slide(c: Canvas, p: dict) -> None:
    q = p["quote"]
    img = p["images"][0] if p["images"] else None
    tw = 700 if img else BODY_W - 160
    qs = fit(q["text"], tw, 300, 40 if len(q["text"]) < 120 else 34, 22, spacing=1.15)
    qh = text_h(q["text"], tw, qs)
    who = q["author"] + (f", {q['role']}" if q["role"] else "")
    label = p["title"] if p["title"].strip().lower().strip(".:") not in _GENERIC_QUOTE_TITLES else ""
    block = (40 if label else 0) + 90 + qh + (56 if who.strip() else 0)
    y = max(PAD_TOP + 30, (H - block) / 2 - 10)
    x = PAD_X + 24 if img else PAD_X + 80
    if label:
        c.text(x, y, tw, 24, label, 16, c.t.muted, bold=True)
        y += 40
    c.text(x, y, 80, 80, "“", 110, c.t.accent, font=DISPLAY, bold=True)
    y += 90
    c.text(x, y, tw, qh + 12, q["text"], qs, c.t.fg, font=DISPLAY, spacing=1.15)
    y += qh + 24
    if who.strip():
        c.bar(x, y + 14, 32, 2, c.t.accent)
        c.text(x + 46, y, tw - 46, 30, who, 20, c.t.accent, bold=True)
    if img:
        c.picture(img["url"], 828, 100, 380, 520, cover=True)


_THANKS = re.compile(r"\s*(e['ʼ‘’`]?tiboringiz uchun (katta )?rahmat|спасибо за внимание|thank you( for your attention)?)[!.]*\s*$",
                     re.IGNORECASE)


def closing_slide(c: Canvas, p: dict, last: bool = True) -> None:
    """Xulosa: sarlavha chapda, nuqtalar o'ngda. Oxirgi slaydda — «Rahmat / savollar» bloki
    (o'rtadagi «xulosa» uslubidagi slaydda yo'q)."""
    t = c.t
    size = 52 if len(p["title"]) > 40 else 64
    th = _est_lines(p["title"], 520, size, EM_BOLD) * size * 1.0
    ty = max(PAD_TOP + 40, 300 - th / 2)
    c.bar(PAD_X + 24, ty - 30, 64, 4, t.accent)
    c.text(PAD_X + 24, ty, 520, th + 10, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=0.95)
    # chap pastki burchak bo'sh qolmasin: auditoriyaga murojaat (ma'ruzachi shu yerda to'xtaydi)
    if last:
        c.bar(PAD_X + 24, H - PAD_BOTTOM - 112, 520, 1, t.border)
        c.text(PAD_X + 24, H - PAD_BOTTOM - 92, 520, 32, c.l.get("thanks", ""), 24, t.fg, font=DISPLAY, bold=True)
        c.text(PAD_X + 24, H - PAD_BOTTOM - 54, 520, 26, c.l.get("questions", ""), 17, t.muted)
    points = [x for x in ([" — ".join(x for x in (cd["title"], cd["body"]) if x) for cd in p["cards"]] + p["texts"]) if x]
    if last:  # «Rahmat» chap pastda turibdi — matn ichida takrorlanmasin
        points = [_THANKS.sub("", x).strip() for x in points]
    points = [x for x in points if x and not re.fullmatch(r"(rahmat|e'tiboringiz uchun rahmat|спасибо.*|thank you.*)[!. ]*",
                                                          x.strip().lower())][:4]
    x0, w0 = 700, W - 700 - PAD_X - 24
    if not points:
        return
    sz = fit(points, w0 - 28, (H - PAD_TOP - PAD_BOTTOM - 80) / len(points) - 30, 24 if len(points) <= 2 else 21, 15,
             spacing=1.2)
    hs = [text_h(x, w0 - 28, sz, spacing=1.2) for x in points]
    gap = 30
    y = max(PAD_TOP + 24, (H - (sum(hs) + gap * (len(hs) - 1))) / 2)
    for x, hh in zip(points, hs):
        c.bar(x0, y + 4, 3, hh - 6, t.accent)
        c.text(x0 + 28, y, w0 - 28, hh + 8, x, sz, t.fg, spacing=1.2)
        y += hh + gap


SIDE_FRAC = 0.34          # o'ng ustundagi rasm kengligi (tana kengligining ulushi)
SIDE_GAP = 36


DENSE_CHARS = 700          # bundan ko'p matnli slayd to'liq kenglikda (rasm ustuni matnni siqib toshirardi)


def _dense(p: dict) -> bool:
    n = sum(len(cd.get("title", "")) + len(cd.get("body", "")) for cd in p["cards"]) + sum(len(t) for t in p["texts"])
    n += sum(len(q.get("title", "")) + sum(len(x) for x in q.get("items", [])) for q in p["quadrants"])
    if p["table"]:
        n += sum(len(str(x)) for row in p["table"]["rows"] for x in row)
    n += sum(len(e.get("title", "")) + len(e.get("desc", "")) for e in p["events"] + p["steps"])
    return n > DENSE_CHARS


def _side_image(c: Canvas, p: dict) -> Optional[dict]:
    """Slaydning yuklab olingan birinchi inline rasmi (hero/fon emas). Juda zich slaydda — yo'q."""
    if _dense(p):
        return None
    return next((i for i in p["images"] if not i["hero"] and not i.get("background") and c.images.get(i["url"])), None)


def side_picture(c: Canvas, img: dict, x: float, w: float) -> bool:
    """O'ng ustun: rasm (cover-crop) va ostida manba/litsenziya. Motiv vizualida imzo yo'q."""
    cap = ""
    if img.get("attribution"):
        cap = img["attribution"] + (f", {img['license']}" if img.get("license") else "")
    ph = BODY_H - (22 if cap else 0)
    if not c.picture(img["url"], x, BODY_Y, w, ph, cover=True):
        return False
    if cap:
        c.text(x, BODY_Y + ph + 4, w, 18, cut(cap, 110), 10, c.t.muted, italic=True)
    return True


def content_body(c: Canvas, layout: str, p: dict) -> None:
    """Sarlavha ostidagi tana — klassik layoutlar (Oddiy dizaynlar va kitda o'z varianti yo'q turlar).

    Slaydda rasm bo'lsa (image_showcase'dan tashqari) u o'ng ustunga qo'yiladi va kontent qolgan
    kenglikka joylanadi — har kontent slaydida rasm ko'rinadi (mijoz talabi, 2026-12-13)."""
    bx, bw = PAD_X, BODY_W
    img = _side_image(c, p) if layout != "image_showcase" else None
    if img:
        iw = round(BODY_W * SIDE_FRAC)
        if side_picture(c, img, PAD_X + BODY_W - iw, iw):
            bw = BODY_W - iw - SIDE_GAP
    if layout == "chart_focus" and p["charts"]:
        side = bool(p["cards"] or p["texts"]) and not img
        cw = round(bw * 0.64) if side else bw
        chart_block(c, p["charts"][0], bx, BODY_Y, cw, BODY_H)
        if side:
            side_notes(c, p, bx + cw + 48, BODY_Y, bw - cw - 48, BODY_H, 2)
    elif layout == "timeline" and len(p["events"]) >= 2:
        timeline(c, p["events"], bx, bw)
    elif layout == "comparison_table" and p["table"]:
        table(c, p["table"], bx, bw)
    elif layout == "flowchart" and len(p["steps"]) >= 2:
        flow(c, p["steps"], bx, bw)
    elif layout == "stat_grid" and p["stats"]:
        stat_grid(c, p["stats"], bx, bw)
    elif layout == "two_column" and p["cards"]:
        two_column(c, p["cards"], bx, bw)
    elif layout == "image_showcase":
        image_with_notes(c, p)
    elif layout == "matrix" and len(p["quadrants"]) >= 3:
        matrix(c, p["quadrants"], bx, bw)
    elif layout == "pyramid" and p["cards"]:
        pyramid(c, p["subtitle"], p["cards"], bx, bw)
    elif p["cards"]:
        cards_grid(c, p["cards"], bx, BODY_Y, bw, BODY_H)
    elif p["stats"]:
        stat_grid(c, p["stats"], bx, bw)
    else:
        bullets(c, p["texts"], bx, BODY_Y, bw, BODY_H)


def _kit_slide(c: Canvas, layout: str, p: dict, idx: int, total: int, deck_title: str) -> bool:
    """Professional kit chizadi; xato bo'lsa qo'shilgan shakllar olib tashlanadi va klassik layout
    ishlaydi — mijoz yarim chizilgan slayd olmaydi."""
    tree = c.slide.shapes._spTree
    mark = len(tree)
    try:
        from . import prokit
        return prokit.draw(c, layout, p, idx, total, deck_title)
    except Exception as exc:  # noqa: BLE001
        log.warning("pro kit %s slayd %d (%s) — klassikka qaytildi: %s", c.t.kit, idx + 1, layout, exc)
        for el in list(tree)[mark:]:
            tree.remove(el)
        return False


def fetch_image(url: str) -> Optional[bytes]:
    """A slide image's bytes, through the SSRF-safe downloader. In the bot every
    image is an external https photo (Wikipedia/Commons/Unsplash/Pexels)."""
    return safe_download_image(url)


def _prefetch(slides: List[dict]) -> Dict[str, bytes]:
    urls = list({e["url"] for s in slides for e in (s.get("elements") or [])
                 if isinstance(e, dict) and e.get("type") == "image" and str(e.get("url") or "").startswith("https://")})
    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        blobs = list(pool.map(lambda u: _compact(fetch_image(u)), urls))
    return {u: b for u, b in zip(urls, blobs) if b}


MAX_IMG_SIDE = 1600
MAX_IMG_BYTES = 450_000


def _compact(data: Optional[bytes]) -> Optional[bytes]:
    """Har kontent slaydida rasm bor — fayl Telegram'ning 50 MB chegarasidan oshmasin va tez ochilsin:
    katta rasm 1600px gacha kichraytiriladi, shaffofligi yo'q rasm JPEG (q84) ga o'tkaziladi."""
    if not data or len(data) <= MAX_IMG_BYTES:
        return data
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.load()
        img.thumbnail((MAX_IMG_SIDE, MAX_IMG_SIDE))
        buf = io.BytesIO()
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            img.save(buf, "PNG", optimize=True)
        else:
            img.convert("RGB").save(buf, "JPEG", quality=84, optimize=True)
        out = buf.getvalue()
        return out if len(out) < len(data) else data
    except Exception:  # noqa: BLE001 — o'qib bo'lmaydigan rasm o'zgarishsiz (picture() uni o'zi tashlaydi)
        return data


def _plate_for(layout: str, plates: Dict[str, str]) -> Optional[str]:
    """The template plate a slide sits on: the cover's, the closing slide's or the content one."""
    role = "cover" if layout in ("title", "hero_image") else "closing" if layout == "closing" else "content"
    return plates.get(role) or plates.get("content") or plates.get("cover")


def _closing_author(c: "Canvas", name: str, language: str) -> None:
    """Oxirgi slaydda ham muallif: yuqori o'ng burchakda, kichik va xira (kit elementlari bilan to'qnashmaydi)."""
    from . import author as _au
    label = _au.LABEL.get(language, _au.LABEL["uz"])
    c.text(W - PAD_X - 560, 22, 560, 26, f"{label}: {_au.clean(name)}", 14, c.t.muted, bold=True, align=PP_ALIGN.RIGHT)


def _wants_visual(raw: dict, layout: str, last: bool) -> bool:
    """Kontent slaydmi (mos rasm bo'lsa qo'yiladi): muqova, oxirgi xulosa va adabiyotlar emas."""
    if raw.get("references") or raw.get("outline") or layout in ("title", "hero_image"):
        return False
    return not (layout == "closing" and last)


def build(deck: dict, palette: Dict[str, str], language: str = "uz", display_font: str = "Arial",
          design: Optional[Dict[str, str]] = None, plates: Optional[Dict[str, str]] = None,
          bundle_id: Optional[str] = None, threed: bool = False) -> bytes:
    theme = Theme(palette, display_font, design)
    # kk/tg/ky readers get Russian captions (shared Cyrillic, widely read); tr gets English.
    labels = LABELS.get(language) or (LABELS["ru"] if language in ("kk", "tg", "ky") else LABELS["en"])
    slides = [s for s in (deck.get("slides") or []) if isinstance(s, dict)]
    plates = {k: v for k, v in (plates or {}).items() if isinstance(v, str) and v.startswith("https://")}
    images = _prefetch(slides + ([{"elements": [{"type": "image", "url": u} for u in plates.values()]}] if plates else []))
    deck_title = _s(deck.get("title"), 200)
    texture = _texture_png(theme)  # bake once, reused on every slide

    prs = Presentation()
    prs.slide_width, prs.slide_height = px(W), px(H)
    blank = prs.slide_layouts[6]
    total = len(slides)
    for idx, raw in enumerate(slides):
        slide = prs.slides.add_slide(blank)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = rgb(theme.bg)
        try:
            slide._element.append(parse_xml(f'<p:transition {nsdecls("p")} spd="med">{_transition_xml(theme.transition)}</p:transition>'))
        except Exception:  # noqa: BLE001
            pass
        picture = next((e for e in raw.get("elements") or [] if isinstance(e, dict) and e.get("type") == "image"
                        and e.get("role") == "picture" and images.get(str(e.get("url") or ""))), None)
        if picture:
            # «Rasmli»: the slide is its drawing; its words are in the notes.
            try:
                slide.shapes.add_picture(io.BytesIO(images[picture["url"]]), 0, 0, px(W), px(H))
                if raw.get("notes"):
                    slide.notes_slide.notes_text_frame.text = str(raw["notes"])[:8000]
                continue
            except Exception as exc:  # noqa: BLE001 — an unreadable drawing: the slide is laid out as usual
                log.info("pptx picture slide %d skipped: %s", idx + 1, exc)
        p = parse(raw)
        if raw.get("outline"):
            p = {**p, "outline": True}                     # «Reja» slaydi: kit ham, klassik ham ro'yxat chizadi
        layout = layout_of(str(raw.get("layout") or ""), p, idx, total)
        last = idx == total - 1
        if _wants_visual(raw, layout, last) and not threed and not (_dense(p) and layout != "image_showcase"):
            # mos rasm topilmasa slayd to'liq kenglikda (matn yirikroq) — mavzuga aloqasiz bezak (motiv) qo'yilmaydi:
            # real renderlarda u bo'sh joy to'ldiruvchi bo'lib ko'rindi (2026-12-14)
            real = any(images.get(i["url"]) for i in p["images"] if not i["hero"] and not i.get("background"))
            if real and layout == "closing":                 # o'rtadagi bo'lim slaydi rasm bilan ko'rsatiladi
                layout = "image_showcase"
        # Muqova (title): karusel preview'i bilan AYNAN bir renderer — to'liq-bleed
        # jasur editorial cover (designs.cover_png). Mijoz tanlagan dizayn = fayl muqovasi.
        if layout == "title" and bundle_id:
            try:
                if threed:
                    from . import threed as _t3
                    png = _t3.cover_png(bundle_id, p["title"] or deck_title, p["subtitle"], p["agenda"], total)
                else:
                    from . import designs
                    hero = next((images[i["url"]] for i in p["images"] if images.get(i["url"])), None) or \
                        next((b for b in images.values()), None)
                    png = designs.cover_png(bundle_id, p["title"] or deck_title, p["subtitle"], p["agenda"], total,
                                            image=hero)
                if deck.get("author"):
                    from . import author as _au
                    png = _au.stamp(png, str(deck["author"]), bg=theme.bg, fg=theme.fg, accent=theme.accent,
                                    lang=language if language in ("uz", "ru", "en") else "uz")
                slide.shapes.add_picture(io.BytesIO(png), 0, 0, px(W), px(H))
                if raw.get("notes"):
                    slide.notes_slide.notes_text_frame.text = str(raw["notes"])[:8000]
                continue
            except Exception as exc:  # noqa: BLE001 — baka bo'lmasa, eski vektor muqovaga qaytadi
                log.info("pptx bold cover %d fallback: %s", idx + 1, exc)
        # 3D tarif: og'ir kontent slaydlari to'liq 3D sahna bo'lib pishiriladi (alohida bot/threed.py).
        # Qo'llab-quvvatlanmaydigan layoutlar (jadval/grafik/...) uchun None qaytadi — native render.
        if threed and bundle_id and layout not in ("title",) and not raw.get("outline"):
            try:
                from . import threed as _t3
                png = _t3.slide_png(bundle_id, layout, p, idx, total, deck_title)
                if png:
                    slide.shapes.add_picture(io.BytesIO(png), 0, 0, px(W), px(H))
                    if raw.get("notes"):
                        slide.notes_slide.notes_text_frame.text = str(raw["notes"])[:8000]
                    continue
            except Exception as exc:  # noqa: BLE001 — bitta slayd xatosi butun deckni to'xtatmasin
                log.info("pptx 3D content %d fallback: %s", idx + 1, exc)
        # A background photo with the content on a panel (mirrors BackgroundLayer);
        # otherwise the textured ground goes under everything. A hero photo covers both.
        bg = next((i for i in p["images"] if i.get("background")), None)
        credit = (bg["attribution"] + (f" · {bg['license']}" if bg["license"] else "")) if bg and bg["attribution"] else ""
        backed = bool(bg) and layout not in ("hero_image", "title") and _background(slide, theme, images.get(bg["url"]), texture, credit)
        plate = _plate_for(layout, plates) if plates and not backed else None
        if plate and images.get(plate):
            try:  # the template's own design under the slide (its text removed)
                slide.shapes.add_picture(io.BytesIO(images[plate]), 0, 0, px(W), px(H))
            except Exception:  # noqa: BLE001
                pass
        elif texture and (layout != "hero_image" or theme.image_treat == "ink") and not backed:
            try:
                slide.shapes.add_picture(io.BytesIO(texture), 0, 0, px(W), px(H))
            except Exception:  # noqa: BLE001
                pass
            _frame(slide, theme)
        c = Canvas(slide, theme, images, labels)
        if last and deck.get("author") and layout == "closing":
            _closing_author(c, str(deck["author"]), language)
        if theme.kit and _kit_slide(c, layout, p, idx, total, deck_title):
            if raw.get("notes"):
                slide.notes_slide.notes_text_frame.text = str(raw["notes"])[:8000]
            continue
        try:
            if layout == "hero_image" and hero_slide(c, p):
                pass
            elif layout in ("title", "hero_image"):
                title_slide(c, p, total)
                if idx == 0 and deck.get("author"):
                    from . import author as _au
                    c.text(W - PAD_X - 620, H - PAD_BOTTOM - 70, 620, 40,
                           f"{_au.LABEL.get(language, _au.LABEL['uz'])}: {_au.clean(str(deck['author']))}",
                           20, theme.fg, bold=True, align=PP_ALIGN.RIGHT)
            elif layout == "closing":
                closing_slide(c, p, last=idx == total - 1)
            elif p.get("outline"):
                header(c, p, idx, layout)
                outline_list(c, p["texts"])
                footer(c, idx, total, deck_title)
            elif layout == "quote":
                quote_slide(c, p)
                footer(c, idx, total, deck_title)
            else:
                header(c, p, idx, layout)
                content_body(c, layout, p)
                footer(c, idx, total, deck_title)
        except Exception as exc:  # noqa: BLE001 — one bad slide must not lose the deck
            log.warning("pptx slide %d (%s) degraded: %s", idx + 1, layout, exc)
        if raw.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(raw["notes"])[:8000]

    buf = io.BytesIO()
    fix_notes_master(prs)
    prs.save(buf)
    return buf.getvalue()


def fix_notes_master(prs) -> None:
    """python-pptx notes master'ni relationship sifatida qo'shadi, lekin presentation.xml'ga
    <p:notesMasterIdLst> yozmaydi. PowerPoint buni kechiradi, Keynote (iPhone/Mac) esa faylni OCHMAYDI.
    Saqlashdan oldin ro'yxatni sxema tartibida (sldMasterIdLst dan keyin) qo'shamiz."""
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.oxml.ns import qn
    pres = prs.part._element
    rid = next((r.rId for r in prs.part.rels.values() if r.reltype == RT.NOTES_MASTER), None)
    if not rid or pres.find(qn("p:notesMasterIdLst")) is not None:
        return
    from lxml import etree
    lst = etree.SubElement(pres, qn("p:notesMasterIdLst"))
    etree.SubElement(lst, qn("p:notesMasterId")).set(qn("r:id"), rid)
    pres.remove(lst)
    pres.find(qn("p:sldMasterIdLst")).addnext(lst)
