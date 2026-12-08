"""Kirayotgan Telegram update'larini qayta ishlash — menyu + admin + quiz."""
from __future__ import annotations

import logging
import os
import re

from bot import admin, ai, config, db as dbm, menu, pptx_build, quiz, slides
from bot.tg import Telegram

log = logging.getLogger("buyurtma.handler")

# Test yuklash holati (private): chat_id -> {"step", "file_bytes", ...}
UPLOAD: dict[str, dict] = {}

# Taqdimot generatsiyasi holati (private): chat_id -> {"key": "slides:...", "style": "..."}
GEN: dict[str, dict] = {}

# Taqdimot uslublari — AI ga qo'shimcha ko'rsatma sifatida uzatiladi.
_SLIDE_STYLES = {
    "slides:taqdimot": ("📊 Taqdimot (Slayd)", "Sodda, aniq, akademik slaydlar.", 8),
    "slides:3d": ("🧊 3D taqdimot",
                  "Zamonaviy, qatlamli, vizual kuchli slaydlar; "
                  "stat_grid va cards layoutlaridan ko'proq foydalaning.", 9),
    "slides:pro": ("🖼 Professional slayd",
                   "Konsalting darajasidagi professional slaydlar; "
                   "har slaydda bitta asosiy fikr, aniq struktura.", 10),
}


# Telefon raqamini qo'lda yozish kutilayotgan chatlar (inline oqim — reply-keyboardsiz).
PHONE: set[str] = set()
_PHONE_RE = re.compile(r"[+()\-\s]")


def phone_keyboard() -> dict:
    """Inline — chat ustidagi reply-keyboard emas."""
    return {"inline_keyboard": [[{"text": "📱 Telefon raqamni yuborish", "callback_data": "ask_phone"}]]}


def _valid_phone(raw: str) -> str | None:
    digits = _PHONE_RE.sub("", raw)
    if raw.strip().startswith("+"):
        digits = "+" + digits.lstrip("+")
    core = digits.lstrip("+")
    return digits if core.isdigit() and 7 <= len(core) <= 15 else None


async def _home(tg: Telegram, chat_id: str, greeting: bool = False, is_admin: bool = False) -> None:
    text = config.WELCOME if greeting else f"🏠 <b>{config.BRAND}</b> — bosh menyu"
    if is_admin:
        text += "\n\n🛠 Siz adminsiz — pastdagi «Admin panel» yoki /admin."
    await tg.send_message(chat_id, text, reply_markup=menu.main_keyboard(is_admin))


async def _after_gate(tg: Telegram, db, chat_id: str, uid: str) -> None:
    """Obuna tekshirib, o'tsa menyu ko'rsatadi."""
    if await quiz.gate(tg, db, chat_id, uid):
        await _home(tg, chat_id, greeting=True, is_admin=await admin.is_admin(db, chat_id))


# ===================== xabar =====================
async def _on_message(tg: Telegram, db, msg: dict) -> None:
    chat = msg.get("chat") or {}
    chat_id = str(chat["id"])
    chat_type = chat.get("type")
    frm = msg.get("from") or {}
    uid = str(frm.get("id") or chat_id)
    text = (msg.get("text") or "").strip()

    # kontakt (telefon)
    if msg.get("contact"):
        await dbm.upsert_user(db, chat_id, frm)
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        if u is not None:
            u.phone = msg["contact"].get("phone_number") or u.phone
        await tg.send_message(chat_id, "✅ Raqamingiz qabul qilindi! 🎉",
                              reply_markup={"remove_keyboard": True})
        await _after_gate(tg, db, chat_id, uid)
        return

    # telefon raqamni qo'lda yozish (inline oqim)
    if chat_id in PHONE and text and not text.startswith("/"):
        phone = _valid_phone(text)
        if not phone:
            await tg.send_message(chat_id, "❗ Raqam noto'g'ri. Masalan: <code>+998901234567</code>")
            return
        PHONE.discard(chat_id)
        await dbm.upsert_user(db, chat_id, frm)
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        if u is not None:
            u.phone = phone
        await tg.send_message(chat_id, "✅ Raqamingiz qabul qilindi! 🎉")
        await _after_gate(tg, db, chat_id, uid)
        return

    # guruhdagi hujjat/testlar emas — faqat private'da yozib boramiz
    if chat_type == "private":
        await dbm.upsert_user(db, chat_id, frm)

    # test fayl yuklash (private, upload rejimi)
    if msg.get("document") and chat_type == "private" and UPLOAD.get(chat_id, {}).get("step") == "wait_file":
        await _on_test_document(tg, chat_id, msg["document"])
        return

    # adminning PENDING matni (broadcast/search/channel/addadmin)
    if text and await admin.is_admin(db, chat_id) and await admin.handle_owner_text(tg, db, chat_id, text):
        return

    # test uchun fan nomi
    if (chat_type == "private" and UPLOAD.get(chat_id, {}).get("step") == "wait_subject"
            and text and not text.startswith("/")):
        await _on_test_subject(tg, chat_id, text)
        return

    # taqdimot mavzusi (generatsiya kutilmoqda)
    if chat_type == "private" and chat_id in GEN and text and not text.startswith("/"):
        await db.commit()  # generatsiya uzoq — tashqi tranzaksiyani ushlab turmaymiz
        await _run_generation(tg, chat_id, text)
        return

    # buyruqlar
    if text.startswith("/start"):
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        if chat_type == "private" and (u is None or not u.phone):
            await tg.send_message(chat_id, "✨ Xush kelibsiz! To'liq foydalanish uchun telefon raqamingizni "
                                           "yuboring 👇", reply_markup=phone_keyboard())
            return
        await _after_gate(tg, db, chat_id, uid)
    elif text in ("/admin", "/boshqaruv") and await admin.is_admin(db, chat_id):
        await admin.panel(tg, chat_id, db)
    elif text in ("/admin", "/boshqaruv"):
        await tg.send_message(chat_id, "❌ Bu bo'lim faqat admin uchun.")
    elif text == "/reklama" and await admin.is_admin(db, chat_id):
        await admin.start_broadcast(tg, chat_id)
    elif text == "/bekor":
        admin.PENDING.pop(chat_id, None)
        UPLOAD.pop(chat_id, None)
        GEN.pop(chat_id, None)
        PHONE.discard(chat_id)
        await tg.send_message(chat_id, "Bekor qilindi.")
    elif text == "/mystats":
        await _mystats(tg, db, chat_id)
    elif text == "/solo_test":
        if chat_type != "private":
            await tg.send_message(chat_id, "❗ /solo_test faqat shaxsiy chatda.")
            return
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        await _choose_subject(tg, chat_id, "solo")
    elif text == "/test_qoshish":
        if chat_type != "private":
            return
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        UPLOAD[chat_id] = {"step": "wait_file"}
        await tg.send_message(chat_id, "📝 .txt yoki .docx fayl yuboring:")
    elif text == "/start_test" and chat_type != "private":
        await _choose_subject(tg, chat_id, "group")
    elif text == "/stop_test" and chat_type != "private":
        if not await quiz.stop_group(tg, chat_id):
            await tg.send_message(chat_id, "❗ Hozir test yo'q.")
    elif text in ("/menu", "🏠 Bosh menyu") and chat_type == "private":
        await _home(tg, chat_id)
    elif chat_type == "private":
        await _home(tg, chat_id)


def _parse_topic(raw: str, default_n: int) -> tuple[str, int]:
    """«Mavzu, 12 slayd» -> (mavzu, 12). Son topilmasa default."""
    n = default_n
    m = re.search(r"(\d{1,2})\s*(?:slayd|slide|ta)?\s*$", raw.strip(), re.IGNORECASE)
    if m and 3 <= int(m.group(1)) <= 20:
        n = int(m.group(1))
        raw = raw[:m.start()].rstrip(" ,،-—")
    return raw.strip(), n


async def _run_generation(tg: Telegram, chat_id: str, raw: str) -> None:
    st = GEN.pop(chat_id, None) or {}
    topic, n = _parse_topic(raw, st.get("n", 8))
    if len(topic) < 3:
        await tg.send_message(chat_id, "❗ Mavzu juda qisqa. Qaytadan /start bosing yoki tugmani tanlang.")
        return
    style = st.get("style", "")
    status = await tg.send_message(chat_id, "⏳ Taqdimot tayyorlanmoqda…\n<i>Reja tuzilyapti…</i>")
    msg_id = (status.get("result") or {}).get("message_id")

    async def progress(text: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, f"⏳ Taqdimot tayyorlanmoqda…\n<i>{text}</i>")

    try:
        deck = await slides.generate(topic, slide_count=n, language="o'zbek",
                                     extra=style, progress=progress)
        if progress:
            await progress("Fayl yig'ilyapti…")
        data = pptx_build.build(deck)
    except ai.AIError as e:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, f"❌ {e}")
        else:
            await tg.send_message(chat_id, f"❌ {e}")
        return
    except Exception:  # noqa: BLE001
        log.exception("generatsiya xato: %s", topic)
        if msg_id:
            await tg.edit_message(chat_id, msg_id, "❌ Texnik xatolik. Birozdan keyin qayta urinib ko'ring.")
        return

    fname = re.sub(r"[^\w\s-]", "", topic)[:40].strip().replace(" ", "_") or "taqdimot"
    res = await tg.send_document(chat_id, data, f"{fname}.pptx",
                                 caption=f"✅ <b>{deck.get('title', topic)}</b>\n"
                                         f"📊 {len(deck.get('slides', []))} slayd — tayyor!")
    if msg_id:
        if res.get("ok"):
            await tg.edit_message(chat_id, msg_id, "✅ Taqdimot tayyor! 🎉")
        else:
            await tg.edit_message(chat_id, msg_id, "⚠️ Fayl yuborilmadi, qayta urinib ko'ring.")


async def _choose_subject(tg: Telegram, chat_id: str, mode: str) -> None:
    kb = quiz.subjects_keyboard(mode)
    if kb is None:
        await tg.send_message(chat_id, "❌ Hozircha testlar yo'q. /test_qoshish orqali qo'shing.")
        return
    await tg.send_message(chat_id, "📚 Fan tanlang:", reply_markup=kb)


async def _mystats(tg: Telegram, db, chat_id: str) -> None:
    u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
    if u is None:
        await tg.send_message(chat_id, "Avval /start bosing.")
        return
    await tg.send_message(chat_id, f"📊 <b>Statistikangiz</b>\n👤 {u.name or '—'}\n📞 {u.phone or 'kiritilmagan'}\n"
                                   f"📝 Tugatgan testlar: {u.tests_passed}\n✅ To'g'ri javoblar: {u.correct_answers} 💫")


# ----- test yuklash -----
async def _on_test_document(tg: Telegram, chat_id: str, doc: dict) -> None:
    fname = (doc.get("file_name") or "").lower()
    if not (fname.endswith(".txt") or fname.endswith(".docx")):
        await tg.send_message(chat_id, "❌ Faqat .txt yoki .docx.")
        return
    data = await tg.download_file(doc["file_id"])
    if data is None:
        await tg.send_message(chat_id, "❌ Faylni yuklab bo'lmadi (2MB gacha).")
        return
    ext = ".docx" if fname.endswith(".docx") else ".txt"
    tmp = os.path.join(quiz.TESTS_DIR, f"_tmp_{chat_id}{ext}")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        questions = quiz.load_tests(tmp)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if not questions:
        await tg.send_message(chat_id, "❌ Faylda yaroqli savol topilmadi.\n\nFormat: savol, so'ng 4 variant; "
                                       "to'g'risi oldida <code>+</code> yoki <code>*</code>.")
        UPLOAD.pop(chat_id, None)
        return
    UPLOAD[chat_id] = {"step": "wait_subject", "file_bytes": data, "ext": ext}
    await tg.send_message(chat_id, f"✅ Qabul qilindi! Savollar: {len(questions)} ta.\nFan nomini yozing:")


async def _on_test_subject(tg: Telegram, chat_id: str, subject: str) -> None:
    st = UPLOAD.get(chat_id) or {}
    filename, path = quiz.unique_path(subject)
    try:
        with open(path, "wb") as f:
            f.write(st.get("file_bytes", b""))
    except OSError:
        await tg.send_message(chat_id, "❌ Saqlab bo'lmadi.")
        UPLOAD.pop(chat_id, None)
        return
    UPLOAD.pop(chat_id, None)
    await tg.send_message(chat_id, f"✅ Test qo'shildi!\n📄 {filename} 💫")


# ===================== callback =====================
async def _on_callback(tg: Telegram, db, cq: dict) -> None:
    data = cq.get("data") or ""
    m = cq.get("message") or {}
    chat = m.get("chat") or {}
    chat_id = str(chat.get("id") or "")
    message_id = m.get("message_id")
    cq_id = cq["id"]
    frm = cq.get("from") or {}
    uid = str(frm.get("id") or chat_id)
    if (chat.get("type")) == "private":
        await dbm.upsert_user(db, chat_id, frm)

    if data.startswith("adm:"):
        if await admin.handle_callback(tg, db, chat_id, message_id, data):
            await tg.answer_callback(cq_id)
            return

    if data == "check_sub":
        _enabled, channels = await quiz.sub_config(db)
        if await quiz.is_subscribed(tg, channels, uid):
            await tg.answer_callback(cq_id, "✅ Obuna tasdiqlandi!")
            await _home(tg, chat_id, greeting=True)
        else:
            await tg.answer_callback(cq_id, "❌ Hali barcha kanallarga obuna bo'lmadingiz!", alert=True)
        return

    if data == "ask_phone":
        await tg.answer_callback(cq_id)
        PHONE.add(chat_id)
        await tg.send_message(chat_id, "📱 Telefon raqamingizni yozib yuboring "
                                       "(masalan: <code>+998901234567</code>):")
        return

    if data == "openadmin":
        await tg.answer_callback(cq_id)
        if await admin.is_admin(db, chat_id):
            await admin.panel(tg, chat_id, db)
        return

    if data == "home":
        await tg.answer_callback(cq_id)
        await tg.edit_message(chat_id, message_id, f"🏠 <b>{config.BRAND}</b> — bosh menyu",
                              reply_markup=menu.main_keyboard(await admin.is_admin(db, chat_id)))
        return

    if data.startswith(("solo:", "group:")):
        await tg.answer_callback(cq_id)
        mode, filename = data.split(":", 1)
        if mode == "solo":
            await quiz.start_solo(tg, chat_id, filename)
        else:
            await quiz.start_group(tg, chat_id, filename)
        return

    if data.startswith("act:"):
        key = data.split(":", 1)[1]
        await tg.answer_callback(cq_id)
        await _on_action(tg, db, chat_id, uid, key)
        return

    await tg.answer_callback(cq_id)


async def _on_action(tg: Telegram, db, chat_id: str, uid: str, key: str) -> None:
    if key == "tool:quiz":
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        await _choose_subject(tg, chat_id, "solo")
        return
    if key in _SLIDE_STYLES:
        label, style, n = _SLIDE_STYLES[key]
        if not ai.has_any_key():
            await tg.send_message(chat_id, "⚠️ AI hali ulanmagan. Admin <code>buyurtma/.env</code> ga "
                                           "AI kaliti (masalan GEMINI_API_KEY) qo'yishi kerak.")
            return
        GEN[chat_id] = {"key": key, "style": style, "n": n}
        await tg.send_message(chat_id, f"<b>{label}</b>\n\nTaqdimot <b>mavzusini</b> yozing "
                                       "(masalan: «Raqamli iqtisodiyot»).\n\nIxtiyoriy: mavzudan keyin "
                                       "slaydlar sonini qo'shing — «Amir Temur, 12 slayd».\n\n/bekor — bekor qilish.")
        return
    if key == "u:balance":
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        await tg.send_message(chat_id, f"💰 Balans: <b>{u.balance if u else 0}</b> kredit")
        return
    if key == "u:files":
        await tg.send_message(chat_id, "📁 Fayllaringiz tez orada shu yerda bo'ladi.")
        return
    if key == "u:settings":
        await tg.send_message(chat_id, "⚙️ Sozlamalar tez orada.")
        return
    if key == "u:free":
        await tg.send_message(chat_id, "🆓 Bepul kredit olish tez orada.")
        return
    await tg.send_message(chat_id, f"<b>{menu.label_of(key)}</b> tanlandi.\nMavzuni yozing — generatsiya "
                                   "keyingi bosqichda ulanadi.")


# ===================== dispatch =====================
async def handle_update(tg: Telegram, update: dict) -> None:
    if "poll_answer" in update:
        await quiz.on_poll_answer(tg, update["poll_answer"])
        return
    async with dbm.Session() as db:
        try:
            if "message" in update:
                await _on_message(tg, db, update["message"])
            elif "callback_query" in update:
                await _on_callback(tg, db, update["callback_query"])
            await db.commit()
        except Exception:  # noqa: BLE001
            await db.rollback()
            log.exception("update %s xato", update.get("update_id"))
