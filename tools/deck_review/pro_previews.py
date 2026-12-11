"""Pre-render the Professional carousel previews: cover + three inner slides per direction.

Usage: python3 tools/deck_review/pro_previews.py
Writes bot/assets/previews/pro-<direction>.jpg (shipped with the bot). The server has no
slide renderer, so these are rendered here with Keynote; rerun after changing bot/prokit.py.
All eight directions show the same sample deck, so the customer compares style, not content.
"""
from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot import artdirect, pptx_build  # noqa: E402
import render  # noqa: E402

T = lambda text, role="body": {"type": "text", "role": role, "text": text}  # noqa: E731
DECK = {"title": "Raqamli iqtisodiyot: O'zbekiston tajribasi", "slides": [
    {"layout": "title", "elements": [T("Raqamli iqtisodiyot: O'zbekiston tajribasi", "title"),
                                    T("Iqtisodiyot fakulteti, kurs ishi himoyasi", "subtitle"),
                                    T("Asosiy tushunchalar\nDavlat siyosati\nNatijalar", "agenda")]},
    {"layout": "bento_cards", "elements": [T("Raqamli iqtisodiyot to'rt ustunga tayanadi", "title"),
        {"type": "card", "card_title": "Infratuzilma", "card_body": "Keng polosali internet, ma'lumot markazlari va 5G tarmoqlari."},
        {"type": "card", "card_title": "Davlat xizmatlari", "card_body": "my.gov.uz orqali 600 dan ortiq interaktiv xizmat."},
        {"type": "card", "card_title": "Raqamli to'lovlar", "card_body": "Click, Payme va Uzum naqdsiz aylanmani oshirdi."},
        {"type": "card", "card_title": "IT eksport", "card_body": "IT Park rezidentlari xorijiy bozorlarga xizmat ko'rsatmoqda."}]},
    {"layout": "stat_grid", "elements": [T("IT sohasi besh yilda keskin o'sdi", "title"),
        {"type": "stat", "stat_val": "1 400+", "stat_lbl": "IT Park rezidentlari"},
        {"type": "stat", "stat_val": "76%", "stat_lbl": "internetdan foydalanuvchi aholi"},
        {"type": "stat", "stat_val": "600+", "stat_lbl": "interaktiv davlat xizmati"}]},
    {"layout": "flowchart", "elements": [T("Raqamlashtirish to'rt bosqichda bordi", "title"),
        {"type": "step", "step_num": 1, "step_title": "Strategiya", "step_desc": "«Raqamli O'zbekiston — 2030» qabul qilindi."},
        {"type": "step", "step_num": 2, "step_title": "Infratuzilma", "step_desc": "Optik tola qishloqlargacha yetdi."},
        {"type": "step", "step_num": 3, "step_title": "Xizmatlar", "step_desc": "Davlat xizmatlari onlayn shaklga o'tdi."},
        {"type": "step", "step_num": 4, "step_title": "Eksport", "step_desc": "IT xizmatlar eksporti yo'lga qo'yildi."}]},
]}

OUT = ROOT / "bot" / "assets" / "previews"


def strip(pngs: list[Path]) -> bytes:
    """Cover across the top, the three inner slides in a row under it."""
    W, gap = 1280, 14
    cover = Image.open(pngs[0]).convert("RGB").resize((W, 720), Image.LANCZOS)
    tw = (W - 2 * gap) // 3
    th = round(tw * 9 / 16)
    board = Image.new("RGB", (W, 720 + gap + th), (28, 29, 33))
    board.paste(cover, (0, 0))
    for i, p in enumerate(pngs[1:4]):
        board.paste(Image.open(p).convert("RGB").resize((tw, th), Image.LANCZOS), (i * (tw + gap), 720 + gap))
    buf = io.BytesIO()
    board.save(buf, "JPEG", quality=86, optimize=True)
    return buf.getvalue()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for d in artdirect.DIRECTIONS:
            f = Path(tmp) / f"pro-{d.id}.pptx"
            f.write_bytes(pptx_build.build(DECK, artdirect.sample_spec(d.id).bundle_id))
            pngs = render.render(f, Path(tmp) / "png")
            (OUT / f"pro-{d.id}.jpg").write_bytes(strip(pngs))
            print(d.id, len(pngs))


if __name__ == "__main__":
    main()
