"""Boshlang'ich balans: yangi foydalanuvchi ro'yxatdan o'tganda admin belgilagan summa bir marta beriladi."""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from bot import db as dbm, pricing, settings
from tests.fakes import StrictTG, cb, msg, user
from tests.test_e2e import ADMIN, add_user, balance, env, run, send, set_cfg  # noqa: F401 — env: autouse fixture


def _contact(uid: str, phone: str = "+998901234567"):
    return msg(uid, frm=user(int(uid), "Vali", "Karimov", "vali"),
               contact={"phone_number": phone, "user_id": int(uid)})


def _idx() -> int:
    return next(i for i, s in enumerate(settings.SPECS) if s.key == "pay:starter")


def test_admin_sets_starter_balance_from_payments_section():
    async def go():
        tg = StrictTG()
        await send(tg, msg(ADMIN, "💳 To'lovlar"))
        assert tg.has(ADMIN, "Boshlang'ich balans") and tg.has(ADMIN, "0 so'm")
        assert f"adm:cfg:e:{_idx()}" in tg.buttons(ADMIN)
        await send(tg, cb(ADMIN, f"adm:cfg:e:{_idx()}"), msg(ADMIN, "2000"))
        assert tg.has(ADMIN, "2 000")
        async with dbm.Session() as db:
            assert await settings.get(db, "pay:starter") == 2000
        tg.clear()
        await send(tg, msg(ADMIN, "💳 To'lovlar"))
        assert tg.has(ADMIN, pricing.fmt(2000))
    run(go())


def test_new_user_gets_starter_balance_once_and_is_told():
    async def go():
        tg = StrictTG()
        await set_cfg("pay:starter", "1500")
        await send(tg, msg("3001", "/start", frm=user(3001, "Vali", "Karimov", "vali")))
        await send(tg, _contact("3001"))
        assert await balance("3001") == 1500
        assert tg.has("3001", pricing.fmt(1500))
        assert any("Yangi foydalanuvchi" in t and pricing.fmt(1500) in t for t in tg.texts(ADMIN))
        await send(tg, _contact("3001"), _contact("3001", "+998907654321"))     # qayta kontakt — takrorlanmaydi
        assert await balance("3001") == 1500
        async with dbm.Session() as db:
            rows = (await db.scalars(select(dbm.Ledger).where(dbm.Ledger.chat_id == "3001",
                                                              dbm.Ledger.kind == "starter"))).all()
            assert len(rows) == 1 and rows[0].amount == 1500
    run(go())


def test_two_contacts_at_once_credit_once():
    async def go():
        tg = StrictTG()
        await set_cfg("pay:starter", "1000")
        await send(tg, msg("3002", "/start", frm=user(3002, "Vali", "Karimov", "vali")))
        from bot import handler
        await asyncio.gather(*(handler.handle_update(tg, u) for u in [_contact("3002") for _ in range(3)]))
        await send(tg)
        assert await balance("3002") == 1000
    run(go())


def test_already_registered_user_gets_nothing_and_zero_means_off():
    async def go():
        tg = StrictTG()
        await add_user("3003", 200)                       # telefoni bor — eski foydalanuvchi
        await set_cfg("pay:starter", "1000")
        await send(tg, _contact("3003"))
        assert await balance("3003") == 200
        await set_cfg("pay:starter", "0")
        await send(tg, msg("3004", "/start", frm=user(3004, "Vali", "Karimov", "vali")), _contact("3004"))
        assert await balance("3004") == 0
        assert not tg.has("3004", "boshlang'ich")
    run(go())


def test_starter_stacks_with_referral_welcome():
    async def go():
        tg = StrictTG()
        await add_user("3010", 0)
        await set_cfg("pay:starter", "1000")
        await send(tg, msg("3011", "/start ref3010", frm=user(3011, "Vali", "Karimov", "vali")), _contact("3011"))
        assert await balance("3011") == 1300                # 1000 boshlang'ich + 300 do'stga bonus
    run(go())
