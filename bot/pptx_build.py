"""deck JSON -> .pptx baytlari. OsonSlayd `pptx_v2.build` ning yengil, tashqi-xizmatsiz varianti.

python-pptx bilan blank layout (slide_layouts[6]) ustiga har bir layout alohida chiziladi.
Bitta tiniq palitra; render xizmati, brauzer-snapshot yoki tashqi shriftlar kerak emas.
"""
from __future__ import annotations

import io
import logging

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

from . import designs

log = logging.getLogger("buyurtma.pptx")

# 16:9
EMU = 914400
SLIDE_W = int(13.333 * EMU)
SLIDE_H = int(7.5 * EMU)
MARGIN = int(0.6 * EMU)

# Palitra — build() da tanlangan dizayndan o'rnatiladi (standart: minimal).
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Calibri"
INK = RGBColor(0x11, 0x18, 0x27)
MUTED = RGBColor(0x5B, 0x64, 0x72)
ACCENT = RGBColor(0x2F, 0x6F, 0xED)
CARD_BG = RGBColor(0xF2, 0xF4, 0xF7)
LINE = RGBColor(0xDD, 0xE1, 0xE8)
BG = WHITE
CLOSING_BG = RGBColor(0x11, 0x18, 0x27)
CLOSING_FG = WHITE


def _rgb(hx: str) -> RGBColor:
    hx = hx.lstrip("#")
    return RGBColor(int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))


def _apply(design: dict) -> None:
    """Dizayn palitrasini modul global ranglariga o'rnatadi (build boshida)."""
    global INK, MUTED, ACCENT, CARD_BG, LINE, BG, CLOSING_BG, CLOSING_FG
    INK = _rgb(design["ink"])
    MUTED = _rgb(design["muted"])
    ACCENT = _rgb(design["accent"])
    CARD_BG = _rgb(design["card"])
    LINE = _rgb(design["line"])
    BG = _rgb(design["bg"])
    CLOSING_BG = _rgb(design["cbg"])
    CLOSING_FG = _rgb(design["cfg"])


def _txt(slide, lx, t, w, h):
    box = slide.shapes.add_textbox(Emu(lx), Emu(t), Emu(w), Emu(h))
    tf = box.text_frame
    tf.word_wrap = True
    return box, tf


def _set(run, text, size, color, bold=False):
    run.text = text
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.name = FONT


def _rect(slide, lx, t, w, h, fill, line=None):
    from pptx.enum.shapes import MSO_SHAPE
    sh = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Emu(lx), Emu(t), Emu(w), Emu(h))
    sh.fill.solid()
    sh.fill.fore_color.rgb = fill
    if line is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line
        sh.line.width = Pt(0.75)
    sh.shadow.inherit = False
    return sh


def _elements_by(slide_dict, type_):
    return [e for e in slide_dict.get("elements", []) if e.get("type") == type_]


def _first_text(slide_dict, role):
    for e in _elements_by(slide_dict, "text"):
        if e.get("role") == role:
            return e.get("text", "")
    return ""


def _title_bar(slide, text, accent=True):
    _, tf = _txt(slide, MARGIN, int(0.5 * EMU), SLIDE_W - 2 * MARGIN, int(1.0 * EMU))
    p = tf.paragraphs[0]
    _set(p.add_run(), text, 30, INK, bold=True)
    if accent:  # nozik urg'u chizig'i
        _rect(slide, MARGIN, int(1.45 * EMU), int(1.0 * EMU), int(0.06 * EMU), ACCENT)


# --------------------------- layout chizuvchilar ---------------------------
def _draw_title(slide, s):
    _rect(slide, 0, 0, SLIDE_W, SLIDE_H, BG)
    title = _first_text(s, "title") or s.get("_title", "Taqdimot")
    sub = _first_text(s, "subtitle")
    _, tf = _txt(slide, MARGIN, int(2.6 * EMU), SLIDE_W - 2 * MARGIN, int(1.6 * EMU))
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    _set(p.add_run(), title, 44, INK, bold=True)
    if sub:
        _, tf2 = _txt(slide, MARGIN, int(4.3 * EMU), SLIDE_W - 2 * MARGIN, int(1.0 * EMU))
        p2 = tf2.paragraphs[0]
        p2.alignment = PP_ALIGN.CENTER
        _set(p2.add_run(), sub, 20, MUTED)
    _rect(slide, int(SLIDE_W / 2 - 0.8 * EMU), int(2.3 * EMU), int(1.6 * EMU), int(0.06 * EMU), ACCENT)


def _draw_bullets(slide, s):
    _title_bar(slide, _first_text(s, "title") or "")
    items = []
    for b in _elements_by(s, "bullet"):
        items.extend(b.get("items", []))
    if not items:
        items = [e.get("text", "") for e in _elements_by(s, "text") if e.get("role") == "body"]
    _, tf = _txt(slide, MARGIN, int(1.9 * EMU), SLIDE_W - 2 * MARGIN, int(5.0 * EMU))
    for i, it in enumerate(items[:8]):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(10)
        _set(p.add_run(), f"•  {it}", 20, INK)


def _draw_numbered(slide, s):
    _title_bar(slide, _first_text(s, "title") or "")
    steps = _elements_by(s, "step")
    _, tf = _txt(slide, MARGIN, int(1.9 * EMU), SLIDE_W - 2 * MARGIN, int(5.0 * EMU))
    for i, st in enumerate(steps[:6]):
        num = st.get("step_num") or (i + 1)
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(12)
        _set(p.add_run(), f"{num}.  ", 20, ACCENT, bold=True)
        _set(p.add_run(), st.get("step_title", ""), 20, INK, bold=True)
        desc = st.get("step_desc", "")
        if desc:
            _set(p.add_run(), f"  —  {desc}", 18, MUTED)


def _draw_cards(slide, s, cols=None):
    _title_bar(slide, _first_text(s, "title") or "")
    cards = _elements_by(s, "card")
    if not cards:
        return _draw_bullets(slide, s)
    cards = cards[:4]
    n = len(cards)
    cols = cols or (2 if n > 1 else 1)
    rows = (n + cols - 1) // cols
    gap = int(0.3 * EMU)
    area_t = int(1.9 * EMU)
    area_h = SLIDE_H - area_t - MARGIN
    cw = (SLIDE_W - 2 * MARGIN - (cols - 1) * gap) // cols
    ch = (area_h - (rows - 1) * gap) // rows
    for i, c in enumerate(cards):
        r, col = divmod(i, cols)
        lx = MARGIN + col * (cw + gap)
        t = area_t + r * (ch + gap)
        _rect(slide, lx, t, cw, ch, CARD_BG, line=LINE)
        _, tf = _txt(slide, lx + int(0.25 * EMU), t + int(0.2 * EMU),
                     cw - int(0.5 * EMU), ch - int(0.4 * EMU))
        p = tf.paragraphs[0]
        _set(p.add_run(), c.get("card_title", ""), 18, INK, bold=True)
        body = c.get("card_body", "")
        if body:
            p2 = tf.add_paragraph()
            p2.space_before = Pt(6)
            _set(p2.add_run(), body, 14, MUTED)


def _draw_stats(slide, s):
    _title_bar(slide, _first_text(s, "title") or "")
    stats = _elements_by(s, "stat")[:4]
    if not stats:
        return _draw_bullets(slide, s)
    n = len(stats)
    gap = int(0.3 * EMU)
    area_t = int(2.3 * EMU)
    cw = (SLIDE_W - 2 * MARGIN - (n - 1) * gap) // n
    ch = int(2.8 * EMU)
    for i, st in enumerate(stats):
        lx = MARGIN + i * (cw + gap)
        _rect(slide, lx, area_t, cw, ch, CARD_BG, line=LINE)
        _, tf = _txt(slide, lx, area_t + int(0.4 * EMU), cw, ch - int(0.6 * EMU))
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        _set(p.add_run(), st.get("stat_val", ""), 40, ACCENT, bold=True)
        p2 = tf.add_paragraph()
        p2.alignment = PP_ALIGN.CENTER
        _set(p2.add_run(), st.get("stat_lbl", ""), 14, MUTED)


def _draw_table(slide, s):
    _title_bar(slide, _first_text(s, "title") or "")
    tbl_el = next(iter(_elements_by(s, "table")), None)
    if not tbl_el or not tbl_el.get("columns"):
        return _draw_bullets(slide, s)
    cols = tbl_el["columns"]
    rows = tbl_el.get("rows", [])
    nr, nc = len(rows) + 1, len(cols)
    gtbl = slide.shapes.add_table(nr, nc, Emu(MARGIN), Emu(int(2.0 * EMU)),
                                  Emu(SLIDE_W - 2 * MARGIN), Emu(int(0.5 * EMU) * nr)).table
    for j, c in enumerate(cols):
        cell = gtbl.cell(0, j)
        cell.text = str(c)
        cell.fill.solid()
        cell.fill.fore_color.rgb = ACCENT
        for para in cell.text_frame.paragraphs:
            for run in para.runs:
                run.font.size = Pt(14)
                run.font.bold = True
                run.font.color.rgb = WHITE
                run.font.name = FONT
    for i, row in enumerate(rows, start=1):
        for j in range(nc):
            cell = gtbl.cell(i, j)
            cell.text = str(row[j]) if j < len(row) else ""
            for para in cell.text_frame.paragraphs:
                for run in para.runs:
                    run.font.size = Pt(12)
                    run.font.color.rgb = INK
                    run.font.name = FONT


def _draw_quote(slide, s):
    _rect(slide, 0, 0, SLIDE_W, SLIDE_H, BG)
    q = next(iter(_elements_by(s, "quote")), None)
    text = (q or {}).get("text", "") or _first_text(s, "body")
    author = (q or {}).get("author", "")
    _, tf = _txt(slide, MARGIN, int(2.2 * EMU), SLIDE_W - 2 * MARGIN, int(2.6 * EMU))
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    _set(p.add_run(), f"“{text}”", 28, INK, bold=True)
    if author:
        _, tf2 = _txt(slide, MARGIN, int(4.8 * EMU), SLIDE_W - 2 * MARGIN, int(0.8 * EMU))
        p2 = tf2.paragraphs[0]
        p2.alignment = PP_ALIGN.CENTER
        _set(p2.add_run(), f"— {author}", 18, MUTED)


def _draw_closing(slide, s):
    _rect(slide, 0, 0, SLIDE_W, SLIDE_H, CLOSING_BG)
    title = _first_text(s, "title") or "Rahmat!"
    sub = _first_text(s, "subtitle")
    _, tf = _txt(slide, MARGIN, int(2.8 * EMU), SLIDE_W - 2 * MARGIN, int(1.5 * EMU))
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    _set(p.add_run(), title, 40, CLOSING_FG, bold=True)
    if sub:
        _, tf2 = _txt(slide, MARGIN, int(4.3 * EMU), SLIDE_W - 2 * MARGIN, int(1.0 * EMU))
        p2 = tf2.paragraphs[0]
        p2.alignment = PP_ALIGN.CENTER
        _set(p2.add_run(), sub, 20, MUTED)


def _two_column(slide, s):
    return _draw_cards(slide, s, cols=2)


_DRAW = {
    "title": _draw_title, "bullets": _draw_bullets, "numbered_list": _draw_numbered,
    "cards": _draw_cards, "two_column": _two_column, "stat_grid": _draw_stats,
    "table": _draw_table, "quote": _draw_quote, "closing": _draw_closing,
}


def build(deck: dict, design_key: str | None = None) -> bytes:
    """deck {title, slides:[{layout, elements}]} -> .pptx baytlari. design_key — palitra."""
    _apply(designs.get(design_key))
    prs = Presentation()
    prs.slide_width = Emu(SLIDE_W)
    prs.slide_height = Emu(SLIDE_H)
    blank = prs.slide_layouts[6]
    title = deck.get("title", "Taqdimot")
    slides = deck.get("slides", [])
    for idx, s in enumerate(slides):
        slide = prs.slides.add_slide(blank)
        layout = s.get("layout", "bullets")
        if idx == 0 and layout not in ("title",):
            s = {**s, "_title": title}
        _rect(slide, 0, 0, SLIDE_W, SLIDE_H, BG)  # tema foni (barcha slayd)
        draw = _DRAW.get(layout, _draw_bullets)
        try:
            draw(slide, s)
        except Exception:  # noqa: BLE001
            log.exception("slayd %s (%s) chizishda xato — bullets bilan", idx, layout)
            _draw_bullets(slide, s)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()
