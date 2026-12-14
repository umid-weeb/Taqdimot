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
- swiss — qalin qora chiziqlar, katta indeks raqami, qutisiz modul to'r, bitta aksent modul.
- journal — ilmiy maqola: «2.» bo'lim, «2.1» kichik bo'limlar, booktabs jadval, doirali metod oqimi.
- museum — markazlashgan serif, rim raqamlari, qo'sh ramkali eksponat yorliqlari, bezak chiziq.
- organic — yumshoq yumaloq yuzalar, doira-nishonlar, ko'rsatkichlar doirada, to'yinib boruvchi bosqichlar.
- cinematic — kino kadri polosalari, plakat-panellar (matn pastda), kinolenta bosqichlar.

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
from .textcut import cut
from .pptx_v2 import (BODY_W, BODY_Y, DISPLAY, EM_BOLD, EM_BODY, FOOT_Y, H, PAD_TOP, PAD_X, W, Canvas,
                      _est_lines, _mix, fit, text_h)

BODY_BOTTOM = FOOT_Y - 18
BODY_AREA = BODY_BOTTOM - BODY_Y

# Art-direktor uslubi -> ichki slayd kompozitsiyasi (2-iteratsiya: har uslubning o'z kiti).
KIT_OF = {d: d for d in ("consulting", "editorial", "lab", "swiss", "journal", "museum", "organic", "cinematic")}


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
    return cut(", ".join(src), 150, sentence=False)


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
        lone = len(p["texts"]) == 1 and len(p["texts"][0]) <= 160   # sarlavha + bitta qisqa jumla (bo'lim slaydi)
        return bool(p["title"]) and (lone or not p["texts"]) and not any(
            p[k] for k in ("cards", "steps", "stats", "charts", "events", "quadrants", "images")) and not p["table"]

    def statement(self, c: Canvas, p: dict, idx: int, total: int, deck_title: str) -> None:
        """Bitta katta fikr: sahifa markazida, chap tomonda aksent chizig'i."""
        t = c.t
        tw = BODY_W - 160
        sub = p["texts"][0] if p["texts"] else ""
        size = fit(p["title"], tw, 300, 44, 26, em=EM_BOLD, spacing=1.1)
        th = text_h(p["title"], tw, size, em=EM_BOLD, spacing=1.1)
        sh = text_h(sub, tw, 22, spacing=1.2) + 22 if sub else 0
        top = (H - th - sh) / 2 - 10
        c.bar(PAD_X + 40, top + 6, 6, th + sh - 6, t.accent)
        c.text(PAD_X + 80, top, tw, th + 12, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=1.1)
        if sub:
            c.text(PAD_X + 80, top + th + 22, tw, sh, sub, 22, t.muted, spacing=1.2)
        self.footer(c, p, idx, total, deck_title)

    def draw(self, c: Canvas, layout: str, p: dict, idx: int, total: int, deck_title: str) -> bool:
        """Slaydni to'liq chizadi (True) yoki muqova kabi kitga tegishli bo'lmasa False."""
        if layout in ("title", "hero_image"):
            return False
        if p.get("outline"):                                # «Reja»: kitning sarlavhasi va pastki qismi bilan
            self.header(c, p, idx)
            v.outline_list(c, p["texts"])
            self.footer(c, p, idx, total, deck_title)
            return True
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
        if v._side_image(c, p) or layout == "image_showcase":
            # Kit tanalari rasm chizmaydi; rasmli slayd klassik tana (o'ng ustunda rasm) bilan, lekin kitning
            # o'z sarlavha/pastki qismi bilan chiziladi — har kontent slaydida rasm (mijoz talabi).
            v.content_body(c, "bento_cards" if layout == "closing" else layout, p)
            self.footer(c, p, idx, total, deck_title)
            return True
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
            c.text(PAD_X, y, BODY_W - 120, 22, cut(p["subtitle"], 110), 15, t.accent, bold=True)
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
        note = f"{c.l['source']}: {src}" if src else cut(deck_title, 120)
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
            c.text(PAD_X, PAD_TOP + 10, BODY_W - 120, 24, cut(p["subtitle"], 110), 16, t.muted, font=DISPLAY, italic=True)
        size = _title_size(p["title"], BODY_W, 42, 30, em=0.5)
        lines = min(2, _est_lines(p["title"], BODY_W, size, 0.5))
        th = lines * size * 1.1
        c.text(PAD_X, BODY_Y - 26 - th, BODY_W, th + 8, p["title"], size, t.fg, font=DISPLAY,
               anchor=MSO_ANCHOR.BOTTOM, spacing=0.98)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.bar(PAD_X, FOOT_Y - 2, BODY_W, 1, t.border)
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 140, 20, cut(deck_title, 120), 13, t.muted, font=DISPLAY, italic=True)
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
        label = f"// {idx + 1:02d}" + (f"   {cut(p['subtitle'], 90)}" if p["subtitle"] else "")
        c.text(PAD_X, PAD_TOP + 6, BODY_W, 22, label, 15, t.accent, bold=True)
        size = _title_size(p["title"], BODY_W, 38, 28)
        lines = min(2, _est_lines(p["title"], BODY_W, size, EM_BOLD))
        th = lines * size * 1.1
        c.text(PAD_X, BODY_Y - 24 - th, BODY_W, th + 6, p["title"], size, t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=1.0)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 160, 20, cut(deck_title, 120), 12, t.muted)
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


# ================================================================== umumiy yordamchilar (5 uslub)
_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV",
          "XVI", "XVII", "XVIII", "XIX", "XX")


def _roman(n: int) -> str:
    return _ROMAN[n - 1] if 1 <= n <= len(_ROMAN) else str(n)


def _grid(n: int) -> tuple[int, int]:
    cols = n if n <= 3 else (2 if n == 4 else 3)
    return cols, (n + cols - 1) // cols


def _sides(p: dict) -> tuple[list, list]:
    cards = p["cards"]
    left = [cd for cd in cards if cd.get("column") != "right"][:3]
    right = [cd for cd in cards if cd.get("column") == "right"][:3]
    if not right:
        half = (len(left) + 1) // 2
        left, right = left[:half], left[half:]
    return left, right


def _closing_points(p: dict, last: bool) -> List[str]:
    pts = _points(p)
    if last:
        pts = [x for x in (v._THANKS.sub("", x).strip() for x in pts) if x]
    return pts


# ================================================================== swiss
class Swiss(Kit):
    """Shveytsariya grid: qalin qora chiziqlar, katta indeks raqami, qutisiz modul to'r,
    bitta modul aksent rangga to'liq bo'yaladi (plakat urg'usi)."""
    name = "swiss"

    def header(self, c, p, idx):
        t = c.t
        c.bar(PAD_X, PAD_TOP, 96, 8, t.fg)
        c.text(W - PAD_X - 160, PAD_TOP - 8, 160, 64, f"{idx + 1:02d}", 52, t.accent, font=DISPLAY, bold=True,
               align=PP_ALIGN.RIGHT)
        if p["subtitle"]:
            c.text(PAD_X + 120, PAD_TOP - 6, BODY_W - 320, 24, cut(p["subtitle"], 90), 15, t.muted, bold=True)
        tw = BODY_W - 180
        size = _title_size(p["title"], tw, 40, 28)
        lines = min(2, _est_lines(p["title"], tw, size, EM_BOLD))
        th = lines * size * 1.08
        c.text(PAD_X, BODY_Y - 22 - th, tw, th + 6, p["title"], size, t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=0.98)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.bar(PAD_X, FOOT_Y - 4, BODY_W, 2, t.fg)
        src = _sources(p)
        note = f"{c.l['source']}: {src}" if src else cut(deck_title, 120)
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 140, 20, note, 12, t.fg, bold=True)
        c.text(W - PAD_X - 120, FOOT_Y + 6, 120, 20, f"{idx + 1}/{total}", 12, t.fg, bold=True, align=PP_ALIGN.RIGHT)

    def grid(self, c, items: List[tuple], top: float, bottom: float) -> None:
        t = c.t
        n = len(items)
        cols, rows = _grid(n)
        gap = 28
        cw = (BODY_W - gap * (cols - 1)) / cols
        avail = (bottom - top - gap * (rows - 1)) / rows
        pad = 24
        inner = cw - 2 * pad
        ts = fit([ti for ti, _ in items], inner, 3 * 26 * 1.08, 26 if cols <= 2 else 23, 16, em=EM_BOLD, spacing=1.05)
        t_h = max(text_h(ti, inner, ts, em=EM_BOLD, spacing=1.05) for ti, _ in items)
        bs = fit([b for _, b in items], inner, avail - 8 - 22 - t_h - 14 - 22, min(20, ts - 3), 13)
        ch = min(avail, 8 + 22 + t_h + 14 + max(text_h(b, inner, bs) for _, b in items) + 26)
        oy = top + max(0, (bottom - top - (ch * rows + gap * (rows - 1))) / 2)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (ch + gap)
            hot = i == 0 and n > 1
            if hot:
                c.rect(x, y, cw, ch, t.accent, None, rounded=False)
                tc = bc = t.on_accent
                tx = x + pad
            else:
                c.bar(x, y, cw, 8, t.fg)
                tc, bc, tx = t.fg, t.muted, x
            ty = y + 8 + 22
            if ti:
                c.text(tx, ty, inner, t_h + 6, ti, ts, tc, font=DISPLAY, bold=True, spacing=1.05)
                ty += t_h + 14
            if body:
                c.text(tx, ty, inner, y + ch - ty, body, bs, bc, spacing=1.2)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.grid(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = BODY_W - 130
        sz = fit(items, w, (bottom - top) / len(items) - 28, 24, 14, spacing=1.2)
        hs = [text_h(x, w, sz, spacing=1.2) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 28 * (len(hs) - 1)) / 2)
        for i, (x, hh) in enumerate(zip(items, hs)):
            c.text(PAD_X, y - 10, 100, 54, str(i + 1), 44, t.accent, font=DISPLAY, bold=True)
            c.text(PAD_X + 110, y, w, hh + 8, x, sz, t.fg, spacing=1.2)
            y += hh + 28

    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        gap = 32
        cw = (BODY_W - gap * (n - 1)) / n
        longest = max(len(s["val"]) for s in lst)
        size = min(120 if n <= 2 else 96 if n == 3 else 76, int(cw / (0.64 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], cw, 120, 20, 13)
        notes = p["texts"][:1]
        block = 28 + size * 1.1 + 16 + max(text_h(s["lbl"], cw, ls) for s in lst)
        top = BODY_Y + max(0, (BODY_AREA - block - (80 if notes else 0)) / 2)
        for i, s in enumerate(lst):
            x = PAD_X + i * (cw + gap)
            tone = t.accent if i == 0 else t.fg
            c.bar(x, top, cw, 8, tone)
            c.text(x, top + 20, cw, size * 1.2, s["val"], size, tone, font=DISPLAY, bold=True, spacing=0.9)
            c.text(x, top + 28 + size * 1.1, cw, 130, s["lbl"], ls, t.fg, spacing=1.15)
        if notes:
            ny = top + block + 30
            nsz = fit(notes[0], BODY_W - 130, 56, 22, 14, em=EM_BOLD)
            c.bar(PAD_X, ny, 8, 48, t.accent)
            c.text(PAD_X + 28, ny, BODY_W - 130, 56, notes[0], nsz, t.fg, bold=True, anchor=MSO_ANCHOR.MIDDLE)
        return True

    def compare(self, c, p):
        t = c.t
        left, right = _sides(p)
        if not left or not right:
            return False
        w = BODY_W / 2
        pad = 36
        inner = w - 2 * pad
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], inner, (BODY_AREA - 2 * pad) / per - 50, 21, 13)
        hs = [sum((40 if cd["title"] else 0) + text_h(cd["body"], inner, bs) + 24 for cd in lst) for lst in (left, right)]
        ch = min(BODY_AREA, max(hs) + 2 * pad - 24)
        top = BODY_Y + (BODY_AREA - ch) / 2
        c.rect(PAD_X, top, w, ch, t.fg, None, rounded=False)
        c.rect(PAD_X + w, top, w, ch, None, t.fg, rounded=False)
        for k, lst in enumerate((left, right)):
            x = PAD_X + k * w + pad
            y = top + pad
            title_c = t.bg if k == 0 else t.accent
            body_c = t.bg if k == 0 else t.fg
            for cd in lst:
                if cd["title"]:
                    c.text(x, y, inner, 36, cd["title"], 24, title_c, font=DISPLAY, bold=True)
                    y += 40
                if cd["body"]:
                    bh = text_h(cd["body"], inner, bs)
                    c.text(x, y, inner, bh + 8, cd["body"], bs, body_c, spacing=1.2)
                    y += bh
                y += 24
        return True

    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        gap = 28
        w = (BODY_W - gap * (n - 1)) / n
        ts = fit([st["title"] for st in lst], w, 3 * 22 * 1.08, 22, 15, em=EM_BOLD, spacing=1.05)
        th = max(text_h(st["title"], w, ts, em=EM_BOLD, spacing=1.05) for st in lst)
        ds = fit([st["desc"] for st in lst], w, BODY_AREA - 104 - th - 14, min(18, ts - 2), 12)
        need = 104 + th + 14 + max(text_h(st["desc"], w, ds) for st in lst)
        top = BODY_Y + max(0, (BODY_AREA - need) / 2)
        c.bar(PAD_X, top + 80, BODY_W, 4, t.fg)
        for i, st in enumerate(lst):
            x = PAD_X + i * (w + gap)
            c.text(x, top - 8, w, 84, str(st["num"]), 72, t.accent, font=DISPLAY, bold=True)
            c.bar(x, top + 74, 16, 16, t.accent)
            c.text(x, top + 104, w, th + 6, st["title"], ts, t.fg, font=DISPLAY, bold=True, spacing=1.05)
            if st["desc"]:
                c.text(x, top + 104 + th + 14, w, BODY_BOTTOM - top - 104 - th - 14, st["desc"], ds, t.muted,
                       spacing=1.15)
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _closing_points(p, last)[:4]
        c.bar(PAD_X, PAD_TOP, 96, 8, t.fg)
        size = fit(p["title"], 440, 280, 72, 36, em=EM_BOLD, spacing=0.95)
        c.text(PAD_X, PAD_TOP + 40, 440, 300, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=0.95)
        if last:
            thanks, q = _thanks(c)
            c.rect(PAD_X, FOOT_Y - 124, 440, 100, t.accent, None, rounded=False)
            c.text(PAD_X + 24, FOOT_Y - 112, 392, 40, thanks, 24, t.on_accent, font=DISPLAY, bold=True)
            c.text(PAD_X + 24, FOOT_Y - 68, 392, 30, q, 15, t.on_accent)
        if pts:
            x0, w0 = PAD_X + 520, BODY_W - 520
            sz = fit(pts, w0 - 80, (FOOT_Y - PAD_TOP - 80) / len(pts) - 30, 22, 14, spacing=1.2)
            hs = [text_h(x, w0 - 80, sz, spacing=1.2) for x in pts]
            y = max(PAD_TOP + 40, (H - sum(hs) - 30 * (len(hs) - 1)) / 2)
            for i, (x, hh) in enumerate(zip(pts, hs)):
                c.bar(x0, y - 12, w0, 2 if i == 0 else 1, t.fg)
                c.text(x0, y - 4, 60, 44, str(i + 1), 34, t.accent, font=DISPLAY, bold=True)
                c.text(x0 + 80, y, w0 - 80, hh + 8, x, sz, t.fg, spacing=1.2)
                y += hh + 30
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== journal
class Journal(Kit):
    """Ilmiy jurnal: ikki qavat yupqa chiziq, bo'lim raqami («2.»), kichik bo'limlar «2.1»,
    ko'rsatkichlar ilmiy jadval (booktabs) ko'rinishida, metodologiya — doirali vertikal oqim."""
    name = "journal"

    def header(self, c, p, idx):
        t = c.t
        c.sec = idx
        c.bar(PAD_X, PAD_TOP, BODY_W, 1, t.fg)
        c.bar(PAD_X, PAD_TOP + 4, BODY_W, 1, t.fg)
        if p["subtitle"]:
            c.text(PAD_X, PAD_TOP + 14, BODY_W, 22, cut(p["subtitle"], 120), 15, t.muted, font=DISPLAY, italic=True)
        tw = BODY_W - 70
        size = _title_size(p["title"], tw, 36, 26, em=0.52)
        lines = min(2, _est_lines(p["title"], tw, size, 0.52))
        th = lines * size * 1.12
        y = BODY_Y - 24 - th
        c.text(PAD_X, y, 64, size * 1.3, f"{idx}.", size, t.accent, font=DISPLAY, bold=True)
        c.text(PAD_X + 70, y, tw, th + 8, p["title"], size, t.fg, font=DISPLAY, bold=True, spacing=1.05)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.bar(PAD_X, FOOT_Y - 2, BODY_W, 1, t.border)
        src = _sources(p)
        note = f"{c.l['source']}: {src}" if src else cut(deck_title, 120)
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 120, 20, note, 12, t.muted, font=DISPLAY, italic=True)
        c.text(W - PAD_X - 100, FOOT_Y + 5, 100, 20, str(idx + 1), 13, t.accent, font=DISPLAY, bold=True,
               align=PP_ALIGN.RIGHT)

    def cards(self, c, p):
        t = c.t
        items = [(cd["title"], cd["body"]) for cd in p["cards"][:6]]
        if not items:
            return False
        sec = getattr(c, "sec", 1)
        n = len(items)
        cols = 1 if n == 1 else 2
        rows = (n + cols - 1) // cols
        gap = 64
        cw = (BODY_W - gap) / 2 if cols == 2 else BODY_W * 0.72
        inner = cw - 60
        avail = (BODY_AREA - 18 * (rows - 1)) / rows
        ts = fit([ti for ti, _ in items], inner, 2 * 23 * 1.12, 23, 16, em=EM_BOLD, spacing=1.05)
        t_h = max(text_h(ti, inner, ts, em=EM_BOLD, spacing=1.05) for ti, _ in items)
        bs = fit([b for _, b in items], inner, avail - 16 - t_h - 10 - 10, min(20, ts - 2), 13)
        row_h = min(avail, 16 + t_h + 10 + max(text_h(b, inner, bs) for _, b in items) + 14)
        oy = BODY_Y + max(0, (BODY_AREA - row_h * rows - 18 * (rows - 1)) / 2)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (row_h + 18)
            c.bar(x, y, cw, 1, t.border)
            c.text(x, y + 14, 56, 30, f"{sec}.{i + 1}", min(ts, 20), t.accent, font=DISPLAY, bold=True)
            ty = y + 14
            if ti:
                c.text(x + 60, ty, inner, t_h + 6, ti, ts, t.fg, font=DISPLAY, bold=True, spacing=1.05)
                ty += t_h + 10
            if body:
                c.text(x + 60, ty, inner, y + row_h - ty, body, bs, t.muted, spacing=1.22)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = BODY_W - 200
        sz = fit(items, w, (bottom - top) / len(items) - 22, 22, 14, spacing=1.22)
        hs = [text_h(x, w, sz, spacing=1.22) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 22 * (len(hs) - 1)) / 2)
        for i, (x, hh) in enumerate(zip(items, hs)):
            c.text(PAD_X + 20, y, 50, 30, f"{i + 1}.", sz, t.accent, font=DISPLAY, bold=True)
            c.text(PAD_X + 70, y, w, hh + 8, x, sz, t.fg, spacing=1.22)
            y += hh + 22

    def stats(self, c, p):
        """Ilmiy jadval: qalin yuqori/pastki chiziq, ingichka ajratgich; chapda qiymat, o'ngda izoh."""
        t = c.t
        lst = p["stats"][:5]
        if not lst:
            return False
        n = len(lst)
        val_w = 320
        lbl_w = BODY_W - val_w - 80
        longest = max(len(s["val"]) for s in lst)
        vs = min(44, int((val_w - 20) / (0.56 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], lbl_w, BODY_AREA / n - 30, 22, 14, spacing=1.15)
        row = max(vs * 1.3, max(text_h(s["lbl"], lbl_w, ls, spacing=1.15) for s in lst)) + 30
        row = min(row, (BODY_AREA - 10) / n)
        top = BODY_Y + max(0, (BODY_AREA - row * n) / 2)
        x0 = PAD_X + 40
        c.bar(x0, top, BODY_W - 80, 2, t.fg)
        for i, s in enumerate(lst):
            y = top + i * row
            if i:
                c.bar(x0, y, BODY_W - 80, 1, t.border)
            c.text(x0, y, val_w, row, s["val"], vs, t.accent, font=DISPLAY, bold=True, anchor=MSO_ANCHOR.MIDDLE)
            c.text(x0 + val_w, y, lbl_w, row, s["lbl"], ls, t.fg, anchor=MSO_ANCHOR.MIDDLE, spacing=1.15)
        c.bar(x0, top + row * n, BODY_W - 80, 2, t.fg)
        return True

    def compare(self, c, p):
        t = c.t
        left, right = _sides(p)
        if not left or not right:
            return False
        gap = 64
        w = (BODY_W - gap) / 2
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], w, (BODY_AREA - 40) / per - 52, 21, 13)
        hs = [sum((40 if cd["title"] else 0) + text_h(cd["body"], w, bs) + 26 for cd in lst) for lst in (left, right)]
        block = max(hs) + 16
        top = BODY_Y + max(0, (BODY_AREA - block) / 2)
        c.bar(PAD_X, top, BODY_W, 2, t.fg)
        c.bar(PAD_X, top + block, BODY_W, 2, t.fg)
        _vline(c, PAD_X + w + gap / 2, top + 16, top + block - 16, t.border)
        for k, (lst, tone) in enumerate(((left, t.accent), (right, t.accent2))):
            x = PAD_X + k * (w + gap)
            y = top + 22
            for j, cd in enumerate(lst):
                if j:
                    c.bar(x, y - 13, w, 1, t.border)
                if cd["title"]:
                    c.text(x, y, w, 34, cd["title"], 22, tone, font=DISPLAY, bold=True)
                    y += 40
                if cd["body"]:
                    bh = text_h(cd["body"], w, bs)
                    c.text(x, y, w, bh + 8, cd["body"], bs, t.fg, spacing=1.2)
                    y += bh
                y += 26
        return True

    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        tw = BODY_W - 120
        slot = BODY_AREA / n
        ts = fit([st["title"] for st in lst], tw, 30, 22, 15, em=EM_BOLD)
        ds = fit([st["desc"] for st in lst], tw, slot - 44, 19, 12)
        slot = min(slot, max(64, 40 + max(text_h(st["desc"], tw, ds) for st in lst) + 20))
        top = BODY_Y + max(0, (BODY_AREA - slot * n) / 2)
        c.bar(PAD_X + 21, top + 22, 2, slot * (n - 1), t.border)
        for i, st in enumerate(lst):
            y = top + i * slot
            c.rect(PAD_X, y, 44, 44, t.bg, t.accent, shape=MSO_SHAPE.OVAL)
            c.text(PAD_X, y, 44, 44, str(st["num"]), 17, t.accent, font=DISPLAY, bold=True, align=PP_ALIGN.CENTER,
                   anchor=MSO_ANCHOR.MIDDLE)
            c.text(PAD_X + 76, y + 6, tw, 32, st["title"], ts, t.fg, font=DISPLAY, bold=True)
            if st["desc"]:
                c.text(PAD_X + 76, y + 40, tw, slot - 40, st["desc"], ds, t.muted, spacing=1.18)
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def quote(self, c, p, idx, total, deck_title):
        t = c.t
        q = p["quote"]
        tw = BODY_W - 260
        qs = fit(q["text"], tw, 280, 34, 20, em=0.5, spacing=1.2)
        qh = text_h(q["text"], tw, qs, em=0.5, spacing=1.2)
        who = q["author"] + (f", {q['role']}" if q["role"] else "")
        top = max(PAD_TOP + 40, (H - qh - 80) / 2)
        c.bar(PAD_X + 100, top, 4, qh + 8, t.accent)
        c.text(PAD_X + 130, top, tw, qh + 12, q["text"], qs, t.fg, font=DISPLAY, italic=True, spacing=1.2)
        if who.strip():
            c.text(PAD_X + 130, top + qh + 26, tw, 28, who, 18, t.muted, font=DISPLAY, align=PP_ALIGN.RIGHT)
        self.footer(c, p, idx, total, deck_title)
        return True

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _closing_points(p, last)[:5]
        if not pts:
            return False
        self.header(c, p, idx)
        bottom = BODY_BOTTOM - (56 if last else 0)
        self.lines(c, pts, BODY_Y, bottom)
        if last:
            thanks, q = _thanks(c)
            c.bar(PAD_X, BODY_BOTTOM - 40, BODY_W, 1, t.fg)
            c.text(PAD_X, BODY_BOTTOM - 30, 600, 34, thanks, 22, t.accent, font=DISPLAY, italic=True)
            c.text(W - PAD_X - 500, BODY_BOTTOM - 26, 500, 28, q, 16, t.muted, align=PP_ALIGN.RIGHT)
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== museum
class Museum(Kit):
    """Muzey katalogi: markazlashgan serif sarlavha va bezak (chiziq-nuqta-chiziq), rim raqamlari,
    kartalar — qo'sh ramkali eksponat yorliqlari."""
    name = "museum"

    @staticmethod
    def _ornament(c, cx, y, w=120):
        a = c.t.accent
        c.bar(cx - w / 2, y, w / 2 - 12, 1, a)
        c.bar(cx + 12, y, w / 2 - 12, 1, a)
        c.rect(cx - 4, y - 4, 8, 8, a, None, shape=MSO_SHAPE.OVAL)

    @staticmethod
    def _frame(c, x, y, w, h):
        t = c.t
        c.rect(x, y, w, h, None, t.border, rounded=False)
        c.rect(x + 6, y + 6, w - 12, h - 12, None, t.border, rounded=False)

    def header(self, c, p, idx):
        t = c.t
        c.text(PAD_X, PAD_TOP - 16, BODY_W, 24, _roman(idx), 16, t.accent, font=DISPLAY, align=PP_ALIGN.CENTER)
        if p["subtitle"]:
            c.text(PAD_X + 80, PAD_TOP + 8, BODY_W - 160, 22, cut(p["subtitle"], 110), 15, t.muted, font=DISPLAY,
                   italic=True, align=PP_ALIGN.CENTER)
        tw = BODY_W - 160
        size = _title_size(p["title"], tw, 38, 26, em=0.5)
        lines = min(2, _est_lines(p["title"], tw, size, 0.5))
        th = lines * size * 1.1
        c.text(PAD_X + 80, BODY_Y - 34 - th, tw, th + 8, p["title"], size, t.fg, font=DISPLAY, align=PP_ALIGN.CENTER,
               spacing=1.02)
        self._ornament(c, W / 2, BODY_Y - 14)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.text(PAD_X, FOOT_Y + 6, 420, 20, cut(deck_title, 70), 12, t.muted, font=DISPLAY, italic=True)
        c.bar(W / 2 - 50, FOOT_Y + 16, 30, 1, t.border)
        c.bar(W / 2 + 20, FOOT_Y + 16, 30, 1, t.border)
        c.text(W / 2 - 20, FOOT_Y + 5, 40, 22, str(idx + 1), 13, t.accent, font=DISPLAY, align=PP_ALIGN.CENTER)

    def plaques(self, c, items: List[tuple], top: float, bottom: float) -> None:
        t = c.t
        n = len(items)
        cols, rows = _grid(n)
        gap = 28
        cw = (BODY_W - gap * (cols - 1)) / cols
        avail = (bottom - top - gap * (rows - 1)) / rows
        inner = cw - 64
        top_pad, num_h, rule_h, bot_pad = (26, 30, 24, 30) if rows == 1 else (18, 24, 18, 18)
        ts = fit([ti for ti, _ in items], inner, 2 * 24 * 1.1, 24 if rows == 1 else 20, 15, em=0.52, spacing=1.05)
        t_h = max(text_h(ti, inner, ts, em=0.52, spacing=1.05) for ti, _ in items)
        chrome = top_pad + num_h + t_h + rule_h + bot_pad
        bs = fit([b for _, b in items], inner, avail - chrome, min(19, ts - 3), 11)
        ch = min(avail, chrome + max(text_h(b, inner, bs) for _, b in items))
        oy = top + max(0, (bottom - top - (ch * rows + gap * (rows - 1))) / 2)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (ch + gap)
            self._frame(c, x, y, cw, ch)
            yy = y + top_pad
            c.text(x + 32, yy, inner, 24, _roman(i + 1), 15, t.accent, font=DISPLAY, align=PP_ALIGN.CENTER)
            yy += num_h
            if ti:
                c.text(x + 32, yy, inner, t_h + 6, ti, ts, t.fg, font=DISPLAY, align=PP_ALIGN.CENTER, spacing=1.05)
                yy += t_h + rule_h // 2 - 2
            c.bar(x + cw / 2 - 16, yy, 32, 1, t.accent)
            yy += rule_h // 2 + 2
            if body:
                c.text(x + 32, yy, inner, y + ch - yy - 6, body, bs, t.muted, align=PP_ALIGN.CENTER, spacing=1.2)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.plaques(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = 840
        x0 = (W - w) / 2
        sz = fit(items, w - 70, (bottom - top) / len(items) - 24, 22, 14, spacing=1.22)
        hs = [text_h(x, w - 70, sz, spacing=1.22) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 24 * (len(hs) - 1)) / 2)
        for i, (x, hh) in enumerate(zip(items, hs)):
            c.text(x0, y, 56, 30, _roman(i + 1), sz, t.accent, font=DISPLAY, align=PP_ALIGN.RIGHT)
            c.text(x0 + 70, y, w - 70, hh + 8, x, sz, t.fg, spacing=1.22)
            y += hh + 24

    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        fw = min(BODY_W, 300 * n + 80)
        fx = (W - fw) / 2
        cw = (fw - 80) / n
        longest = max(len(s["val"]) for s in lst)
        size = min(76 if n <= 2 else 64, int((cw - 30) / (0.62 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], cw - 30, 110, 19, 13)
        inner_h = size * 1.2 + 30 + max(text_h(s["lbl"], cw - 30, ls) for s in lst)
        fh = inner_h + 90
        top = BODY_Y + max(0, (BODY_AREA - fh) / 2)
        self._frame(c, fx, top, fw, fh)
        for i, s in enumerate(lst):
            x = fx + 40 + i * cw
            if i:
                _vline(c, x, top + 46, top + fh - 46, t.border)
            c.text(x + 15, top + 42, cw - 30, size * 1.25, s["val"], size, t.fg, font=DISPLAY, align=PP_ALIGN.CENTER)
            c.bar(x + cw / 2 - 14, top + 46 + size * 1.2, 28, 1, t.accent)
            c.text(x + 15, top + 60 + size * 1.2, cw - 30, 120, s["lbl"], ls, t.muted, font=DISPLAY, italic=True,
                   align=PP_ALIGN.CENTER, spacing=1.15)
        return True

    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        w = BODY_W / n
        inner = w - 30
        ts = fit([st["title"] for st in lst], inner, 2 * 21 * 1.1, 21, 15, em=0.52, spacing=1.05)
        th = max(text_h(st["title"], inner, ts, em=0.52, spacing=1.05) for st in lst)
        ds = fit([st["desc"] for st in lst], inner, BODY_AREA - 90 - th - 12, min(17, ts - 2), 12)
        need = 84 + th + 12 + max(text_h(st["desc"], inner, ds) for st in lst)
        top = BODY_Y + max(0, (BODY_AREA - need) / 2)
        y0 = top + 46
        c.bar(PAD_X + w / 2, y0, w * (n - 1), 1, t.accent)
        for i, st in enumerate(lst):
            cx = PAD_X + i * w + w / 2
            c.text(cx - w / 2, top, w, 26, _roman(int(st["num"]) if str(st["num"]).isdigit() else i + 1), 18,
                   t.accent, font=DISPLAY, align=PP_ALIGN.CENTER)
            c.rect(cx - 7, y0 - 7, 14, 14, t.accent, None, shape=MSO_SHAPE.OVAL)
            c.text(cx - inner / 2, y0 + 30, inner, th + 6, st["title"], ts, t.fg, font=DISPLAY, align=PP_ALIGN.CENTER,
                   spacing=1.05)
            if st["desc"]:
                c.text(cx - inner / 2, y0 + 30 + th + 12, inner, BODY_BOTTOM - y0 - 42 - th, st["desc"], ds, t.muted,
                       align=PP_ALIGN.CENTER, spacing=1.15)
        return True

    def compare(self, c, p):
        t = c.t
        left, right = _sides(p)
        if not left or not right:
            return False
        gap = 40
        w = (BODY_W - gap) / 2
        inner = w - 80
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], inner, (BODY_AREA - 56) / per - 38 - 22, 20, 11)
        hs = [sum((38 if cd["title"] else 0) + text_h(cd["body"], inner, bs) + 22 for cd in lst) for lst in (left, right)]
        ch = min(BODY_AREA, max(hs) + 56)
        top = BODY_Y + (BODY_AREA - ch) / 2
        for k, (lst, tone) in enumerate(((left, t.accent), (right, t.accent2))):
            x = PAD_X + k * (w + gap)
            self._frame(c, x, top, w, ch)
            y = top + 34
            for cd in lst:
                if cd["title"]:
                    c.text(x + 40, y, inner, 32, cd["title"], 22, tone, font=DISPLAY, align=PP_ALIGN.CENTER)
                    y += 38
                if cd["body"]:
                    bh = text_h(cd["body"], inner, bs)
                    c.text(x + 40, y, inner, bh + 8, cd["body"], bs, t.fg, align=PP_ALIGN.CENTER, spacing=1.2)
                    y += bh
                y += 22
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    quote = Editorial.quote

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _closing_points(p, last)[:4]
        size = fit(p["title"], BODY_W - 200, 130, 54, 32, em=0.5, spacing=1.0)
        th = text_h(p["title"], BODY_W - 200, size, em=0.5, spacing=1.0)
        c.text(PAD_X + 100, PAD_TOP + 20, BODY_W - 200, th + 10, p["title"], size, t.fg, font=DISPLAY,
               align=PP_ALIGN.CENTER, spacing=1.0)
        oy = PAD_TOP + 40 + th
        self._ornament(c, W / 2, oy)
        bottom = FOOT_Y - (100 if last else 30)
        if pts:
            self.lines(c, pts, oy + 30, bottom)
        if last:
            thanks, q = _thanks(c)
            c.text(PAD_X, FOOT_Y - 90, BODY_W, 36, thanks, 26, t.accent, font=DISPLAY, italic=True,
                   align=PP_ALIGN.CENTER)
            c.text(PAD_X, FOOT_Y - 50, BODY_W, 24, q, 15, t.muted, align=PP_ALIGN.CENTER)
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== organic
class Organic(Kit):
    """Tabiiy materiallar: yumshoq yumaloq yuzalar, doira-nishonlar, «barg» belgili ro'yxat,
    ko'rsatkichlar — doiralar ichida, bosqichlar — tobora to'yinadigan yashil kartalar."""
    name = "organic"

    @staticmethod
    def _soft(c, x, y, w, h, fill, radius=26):
        s = c.rect(x, y, w, h, fill, None)
        s.adjustments[0] = min(0.5, radius / max(1, min(w, h)))
        return s

    def header(self, c, p, idx):
        t = c.t
        label = cut(p["subtitle"], 60) if p["subtitle"] else f"{idx + 1:02d}"
        pw = min(BODY_W * 0.6, 44 + len(label) * 8.6)
        self._soft(c, PAD_X, PAD_TOP - 4, pw, 32, t.accent_soft, radius=16)
        c.text(PAD_X, PAD_TOP - 4, pw, 32, label, 14, t.accent, bold=True, align=PP_ALIGN.CENTER,
               anchor=MSO_ANCHOR.MIDDLE)
        size = _title_size(p["title"], BODY_W, 40, 28, em=0.52)
        lines = min(2, _est_lines(p["title"], BODY_W, size, 0.52))
        th = lines * size * 1.1
        c.text(PAD_X, BODY_Y - 24 - th, BODY_W, th + 8, p["title"], size, t.fg, font=DISPLAY,
               anchor=MSO_ANCHOR.BOTTOM, spacing=1.02)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        c.rect(PAD_X, FOOT_Y + 11, 10, 10, t.accent, None, shape=MSO_SHAPE.OVAL)
        c.text(PAD_X + 22, FOOT_Y + 6, BODY_W - 160, 20, cut(deck_title, 120), 12, t.muted)
        c.text(W - PAD_X - 120, FOOT_Y + 6, 120, 20, f"{idx + 1} / {total}", 12, t.muted, align=PP_ALIGN.RIGHT)

    def _badge(self, c, x, y, d, label, size=17):
        t = c.t
        c.rect(x, y, d, d, t.accent, None, shape=MSO_SHAPE.OVAL)
        c.text(x, y, d, d, label, size, t.on_accent, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)

    def soft_cards(self, c, items: List[tuple], top: float, bottom: float) -> None:
        t = c.t
        n = len(items)
        cols, rows = _grid(n)
        gap = 22
        cw = (BODY_W - gap * (cols - 1)) / cols
        avail = (bottom - top - gap * (rows - 1)) / rows
        pad, badge = (28, 40) if rows == 1 else (20, 30)
        inner = cw - 2 * pad
        ts = fit([ti for ti, _ in items], inner, 2 * 23 * 1.1, 23 if cols <= 2 else 21, 15, em=0.52, spacing=1.05)
        t_h = max(text_h(ti, inner, ts, em=0.52, spacing=1.05) for ti, _ in items)
        bs = fit([b for _, b in items], inner, avail - pad - badge - 16 - t_h - 10 - pad, min(19, ts - 2), 11)
        ch = min(avail, pad + badge + 16 + t_h + 10 + max(text_h(b, inner, bs) for _, b in items) + pad)
        oy = top + max(0, (bottom - top - (ch * rows + gap * (rows - 1))) / 2)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (ch + gap)
            self._soft(c, x, y, cw, ch, t.card)
            self._badge(c, x + pad, y + pad, badge, str(i + 1), 17 if badge >= 40 else 14)
            ty = y + pad + badge + 16
            if ti:
                c.text(x + pad, ty, inner, t_h + 6, ti, ts, t.fg, font=DISPLAY, spacing=1.05)
                ty += t_h + 10
            if body:
                c.text(x + pad, ty, inner, y + ch - ty - 8, body, bs, t.muted, spacing=1.2)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.soft_cards(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = BODY_W - 140
        sz = fit(items, w, (bottom - top) / len(items) - 24, 23, 14, spacing=1.22)
        hs = [text_h(x, w, sz, spacing=1.22) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 24 * (len(hs) - 1)) / 2)
        for x, hh in zip(items, hs):
            c.rect(PAD_X + 20, y + sz * 0.35, 14, 14, t.accent, None, shape=MSO_SHAPE.OVAL)
            c.text(PAD_X + 54, y, w, hh + 8, x, sz, t.fg, spacing=1.22)
            y += hh + 24

    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        cw = BODY_W / n
        ls = fit([s["lbl"] for s in lst], cw - 50, 110, 19, 13)
        lh = max(text_h(s["lbl"], cw - 50, ls) for s in lst)
        d = min(cw - 50, 230, BODY_AREA - lh - 30)
        longest = max(len(s["val"]) for s in lst)
        size = min(58, int(d * 0.78 / (0.56 * max(1, longest))))
        top = BODY_Y + max(0, (BODY_AREA - d - 24 - lh) / 2)
        for i, s in enumerate(lst):
            cx = PAD_X + i * cw + cw / 2
            c.rect(cx - d / 2, top, d, d, t.accent_soft, None, shape=MSO_SHAPE.OVAL)
            pc = _pct(s["val"])
            if pc is not None:   # foiz: doira ichida ingichka to'lish chizig'i
                c.bar(cx - d * 0.3, top + d * 0.72, d * 0.6, 4, _mix(t.accent_soft, t.fg, 0.15))
                c.bar(cx - d * 0.3, top + d * 0.72, max(4, d * 0.6 * pc / 100), 4, t.accent)
            c.text(cx - d / 2, top, d, d, s["val"], size, t.fg, font=DISPLAY, align=PP_ALIGN.CENTER,
                   anchor=MSO_ANCHOR.MIDDLE)
            c.text(cx - cw / 2 + 25, top + d + 24, cw - 50, 120, s["lbl"], ls, t.muted, align=PP_ALIGN.CENTER,
                   spacing=1.15)
        return True

    def steps(self, c, p):
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        gap = 16
        w = (BODY_W - gap * (n - 1)) / n
        pad = 22
        inner = w - 2 * pad
        ts = fit([st["title"] for st in lst], inner, 3 * 20 * 1.1, 20, 14, em=0.52, spacing=1.05)
        th = max(text_h(st["title"], inner, ts, em=0.52, spacing=1.05) for st in lst)
        ds = fit([st["desc"] for st in lst], inner, BODY_AREA - 2 * pad - 52 - th - 10, min(17, ts - 2), 12)
        ch = min(BODY_AREA, 2 * pad + 52 + th + 10 + max(text_h(st["desc"], inner, ds) for st in lst))
        top = BODY_Y + (BODY_AREA - ch) / 2
        for i, st in enumerate(lst):
            x = PAD_X + i * (w + gap)
            fill = _mix(t.card, t.accent, min(0.24, 0.06 * i))
            self._soft(c, x, top, w, ch, fill)
            self._badge(c, x + pad, top + pad, 36, str(st["num"]), 15)
            c.text(x + pad, top + pad + 52, inner, th + 6, st["title"], ts, t.fg, font=DISPLAY, spacing=1.05)
            if st["desc"]:
                c.text(x + pad, top + pad + 52 + th + 10, inner, ch - 2 * pad - 52 - th, st["desc"], ds, t.fg,
                       spacing=1.15)
        return True

    def compare(self, c, p):
        t = c.t
        left, right = _sides(p)
        if not left or not right:
            return False
        gap = 24
        w = (BODY_W - gap) / 2
        pad = 34
        inner = w - 2 * pad
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], inner, (BODY_AREA - 2 * pad) / per - 50, 21, 13)
        hs = [sum((38 if cd["title"] else 0) + text_h(cd["body"], inner, bs) + 22 for cd in lst) for lst in (left, right)]
        ch = min(BODY_AREA, max(hs) + 2 * pad - 22)
        top = BODY_Y + (BODY_AREA - ch) / 2
        for k, (lst, tone) in enumerate(((left, t.accent), (right, t.accent2))):
            x = PAD_X + k * (w + gap)
            self._soft(c, x, top, w, ch, _mix(t.bg, tone, 0.14))
            y = top + pad
            for cd in lst:
                if cd["title"]:
                    c.text(x + pad, y, inner, 32, cd["title"], 22, tone, font=DISPLAY, bold=True)
                    y += 38
                if cd["body"]:
                    bh = text_h(cd["body"], inner, bs)
                    c.text(x + pad, y, inner, bh + 8, cd["body"], bs, t.fg, spacing=1.2)
                    y += bh
                y += 22
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _closing_points(p, last)[:4]
        size = fit(p["title"], 440, 260, 56, 32, em=0.52, spacing=1.0)
        c.text(PAD_X, PAD_TOP + 30, 440, 280, p["title"], size, t.fg, font=DISPLAY, spacing=1.0)
        if last:
            thanks, q = _thanks(c)
            self._soft(c, PAD_X, FOOT_Y - 110, 440, 80, t.accent, radius=40)
            c.text(PAD_X + 34, FOOT_Y - 102, 380, 36, thanks, 22, t.on_accent, font=DISPLAY, bold=True)
            c.text(PAD_X + 34, FOOT_Y - 66, 380, 26, q, 14, t.on_accent)
        if pts:
            x0 = PAD_X + 500
            w = BODY_W - 500 - 100
            sz = fit(pts, w, (FOOT_Y - PAD_TOP - 120) / len(pts) - 24, 21, 14, spacing=1.22)
            hs = [text_h(x, w, sz, spacing=1.22) for x in pts]
            ph = min(FOOT_Y - PAD_TOP - 40, sum(hs) + 24 * (len(hs) - 1) + 80)
            py = PAD_TOP + 10 + (FOOT_Y - PAD_TOP - 40 - ph) / 2
            self._soft(c, x0, py, BODY_W - 500, ph, t.card)
            y = py + 40
            for x, hh in zip(pts, hs):
                c.rect(x0 + 34, y + sz * 0.35, 14, 14, t.accent, None, shape=MSO_SHAPE.OVAL)
                c.text(x0 + 66, y, w, hh + 8, x, sz, t.fg, spacing=1.22)
                y += hh + 24
        self.footer(c, p, idx, total, deck_title)
        return True


# ================================================================== cinematic
class Cinematic(Kit):
    """Kinematik qorong'i: kino kadri (yuqori/pastki qora polosa), plakat-panellar (matn pastda),
    markazlashgan katta raqamlar, bosqichlar — kinolenta kadrlari."""
    name = "cinematic"

    def header(self, c, p, idx):
        t = c.t
        c.text(PAD_X, PAD_TOP + 2, 60, 22, f"{idx + 1:02d}", 15, t.accent, bold=True)
        c.bar(PAD_X + 44, PAD_TOP + 12, 40, 2, t.accent)
        if p["subtitle"]:
            c.text(PAD_X + 100, PAD_TOP + 2, BODY_W - 100, 22, cut(p["subtitle"], 100), 15, t.muted)
        size = _title_size(p["title"], BODY_W, 44, 30)
        lines = min(2, _est_lines(p["title"], BODY_W, size, EM_BOLD))
        th = lines * size * 1.05
        c.text(PAD_X, BODY_Y - 22 - th, BODY_W, th + 6, p["title"], size, t.fg, font=DISPLAY, bold=True,
               anchor=MSO_ANCHOR.BOTTOM, spacing=0.95)

    def footer(self, c, p, idx, total, deck_title):
        t = c.t
        band = _mix(t.bg, "000000", 0.6)
        c.bar(0, 0, W, 24, band)
        c.bar(0, H - 24, W, 24, band)
        c.text(PAD_X, FOOT_Y + 6, BODY_W - 160, 20, cut(deck_title, 120), 12, t.muted)
        c.text(W - PAD_X - 160, FOOT_Y + 6, 160, 20, f"{idx + 1:02d} / {total:02d}", 12, t.muted,
               align=PP_ALIGN.RIGHT)

    def posters(self, c, items: List[tuple], top: float, bottom: float) -> None:
        t = c.t
        n = len(items)
        cols, rows = _grid(n)
        gap = 16
        cw = (BODY_W - gap * (cols - 1)) / cols
        avail = (bottom - top - gap * (rows - 1)) / rows
        pad = 26
        inner = cw - 2 * pad
        ts = fit([ti for ti, _ in items], inner, 2 * 24 * 1.05, 24 if cols <= 2 else 21, 15, em=EM_BOLD, spacing=1.0)
        t_h = max(text_h(ti, inner, ts, em=EM_BOLD, spacing=1.0) for ti, _ in items)
        num_sz, num_h = (44, 76) if rows == 1 else (20, 44)
        bs = fit([b for _, b in items], inner, avail - num_h - t_h - 12 - pad, min(18, ts - 3), 11)
        bh = max(text_h(b, inner, bs) for _, b in items)
        ch = min(avail, num_h + t_h + 12 + bh + pad + (40 if rows == 1 else 0))
        oy = top + max(0, (bottom - top - (ch * rows + gap * (rows - 1))) / 2)
        faded = _mix(t.card, t.accent, 0.5)
        for i, (ti, body) in enumerate(items):
            x = PAD_X + (i % cols) * (cw + gap)
            y = oy + (i // cols) * (ch + gap)
            c.rect(x, y, cw, ch, t.card, None, rounded=False)
            c.bar(x, y, cw, 3, t.accent)
            c.text(x + pad, y + 16, inner, num_sz * 1.3, f"{i + 1:02d}", num_sz, faded if rows == 1 else t.accent,
                   font=DISPLAY, bold=True)
            # bir qator — plakat: matn pastga tortiladi; ikki qator — joy tor, matn raqamdan keyin oqadi
            yb = y + ch - pad - bh if rows == 1 else y + num_h + t_h + 12
            if body:
                c.text(x + pad, yb, inner, bh + 6, body, bs, t.muted, spacing=1.15)
            if ti:
                c.text(x + pad, yb - 12 - t_h, inner, t_h + 6, ti, ts, t.fg, font=DISPLAY, bold=True, spacing=1.0)

    def cards(self, c, p):
        if not p["cards"]:
            return False
        self.posters(c, [(cd["title"], cd["body"]) for cd in p["cards"][:6]], BODY_Y, BODY_BOTTOM)
        return True

    def lines(self, c, items, top, bottom):
        t = c.t
        w = BODY_W - 100
        sz = fit(items, w, (bottom - top) / len(items) - 26, 24, 14, spacing=1.2)
        hs = [text_h(x, w, sz, spacing=1.2) for x in items]
        y = top + max(0, (bottom - top - sum(hs) - 26 * (len(hs) - 1)) / 2)
        for x, hh in zip(items, hs):
            c.bar(PAD_X, y + 4, 3, hh - 4, t.accent)
            c.text(PAD_X + 28, y, w, hh + 8, x, sz, t.fg, spacing=1.2)
            y += hh + 26

    def stats(self, c, p):
        t = c.t
        lst = p["stats"][:4]
        if not lst:
            return False
        n = len(lst)
        cw = BODY_W / n
        longest = max(len(s["val"]) for s in lst)
        size = min(110 if n <= 2 else 88 if n == 3 else 70, int((cw - 30) / (0.58 * max(1, longest))))
        ls = fit([s["lbl"] for s in lst], cw - 60, 110, 20, 13)
        block = size * 1.15 + 20 + max(text_h(s["lbl"], cw - 60, ls) for s in lst)
        top = BODY_Y + max(0, (BODY_AREA - block) / 2)
        for i, s in enumerate(lst):
            x = PAD_X + i * cw
            c.text(x + 15, top, cw - 30, size * 1.2, s["val"], size, t.accent, font=DISPLAY, bold=True,
                   align=PP_ALIGN.CENTER, spacing=0.9)
            c.text(x + 30, top + size * 1.15 + 20, cw - 60, 120, s["lbl"], ls, t.fg, align=PP_ALIGN.CENTER,
                   spacing=1.15)
        c.bar(W / 2 - 60, top + block + 30, 120, 2, t.accent)
        return True

    def steps(self, c, p):
        """Kinolenta: qora tasma, ikki chetida perforatsiya teshiklari, kadrlar ichida bosqichlar."""
        t = c.t
        lst = p["steps"][:5]
        if len(lst) < 2:
            return False
        n = len(lst)
        rail = 34
        gap = 14
        fw = (BODY_W - 32 - gap * (n - 1)) / n
        pad = 18
        inner = fw - 2 * pad
        ts = fit([st["title"] for st in lst], inner, 3 * 19 * 1.05, 19, 14, em=EM_BOLD, spacing=1.0)
        th = max(text_h(st["title"], inner, ts, em=EM_BOLD, spacing=1.0) for st in lst)
        ds = fit([st["desc"] for st in lst], inner, BODY_AREA - 2 * rail - 2 * pad - 30 - th - 10, min(16, ts - 2), 11)
        fh = 2 * pad + 30 + th + 10 + max(text_h(st["desc"], inner, ds) for st in lst)
        ch = min(BODY_AREA, fh + 2 * rail)
        top = BODY_Y + (BODY_AREA - ch) / 2
        film = _mix(t.bg, "000000", 0.55)
        hole = _mix(t.bg, t.fg, 0.22)
        c.rect(PAD_X, top, BODY_W, ch, film, None, rounded=False)
        hx = PAD_X + 14
        while hx < PAD_X + BODY_W - 26:
            c.rect(hx, top + 11, 14, 12, hole, None, rounded=False)
            c.rect(hx, top + ch - 23, 14, 12, hole, None, rounded=False)
            hx += 32
        for i, st in enumerate(lst):
            x = PAD_X + 16 + i * (fw + gap)
            y = top + rail
            c.rect(x, y, fw, ch - 2 * rail, t.card, None, rounded=False)
            c.text(x + pad, y + pad, inner, 24, f"{st['num']:02d}" if isinstance(st["num"], int) else str(st["num"]),
                   16, t.accent, bold=True)
            c.text(x + pad, y + pad + 30, inner, th + 6, st["title"], ts, t.fg, font=DISPLAY, bold=True, spacing=1.0)
            if st["desc"]:
                c.text(x + pad, y + pad + 30 + th + 10, inner, ch - 2 * rail - 2 * pad - 30 - th, st["desc"], ds,
                       t.muted, spacing=1.15)
        return True

    def compare(self, c, p):
        t = c.t
        left, right = _sides(p)
        if not left or not right:
            return False
        w = BODY_W / 2
        pad = 40
        inner = w - 2 * pad
        per = max(len(left), len(right))
        bs = fit([cd["body"] for cd in left + right], inner, (BODY_AREA - 2 * pad) / per - 52, 20, 13)
        hs = [sum((42 if cd["title"] else 0) + text_h(cd["body"], inner, bs) + 22 for cd in lst) for lst in (left, right)]
        ch = min(BODY_AREA, max(hs) + 2 * pad - 22)
        top = BODY_Y + (BODY_AREA - ch) / 2
        c.rect(PAD_X, top, w, ch, t.card, None, rounded=False)
        c.bar(PAD_X + w - 1, top, 2, ch, t.accent)
        for k, (lst, tone) in enumerate(((left, t.accent), (right, t.accent2))):
            x = PAD_X + k * w + pad
            y = top + pad
            for cd in lst:
                if cd["title"]:
                    c.text(x, y, inner, 36, cd["title"], 26, tone, font=DISPLAY, bold=True)
                    y += 42
                if cd["body"]:
                    bh = text_h(cd["body"], inner, bs)
                    c.text(x, y, inner, bh + 8, cd["body"], bs, t.fg, spacing=1.2)
                    y += bh
                y += 22
        return True

    def bodies(self):
        return {"bento_cards": self.cards, "stat_grid": self.stats, "two_column": self.compare,
                "flowchart": self.steps}

    def quote(self, c, p, idx, total, deck_title):
        t = c.t
        q = p["quote"]
        tw = BODY_W - 200
        qs = fit(q["text"], tw, 300, 44, 24, em=EM_BOLD, spacing=1.1)
        qh = text_h(q["text"], tw, qs, em=EM_BOLD, spacing=1.1)
        who = q["author"] + (f", {q['role']}" if q["role"] else "")
        top = max(PAD_TOP + 40, (H - qh - 90) / 2)
        c.text(PAD_X + 100, top, tw, qh + 12, q["text"], qs, t.fg, font=DISPLAY, bold=True, spacing=1.1,
               align=PP_ALIGN.CENTER)
        if who.strip():
            c.bar(W / 2 - 30, top + qh + 30, 60, 2, t.accent)
            c.text(PAD_X + 100, top + qh + 44, tw, 28, who, 18, t.accent, align=PP_ALIGN.CENTER)
        self.footer(c, p, idx, total, deck_title)
        return True

    def closing(self, c, p, idx, total, deck_title):
        t = c.t
        last = idx == total - 1
        pts = _closing_points(p, last)[:4]
        size = fit(p["title"], BODY_W - 200, 130, 60, 34, em=EM_BOLD, spacing=0.95)
        th = text_h(p["title"], BODY_W - 200, size, em=EM_BOLD, spacing=0.95)
        c.text(PAD_X + 100, PAD_TOP + 20, BODY_W - 200, th + 10, p["title"], size, t.fg, font=DISPLAY, bold=True,
               align=PP_ALIGN.CENTER, spacing=0.95)
        c.bar(W / 2 - 30, PAD_TOP + 40 + th, 60, 2, t.accent)
        bottom = FOOT_Y - (110 if last else 30)
        if pts:
            self.lines(c, pts, PAD_TOP + 70 + th, bottom)
        if last:
            thanks, q = _thanks(c)
            c.text(PAD_X, FOOT_Y - 96, BODY_W, 44, thanks, 30, t.accent, font=DISPLAY, bold=True,
                   align=PP_ALIGN.CENTER)
            c.text(PAD_X, FOOT_Y - 50, BODY_W, 24, q, 15, t.muted, align=PP_ALIGN.CENTER)
        self.footer(c, p, idx, total, deck_title)
        return True


KITS: Dict[str, Kit] = {k.name: k for k in (Consulting(), Editorial(), Lab(), Swiss(), Journal(), Museum(), Organic(),
                                             Cinematic())}


def get(kit: str) -> Optional[Kit]:
    return KITS.get(kit or "")


def draw(c: Canvas, layout: str, p: dict, idx: int, total: int, deck_title: str) -> bool:
    """Kitli (Professional) dizaynda slaydni chizadi. Kit yo'q yoki muqova bo'lsa False."""
    kit = get(getattr(c.t, "kit", ""))
    return bool(kit) and kit.draw(c, layout, p, idx, total, deck_title)


__all__ = ["KITS", "KIT_OF", "draw", "get", "EM_BODY"]
