"""Mijoz shikoyati (2026-12-13): «faqat oq fonda, rasm qo'ymayapti, muallif yo'q».

Bu testlar shu talablarni qotiradi: hech bir dizayn oq fonda emas, har kontent slaydida rasm (yoki rasm
topilmasa dizayn motivi) bor, muallif muqovada va oxirgi slaydda, rasmlar faylni shishirmaydi.
Tarmoqqa chiqilmaydi: rasm qidiruvi va yuklash soxtalashtiriladi."""
import asyncio
import io
import json
from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from bot import bundles, ground, images, pptx_build, pptx_v2, slides

DECK = json.loads((Path(__file__).parent / "decks" / "oddiy-raqamli_iqtisodiyot.json").read_text())


def _jpeg(color=(40, 90, 160), size=(900, 600)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


def _bare_deck() -> dict:
    d = json.loads(json.dumps(DECK))
    for s in d["slides"]:
        s["elements"] = [e for e in s["elements"] if e.get("type") != "image"]
    return d


def _pictures(slide) -> int:
    return sum(1 for sh in slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE)


def _texts(slide) -> str:
    return " ".join(sh.text_frame.text for sh in slide.shapes if sh.has_text_frame)


# ------------------------------------------------------------------ rangli fon
@pytest.mark.parametrize("bid", bundles.ids())
def test_no_bundle_has_white_ground_and_text_stays_readable(bid):
    p = bundles.palette(bid)
    assert not ground.is_whiteish(p["bg"]), f"{bid}: fon oq ({p['bg']})"
    assert ground.contrast(p["fg"], p["bg"]) >= 7.0
    assert ground.contrast(p["fg"], p["card_bg"]) >= 7.0
    assert ground.contrast(p["muted"], p["bg"]) >= 4.5


def test_dark_palette_is_untouched_and_light_one_takes_accent_hue():
    dark = {"bg": "0F1217", "fg": "EEEEEE", "accent": "4CC38A", "card_bg": "171B22", "muted": "9AA0A6"}
    assert ground.colorize(dark) == dark
    out = ground.colorize({"bg": "FFFFFF", "fg": "111827", "accent": "D97A0B", "card_bg": "F2F4F7", "muted": "5B6472"})
    r, g, b = ground._rgb(out["bg"])
    assert r > g > b                                   # to'q sariq aksent -> iliq (sariq-shaftoli) fon
    assert ground.lum(out["card_bg"]) > ground.lum(out["bg"])   # kartochka fondan ajralib turadi


def test_built_slides_have_coloured_background(monkeypatch):
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)
    for bid in ("minimal", "bozor", "doska", "tungi"):
        prs = Presentation(io.BytesIO(pptx_build.build(_bare_deck(), bid)))
        for s in list(prs.slides)[1:]:
            col = str(s.background.fill.fore_color.rgb)
            assert not ground.is_whiteish(col), f"{bid}: slayd foni oq ({col})"


# ------------------------------------------------------------------ har kontent slaydida rasm
def test_every_content_slide_has_a_visual_even_without_any_photo(monkeypatch):
    """Rasm umuman topilmasa ham kontent slaydida dizayn motivi bor — bo'sh slayd yo'q."""
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)
    deck = _bare_deck()
    slides.insert_references(deck, ["Kitob. — Toshkent, 2021."], "uz")
    prs = Presentation(io.BytesIO(pptx_build.build(deck, "bozor")))
    raw = deck["slides"]
    for i, (s, r) in enumerate(zip(prs.slides, raw)):
        content = i and not r.get("references") and not (i == len(raw) - 1 and r["layout"] == "closing")
        if content:
            assert _pictures(s) >= 1, f"slayd {i + 1} ({r['layout']}) rasmsiz"


def test_enrichment_puts_a_distinct_photo_on_every_content_slide(monkeypatch):
    calls = []

    def fake_search(q, *, limit=1, lang="uz", prefer_photo=False, must="", relevant_only=True):
        calls.append(q)
        return [{"url": f"https://upload.wikimedia.org/{abs(hash((q, k)))}.jpg", "caption": q,
                 "attribution": "A / Wikimedia Commons", "license": "CC BY-SA 4.0"} for k in range(limit)]
    monkeypatch.setattr(images, "search_photos", fake_search)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    deck = _bare_deck()
    sections = [{"image_query": f"digital economy {i}"} for i in range(len(deck["slides"]))]
    asyncio.run(slides._enrich_images(deck, sections, "Raqamli iqtisodiyot", "Digital economy", "uz"))
    urls = []
    last = len(deck["slides"]) - 1
    for i, s in enumerate(deck["slides"]):
        imgs = [e for e in s["elements"] if e["type"] == "image"]
        if i == last:
            assert not imgs                              # yakuniy «rahmat» slaydi toza qoladi
            continue
        assert imgs, f"slayd {i + 1} rasmsiz"
        urls.append(imgs[0]["url"])
    assert len(urls) == len(set(urls))                   # bir rasm ikki slaydda takrorlanmaydi
    assert all(q.isascii() for q in calls)               # xom o'zbekcha sarlavha bilan qidirilmaydi


def test_enrichment_falls_back_to_topic_pool_and_never_raw_uzbek(monkeypatch):
    def fake_search(q, *, limit=1, **k):
        if q == "Digital economy":                       # faqat umumiy mavzu hovuzi natija beradi
            return [{"url": f"https://upload.wikimedia.org/p{n}.jpg", "caption": f"Digital economy {n}",
                     "attribution": "", "license": ""}
                    for n in range(limit)]
        return []
    monkeypatch.setattr(images, "search_photos", fake_search)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    deck = _bare_deck()
    asyncio.run(slides._enrich_images(deck, [], "Raqamli iqtisodiyot", "Digital economy", "uz"))
    got = [s for s in deck["slides"][1:-1] if any(e["type"] == "image" for e in s["elements"])]
    assert len(got) == len(deck["slides"]) - 2


def test_enrichment_timeout_never_blocks_the_order(monkeypatch):
    import time

    def slow(q, **k):
        time.sleep(0.5)
        return []
    monkeypatch.setattr(images, "search_photos", slow)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    monkeypatch.setattr(slides, "ENRICH_TIMEOUT", 0.2)
    t = time.time()
    asyncio.run(slides._enrich_images(_bare_deck(), [], "X", "X", "uz"))
    assert time.time() - t < 3


def test_photos_on_all_layouts_render_with_attribution(monkeypatch):
    blob = _jpeg()
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: blob)
    deck = _bare_deck()
    for i, s in enumerate(deck["slides"][1:-1], 1):
        s["elements"].append({"type": "image", "role": "inline", "url": f"https://upload.wikimedia.org/{i}.jpg",
                              "attribution": "Muallif / Wikimedia Commons", "license": "CC BY-SA 4.0"})
    for bid in ("bozor", "tungi"):
        prs = Presentation(io.BytesIO(pptx_build.build(json.loads(json.dumps(deck)), bid)))
        for i, s in enumerate(list(prs.slides)[1:-1], 1):
            assert _pictures(s) >= 1, f"{bid} slayd {i + 1}"
            if deck["slides"][i]["layout"] != "quote":
                assert "Wikimedia Commons" in _texts(s)  # litsenziya/muallif rasm ostida


def test_big_photos_are_compacted(monkeypatch):
    import random
    rnd = random.Random(1)
    im = Image.new("RGB", (3200, 2400))
    im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(3200 * 2400)])
    b = io.BytesIO()
    im.save(b, "PNG")
    big = b.getvalue()
    out = pptx_v2._compact(big)
    assert len(out) < len(big) and max(Image.open(io.BytesIO(out)).size) <= pptx_v2.MAX_IMG_SIDE


# ------------------------------------------------------------------ muallif
def test_author_on_cover_and_last_slide(monkeypatch):
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)
    deck = _bare_deck()
    deck["author"] = "Ibroximjon Isroilov"
    prs = Presentation(io.BytesIO(pptx_build.build(deck, "bozor")))
    first, last = prs.slides[0], prs.slides[len(prs.slides) - 1]
    assert _pictures(first) >= 1                         # muqova (muallif tamg'asi PNG ichida)
    assert "Tayyorladi: Ibroximjon Isroilov" in _texts(last)


def test_cover_shows_the_topic_photo_not_only_a_motif():
    from bot import designs
    photo = _jpeg((200, 30, 30), (1600, 1000))
    with_photo = Image.open(io.BytesIO(designs.cover_png("bozor", "Sarlavha", image=photo))).convert("RGB")
    without = Image.open(io.BytesIO(designs.cover_png("bozor", "Sarlavha"))).convert("RGB")
    reds = sum(1 for r, g, b in with_photo.resize((96, 54)).getdata() if r > 150 and g < 90 and b < 90)
    assert reds > 100 and with_photo.tobytes() != without.tobytes()
