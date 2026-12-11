"""Krosvord: bo'sh to'rda har javobning bosh harfi ko'rsatiladi, qolgan kataklar bo'sh."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot import krosvord  # noqa: E402

WORDS = [(krosvord._norm_word(w), f"{w} haqida savol") for w in
         ("kitob", "maktab", "talaba", "dars", "bilim", "ustoz", "daftar")]


def _ink_cells(png: bytes, pz) -> dict:
    """Har katakda «yozuv» (oq bo'lmagan) piksel bormi — raqam burchagidan tashqarida."""
    import io

    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    cell, pad, title_h = 54, 40, 90
    out = {}
    for p in pz.placed:
        dr, dc = (0, 1) if p.horizontal else (1, 0)
        for i in range(len(p.word)):
            r, c = p.r + dr * i, p.c + dc * i
            x0, y0 = pad + c * cell, pad + title_h + r * cell
            box = img.crop((x0 + 14, y0 + 20, x0 + cell - 8, y0 + cell - 6))   # markaz: harf joyi
            out[(r, c)] = any(px != (255, 255, 255) for px in box.getdata())
    return out


def test_puzzle_shows_only_first_letters():
    pz = krosvord._build(WORDS)
    assert len(pz.placed) >= 4
    starts = {(p.r, p.c) for p in pz.placed}
    ink = _ink_cells(krosvord._render(pz, "Ta'lim", answers=False), pz)
    assert all(ink[s] for s in starts), "har javobning bosh harfi ko'rinishi kerak"
    assert not any(v for k, v in ink.items() if k not in starts), "boshqa kataklar bo'sh qolishi kerak"


def test_answers_fill_every_cell():
    pz = krosvord._build(WORDS)
    ink = _ink_cells(krosvord._render(pz, "Ta'lim", answers=True), pz)
    assert all(ink.values())
