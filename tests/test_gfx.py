"""Tizim shriftlari yo'q server (Docker python:slim) — repodagi shriftga tushadi."""
from PIL import ImageFont

from bot import gfx


def test_font_falls_back_to_bundled(monkeypatch):
    real = ImageFont.truetype

    def only_bundled(path, *a, **kw):
        # Pillow tizim papkalarini fayl nomi bo'yicha o'zi ham qidiradi — Linux slim'da ular bo'sh
        if str(gfx._BUNDLED) not in str(path):
            raise OSError("no system fonts")
        return real(path, *a, **kw)

    monkeypatch.setattr(ImageFont, "truetype", only_bundled)
    gfx.font.cache_clear()
    try:
        for bold in (False, True):
            f = gfx.font(30, bold=bold)
            assert "Fira" in f.getname()[0]
            assert f.getbbox("ʻ")[2] > 0       # o'zbekcha tutuq belgisi bor
    finally:
        gfx.font.cache_clear()
