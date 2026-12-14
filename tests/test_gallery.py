"""Dizayn tanlash galereyasi: raqamli to'r -> dizayn sahifasi; Telegram file_id keshi (2026-12-14)."""
import io

import pytest
from PIL import Image

from bot import artdirect, designs, gallery
from tests.fakes import StrictTG, cb, msg
from tests.test_e2e import add_user, env, run, send  # noqa: F401 — env: autouse fixture


def _jpeg(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1100, 830), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def fast_previews(tmp_path, monkeypatch):
    monkeypatch.setattr(gallery.config, "DATA_DIR", tmp_path)
    keys = designs.keys()
    monkeypatch.setattr(designs, "strip_bytes", lambda k: _jpeg((keys.index(k) * 9 % 255, 80, 120)))
    ids = [d.id for d in artdirect.DIRECTIONS]
    monkeypatch.setattr(artdirect, "preview_jpeg", lambda d: _jpeg((40, ids.index(d) * 30 % 255, 90)))


async def to_picker(tg, service="🖥️ Taqdimot (Slayd)", chat="2001"):
    await send(tg, msg(chat, service), cb(chat, "wz:src:topic"), msg(chat, "Raqamli iqtisodiyot"),
               msg(chat, "Ali Valiyev"), msg(chat, "8"))
    assert "dz:mode:pick" in tg.buttons(chat)
    await send(tg, cb(chat, "dz:mode:pick"))


def test_grid_has_number_buttons_pager_and_short_last_page():
    async def go():
        tg = StrictTG()
        await add_user("2001", 50000)
        await to_picker(tg)
        b = tg.buttons("2001")
        assert [x for x in b if x.startswith("dz:v:")] == [f"dz:v:{i}" for i in range(6)]
        last = (designs.count() - 1) // gallery.PER_PAGE
        assert "dz:g:1" in b and f"dz:g:{last}" in b and "dz:mode:auto" in b
        await send(tg, cb("2001", f"dz:g:{last}"))
        b = tg.buttons("2001")
        nums = [x for x in b if x.startswith("dz:v:")]
        assert nums == [f"dz:v:{i}" for i in range(last * gallery.PER_PAGE, designs.count())]
        assert not tg.errors
    run(go())


def test_number_opens_design_page_and_returns_to_its_grid_page():
    async def go():
        tg = StrictTG()
        await add_user("2001", 50000)
        await to_picker(tg)
        await send(tg, cb("2001", "dz:v:8"))
        b = tg.buttons("2001")
        assert "dz:ok:8" in b and "dz:g:1" in b                     # 9-dizayn 2-sahifada
        cap = tg.last("2001")["caption"]
        assert designs.meta(designs.keys()[8])["name"] in cap
        tg.clear()
        await send(tg, cb("2001", "dz:ok:8"))
        assert tg.has("2001", designs.meta(designs.keys()[8])["name"]) and not tg.errors
    run(go())


def test_pro_shows_all_styles_on_grid_pages():
    async def go():
        tg = StrictTG()
        await add_user("2001", 500000)
        await to_picker(tg, "💼 Professional slayd")
        n = len(artdirect.DIRECTIONS)
        nums = [x for x in tg.buttons("2001") if x.startswith("dz:v:")]
        assert nums == [f"dz:v:{i}" for i in range(min(n, gallery.PER_PAGE))]
        await send(tg, cb("2001", "dz:v:0"))
        assert "dz:ok:0" in tg.buttons("2001") and "dz:g:0" in tg.buttons("2001")
        assert artdirect.DIRECTIONS[0].name in tg.last("2001")["caption"]
    run(go())


def test_3d_keeps_the_animation_carousel_without_grid(monkeypatch):
    from bot import canvas3d
    monkeypatch.setattr(canvas3d, "anim_path", lambda key: None)   # animatsiya yo'q -> rasmli namuna
    monkeypatch.setattr(designs, "preview_bytes", lambda k: _jpeg((10, 10, 10)))

    async def go():
        tg = StrictTG()
        await add_user("2001", 500000)
        await to_picker(tg, "🧊 3D taqdimot")
        b = tg.buttons("2001")
        assert "dz:ok:0" in b and not [x for x in b if x.startswith("dz:g:")]
    run(go())


def test_second_view_goes_by_file_id_and_a_refused_id_falls_back_to_upload():
    async def go():
        tg = StrictTG()
        await add_user("2001", 50000)
        await add_user("2002", 50000)
        await to_picker(tg)
        first = tg.last("2001")
        assert first["kind"] == "photo"                              # birinchi marta bayt bilan
        await to_picker(tg, chat="2002")
        again = tg.last("2002")
        assert again["kind"] == "sendPhoto" and again["file"] == f"F{first['mid']}"   # keyin file_id bilan
        await send(tg, cb("2002", "dz:v:1"), cb("2002", "dz:g:0"))   # shu xabarda galereyaga qaytish
        back = tg.last("2002")
        assert back["kind"] == "media_edit" and back["file"] == f"F{first['mid']}"
        # file_id eskirgan: Telegram rad etadi -> bayt bilan qayta yuklanadi va yangi id saqlanadi
        gallery._FILE_IDS.clear()                                     # yangi jarayon: id bazadan olinadi
        real = tg.call

        async def refuse(method, **p):
            if method in ("sendPhoto", "editMessageMedia") and isinstance(p.get("photo") or p.get("media"), (str, dict)):
                return {"ok": False, "description": "Bad Request: wrong file identifier"}
            return await real(method, **p)
        tg.call = refuse
        await send(tg, cb("2002", "dz:g:1"), cb("2002", "dz:g:0"))
        assert tg.last("2002")["kind"] == "photo"                    # yuklab yuborildi
        assert not tg.errors
    run(go())


def test_grid_image_is_cached_on_disk_and_readable_on_a_phone(tmp_path):
    items = [(i + 1, f"Dizayn {i + 1}", _jpeg((i * 30, 90, 140))) for i in range(gallery.PER_PAGE)]
    a = gallery.cached_grid("t", items, "Dizaynlar")
    assert gallery.cached_grid("t", items, "Dizaynlar") == a
    assert list((tmp_path / "previews").glob("grid-t-*.jpg"))
    im = Image.open(io.BytesIO(a))
    assert im.width == 1280 and im.height < 1400                     # 2 ustun, 3 qator
