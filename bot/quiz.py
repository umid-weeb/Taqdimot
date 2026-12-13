"""Quiz / Test dvigateli — buyurtmachining `1bot.py` kodidan ko'chirilgan, async qilingan.

Parsing funksiyalari (load_tests/parse_block/…) deyarli o'zgarmagan — ular sof Python.
Telegram chaqiruvlari bizning async `Telegram` mijozimizga o'tkazilgan. Holat
(solo/guruh testlari, poll_map) xotirada — bitta jarayon uchun yetarli.

Token hech qayerda yozilmagan: `.env` dan olinadi (config).
"""
from __future__ import annotations

import asyncio
import html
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
IDLE_STOP = 3            # guruhda ketma-ket shuncha savolga hech kim javob bermasa — test to'xtaydi
SEND_TRIES = 3           # savol yuborilmasa (Telegram rad etdi) — keyingisi bilan shuncha urinish
Q_MAX, OPT_MAX = 300, 100   # Telegram sendPoll chegaralari (savol / variant uzunligi)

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


def test_path(filename: str) -> str | None:
    """Faqat tests/ ichidagi ro'yxatdagi fayl. callback_data mijozda soxtalashtirilishi mumkin
    («../../.env») — shuning uchun nom ro'yxat bilan solishtiriladi."""
    if not filename or os.path.basename(filename) != filename or filename not in list_test_files():
        return None
    return os.path.join(TESTS_DIR, filename)


def _esc(s) -> str:
    return html.escape(str(s or ""), quote=False)


def _display_name(user: dict, fallback: str = "Foydalanuvchi") -> str:
    if user.get("username"):
        return f"@{user['username']}"
    return " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x).strip() or fallback


async def _send_quiz(tg: Telegram, chat_id: str, num: int, q: dict, **extra) -> dict:
    """Telegram chegaralariga moslab quiz yuboradi: savol 300 belgidan uzun bo'lsa matn alohida
    xabar bilan, pollda qisqa sarlavha; 100 belgidan uzun variant qisqartiriladi. Aks holda
    Telegram sendPoll'ni rad etadi va test jim to'xtab qolardi."""
    question = f"{num}-savol:\n{q['question']}"
    if len(question) > Q_MAX:
        await tg.send_message(chat_id, f"<b>{num}-savol:</b>\n{_esc(q['question'])}")
        question = f"{num}-savol (matni yuqorida)"
    options = [o if len(o) <= OPT_MAX else o[:OPT_MAX - 1] + "…" for o in q["options"]]
    return await tg.call("sendPoll", chat_id=chat_id, question=question, options=options, type="quiz",
                         correct_option_id=q["correct"], is_anonymous=False, **extra)


def _skippable(r: dict) -> bool:
    """Telegram aynan shu savolni rad etdi (400) — uni o'tkazib, keyingisini yuborish mumkin.
    Tarmoq uzilishi / 429 urinishlari tugashi / 403 (bot bloklangan) — o'tkazmaymiz: savol jim
    yo'qolmasin, test natija bilan to'xtaydi."""
    return r.get("error_code") == 400


def _fatal(r: dict) -> bool:
    """Bot bloklangan / guruhdan chiqarilgan — xabar yuborish ham befoyda."""
    return r.get("error_code") == 403


# ===================== solo test =====================
async def start_solo(tg: Telegram, user_id: str, filename: str) -> int:
    """Yakka testni boshlaydi. Qaytaradi: savollar soni (0 = boshlanmadi)."""
    path = test_path(filename)
    if path is None:
        await tg.send_message(user_id, "❌ Fayl topilmadi.")
        return 0
    questions = load_tests(path)
    if not questions:
        await tg.send_message(user_id, "❌ Bu faylda yaroqli test topilmadi.")
        return 0
    random.shuffle(questions)
    questions = questions[:QUESTIONS_COUNT]
    async with _lock:
        # poll_id — hozirgi savol: eski (oldingi testdan qolgan) pollga javob yangi testni surmaydi
        solo_states[user_id] = {"questions": questions, "index": 0, "score": 0, "answered": set(),
                                "test_name": filename, "poll_id": None}
    await tg.send_message(user_id, f"🧑‍💻 Yakka test boshlandi! Savollar: {len(questions)} ta 💫")
    await send_solo_poll(tg, user_id)
    return len(questions)


async def send_solo_poll(tg: Telegram, user_id: str) -> None:
    r: dict = {}
    for _ in range(SEND_TRIES):
        async with _lock:
            st = solo_states.get(user_id)
            if st is None:
                return
            idx = st["index"]
            q = None if idx >= len(st["questions"]) else st["questions"][idx]
        if q is None:
            await finish_solo(tg, user_id)
            return
        r = await _send_quiz(tg, user_id, idx + 1, q)
        if r.get("ok"):
            pid = (r["result"].get("poll") or {}).get("id")
            async with _lock:
                st = solo_states.get(user_id)
                if st is not None and st["index"] == idx:
                    st["poll_id"] = pid
                    poll_map[pid] = ("solo", user_id, q["correct"], int(time.time()))
            return
        log.warning("solo savol yuborilmadi (uid=%s, %s-savol): %s", user_id, idx + 1, r.get("description"))
        if not _skippable(r):
            break
        async with _lock:            # shu savolni o'tkazib, keyingisini urinamiz
            st = solo_states.get(user_id)
            if st is None or st["index"] != idx:
                return
            st["index"] += 1
    async with _lock:
        st = solo_states.pop(user_id, None)
    if st and not _fatal(r):
        await tg.send_message(user_id, "⚠️ Savollarni yuborib bo'lmadi — test to'xtatildi. "
                                       f"To'g'ri: {st['score']} ✅")


async def finish_solo(tg: Telegram, user_id: str) -> None:
    async with _lock:
        st = solo_states.pop(user_id, None)
    if not st:
        return
    total, correct = len(st["questions"]), st["score"]
    percent = int(correct / total * 100) if total else 0
    # natija avval (DB band bo'lsa ham kutmasin), statistika keyin
    await tg.send_message(user_id, f"✅ Test tugadi! 🎉\n\nTo'g'ri: {correct}\nXato: {total - correct}\n"
                                   f"Foiz: {percent}% 💫")
    try:
        async with dbm.Session() as db:
            await dbm.bump_stats(db, user_id, finished=1)
            await db.commit()
    except Exception:  # noqa: BLE001 — natija yuborilgan, statistika yozilmasa ham mayli
        log.exception("solo yakun statistikasi yozilmadi (uid=%s)", user_id)


# ===================== guruh test =====================
async def start_group(tg: Telegram, chat_id: str, filename: str, *, group_title: str = "",
                      starter: dict | None = None, admin_ids=()) -> int:
    """Guruh testini boshlaydi. Qaytaradi: savollar soni (0 = boshlanmadi yoki allaqachon ketmoqda)."""
    path = test_path(filename)
    if path is None:
        await tg.send_message(chat_id, "❌ Fayl topilmadi.")
        return 0
    questions = load_tests(path)
    if not questions:
        await tg.send_message(chat_id, "❌ Bu faylda yaroqli test topilmadi.")
        return 0
    random.shuffle(questions)
    questions = questions[:QUESTIONS_COUNT]
    async with _lock:
        if chat_id in group_states:
            busy = True
        else:
            busy = False
            # poll_id/msg_id — hozirgi savol; cur — unga javob berganlar (uid); required — oldingi
            # savolga javob berganlar: ularning hammasi javob bersa, 30 s kutmay keyingisiga o'tiladi.
            # scores/names — uid bo'yicha (bir xil ismli ikki kishi qo'shilib ketmasin).
            group_states[chat_id] = {"questions": questions, "index": 0, "scores": {}, "names": {},
                                     "answered": set(), "deadline": 0, "test_name": filename,
                                     "poll_id": None, "msg_id": None, "cur": set(), "required": set(),
                                     "miss": {}, "idle": 0}
    if busy:
        # ikkinchi /start_test birinchisining ballarini o'chirib yuborardi
        await tg.send_message(chat_id, "❗ Bu guruhda test allaqachon ketmoqda. "
                                       "Yangisini boshlash uchun avval /stop_test.")
        return 0
    starter = starter or {}
    who = _esc(_display_name(starter, "—"))
    announce = (f"🟦 <b>GURUH TESTI BOSHLANDI</b>\n"
                f"👤 Boshladi: {who}\n"
                f"👥 Guruh: {_esc(group_title) or '—'}\n"
                f"📄 Test: {_esc(filename)}\n"
                f"⏳ Har savol: {TIME_PER_QUESTION}s  ·  📌 Savollar: {len(questions)}")
    await tg.send_message(chat_id, announce)
    # adminlarga qaysi guruhda test boshlanganini bildiramiz
    note = (f"🟦 <b>Guruhda test boshlandi</b>\n"
            f"👥 {_esc(group_title) or '—'}\n🆔 <code>{_esc(chat_id)}</code>\n"
            f"👤 Boshladi: {who} (<code>{_esc(starter.get('id', '—'))}</code>)\n"
            f"📄 {_esc(filename)} · 📌 {len(questions)} savol")
    for aid in admin_ids:
        if str(aid) != str(chat_id):
            await tg.send_message(aid, note)
    await send_group_poll(tg, chat_id)
    return len(questions)


async def send_group_poll(tg: Telegram, chat_id: str) -> None:
    r: dict = {}
    for _ in range(SEND_TRIES):
        async with _lock:
            st = group_states.get(chat_id)
            if st is None:
                return
            idx = st["index"]
            q = None if idx >= len(st["questions"]) else st["questions"][idx]
        if q is None:
            await finish_group(tg, chat_id)
            return
        r = await _send_quiz(tg, chat_id, idx + 1, q, open_period=TIME_PER_QUESTION)
        if r.get("ok"):
            pid = (r["result"].get("poll") or {}).get("id")
            now = int(time.time())
            async with _lock:
                st = group_states.get(chat_id)
                if st is not None and st["index"] == idx:
                    st["deadline"] = now + TIME_PER_QUESTION
                    st["poll_id"] = pid
                    st["msg_id"] = (r["result"] or {}).get("message_id")
                    st["cur"] = set()
                    poll_map[pid] = ("group", chat_id, q["correct"], now)
            return
        log.warning("guruh savoli yuborilmadi (chat=%s, %s-savol): %s", chat_id, idx + 1, r.get("description"))
        if not _skippable(r):
            break
        async with _lock:            # shu savolni o'tkazib, keyingisini urinamiz
            st = group_states.get(chat_id)
            if st is None or st["index"] != idx:
                return
            st["index"] += 1
    async with _lock:
        st = group_states.pop(chat_id, None)
    if st and not _fatal(r):
        await tg.send_message(chat_id, "⚠️ <b>Savollarni yuborib bo'lmadi — test to'xtatildi.</b>\n\n"
                                       f"📊 <b>Natijalar:</b>\n{_board(st)}")


async def next_group(tg: Telegram, chat_id: str, expected_pid: str | None = None) -> None:
    """Keyingi savolga o'tish. `expected_pid` — qaysi savol tugayotgani: scheduler (deadline) va
    «hamma javob berdi» bir vaqtda chaqirsa ham savol ikki marta surilmaydi (faqat birinchisi o'tadi)."""
    idle_stop = None
    async with _lock:
        st = group_states.get(chat_id)
        if st is None or st["poll_id"] is None or (expected_pid is not None and st["poll_id"] != expected_pid):
            return
        old_msg = st["msg_id"]
        # keyingi savolda kutiladiganlar: shu savolga javob berganlar + bitta savolni o'tkazib
        # yuborganlar. Ketma-ket 2 savolga javob bermagan ro'yxatdan tushadi (aks holda har savol
        # u uchun 30 s kutardi), qayta javob bersa — qaytadi. Bitta qiyin savol (faqat 1 kishi
        # ulgurgan) qolganlarni chiqarib yubormaydi. Hech kim javob bermagan bo'lsa — o'zgarmaydi.
        if st["cur"]:
            st["idle"] = 0
            miss = st["miss"]
            for u in st["required"] | st["cur"]:
                miss[u] = 0 if u in st["cur"] else miss.get(u, 0) + 1
            st["required"] = {u for u in st["required"] | st["cur"] if miss[u] < 2}
        else:
            st["idle"] += 1
        early = bool(st["deadline"]) and int(time.time()) < st["deadline"]
        st["poll_id"] = None              # yangi savol yuborilguncha eski savolga javoblar hisoblanmaydi
        st["deadline"] = 0
        st["index"] += 1
        if st["idle"] >= IDLE_STOP and st["index"] < len(st["questions"]):
            # tashlab ketilgan test 50 savol × 30 s = 25 daqiqa guruhga poll yuborib turardi
            idle_stop = group_states.pop(chat_id)
    if idle_stop is not None:
        await tg.send_message(chat_id, f"⏸ <b>Ketma-ket {IDLE_STOP} ta savolga hech kim javob bermadi — "
                                       f"test to'xtatildi.</b>\nQayta boshlash: /start_test\n\n"
                                       f"📊 <b>Natijalar:</b>\n{_board(idle_stop)}")
        return
    await send_group_poll(tg, chat_id)
    if early and old_msg:
        # eski savol hali ochiq (open_period tugamagan) — yopamiz, kech javob chalg'itmasin.
        # Keyingi savol allaqachon yuborilgan, bu chaqiruv kutishga qo'shilmaydi.
        await tg.call("stopPoll", chat_id=chat_id, message_id=old_msg)


def _leaderboard(scores: dict, total: int, names: dict | None = None) -> str:
    """O'rinlar bo'yicha reyting (medallar bilan). scores: uid -> ball, names: uid -> ism."""
    if not scores:
        return "❗ Hech kim to'g'ri javob bermadi."
    names = names or {}
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = []
    for i, (u, s) in enumerate(sorted(scores.items(), key=lambda x: x[1], reverse=True)[:30], start=1):
        badge = medals.get(i, f"{i}.")
        # ism HTML'da: «<» yoki «&» bo'lsa Telegram butun natija xabarini rad etardi
        lines.append(f"{badge} {_esc(names.get(u, u))} — <b>{s}</b>/{total} ✅")
    return "\n".join(lines)


def _board(st: dict) -> str:
    return _leaderboard(st.get("scores", {}) or {}, len(st.get("questions", [])), st.get("names"))


async def finish_group(tg: Telegram, chat_id: str) -> None:
    async with _lock:
        st = group_states.pop(chat_id, None)
    if not st:
        return
    await tg.send_message(chat_id, f"🏁 <b>Test yakunlandi!</b>\n\n📊 <b>Natijalar:</b>\n{_board(st)}")


async def stop_group(tg: Telegram, chat_id: str) -> bool:
    async with _lock:
        st = group_states.pop(chat_id, None)
    if not st:
        return False
    await tg.send_message(chat_id, f"⛔ <b>Test to'xtatildi!</b>\n\n📊 <b>Natijalar:</b>\n{_board(st)}")
    if st.get("poll_id") and st.get("msg_id"):
        await tg.call("stopPoll", chat_id=chat_id, message_id=st["msg_id"])   # ochiq savolni yopamiz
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
    name = _display_name(user)

    is_correct = bool(options) and options[0] == correct_id
    key = (pid, uid)
    # Tartib muhim: avval xotiradagi ball, KEYIN darhol keyingi savol, eng oxirida DB yozuvi.
    # Avval DB birinchi edi — SQLite band bo'lsa (generatsiya, broadcast) keyingi savol shu
    # qulfni kutardi. Yozuv shu update ichida qoladi (fon task emas) — tartib va ballar buzilmaydi.
    advance_pid = None
    if mode == "group":
        async with _lock:
            st = group_states.get(owner_id)
            # pid hozirgi savol emas — u allaqachon yopilgan (keyingisiga o'tilgan): hisoblanmaydi
            if not st or key in st["answered"] or st["poll_id"] != pid:
                return
            st["answered"].add(key)
            st["cur"].add(uid)
            st["names"][uid] = name
            if is_correct:
                st["scores"][uid] = st["scores"].get(uid, 0) + 1
            if st["required"] and st["required"] <= st["cur"]:
                advance_pid = pid         # oldingi savol qatnashchilarining hammasi javob berdi
        if advance_pid:
            await next_group(tg, owner_id, expected_pid=advance_pid)
        stats_uid = uid
    else:
        async with _lock:
            st = solo_states.get(owner_id)
            # eski poll (to'xtatilgan / qayta boshlangan testdan) yangi testni surmasin
            if not st or key in st["answered"] or st.get("poll_id") != pid:
                return
            st["answered"].add(key)
            st["poll_id"] = None
            if is_correct:
                st["score"] += 1
        await next_solo(tg, owner_id)
        stats_uid = owner_id

    # foydalanuvchini yozib qo'yamiz (guruhdagi javob beruvchi ham) + to'g'ri javob statistikasi
    try:
        async with dbm.Session() as db:
            await dbm.upsert_user(db, uid, user)
            if is_correct:
                await dbm.bump_stats(db, stats_uid, correct=1)
            await db.commit()
    except Exception:  # noqa: BLE001 — statistika yozilmasa ham test davom etadi
        log.exception("quiz statistikasi yozilmadi (uid=%s)", uid)


async def next_solo(tg: Telegram, user_id: str) -> None:
    async with _lock:
        st = solo_states.get(user_id)
        if st is None:
            return
        st["index"] += 1
    await send_solo_poll(tg, user_id)


# ===================== scheduler (guruh deadline) =====================
_tasks: set = set()


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_done)


def _done(t: asyncio.Task) -> None:
    _tasks.discard(t)
    if not t.cancelled() and t.exception() is not None:
        log.error("quiz: keyingi savolga o'tishda xato", exc_info=t.exception())


async def scheduler(tg: Telegram, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            now = int(time.time())
            async with _lock:
                # hozirgi savollar o'chirilmaydi: yakka testda savol ustida 20 daqiqadan ko'p
                # o'ylagan foydalanuvchining javobi yo'qolib, test osilib qolardi
                live = {st.get("poll_id") for st in solo_states.values()}
                live |= {st.get("poll_id") for st in group_states.values()}
                for pid in [p for p, v in poll_map.items() if now - v[3] > POLL_TTL and p not in live]:
                    poll_map.pop(pid, None)
                due = [(cid, st["poll_id"]) for cid, st in list(group_states.items())
                       if st.get("deadline") and now >= st["deadline"]]
            # har guruh alohida task: bitta sekin / 429 kutayotgan chat boshqalarning deadline'ini
            # kechiktirmasin. expected_pid ikki marta surilishdan saqlaydi.
            for cid, pid in due:
                _spawn(next_group(tg, cid, expected_pid=pid))
        except Exception:  # noqa: BLE001
            log.exception("quiz scheduler xato")
        await asyncio.sleep(0.6)
