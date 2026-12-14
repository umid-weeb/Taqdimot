"""Pre-render the Oddiy design picker previews: cover + three inner slides for each of the 26 designs.

Usage: python3 tools/deck_review/oddiy_previews.py [design_key ...]
Writes bot/assets/previews/oddiy-<key>.jpg (shipped with the bot; bot/designs.strip_bytes reads them).
The server has no slide renderer, so these are rendered here with Keynote; rerun after changing
bot/pptx_v2.py or bot/design_bundles.json. Every design shows the same sample deck (same text and the
same photo), so the customer compares the design, not the content.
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

from bot import designs, images, pptx_build  # noqa: E402
import render  # noqa: E402
from pro_previews import DECK as PRO_DECK, T  # noqa: E402

OUT = ROOT / "bot" / "assets" / "previews"
W = 1100


def sample_deck() -> dict:
    """Pro namunasi + rasmli slayd (rasm haqiqiy qidiruvdan, litsenziyasi bilan)."""
    hits = images.search_photos("Tashkent city skyline", limit=4, lang="en", prefer_photo=True)
    if len(hits) < 3:
        raise SystemExit("rasm topilmadi — internetni tekshiring")

    def pic(img: dict, role: str = "inline") -> dict:
        return {"type": "image", "role": role, "url": img["url"], "caption": img.get("caption", ""),
                "attribution": img.get("attribution", ""), "license": img.get("license", "")}
    for h in hits[:3]:
        print("rasm:", h.get("caption"), "|", h.get("attribution"), "|", h.get("license"))
    s0, s1, s2 = (dict(PRO_DECK["slides"][i]) for i in range(3))
    cover = {**s0, "elements": s0["elements"] + [pic(hits[0], "hero")]}
    cards = {**s1, "elements": s1["elements"] + [pic(hits[1])]}
    stats = {**s2, "elements": s2["elements"] + [pic(hits[2])]}
    showcase = {"layout": "image_showcase", "elements": [
        T("Toshkent — raqamli xizmatlar markazi", "title"),
        {"type": "card", "card_title": "IT Park", "card_body": "Rezidentlar soni besh yilda o'n barobar oshdi."},
        {"type": "card", "card_title": "Onlayn xizmatlar", "card_body": "Davlat xizmatlarining aksariyati internetda."},
        pic(hits[0])]}
    return {"title": PRO_DECK["title"], "slides": [cover, cards, stats, showcase]}


def strip(pngs: list[Path]) -> bytes:
    gap = 12
    ch = round(W * 9 / 16)
    cover = Image.open(pngs[0]).convert("RGB").resize((W, ch), Image.LANCZOS)
    tw = (W - 2 * gap) // 3
    th = round(tw * 9 / 16)
    board = Image.new("RGB", (W, ch + gap + th), (28, 29, 33))
    board.paste(cover, (0, 0))
    for i, p in enumerate(pngs[1:4]):
        board.paste(Image.open(p).convert("RGB").resize((tw, th), Image.LANCZOS), (i * (tw + gap), ch + gap))
    buf = io.BytesIO()
    board.save(buf, "JPEG", quality=82, optimize=True)
    return buf.getvalue()


def main(keys: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    deck = sample_deck()
    with tempfile.TemporaryDirectory() as tmp:
        for key in keys or designs.keys():
            f = Path(tmp) / f"oddiy-{key}.pptx"
            f.write_bytes(pptx_build.build(deck, key))
            pngs = render.render(f, Path(tmp) / "png")
            (OUT / f"oddiy-{key}.jpg").write_bytes(strip(pngs))
            print(key, len(pngs), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
