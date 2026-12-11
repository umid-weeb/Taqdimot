"""Quiz oqimi: savol almashinuvi, eski/takroriy javoblar, Telegram rad etgan savol, guruh holatlari.

Telegram va DB soxta (haqiqiy bot.db ga yozilmaydi). Ishlatish: python -m pytest -q tests/test_quiz.py
"""
import asyncio
import contextlib
import types

import pytest

from bot import quiz


class FakeTG:
    def __init__(self, fail=None):
        self.polls, self.msgs, self.stopped, self.questions = [], [], [], []
        self.fail = fail or {}     # savol matnidagi bo'lak -> javob dict (ok=False)
        self.n = 0

    async def call(self, method, **p):
        if method == "sendPoll":
            self.questions.append((p["question"], p["options"]))
            for frag, resp in self.fail.items():
                if frag in p["question"]:
                    return resp
            self.n += 1
            self.polls.append((str(p["chat_id"]), f"p{self.n}", p["correct_option_id"]))
            return {"ok": True, "result": {"poll": {"id": f"p{self.n}"}, "message_id": self.n}}
        if method == "stopPoll":
            self.stopped.append(p["message_id"])
        return {"ok": True, "result": {}}

    async def send_message(self, chat_id, text, **_):
        self.msgs.append((str(chat_id), text))
        return {"ok": True, "result": {}}

    def last(self, chat):
        return [p for p in self.polls if p[0] == chat][-1]


class _FakeDB:
    async def commit(self):
        pass


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(quiz, "TESTS_DIR", str(tmp_path))
    monkeypatch.setattr(quiz.random, "shuffle", lambda x: None)   # tartib deterministik

    @contextlib.asynccontextmanager
    async def session():
        yield _FakeDB()

    async def noop(*a, **k):
        pass

    monkeypatch.setattr(quiz, "dbm", types.SimpleNamespace(Session=session, upsert_user=noop, bump_stats=noop))
    for d in (quiz.group_states, quiz.solo_states, quiz.poll_map):
        d.clear()
    yield tmp_path


def _write(tmp_path, name, questions):
    (tmp_path / name).write_text("".join(f"{q}\n+togri\n=xato a\n=xato b\n=xato c\n\n" for q in questions),
                                 encoding="utf-8")


def _answer(uid, pid, opt, first_name=None):
    return {"poll_id": pid, "user": {"id": int(uid), "first_name": first_name or f"U{uid}"}, "option_ids": [opt]}


def run(coro):
    return asyncio.run(coro)


def test_solo_next_question_and_stale_or_repeat_answers(env):
    _write(env, "t.txt", [f"Savol {i}?" for i in range(5)])

    async def go():
        tg = FakeTG()
        await quiz.start_solo(tg, "1", "t.txt")
        old = tg.last("1")[1]
        await quiz.stop_solo(tg, "1")
        await quiz.start_solo(tg, "1", "t.txt")
        n = len(tg.polls)
        await quiz.on_poll_answer(tg, _answer("1", old, 0))          # to'xtatilgan testdagi poll
        assert len(tg.polls) == n and quiz.solo_states["1"]["index"] == 0
        _c, pid, correct = tg.last("1")
        await quiz.on_poll_answer(tg, _answer("1", pid, correct))
        assert len(tg.polls) == n + 1 and quiz.solo_states["1"]["score"] == 1
        await quiz.on_poll_answer(tg, _answer("1", pid, correct))    # takroriy javob
        assert len(tg.polls) == n + 1 and quiz.solo_states["1"]["score"] == 1
    run(go())


def test_forged_filename_is_rejected(env):
    async def go():
        tg = FakeTG()
        await quiz.start_solo(tg, "1", "../../.env")
        assert not tg.polls and "topilmadi" in tg.msgs[-1][1]
    run(go())


def test_long_question_and_option_fit_telegram_limits(env):
    (env / "u.txt").write_text("Uzun " + "x" * 320 + "?\n+" + "t" * 130 + "\n=a\n=b\n=c\n\n", encoding="utf-8")

    async def go():
        tg = FakeTG()
        await quiz.start_solo(tg, "1", "u.txt")
        q, opts = tg.questions[0]
        assert len(q) <= quiz.Q_MAX and all(len(o) <= quiz.OPT_MAX for o in opts)
        assert any("x" * 320 in t for _c, t in tg.msgs)              # to'liq matn alohida xabarda
    run(go())


def test_rejected_question_is_skipped_but_network_failure_is_not(env):
    _write(env, "t.txt", ["BUZUQ?", "Yaxshi 1?", "Yaxshi 2?"])

    async def go():
        tg = FakeTG(fail={"BUZUQ": {"ok": False, "error_code": 400, "description": "Bad Request"}})
        await quiz.start_solo(tg, "1", "t.txt")
        assert len(tg.polls) == 1 and quiz.solo_states["1"]["index"] == 1
        await quiz.start_group(tg, "-5", "t.txt")
        assert quiz.group_states["-5"]["index"] == 1

        tg2 = FakeTG(fail={"BUZUQ": {"ok": False, "description": "tg: urinishlar tugadi"}})
        await quiz.start_solo(tg2, "2", "t.txt")      # tarmoq xatosi: savol jim o'tkazilmaydi, test to'xtaydi
        assert "2" not in quiz.solo_states and not tg2.polls
        assert "to'xtatildi" in tg2.msgs[-1][1]
    run(go())


def test_group_second_start_keeps_scores_and_board_is_per_user_and_escaped(env):
    _write(env, "t.txt", [f"Savol {i}?" for i in range(5)])

    async def go():
        tg = FakeTG()
        await quiz.start_group(tg, "-1", "t.txt")
        _c, pid, correct = tg.last("-1")
        for uid in ("7", "8"):
            await quiz.on_poll_answer(tg, _answer(uid, pid, correct, first_name="Ali <3 & co"))
        await quiz.start_group(tg, "-1", "t.txt")
        assert "allaqachon" in tg.msgs[-1][1]
        assert quiz.group_states["-1"]["scores"] == {"7": 1, "8": 1}
        await quiz.stop_group(tg, "-1")
        board = tg.msgs[-1][1]
        assert board.count("Ali &lt;3 &amp; co") == 2 and "<3" not in board
        assert tg.stopped                                            # ochiq savol yopildi
    run(go())


def test_group_advances_when_everyone_answered_and_late_answers_do_not_count(env):
    _write(env, "t.txt", [f"Savol {i}?" for i in range(5)])

    async def go():
        tg = FakeTG()
        await quiz.start_group(tg, "-1", "t.txt")
        _c, p1, c1 = tg.last("-1")
        for uid in ("7", "8"):
            await quiz.on_poll_answer(tg, _answer(uid, p1, c1))
        await quiz.next_group(tg, "-1", expected_pid=p1)            # 1-savol: deadline
        await quiz.next_group(tg, "-1", expected_pid=p1)            # takroriy chaqiruv — surmaydi
        assert quiz.group_states["-1"]["index"] == 1
        _c, p2, c2 = tg.last("-1")
        await quiz.on_poll_answer(tg, _answer("7", p2, c2))
        assert tg.last("-1")[1] == p2                                # 8 hali javob bermadi
        await quiz.on_poll_answer(tg, _answer("8", p2, c2))
        assert tg.last("-1")[1] != p2                                # hamma javob berdi — darhol
        await quiz.on_poll_answer(tg, _answer("9", p2, c2))          # kech javob
        assert "9" not in quiz.group_states["-1"]["scores"]
    run(go())


def test_group_stops_after_unanswered_questions(env):
    _write(env, "t.txt", [f"Savol {i}?" for i in range(10)])

    async def go():
        tg = FakeTG()
        await quiz.start_group(tg, "-1", "t.txt")
        for _ in range(quiz.IDLE_STOP):
            await quiz.next_group(tg, "-1", expected_pid=tg.last("-1")[1])
        assert "-1" not in quiz.group_states
        assert len(tg.polls) == quiz.IDLE_STOP and "hech kim javob bermadi" in tg.msgs[-1][1]
    run(go())
