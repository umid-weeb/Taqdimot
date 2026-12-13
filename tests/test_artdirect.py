"""Professional tarif art-direktori: palitra kafolatlari, xilma-xillik, zaxira, registr chegarasi.

    python -m pytest tests/test_artdirect.py -q
"""
import io
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot import artdirect as A  # noqa: E402
from bot import bundles, designs  # noqa: E402


def _c(p, a, b):
    return A.contrast(A._rgb(p[a]), A._rgb(p[b]))


def test_palette_contrast_guaranteed_for_any_input():
    rnd = random.Random(7)
    for i in range(1500):
        raw = {k: "#%06X" % rnd.randrange(0x1000000) for k in ("bg", "surface", "ink", "muted", "accent", "accent2")}
        if i % 5 == 0:
            raw["accent"] = rnd.choice(["#FF0000", "#00FF00", "#0000FF"])
        if i % 9 == 0:
            raw = {"bg": "yaroqsiz"}
        p = A.validate_palette(raw, dark=i % 2 == 0)
        assert _c(p, "ink", "bg") >= 7.0
        assert _c(p, "ink", "surface") >= 7.0
        assert _c(p, "muted", "bg") >= 4.5
        assert _c(p, "muted", "surface") >= 4.5
        assert _c(p, "accent", "bg") >= 3.0
        assert A._hls(A._rgb(p["accent"]))[2] <= 0.75        # neon emas


def test_dark_direction_gets_dark_background():
    p = A.validate_palette({"bg": "#FFFFFF", "ink": "#000000"}, dark=True)
    assert A.luminance(A._rgb(p["bg"])) < 0.05
    assert _c(p, "ink", "bg") >= 7.0 and A.luminance(A._rgb(p["ink"])) > A.luminance(A._rgb(p["bg"]))


def test_users_get_different_specs_same_seed_same_spec():
    v = {"direction": "consulting", "story": "data", "palette": A.BY_ID["consulting"].sample}
    accents = {A.build_spec(v, f"user{i}").palette["accent"] for i in range(40)}
    assert len(accents) >= 20
    assert A.build_spec(v, "x").palette == A.build_spec(v, "x").palette


def test_parse_rejects_unknown_direction_and_story():
    obj = {"variants": [{"direction": "neon", "palette": {}}, {"direction": "lab", "story": "???"}]}
    out = A._parse_variants(obj, "auto")
    assert [v["direction"] for v in out] == ["lab"] and out[0]["story"] == "map"
    forced = A._parse_variants({"variants": [{"direction": "swiss"}]}, "museum")
    assert forced[0]["direction"] == "museum"


def test_fallback_without_ai_is_topic_aware():
    assert A._fallback_variants("Python dasturlash asoslari", "auto")[0]["direction"] == "lab"
    assert A._fallback_variants("Amir Temur davri tarixi", "auto")[0]["story"] == "timeline"
    assert all(v["direction"] == "museum" for v in A._fallback_variants("Biznes", "museum"))


def test_ephemeral_registry_is_bounded_and_readable():
    first = bundles.register_ephemeral({"name": "t", "palette": {"bg": "#FFFFFF"}}, key="first-test")
    assert bundles.is_known(first) and bundles.palette(first)["bg"] != "FFFFFF"   # oq fon yo'q (bot/ground.py)
    for i in range(bundles._EPH_MAX + 5):
        bundles.register_ephemeral({"name": f"n{i}"})
    assert len(bundles._EPHEMERAL) <= bundles._EPH_MAX
    assert not bundles.is_known(first)                     # eng eskisi siqib chiqarildi
    assert bundles.is_known("atlas")                       # statik dizaynlar tegilmaydi


def test_every_direction_cover_renders():
    from PIL import Image
    for d in A.DIRECTIONS:
        sp = A.sample_spec(d.id)
        png = designs.cover_png(sp.bundle_id, "Juda uzun sarlavha " * 6, "Qisqa izoh", ["Bir", "Ikki", "Uch"], 9)
        assert Image.open(io.BytesIO(png)).size == (1920, 1080)
