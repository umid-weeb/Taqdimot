"""E2E: botni haqiqiy `handle_update` orqali, qat'iy soxta Telegram (tests/fakes.py) bilan haydaymiz.

Baza — vaqtinchalik SQLite (conftest.py). AI, manba qidiruvi va rasm tarmog'i soxta; .pptx yig'ish,
narx/balans, oqim holati, admin panel va xabarnomalar — haqiqiy kod.
Admin: 1000 (conftest). Foydalanuvchilar: 2001, 2002, ...
"""
import asyncio
import io
import json
from pathlib import Path

import pytest

from bot import admin, ai, db as dbm, events, gallery, handler, menusync, payments, pricing, quiz, refs, settings, slides, works
from tests.fakes import StrictTG, cb, msg, user

ADMIN = "1000"
DECK = json.loads((Path(__file__).parent / "decks" / "oddiy-raqamli_iqtisodiyot.json").read_text())
QUIZ_ITEMS = [{"q": f"Savol {i}?", "correct": "To'g'ri", "wrong": ["Xato1", "Xato2", "Xato3"]} for i in range(1, 31)]


# ------------------------------------------------------------------ muhit
@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    async def reset():
        async with dbm.engine.begin() as conn:
            await conn.run_sync(dbm.Base.metadata.drop_all)
        await dbm.init_db()
    asyncio.run(reset())
    for d in (handler.FLOW, handler.JOB, handler.TGEN, handler.UPLOAD, handler.PENDING_REF, admin.PENDING, payments.PAY,
              admin.BC_DRAFT, admin.DM, admin.DM_EDIT, menusync.FRESH, works.FEEDBACK, gallery._FILE_IDS, quiz.group_states, quiz.solo_states, quiz.poll_map, dbm._SEEN_CHATS):
        d.clear()
    admin.BC_RUNNING["on"] = False
    settings.invalidate()
    pricing.invalidate()
    monkeypatch.setattr(quiz, "TESTS_DIR", str(tmp_path))
    monkeypatch.setattr(quiz.random, "shuffle", lambda x: None)
    monkeypatch.setattr(ai, "has_any_key", lambda: True)
    monkeypatch.setattr(ai, "configured_names", lambda: ["gemini"])

    async def fake_search(queries, topic, lang, need, since):
        return [refs.Source(kind="book", title="Raqamli iqtisodiyot asoslari", year=2021,
                            authors=["Abdullayev A."], venue="Fan")]
    monkeypatch.setattr(refs, "search", fake_search)

    async def fake_complete(system, user_text, **k):
        return QUIZ_ITEMS
    monkeypatch.setattr(ai, "complete", fake_complete)
    yield tmp_path


def run(coro):
    return asyncio.run(coro)


async def send(tg, *updates):
    for u in updates:
        await handler.handle_update(tg, u)
    await events.drain()
    while admin._BC_TASKS:
        await asyncio.gather(*list(admin._BC_TASKS), return_exceptions=True)
    await events.drain()
    assert not tg.errors, "Telegram rad etgan bo'lardi:\n" + "\n".join(tg.errors)


async def add_user(chat_id, balance=0, name="Ali Valiyev", phone="+998901112233", **kw):
    async with dbm.Session() as db:
        db.add(dbm.User(chat_id=str(chat_id), tg_user_id=str(chat_id), name=name, phone=phone, balance=balance, **kw))
        await db.commit()


async def balance(chat_id):
    async with dbm.Session() as db:
        return await pricing._balance(db, str(chat_id))


async def set_cfg(key, value):
    async with dbm.Session() as db:
        await settings.set_value(db, key, value)


def stub_deck(monkeypatch, captured=None):
    async def fake_generate(topic, *, slide_count=8, language="o'zbek", extra="", with_images=True, progress=None,
                            tier=""):
        if captured is not None:
            captured.update({"topic": topic, "n": slide_count, "source": ai.SOURCE.get(), "tier": tier})
        d = json.loads(json.dumps(DECK))
        d["topic_en"] = "Digital economy"
        return d
    monkeypatch.setattr(slides, "generate", fake_generate)


# ------------------------------------------------------------------ ro'yxatdan o'tish + referal
def test_signup_with_referral_pays_both_and_notifies_admin():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await set_cfg("ref:bonus", "700")
        await send(tg, msg("2002", "/start ref2001", frm=user(2002, "Vali", "<Karimov>", "vali")))
        assert tg.has("2002", "telefon raqamingizni")
        contact = msg("2002", frm=user(2002, "Vali", "<Karimov>", "vali"),
                      contact={"phone_number": "+998901234567", "user_id": 2002})
        await send(tg, contact)
        assert await balance("2001") == 700 and await balance("2002") == 300
        assert tg.has("2001", "+700")
        assert any("Yangi foydalanuvchi" in t and "&lt;Karimov&gt;" in t for t in tg.texts(ADMIN))
        # ikkinchi marta kontakt — bonus takrorlanmaydi
        await send(tg, msg("2002", "/start ref2001"), contact)
        assert await balance("2001") == 700
    run(go())


def test_referral_disabled_pays_nothing():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await set_cfg("ref:enabled", "off")
        await send(tg, msg("2002", "/start ref2001"),
                   msg("2002", contact={"phone_number": "+998900000000", "user_id": 2002}))
        assert await balance("2001") == 0 and await balance("2002") == 0
    run(go())


# ------------------------------------------------------------------ taqdimot: to'liq oqim
def test_slides_topic_flow_end_to_end(monkeypatch):
    captured, built = {}, {}
    stub_deck(monkeypatch, captured)
    from bot import pptx_build
    real_build = pptx_build.build

    def spy_build(deck, bundle_id=None, **kw):
        built["deck"] = deck
        return real_build(deck, bundle_id, **kw)
    monkeypatch.setattr(pptx_build, "build", spy_build)

    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"))
        assert {"wz:src:topic", "wz:src:file"} <= set(tg.buttons("2001"))
        assert tg.has("2001", "3 000 so'm")
        await send(tg, cb("2001", "wz:src:topic"), msg("2001", "Raqamli iqtisodiyot"))
        assert "wz:name:tg" in tg.buttons("2001")           # Telegram ismi tugmada
        await send(tg, msg("2001", "Ibroximjon Isroilov"))
        await send(tg, msg("2001", "50"))                    # chegaradan tashqari — qayta so'raladi
        assert tg.has("2001", "5 dan 20 gacha")
        assert handler.FLOW["2001"]["step"] == "count"
        await send(tg, msg("2001", "7"))
        assert "dz:mode:auto" in tg.buttons("2001")
        await send(tg, cb("2001", "dz:mode:auto"))
        doc = tg.last("2001", "document")
        assert doc["filename"].endswith(".pptx") and doc["data"][:2] == b"PK"
        assert captured == {"topic": "Raqamli iqtisodiyot", "n": 7, "source": "", "tier": ""}
        deck = built["deck"]
        assert deck["author"] == "Ibroximjon Isroilov"
        ref = [s for s in deck["slides"] if s.get("references")]
        assert ref and "Raqamli iqtisodiyot asoslari" in ref[0]["elements"][1]["text"]
        assert deck["slides"][-1]["layout"] == "closing"      # adabiyotlar yakuniy slayddan oldin
        assert deck["slides"][1].get("outline")               # 2-slayd — «Reja»
        assert deck["slides"][1]["elements"][0]["text"] == "Reja"
        assert await balance("2001") == 2000
        note = [t for t in tg.texts(ADMIN) if "Yangi ish" in t]
        assert note and "Raqamli iqtisodiyot" in note[0] and "3 000" in note[0] and "Isroilov" in note[0]
        assert "2001" not in handler.FLOW
    run(go())


def test_slides_max_is_admin_controlled(monkeypatch):
    stub_deck(monkeypatch)

    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        # admin chegarani panel orqali 12 ga tushiradi
        i = next(i for i, s in enumerate(settings.SPECS) if s.key == "max:slides:taqdimot")
        await send(tg, cb(ADMIN, f"adm:cfg:e:{i}"), msg(ADMIN, "12"))
        assert tg.has(ADMIN, "12")
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"), cb("2001", "wz:src:topic"), msg("2001", "Tarix"),
                   cb("2001", "wz:name:skip"), msg("2001", "15"))
        assert tg.has("2001", "5 dan 12 gacha")
        assert "wz:n:12" in tg.buttons("2001")
    run(go())


def test_not_enough_money_stops_before_ai(monkeypatch):
    called = []

    async def gen(*a, **k):
        called.append(1)
        return DECK
    monkeypatch.setattr(slides, "generate", gen)

    async def go():
        tg = StrictTG()
        await add_user("2001", 100)
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"), cb("2001", "wz:src:topic"), msg("2001", "Tarix fani"),
                   cb("2001", "wz:name:skip"), cb("2001", "wz:n:10"), cb("2001", "dz:mode:auto"))
        assert called == [] and await balance("2001") == 100
        assert tg.has("2001", "Mablag' yetarli emas") and tg.has("2001", "@admin")
    run(go())


def test_generation_failure_refunds_and_notifies(monkeypatch):
    async def boom(*a, **k):
        raise ai.ProviderError("429 hammasi band")
    monkeypatch.setattr(slides, "generate", boom)

    async def go():
        tg = StrictTG()
        await add_user("2001", 3000)
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"), cb("2001", "wz:src:topic"), msg("2001", "Tarix fani"),
                   cb("2001", "wz:name:skip"), cb("2001", "wz:n:10"), cb("2001", "dz:mode:auto"))
        assert await balance("2001") == 3000
        assert any("Pul qaytarildi" in t for t in tg.texts(ADMIN))
        assert any("Texnik xato" in t for t in tg.texts(ADMIN))
        assert not any("429" in t for t in tg.texts("2001"))    # mijoz xom xatoni ko'rmaydi
    run(go())


# ------------------------------------------------------------------ .docx manba
def _docx(lines):
    from docx import Document
    d = Document()
    for ln in lines:
        d.add_paragraph(ln)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_docx_source_for_slides(monkeypatch):
    captured = {}
    stub_deck(monkeypatch, captured)

    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        tg.files["FILE1"] = _docx(["Samarqand me'morchiligi"] + ["Registon maydoni XV asrda qurilgan. " * 10])
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"), cb("2001", "wz:src:file"))
        await send(tg, msg("2001", document={"file_id": "FILE1", "file_name": "maruza.docx", "file_size": 5000}))
        assert tg.has("2001", "Samarqand me'morchiligi")
        await send(tg, cb("2001", "wz:name:skip"), cb("2001", "wz:n:5"), cb("2001", "dz:mode:auto"))
        assert captured["topic"] == "Samarqand me'morchiligi"
        assert "Registon" in captured["source"]
        assert ai.SOURCE.get() == ""                         # manba keyingi so'rovlarga oqib o'tmaydi
        assert any("maruza.docx" in t for t in tg.texts(ADMIN))
    run(go())


def test_docx_bad_file_keeps_waiting():
    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        tg.files["BAD"] = b"not a docx"
        await send(tg, msg("2001", "🧩 Krosvord"), cb("2001", "wz:src:file"))
        await send(tg, msg("2001", document={"file_id": "BAD", "file_name": "x.docx", "file_size": 10}))
        assert tg.has("2001", "buzilgan")
        await send(tg, msg("2001", document={"file_id": "BAD", "file_name": "x.pdf", "file_size": 10}))
        assert tg.has("2001", "Faqat <b>.docx</b>")
        await send(tg, msg("2001", document={"file_id": "BAD", "file_name": "x.docx", "file_size": 99_000_000}))
        assert tg.has("2001", "juda katta")
        assert handler.FLOW["2001"]["step"] == "file"
    run(go())


def test_krosvord_docx_source_reaches_ai_prompt(monkeypatch):
    prompts = []

    async def fake_complete(system, user_text, **k):
        prompts.append(user_text + ai.SOURCE.get())         # haqiqiy complete manbani shu yerda qo'shadi
        return [{"word": w, "clue": f"ta'rif {i}"} for i, w in enumerate(
            ["KITOB", "TARIX", "OSMON", "DARYO", "BOTIR", "KOMIL", "SAMARQAND", "BUXORO", "TOSHKENT", "XIVA"])]
    monkeypatch.setattr(ai, "complete", fake_complete)

    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        tg.files["F"] = _docx(["O'zbekiston shaharlari"] + ["Samarqand va Buxoro qadimiy shaharlar. " * 10])
        await send(tg, msg("2001", "🧩 Krosvord"), cb("2001", "wz:src:file"),
                   msg("2001", document={"file_id": "F", "file_name": "shahar.docx", "file_size": 4000}))
        await send(tg, msg("2001", "8"))
        assert "Buxoro qadimiy" in prompts[0] and "aniq" not in prompts[0][:5]
        photos = [s for s in tg.sent if s["kind"] == "photo" and s["chat"] == "2001"]
        assert len(photos) == 2 and await balance("2001") == 4000
    run(go())


# ------------------------------------------------------------------ quiz
def test_quiz_create_is_paid_and_notifies_where():
    async def go():
        tg = StrictTG()
        await add_user("2001", 1500)
        await send(tg, msg("2001", "🧠 Quiz / Test"))
        assert tg.has("2001", "1 000 so'm")
        await send(tg, cb("2001", "quizmenu:create"), cb("2001", "wz:src:topic"), msg("2001", "Biologiya"),
                   msg("2001", "6"))
        assert await balance("2001") == 500
        assert "2001" in quiz.solo_states and len(quiz.solo_states["2001"]["questions"]) == 6
        note = [t for t in tg.texts(ADMIN) if "Quiz boshlandi" in t]
        assert note and "bot (shaxsiy chat)" in note[0] and "Biologiya" in note[0]
        assert quiz.list_test_files() == []                  # shaxsiy test bankka tushmaydi
    run(go())


def test_quiz_price_zero_makes_it_free():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await send(tg, cb(ADMIN, "adm:price:set:tool:quiz"), msg(ADMIN, "0"))
        await send(tg, msg("2001", "🧠 Quiz / Test"), cb("2001", "quizmenu:create"), cb("2001", "wz:src:topic"),
                   msg("2001", "Kimyo"), cb("2001", "wz:n:5"))
        assert "2001" in quiz.solo_states and await balance("2001") == 0
    run(go())


def test_group_quiz_start_records_group_and_notifies(tmp_path):
    (tmp_path / "tarix.txt").write_text("".join(
        f"Savol {i}?\n+To'g'ri\n=Xato1\n=Xato2\n=Xato3\n\n" for i in range(5)), encoding="utf-8")

    async def go():
        tg = StrictTG()
        g = "-100777"
        await send(tg, msg(g, "/start_test", chat_type="supergroup", title="11-B <sinf>", frm=user(2005, "Ustoz")))
        assert "group:tarix.txt" in tg.buttons(g)
        await send(tg, cb(g, "group:tarix.txt", chat_type="supergroup", title="11-B <sinf>", frm=user(2005, "Ustoz")))
        assert g in quiz.group_states
        note = [t for t in tg.texts(ADMIN) if "Quiz boshlandi" in t]
        assert note and "guruh «11-B &lt;sinf&gt;»" in note[0] and "Ustoz" in note[0] and "tarix" in note[0]
        async with dbm.Session() as db:
            row = await db.get(dbm.Chat, g)
            assert row.is_active and row.quizzes == 1
    run(go())


def test_quiz_start_event_can_be_turned_off():
    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await set_cfg("ev:quiz_start", "off")
        await send(tg, cb("2001", "quizmenu:create"), cb("2001", "wz:src:topic"), msg("2001", "Fizika"),
                   cb("2001", "wz:n:5"))
        assert "2001" in quiz.solo_states
        assert not any("Quiz boshlandi" in t for t in tg.texts(ADMIN))
        assert any("Yangi ish" in t for t in tg.texts(ADMIN))  # boshqa hodisalar baribir keladi
    run(go())


def test_log_chat_receives_events_instead_of_admins():
    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await set_cfg("ev:log_chat", "-100555")
        await send(tg, cb("2001", "quizmenu:create"), cb("2001", "wz:src:topic"), msg("2001", "Fizika"),
                   cb("2001", "wz:n:5"))
        assert any("Quiz boshlandi" in t for t in tg.texts("-100555"))
        assert not any("Quiz boshlandi" in t for t in tg.texts(ADMIN))
    run(go())


# ------------------------------------------------------------------ guruhlar + reklama
def _member_update(chat_id, status, title="Guruh"):
    return {"update_id": 1, "my_chat_member": {"chat": {"id": int(chat_id), "type": "supergroup", "title": title},
                                               "from": user(2009, "Qo'shgan"),
                                               "new_chat_member": {"status": status, "user": {"id": 1}}}}


def test_bot_added_and_kicked_from_group():
    async def go():
        tg = StrictTG()
        await send(tg, _member_update("-1001", "administrator", "Fizika guruhi"))
        async with dbm.Session() as db:
            assert (await db.get(dbm.Chat, "-1001")).is_active
        assert any("guruhga qo'shildi" in t and "Fizika guruhi" in t for t in tg.texts(ADMIN))
        await send(tg, _member_update("-1001", "kicked", "Fizika guruhi"))
        async with dbm.Session() as db:
            assert not (await db.get(dbm.Chat, "-1001")).is_active
    run(go())


def test_supergroup_migration_moves_chat():
    async def go():
        tg = StrictTG()
        await send(tg, msg("-50", "salom", chat_type="group", title="Eski"))
        await send(tg, msg("-50", chat_type="group", title="Eski", migrate_to_chat_id=-100050))
        async with dbm.Session() as db:
            assert not (await db.get(dbm.Chat, "-50")).is_active
            assert (await db.get(dbm.Chat, "-100050")).is_active
    run(go())


def test_broadcast_to_everyone_in_background():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await add_user("2002", is_blocked=True)
        await add_user("2003")
        await send(tg, _member_update("-1001", "member"), _member_update("-1002", "member"))
        tg.fail_for["-1002"] = {"ok": False, "error_code": 403, "description": "Forbidden: bot was kicked"}
        tg.fail_for["2003"] = {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}
        await send(tg, msg(ADMIN, "📨 Reklama yuborish"), cb(ADMIN, "adm:bc:tpl:0"))
        assert {"adm:bc:to:users", "adm:bc:to:groups", "adm:bc:to:all"} <= set(tg.buttons(ADMIN))
        await send(tg, cb(ADMIN, "adm:bc:to:groups"))
        assert handler.admin.BC_DRAFT[ADMIN]["target"] == "groups"
        await send(tg, cb(ADMIN, "adm:bc:to:all"))
        assert handler.admin.BC_DRAFT[ADMIN]["target"] == "all"
        await send(tg, cb(ADMIN, "adm:bc:send"))
        assert tg.has(ADMIN, "Tasdiqlang") and "adm:bc:go" in tg.buttons(ADMIN)
        assert not any(s["chat"] == "2001" and "kanalimizga" in (s.get("text") or "") for s in tg.sent)
        await send(tg, cb(ADMIN, "adm:bc:go"))
        got = {s["chat"] for s in tg.sent if "kanalimizga" in (s.get("text") or "") and not s.get("failed")}
        assert "2001" in got and "-1001" in got and "2002" not in got
        assert tg.has(ADMIN, "Reklama yakunlandi")
        async with dbm.Session() as db:
            assert not (await db.get(dbm.Chat, "-1002")).is_active
            u3 = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == "2003"))).first()
            assert u3.is_stopped
    run(go())


def test_broadcast_copy_any_message_to_groups():
    async def go():
        tg = StrictTG()
        await send(tg, _member_update("-1001", "member"))
        await send(tg, cb(ADMIN, "adm:bc:target:groups"), cb(ADMIN, "adm:bc:tpl:4"), cb(ADMIN, "adm:bc:copy"))
        photo = msg(ADMIN, "", photo=[{"file_id": "P1"}], caption="Aksiya!")
        await send(tg, photo)
        assert tg.has(ADMIN, "Xabar qabul qilindi")
        await send(tg, cb(ADMIN, "adm:bc:send"), cb(ADMIN, "adm:bc:go"))
        copies = [s for s in tg.sent if s["kind"] == "copy"]
        assert [c["chat"] for c in copies] == ["-1001"]
        assert copies[0]["src"] == (ADMIN, photo["message"]["message_id"])
    run(go())


def test_non_admin_cannot_use_admin_callbacks():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await send(tg, cb("2001", "adm:bc:go"), cb("2001", "adm:topup:2001"), cb("2001", "adm:blk:2001"))
        assert "2001" not in admin.PENDING
        async with dbm.Session() as db:
            assert not await dbm.is_blocked(db, "2001")
    run(go())


# ------------------------------------------------------------------ admin boshqaruvi
def test_block_and_unblock_user():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0, name="<script>Ali")
        await send(tg, msg(ADMIN, "🔎 Foydalanuvchi qidirish"), msg(ADMIN, "2001"))
        assert "adm:blk:2001" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, "adm:blk:2001"))
        tg.clear()
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"))
        assert tg.has("2001", "bloklangan") and "2001" not in handler.FLOW
        await send(tg, cb("2001", "wz:src:topic"))
        assert any(s["kind"] == "answer" and s["alert"] and "bloklangan" in s["text"] for s in tg.sent)
        await send(tg, cb(ADMIN, "adm:unblk:2001"), msg("2001", "🖥️ Taqdimot (Slayd)"))
        assert "2001" in handler.FLOW
    run(go())


def test_owner_cannot_be_blocked():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN, 0)
        await send(tg, cb(ADMIN, f"adm:blk:{ADMIN}"))
        async with dbm.Session() as db:
            assert not await dbm.is_blocked(db, ADMIN)
    run(go())


def test_service_switch_off_hides_service():
    async def go():
        tg = StrictTG()
        await add_user("2001", 9000)
        i = next(i for i, s in enumerate(settings.SPECS) if s.key == "svc:tool:krosvord")
        await send(tg, cb(ADMIN, f"adm:cfg:t:{i}"))
        await send(tg, msg("2001", "🧩 Krosvord"))
        assert tg.has("2001", "vaqtincha o'chirilgan") and "2001" not in handler.FLOW
    run(go())


def test_topup_notifies_and_logs():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await send(tg, cb(ADMIN, "adm:topup:2001"), msg(ADMIN, "10 000"))
        assert await balance("2001") == 10000
        assert tg.has("2001", "to'ldirildi")
        assert any("Balans o'zgartirildi" in t for t in tg.texts(ADMIN))
        await send(tg, cb(ADMIN, "adm:led:2001"))
        assert tg.has(ADMIN, "to'ldirildi")
    run(go())


@pytest.mark.parametrize("section", [label for label, _ in admin.NAV])
def test_every_admin_section_renders(section, monkeypatch):
    """Har bir admin bo'limi ochiladi va Telegram qabul qiladigan HTML/klaviatura qaytaradi."""
    async def go():
        tg = StrictTG()
        await add_user("2001", 2500, name="Ism <b")
        await add_user("2002", 0, referred_by="2001")
        await send(tg, _member_update("-1001", "member", "Guruh & <do'stlar>"))
        await send(tg, msg(ADMIN, section))
        assert [s for s in tg.sent if s["chat"] == ADMIN]
    run(go())


def test_settings_edit_rejects_bad_value_and_keeps_old():
    async def go():
        tg = StrictTG()
        i = next(i for i, s in enumerate(settings.SPECS) if s.key == "ref:bonus")
        await send(tg, cb(ADMIN, f"adm:cfg:e:{i}"), msg(ADMIN, "-5"))
        assert tg.has(ADMIN, "dan") and tg.has(ADMIN, "❌")
        async with dbm.Session() as db:
            assert await settings.get(db, "ref:bonus") == 500
    run(go())


# ------------------------------------------------------------------ oqim chekkalari
def test_nav_button_mid_flow_cancels_it():
    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await send(tg, msg("2001", "🧩 Krosvord"), cb("2001", "wz:src:topic"))
        await send(tg, msg("2001", "🪙 Balans"))
        assert "2001" not in handler.FLOW and tg.has("2001", "Balans")
    run(go())


def test_stale_wizard_button_alerts():
    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await send(tg, cb("2001", "wz:n:5"))
        assert any(s["kind"] == "answer" and s["alert"] for s in tg.sent)
    run(go())


def test_bad_name_and_topic_are_reasked():
    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await send(tg, msg("2001", "💼 Professional slayd"), cb("2001", "wz:src:topic"), msg("2001", "ab"))
        assert handler.FLOW["2001"]["step"] == "topic"
        await send(tg, msg("2001", "Iqtisodiyot"), msg("2001", "12"))
        assert handler.FLOW["2001"]["step"] == "name" and tg.has("2001", "Ism-familiya")
        await send(tg, msg("2001", "Ali Valiyev"))
        assert handler.FLOW["2001"]["author"] == "Ali Valiyev" and handler.FLOW["2001"]["step"] == "count"
    run(go())


def test_document_service_asks_pages_then_titul(monkeypatch):
    seen = {}

    async def fake_docs(key, topic, lang="uz", info=None, progress=None, size=None):
        seen.update({"key": key, "topic": topic, "size": size, "info": info})
        return [(b"PK fake", "referat.docx", "✅ <b>Referat</b>")]
    monkeypatch.setattr(handler.docs, "generate", fake_docs)

    async def go():
        tg = StrictTG()
        await add_user("2001", 9000)
        await send(tg, msg("2001", "🗒️ Referat"), cb("2001", "wz:src:topic"), msg("2001", "Orol dengizi"))
        assert tg.has("2001", "<b>bet</b>")
        await send(tg, msg("2001", "15"))
        assert "titul:skip" in tg.buttons("2001")
        await send(tg, cb("2001", "titul:skip"))
        assert seen == {"key": "doc:referat", "topic": "Orol dengizi", "size": 15, "info": {}}
        assert await balance("2001") == 2000
    run(go())


def test_html_in_user_name_is_escaped_on_user_pages():
    """Ism foydalanuvchidan keladi: `<` escape qilinmasa Telegram 400 qaytaradi va sahifa umuman chiqmaydi."""
    async def go():
        tg = StrictTG()
        await add_user("2003", 100)
        frm = user("2003", first="Ali <b", last="& Co")   # Telegram profil ismi bazadagi ismni yangilaydi
        await send(tg, msg("2003", "/mystats", frm=frm), cb("2003", "set:lang:uz", frm=frm))
        assert tg.has("2003", "Ali &lt;b &amp; Co")
        assert sum("Ali &lt;b &amp; Co" in t for t in tg.texts("2003")) >= 2
    run(go())


# ------------------------------------------------------------------ dushman matn: har bir maydonda `<` va `&`
H = "C++ <vector> & STL"


def test_hostile_text_in_slides_topic_author_and_ai_title(monkeypatch):
    """O'quvchi mavzusi `C++ <vector> & STL` — oddiy holat. To'lovdan keyingi caption rad etilsa, fayl yetmaydi."""
    async def fake_generate(topic, **k):
        d = json.loads(json.dumps(DECK))
        d["title"] = topic + " " + "& <i>" * 400           # AI sarlavhasi uzun va HTML belgili
        d["topic_en"] = "STL"
        return d
    monkeypatch.setattr(slides, "generate", fake_generate)

    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"), cb("2001", "wz:src:topic"), msg("2001", H),
                   msg("2001", "Ali <b>Vali & Co"), msg("2001", "5"), cb("2001", "dz:mode:auto"))
        doc = tg.last("2001", "document")
        assert doc["data"][:2] == b"PK" and len(doc["caption"]) <= 1024
        assert await balance("2001") == 2000                   # yetkazildi — pul qaytarilmadi
        assert any("Yangi ish" in t and "C++ &lt;vector&gt; &amp; STL" in t for t in tg.texts(ADMIN))
    run(go())


def test_hostile_text_in_docx_name_and_guessed_topic(monkeypatch):
    stub_deck(monkeypatch)

    async def go():
        tg = StrictTG()
        await add_user("2001", 5000)
        tg.files["F"] = _docx([H] + ["Shablonlar va konteynerlar haqida matn. " * 10])
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"), cb("2001", "wz:src:file"),
                   msg("2001", document={"file_id": "F", "file_name": "a<b>&c.docx", "file_size": 4000}))
        assert tg.has("2001", "&lt;vector&gt;")
        await send(tg, cb("2001", "wz:name:skip"), cb("2001", "wz:n:5"), cb("2001", "dz:mode:auto"))
        assert tg.last("2001", "document")["data"][:2] == b"PK"
        assert any("ab&amp;c.docx" in t for t in tg.texts(ADMIN))        # <> olib tashlanadi, & escape
    run(go())


def test_hostile_text_in_quiz_krosvord_and_document(monkeypatch):
    async def fake_docs(key, topic, lang="uz", info=None, progress=None, size=None):
        if progress:
            await progress("bo'limlar…")
        return [(b"PK fake", "referat.docx", f"✅ <b>{events.esc(topic)}</b>\n" + "📄 " + "x" * 2000)]
    monkeypatch.setattr(handler.docs, "generate", fake_docs)

    async def go():
        tg = StrictTG()
        await add_user("2001", 20000)
        await send(tg, msg("2001", "🧠 Quiz / Test"), cb("2001", "quizmenu:create"), cb("2001", "wz:src:topic"),
                   msg("2001", H), msg("2001", "5"))
        assert "2001" in quiz.solo_states
        assert any("Quiz boshlandi" in t and "&lt;vector&gt;" in t for t in tg.texts(ADMIN))
        await send(tg, msg("2001", "/bekor"))
        await send(tg, msg("2001", "🗒️ Referat"), cb("2001", "wz:src:topic"), msg("2001", H),
                   msg("2001", "10"), cb("2001", "titul:skip"))
        doc = tg.last("2001", "document")
        assert doc["filename"] == "referat.docx" and len(doc["caption"]) <= 1024
    run(go())


def test_hostile_text_in_admin_search_and_settings():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0, name="Ali")
        await send(tg, msg(ADMIN, "🔎 Foydalanuvchi qidirish"), msg(ADMIN, H))
        i = next(i for i, s in enumerate(settings.SPECS) if s.key == "misc:topup_contact")
        await send(tg, cb(ADMIN, f"adm:cfg:e:{i}"), msg(ADMIN, "@a <b> & c"))
        await send(tg, msg("2001", "🪙 Balans"))
        assert tg.has("2001", "@a &lt;b&gt; &amp; c")
    run(go())


def test_clip_never_breaks_html():
    import re as _re
    s = "✅ <b>" + events.esc("A & <B> " * 300) + "</b>"
    out = events.clip(s, 1024)
    assert len(out) <= 1024 and "<" not in out and not _re.search(r"&(?!amp;|lt;|gt;)", out)
    assert events.clip("<b>qisqa</b>", 1024) == "<b>qisqa</b>"
