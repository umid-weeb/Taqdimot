"""Bosh sessiyaning haqiqiy E2E tekshiruvi (2026-12-13) topgan kamchiliklar — regressiya testlari.

  1. Pro: haqiqiy rasm yo'q edi — rejachi rasm so'rovini uzun stok-prompt qilib yozadi, Commons topmaydi;
  2. Pro: matn so'z o'rtasida kesilgan («Ulug», «konsolidatsi/ya», muqova rejasi «tarqoq hu»);
  3. 3D: «Quyosh tizimi» mavzusiga shaxmat taxtasi chiqdi;
  4. 3D: «…» bilan kesilgan sarlavha/matn; 5. kirill manba ▮▮▮; 6. 3D kontent slaydlarida rasm yo'q.
Tarmoqqa chiqilmaydi."""
import asyncio
import io
import json
import re
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from bot import artdirect, bundles, canvas3d, images, pptx_build, pptx_v2, slides, textcut

DECKS = Path(__file__).parent / "decks"
PRO = json.loads((DECKS / "pro-orol_dengizi_fojiasi.json").read_text())
ODDIY = json.loads((DECKS / "oddiy-raqamli_iqtisodiyot.json").read_text())
PHOTO_SIZE = (900, 600)


def _jpeg(color=(40, 90, 160)) -> bytes:
    """Haqiqiy fotoga o'xshash (bir xil rangli emas) rasm: gradient."""
    g = Image.linear_gradient("L").resize(PHOTO_SIZE)
    img = Image.merge("RGB", [g.point(lambda v, c=c: (v + c) // 2) for c in color])
    b = io.BytesIO()
    img.save(b, "JPEG")
    return b.getvalue()


def _with_photos(deck: dict) -> dict:
    d = json.loads(json.dumps(deck))
    for i, s in enumerate(d["slides"]):
        s["elements"] = [e for e in s["elements"] if e.get("type") != "image"]
        if 0 < i < len(d["slides"]) - 1 and not s.get("references"):
            s["elements"].append({"type": "image", "role": "inline", "url": f"https://upload.wikimedia.org/{i}.jpg",
                                  "attribution": "Muallif / Wikimedia Commons", "license": "CC BY-SA 4.0"})
    return d


def _photo_count(slide) -> int:
    return sum(1 for sh in slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE and sh.image.size == PHOTO_SIZE)


def _all_words(deck: dict) -> set[str]:
    words: set[str] = set()

    def walk(v):
        if isinstance(v, str):
            words.update(re.findall(r"[\w'ʻ’‘-]+", v.lower()))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(deck)
    return words


# ================================================================== 1. Pro rasm so'rovlari
PRO_PROMPTS = [
    "grand historical architecture of Samarkand Registan or Amir Temur monument, professional corporate style",
    "ancient map of Central Asia with fragmented regions transitioning to unified borders",
    "Silk road map highlighting trade routes passing through Samarkand with glowing nodes",
    "statue of Amir Temur against a clear blue sky, majestic and inspiring",
    "ancient manuscript or scroll representing Temur Tuzuklari with modern organizational chart overlay",
]


def test_long_stock_prompts_become_short_searchable_queries():
    for q in PRO_PROMPTS:
        cands = slides._query_candidates(q)
        assert cands, q
        assert all(len(c.split()) <= 4 for c in cands), cands
        assert not any(w in c.lower().split() for c in cands for w in ("professional", "corporate", "style", "glowing"))
    assert slides._query_candidates(PRO_PROMPTS[0])[0] == "architecture Samarkand Registan"
    assert "statue Amir Temur" in slides._query_candidates(PRO_PROMPTS[3])
    assert slides._query_candidates(PRO_PROMPTS[4]) == ["Temur Tuzuklari"]   # yolg'iz «manuscript» emas
    assert slides._subject_core("Amir Temur's Statehood and Governance Model") == "Amir Temur"
    assert slides._subject_core("Planets of the Solar System") == "Planets Solar System"


def test_pro_style_queries_still_find_a_photo_for_every_content_slide(monkeypatch):
    """Commons kabi: uzun (>4 so'z) so'rovga hech narsa topmaydi — bu Pro'da rasm yo'qligining sababi edi."""
    def commons_like(q, *, limit=1, **k):
        if len(q.split()) > 4 or "Statehood" in q:
            return []
        return [{"url": f"https://upload.wikimedia.org/{abs(hash((q, n)))}.jpg", "caption": q,
                 "attribution": "A / Wikimedia Commons", "license": "CC BY-SA 4.0"} for n in range(limit)]
    monkeypatch.setattr(images, "search_photos", commons_like)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    deck = json.loads(json.dumps(PRO))
    for s in deck["slides"]:
        s["elements"] = [e for e in s["elements"] if e.get("type") != "image"]
    sections = [{"image_query": PRO_PROMPTS[i % len(PRO_PROMPTS)]} for i in range(len(deck["slides"]))]
    asyncio.run(slides._enrich_images(deck, sections, "Amir Temur davlatchiligi",
                                      "Amir Temur's Statehood and Governance Model", "uz"))
    last = len(deck["slides"]) - 1
    for i, s in enumerate(deck["slides"]):
        if i == 0 or s.get("references") or (i == last and s["layout"] == "closing"):
            continue
        assert any(e["type"] == "image" for e in s["elements"]), f"Pro slayd {i + 1} rasmsiz"


def test_half_matching_photos_are_rejected_for_shortened_queries(monkeypatch):
    """Real E2E: «Statehood Amir» -> AQSh Kongressi, «Bustling Silk» -> ipak yostiqcha, «3D division» ->
    dengiz piyodalari diviziyasi. Qisqartirilgan so'rovga yarim mos rasm slaydga tushmasin."""
    junk = {"US House of Representatives conference": "statehood", "Woman's Black Silk Bustle Pad": "silk",
            "3d Marine Division Structure": "division"}

    def search(q, *, limit=1, **k):
        return [{"url": f"https://upload.wikimedia.org/{abs(hash((q, cap)))}.jpg", "caption": cap, "about": "",
                 "attribution": "", "license": ""} for cap, w in junk.items() if w in q.lower()][:limit]
    monkeypatch.setattr(images, "search_photos", search)
    monkeypatch.setattr(images, "uz_to_en", lambda t: "")
    deck = json.loads(json.dumps(PRO))
    for s in deck["slides"]:
        s["elements"] = [e for e in s["elements"] if e.get("type") != "image"]
    prompts = ["Bustling Silk Road market, cinematic", "3D division inner rocky planets with labels",
               "Statehood of Amir Temur: centralized governance"]
    sections = [{"image_query": prompts[i % 3]} for i in range(len(deck["slides"]))]
    asyncio.run(slides._enrich_images(deck, sections, "Amir Temur davlatchiligi",
                                      "Amir Temur's Statehood and Governance Model", "uz"))
    caps = [e.get("caption") for s in deck["slides"] for e in s["elements"] if e["type"] == "image"]
    assert not caps, caps
    for q in prompts:
        assert not any(c.lower().startswith(("bustling", "3d", "statehood")) for c in slides._query_candidates(q))


@pytest.mark.parametrize("direction", [d.id for d in artdirect.DIRECTIONS])
def test_pro_content_slides_show_the_real_photo_not_only_decor(monkeypatch, direction):
    blob = _jpeg()
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: blob)
    deck = _with_photos(PRO)
    spec = artdirect.sample_spec(direction)
    prs = Presentation(io.BytesIO(pptx_build.build(deck, spec.bundle_id)))
    slides_ = list(prs.slides)
    content = [i for i, s in enumerate(deck["slides"])
               if 0 < i < len(deck["slides"]) - 1 and not s.get("references")]
    with_photo = [i for i in content if _photo_count(slides_[i])]
    assert len(with_photo) >= len(content) - 1, (direction, content, with_photo)


# ================================================================== 2. matn kesilishi
def test_cut_never_breaks_a_word_and_never_adds_an_ellipsis():
    t = ("1405-yil 18-fevralda Amir Temur vafot etgach, vorislik tizimi yo'qligi sababli kurashlar boshlandi. "
         "Biroq u yaratgan poydevor Ulug'bek, Husayn Boyqaro va Bobur orqali gullab-yashnashiga olib keldi. "
         "Ulug'bek rasadxonasi")
    for n in (40, 90, 150, 200, 230):
        out = textcut.cut(t, n)
        assert len(out) <= n and "…" not in out
        assert t.startswith(out) and (len(out) == len(t) or t[len(out)] in " .,")
    assert textcut.cut(t, 205).endswith("olib keldi.")             # jumla chegarasi
    assert slides._s(t, 200) == textcut.cut(t, 200)
    assert pptx_v2._s(t, 120) == textcut.cut(t, 120)


def _stress(deck: dict) -> dict:
    d = json.loads(json.dumps(deck))
    long_word = "konsolidatsiyalashtirilganligi"
    for s in d["slides"][1:]:
        for e in s["elements"]:
            if e.get("type") == "text" and e.get("role") == "body":
                e["text"] = (e.get("text", "") + " " + "Bu jumla matnni uzaytiradi va sig'ishini tekshiradi. " * 12).strip()
            for c in e.get("items") or e.get("cards") or []:
                if isinstance(c, dict) and c.get("title"):
                    c["title"] = f"Siyosiy {long_word}"
    return d


@pytest.mark.parametrize("direction", [d.id for d in artdirect.DIRECTIONS])
def test_pro_text_is_never_cut_mid_word(monkeypatch, direction):
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)
    deck = _stress(PRO)
    words = _all_words(deck) | _all_words({"x": [v for v in pptx_v2.LABELS.values()]} if hasattr(pptx_v2, "LABELS") else {})
    spec = artdirect.sample_spec(direction)
    prs = Presentation(io.BytesIO(pptx_build.build(deck, spec.bundle_id)))
    for i, s in enumerate(prs.slides):
        for sh in s.shapes:
            if not sh.has_text_frame:
                continue
            txt = sh.text_frame.text
            assert "…" not in txt, (direction, i + 1, txt[-60:])
            toks = re.findall(r"[\w'ʻ’‘-]+", txt.lower())
            if toks and len(txt) > 30:                       # oxirgi so'z — manbadagi to'liq so'z
                assert toks[-1] in words or toks[-1].isdigit(), (direction, i + 1, txt[-60:])


def test_a_word_wider_than_its_box_shrinks_instead_of_splitting():
    from types import SimpleNamespace
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    c = pptx_v2.Canvas(slide, SimpleNamespace(display="Arial"), {}, {})
    box = c.text(0, 0, 120, 60, "Siyosiy konsolidatsiya", 20, "111111", bold=True)
    size = box.text_frame.paragraphs[0].runs[0].font.size.pt
    assert len("konsolidatsiya") * size / 0.75 * pptx_v2.EM_BOLD <= 120 + 1


# ================================================================== 3. 3D model
ASTRO = ["Quyosh tizimi sayyoralari", "Oy va uning fazalari", "Galaktikalar va yulduzlar", "Mars planetasi",
         "Kosmik tadqiqotlar", "Astronomiya asoslari", "Kometalar va meteoritlar"]
SUBJECTS = {
    "Pifagor teoremasi": "standing_chalkboard_01", "Nyuton qonunlari": "retro_multimeter",
    "Kimyoviy reaksiyalar": "bunsen_burner", "Atom tuzilishi": "bunsen_burner",
    "Hujayra tuzilishi": "vintage_microscope", "Suv aylanishi": "seadogs_compass",
    "Vulqonlar": "seadogs_compass", "Yurak kasalliklari": "medical_box",
    "Sun'iy intellekt": "circuit_board", "Inflyatsiya va bank tizimi": "CashRegister_01",
    "Alisher Navoiy ijodi": "book_encyclopedia_set_01", "Global isish va ekologiya": "potted_plant_02",
}


@pytest.mark.parametrize("topic", ASTRO)
def test_astronomy_never_gets_a_chess_board(topic):
    for bid in [bundles.match(topic, 1)[0], "mono", "minimal", "formula"]:
        assert canvas3d.pick_model(bid, topic) == "vintage_binocular", (topic, bid)


@pytest.mark.parametrize("topic,model", sorted(SUBJECTS.items()))
def test_common_school_subjects_get_a_fitting_model(topic, model):
    assert canvas3d.pick_model(bundles.match(topic, 1)[0], topic) == model
    assert canvas3d.pick_model("mono", topic) == model             # dizayndan qat'i nazar


def test_unmatched_topic_falls_back_to_a_neutral_book_not_chess():
    for bid in ("mono", "minimal", "katak"):
        assert canvas3d.pick_model(bid, "Psixologiya asoslari") == canvas3d._DEFAULT_MODEL
    assert canvas3d._DEFAULT_MODEL != "chess_set"
    assert canvas3d.pick_model("mono", "Biznes strategiyasi va raqobat") == "chess_set"   # o'z mavzusida qoladi


# ================================================================== 4–6. 3D matn, kirill, rasm
class _Spy:
    def __init__(self, monkeypatch):
        self.drawn: list[tuple[str, object]] = []
        orig = ImageDraw.ImageDraw.text

        def text(this, xy, txt, *a, **k):
            self.drawn.append((str(txt), k.get("font")))
            return orig(this, xy, txt, *a, **k)
        monkeypatch.setattr(ImageDraw.ImageDraw, "text", text)


def _deck3d(cyr=True) -> dict:
    d = _stress(ODDIY)
    refs = ["Yabuta H. Solar System Exploration. — CRC Press, 2018. — DOI: 10.1201/b22230-51"]
    if cyr:
        refs.append("Баракаева С. Т. Астрономиядан маълумотлар базалари ва уларни қўллаш усуллари // "
                    "Ўзбекистон фанлар академияси. — 2025. — Vol. 4, No. 21.")
    slides.insert_references(d, refs, "uz")
    return d


def test_3d_cards_have_no_ellipsis_and_no_half_words(monkeypatch):
    spy = _Spy(monkeypatch)
    deck = _deck3d()
    canvas3d.cards_from_deck(deck, "tungi")
    words = _all_words(deck) | {"tayyorladi", "asosiy", "xulosalar", "nuqtalar", "adabiyotlar", "bo'lim", "taqdimot",
                                "manba", "iqtibos"}
    long = [t for t, _ in spy.drawn if len(t) > 3]
    assert long
    for t in long:
        assert "…" not in t, t
        for w in re.findall(r"[\w'ʻ’‘-]+", t.lower()):
            assert w in words or w.isdigit() or re.fullmatch(r"\d+[\w-]*", w), (w, t)


def test_cyrillic_reference_is_drawn_with_a_font_that_has_the_glyphs(monkeypatch):
    from fontTools.ttLib import TTFont
    spy = _Spy(monkeypatch)
    canvas3d.cards_from_deck(_deck3d(cyr=True), "tungi")
    cyr = [(t, f) for t, f in spy.drawn if re.search(r"[Ѐ-ӿ]", t)]
    assert cyr, "kirill matn chizilmadi"
    for t, f in cyr:
        cmap = TTFont(f.path).getBestCmap()
        missing = {ch for ch in t if not ch.isspace() and ord(ch) not in cmap}
        assert not missing, (Path(f.path).name, missing)


def test_3d_content_slides_show_topic_photos_and_keep_the_model_elsewhere(monkeypatch):
    blob = _jpeg((30, 60, 120))
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: blob)
    deck = _with_photos(ODDIY)
    cards = canvas3d.cards_from_deck(deck, "tungi", pptx_v2._prefetch(deck["slides"]))
    photos = [c for c in cards if c.photo]
    assert len(photos) >= 2
    assert not cards[0].photo and not cards[-1].photo                # muqova va yakun — model
    assert len(photos) < len([c for c in cards if c.kind in ("columns", "textimage", "bignum", "chart", "quote")])
    data = canvas3d.build_pptx(deck, "tungi", topic="Raqamli iqtisodiyot")
    prs = Presentation(io.BytesIO(data))
    assert len(data) < 30 * 1024 * 1024
    assert len(list(prs.slides)) >= len(cards)


def test_reference_lines_are_cut_at_a_whole_line():
    lines = "\n".join(f"0{i} Muallif A. B. Juda uzun maqola nomi va jurnal // Jurnal. — 2024. — Vol. {i}." for i in range(1, 9))
    out = textcut.cut(lines, 400)
    assert out.split("\n")[-1].endswith(".") and out.split("\n")[-1].startswith("0")
    assert all(ln in lines.split("\n") for ln in out.split("\n"))


def test_black_photo_keeps_the_model_and_open_bracket_label_is_dropped(monkeypatch):
    b = io.BytesIO()
    Image.new("RGB", PHOTO_SIZE, (2, 2, 4)).save(b, "JPEG")
    card = canvas3d.card_textimage(canvas3d.look_of("tungi"), "K", "Sarlavha", "Matn.", "", [])
    assert not canvas3d._put_photo(card, b.getvalue()) and not card.photo
    assert canvas3d._put_photo(card, _jpeg()) and card.photo
    spy = _Spy(monkeypatch)
    img = Image.new("RGB", (800, 200))
    canvas3d._tracked_fit(ImageDraw.Draw(img), (0, 0), "GAZ GIGANTLARI (YUPITER, SATURN)", canvas3d._font("sans_md", 25),
                          (255, 255, 255), 3, 330)
    drawn = "".join(t for t, _ in spy.drawn)
    assert "(" not in drawn and drawn.startswith("GAZ")


def test_ai_answer_as_a_list_does_not_break_the_order():
    """AI ba'zan JSON obyekt o'rniga ro'yxat qaytaradi — buyurtma buzilmasligi kerak (Pro, 2026-12-14)."""
    from bot import slides
    sl = {"layout": "bento_cards", "elements": [{"type": "text", "role": "title", "text": "A"}]}
    assert slides._obj([sl], "slides") == {"slides": [sl]}
    assert slides._obj([{"slides": [sl]}], "slides") == {"slides": [sl]}
    assert slides._obj({"slides": [sl]}, "slides") == {"slides": [sl]}
    assert slides._obj("x", "slides") == {} and slides._obj([1, sl], "slides") == {"slides": [sl]}
