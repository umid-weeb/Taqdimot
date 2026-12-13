"""Professional kits (bot/prokit.py), Oddiy/Pro split and deck position fixes.

Visual quality is checked by rendering (tools/deck_review/golden.py); these tests pin the
structure: every fixture deck builds in every direction without a kit falling back, nothing
is drawn off the slide, Oddiy designs never get a kit, and mid-deck covers/closings are fixed.
"""
from __future__ import annotations

import io
import json
import logging
import sys
from pathlib import Path

import pytest
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "deck_review"))

from bot import artdirect, bundles, pptx_build, pptx_v2, prokit, slides  # noqa: E402
import golden  # noqa: E402

DECKS = golden.decks()
EMU = 9525  # px -> EMU at 96 dpi


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(pptx_v2, "fetch_image", lambda url: None)


def _shapes(data: bytes):
    prs = Presentation(io.BytesIO(data))
    for i, slide in enumerate(prs.slides):
        for sh in slide.shapes:
            yield i, sh


@pytest.mark.parametrize("direction", [d.id for d in artdirect.DIRECTIONS])
@pytest.mark.parametrize("name", sorted(DECKS))
def test_pro_kit_builds_without_fallback(name, direction, caplog):
    spec = artdirect.sample_spec(direction)
    assert bundles.get(spec.bundle_id)["design"]["kit"] == prokit.KIT_OF[direction]
    with caplog.at_level(logging.WARNING, logger="buyurtma.pptx"):
        data = pptx_build.build(json.loads(json.dumps(DECKS[name])), spec.bundle_id)
    assert not [r for r in caplog.records if "pro kit" in r.getMessage()], caplog.text
    w, h = pptx_v2.W * EMU, pptx_v2.H * EMU
    for i, sh in _shapes(data):
        if sh.width is None:
            continue
        assert sh.left >= -EMU and sh.top >= -EMU, (i, sh.name)
        assert sh.left + sh.width <= w + 2 * EMU and sh.top + sh.height <= h + 2 * EMU, (i, sh.name, sh.top, sh.height)


def test_oddiy_designs_have_no_kit():
    for bid in bundles.ids():
        assert not (bundles.get(bid).get("design") or {}).get("kit"), bid


def test_kit_error_falls_back_to_classic(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("test")
    monkeypatch.setattr(prokit.Consulting, "cards", boom)
    monkeypatch.setattr(pptx_v2, "_add_motif", lambda *a, **k: None)   # motivli slayd kit tanasiga kirmaydi
    deck = DECKS["stress-max"]
    with caplog.at_level(logging.WARNING, logger="buyurtma.pptx"):
        data = pptx_build.build(json.loads(json.dumps(deck)), artdirect.sample_spec("consulting").bundle_id)
    assert "klassikka qaytildi" in caplog.text
    assert sum(1 for _ in _shapes(data)) > 0


def test_pct_only_real_percentages():
    assert prokit._pct("76%") == 76 and prokit._pct("76,5 %") == 76.5
    assert prokit._pct("1 400+") is None and prokit._pct("250%") is None and prokit._pct("$5 mlrd") is None


def test_topic_matches_its_field():
    assert bundles.match("Raqamli iqtisodiyot", 1) == ["bozor"]
    assert bundles.match("Raqamli ta'lim", 1) == ["ustoz"]
    assert bundles.match("Dasturlash asoslari", 1) == ["kod"]


def test_only_professional_uses_art_director():
    from bot import handler
    assert handler._ARTDIRECT_KEYS == ("slides:pro",)


def test_fix_positions_mid_deck_cover_and_thanks():
    deck = {"slides": [
        {"layout": "title", "elements": [{"type": "text", "role": "title", "text": "Muqova"}]},
        {"layout": "title", "elements": [{"type": "text", "role": "title", "text": "Ikkinchi muqova"},
                                         {"type": "text", "role": "subtitle", "text": "izoh"}]},
        {"layout": "closing", "elements": [{"type": "text", "role": "title", "text": "E'tiboringiz uchun rahmat!"},
                                           {"type": "text", "role": "body", "text": "Asosiy fikr. Davomi."}]},
        {"layout": "closing", "elements": [{"type": "text", "role": "title", "text": "Xulosa"}]},
    ]}
    slides.fix_positions(deck, [{"heading": "A"}, {"heading": "B"}, {"heading": "Rejadagi sarlavha"}, {"heading": "D"}])
    s = deck["slides"]
    assert [x["layout"] for x in s] == ["title", "bento_cards", "bento_cards", "closing"]
    assert s[1]["elements"][1]["role"] == "body"
    assert s[2]["elements"][0]["text"] == "Rejadagi sarlavha"


def test_formatter_is_told_its_position():
    assert "ISHLATMANG" in slides._position(4, 4, 12) and "5–8" in slides._position(4, 4, 12)
    first, last = slides._position(0, 4, 12), slides._position(8, 4, 12)
    assert "faqat 1-slayd" in first and "faqat eng oxirgi" in last
