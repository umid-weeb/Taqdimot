"""Professional tarif — har uslubning o'z ichki slayd kompozitsiyasi («layout kit»).

Muammo (docs/TAQDIMOT_YAXSHILASH_REJA.md, 2-yo'l): Professional va Oddiy taqdimotda muqovadan
keyingi slaydlar bir xil skelet edi (kartalar, raqam kartalari, «vs» ustunlar) — faqat rang
almashardi. Buyurtmachi: «ikkalasida ham bir xil designlar».

Yechim: art-direktor uslubi (artdirect.Direction) `design["kit"]` geni bilan uchta kompozitsiya
oilasidan biriga bog'lanadi. Kit sarlavha, pastki qator va asosiy kontent turlarini
(kartalar, raqamlar, taqqoslash, bosqichlar, iqtibos, xulosa) o'z grammatikasida chizadi:

- consulting — «action title» (sarlavha = xulosa), qator-jadval kartalar, KPI chizig'i,
  chevron bosqichlar, manba izohi pastda. Biznes, iqtisod, strategiya.
- editorial — jurnal: serif sarlavha, qalin yuqori chiziq, qutisiz ustun matni, katta serif
  raqamlar, markazlashgan pull-quote. Gumanitar, tarix, fan.
- lab — texnik: «// 02» yorliq, burchak qavslari, sarlavha chizig'li panellar, pipeline
  strelkalari, foiz bo'lsa progress chizig'i. IT, muhandislik, kosmos.

Kit qo'llab-quvvatlamagan layout (jadval, grafik, matritsa, piramida, rasm) mavjud pptx_v2
tanasi bilan chiziladi, lekin kitning sarlavha/pastki qatori bilan — deck yaxlit ko'rinadi.

Xavfsizlik: Oddiy va 3D bundle'larida `kit` yo'q — ular bu modulga umuman kirmaydi.
Kit xato bersa pptx_v2.build qo'shilgan shakllarni olib tashlab klassik layoutga qaytadi.
Faqat Arial/Georgia va to'liq (shaffof emas) ranglar — PowerPoint, Keynote, Google Slides,
Quick Look'da bir xil ko'rinadi.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional

from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Pt

from . import pptx_v2 as v
from .pptx_v2 import (BODY_W, BODY_Y, DISPLAY, EM_BOLD, EM_BODY, FOOT_Y, H, PAD_TOP, PAD_X, W, Canvas,
                      _est_lines, _mix, fit, text_h)

BODY_BOTTOM = FOOT_Y - 18
BODY_AREA = BODY_BOTTOM - BODY_Y

# Art-direktor uslubi -> kompozitsiya oilasi (qolgan 5 uslub eng yaqin oilaning grammatikasini
# o'z palitrasi, teksturasi va muqovasi bilan oladi).
KIT_OF = {
    "consulting": "consulting", "swiss": "consulting",
    "editorial": "editorial", "journal": "editorial", "museum": "editorial", "organic": "editorial",
    "lab": "lab", "cinematic": "lab",
}


# ------------------------------------------------------------------ helpers
def _points(p: dict) -> List[str]:
    out = [" — ".join(x for x in (cd["title"], cd["body"]) if x) for cd in p["cards"]] + p["texts"]
    return [x for x in out if x]


def _pct(val: str) -> Optional[float]:
    """«76%», «76,5 %» -> 76.5 (faqat 0..100 foiz). Boshqa raqamlar progress chizig'iga aylanmaydi."""
    m = re.fullmatch(r"\s*[~≈]?\s*(\d{1,3}(?:[.,]\d+)?)\s*%\s*", val or "")
    if not m:
        return None
    x = float(m.group(1).replace(",", "."))
    return x if 0 < x <= 100 else None


def _title_size(text: str, w: float, start: int, low: int, lines: int = 2, em: float = EM_BOLD) -> int:
    s = start
    while s > low and _est_lines(text, w, s, em) > lines:
        s -= 2
    return s


def _vline(c: Canvas, x: float, y1: float, y2: float, color: str) -> None:
    c.bar(x, y1, 1, y2 - y1, color)


def _sources(p: dict) -> str:
    src = [s["source"] for s in p["stats"] if s.get("source")] + [ch["source"] for ch in p["charts"] if ch.get("source")]
    src = list(dict.fromkeys(src))
    return ", ".join(src)[:150]


def _thanks(c: Canvas) -> tuple[str, str]:
    return c.l.get("thanks", ""), c.l.get("questions", "")


# ================================================================== base
class Kit:
    name = "base"

    def header(self, c: Canvas, p: dict, idx: int) -> None:
        raise NotImplementedError

    def footer(self, c: Canvas, p: dict, idx: int, total: int, deck_title: str) -> None:
        raise NotImplementedError

    def bodies(self) -> Dict[str, Callable[[Canvas, dict], bool]]:
        return {}

    def quote(self, c: Canvas, p: dict, idx: int, total: int, deck_title: str) -> bool:
        v.quote_slide(c, p)
        self.footer(c, p, idx, total, deck_title)
        return True

    def closing(self, c: Canvas, p: dict, idx: int, total: int, deck_title: str) -> bool:
        return False

    def _texts(self, c: Canvas, p: dict) -> bool:
        self.lines(c, p["texts"][:6], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c: Canvas, items: List[str], top: float, bottom: float) -> None:
        """Oddiy matn qatorlari (kartasiz slayd) — kitning o'z ro'yxat uslubida."""
        v.bullets(c, items, y=top, h=bottom - top)

    @staticmethod
    def _bare(p: dict) -> bool:
        """Faqat sarlavhadan iborat slayd (masalan bitta asosiy fikr) — bo'sh tana emas, «statement»."""
        return bool(p["title"]) and not any(p[k] for k in ("texts", "cards", "steps", "stats", "charts", "events",
                                                             "quadrants", "images")) and not p["table"]

    def statement(self, c: Canvas, p: dict, idx: int, total: int, deck_title: str) -> None:
        """Bitta katta fikr: sahifa markazida, chap tomonda aksent chizig'i."""
        t = c.t
        tw = BODY_W - 160
        size = fit(p["title"], tw, 300, 44, 26, em=EM_BOLD, spacing=1.1)
        th = text_h(p["title"], tw, size, em=EM_BOLD, spacing=1.1)
        top = (H - th) / 2 - 10
        c.bar(PAD_X + 40, top + 6, 6, th - 6, t.accent)
        c.text(PAD_X + 80, top, tw, th + 12, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=1.1)
        self.footer(c, p, idx, total, deck_title)

    def draw(self, c: Canvas, layout: str, p: dict, idx: int, total: int, deck_title: str) -> bool:
        """Slaydni to'liq chizadi (True) yoki muqova kabi kitga tegishli bo'lmasa False."""
        if layout in ("title", "hero_image"):
            return False
        if layout == "quote" and p["quote"]:
            if self.quote(c, p, idx, total, deck_title):
                return True
        if layout == "closing":
            if self.closing(c, p, idx, total, deck_title):
                return True
        if self._bare(p):
            self.statement(c, p, idx, total, deck_title)
            return True
        self.header(c, p, idx)
        fn = self.bodies().get(layout)
        if not fn and layout in ("bento_cards", "closing", "quote") and not p["cards"] and p["texts"] and \
                not (p["stats"] or p["steps"] or p["events"]):
            fn = self._texts
        if not (fn and fn(c, p)):
            v.content_body(c, "bento_cards" if layout == "closing" else layout, p)
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== consulting
class Consulting(Kit):
    """Konsalting hisoboti: sarlavha — xulosa jumlasi, tartibli jadval-qatorlar, manba pastda."""
    name = "consulting"

    def header(self, c, p, idx):
        t = c.t
        y = PAD_TOP + 4
        if p["subtitle"]:
            c.text(PAD_X, y, BODY_W - 120, 22, p["subtitle"][:110], 15, t.accent, bold=True)
        size = _title_size(p["title"], BODY_W, 34, 26)
        lines = min(2, _est_lines(p["title"], BODY_W, size, EM_BOLD))
        th = lines * size * 1.12
        rule = BODY_Y - 22
        c.text(PAD_X, rule - 14 - th, BODY_W, th + 6, p["title"], size, t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=1.0)
        c.bar(PAD_X, rule, BODY_W, 1, t.border)
        c.bar(PAD_X, rule - 1, 72, 3, t.accent)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.bar(PAD_X, FOOT_Y - 2, BODY_W, 1, t.border)
        src = _sources(p)
        note = f"{c.l['source']}: {src}" if src else deck_title[:120]
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 120, 20, note, 12, t.muted)
        c.text(W - PAD_X - 100, FOOT_Y + 4, 100, 22, str(idx + 1), 14, t.fg, bold=True, align=PP_ALIGN.RIGHT)

    # -- kartalar: jadval qatorlari (raqam | sarlavha | izoh)
    def rows(self, c, items: List[tuple], top: float, bottom: float) -> None:
        t = c.t
        n = len(items)
        num_w, title_w = 84, 340 if n <= 4 else 300
        body_w = BODY_W - num_w - title_w - 24
        slot = (bottom - top) / n
        bs = fit([b for _, b in items], body_w, slot - 30, 22 if n <= 4 else 18, 13)
        ts = fit([ti for ti, _ in items], title_w - 16, slot - 30, 24 if n <= 4 else 21, 15, em=EM_BOLD, spacing=1.05)
        need = max(max(text_h(b, body_w, bs), text_h(ti, title_w - 16, ts, em=EM_BOLD, spacing=1.05)) for ti, b in items) + 40
        slot = min(slot, max(need, 92 if n <= 4 else 64))
        y = top + max(0, (bottom - top - slot * n) / 2)
        for i, (ti, body) in enumerate(items):
            c.bar(PAD_X, y, BODY_W, 1, t.border if i else t.fg)
            c.text(PAD_X, y + 14, num_w, 40, f"{i + 1:02d}", 30, t.accent, bold=True)
            if ti and body:
                c.text(PAD_X + num_w, y + 16, title_w - 16, slot - 24, ti, ts, t.fg, font=DISPLAY, bold=True, spacing=1.05)
                c.text(PAD_X + num_w + title_w, y + 17, body_w, slot - 24, body, bs, t.muted, spacing=1.15)
            else:
                c.text(PAD_X + num_w, y + 16, BODY_W - num_w, slot - 24, ti or body, bs + 2, t.fg, spacing=1.15)
            y += slot
        c.bar(PAD_X, y, BODY_W, 1, t.border)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.rows(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        self.rows(c, [("", x) for x in items], top, bottom)

    # -- raqamlar: KPI chizig'i, kartasiz; foizlar — progress chizig'i
    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        cw = BODY_W / n
        longest = max(len(s["val"]) for s in lst)
        size = min(88 if n <= 2 else 72 if n == 3 else 60, int((cw - 48) / (0.6 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], cw - 48, 110, 21, 14)
        pcts = [_pct(s["val"]) for s in lst]
        bars = all(x is not None for x in pcts)
        block = 10 + size * 1.2 + (28 if bars else 0) + 18 + max(text_h(s["lbl"], cw - 48, ls) for s in lst)
        notes = p["texts"][:1]
        top = BODY_Y + max(10, (BODY_AREA - block - (90 if notes else 0)) / 2)
        for i, s in enumerate(lst):
            x = PAD_X + i * cw
            if i:
                _vline(c, x, top, top + block, t.border)
            ix = x + (24 if i else 0)
            c.bar(ix, top, 40, 4, t.accent)
            c.text(ix, top + 14, cw - 48, size * 1.25, s["val"], size, t.fg, bold=True)
            y = top + 14 + size * 1.2
            if bars:
                c.bar(ix, y + 6, cw - 60, 8, t.accent_soft)
                c.bar(ix, y + 6, max(4, (cw - 60) * pcts[i] / 100), 8, t.accent)
                y += 28
            c.text(ix, y + 10, cw - 48, 120, s["lbl"], ls, t.muted, spacing=1.15)
        if notes:
            ny = top + block + 34
            c.rect(PAD_X, ny, BODY_W, 64, t.accent_soft, None, rounded=False)
            c.bar(PAD_X, ny, 5, 64, t.accent)
            c.text(PAD_X + 28, ny, BODY_W - 56, 64, notes[0], fit(notes[0], BODY_W - 56, 56, 20, 14), t.fg, bold=True,
                   anchor=MSO_ANCHOR.MIDDLE)
        return True

    # -- taqqoslash: ikki ustun, rangli sarlavha tasmasi, qator ajratgichlar
    def compare(self, c, p):
        t = c.t
        cards = p["cards"]
        left = [cd for cd in cards if cd.get("column") != "right"][:3]
        right = [cd for cd in cards if cd.get("column") == "right"][:3]
        if not right:
            half = (len(left) + 1) // 2
            left, right = left[:half], left[half:]
        if not left or not right:
            return False
        gap = 40
        w = (BODY_W - gap) / 2
        inner = w - 48
        single = len(left) == 1 and len(right) == 1
        band = 56
        bodies = [cd["body"] for cd in left + right]
        per = max(len(left), len(right))
        bs = fit(bodies, inner, (BODY_AREA - band - 30) / per - (0 if single else 40), 24 if single else 21, 13)

        def col_h(lst):
            return sum((0 if single or not cd["title"] else 32) + text_h(cd["body"], inner, bs) + 26 for cd in lst)

        block = (band + 20 if single else 26) + max(col_h(left), col_h(right)) + 6
        top = BODY_Y + max(0, (BODY_AREA - block) / 2 - 10)
        for k, (lst, fill) in enumerate(((left, t.accent), (right, t.fg))):
            x = PAD_X + k * (w + gap)
            on = t.on_accent if k == 0 else t.bg
            head = lst[0]["title"] if single else ""
            if head:
                c.rect(x, top, w, band, fill, None, rounded=False)
                c.text(x + 24, top, inner, band, head, 22, on, font=DISPLAY, bold=True, anchor=MSO_ANCHOR.MIDDLE)
                y = top + band + 20
            else:   # bir nechta karta: rangli tasma, sarlavhalar qatorlarda
                c.bar(x, top, w, 6, fill)
                y = top + 26
            for j, cd in enumerate(lst):
                if j:
                    c.bar(x, y - 12, w, 1, t.border)
                if cd["title"] and not single:
                    c.text(x + 24, y, inner, 30, cd["title"], 20, t.fg, font=DISPLAY, bold=True)
                    y += 32
                if cd["body"]:
                    bh = text_h(cd["body"], inner, bs)
                    c.text(x + 24, y, inner, bh + 8, cd["body"], bs, t.fg if single else t.muted, spacing=1.15)
                    y += bh + 26
            c.bar(x, top + block, w, 1, t.border)
        return True

    # -- bosqichlar: chevronlar
    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        ch_h = 68
        w = BODY_W / n
        top = BODY_Y + 10
        for i, st in enumerate(lst):
            x = PAD_X + i * w
            fill = _mix(t.accent, t.bg, min(0.55, i * 0.13))
            shape = c.rect(x, top, w + (18 if i < n - 1 else 0), ch_h, fill, None,
                           shape=MSO_SHAPE.PENTAGON if i == 0 else MSO_SHAPE.CHEVRON)
            shape.line.color.rgb = v.rgb(t.bg)
            shape.line.width = Pt(2.5)
            on = "FFFFFF" if not v._is_light(fill) else t.fg
            c.text(x + (24 if i == 0 else 40), top, w - 60, ch_h, f"{st['num']:02d}", 22, on, bold=True,
                   anchor=MSO_ANCHOR.MIDDLE)
        inner = w - 28
        ts = fit([st["title"] for st in lst], inner, 64, 22 if n <= 3 else 20, 15, em=EM_BOLD, spacing=1.05)
        ds = fit([st["desc"] for st in lst], inner, BODY_BOTTOM - top - ch_h - 110, 19 if n <= 3 else 17, 12)
        for i, st in enumerate(lst):
            x = PAD_X + i * w + 4
            y = top + ch_h + 26
            th = text_h(st["title"], inner, ts, em=EM_BOLD, spacing=1.05)
            c.text(x, y, inner, th + 6, st["title"], ts, t.fg, font=DISPLAY, bold=True, spacing=1.05)
            if st["desc"]:
                c.text(x, y + th + 12, inner, BODY_BOTTOM - y - th - 12, st["desc"], ds, t.muted, spacing=1.15)
            if i:
                _vline(c, PAD_X + i * w - 10, y, BODY_BOTTOM - 10, t.border)
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def closing(self, c, p, idx, total, deck_title):
        pts = _points(p)
        last = idx == total - 1
        if last:
            pts = [v._THANKS.sub("", x).strip() for x in pts]
            pts = [x for x in pts if x]
        if not pts:
            return False
        self.header(c, p, idx)
        bottom = BODY_BOTTOM - (64 if last else 0)
        self.rows(c, [("", x) for x in pts[:5]], BODY_Y, bottom)
        if last:
            thanks, q = _thanks(c)
            c.rect(PAD_X, BODY_BOTTOM - 46, BODY_W, 58, c.t.fg, None, rounded=False)
            c.text(PAD_X + 28, BODY_BOTTOM - 46, 600, 58, thanks, 22, c.t.bg, font=DISPLAY, bold=True,
                   anchor=MSO_ANCHOR.MIDDLE)
            c.text(W - PAD_X - 528, BODY_BOTTOM - 46, 500, 58, q, 17, _mix(c.t.bg, c.t.fg, 0.25),
                   align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== editorial
class Editorial(Kit):
    """Jurnal sahifasi: qalin yuqori chiziq, serif sarlavha, qutisiz ustunlar, katta serif raqamlar."""
    name = "editorial"

    def header(self, c, p, idx):
        t = c.t
        c.bar(PAD_X, PAD_TOP, BODY_W, 2, t.fg)
        c.text(W - PAD_X - 80, PAD_TOP + 10, 80, 24, f"{idx + 1:02d}", 17, t.accent, font=DISPLAY, align=PP_ALIGN.RIGHT)
        if p["subtitle"]:
            c.text(PAD_X, PAD_TOP + 10, BODY_W - 120, 24, p["subtitle"][:110], 16, t.muted, font=DISPLAY, italic=True)
        size = _title_size(p["title"], BODY_W, 42, 30, em=0.5)
        lines = min(2, _est_lines(p["title"], BODY_W, size, 0.5))
        th = lines * size * 1.1
        c.text(PAD_X, BODY_Y - 26 - th, BODY_W, th + 8, p["title"], size, t.fg, font=DISPLAY,
               anchor=MSO_ANCHOR.BOTTOM, spacing=0.98)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.bar(PAD_X, FOOT_Y - 2, BODY_W, 1, t.border)
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 140, 20, deck_title[:120], 13, t.muted, font=DISPLAY, italic=True)
        c.text(W - PAD_X - 120, FOOT_Y + 6, 120, 20, f"{idx + 1} / {total}", 13, t.muted, font=DISPLAY,
               align=PP_ALIGN.RIGHT)

    def columns(self, c, items: List[tuple], top: float, bottom: float, numerals: bool = True) -> None:
        """Qutisiz ustunlar: katta serif raqam, ingichka chiziq, serif sarlavha, matn; ustunlar orasida chiziq."""
        t = c.t
        n = len(items)
        cols = n if n <= 3 else (2 if n == 4 else 3)
        rows = (n + cols - 1) // cols
        gap = 44
        cw = (BODY_W - gap * (cols - 1)) / cols
        row_h = (bottom - top - 24 * (rows - 1)) / rows
        head = 62 if numerals else 8
        ts = fit([ti for ti, _ in items], cw, 70, 26 if cols <= 2 else 23, 17, em=0.5, spacing=1.05)
        t_h = max(text_h(ti, cw, ts, em=0.5, spacing=1.05) for ti, _ in items)
        bs = fit([b for _, b in items], cw, row_h - head - t_h - 24, 21 if cols <= 2 else 19, 13)
        need = head + t_h + 14 + max(text_h(b, cw, bs) for _, b in items) + 10
        row_h = min(row_h, need)
        oy = top + max(0, (bottom - top - (row_h * rows + 24 * (rows - 1))) / 2)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (row_h + 24)
            if i % cols:
                _vline(c, x - gap / 2, y + 6, y + row_h, t.border)
            if numerals:
                c.text(x, y - 6, 120, 56, str(i + 1), 46, t.accent, font=DISPLAY)
                c.bar(x, y + 52, cw, 1, t.fg)
            ty = y + head
            if ti:
                c.text(x, ty, cw, t_h + 6, ti, ts, t.fg, font=DISPLAY, bold=True, spacing=1.05)
                ty += t_h + 14
            if body:
                c.text(x, ty, cw, y + row_h - ty + 6, body, bs, t.muted, spacing=1.2)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.columns(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = BODY_W - 160
        sz = fit(items, w, (bottom - top) / len(items) - 24, 24, 14, spacing=1.2)
        hs = [text_h(x, w, sz, spacing=1.2) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 24 * (len(hs) - 1)) / 2)
        for i, (x, hh) in enumerate(zip(items, hs)):
            c.text(PAD_X + 40, y - 6, 60, 44, str(i + 1), 32, t.accent, font=DISPLAY)
            c.text(PAD_X + 110, y, w, hh + 8, x, sz, t.fg, spacing=1.2)
            y += hh + 24

    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        cw = BODY_W / n
        longest = max(len(s["val"]) for s in lst)
        size = min(104 if n <= 2 else 84 if n == 3 else 68, int((cw - 40) / (0.55 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], cw - 40, 110, 21, 14)
        block = size * 1.15 + 22 + max(text_h(s["lbl"], cw - 40, ls) for s in lst)
        top = BODY_Y + max(0, (BODY_AREA - block) / 2)
        for i, s in enumerate(lst):
            x = PAD_X + i * cw + (20 if i else 0)
            if i:
                _vline(c, PAD_X + i * cw, top, top + block, t.border)
            c.text(x, top, cw - 40, size * 1.2, s["val"], size, t.fg, font=DISPLAY)
            c.bar(x, top + size * 1.15 + 4, 36, 2, t.accent)
            c.text(x, top + size * 1.15 + 18, cw - 40, 120, s["lbl"], ls, t.muted, font=DISPLAY, italic=True, spacing=1.15)
        return True

    def compare(self, c, p):
        t = c.t
        cards = p["cards"]
        left = [cd for cd in cards if cd.get("column") != "right"][:3]
        right = [cd for cd in cards if cd.get("column") == "right"][:3]
        if not right:
            half = (len(left) + 1) // 2
            left, right = left[:half], left[half:]
        if not left or not right:
            return False
        gap = 80
        w = (BODY_W - gap) / 2
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], w, BODY_AREA / per - 62, 23, 13)
        heights = []
        for lst in (left, right):
            heights.append(sum(46 + text_h(cd["body"], w, bs) + 22 for cd in lst))
        top = BODY_Y + max(0, (BODY_AREA - max(heights)) / 2)
        _vline(c, PAD_X + w + gap / 2, top, top + max(heights), t.border)
        for k, (lst, tone) in enumerate(((left, t.accent), (right, t.fg))):
            x = PAD_X + k * (w + gap)
            y = top
            for cd in lst:
                if cd["title"]:
                    c.text(x, y, w, 40, cd["title"], 30, tone, font=DISPLAY, italic=k == 0)
                y += 46
                if cd["body"]:
                    bh = text_h(cd["body"], w, bs)
                    c.text(x, y, w, bh + 8, cd["body"], bs, t.fg, spacing=1.2)
                    y += bh
                y += 22
        return True

    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        two = len(lst) >= 4
        cols = 2 if two else 1
        per = (len(lst) + cols - 1) // cols
        gap = 56
        cw = (BODY_W - gap * (cols - 1)) / cols
        slot = BODY_AREA / per
        text_w = cw - 90
        ds = fit([st["desc"] for st in lst], text_w, slot - 50, 20, 13)
        slot = min(slot, max(96, 56 + max(text_h(st["desc"], text_w, ds) for st in lst) + 24))
        top = BODY_Y + max(0, (BODY_AREA - slot * per) / 2)
        for i, st in enumerate(lst):
            col, row = divmod(i, per)
            x = PAD_X + col * (cw + gap)
            y = top + row * slot
            c.bar(x, y, cw, 1, t.border if row else t.fg)
            c.text(x, y + 8, 80, 60, str(st["num"]), 46, t.accent, font=DISPLAY)
            c.text(x + 90, y + 16, text_w, 32, st["title"], 23, t.fg, font=DISPLAY, bold=True)
            if st["desc"]:
                c.text(x + 90, y + 50, text_w, slot - 56, st["desc"], ds, t.muted, spacing=1.15)
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def quote(self, c, p, idx, total, deck_title):
        t = c.t
        q = p["quote"]
        tw = BODY_W - 200
        qs = fit(q["text"], tw, 300, 44 if len(q["text"]) < 110 else 36, 22, em=0.5, spacing=1.15)
        qh = text_h(q["text"], tw, qs, em=0.5)
        who = q["author"] + (f", {q['role']}" if q["role"] else "")
        top = max(PAD_TOP + 40, (H - qh - 120) / 2)
        c.bar(W / 2 - 40, top - 30, 80, 2, t.accent)
        c.text(PAD_X + 100, top, tw, qh + 12, q["text"], qs, t.fg, font=DISPLAY, italic=True, spacing=1.15,
               align=PP_ALIGN.CENTER)
        if who.strip():
            c.text(PAD_X + 100, top + qh + 30, tw, 30, who, 19, t.accent, font=DISPLAY, align=PP_ALIGN.CENTER)
        self.footer(c, p, idx, total, deck_title)
        return True

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _points(p)
        if last:
            pts = [x for x in (v._THANKS.sub("", x).strip() for x in pts) if x]
        c.bar(PAD_X, PAD_TOP, BODY_W, 2, t.fg)
        size = 64 if len(p["title"]) <= 24 else 50
        c.text(PAD_X, PAD_TOP + 40, 470, 330, p["title"], size, t.fg, font=DISPLAY, spacing=0.95)
        if last:
            thanks, q = _thanks(c)
            c.text(PAD_X, FOOT_Y - 92, 470, 36, thanks, 26, t.accent, font=DISPLAY, italic=True)
            c.text(PAD_X, FOOT_Y - 52, 470, 26, q, 16, t.muted)
        if pts:
            x0, w0 = PAD_X + 540, BODY_W - 540
            pts = pts[:4]
            sz = fit(pts, w0 - 56, (FOOT_Y - PAD_TOP - 80) / len(pts) - 32, 22, 14, spacing=1.2)
            hs = [text_h(x, w0 - 56, sz, spacing=1.2) for x in pts]
            y = max(PAD_TOP + 40, (H - sum(hs) - 32 * (len(hs) - 1)) / 2)
            _vline(c, x0 - 34, PAD_TOP + 40, FOOT_Y - 30, t.border)
            for i, (x, hh) in enumerate(zip(pts, hs)):
                c.text(x0, y - 4, 50, 40, str(i + 1), 30, t.accent, font=DISPLAY)
                c.text(x0 + 56, y, w0 - 56, hh + 8, x, sz, t.fg, spacing=1.2)
                y += hh + 32
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== lab
class Lab(Kit):
    """Texnik laboratoriya: «// 02» yorliq, burchak qavslari, sarlavha tasmali panellar, pipeline."""
    name = "lab"

    def _brackets(self, c, x, y, w, h, color, arm=18):
        for cx, cy, dx, dy in ((x, y, 1, 1), (x + w, y, -1, 1), (x, y + h, 1, -1), (x + w, y + h, -1, -1)):
            c.bar(cx if dx > 0 else cx - arm, cy if dy > 0 else cy - 2, arm, 2, color)
            c.bar(cx if dx > 0 else cx - 2, cy if dy > 0 else cy - arm, 2, arm, color)

    def header(self, c, p, idx):
        t = c.t
        label = f"// {idx + 1:02d}" + (f"   {p['subtitle'][:90]}" if p["subtitle"] else "")
        c.text(PAD_X, PAD_TOP + 6, BODY_W, 22, label, 15, t.accent, bold=True)
        size = _title_size(p["title"], BODY_W, 38, 28)
        lines = min(2, _est_lines(p["title"], BODY_W, size, EM_BOLD))
        th = lines * size * 1.1
        c.text(PAD_X, BODY_Y - 24 - th, BODY_W, th + 6, p["title"], size, t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=1.0)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 160, 20, deck_title[:120], 12, t.muted)
        c.text(W - PAD_X - 160, FOOT_Y + 6, 160, 20, f"[{idx + 1:02d}/{total:02d}]", 13, t.accent, bold=True,
               align=PP_ALIGN.RIGHT)

    def panels(self, c, items: List[tuple], top: float, bottom: float) -> None:
        t = c.t
        n = len(items)
        cols = n if n <= 3 else (2 if n == 4 else 3)
        rows = (n + cols - 1) // cols
        gap = 18
        cw = (BODY_W - gap * (cols - 1)) / cols
        avail = (bottom - top - gap * (rows - 1)) / rows
        strip = 50
        inner = cw - 44
        ts = fit([ti for ti, _ in items], inner - 46, strip - 8, 19, 13, em=EM_BOLD, spacing=1.0)
        bs = fit([b for _, b in items], inner, avail - strip - 40, 20 if n <= 3 else 18, 13)
        ch = min(avail, strip + 22 + max(text_h(b, inner, bs) for _, b in items) + 24)
        oy = top + max(0, (bottom - top - (ch * rows + gap * (rows - 1))) / 2)
        line = _mix(t.card, t.accent, 0.45)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (ch + gap)
            c.rect(x, y, cw, ch, t.card, line, rounded=False)
            c.rect(x, y, cw, strip, _mix(t.card, t.accent, 0.14), line, rounded=False)
            c.text(x + 18, y, 44, strip, f"{i + 1:02d}", 16, t.accent, bold=True, anchor=MSO_ANCHOR.MIDDLE)
            c.text(x + 62, y, inner - 40, strip, ti, ts, t.fg, font=DISPLAY, bold=True, anchor=MSO_ANCHOR.MIDDLE,
                   spacing=1.0)
            if body:
                c.text(x + 22, y + strip + 20, inner, ch - strip - 28, body, bs, t.muted, spacing=1.15)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.panels(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = BODY_W - 120
        sz = fit(items, w, (bottom - top) / len(items) - 26, 22, 14, spacing=1.2)
        hs = [text_h(x, w, sz, spacing=1.2) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 26 * (len(hs) - 1)) / 2)
        for x, hh in zip(items, hs):
            c.text(PAD_X + 8, y - 2, 40, 30, ">", 22, t.accent, bold=True)
            c.text(PAD_X + 48, y, w, hh + 8, x, sz, t.fg, spacing=1.2)
            y += hh + 26

    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        gap = 18
        cw = (BODY_W - gap * (n - 1)) / n
        longest = max(len(s["val"]) for s in lst)
        size = min(80 if n <= 2 else 64 if n == 3 else 54, int((cw - 56) / (0.6 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], cw - 56, 100, 20, 13)
        pcts = [_pct(s["val"]) for s in lst]
        ch = 40 + size * 1.2 + 30 + max(text_h(s["lbl"], cw - 56, ls) for s in lst) + 34
        top = BODY_Y + max(0, (BODY_AREA - ch) / 2)
        for i, s in enumerate(lst):
            x = PAD_X + i * (cw + gap)
            c.rect(x, top, cw, ch, t.card, None, rounded=False)
            self._brackets(c, x, top, cw, ch, t.accent)
            c.text(x + 28, top + 34, cw - 56, size * 1.25, s["val"], size, t.accent, bold=True)
            y = top + 34 + size * 1.2 + 10
            track = cw - 56
            c.bar(x + 28, y, track, 4, _mix(t.card, t.fg, 0.18))
            if pcts[i] is not None:
                c.bar(x + 28, y, max(4, track * pcts[i] / 100), 4, t.accent)
            c.text(x + 28, y + 20, cw - 56, 110, s["lbl"], ls, t.fg, spacing=1.15)
        return True

    def compare(self, c, p):
        t = c.t
        cards = p["cards"]
        left = [cd for cd in cards if cd.get("column") != "right"][:3]
        right = [cd for cd in cards if cd.get("column") == "right"][:3]
        if not right:
            half = (len(left) + 1) // 2
            left, right = left[:half], left[half:]
        if not left or not right:
            return False
        gap = 18
        w = (BODY_W - gap) / 2
        inner = w - 56
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], inner, (BODY_AREA - 60) / per - 50, 20, 13)
        hs = [sum(34 + text_h(cd["body"], inner, bs) + 22 for cd in lst) for lst in (left, right)]
        ch = min(BODY_AREA, max(hs) + 40)
        top = BODY_Y + (BODY_AREA - ch) / 2
        for k, (lst, tone) in enumerate(((left, t.accent), (right, t.accent2))):
            x = PAD_X + k * (w + gap)
            c.rect(x, top, w, ch, t.card, None, rounded=False)
            c.bar(x, top, 4, ch, tone)
            y = top + 24
            for cd in lst:
                c.text(x + 28, y, inner, 30, cd["title"] or "", 20, tone, bold=True)
                y += 34
                if cd["body"]:
                    bh = text_h(cd["body"], inner, bs)
                    c.text(x + 28, y, inner, bh + 8, cd["body"], bs, t.fg, spacing=1.15)
                    y += bh
                y += 22
        return True

    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        arrow = 34
        w = (BODY_W - arrow * (n - 1)) / n
        inner = w - 36
        ts = fit([st["title"] for st in lst], inner, 56, 20, 14, em=EM_BOLD, spacing=1.0)
        ds = fit([st["desc"] for st in lst], inner, BODY_AREA - 140, 18, 12)
        need = 56 + max(text_h(st["title"], inner, ts, em=EM_BOLD, spacing=1.0) for st in lst) + 14 + \
            max(text_h(st["desc"], inner, ds) for st in lst) + 30
        ch = min(BODY_AREA, max(140, need))
        top = BODY_Y + (BODY_AREA - ch) / 2
        line = _mix(t.card, t.accent, 0.45)
        for i, st in enumerate(lst):
            x = PAD_X + i * (w + arrow)
            c.rect(x, top, w, ch, t.card, line, rounded=False)
            c.text(x + 18, top + 16, inner, 24, f"{st['num']:02d}", 15, t.accent, bold=True)
            th = text_h(st["title"], inner, ts, em=EM_BOLD, spacing=1.0)
            c.text(x + 18, top + 46, inner, th + 6, st["title"], ts, t.fg, font=DISPLAY, bold=True, spacing=1.0)
            if st["desc"]:
                c.text(x + 18, top + 46 + th + 14, inner, ch - th - 70, st["desc"], ds, t.muted, spacing=1.15)
            if i < n - 1:
                c.rect(x + w + 6, top + ch / 2 - 11, arrow - 12, 22, t.accent, None, shape=MSO_SHAPE.RIGHT_ARROW)
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _points(p)
        if last:
            pts = [x for x in (v._THANKS.sub("", x).strip() for x in pts) if x]
        if not pts:
            return False
        self.header(c, p, idx)
        pts = pts[:4]
        bottom = BODY_BOTTOM - (60 if last else 0)
        sz = fit(pts, BODY_W - 120, (bottom - BODY_Y) / len(pts) - 28, 22, 14, spacing=1.2)
        hs = [text_h(x, BODY_W - 120, sz, spacing=1.2) for x in pts]
        y = BODY_Y + max(0, (bottom - BODY_Y - sum(hs) - 26 * (len(hs) - 1)) / 2)
        for x, hh in zip(pts, hs):
            c.text(PAD_X + 8, y - 2, 40, 30, ">", 22, t.accent, bold=True)
            c.text(PAD_X + 48, y, BODY_W - 120, hh + 8, x, sz, t.fg, spacing=1.2)
            y += hh + 26
        if last:
            thanks, q = _thanks(c)
            self._brackets(c, PAD_X, BODY_BOTTOM - 52, BODY_W, 60, t.accent)
            c.text(PAD_X + 28, BODY_BOTTOM - 52, 560, 60, thanks, 21, t.fg, font=DISPLAY, bold=True,
                   anchor=MSO_ANCHOR.MIDDLE)
            c.text(W - PAD_X - 528, BODY_BOTTOM - 52, 500, 60, "// " + q, 16, t.accent, align=PP_ALIGN.RIGHT,
                   anchor=MSO_ANCHOR.MIDDLE)
        self.footer(c, p, idx, total, deck_title)
        return True


KITS: Dict[str, Kit] = {k.name: k for k in (Consulting(), Editorial(), Lab())}


def get(kit: str) -> Optional[Kit]:
    return KITS.get(kit or "")


def draw(c: Canvas, layout: str, p: dict, idx: int, total: int, deck_title: str) -> bool:
    """Kitli (Professional) dizaynda slaydni chizadi. Kit yo'q yoki muqova bo'lsa False."""
    kit = get(getattr(c.t, "kit", ""))
    return bool(kit) and kit.draw(c, layout, p, idx, total, deck_title)


__all__ = ["KITS", "KIT_OF", "draw", "get", "EM_BODY"]
