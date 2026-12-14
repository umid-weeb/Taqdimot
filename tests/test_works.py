"""Admin kim nima yaratganini ko'radi, foydalanuvchi ishni baholaydi (egasi talabi, 2026-12-14)."""
from sqlalchemy import select

from bot import admin, db as dbm, works
from tests.fakes import StrictTG, cb, msg, user
from tests.test_e2e import ADMIN, add_user, env, run, send, stub_deck  # noqa: F401 — env: autouse fixture


async def make_deck(tg, chat="2001", topic="Raqamli iqtisodiyot"):
    await send(tg, msg(chat, "🖥️ Taqdimot (Slayd)"), cb(chat, "wz:src:topic"), msg(chat, topic),
               msg(chat, "Ali Valiyev"), msg(chat, "7"), cb(chat, "dz:mode:auto"))
    async with dbm.Session() as db:
        return (await db.scalars(select(dbm.Generation).where(dbm.Generation.chat_id == chat)
                                 .order_by(dbm.Generation.id.desc()))).first()


async def gen(gid):
    async with dbm.Session() as db:
        return await db.get(dbm.Generation, gid)


def test_admin_gets_the_file_with_the_new_work_note_and_price_is_stored(monkeypatch):
    stub_deck(monkeypatch, {})

    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001", 5000)
        g = await make_deck(tg)
        assert g.price == 3000 and g.kind == "🖥️ Taqdimot (Slayd)" and g.rating == 0
        note = [s for s in tg.sent if s["chat"] == ADMIN and s["kind"] == "sendDocument"
                and "Yangi ish" in (s.get("caption") or "")]
        assert note, "admin faylni xabarnoma bilan olishi kerak"
        assert note[0]["file"] == g.file_id and f"#{g.id}" in note[0]["caption"]
        assert f"rt:{g.id}:5" in tg.buttons("2001")                 # foydalanuvchidan baho so'raldi
    run(go())


def test_high_rating_is_saved_once_and_reported():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001")
        async with dbm.Session() as db:
            gid = await dbm.add_generation(db, "2001", "🖥️ Taqdimot (Slayd)", "Fotosintez", "F1", price=3000)
            await db.commit()
        await send(tg, cb("2001", f"rt:{gid}:5"))
        assert (await gen(gid)).rating == 5 and "2001" not in works.FEEDBACK
        assert tg.has("2001", "Rahmat") and tg.has(ADMIN, "Baho: 5/5")
        await send(tg, cb("2001", f"rt:{gid}:1"))                   # qayta bosish — o'zgarmaydi
        assert (await gen(gid)).rating == 5
        await send(tg, cb("2002", f"rt:{gid}:1"))                   # boshqa foydalanuvchining ishi
        assert (await gen(gid)).rating == 5
        await send(tg, cb("2001", "rt:x:9"), cb("2001", f"rt:{gid}:7"))   # yaroqsiz — jim
    run(go())


def test_low_rating_asks_what_was_wrong_and_sends_comment_with_file():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001")
        async with dbm.Session() as db:
            gid = await dbm.add_generation(db, "2001", "💼 Professional slayd", "Amir Temur", "F9")
            await db.commit()
        await send(tg, cb("2001", f"rt:{gid}:2"))
        assert works.FEEDBACK["2001"] == gid and tg.has("2001", "Nima yoqmadi")
        low = [s for s in tg.sent if s["chat"] == ADMIN and s["kind"] == "sendDocument"]
        assert low and low[-1]["file"] == "F9"                       # past baho — fayli bilan
        await send(tg, msg("2001", "Rasmlar mavzuga mos emas <b>"))
        g = await gen(gid)
        assert g.feedback == "Rasmlar mavzuga mos emas <b>" and "2001" not in works.FEEDBACK
        assert tg.has(ADMIN, "Rasmlar mavzuga mos emas &lt;b&gt;")
    run(go())


def test_skip_and_menu_button_end_the_comment_wait():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        async with dbm.Session() as db:
            g1 = await dbm.add_generation(db, "2001", "🖥️ Taqdimot (Slayd)", "A", "F1")
            g2 = await dbm.add_generation(db, "2001", "🖥️ Taqdimot (Slayd)", "B", "F2")
            await db.commit()
        await send(tg, cb("2001", f"rt:{g1}:3"), cb("2001", f"rt:skip:{g1}"))
        assert "2001" not in works.FEEDBACK
        await send(tg, cb("2001", f"rt:{g2}:1"), msg("2001", "🪙 Balans"))
        assert "2001" not in works.FEEDBACK and (await gen(g2)).feedback == ""
    run(go())


def test_admin_works_section_filters_pages_and_opens_file():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001", name="Nazar Abdumajidov", username="nazar_a")
        await add_user("2002", name="Vali")
        async with dbm.Session() as db:
            ids = []
            for i in range(10):
                ids.append(await dbm.add_generation(db, "2001", "🖥️ Taqdimot (Slayd)", f"Mavzu {i}", f"F{i}", price=3000))
            pro = await dbm.add_generation(db, "2002", "💼 Professional slayd", "Pro mavzu", "FP", price=15000)
            await db.commit()
        await send(tg, cb("2001", f"rt:{ids[0]}:2", frm=user(2001, "Nazar", "Abdumajidov", "nazar_a")),
                   cb("2002", f"rt:{pro}:5", frm=user(2002, "Vali", "", "vali")))
        tg.clear()
        await send(tg, msg(ADMIN, "🗂 So'nggi ishlar"))
        t = tg.last(ADMIN)["text"]
        assert f"#{pro}" in t and "Nazar Abdumajidov" in t and "⭐ 5.0" in t and "⭐ 2.0" in t
        assert f"adm:wf:{pro}" in tg.buttons(ADMIN) and "adm:wk:1:a" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, "adm:wk:0:l"))                     # faqat past baholar
        e = tg.last(ADMIN, "edit")
        assert f"#{ids[0]}" in e["text"] and f"#{pro}" not in e["text"]
        await send(tg, cb(ADMIN, "adm:wk:0:r"))
        assert f"#{pro}" in tg.last(ADMIN, "edit")["text"] and "Mavzu 3" not in tg.last(ADMIN, "edit")["text"]
        await send(tg, cb(ADMIN, "adm:wk:0:u2002"))
        assert "Mavzu" not in tg.last(ADMIN, "edit")["text"].replace("Pro mavzu", "")
        await send(tg, cb(ADMIN, f"adm:wf:{ids[0]}"))
        f = tg.last(ADMIN, "sendDocument")
        assert f["file"] == "F0" and "⭐⭐" in f["caption"] and "adm:card:2001" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, "adm:card:2001"))
        assert "adm:wk:0:u2001" in tg.buttons(ADMIN)                 # foydalanuvchi kartasida «Ishlari»
        await send(tg, cb("2002", "adm:wk:0:a"), cb("2002", f"adm:wf:{ids[0]}"))   # admin emas
        assert not [s for s in tg.sent if s["chat"] == "2002" and s["kind"] in ("edit", "sendDocument")]
    run(go())


def test_old_database_gets_new_generation_columns():
    async def go():
        from sqlalchemy import text
        async with dbm.engine.begin() as conn:
            for col in ("price", "rating", "feedback"):
                await conn.execute(text(f"ALTER TABLE generations DROP COLUMN {col}"))
        await dbm.init_db()
        async with dbm.Session() as db:
            gid = await dbm.add_generation(db, "2001", "k", "t", "F", price=5)
            await db.commit()
        assert (await gen(gid)).price == 5
    run(go())


def test_dm_confirm_buttons_are_removed_after_sending():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001")
        await send(tg, cb(ADMIN, "adm:dm:to:2001"), msg(ADMIN, "Salom"))
        assert "adm:dm:send" in tg.buttons(ADMIN)
        before = len(tg.sent)
        await send(tg, cb(ADMIN, "adm:dm:send"))
        assert any(s["kind"] == "copy" for s in tg.sent[before:])
        mk = [s for s in tg.sent[before:] if s["kind"] == "markup"]
        assert mk and mk[0]["reply_markup"] == {"inline_keyboard": []}
        assert admin.DM.get(ADMIN) is None
    run(go())


def test_text_for_another_pending_input_is_not_taken_as_a_comment():
    from bot import handler

    async def go():
        tg = StrictTG()
        await add_user("2001")
        async with dbm.Session() as db:
            gid = await dbm.add_generation(db, "2001", "🖥️ Taqdimot (Slayd)", "A", "F1")
            await db.commit()
        await send(tg, cb("2001", f"rt:{gid}:2"))
        handler.JOB["2001"] = {"step": "titul_edit"}                 # eski «Titul tahriri» tugmasi bosildi
        await send(tg, msg("2001", "OTM: TDIU"))
        assert (await gen(gid)).feedback == "" and "2001" not in works.FEEDBACK
        assert tg.has("2001", "Titul ma'lumotlari saqlandi")
    run(go())
