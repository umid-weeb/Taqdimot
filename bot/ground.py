"""Rangli fon — hech bir taqdimot oq fonda chiqmaydi (mijoz talabi, 2026-12-13).

26 ta dizaynning ko'pchiligi oq yoki deyarli oq fon bilan chizilgan edi va mijoz «faqat oq fonda
qilyapti» deb shikoyat qildi. Bu modul och fonni dizaynning o'z aksent rangidan olingan aniq
sezilarli tus bilan almashtiradi: kartochkalar fondan ochroq (oq-ish) qoladi, matn va ikkilamchi
matn kontrasti WCAG bo'yicha qayta tekshiriladi. Qorong'i fonlar o'zgarmaydi.

Yagona joy: `bundles.palette()` shu orqali o'tadi — muqova (designs), ichki slaydlar (pptx_v2),
3D (threed/canvas3d), karusel preview'lari bir xil rangda qoladi. Professional art-direktor
palitrasi ham `artdirect.validate_palette` da shu funksiyani ishlatadi.
"""
from __future__ import annotations

import colorsys
from typing import Dict, Tuple

RGB = Tuple[int, int, int]

# Fon "oq" hisoblanadigan chegara (nisbiy yorqinlik). F2ECE3 (qum) ~0.84 — u ham tuslanadi.
WHITE_LUM = 0.78
GROUND_L = 0.87          # tusli fonning HLS yorug'ligi: aniq rangli, lekin matn uchun yorug'
GROUND_S_MAX = 0.62
GROUND_LUM_MAX = 0.70    # tusli fon yorqinligining yuqori chegarasi (hamma tusda bir xil «rangli» sezilsin)
CARD_LIFT = 0.72         # kartochka = fon → oq tomon shu ulushda (fondan ajralib tursin)


def _rgb(h: str) -> RGB:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(c: RGB) -> str:
    return "%02X%02X%02X" % tuple(max(0, min(255, round(v))) for v in c)


def _lin(v: float) -> float:
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def lum(h: str) -> float:
    r, g, b = _rgb(h)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def is_whiteish(h: str) -> bool:
    return lum(h) >= WHITE_LUM


def _mix(a: str, b: str, t: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * t for x, y in zip(ra, rb)))


def tint(accent: str) -> str:
    """Aksent tusidagi sezilarli rangli, yorug' fon. Kulrang aksentda ham ozgina rang qoladi."""
    r, g, b = (v / 255 for v in _rgb(accent))
    h, _l, s = colorsys.rgb_to_hls(r, g, b)
    s = min(GROUND_S_MAX, max(0.38, s * 0.75))
    light = GROUND_L
    while True:   # yashil/moviy tuslar bir xil HLS yorug'ligida oqroq ko'rinadi — yorqinlik bo'yicha tenglashtiramiz
        out = _hex(tuple(v * 255 for v in colorsys.hls_to_rgb(h, light, s)))
        if lum(out) <= GROUND_LUM_MAX or light <= 0.70:
            return out
        light -= 0.01


def ensure(fg: str, bg: str, ratio: float) -> str:
    """fg ni bg ga nisbatan kerakli kontrastgacha to'qlashtiradi (yorug' fonda)."""
    out = fg
    for _ in range(24):
        if contrast(out, bg) >= ratio:
            return out
        out = _mix(out, "000000", 0.12)
    return out


def colorize(pal: Dict[str, str], *, fg_key: str = "fg", card_key: str = "card_bg") -> Dict[str, str]:
    """Och fonli palitrani rangli fonga o'tkazadi. Qorong'i palitra o'zgarishsiz qaytadi."""
    bg = pal.get("bg", "FFFFFF").lstrip("#").upper()
    if not is_whiteish(bg):
        return dict(pal)
    out = dict(pal)
    accent = pal.get("accent", "2F6FED").lstrip("#")
    ground = tint(accent)
    out["bg"] = ground
    out[card_key] = _mix(ground, "FFFFFF", CARD_LIFT)
    fg = pal.get(fg_key, "111827").lstrip("#")
    out[fg_key] = ensure(ensure(fg, ground, 9.0), out[card_key], 9.0)
    if pal.get("muted"):
        out["muted"] = ensure(ensure(pal["muted"].lstrip("#"), ground, 4.8), out[card_key], 4.8)
    out["accent"] = ensure(accent, ground, 3.0)
    if pal.get("accent2"):
        out["accent2"] = ensure(pal["accent2"].lstrip("#"), ground, 3.0)
    return out
