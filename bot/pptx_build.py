"""deck JSON -> chiroyli dizaynli .pptx baytlari.

OsonSlayd `pptx_v2.build` (teksturalar, ramkalar, fonga qo'yilgan fotolar, native
grafik/jadval) + `bundles` (26 mavzuga mos dizayn) ustiga yupqa adapter.
Brauzer/Chromium, render xizmati yoki tashqi shrift kerak emas.
"""
from __future__ import annotations

import logging

from . import bundles, pptx_v2

log = logging.getLogger("buyurtma.pptx")

DEFAULT_BUNDLE = "minimal"


def build(deck: dict, bundle_id: str | None = None, language: str = "uz", threed: bool = False,
          topic: str = "") -> bytes:
    """deck + dizayn (bundle) -> .pptx baytlari.

    bundle_id yo'q yoki noma'lum bo'lsa standart dizayn ishlatiladi. Mavzuga
    avtomatik moslashtirish uchun chaqiruvchi avval bundles.resolve() dan
    bundle_id oladi. threed=True bo'lsa muqova va og'ir kontent slaydlari
    to'liq 3D sahna (bot/threed.py) bo'lib pishiriladi — faqat 3D tarifida.

    3D tarifi asosan Prezi uslubidagi tuval (bot/canvas3d.py: Morph kamera uchishi +
    haqiqiy .glb model) bo'ladi; u xato bersa — mijoz baribir fayl oladi (eski 3D yo'l).
    """
    bid = bundle_id if bundles.is_known(bundle_id) else DEFAULT_BUNDLE
    if threed:
        try:
            from . import canvas3d
            return canvas3d.build_pptx(deck, bid, topic=topic)
        except Exception:  # noqa: BLE001
            log.exception("canvas3d yig'ilmadi — eski 3D yo'lga o'tildi (%s)", bid)
    b = bundles.get(bid) or {}
    palette = bundles.palette(bid) or {"bg": "FFFFFF", "fg": "111827", "accent": "2F6FED",
                                       "card_bg": "F2F4F7", "muted": "5B6472"}
    return pptx_v2.build(deck, palette, language=language,
                         display_font=bundles.pptx_display_font(bid), design=b.get("design"),
                         bundle_id=bid, threed=threed)
