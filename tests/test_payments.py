"""Chek orqali balansni to'ldirish (TDD). Haqiqiy `handle_update` + qat'iy soxta Telegram.

Admin 1000 (.env, conftest), 1001 — paneldan qo'shilgan admin, -100500 — log-kanal.
Foydalanuvchilar: 2001, 2002.
"""
import asyncio

import pytest
from sqlalchemy import select, text

from bot import admin, db as dbm, events, handler, payments
from tests.fakes import StrictTG, cb, msg, user
from tests.test_e2e import ADMIN, add_user, balance, env, run, send, set_cfg  # noqa: F401 — env: autouse fixture

ADMIN2 = "1001"
LOG = "-100500"
CARD = "8600 1234 5678 9012 | Ali Valiyev | Kapitalbank"


def photo(chat_id, uniq="U1", fid="F1"):
    return msg(chat_id, photo=[{"file_id": fid + "s", "file_unique_id": uniq + "s", "width": 90, "height": 90},
                               {"file_id": fid, "file_unique_id": uniq, "width": 1280, "height": 960}])


def doc(chat_id, name="chek.pdf", mime="application/pdf", uniq="D1", fid="FD1"):
    return msg(chat_id, document={"file_id": fid, "file_unique_id": uniq, "file_name": name, "mime_type": mime,
                                  "file_size": 40_000})


async def add_card(tg, line=CARD):
    await send(tg, cb(ADMIN, "pay:card:add"), msg(ADMIN, line))


async def payment(pid=1):
    async with dbm.Session() as db:
        return await db.get(dbm.Payment, pid)


async def start(tg, uid="2001", amount="50 000"):
    await send(tg, cb(uid, "pay:start"), msg(uid, amount))


def admin_cards(tg, chat):
    return [s for s in tg.sent if s["chat"] == chat and s["kind"] in ("sendPhoto", "sendDocument")]


# ------------------------------------------------------------------ unit
def test_card_line_parsing_and_masking():
    c = payments.parse_card(" 8600-1234-5678-9012 | Ali Valiyev | Kapitalbank ")
    assert c == {"number": "8600123456789012", "holder": "Ali Valiyev", "bank": "Kapitalbank"}
    assert payments.fmt_card("8600123456789012") == "8600 1234 5678 9012"
    for bad in ("8600 1234 | Ali | Bank", "8600123456789012 | | Bank", "salom", "8600123456789012|<b>|x"):
        assert payments.parse_card(bad) is None, bad


def test_amount_parsing():
    assert payments.parse_amount("50 000") == 50000
    assert payments.parse_amount("50,000 so'm") == 50000
    assert payments.parse_amount("1.5") is None and payments.parse_amount("abc") is None
    assert payments.parse_amount("-5000") is None


# ------------------------------------------------------------------ karta yo'q
def test_no_card_means_payments_closed():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await send(tg, msg("2001", "🪙 Balans"))
        assert "pay:start" in tg.buttons("2001")
        await send(tg, cb("2001", "pay:start"))
        assert tg.has("2001", "vaqtincha yopiq")
        assert "2001" not in payments.PAY
    run(go())


def test_disabled_card_is_not_offered():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await add_card(tg)
        await send(tg, cb(ADMIN, "pay:card:t:8600123456789012"))  # o'chirildi
        await send(tg, cb("2001", "pay:start"))
        assert tg.has("2001", "vaqtincha yopiq")
    run(go())


# ------------------------------------------------------------------ to'liq oqim
def test_full_flow_photo_receipt_approved_once_everyone_updated():
    async def go():
        tg = StrictTG()
        await add_user("2001", 1000)
        async with dbm.Session() as db:
            await dbm.add_admin(db, ADMIN2)
            await db.commit()
        await set_cfg("ev:log_chat", LOG)
        await add_card(tg)
        await send(tg, cb("2001", "pay:start"))
        assert tg.has("2001", "summa") and "pay:cancel" in tg.buttons("2001")
        await send(tg, msg("2001", "salom"))                        # summa emas — qayta so'raladi
        assert payments.PAY["2001"]["step"] == "amount"
        await send(tg, msg("2001", "1000"))                         # minimaldan kam
        assert tg.has("2001", "5 000") and payments.PAY["2001"]["step"] == "amount"
        await send(tg, msg("2001", "50 000"))
        assert tg.has("2001", "<code>8600 1234 5678 9012</code>") and tg.has("2001", "50 000")
        assert tg.has("2001", "Kapitalbank") and payments.PAY["2001"]["step"] == "receipt"
        await send(tg, msg("2001", "to'ladim"))                     # chek emas — xuddi shu savol
        assert payments.PAY["2001"]["step"] == "receipt" and tg.last("2001")["text"].count("chek") >= 1
        await send(tg, photo("2001"))
        assert "2001" not in payments.PAY and tg.has("2001", "tekshiruvga yuborildi")
        p = await payment(1)
        assert (p.status, p.amount, p.file_unique_id, p.kind) == ("pending", 50000, "U1", "photo")
        for chat in (ADMIN, ADMIN2, LOG):                            # .env + panel adminlari + log-kanal
            got = admin_cards(tg, chat)
            assert got and "50 000" in got[0]["caption"].replace("\u202f", " ") and "Ali Valiyev" in got[0]["caption"]
            assert {"pay:ok:1", "pay:edit:1", "pay:rej:1"} <= set(tg.buttons(chat))
        tg.clear()
        await send(tg, cb(ADMIN, "pay:ok:1"))
        assert await balance("2001") == 51000
        assert (await payment(1)).status == "approved" and (await payment(1)).reviewed_by == ADMIN
        assert tg.has("2001", "51 000")                               # yangi balans bilan xabar
        edits = [s for s in tg.sent if s["kind"] == "caption"]
        assert {s["chat"] for s in edits} == {ADMIN, ADMIN2, LOG}
        assert all("tasdiqladi" in s["caption"] and not s.get("reply_markup") for s in edits)
        async with dbm.Session() as db:
            led = (await db.scalars(select(dbm.Ledger).where(dbm.Ledger.kind == "topup"))).all()
        assert [(x.chat_id, x.amount) for x in led] == [("2001", 50000)]
        assert any("To'lov tasdiqlandi" in t for t in tg.texts(LOG))   # events.fire
        tg.clear()
        await send(tg, cb(ADMIN2, "pay:ok:1"))                        # ikkinchi bosish — pul qo'shilmaydi
        assert await balance("2001") == 51000
        assert any(s["kind"] == "answer" and "ko'rib chiqilgan" in s["text"] for s in tg.sent)
    run(go())


def test_two_admins_approving_at_the_same_time_credit_once():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        async with dbm.Session() as db:
            await dbm.add_admin(db, ADMIN2)
            await db.commit()
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        await add_user(ADMIN2, name="Admin Ikki")    # prod: bir chat navbat bilan; bu yerda users qatori oldindan
        tg.clear()
        await asyncio.gather(*[handler.handle_update(tg, cb(a, "pay:ok:1")) for a in (ADMIN, ADMIN2, ADMIN, ADMIN2)])
        await events.drain()
        assert not tg.errors, tg.errors
        answers = [s["text"] for s in tg.sent if s["kind"] == "answer"]
        assert sum("Tasdiqlandi" in a for a in answers) == 1                 # bitta g'olib
        assert sum("ko'rib chiqilgan" in a for a in answers) == 3            # qolganlar toza javob oladi
        assert await balance("2001") == 50000
        async with dbm.Session() as db:
            n = len((await db.scalars(select(dbm.Ledger).where(dbm.Ledger.kind == "topup"))).all())
        assert n == 1
    run(go())


def test_log_channel_button_checks_the_clicker_not_the_chat():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await set_cfg("ev:log_chat", LOG)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        await send(tg, cb(LOG, "pay:ok:1", frm=user(3333), chat_type="channel"))   # admin emas
        assert await balance("2001") == 0 and (await payment(1)).status == "pending"
        await send(tg, cb(LOG, "pay:ok:1", frm=user(int(ADMIN)), chat_type="channel"))
        assert await balance("2001") == 50000
    run(go())


def test_non_admin_cannot_approve():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_user("2002", 0)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        await send(tg, cb("2002", "pay:ok:1"), cb("2001", "pay:ok:1"))
        assert await balance("2001") == 0 and (await payment(1)).status == "pending"
    run(go())


# ------------------------------------------------------------------ chek turi va takror
def test_wrong_file_reasks_and_pdf_is_accepted():
    async def go():
        tg = StrictTG()
        await add_user("2001")
        await add_card(tg)
        await start(tg)
        await send(tg, doc("2001", "x.zip", "application/zip"))
        assert payments.PAY["2001"]["step"] == "receipt"
        await send(tg, msg("2001", sticker={"file_id": "S", "file_unique_id": "S"}))
        assert payments.PAY["2001"]["step"] == "receipt"
        await send(tg, doc("2001"))
        p = await payment(1)
        assert p.kind == "document" and p.file_unique_id == "D1"
        assert admin_cards(tg, ADMIN)[0]["kind"] == "sendDocument"
    run(go())


def test_same_receipt_is_never_accepted_twice():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_user("2002", 0)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001", uniq="SAME"))
        await send(tg, cb(ADMIN, "pay:ok:1"))
        await start(tg)
        await send(tg, photo("2001", uniq="SAME", fid="F2"))        # o'sha chek qayta
        assert tg.has("2001", "avval yuborilgan") and payments.PAY["2001"]["step"] == "receipt"
        await start(tg, "2002")
        await send(tg, photo("2002", uniq="SAME", fid="F3"))        # boshqa foydalanuvchi ham
        assert tg.has("2002", "avval yuborilgan")
        async with dbm.Session() as db:
            assert len((await db.scalars(select(dbm.Payment))).all()) == 1
        assert await balance("2001") == 50000
    run(go())


# ------------------------------------------------------------------ rad etish / summani o'zgartirish
def test_reject_with_reason_notifies_user_and_blocks_later_approval():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        await send(tg, cb(ADMIN, "pay:rej:1"))
        assert tg.has(ADMIN, "sabab")
        await send(tg, msg(ADMIN, "Chek <noaniq> & eski"))
        p = await payment(1)
        assert p.status == "rejected" and p.reason == "Chek <noaniq> & eski" and p.reviewed_by == ADMIN
        assert tg.has("2001", "rad etildi") and tg.has("2001", "Chek &lt;noaniq&gt; &amp; eski")
        await send(tg, cb(ADMIN, "pay:ok:1"))
        assert await balance("2001") == 0
        await start(tg)                                              # rad etilgandan keyin yangi ariza mumkin
        assert payments.PAY["2001"]["step"] == "receipt"
    run(go())


def test_approve_with_changed_amount():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        await send(tg, cb(ADMIN, "pay:edit:1"), msg(ADMIN, "yuz"))  # noto'g'ri — qayta so'raladi
        assert admin.PENDING.get(ADMIN) == "pay_amt:1"
        await send(tg, msg(ADMIN, "45 000"))
        p = await payment(1)
        assert (p.status, p.amount, p.approved_amount) == ("approved", 50000, 45000)
        assert await balance("2001") == 45000 and tg.has("2001", "45 000")
    run(go())


# ------------------------------------------------------------------ cheklovlar
def test_one_pending_per_user_and_daily_limit():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await set_cfg("pay:daily", "2")
        await start(tg)
        await send(tg, photo("2001", uniq="A"))
        await send(tg, cb("2001", "pay:start"))
        assert tg.has("2001", "tekshirilmoqda") and "2001" not in payments.PAY
        await send(tg, cb(ADMIN, "pay:ok:1"))
        await start(tg)
        await send(tg, photo("2001", uniq="B"))
        await send(tg, cb(ADMIN, "pay:ok:2"))
        await send(tg, cb("2001", "pay:start"))
        assert tg.has("2001", "kunlik") and "2001" not in payments.PAY
    run(go())


def test_pending_unique_index_holds_even_without_the_app_check():
    async def go():
        async with dbm.Session() as db:
            db.add(dbm.Payment(chat_id="2001", amount=5000, file_id="a", file_unique_id="a"))
            await db.commit()
            db.add(dbm.Payment(chat_id="2001", amount=5000, file_id="b", file_unique_id="b"))
            with pytest.raises(Exception):
                await db.commit()
    run(go())


def test_blocked_user_cannot_send_request():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0, is_blocked=True)
        await add_card(tg)
        await send(tg, cb("2001", "pay:start"))
        assert "2001" not in payments.PAY
    run(go())


def test_cancel_and_nav_button_clear_the_flow():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await send(tg, cb("2001", "pay:start"), cb("2001", "pay:cancel"))
        assert "2001" not in payments.PAY and tg.has("2001", "bekor")
        await start(tg)
        await send(tg, msg("2001", "🖥️ Taqdimot (Slayd)"))
        assert "2001" not in payments.PAY
    run(go())


def test_amount_above_max_is_refused():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await set_cfg("pay:max", "100000")
        await start(tg, amount="150000")
        assert payments.PAY["2001"]["step"] == "amount" and tg.has("2001", "100 000")
    run(go())


def test_cards_rotate_between_active_ones():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_user("2002", 0)
        await add_card(tg)
        await add_card(tg, "9860 0000 1111 2222 | Vali Karimov | Xalq banki")
        await start(tg, "2001")
        await start(tg, "2002")
        cards = {payments.PAY["2001"]["card"], payments.PAY["2002"]["card"]}
        assert len(cards) == 2
    run(go())


# ------------------------------------------------------------------ admin panel
def test_admin_payments_section_lists_pending_history_totals_and_cards():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await send(tg, msg(ADMIN, "💳 To'lovlar"))
        assert tg.has(ADMIN, "Karta kiritilmagan")
        await add_card(tg, "8600 1234 | x | y")                     # noto'g'ri format
        assert tg.has(ADMIN, "16 xonali")
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        tg.clear()
        await send(tg, msg(ADMIN, "💳 To'lovlar"))
        assert tg.has(ADMIN, "Kutilayotgan: <b>1</b>")
        await send(tg, cb(ADMIN, "pay:list:pending"))
        assert "pay:show:1" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, "pay:show:1"))                     # chekni qayta ko'rish
        assert admin_cards(tg, ADMIN)
        await send(tg, cb(ADMIN, "pay:ok:1"), cb(ADMIN, "pay:list:hist"))
        assert tg.has(ADMIN, "✅") and tg.has(ADMIN, "50 000")
        await send(tg, msg(ADMIN, "💳 To'lovlar"))
        assert tg.has(ADMIN, "Bugun: <b>50 000")
        await send(tg, cb(ADMIN, "pay:cards"))
        n = "8600123456789012"
        assert f"pay:card:t:{n}" in tg.buttons(ADMIN) and f"pay:card:d:{n}" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, f"pay:card:d:{n}"))
        async with dbm.Session() as db:
            assert await payments.load_cards(db) == []
        await send(tg, cb("2001", "pay:cards"))                     # oddiy foydalanuvchi — hech narsa
    run(go())


# ------------------------------------------------------------------ eski bazadan migratsiya
def test_old_database_gets_payments_table():
    async def go():
        async with dbm.engine.begin() as conn:
            await conn.execute(text("DROP TABLE IF EXISTS payments"))
        await dbm.init_db()
        async with dbm.Session() as db:
            db.add(dbm.Payment(chat_id="2001", amount=7000, file_id="z", file_unique_id="z"))
            await db.commit()
            assert (await payment(1)).status == "pending"
    run(go())


def test_decision_during_receipt_fanout_still_updates_every_copy(monkeypatch):
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        async with dbm.Session() as db:
            await dbm.add_admin(db, ADMIN2)
            await db.commit()
        await add_card(tg)
        await start(tg)
        orig = payments._send_receipt

        async def slow(tg_, chat, p, caption, kb):      # 1-adminga yetib borgach, u darhol tasdiqlaydi
            mid = await orig(tg_, chat, p, caption, kb)
            if chat == ADMIN:
                async with dbm.Session() as db2:
                    assert await payments.decide(tg_, db2, p.id, ADMIN, approve=True)
            return mid
        monkeypatch.setattr(payments, "_send_receipt", slow)
        await send(tg, photo("2001"))
        edits = [s for s in tg.sent if s["kind"] == "caption"]
        assert {s["chat"] for s in edits} >= {ADMIN, ADMIN2} and await balance("2001") == 50000
    run(go())


def test_stale_card_button_after_delete_does_not_touch_another_card():
    async def go():
        tg = StrictTG()
        await add_card(tg)
        await add_card(tg, "9860 0000 1111 2222 | Vali Karimov | Xalq banki")
        await send(tg, cb(ADMIN, "pay:card:t:9860000011112222"))   # 2-karta o'chirildi
        await send(tg, cb(ADMIN, "pay:card:d:8600123456789012"))   # 1-karta o'chirildi
        await send(tg, cb(ADMIN, "pay:card:d:8600123456789012"))   # eski tugma qayta bosildi
        async with dbm.Session() as db:
            cards = await payments.load_cards(db)
        assert [(c["number"], c["on"]) for c in cards] == [("9860000011112222", False)]
    run(go())


def test_empty_reject_reason_is_reasked():
    async def go():
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        await send(tg, cb(ADMIN, "pay:rej:1"), msg(ADMIN, "   "))
        assert (await payment(1)).status == "pending" and admin.PENDING.get(ADMIN) == "pay_rej:1"
    run(go())


def test_receipt_time_is_tashkent_and_stable_across_decision():
    async def go():
        import re
        tg = StrictTG()
        await add_user("2001", 0)
        await add_card(tg)
        await start(tg)
        await send(tg, photo("2001"))
        first = admin_cards(tg, ADMIN)[0]["caption"]
        await send(tg, cb(ADMIN, "pay:ok:1"))
        edited = [s for s in tg.sent if s["kind"] == "caption"][0]["caption"]
        t1, t2 = re.search(r"🕒 (\S+ \S+)", first).group(1), re.search(r"🕒 (\S+ \S+)", edited).group(1)
        assert t1 == t2
        from datetime import datetime, timedelta, timezone
        assert abs(datetime.strptime(t1, "%Y-%m-%d %H:%M") - datetime.now(timezone(timedelta(hours=5)))
                   .replace(tzinfo=None)) < timedelta(minutes=2)
    run(go())
