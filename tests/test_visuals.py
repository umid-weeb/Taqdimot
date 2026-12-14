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
def test_without_any_photo_no_filler_picture_is_added(monkeypatch):
    """Rasm topilmasa mavzuga aloqasiz bezak (motiv) qo'yilmaydi — kontent to'liq kenglikda; slaydda
    faqat butun slaydli fon teksturasi qoladi."""
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)
    deck = _bare_deck()
    prs = Presentation(io.BytesIO(pptx_build.build(deck, "bozor")))
    full = (prs.slide_width, prs.slide_height)
    for i, s in enumerate(prs.slides):
        extra = [sh for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE and (sh.width, sh.height) != full]
        assert not extra, f"slayd {i + 1}: fon emas rasm bor"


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


# ------------------------------------------------------------------ rasm tanlash qoidalari (2026-12-14)
def _img_urls(deck):
    return [[e["url"] for e in s["elements"] if e["type"] == "image"] for s in deck["slides"]]


def test_paper_figures_never_reach_a_slide(monkeypatch):
    """Ilmiy maqola grafiklari («CompDepth Exp», «… vs …») hech qaysi slaydga tushmaydi."""
    def fake_search(q, *, limit=1, **k):
        return [{"url": f"https://upload.wikimedia.org/fig-{abs(hash(q))}.jpg", "caption": f"{q} Exp",
                 "attribution": "", "license": ""},
                {"url": f"https://upload.wikimedia.org/vs-{abs(hash(q))}.jpg", "caption": f"{q} vs control",
                 "attribution": "", "license": ""}][:limit]
    monkeypatch.setattr(images, "search_photos", fake_search)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    deck = _bare_deck()
    sections = [{"image_query": f"digital economy {i}"} for i in range(len(deck["slides"]))]
    asyncio.run(slides._enrich_images(deck, sections, "Raqamli iqtisodiyot", "Digital economy", "uz"))
    assert not any(u for urls in _img_urls(deck) for u in urls)


def test_topic_pool_takes_only_photos_named_after_the_topic(monkeypatch):
    """Umumiy hovuz: sxema emas, rasm nomida mavzu yadrosi bo'lgan foto (tavsifdagi so'z yetmaydi)."""
    def fake_search(q, *, limit=1, **k):
        if q != "Digital economy":
            return []
        return [{"url": "https://upload.wikimedia.org/diag.png", "caption": "Digital economy layers",
                 "diagram": True, "attribution": "", "license": ""},
                {"url": "https://upload.wikimedia.org/coin.jpg", "caption": "Coin and flower",
                 "about": "digital economy", "attribution": "", "license": ""},
                {"url": "https://upload.wikimedia.org/ok.jpg", "caption": "Digital economy in Tashkent",
                 "attribution": "", "license": ""}]
    monkeypatch.setattr(images, "search_photos", fake_search)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    deck = _bare_deck()
    asyncio.run(slides._enrich_images(deck, [], "Raqamli iqtisodiyot", "Digital economy", "uz"))
    used = {u for urls in _img_urls(deck) for u in urls}
    assert "https://upload.wikimedia.org/ok.jpg" in used
    assert not used & {"https://upload.wikimedia.org/diag.png", "https://upload.wikimedia.org/coin.jpg"}


def test_image_search_timeout_keeps_what_was_found(monkeypatch):
    """Vaqt tugasa ham tez topilgan rasmlar slaydlarda qoladi (avval hammasi tashlab yuborilardi)."""
    import time as _t

    def fake_search(q, *, limit=1, **k):
        if q.endswith(" 1"):
            _t.sleep(1.5)                                # bitta sekin qidiruv
        return [{"url": f"https://upload.wikimedia.org/{abs(hash((q, n)))}.jpg", "caption": q,
                 "attribution": "", "license": ""} for n in range(limit)]
    monkeypatch.setattr(images, "search_photos", fake_search)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    monkeypatch.setattr(slides, "ENRICH_TIMEOUT", 0.8)
    deck = _bare_deck()
    sections = [{"image_query": f"digital economy {i}"} for i in range(len(deck["slides"]))]
    asyncio.run(slides._enrich_images(deck, sections, "Raqamli iqtisodiyot", "Digital economy", "uz"))
    assert sum(1 for urls in _img_urls(deck) if urls) >= 2


def test_word_stats_become_cards_only_when_no_real_number_is_left():
    only_words = pptx_v2.parse({"layout": "stat_grid", "elements": [
        {"type": "text", "role": "title", "text": "Davlat"},
        {"type": "stat", "stat_val": "Yagona", "stat_lbl": "Markazlashgan boshqaruv"},
        {"type": "stat", "stat_val": "Yuzlab", "stat_lbl": "Karvonsaroy"}]})
    assert not only_words["stats"] and [cd["title"] for cd in only_words["cards"]] == ["Yagona", "Yuzlab"]
    mixed = pptx_v2.parse({"layout": "stat_grid", "elements": [
        {"type": "stat", "stat_val": "Yagona", "stat_lbl": "Markazlashgan boshqaruv"},
        {"type": "stat", "stat_val": "27 ta", "stat_lbl": "Viloyat"}]})
    # stat_grid faqat stats'ni chizadi: so'zli qiymat yo'qolmasligi uchun raqam kartasida qoladi
    assert {st["val"] for st in mixed["stats"]} == {"27 ta", "Yagona"} and not mixed["cards"]


def test_photo_keeps_its_natural_colour_under_a_sepia_design():
    from PIL import Image
    src = Image.new("RGB", (40, 40), (20, 120, 220))            # ko'k osmon
    buf = io.BytesIO()
    src.save(buf, "JPEG")
    bid = next(b for b in bundles.ids() if (bundles.get(b).get("design") or {}).get("image") == "sepia")
    theme = pptx_v2.Theme(bundles.palette(bid), design=bundles.get(bid).get("design"))
    out = Image.open(io.BytesIO(pptx_v2._treat_image(buf.getvalue(), theme))).convert("RGB").getpixel((20, 20))
    assert out[2] > out[0] + 60                                  # hali ham ko'k, jigarrang emas


def test_photo_slides_do_not_repeat_the_same_layout_back_to_back():
    card = {"type": "card", "card_title": "Bosqich", "card_body": "Matn"}
    img = {"type": "image", "role": "inline", "url": "u"}
    deck = [{"layout": "title", "elements": []}] + [
        {"layout": "image_showcase", "elements": [card, card, img]} for _ in range(4)]
    slides._vary_layouts(deck)
    lays = [s["layout"] for s in deck[1:]]
    assert lays == ["image_showcase", "bento_cards", "image_showcase", "bento_cards"]
    assert all(a != b for a, b in zip(lays, lays[1:]))


def test_figure_filter_keeps_real_study_pictures():
    for ok in ("Periodic table of elements", "Electromagnetic spectrum", "Fig tree in Samarkand",
               "Calvin cycle", "Light reaction graph"):
        assert not images.is_figure(ok), ok
    for bad in ("CompDepth Exp", "Natural Photosynthesis vs the Bionic Leaf", "Fig. 3 chloroplast",
                "A combined electrochemical-biological system for the production"):
        assert images.is_figure(bad), bad


def test_long_query_also_tries_its_two_word_head():
    assert "calvin cycle" in slides._query_candidates("calvin cycle biochemical pathway chloroplast stroma")


def test_pictures_labelled_in_a_foreign_language_are_skipped():
    for bad in ("Plant cell structure-ru-v2", "Thylakoid membrane bg", "PIA21425 - TRAPPIST-1 Statistics Table"):
        assert images.is_figure(bad), bad
    for ok in ("Registan 01", "Amir Temur Square", "Photosynthesis (en)", "Mars geostationary solar"):
        assert not images.is_figure(ok), ok


def test_dense_photo_slide_keeps_its_photo_layout():
    """Zich slaydda o'ng ustun rasmi tushib qoladi — shuning uchun u «rasm + izoh»da qoladi."""
    long = {"type": "card", "card_title": "Bosqich", "card_body": "Juda uzun izoh matni. " * 18}
    img = {"type": "image", "role": "inline", "url": "https://upload.wikimedia.org/a.jpg"}
    deck = [{"layout": "title", "elements": []}] + [
        {"layout": "image_showcase", "elements": [long, long, long, img]} for _ in range(2)]
    slides._vary_layouts(deck)
    assert [s["layout"] for s in deck[1:]] == ["image_showcase", "image_showcase"]


def test_transparent_png_is_laid_on_white_not_black():
    rgba = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    buf = io.BytesIO()
    rgba.save(buf, "PNG")
    bid = next(b for b in bundles.ids() if (bundles.get(b).get("design") or {}).get("image") in ("sepia", "tint"))
    theme = pptx_v2.Theme(bundles.palette(bid), design=bundles.get(bid).get("design"))
    px = Image.open(io.BytesIO(pptx_v2._treat_image(buf.getvalue(), theme))).convert("L").getpixel((20, 20))
    assert px > 180


def test_abstract_words_do_not_form_a_head_query():
    assert "factors affecting" not in slides._query_candidates("factors affecting photosynthesis rate graph light")
