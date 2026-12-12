"""Foydalanuvchi «📝 Test yaratish»: AI test tuzadi, fayl yuboriladi, darhol yakka test
boshlanadi va fayl umumiy bankdan o'chiriladi (hammaga ko'rinib qolmasin).

Telegram, AI va DB soxta. Ishlatish: python -m pytest -q tests/test_test_gen.py
"""
import asyncio
import os

import pytest

from bot import handler, quiz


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
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "555", "O'zbekiston tarixi, 10 savol", auto_solo=True))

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
    tg = FakeTG()
    asyncio.run(handler._run_test_gen(tg, "777", "Biologiya, 10 savol"))   # auto_solo=False

    # admin yaratgan test bankda qoladi, yakka test boshlanmaydi, fayl yuborilmaydi
    assert quiz.list_test_files() != []
    assert "777" not in quiz.solo_states
    assert tg.docs == []
