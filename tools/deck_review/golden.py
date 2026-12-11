"""Golden set: build every fixture deck in Oddiy and Professional looks, render them with Keynote.

Usage: python3 tools/deck_review/golden.py OUT_DIR [--only NAME] [--no-render]
Fixtures: tests/decks/*.json (real AI output, see make_fixtures.py) plus two synthetic
decks at the parser's minimum and maximum content sizes. Oddiy uses the topic's static
design; Professional uses artdirect sample palettes, one direction per deck (rotating),
and the stress decks in every direction.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot import artdirect, bundles, pptx_build, slides  # noqa: E402
import render  # noqa: E402


def T(text, role="body"):
    return {"type": "text", "role": role, "text": text}


def _cards(n, body, long_title=False):
    title = "Raqamli infratuzilma va malakali kadrlar tayyorlash tizimi xx"  # 60 belgi (parse() chegarasi)
    return [{"type": "card", "card_title": title if long_title else f"Yo'nalish {i + 1}: " +
             "infratuzilma va kadrlar"[: 8 + i * 4], "card_body": body} for i in range(n)]


LONG = ("Raqamli to'lov tizimlari naqd pul aylanmasini qisqartirdi, kichik biznes uchun hisob-kitobni "
        "soddalashtirdi va soliq bazasini shaffof qildi; ammo qishloq hududlarida internet sifati va "
        "aholining raqamli savodxonligi hali ham asosiy cheklov bo'lib qolmoqda, bu esa tengsizlikni oshiradi.")


def stress(kind: str) -> dict:
    big = kind == "max"
    body = LONG if big else "Qisqa izoh."
    title = ("Raqamli iqtisodiyot mamlakat yalpi ichki mahsulotining o'sishiga qanday ta'sir qilmoqda va "
             "bu jarayonda davlat qanday rol o'ynaydi" if big else "Kirish")
    n = 6 if big else 2
    return {"title": "Stress " + kind, "slides": [
        {"layout": "title", "elements": [T(title, "title"), T("Kurs ishi himoyasi", "subtitle"),
                                         T("Birinchi bo'lim\nIkkinchi bo'lim\nUchinchi bo'lim", "agenda")]},
        {"layout": "bento_cards", "elements": [T(title, "title"), *_cards(n, body)]},
        {"layout": "stat_grid", "elements": [T(title, "title")] + [
            {"type": "stat", "stat_val": v, "stat_lbl": ("internetdan foydalanuvchi aholi ulushi, 2024-yil holatiga ko'ra"
                                                          if big else "ulush")}
            for v in (["1 400 000+", "76,5%", "600+", "12 mlrd $"] if big else ["5"])]},
        *([{"layout": "bento_cards", "elements": [T("Uch karta, uzun sarlavhalar", "title"), *_cards(3, LONG[:160], True)]}]
          if big else []),
        {"layout": "flowchart", "elements": [T(title, "title")] + [
            {"type": "step", "step_num": i + 1,
             "step_title": "Strategiya, me'yoriy baza va moliyalashtirish xx" if big else "Qadam",  # 50 belgi
             "step_desc": LONG[:260] if big else ""} for i in range(5 if big else 2)]},
        {"layout": "two_column", "elements": [T(title, "title")] + [
            {"type": "card", "column": col, "card_title": "Imkoniyatlar" if col == "left" else "Xavflar",
             "card_body": body} for col in (["left"] * 3 + ["right"] * 3 if big else ["left", "right"])]},
        {"layout": "timeline", "elements": [T(title, "title")] + [
            {"type": "event", "date": str(2015 + i), "title": "Elektron hukumat portali" if big else "Bosqich",
             "desc": LONG[:200] if big else ""} for i in range(6 if big else 2)]},
        {"layout": "comparison_table", "elements": [T(title, "title"), {"type": "table",
            "columns": ["Mezon", "An'anaviy iqtisodiyot", "Raqamli iqtisodiyot", "Izoh"][: 4 if big else 2],
            "rows": [[("Juda uzun katak matni, ikki qatorga o'tadigan" if big else "A")] * (4 if big else 2)
                     for _ in range(6 if big else 1)]}]},
        {"layout": "quote", "elements": [T("Iqtibos", "title"), {"type": "quote", "text": (LONG[:240] if big else "Bilim — kuch."),
                                                               "author": "Abu Rayhon Beruniy", "author_role": "olim"}]},
        {"layout": "closing", "elements": [T("Xulosa", "title"), T("\n".join([LONG[:200]] * 4) if big else "Rahmat")]},
    ]}


def decks() -> dict[str, dict]:
    out = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "tests" / "decks").glob("*.json"))}
    for deck in out.values():
        slides.fix_positions(deck)   # generate() buni yig'ishdan oldin qiladi
    out["stress-min"] = stress("min")
    out["stress-max"] = stress("max")
    return out


def main() -> None:
    args = sys.argv[1:]
    out = Path(args[0])
    only = args[args.index("--only") + 1] if "--only" in args else ""
    dirs = [d.id for d in artdirect.DIRECTIONS]
    built: list[Path] = []
    out.mkdir(parents=True, exist_ok=True)
    for i, (name, deck) in enumerate(decks().items()):
        if only and only not in name:
            continue
        looks = []
        if not name.startswith("pro-"):
            looks.append(("oddiy", bundles.match(deck.get("title") or name, 1)[0]))
        pro_dirs = dirs if name.startswith("stress") else [dirs[i % len(dirs)], "consulting"]
        for d in dict.fromkeys(pro_dirs):
            looks.append((f"pro_{d}", artdirect.sample_spec(d).bundle_id))
        for look, bid in looks:
            f = out / f"{name}__{look}.pptx"
            f.write_bytes(pptx_build.build(deck, bid, topic=deck.get("title", "")))
            built.append(f)
    print(len(built), "deck")
    if "--no-render" not in args:
        for f in built:
            if (out / f"{f.stem}-sheet.jpg").exists() and "--force" not in args:
                continue
            render.sheet(render.render(f, out / "png"), out / f"{f.stem}-sheet.jpg")


if __name__ == "__main__":
    main()
