"""Quiz / Test dvigateli — buyurtmachining `1bot.py` kodidan ko'chirilgan, async qilingan.

Parsing funksiyalari (load_tests/parse_block/…) deyarli o'zgarmagan — ular sof Python.
Telegram chaqiruvlari bizning async `Telegram` mijozimizga o'tkazilgan. Holat
(solo/guruh testlari, poll_map) xotirada — bitta jarayon uchun yetarli.

Token hech qayerda yozilmagan: `.env` dan olinadi (config).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time

from bot import config, db as dbm
from bot.tg import Telegram

log = logging.getLogger("buyurtma.quiz")

TESTS_DIR = str(config.ROOT / "tests")
os.makedirs(TESTS_DIR, exist_ok=True)

QUESTIONS_COUNT = 50
TIME_PER_QUESTION = 30
POLL_TTL = 60 * 20

# Xotiradagi holat (bitta jarayon)
group_states: dict = {}      # chat_id -> {...}
solo_states: dict = {}       # user_id -> {...}
poll_map: dict = {}          # poll_id -> (mode, owner_id, correct_id, created_ts)
_lock = asyncio.Lock()


# ===================== fayl parsing (ko'chirilgan) =====================
def safe_filename(s: str) -> str:
    s = (s or "").strip().lower()
    s = re.sub(r"[^\w\-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return (s or "test")[:40]


def unique_path(base_name: str) -> tuple[str, str]:
    base = safe_filename(base_name)
    filename = f"{base}.txt"
    path = os.path.join(TESTS_DIR, filename)
    i = 2
    while os.path.exists(path):
        filename = f"{base}_{i}.txt"
        path = os.path.join(TESTS_DIR, filename)
        i += 1
    return filename, path


def list_test_files() -> list[str]:
    try:
        files = [f for f in os.listdir(TESTS_DIR)
                 if (f.endswith(".txt") or f.endswith(".docx")) and not f.startswith("_tmp_")]
        files.sort()
        return files
    except OSError:
        return []


def parse_block(block: list[str]) -> dict | None:
    if len(block) < 5:
        return None
    question = block[0].strip()
    if question.startswith("?"):
        question = question[1:].strip()
    if not question:
        return None
    options: list[str] = []
    correct = None
    for line in block:
        raw = line.strip()
        if not raw:
            continue
        is_correct = False
        if raw.startswith("*"):
            is_correct = True
            raw = raw[1:].strip()
        raw = re.sub(r"^[A-D]\s*[\)\.\-\:]\s*", "", raw).strip()
        if raw.startswith("+"):
            is_correct = True
            raw = raw[1:].strip()
        elif raw.startswith("="):
            raw = raw[1:].strip()
        else:
            if raw == question:
                continue
        if not raw:
            continue
        options.append(raw)
        if is_correct:
            correct = len(options) - 1
    if len(options) != 4 or correct is None:
        return None
    combo = list(enumerate(options))
    random.shuffle(combo)
    new_options, new_correct = [], None
    for i, (old_i, opt) in enumerate(combo):
        new_options.append(opt)
        if old_i == correct:
            new_correct = i
    return {"question": question, "options": new_options, "correct": new_correct}


def save_test(subject: str, text: str) -> tuple[str, int]:
    """Test matnini (format: savol / +to'g'ri / =xato×3 / bo'sh qator) faylga saqlaydi.
    Yaroqli savol topilmasa — faylni o'chiradi va (\"\", 0) qaytaradi."""
    filename, path = unique_path(subject)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        questions = load_tests(path)
    except OSError:
        return "", 0
    if not questions:
        try:
            os.remove(path)
        except OSError:
            pass
        return "", 0
    return filename, len(questions)


def load_tests(filepath: str) -> list[dict]:
    if filepath.endswith(".docx"):
        try:
            from docx import Document
        except ImportError:
            log.warning("python-docx o'rnatilmagan — .docx o'qilmadi")
            return []
        doc = Document(filepath)
        lines = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    else:
        with open(filepath, encoding="utf-8") as f:
            lines = [x.strip() for x in f if x.strip()]
    questions: list[dict] = []
    block: list[str] = []
    for line in lines:
        is_new = (line.startswith("?")
                  or (not line.startswith(("+", "=", "*")) and not re.match(r"^[A-D]\s*[\)\.\-\:]", line)))
        if is_new and block:
            q = parse_block(block)
            if q:
                questions.append(q)
            block = []
        block.append(line)
    if block:
        q = parse_block(block)
        if q:
            questions.append(q)
    return questions


# ===================== majburiy obuna =====================
async def sub_config(db) -> tuple[bool, list[dict]]:
    enabled = (await dbm.get_setting(db, "sub:enabled", "off")) == "on"
    raw = await dbm.get_setting(db, "sub:channels", "[]")
    try:
        channels = json.loads(raw)
    except ValueError:
        channels = []
    return enabled, channels


async def save_channels(db, channels: list[dict]) -> None:
    await dbm.set_setting(db, "sub:channels", json.dumps(channels, ensure_ascii=False))


async def is_subscribed(tg: Telegram, channels: list[dict], uid: str) -> bool:
    for ch in channels:
        r = await tg.call("getChatMember", chat_id=ch["id"], user_id=uid)
        if not r.get("ok"):
            return False
        status = (r.get("result") or {}).get("status")
        if status in ("left", "kicked"):
            return False
    return True


def sub_keyboard(channels: list[dict]) -> dict:
    rows = [[{"text": "🔔 Obuna bo'lish", "url": ch["url"]}] for ch in channels]
    rows.append([{"text": "✅ Tekshirish", "callback_data": "check_sub"}])
    return {"inline_keyboard": rows}


async def gate(tg: Telegram, db, chat_id: str, uid: str) -> bool:
    """True = ruxsat. False = obuna so'raldi."""
    enabled, channels = await sub_config(db)
    if not enabled or not channels:
        return True
    if await is_subscribed(tg, channels, uid):
        return True
    await tg.send_message(chat_id, "🎁 Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling, "
                                   "so'ng «Tekshirish» tugmasini bosing ✅", reply_markup=sub_keyboard(channels))
    return False


# ===================== subject tanlash =====================
def subjects_keyboard(mode: str) -> dict | None:
    files = list_test_files()
    if not files:
        return None
    return {"inline_keyboard": [[{"text": f"📘 {f}", "callback_data": f"{mode}:{f}"}] for f in files]}


# ===================== solo test =====================
async def start_solo(tg: Telegram, user_id: str, filename: str) -> None:
    path = os.path.join(TESTS_DIR, filename)
    if not os.path.isfile(path):
        await tg.send_message(user_id, "❌ Fayl topilmadi.")
        return
    questions = load_tests(path)
    if not questions:
        await tg.send_message(user_id, "❌ Bu faylda yaroqli test topilmadi.")
        return
    random.shuffle(questions)
    questions = questions[:QUESTIONS_COUNT]
    async with _lock:
        solo_states[user_id] = {"questions": questions, "index": 0, "score": 0,
                                "answered": set(), "test_name": filename}
    await tg.send_message(user_id, f"🧑‍💻 Yakka test boshlandi! Savollar: {len(questions)} ta 💫")
    await send_solo_poll(tg, user_id)


async def send_solo_poll(tg: Telegram, user_id: str) -> None:
    async with _lock:
        st = solo_states.get(user_id)
        q = None if not st or st["index"] >= len(st["questions"]) else st["questions"][st["index"]]
    if q is None:
        await finish_solo(tg, user_id)
        return
    r = await tg.call("sendPoll", chat_id=user_id, question=f"{st['index']+1}-savol:\n{q['question']}",
                      options=q["options"], type="quiz", correct_option_id=q["correct"], is_anonymous=False)
    if not r.get("ok"):
        async with _lock:
            solo_states.pop(user_id, None)
        return
    pid = ((r["result"].get("poll") or {}).get("id"))
    async with _lock:
        poll_map[pid] = ("solo", user_id, q["correct"], int(time.time()))


async def finish_solo(tg: Telegram, user_id: str) -> None:
    async with _lock:
        st = solo_states.pop(user_id, None)
    if not st:
        return
    total, correct = len(st["questions"]), st["score"]
    percent = int(correct / total * 100) if total else 0
    async with dbm.Session() as db:
        await dbm.bump_stats(db, user_id, finished=1)
        await db.commit()
    await tg.send_message(user_id, f"✅ Test tugadi! 🎉\n\nTo'g'ri: {correct}\nXato: {total - correct}\n"
                                   f"Foiz: {percent}% 💫")


# ===================== guruh test =====================
async def start_group(tg: Telegram, chat_id: str, filename: str, *, group_title: str = "",
                      starter: dict | None = None, admin_ids=()) -> None:
    path = os.path.join(TESTS_DIR, filename)
    if not os.path.isfile(path):
        await tg.send_message(chat_id, "❌ Fayl topilmadi.")
        return
    questions = load_tests(path)
    if not questions:
        await tg.send_message(chat_id, "❌ Bu faylda yaroqli test topilmadi.")
        return
    random.shuffle(questions)
    questions = questions[:QUESTIONS_COUNT]
    async with _lock:
        group_states[chat_id] = {"questions": questions, "index": 0, "scores": {}, "answered": set(),
                                 "deadline": 0, "test_name": filename}
    starter = starter or {}
    who = f"@{starter['username']}" if starter.get("username") else \
        (" ".join(x for x in (starter.get("first_name"), starter.get("last_name")) if x).strip() or "—")
    announce = (f"🟦 <b>GURUH TESTI BOSHLANDI</b>\n"
                f"👤 Boshladi: {who}\n"
                f"👥 Guruh: {group_title or '—'}\n"
                f"📄 Test: {filename}\n"
                f"⏳ Har savol: {TIME_PER_QUESTION}s  ·  📌 Savollar: {len(questions)}")
    await tg.send_message(chat_id, announce)
    # adminlarga qaysi guruhda test boshlanganini bildiramiz
    note = (f"🟦 <b>Guruhda test boshlandi</b>\n"
            f"👥 {group_title or '—'}\n🆔 <code>{chat_id}</code>\n"
            f"👤 Boshladi: {who} (<code>{starter.get('id', '—')}</code>)\n"
            f"📄 {filename} · 📌 {len(questions)} savol")
    for aid in admin_ids:
        if str(aid) != str(chat_id):
            await tg.send_message(aid, note)
    await send_group_poll(tg, chat_id)


async def send_group_poll(tg: Telegram, chat_id: str) -> None:
    async with _lock:
        st = group_states.get(chat_id)
        q = None if not st or st["index"] >= len(st["questions"]) else st["questions"][st["index"]]
    if q is None:
        await finish_group(tg, chat_id)
        return
    r = await tg.call("sendPoll", chat_id=chat_id, question=f"{st['index']+1}-savol:\n{q['question']}",
                      options=q["options"], type="quiz", correct_option_id=q["correct"],
                      is_anonymous=False, open_period=TIME_PER_QUESTION)
    if not r.get("ok"):
        async with _lock:
            group_states.pop(chat_id, None)
        return
    pid = ((r["result"].get("poll") or {}).get("id"))
    now = int(time.time())
    async with _lock:
        st = group_states.get(chat_id)
        if st is not None:
            st["deadline"] = now + TIME_PER_QUESTION
            poll_map[pid] = ("group", chat_id, q["correct"], now)


async def next_group(tg: Telegram, chat_id: str) -> None:
    async with _lock:
        st = group_states.get(chat_id)
        if st is None:
            return
        st["index"] += 1
    await send_group_poll(tg, chat_id)


def _leaderboard(scores: dict, total: int) -> str:
    """O'rinlar bo'yicha reyting (medallar bilan)."""
    if not scores:
        return "❗ Hech kim to'g'ri javob bermadi."
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = []
    for i, (u, s) in enumerate(sorted(scores.items(), key=lambda x: x[1], reverse=True)[:30], start=1):
        badge = medals.get(i, f"{i}.")
        lines.append(f"{badge} {u} — <b>{s}</b>/{total} ✅")
    return "\n".join(lines)


async def finish_group(tg: Telegram, chat_id: str) -> None:
    async with _lock:
        st = group_states.pop(chat_id, None)
    if not st:
        return
    total = len(st.get("questions", []))
    board = _leaderboard(st.get("scores", {}) or {}, total)
    await tg.send_message(chat_id, f"🏁 <b>Test yakunlandi!</b>\n\n📊 <b>Natijalar:</b>\n{board}")


async def stop_group(tg: Telegram, chat_id: str) -> bool:
    async with _lock:
        st = group_states.pop(chat_id, None)
    if not st:
        return False
    total = len(st.get("questions", []))
    board = _leaderboard(st.get("scores", {}) or {}, total)
    await tg.send_message(chat_id, f"⛔ <b>Test to'xtatildi!</b>\n\n📊 <b>Natijalar:</b>\n{board}")
    return True


async def stop_solo(tg: Telegram, user_id: str) -> bool:
    """Shaxsiy chatdagi yakka testni to'xtatish."""
    async with _lock:
        st = solo_states.pop(user_id, None)
    if not st:
        return False
    total, correct = len(st.get("questions", [])), st.get("score", 0)
    done = st.get("index", 0)
    await tg.send_message(user_id, f"⛔ <b>Yakka test to'xtatildi.</b>\n"
                                   f"Javob berilgan: {done}/{total} · To'g'ri: {correct} ✅")
    return True


# ===================== poll javobi =====================
async def on_poll_answer(tg: Telegram, answer: dict) -> None:
    pid = answer.get("poll_id")
    async with _lock:
        data = poll_map.get(pid)
    if not data:
        return
    mode, owner_id, correct_id, _ = data
    user = answer.get("user") or {}
    uid = str(user.get("id"))
    options = answer.get("option_ids") or []
    name = f"@{user['username']}" if user.get("username") else \
        (" ".join(x for x in (user.get("first_name"), user.get("last_name")) if x).strip() or "Foydalanuvchi")

    # foydalanuvchini yozib qo'yamiz (guruhdagi javob beruvchi ham)
    async with dbm.Session() as db:
        await dbm.upsert_user(db, uid, user)
        await db.commit()

    key = (pid, uid)
    if mode == "group":
        async with _lock:
            st = group_states.get(owner_id)
            if not st or key in st["answered"]:
                return
            st["answered"].add(key)
            if options and options[0] == correct_id:
                st["scores"][name] = st["scores"].get(name, 0) + 1
        if options and options[0] == correct_id:
            async with dbm.Session() as db:
                await dbm.bump_stats(db, uid, correct=1)
                await db.commit()
    else:
        async with _lock:
            st = solo_states.get(owner_id)
            if not st or key in st["answered"]:
                return
            st["answered"].add(key)
            if options and options[0] == correct_id:
                st["score"] += 1
        if options and options[0] == correct_id:
            async with dbm.Session() as db:
                await dbm.bump_stats(db, owner_id, correct=1)
                await db.commit()
        await next_solo(tg, owner_id)


async def next_solo(tg: Telegram, user_id: str) -> None:
    async with _lock:
        st = solo_states.get(user_id)
        if st is None:
            return
        st["index"] += 1
    await send_solo_poll(tg, user_id)


# ===================== scheduler (guruh deadline) =====================
async def scheduler(tg: Telegram, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            now = int(time.time())
            async with _lock:
                for pid in [p for p, v in poll_map.items() if now - v[3] > POLL_TTL]:
                    poll_map.pop(pid, None)
                due = [cid for cid, st in list(group_states.items())
                       if st.get("deadline") and now >= st["deadline"]]
            for cid in due:
                await next_group(tg, cid)
        except Exception:  # noqa: BLE001
            log.exception("quiz scheduler xato")
        await asyncio.sleep(0.6)
