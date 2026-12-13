"""Foydalanuvchi «📝 Test yaratish»: AI test tuzadi, fayl yuboriladi, darhol yakka test
boshlanadi va fayl umumiy bankdan o'chiriladi (hammaga ko'rinib qolmasin).

Telegram, AI va DB soxta. Ishlatish: python -m pytest -q tests/test_test_gen.py
"""
import asyncio
import os

import pytest

from bot import db as dbm, events, handler, pricing, quiz


def _db_user(chat_id, balance):
    async def go():
        async with dbm.engine.begin() as conn:
            await conn.run_sync(dbm.Base.metadata.drop_all)
        await dbm.init_db()
        async with dbm.Session() as db:
            db.add(dbm.User(chat_id=chat_id, name="Test", balance=balance))
            await db.commit()
    asyncio.run(go())
    pricing.invalidate()


def _balance(chat_id):
    async def go():
        async with dbm.Session() as db:
            return await pricing._balance(db, chat_id)
    return asyncio.run(go())


class FakeTG:
    def __init__(self):
        self.msgs = []
        self.docs = []
        self.polls = []
        self.n = 0

    async def send_message(self, chat_id, text, **_):
        self.msgs.append((str(chat_id), text))
        return {"ok": True, "result": {"message_id": 1}}

    async def edit_message(self, chat_id, message_id, text, **_):
        self.msgs.append((str(chat_id), text))
        return {"ok": True, "result": {}}

    async def send_document(self, chat_id, content, filename, **_):
        self.docs.append((str(chat_id), filename, content))
        return {"ok": True, "result": {}}

    async def call(self, method, **p):
        if method == "sendPoll":
            self.n += 1
            self.polls.append((str(p["chat_id"]), p["question"]))
            return {"ok": True, "result": {"poll": {"id": f"p{self.n}"}, "message_id": self.n}}
        return {"ok": True, "result": {}}


_FAKE_ITEMS = [{"q": f"Savol {i}?", "correct": "To'g'ri",
                "wrong": ["Xato1", "Xato2", "Xato3"]} for i in range(1, 11)]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(quiz, "TESTS_DIR", str(tmp_path))
    monkeypatch.setattr(quiz.random, "shuffle", lambda x: None)

    async def fake_complete(*a, **k):
        return _FAKE_ITEMS

    async def fake_lang(_chat_id):
        return "uz"

    async def fake_notify(*a, **k):
        pass

    monkeypatch.setattr(handler.ai, "complete", fake_complete)
    monkeypatch.setattr(handler, "_user_lang", fake_lang)
    monkeypatch.setattr(handler, "_notify_admins", fake_notify)
    for d in (quiz.solo_states, quiz.poll_map):
        d.clear()
    yield tmp_path


def test_user_create_sends_file_starts_solo_and_cleans_bank(tmp_path):
    _db_user("555", 5000)
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "555", "O'zbekiston tarixi, 10 savol", auto_solo=True))
    assert _balance("555") == 4000              # «Test yaratish» pullik: 1 000 so'm yechildi

    # foydalanuvchiga .txt yuborildi
    assert len(tg.docs) == 1
    chat, fname, content = tg.docs[0]
    assert chat == "555" and fname.endswith(".txt")
    assert b"+To'g'ri" in content

    # yakka test boshlandi (xotirada holat bor, birinchi savol yuborildi)
    assert "555" in quiz.solo_states
    assert len(tg.polls) >= 1

    # fayl umumiy bankdan o'chirildi — «Tayyor testni yechish» ro'yxatida ko'rinmaydi
    assert quiz.list_test_files() == []
    assert not os.listdir(tmp_path)


def test_admin_create_keeps_file_in_bank(tmp_path):
    _db_user("777", 0)                          # admin banki uchun tekin — balans 0 bo'lsa ham ishlaydi
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "777", "Biologiya, 10 savol"))   # auto_solo=False

    # admin yaratgan test bankda qoladi, yakka test boshlanmaydi, fayl yuborilmaydi
    assert quiz.list_test_files() != []
    assert "777" not in quiz.solo_states
    assert tg.docs == []


def test_user_create_without_money_is_refused_and_no_ai_call(monkeypatch):
    _db_user("556", 300)
    called = []

    async def fake_complete(*a, **k):
        called.append(1)
        return _FAKE_ITEMS
    monkeypatch.setattr(handler.ai, "complete", fake_complete)
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "556", "Fizika", auto_solo=True, count=5))
    assert called == [] and tg.docs == [] and _balance("556") == 300
    assert any("Mablag' yetarli emas" in t for _, t in tg.msgs)


@pytest.mark.parametrize("failure", ["bad_json", "provider", "crash"])
def test_user_create_refunds_on_any_failure(monkeypatch, failure):
    _db_user("557", 2000)

    async def fake_complete(*a, **k):
        if failure == "bad_json":
            return [{"q": "faqat bitta"}]
        if failure == "provider":
            raise handler.ai.ProviderError("429")
        raise RuntimeError("kutilmagan")
    monkeypatch.setattr(handler.ai, "complete", fake_complete)
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "557", "Kimyo", auto_solo=True, count=5))
    assert _balance("557") == 2000
    assert "557" not in quiz.solo_states


def test_user_create_respects_requested_count(monkeypatch):
    _db_user("558", 5000)
    prompts = []

    async def fake_complete(sys, user, **k):
        prompts.append(user)
        return _FAKE_ITEMS
    monkeypatch.setattr(handler.ai, "complete", fake_complete)
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "558", "Tarix", auto_solo=True, count=6))
    assert "Aniq 6 ta savol" in prompts[0]
    assert tg.docs and tg.docs[0][2].decode().count("\n+") == 6
    asyncio.run(events.drain())
