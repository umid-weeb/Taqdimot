"""Generate real decks with the bot's own pipeline and save them as JSON fixtures.

Usage: python3 tools/deck_review/make_fixtures.py  (writes tests/decks/*.json)
Costs a few AI calls per deck; run when the prompts change, not on every iteration.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bot import ai, db as dbm, slides  # noqa: E402

TOPICS = [
    ("oddiy", "Raqamli iqtisodiyot", 10),
    ("oddiy", "Amir Temur davlati", 10),
    ("oddiy", "Sun'iy intellekt tibbiyotda", 8),
    ("pro", "Raqamli iqtisodiyot: O'zbekiston tajribasi", 12),
    ("pro", "Orol dengizi fojiasi va tiklanish yo'llari", 12),
    ("pro", "Kichik biznesni moliyalashtirish", 12),
]


async def one(tier: str, topic: str, n: int) -> None:
    out = ROOT / "tests" / "decks" / f"{tier}-{re.sub(r'[^a-z0-9]+', '_', slides._s(topic, 40).lower()).strip('_')}.json"
    if out.exists():
        print("bor:", out.name)
        return
    deck = await slides.generate(topic, slide_count=n, tier="pro" if tier == "pro" else "")
    out.write_text(json.dumps(deck, ensure_ascii=False, indent=1), encoding="utf-8")
    print("yozildi:", out.name, len(deck.get("slides", [])))


async def main() -> None:
    await dbm.init_db()
    async with dbm.Session() as db:
        await ai.refresh_from_db(db)
    for tier, topic, n in TOPICS:
        try:
            await one(tier, topic, n)
        except Exception as exc:  # noqa: BLE001
            print("xato:", topic, type(exc).__name__, exc)


if __name__ == "__main__":
    asyncio.run(main())
