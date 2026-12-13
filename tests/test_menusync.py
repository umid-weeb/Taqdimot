"""Har yangilanishdan keyin menyu foydalanuvchilarda o'zi yangilanadi (/start shart emas) va admin
bitta foydalanuvchiga xabar yubora oladi (egasi talabi, 2026-12-14).

  • piggyback: eskirgan foydalanuvchiga yangi menyu botning keyingi oddiy javobiga ilinadi — qo'shimcha xabar yo'q;
  • rollout: deploydan keyin faol, eskirgan foydalanuvchilarga ovozsiz, sekin (≈15/s), qayta boshlansa davom etadi;
  • admin: «✉️ Foydalanuvchiga xabar» — ID/@username -> istalgan xabar -> tasdiq -> copyMessage.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update

from bot import admin, db as dbm, handler, menu, menusync
from tests.fakes import StrictTG, cb, msg
from tests.test_e2e import ADMIN, add_user, env, run, send, set_cfg  # noqa: F401 — env: autouse fixture


def keyboards_to(tg, chat):
    return [s["reply_markup"] for s in tg.sent
            if s["chat"] == str(chat) and (s.get("reply_markup") or {}).get("keyboard")]


async def ver(chat_id):
    async with dbm.Session() as db:
        return (await db.scalars(select(dbm.User.menu_ver).where(dbm.User.chat_id == str(chat_id)))).first()


async def set_ver(chat_id, v):
    async with dbm.Session() as db:
        await db.execute(update(dbm.User).where(dbm.User.chat_id == str(chat_id)).values(menu_ver=v))
        await db.commit()


# ------------------------------------------------------------------ versiya
def test_keyboard_version_follows_the_buttons(monkeypatch):
    v1 = menusync.version_of(menu.main_keyboard(False))
    assert v1.startswith("main:") and menusync.version_of(menu.main_keyboard(True)).startswith("main_a:")
    assert menusync.version_of(admin.panel_keyboard()).startswith("panel:")
    assert menusync.version_of({"inline_keyboard": []}) == "" and menusync.version_of(None) == ""
    assert menusync.version_of({"remove_keyboard": True}) == "none"
    monkeypatch.setattr(menu, "FUNCTIONS", menu.FUNCTIONS + [{"key": "u:new", "label": "🆕 Yangi xizmat"}])
    assert menusync.version_of(menu.main_keyboard(False)) != v1     # tugma qo'shildi -> versiya o'zgardi
    assert menusync.current("main") != v1


# ------------------------------------------------------------------ piggyback (ko'rinmas)
def test_stale_user_gets_the_new_menu_on_the_next_plain_reply_without_extra_message():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await send(tg, msg("2001", "/bekor"))                       # oddiy javob: «Bekor qilindi.»
        assert len([s for s in tg.sent if s["chat"] == "2001"]) == 1   # qo'shimcha xabar yo'q
        kbs = keyboards_to(tg, "2001")
        assert kbs == [menu.main_keyboard(False)]
        assert await ver("2001") == menusync.current("main")
        tg.clear()
        await send(tg, msg("2001", "/bekor"))                       # endi yangi — ilinmaydi
        assert keyboards_to(tg, "2001") == []
    run(go())


def test_after_a_new_release_the_old_version_is_refreshed_again():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await set_ver("2001", "main:eski")
        menusync.FRESH.clear()                                      # yangi jarayon (deploy)
        await send(tg, msg("2001", "/bekor"))
        assert keyboards_to(tg, "2001") == [menu.main_keyboard(False)]
    run(go())


def test_unregistered_blocked_and_group_chats_are_not_touched():
    async def go():
        tg = StrictTG()
        await add_user("2002", phone="")
        await add_user("2003", is_blocked=True)
        await send(tg, msg("2002", "/bekor"), msg("2003", "/bekor"))
        assert keyboards_to(tg, "2002") == [] and keyboards_to(tg, "2003") == []
        await send(tg, msg("-1001", "/bekor", chat_type="supergroup", title="G"))
        assert keyboards_to(tg, "-1001") == []
    run(go())


def test_admin_inside_the_panel_keeps_the_panel_keyboard():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await send(tg, msg(ADMIN, "/admin"))
        assert await ver(ADMIN) == menusync.current("panel")
        tg.clear()
        await send(tg, msg(ADMIN, "/bekor"))
        assert keyboards_to(tg, ADMIN) == []                        # bosh menyu bilan almashtirilmaydi
        await send(tg, msg(ADMIN, admin.BACK_LABEL))
        assert await ver(ADMIN) == menusync.current("main_a")
    run(go())


def test_explicit_menu_send_is_recorded_so_nothing_is_attached_twice():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await send(tg, msg("2001", "/start"))
        assert len(keyboards_to(tg, "2001")) == 1                   # /start o'zi menyu yuboradi — ikkinchisi yo'q
        assert await ver("2001") == menusync.current("main")
    run(go())


# ------------------------------------------------------------------ rollout (deploydan keyin)
async def _seed_rollout():
    old = datetime.now(timezone.utc) - timedelta(days=60)
    for cid in ("3001", "3002", "3003", "3004", "3005"):
        await add_user(cid)                                         # faol, eskirgan
    await add_user("3006", last_seen=old)                           # faol emas
    await add_user("3007", is_stopped=True)
    await add_user("3008", is_blocked=True)
    await add_user("3009", phone="")
    await add_user("3010")
    await set_ver("3010", menusync.current("main"))                 # allaqachon yangi
    await add_user("3011")
    await set_ver("3011", "none")                                   # klaviatura ataylab olingan


def test_rollout_sends_silently_only_to_active_stale_users_and_resumes(monkeypatch):
    async def go():
        sleeps = []

        async def fake_sleep(s):
            sleeps.append(s)
        monkeypatch.setattr(menusync, "_sleep", fake_sleep)
        tg = StrictTG()
        await _seed_rollout()
        tg.fail_for["3005"] = {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}
        stats = await menusync.rollout(tg, delay=0)
        got = [s for s in tg.sent if s["kind"] == "message"]
        assert sorted({s["chat"] for s in got}) == ["3001", "3002", "3003", "3004", "3005"]
        assert all(s.get("disable_notification") for s in got)     # ovozsiz, bildirishnomasiz
        assert all(s["reply_markup"] == menu.main_keyboard(False) for s in got if not s.get("failed"))
        assert stats == {"sent": 4, "gone": 1, "failed": 0}
        assert all(abs(x - 1 / 15) < 1e-9 for x in sleeps[1:]) and len(sleeps) >= 5   # ≈15 ta/soniya
        for cid in ("3001", "3002", "3003", "3004"):
            assert await ver(cid) == menusync.current("main")
        async with dbm.Session() as db:
            assert (await db.get(dbm.User, 5)).is_stopped is True   # 3005 — bloklagan
        tg.clear()
        assert await menusync.rollout(tg, delay=0) == {"sent": 0, "gone": 0, "failed": 0}   # qayta — hech kimga
    run(go())


def test_rollout_can_be_switched_off_and_rate_is_from_settings(monkeypatch):
    async def go():
        sleeps = []

        async def fake_sleep(s):
            sleeps.append(s)
        monkeypatch.setattr(menusync, "_sleep", fake_sleep)
        tg = StrictTG()
        await _seed_rollout()
        await set_cfg("misc:menu_push", False)
        assert await menusync.rollout(tg, delay=0) == {"sent": 0, "gone": 0, "failed": 0}
        assert not tg.sent
        await set_cfg("misc:menu_push", True)
        await set_cfg("misc:menu_push_rate", "5")
        await menusync.rollout(tg, delay=0)
        assert all(abs(x - 0.2) < 1e-9 for x in sleeps[1:])
    run(go())


def test_admin_rollout_gets_the_admin_menu():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await menusync.rollout(tg, delay=0)
        assert keyboards_to(tg, ADMIN) == [menu.main_keyboard(True)]
    run(go())


def test_old_database_gets_menu_ver_column():
    async def go():
        async with dbm.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE users DROP COLUMN menu_ver"))
        await dbm.init_db()
        await add_user("2001")
        assert await ver("2001") == ""
    run(go())


# ------------------------------------------------------------------ admin -> bitta foydalanuvchi
def test_admin_sends_any_message_to_one_user_with_confirmation():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001", username="vali_test")
        await send(tg, msg(ADMIN, "✉️ Foydalanuvchiga xabar"))
        assert admin.PENDING.get(ADMIN) == "dm_to"
        await send(tg, msg(ADMIN, "@nobody"))
        assert tg.has(ADMIN, "Topilmadi") and admin.PENDING.get(ADMIN) == "dm_to"
        await send(tg, msg(ADMIN, "@vali_test"))
        assert admin.PENDING.get(ADMIN) == "dm_msg"
        photo = msg(ADMIN, photo=[{"file_id": "P", "file_unique_id": "PU", "width": 800, "height": 600}],
                    caption="Salom, <b>Ali</b>!")
        await send(tg, photo)
        assert {"adm:dm:send", "adm:dm:cancel"} <= set(tg.buttons(ADMIN))
        assert not [s for s in tg.sent if s["chat"] == "2001"]       # tasdiqsiz yuborilmaydi
        await send(tg, cb(ADMIN, "adm:dm:send"))
        copies = [s for s in tg.sent if s["kind"] == "copy" and s["chat"] == "2001"]
        assert copies and copies[0]["src"] == (ADMIN, photo["message"]["message_id"])
        assert tg.has(ADMIN, "Yetkazildi")
        await send(tg, cb(ADMIN, "adm:dm:send"))                     # ikkinchi bosish — qayta yuborilmaydi
        assert len([s for s in tg.sent if s["kind"] == "copy"]) == 1
    run(go())


def test_dm_to_a_user_who_blocked_the_bot_reports_it():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001")
        tg.fail_for["2001"] = {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}
        await send(tg, cb(ADMIN, "adm:dm:to:2001"))                 # foydalanuvchi kartasidagi tugma
        await send(tg, msg(ADMIN, "Assalomu alaykum"), cb(ADMIN, "adm:dm:send"))
        assert tg.has(ADMIN, "bloklagan")
        async with dbm.Session() as db:
            u = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == "2001"))).first()
            assert u.is_stopped is True
    run(go())


def test_user_card_has_message_button_and_non_admin_cannot_send():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await add_user("2001", username="vali_test")
        await add_user("2002")
        await send(tg, msg(ADMIN, "🔎 Foydalanuvchi qidirish"), msg(ADMIN, "@vali_test"))
        assert "adm:dm:to:2001" in tg.buttons(ADMIN)
        await send(tg, cb("2002", "adm:dm:to:2001"), msg("2002", "spam"), cb("2002", "adm:dm:send"))
        assert not [s for s in tg.sent if s["kind"] == "copy"]
        await send(tg, cb(ADMIN, "adm:dm:to:2001"), msg(ADMIN, "/bekor"))
        assert admin.PENDING.get(ADMIN) is None and ADMIN not in admin.DM
    run(go())


# ------------------------------------------------------------------ eski tugmalar / qidiruv / chidamlilik
def test_old_button_mid_flow_is_not_eaten_as_a_topic_and_opens_its_service():
    async def go():
        tg = StrictTG()
        await add_user("2001", balance=100000)
        await send(tg, msg("2001", menu.label_of("doc:referat")))
        assert handler.FLOW.get("2001")                              # mavzu kutilmoqda
        await send(tg, msg("2001", "💰 Balans"))                      # eski versiyadagi tugma
        assert not handler.FLOW.get("2001")
        assert tg.has("2001", "Balans")
        for old, key in menu.LEGACY.items():
            assert menu.key_for_label(old) == key and handler._is_nav(old)
        assert set(menu.LEGACY).isdisjoint({it["label"] for it in menu.FUNCTIONS})
    run(go())


def test_admin_old_panel_buttons_still_work():
    async def go():
        tg = StrictTG()
        await add_user(ADMIN)
        await send(tg, msg(ADMIN, "🛠 Admin panel"))
        assert await ver(ADMIN) == menusync.current("panel")
        await send(tg, msg(ADMIN, "🔍 Foydalanuvchi qidirish"))
        assert admin.PENDING.get(ADMIN) == "search"
        await send(tg, msg(ADMIN, "⬅️ Bosh menyu"))
        assert await ver(ADMIN) == menusync.current("main_a")
    run(go())


def test_search_finds_non_ascii_names_case_insensitively():
    async def go():
        await add_user("2001", name="Алишер Каримов")
        await add_user("2002", name="O'G'ILOY Ёқубова")
        async with dbm.Session() as db:
            assert (await dbm.user_by_query(db, "алишер каримов")).chat_id == "2001"
            assert (await dbm.user_by_query(db, "o'g'iloy ёқубова")).chat_id == "2002"
            assert (await dbm.user_by_query(db, "2002")).chat_id == "2002"
            assert await dbm.user_by_query(db, "  ") is None
    run(go())


def test_one_failing_user_does_not_stop_the_rollout(monkeypatch):
    async def go():
        tg = StrictTG()
        for cid in ("3001", "3002", "3003"):
            await add_user(cid)
        real = tg.send_message

        async def flaky(chat_id, text, **kw):
            if str(chat_id) == "3002":
                raise RuntimeError("database is locked")
            return await real(chat_id, text, **kw)
        monkeypatch.setattr(tg, "send_message", flaky)
        stats = await menusync.rollout(tg, delay=0)
        assert stats == {"sent": 2, "gone": 0, "failed": 1}
        assert await ver("3003") == menusync.current("main")
    run(go())


def test_proxy_does_not_attach_after_the_update_ended():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        async with dbm.Session() as db:
            proxy = await menusync.wrap(tg, db, "2001", "private")
            await menusync.record(db, proxy)
        await proxy.send_message("2001", "Fayl tayyor")              # fon vazifasi keyinroq yuboradi
        assert keyboards_to(tg, "2001") == []
    run(go())


# ------------------------------------------------------------------ qisman qidiruv, tahrirlash, o'chirish
async def _people():
    await add_user(ADMIN, name="Bosh Admin")
    await add_user("2001", name="Abdulla Qodiriy", username="abdulla_q")
    await add_user("2002", name="Nazar Abdumajidov", username="AbdumajidovNazar")
    await add_user("2003", name="Абдурахмон Олимов")
    await add_user("2004", name="Vali Karimov", username="vali_k")


def test_partial_query_lists_closest_matches_as_buttons():
    async def go():
        await _people()
        async with dbm.Session() as db:
            found = [u.chat_id for u in await dbm.search_users(db, "abdu")]
            assert set(found) == {"2001", "2002"} and found[0] == "2001"   # boshidan mos — birinchi
            assert [u.chat_id for u in await dbm.search_users(db, "абду")] == ["2003"]
            assert [u.chat_id for u in await dbm.search_users(db, "@vali_k")] == ["2004"]
            assert [u.chat_id for u in await dbm.search_users(db, "200")][:1] == ["2001"]   # ID boshi
            assert await dbm.search_users(db, "zzz") == []
        tg = StrictTG()
        await send(tg, msg(ADMIN, "✉️ Foydalanuvchiga xabar"), msg(ADMIN, "abdu"))
        assert set(tg.buttons(ADMIN)) >= {"adm:dm:to:2001", "adm:dm:to:2002"}
        assert admin.PENDING.get(ADMIN) == "dm_to"
        await send(tg, cb(ADMIN, "adm:dm:to:2002"))
        assert admin.DM[ADMIN]["to"] == "2002" and admin.PENDING.get(ADMIN) == "dm_msg"
        tg.clear()
        await send(tg, msg(ADMIN, "✉️ Foydalanuvchiga xabar"), msg(ADMIN, "@vali_k"))   # aniq — to'g'ridan-to'g'ri
        assert admin.DM[ADMIN]["to"] == "2004"
    run(go())


def test_search_section_lists_matches_and_opens_card():
    async def go():
        await _people()
        tg = StrictTG()
        await send(tg, msg(ADMIN, "🔎 Foydalanuvchi qidirish"), msg(ADMIN, "abdu"))
        assert {"adm:card:2001", "adm:card:2002"} <= set(tg.buttons(ADMIN))
        await send(tg, cb(ADMIN, "adm:card:2002"))
        assert tg.has(ADMIN, "Nazar Abdumajidov") and "adm:dm:to:2002" in tg.buttons(ADMIN)
    run(go())


async def _deliver(tg, text="Salom"):
    await send(tg, cb(ADMIN, "adm:dm:to:2001"), msg(ADMIN, text), cb(ADMIN, "adm:dm:send"))
    return [s for s in tg.sent if s["kind"] == "copy"][-1]["mid"]


def test_admin_edits_a_delivered_text_message():
    async def go():
        await _people()
        tg = StrictTG()
        mid = await _deliver(tg, "Salom, ertaga uchrashuv")
        edit = [b for b in tg.buttons(ADMIN) if b.startswith("adm:dm:ed:")]
        assert edit == [f"adm:dm:ed:2001:{mid}:t"] and f"adm:dm:del:2001:{mid}" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, edit[0]))
        assert admin.PENDING.get(ADMIN) == "dm_edit"
        new = msg(ADMIN, "Salom, uchrashuv indinga", entities=[{"type": "bold", "offset": 0, "length": 5}])
        await send(tg, new)
        e = tg.last("2001", "edit")
        assert e["edit_of"] == mid and e["text"] == "Salom, uchrashuv indinga" and e["entities"][0]["type"] == "bold"
        assert tg.has(ADMIN, "Tahrirlandi") and admin.PENDING.get(ADMIN) is None
    run(go())


def test_admin_edits_a_media_caption_and_cannot_edit_a_sticker():
    async def go():
        await _people()
        tg = StrictTG()
        photo = msg(ADMIN, photo=[{"file_id": "P", "file_unique_id": "PU", "width": 8, "height": 6}], caption="Eski")
        await send(tg, cb(ADMIN, "adm:dm:to:2001"), photo, cb(ADMIN, "adm:dm:send"))
        mid = tg.last("2001", "copy")["mid"]
        await send(tg, cb(ADMIN, f"adm:dm:ed:2001:{mid}:c"), msg(ADMIN, "Yangi izoh"))
        c = tg.last("2001", "caption")
        assert c["caption"] == "Yangi izoh" and c["edit_of"] == mid
        await send(tg, cb(ADMIN, "adm:dm:to:2001"), msg(ADMIN, sticker={"file_id": "S", "file_unique_id": "SU"}),
                   cb(ADMIN, "adm:dm:send"))
        assert not [b for b in tg.buttons(ADMIN) if b.startswith("adm:dm:ed:")]   # stikerni tahrirlab bo'lmaydi
        assert [b for b in tg.buttons(ADMIN) if b.startswith("adm:dm:del:")]
    run(go())


def test_admin_deletes_a_delivered_message_and_failures_are_reported():
    async def go():
        await _people()
        tg = StrictTG()
        mid = await _deliver(tg)
        await send(tg, cb(ADMIN, f"adm:dm:del:2001:{mid}"))
        assert tg.last("2001", "delete")["del_of"] == mid and tg.has(ADMIN, "O'chirildi")
        tg.fail_for["2001"] = {"ok": False, "error_code": 400, "description": "Bad Request: message can't be edited"}
        await send(tg, cb(ADMIN, f"adm:dm:ed:2001:{mid}:t"), msg(ADMIN, "yangi"))
        assert tg.has(ADMIN, "Tahrirlanmadi") and tg.has(ADMIN, "48 soat")
    run(go())


def test_wrong_draft_can_be_replaced_before_sending_and_non_admin_cannot_edit():
    async def go():
        await _people()
        tg = StrictTG()
        await send(tg, cb(ADMIN, "adm:dm:to:2001"), msg(ADMIN, "xato matn"))
        assert "adm:dm:redo" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, "adm:dm:redo"))
        assert admin.PENDING.get(ADMIN) == "dm_msg"
        good = msg(ADMIN, "to'g'ri matn")
        await send(tg, good, cb(ADMIN, "adm:dm:send"))
        copies = [s for s in tg.sent if s["kind"] == "copy"]
        assert len(copies) == 1 and copies[0]["src"] == (ADMIN, good["message"]["message_id"])
        mid = copies[0]["mid"]
        await send(tg, cb("2004", f"adm:dm:del:2001:{mid}"), cb("2004", f"adm:dm:ed:2001:{mid}:t"))
        assert not [s for s in tg.sent if s["kind"] in ("delete", "edit") and s["chat"] == "2001"]
    run(go())
