"""«Reja» slaydi: muqovadan keyin taqdimot rejasi — uchala tarifda (Oddiy, Professional, 3D)."""
from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from bot import artdirect, canvas3d, pptx_build, pptx_v2, slides

DECK = json.loads((Path(__file__).parent / "decks" / "oddiy-raqamli_iqtisodiyot.json").read_text())


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)


def _deck() -> dict:
    return json.loads(json.dumps(DECK))


def _title(sl: dict) -> str:
    return next((e["text"] for e in sl["elements"] if e.get("type") == "text" and e.get("role") == "title"), "")


def _texts(slide) -> str:
    return " ".join(sh.text_frame.text for sh in slide.shapes if sh.has_text_frame)


def _content_titles(deck: dict) -> list[str]:
    return [_title(s) for s in deck["slides"][1:] if _title(s) and not slides._THANKS_TITLE.match(_title(s))]


# ------------------------------------------------------------------ deck tuzilmasi
def test_outline_is_the_second_slide_and_lists_every_content_slide():
    d = _deck()
    expected = _content_titles(d)
    slides.insert_outline(d, "uz")
    ol = d["slides"][1]
    assert ol.get("outline") is True
    assert _title(ol) == "Reja"
    items = next(e["text"] for e in ol["elements"] if e.get("role") == "body").split("\n")
    assert len(items) == len(expected)
    assert all(a == slides.textcut.cut(b, slides.OUTLINE_ITEM_CHARS, sentence=False)
               for a, b in zip(items, expected))


def test_outline_skips_cover_thanks_and_references():
    d = _deck()
    d["slides"].append({"layout": "closing", "elements": [{"type": "text", "role": "title",
                                                          "text": "E'tiboringiz uchun rahmat!"}]})
    slides.insert_references(d, ["Manba 1."], "uz")
    slides.insert_outline(d, "uz")
    body = next(e["text"] for e in d["slides"][1]["elements"] if e.get("role") == "body")
    assert "rahmat" not in body.lower()
    assert "Foydalanilgan adabiyotlar" not in body
    assert _title(d["slides"][0]) not in body.split("\n")


@pytest.mark.parametrize("lang,head", [("uz", "Reja"), ("ru", "План"), ("en", "Outline"), ("kk", "Reja")])
def test_outline_heading_follows_the_language(lang, head):
    d = _deck()
    slides.insert_outline(d, lang)
    assert _title(d["slides"][1]) == head


def test_outline_is_added_once_and_not_for_a_tiny_deck():
    d = _deck()
    slides.insert_outline(d, "uz")
    n = len(d["slides"])
    slides.insert_outline(d, "uz")
    assert len(d["slides"]) == n
    tiny = {"slides": [d["slides"][0], {"layout": "bento_cards", "elements": [
        {"type": "text", "role": "title", "text": "Yagona bo'lim"}]}]}
    slides.insert_outline(tiny, "uz")
    assert len(tiny["slides"]) == 2 and not any(s.get("outline") for s in tiny["slides"])


# ------------------------------------------------------------------ chizish
def _outline_slide(data: bytes):
    return list(Presentation(io.BytesIO(data)).slides)[1]


def _assert_lists_items(slide, d: dict) -> None:
    text = _texts(slide)
    items = next(e["text"] for e in d["slides"][1]["elements"] if e.get("role") == "body").split("\n")
    for it in items:
        assert it in text, it
    assert "01" in text


def test_oddiy_draws_a_numbered_plan_without_a_photo():
    d = _deck()
    slides.insert_outline(d, "uz")
    s = _outline_slide(pptx_build.build(d, "minimal"))
    _assert_lists_items(s, d)
    assert not any(sh.shape_type == MSO_SHAPE_TYPE.PICTURE for sh in s.shapes
                   if sh.width and sh.width < pptx_v2.px(pptx_v2.W) * 0.9)


def test_long_plan_fits_on_the_slide():
    d = _deck()
    for i in range(10):
        d["slides"].insert(-1, {"layout": "bento_cards", "elements": [
            {"type": "text", "role": "title", "text": f"Qo'shimcha bo'lim {i + 1}: raqamli iqtisodiyotning ta'siri"}]})
    slides.insert_outline(d, "uz")
    s = _outline_slide(pptx_build.build(d, "minimal"))
    _assert_lists_items(s, d)
    for sh in s.shapes:
        assert sh.top + sh.height <= pptx_v2.px(pptx_v2.H) + 2 * 9525, sh.name


@pytest.mark.parametrize("direction", [x.id for x in artdirect.DIRECTIONS])
def test_professional_kit_draws_the_plan(direction, caplog):
    d = _deck()
    slides.insert_outline(d, "uz")
    spec = artdirect.sample_spec(direction)
    with caplog.at_level(logging.WARNING, logger="buyurtma.pptx"):
        s = _outline_slide(pptx_build.build(d, spec.bundle_id))
    assert not [r for r in caplog.records if "pro kit" in r.getMessage()], caplog.text
    _assert_lists_items(s, d)


def test_3d_has_a_plan_card():
    d = _deck()
    slides.insert_outline(d, "uz")
    cards = canvas3d.cards_from_deck(d, "tungi")
    assert cards[1].kind == "outline"
