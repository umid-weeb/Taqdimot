"""Muqovaga muallif ismi («Tayyorladi: …») — barcha dizaynlar uchun bir xil, o'qiladigan plashka.

Muqovalar 26 statik dizayn, 8 Professional uslub va 3D sahnadan chiqadi; har birining matn joylashuvi
boshqa. Shuning uchun ism tayyor muqova PNG'sining pastki o'ng burchagiga (rasm/bezak zonasi —
sarlavha va kicker u yerda yo'q) o'z foni bilan chiziladi: fon qanday bo'lishidan qat'i nazar o'qiladi.
"""
from __future__ import annotations

import io

from . import gfx

LABEL = {"uz": "Tayyorladi", "ru": "Подготовил(а)", "en": "Prepared by"}


def clean(name: str) -> str:
    """Ism-familiyani tozalaydi: ortiqcha bo'shliq, HTML/boshqaruv belgilari yo'q, 60 belgigacha."""
    s = " ".join(str(name or "").replace("<", "").replace(">", "").split())
    s = "".join(ch for ch in s if ch.isprintable())
    return s[:60]


def valid(name: str) -> bool:
    s = clean(name)
    letters = sum(ch.isalpha() for ch in s)
    return 3 <= len(s) <= 60 and letters >= 3 and not s.startswith("/")


def stamp(png: bytes, name: str, *, bg: str = "FFFFFF", fg: str = "111827", accent: str = "2F6FED",
          lang: str = "uz") -> bytes:
    from PIL import Image, ImageDraw
    name = clean(name)
    if not name:
        return png
    im = Image.open(io.BytesIO(png)).convert("RGB")
    W, H = im.size
    k = W / 1920
    dr = ImageDraw.Draw(im)
    small = gfx.font(int(22 * k))
    big = gfx.font(int(34 * k), bold=True)
    label = LABEL.get(lang, LABEL["uz"]).upper()
    lw = dr.textlength(label, font=small)
    nw = dr.textlength(name, font=big)
    pad = int(28 * k)
    w = int(max(lw, nw) + pad * 2 + 8 * k)
    h = int(118 * k)
    x1, y1 = W - int(64 * k), H - int(64 * k)
    x0, y0 = x1 - w, y1 - h
    dr.rectangle([x0, y0, x1, y1], fill=gfx.hex_rgb("#" + bg.lstrip("#")))
    dr.rectangle([x0, y0, x0 + int(8 * k), y1], fill=gfx.hex_rgb("#" + accent.lstrip("#")))
    ink = gfx.hex_rgb("#" + fg.lstrip("#"))
    dr.text((x0 + pad + 8 * k, y0 + int(20 * k)), label, font=small, fill=ink)
    dr.text((x0 + pad + 8 * k, y0 + int(54 * k)), name, font=big, fill=ink)
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()
