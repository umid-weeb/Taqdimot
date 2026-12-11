"""Umumiy Pillow yordamchilari — shrift, rang, matn o'rash. Krosvord/Infografika bo'lishadi."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

# Repodagi shrift (OFL) — Docker python:slim image'da tizim shriftlari yo'q; busiz Pillow
# mitti bitmap shriftga tushib, krosvord/infografika o'qib bo'lmas holga kelardi.
_BUNDLED = Path(__file__).resolve().parent / "assets" / "fonts"

_FONT_BASES = (
    "/System/Library/Fonts/Supplemental/",
    "/Library/Fonts/",
    "/usr/share/fonts/truetype/dejavu/",
    "/usr/share/fonts/truetype/liberation/",
)


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False):
    from PIL import ImageFont
    names = ("Arial Bold.ttf",) if bold else ("Arial.ttf",)
    dejavu = ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf") if bold else ("DejaVuSans.ttf", "LiberationSans-Regular.ttf")
    for base in _FONT_BASES:
        for name in names + dejavu:
            try:
                return ImageFont.truetype(base + name, size)
            except OSError:
                continue
    try:
        return ImageFont.truetype(str(_BUNDLED / ("FiraSans-SemiBold.ttf" if bold else "FiraSans-Regular.ttf")), size)
    except OSError:
        return ImageFont.load_default()


def hex_rgb(c: str) -> tuple[int, int, int]:
    c = (c or "#000000").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return 0, 0, 0


def is_light(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


def wrap(draw, text: str, fnt, max_w: int) -> list[str]:
    """Matnni max_w px kenglikka o'raydi (so'z bo'yicha)."""
    words = (text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=fnt) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines
