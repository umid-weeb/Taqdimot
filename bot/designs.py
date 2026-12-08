"""Taqdimot dizaynlari (palitralar) + karusel uchun namuna rasmlar (Pillow).

Har bir dizayn — rang palitrasi. pptx_build.build(deck, design) shu palitrani ishlatadi.
Namuna rasmlar birinchi so'ralganda yaratiladi va `data/previews/` da keshlanadi.
"""
from __future__ import annotations

import logging
from pathlib import Path

from . import config

log = logging.getLogger("buyurtma.designs")

PREVIEW_DIR = config.DATA_DIR / "previews"
PREVIEW_DIR.mkdir(exist_ok=True)

# Har palitra hex ranglar. bg=sahifa foni, ink=asosiy matn, muted=ikkilamchi,
# accent=urg'u, card=karta foni, line=chegara, cbg/cfg=xulosa slayd foni/matni.
DESIGNS: list[dict] = [
    {"key": "minimal", "name": "Minimal", "tag": "Oq, toza, ko'k urg'u",
     "bg": "#FFFFFF", "ink": "#111827", "muted": "#5B6472", "accent": "#2F6FED",
     "card": "#F2F4F7", "line": "#DDE1E8", "cbg": "#111827", "cfg": "#FFFFFF"},
    {"key": "midnight", "name": "Tungi", "tag": "Qorong'i, zamonaviy, moviy nur",
     "bg": "#0E1320", "ink": "#E8ECF3", "muted": "#94A0B4", "accent": "#38BDF8",
     "card": "#1A2234", "line": "#2A3550", "cbg": "#060912", "cfg": "#FFFFFF"},
    {"key": "corporate", "name": "Korporativ", "tag": "Rasmiy, ishonchli, navy",
     "bg": "#FFFFFF", "ink": "#0F1E3D", "muted": "#5A6B86", "accent": "#1E3A8A",
     "card": "#EEF2F8", "line": "#D5DEEC", "cbg": "#0F1E3D", "cfg": "#FFFFFF"},
    {"key": "sunset", "name": "Issiq", "tag": "Issiq, jonli, to'q sariq",
     "bg": "#FFFFFF", "ink": "#1F1300", "muted": "#7A6553", "accent": "#EA580C",
     "card": "#FFF4EC", "line": "#F3DEC9", "cbg": "#1F1300", "cfg": "#FFFFFF"},
    {"key": "forest", "name": "Akademik", "tag": "Tiniq, yashil, akademik",
     "bg": "#FFFFFF", "ink": "#0C1F14", "muted": "#51725E", "accent": "#15803D",
     "card": "#EFF6F1", "line": "#D2E6D9", "cbg": "#0C1F14", "cfg": "#FFFFFF"},
    {"key": "royal", "name": "Elegant", "tag": "Nafis, binafsha, zamonaviy",
     "bg": "#FFFFFF", "ink": "#1A1026", "muted": "#6A5C7A", "accent": "#7C3AED",
     "card": "#F5F0FC", "line": "#E4D8F4", "cbg": "#1A1026", "cfg": "#FFFFFF"},
]

_BY_KEY = {d["key"]: d for d in DESIGNS}
DEFAULT_KEY = "minimal"


def get(key: str | None) -> dict:
    return _BY_KEY.get(key or "", _BY_KEY[DEFAULT_KEY])


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _font(size: int):
    from PIL import ImageFont
    for path in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _render_preview(d: dict, path: Path) -> None:
    """16:9 namuna slayd: sarlavha, urg'u chizig'i, 3 karta, stat raqam."""
    from PIL import Image, ImageDraw
    W, H = 800, 450
    img = Image.new("RGB", (W, H), _hex(d["bg"]))
    dr = ImageDraw.Draw(img)
    ink, muted, accent, card, line = (_hex(d[k]) for k in ("ink", "muted", "accent", "card", "line"))
    # sarlavha
    dr.text((48, 44), d["name"], fill=ink, font=_font(44))
    dr.text((50, 104), "Taqdimot dizayni namunasi", fill=muted, font=_font(22))
    # urg'u chizig'i
    dr.rounded_rectangle((48, 150, 150, 158), radius=4, fill=accent)
    # 3 karta
    cw, gap, top, ch = 220, 24, 200, 150
    for i in range(3):
        x = 48 + i * (cw + gap)
        dr.rounded_rectangle((x, top, x + cw, top + ch), radius=16, fill=card, outline=line, width=2)
        dr.rounded_rectangle((x + 20, top + 24, x + 20 + 40, top + 24 + 8), radius=4, fill=accent)
        dr.rounded_rectangle((x + 20, top + 50, x + cw - 24, top + 58), radius=4, fill=line)
        dr.rounded_rectangle((x + 20, top + 72, x + cw - 60, top + 80), radius=4, fill=line)
    # stat raqam
    dr.text((48, 372), "98%", fill=accent, font=_font(48))
    dr.text((165, 392), "ko'rsatkich", fill=muted, font=_font(22))
    img.save(path, "PNG")


def preview_path(key: str) -> Path:
    """Dizayn namuna rasmining yo'li (kerak bo'lsa yaratadi)."""
    d = get(key)
    path = PREVIEW_DIR / f"{d['key']}.png"
    if not path.exists():
        try:
            _render_preview(d, path)
        except Exception:  # noqa: BLE001
            log.exception("namuna rasm yaratilmadi: %s", d["key"])
    return path


def preview_bytes(key: str) -> bytes | None:
    path = preview_path(key)
    try:
        return path.read_bytes()
    except OSError:
        return None
