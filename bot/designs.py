"""Taqdimot dizaynlari karuseli — 26 mavzuga mos bundle ustida.

Har bir dizayn `bundles` registridan keladi (palitra + shrift + bezak genlari).
Karusel uchun namuna rasm shu bundle palitrasidan Pillow bilan chiziladi va
`data/previews/` da keshlanadi. pptx_build.build(deck, key) shu bundle ni ishlatadi.
"""
from __future__ import annotations

import logging
from pathlib import Path

from . import bundles, config

log = logging.getLogger("buyurtma.designs")

PREVIEW_DIR = config.DATA_DIR / "previews"
PREVIEW_DIR.mkdir(exist_ok=True)

DEFAULT_KEY = "minimal"


def _order() -> list[str]:
    """Standart birinchi, qolganlari registr tartibida."""
    ids = bundles.ids()
    front = [DEFAULT_KEY] if DEFAULT_KEY in ids else []
    return front + [i for i in ids if i not in front]


def keys() -> list[str]:
    return _order()


def count() -> int:
    return len(bundles.ids())


def meta(key: str) -> dict:
    """Karusel ko'rsatadigan ma'lumot: nom + izoh + mavzu urg'usi."""
    b = bundles.get(key) or bundles.get(DEFAULT_KEY) or {}
    return {"key": b.get("id", DEFAULT_KEY), "name": b.get("name", "Dizayn"), "tag": (b.get("blurb") or "")[:80]}


def get(key: str | None) -> dict:
    return bundles.get(key) if bundles.is_known(key) else (bundles.get(DEFAULT_KEY) or {})


# --------------------------------------------------------------- preview render
def _hex(c: str) -> tuple[int, int, int]:
    c = (c or "").lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _font(size: int, bold: bool = True):
    from PIL import ImageFont
    names = (("Arial Bold.ttf", "Arial.ttf") if bold else ("Arial.ttf",))
    bases = ("/System/Library/Fonts/Supplemental/", "/Library/Fonts/",
             "/usr/share/fonts/truetype/dejavu/")
    dejavu = ("DejaVuSans-Bold.ttf",) if bold else ("DejaVuSans.ttf",)
    for base in bases:
        for name in names + dejavu:
            try:
                return ImageFont.truetype(base + name, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _is_light(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


def _render_preview(key: str, path: Path) -> None:
    """16:9 namuna slayd: muqova uslubidagi sarlavha + "Reja" + foto o'rni."""
    from PIL import Image, ImageDraw
    pal = bundles.palette(key) or {}
    W, H = 800, 450
    bg = _hex(pal.get("bg", "FFFFFF"))
    fg = _hex(pal.get("fg", "111827"))
    accent = _hex(pal.get("accent", "2F6FED"))
    card = _hex(pal.get("card_bg", "F2F4F7"))
    muted = _hex(pal.get("muted", "5B6472"))
    img = Image.new("RGB", (W, H), bg)
    dr = ImageDraw.Draw(img)
    b = bundles.get(key) or {}
    name = b.get("name", "Dizayn")

    # sarlavha + urg'u chizig'i (muqova)
    dr.text((48, 40), name, fill=fg, font=_font(42))
    dr.text((50, 96), (b.get("blurb") or "Taqdimot dizayni")[:46], fill=muted, font=_font(20, bold=False))
    dr.rounded_rectangle((48, 140, 160, 147), radius=3, fill=accent)

    # "Reja" — 3 raqamli qator
    dr.text((48, 182), "Reja", fill=fg, font=_font(26))
    for i in range(3):
        y = 226 + i * 46
        dr.ellipse((48, y, 48 + 26, y + 26), fill=accent)
        num = _hex("0B0B0F") if _is_light(accent) else _hex("FFFFFF")
        dr.text((55, y + 3, ), f"{i + 1}", fill=num, font=_font(15))
        dr.rounded_rectangle((90, y + 6, 90 + 300 - i * 40, y + 14), radius=4, fill=muted)

    # foto o'rni (o'ng tomonda karta)
    dr.rounded_rectangle((470, 210, 752, 404), radius=16, fill=card,
                         outline=accent, width=2)
    dr.line((470 + 40, 210 + 60, 752 - 40, 404 - 60), fill=muted, width=3)
    dr.line((470 + 40, 404 - 60, 752 - 40, 210 + 60), fill=muted, width=3)
    img.save(path, "PNG")


def preview_path(key: str) -> Path:
    bid = key if bundles.is_known(key) else DEFAULT_KEY
    path = PREVIEW_DIR / f"{bid}.png"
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
