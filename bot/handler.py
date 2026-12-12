"""Kirayotgan Telegram update'larini qayta ishlash — menyu + admin + quiz."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time

from bot import (admin, ai, artdirect, bundles, config, db as dbm, designs, docs, infografika, krosvord, titul,
                 menu, partner, pptx_build, pricing, quiz, slides)
from bot.tg import Telegram

log = logging.getLogger("buyurtma.handler")

# Test yuklash holati (private): chat_id -> {"step", "file_bytes", ...}
UPLOAD: dict[str, dict] = {}

# Taqdimot generatsiyasi holati (private): chat_id -> {"key": "slides:...", "style": "..."}
GEN: dict[str, dict] = {}

# Vosita/hujjat generatsiyasi holati (mavzu kutilmoqda): chat_id -> {"key": "tool:...|doc:..."}
JOB: dict[str, dict] = {}

# AI test yaratish holati (admin mavzu kutilmoqda): chat_id -> True
TGEN: dict[str, bool] = {}

# Foydalanuvchi o'zi test yaratmoqchi (mavzu kutilmoqda): chat_id -> True.
# Admin TGEN'idan farqi: tayyor testni darhol yechishga o'tkazadi, umumiy bankka qo'shmaydi.
UGEN: dict[str, bool] = {}

# Deep-link orqali kelgan taklif (referral): yangi user chat_id -> taklif qilgan chat_id
PENDING_REF: dict[str, str] = {}

_BOT_USERNAME = ""


async def _bot_username(tg: Telegram) -> str:
    """Bot @username (referral havolasi uchun) — bir marta olinadi, keshlanadi."""
    global _BOT_USERNAME
    if not _BOT_USERNAME:
        try:
            me = await tg.get_me()
            _BOT_USERNAME = ((me.get("result") or {}).get("username")) or ""
        except Exception:  # noqa: BLE001
            _BOT_USERNAME = ""
    return _BOT_USERNAME


def _file_id_of(res: dict) -> tuple[str, str]:
    """Telegram javobidan file_id va turini ajratadi (document yoki photo)."""
    r = (res or {}).get("result") or {}
    if r.get("document"):
        return r["document"].get("file_id", ""), "document"
    if r.get("photo"):
        photos = r["photo"] or []
        if photos:
            return photos[-1].get("file_id", ""), "photo"  # eng katta o'lcham
    return "", "document"


async def _user_lang(chat_id: str) -> str:
    """Foydalanuvchining tanlagan generatsiya tili (kod: uz/ru/en), standart uz."""
    try:
        async with dbm.Session() as db:
            u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
            return (getattr(u, "language", "uz") or "uz") if u else "uz"
    except Exception:  # noqa: BLE001
        return "uz"


async def _load_titul(chat_id: str) -> dict:
    try:
        async with dbm.Session() as db:
            u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
            return titul.loads(getattr(u, "titul", "")) if u else {}
    except Exception:  # noqa: BLE001
        return {}


async def _save_titul(db, chat_id: str, info: dict) -> None:
    """`db` berilsa — shu sessiyada; aks holda o'z qisqa sessiyasi (generatsiyadan oldin)."""
    async def _do(s):
        u = (await s.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        if u is not None:
            u.titul = titul.dumps(info)
            await s.commit()
    try:
        if db is not None:
            await _do(db)
        else:
            async with dbm.Session() as s:
                await _do(s)
    except Exception:  # noqa: BLE001 — saqlanmasa ham ish yoziladi
        log.exception("titul saqlanmadi")


async def _record(chat_id: str, kind: str, topic: str, res: dict) -> None:
    """Yuborilgan faylni «Mening fayllarim» uchun qisqa alohida tranzaksiyada yozib qo'yadi."""
    file_id, ftype = _file_id_of(res)
    if not file_id:
        return
    try:
        async with dbm.Session() as db2:
            await dbm.add_generation(db2, chat_id, kind, topic, file_id, ftype)
            await db2.commit()
    except Exception:  # noqa: BLE001 — tarix yozilmasa ham generatsiya buzilmaydi
        log.warning("fayl tarixi yozilmadi: %s", chat_id)

# Mijozga ko'rsatiladigan umumiy texnik xato (xom xato/kalit/URL hech qachon ko'rinmaydi).
USER_BUSY = ("⚠️ Hurmatli mijoz, xizmatda vaqtincha texnik nosozlik yuz berdi.\n"
             "Tez orada hal qilinadi — biroz o'tib qayta urinib ko'ring. Noqulaylik uchun uzr. 🙏")


async def _notify_admins(tg: Telegram, detail: str) -> None:
    """Texnik xatoni faqat adminlarga yuboradi (mijoz ko'rmaydi)."""
    for cid in config.ADMIN_CHAT_IDS:
        try:
            await tg.send_message(cid, f"🛠 <b>Texnik xato (admin)</b>\n{detail}")
        except Exception:  # noqa: BLE001
            log.warning("admin xabari yuborilmadi: %s", cid)

# Guruhdagi quiz qo'llanmasi (guruhda buyurtmachi menyusi ko'rsatilmaydi).
GROUP_HELP = (
    "📌 <b>Quiz bot — guruh qo'llanmasi</b>\n\n"
    "👥 <b>Guruhda test:</b>\n"
    "1) Botni guruhga admin qilib qo'shing\n"
    "2) /start_test — fan tanlang\n"
    "3) Har savolga 30 soniya, keyin keyingisi\n"
    "4) /stop_test — testni yakunlash va natijalar (reyting)\n\n"
    "🧑‍💻 Yakka test uchun botga shaxsiy yozing: /solo_test"
)

# Taqdimot uslublari — AI ga qo'shimcha ko'rsatma sifatida uzatiladi.
_SLIDE_STYLES = {
    "slides:taqdimot": ("🖥️ Taqdimot (Slayd)", "Sodda, aniq, akademik slaydlar.", 8),
    "slides:3d": ("🧊 3D taqdimot",
                  "Zamonaviy, qatlamli, vizual kuchli 3D slaydlar; raqamlar uchun "
                  "stat_grid, g'oyalar uchun cards va two_column layoutlaridan ko'proq foydalaning.", 12),
    "slides:pro": ("💼 Professional slayd",
                   "Konsalting darajasidagi professional slaydlar; "
                   "har slaydda bitta asosiy fikr, aniq struktura.", 13),
}


def contact_keyboard() -> dict:
    """Pastki tugma — bosilganda Telegram telefon raqamini avtomatik ulashadi (request_contact)."""
    return {"keyboard": [[{"text": "📲 Telefon raqamni ulashish", "request_contact": True}]],
            "resize_keyboard": True, "one_time_keyboard": True}


async def _home(tg: Telegram, chat_id: str, greeting: bool = False, is_admin: bool = False) -> None:
    text = config.WELCOME if greeting else f"🏠 <b>{config.BRAND}</b> — bosh menyu"
    if is_admin:
        text += "\n\n🛠 Siz adminsiz — pastdagi «Admin panel» yoki /admin."
    await tg.send_message(chat_id, text, reply_markup=menu.main_keyboard(is_admin))


async def _after_gate(tg: Telegram, db, chat_id: str, uid: str) -> None:
    """Obuna tekshirib, o'tsa menyu ko'rsatadi."""
    if await quiz.gate(tg, db, chat_id, uid):
        await _home(tg, chat_id, greeting=True, is_admin=await admin.is_admin(db, chat_id))


def _is_nav(text: str) -> bool:
    """Matn navigatsiya tugmasi yoki buyruqmi (ya'ni PENDING kiritma EMAS)."""
    t = (text or "").strip()
    if not t:
        return False
    if t.startswith("/"):
        return True
    return (menu.key_for_label(t) is not None
            or t in (menu.ADMIN_LABEL, admin.BACK_LABEL, "🏠 Bosh menyu", "/menu")
            or t in admin.NAV_LABELS)


# ===================== xabar =====================
async def _on_message(tg: Telegram, db, msg: dict) -> None:
    chat = msg.get("chat") or {}
    chat_id = str(chat["id"])
    chat_type = chat.get("type")
    frm = msg.get("from") or {}
    uid = str(frm.get("id") or chat_id)
    text = (msg.get("text") or "").strip()

    # kontakt (telefon) — ro'yxatdan o'tish yakunlanadi
    if msg.get("contact"):
        await dbm.upsert_user(db, chat_id, frm)
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        phone = msg["contact"].get("phone_number")
        was_registered = bool(u and u.phone)  # avval ham ro'yxatdan o'tganmi?
        if u is not None and phone:
            u.phone = phone or u.phone
        # referral mukofoti — faqat birinchi ro'yxatdan o'tishda, bir marta
        ref = PENDING_REF.pop(chat_id, None)
        if ref and not was_registered and u is not None and not u.referred_by:
            referrer = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == ref))).first()
            if referrer is not None and referrer.chat_id != chat_id:
                u.referred_by = ref
                u.balance = (u.balance or 0) + config.REFERRAL_WELCOME
                referrer.balance = (referrer.balance or 0) + config.REFERRAL_BONUS
                try:
                    await tg.send_message(ref, f"🎉 Yangi do'st taklifingiz orqali qo'shildi! "
                                               f"+{pricing.fmt(config.REFERRAL_BONUS)}. Rahmat!")
                except Exception:  # noqa: BLE001
                    pass
        await db.commit()
        # OsonSlayd bazasiga mirror (fire-and-forget; sozlanmagan bo'lsa no-op)
        name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x).strip() or (u.name if u else "")
        partner.mirror_user(telegram_id=uid, name=name, username=frm.get("username") or "",
                            phone=phone or (u.phone if u else ""))
        await tg.send_message(chat_id, "✅ Raqamingiz qabul qilindi! 🎉",
                              reply_markup={"remove_keyboard": True})
        if config.OSONSLAYD_BOT_URL:
            await tg.send_message(chat_id, "➕ <b>OsonSlayd</b> — hujjat, taqdimot va kurs ishlari uchun to'liq "
                                           "platforma. Oching va bepul sinab ko'ring 👇",
                                  reply_markup={"inline_keyboard": [[
                                      {"text": "🚀 OsonSlayd'ni ochish", "url": config.OSONSLAYD_BOT_URL}]]})
        await _after_gate(tg, db, chat_id, uid)
        return

    # guruhdagi hujjat/testlar emas — faqat private'da yozib boramiz
    if chat_type == "private":
        await dbm.upsert_user(db, chat_id, frm)

    # MUHIM: navigatsiya tugmasi yoki buyruq hech qachon PENDING kiritma (kalit, reklama,
    # mavzu, fan nomi) sifatida yutilmaydi — tugmaga bosilsa, kutilayotgan holat bekor bo'lib,
    # tugma o'z vazifasini bajaradi. (Avval tugma matni API kalit bo'lib saqlanib qolar edi.)
    if chat_type == "private" and _is_nav(text):
        admin.PENDING.pop(chat_id, None)
        UPLOAD.pop(chat_id, None)
        GEN.pop(chat_id, None)
        JOB.pop(chat_id, None)
        TGEN.pop(chat_id, None)
        UGEN.pop(chat_id, None)

    # test fayl yuklash (private, upload rejimi)
    if msg.get("document") and chat_type == "private" and UPLOAD.get(chat_id, {}).get("step") == "wait_file":
        await _on_test_document(tg, chat_id, msg["document"])
        return

    # adminning PENDING matni (broadcast/search/channel/addadmin)
    if (text and await admin.is_admin(db, chat_id)
            and await admin.handle_owner_text(tg, db, chat_id, text, msg.get("message_id"))):
        return

    # test uchun fan nomi
    if (chat_type == "private" and UPLOAD.get(chat_id, {}).get("step") == "wait_subject"
            and text and not text.startswith("/")):
        await _on_test_subject(tg, chat_id, text)
        return

    # taqdimot mavzusi (dizayn tanlangandan keyin generatsiya kutilmoqda)
    if (chat_type == "private" and GEN.get(chat_id, {}).get("await_topic")
            and text and not text.startswith("/")):
        await db.commit()  # generatsiya uzoq — tashqi tranzaksiyani ushlab turmaymiz
        await _run_generation(tg, chat_id, text)
        return

    # vosita/hujjat mavzusi (krosvord, infografika, insho, referat, kurs ishi...)
    if chat_type == "private" and JOB.get(chat_id) and text and not text.startswith("/"):
        job = JOB.pop(chat_id)
        if job.get("step") == "titul_edit":            # Sozlamalar → 🎓 Titul
            info = titul.merge(await _load_titul(chat_id), text)
            await _save_titul(db, chat_id, info)
            await tg.send_message(chat_id, "✅ Titul ma'lumotlari saqlandi:\n" + titul.show(info))
            return
        await db.commit()  # generatsiya uzoq — tranzaksiyani ushlab turmaymiz
        if job.get("step") == "titul":                  # mavzudan keyin so'ralgan titul javobi
            info = titul.parse(text)
            await _save_titul(None, chat_id, info)
            await _run_job(tg, chat_id, job["key"], job["topic"], info)
            return
        key, topic = job["key"], text.strip()
        if docs.needs_titul(key):
            info = await _load_titul(chat_id)
            if not info:
                JOB[chat_id] = {"key": key, "topic": topic, "step": "titul"}
                await tg.send_message(chat_id, titul.PROMPT, reply_markup={"inline_keyboard": [
                    [{"text": "⏭ O'tkazib yuborish (bo'sh chiziqlar)", "callback_data": "titul:skip"}]]})
                return
            await _run_job(tg, chat_id, key, topic, info)
            return
        await _run_job(tg, chat_id, key, topic)
        return

    # AI test mavzusi (admin «🤖 AI yaratadi» ni bosgan)
    if chat_type == "private" and TGEN.get(chat_id) and text and not text.startswith("/"):
        TGEN.pop(chat_id, None)
        await db.commit()
        await _run_test_gen(tg, chat_id, text.strip())
        return

    # Foydalanuvchi o'zi yaratmoqchi bo'lgan test mavzusi («📝 Test yaratish»)
    if chat_type == "private" and UGEN.get(chat_id) and text and not text.startswith("/"):
        UGEN.pop(chat_id, None)
        await db.commit()
        await _run_test_gen(tg, chat_id, text.strip(), auto_solo=True)
        return

    # buyruqlar (guruhda @botname qo'shiladi — tozalaymiz)
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    is_private = chat_type == "private"

    if cmd == "/start":
        if not is_private:  # guruhda menyu yo'q — faqat quiz qo'llanma
            await tg.send_message(chat_id, GROUP_HELP, reply_markup={"remove_keyboard": True})
            return
        # deep-link taklif: /start ref<chat_id>
        parts = text.split(maxsplit=1)
        if len(parts) == 2:
            m = re.match(r"ref(\d+)$", parts[1].strip())
            if m and m.group(1) != chat_id:
                PENDING_REF[chat_id] = m.group(1)
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        if u is None or not u.phone:
            note = ("\n\n<i>Eslatma: ro'yxatdan o'tganingizda ma'lumotlaringiz OsonSlayd xizmati bilan "
                    "baham ko'rilishi mumkin.</i>" if partner.enabled() else "")
            await tg.send_message(chat_id, "✨ Xush kelibsiz! To'liq foydalanish uchun telefon raqamingizni "
                                           f"ulashing 👇{note}", reply_markup=contact_keyboard())
            return
        await _after_gate(tg, db, chat_id, uid)
    elif cmd in ("/admin", "/boshqaruv") and is_private and await admin.is_admin(db, chat_id):
        await admin.panel(tg, chat_id, db)
    elif cmd in ("/admin", "/boshqaruv") and is_private:
        await tg.send_message(chat_id, "❌ Bu bo'lim faqat admin uchun.")
    elif cmd == "/reklama" and is_private and await admin.is_admin(db, chat_id):
        await admin.start_broadcast(tg, chat_id)
    elif cmd == "/bekor":
        admin.PENDING.pop(chat_id, None)
        UPLOAD.pop(chat_id, None)
        GEN.pop(chat_id, None)
        await tg.send_message(chat_id, "Bekor qilindi.")
    elif cmd == "/mystats" and is_private:
        await _mystats(tg, db, chat_id)
    elif cmd == "/solo_test":
        if not is_private:
            await tg.send_message(chat_id, "❗ /solo_test faqat shaxsiy chatda. Guruhda /start_test ishlating.")
            return
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        await _choose_subject(tg, chat_id, "solo")
    elif cmd == "/stop_solo" and is_private:
        if not await quiz.stop_solo(tg, chat_id):
            await tg.send_message(chat_id, "❗ Hozir yakka test yo'q.")
    elif cmd == "/test_qoshish":
        if not is_private:
            return
        if not await admin.is_admin(db, chat_id):  # test qo'shish faqat admin
            await tg.send_message(chat_id, "❌ Test qo'shish faqat admin uchun.")
            return
        UPLOAD[chat_id] = {"step": "wait_file"}
        await tg.send_message(chat_id, "📝 .txt yoki .docx fayl yuboring:")
    elif cmd == "/start_test" and not is_private:
        await _choose_subject(tg, chat_id, "group")
    elif cmd == "/stop_test" and not is_private:
        if not await quiz.stop_group(tg, chat_id):
            await tg.send_message(chat_id, "❗ Hozir guruhda test yo'q.")
    elif text in ("/menu", "🏠 Bosh menyu") and is_private:
        await _home(tg, chat_id)
    elif chat_type == "private" and text == menu.ADMIN_LABEL and await admin.is_admin(db, chat_id):
        await admin.panel(tg, chat_id, db)
    elif chat_type == "private" and text == admin.BACK_LABEL and await admin.is_admin(db, chat_id):
        await _home(tg, chat_id, is_admin=True)
    elif chat_type == "private" and text in admin.NAV_LABELS and await admin.is_admin(db, chat_id):
        await admin.open_section(tg, db, chat_id, admin.NAV_LABELS[text])
    elif chat_type == "private" and menu.key_for_label(text):
        # navigatsiya tugmasi bosildi (reply-keyboard matn yuboradi)
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        await _on_action(tg, db, chat_id, uid, menu.key_for_label(text))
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


_DESIGN_CHOICE_KB = {"inline_keyboard": [
    [{"text": "✨ Avtomatik dizayn", "callback_data": "dz:mode:auto"}],
    [{"text": "🎨 O'zim tanlayman", "callback_data": "dz:mode:pick"}],
    [{"text": "⬅️ Ortga", "callback_data": "dz:cancel"}],
]}


async def _send_design_choice(tg: Telegram, chat_id: str, label: str) -> None:
    if _is_pro(chat_id):
        body = ("• <b>✨ Avtomatik</b> — AI art-direktor mavzuingizni tahlil qilib uslub, ranglar va "
                "hikoya oqimini o'zi tuzadi (har taqdimot takrorlanmas)\n"
                f"• <b>🎨 O'zim tanlayman</b> — {len(artdirect.DIRECTIONS)} ta uslubdan tanlaysiz, ranglarni "
                "baribir mavzuga moslab AI tanlaydi")
    else:
        body = ("• <b>✨ Avtomatik</b> — tizim mavzuga mos dizaynni o'zi topadi\n"
                f"• <b>🎨 O'zim tanlayman</b> — {designs.count()} dizayndan tanlaysiz")
    await tg.send_message(chat_id, f"<b>{label}</b>\n\n🎨 Dizaynni qanday tanlaymiz?\n\n{body}",
                          reply_markup=_DESIGN_CHOICE_KB)


def _design_keyboard(idx: int) -> dict:
    total = designs.count()
    key = designs.keys()[idx]
    m = designs.meta(key)
    return {"inline_keyboard": [
        [{"text": "◀️", "callback_data": f"dz:p:{idx}"},
         {"text": f"{idx + 1}/{total}", "callback_data": "dz:x"},
         {"text": "▶️", "callback_data": f"dz:n:{idx}"}],
        [{"text": f"✅ Shu dizayn: {m['name']}", "callback_data": f"dz:ok:{idx}"}],
        [{"text": "✨ Avtomatik", "callback_data": "dz:mode:auto"},
         {"text": "⬅️ Ortga", "callback_data": "dz:back"}],
    ]}


def _design_caption(idx: int) -> str:
    key = designs.keys()[idx]
    m = designs.meta(key)
    return (f"🎨 <b>{m['name']}</b>  ·  {idx + 1}/{designs.count()}\n{m['tag']}\n\n"
            "◀️ ▶️ bilan ko'ring, «✅ Shu dizayn» bilan tanlang — yoki «✨ Avtomatik» bosing, "
            "tizim mavzuga mos dizaynni o'zi topadi.")


def _design_caption_3d(idx: int) -> str:
    key = designs.keys()[idx]
    m = designs.meta(key)
    return (f"🧊 <b>{m['name']}</b> · 3D  ·  {idx + 1}/{designs.count()}\n{m['tag']}\n\n"
            "Bu dizayndagi haqiqiy 3D model. U taqdimotingizga joylanadi: PowerPoint 2019/365 da "
            "uni sichqoncha bilan aylantirish mumkin, slaydlar Morph bilan o'tadi. Boshqa "
            "dasturlarda model rasm bo'lib ko'rinadi.\n\n"
            "◀️ ▶️ bilan ko'ring, «✅ Shu dizayn» bilan tanlang.")


# 3D karusel: Telegram file_id keshi (bir marta yuklanadi, keyin 10k userga bir zumda)
_ANIM_FILE_IDS: dict[str, str] = {}


def _anim_file_id(res: dict) -> str:
    msg = res.get("result") if isinstance(res.get("result"), dict) else {}
    for k in ("animation", "document", "video"):
        if isinstance(msg.get(k), dict) and msg[k].get("file_id"):
            return msg[k]["file_id"]
    return ""


async def _send_design_3d(tg: Telegram, chat_id: str, idx: int, message_id: int | None) -> None:
    from bot import canvas3d
    key = designs.keys()[idx]
    ck = "anim3d:" + canvas3d.anim_cache_key(key)
    cap, kb = _design_caption_3d(idx), _design_keyboard(idx)
    fid = _ANIM_FILE_IDS.get(ck)
    if not fid:
        async with dbm.Session() as db:
            fid = await dbm.get_setting(db, ck, "")
        if fid:
            _ANIM_FILE_IDS[ck] = fid

    async def _push(media: bytes | str, fname: str = "preview.mp4") -> dict:
        if message_id:
            return await tg.edit_message_animation(chat_id, message_id, media, cap, kb, filename=fname)
        return await tg.send_animation(chat_id, media, cap, kb, filename=fname)

    if fid:
        res = await _push(fid)
        if res.get("ok"):
            return
        log.info("3D file_id eskirgan (%s): %s — qayta yuklanadi", ck, res.get("description"))
        _ANIM_FILE_IDS.pop(ck, None)
    await tg.call("sendChatAction", chat_id=chat_id, action="upload_video")
    path = await asyncio.to_thread(canvas3d.anim_path, key)
    if path is None:
        # animatsiya chiqmasa — oddiy namuna (foydalanuvchi baribir tanlay oladi)
        await _send_design_photo(tg, chat_id, idx, message_id)
        return
    res = await _push(path.read_bytes(), path.name)
    new_id = _anim_file_id(res) if res.get("ok") else ""
    if new_id:
        _ANIM_FILE_IDS[ck] = new_id
        async with dbm.Session() as db:
            await dbm.set_setting(db, ck, new_id)
            await db.commit()
    elif not res.get("ok"):
        log.warning("3D animatsiya yuborilmadi: %s", res.get("description"))


# AI art-direktor faqat Professional tarifda (egasi qarori 2026-12-11, docs/TAQDIMOT_YAXSHILASH_REJA.md
# 2-yo'l): buyurtmachi «Oddiy va Professionalda bir xil dizaynlar» dedi. Oddiy taqdimot yana 26 ta
# statik dizayndan (mavzuga mos avtomatik yoki o'zi tanlaydi); Professional — 8 uslub + o'z ichki
# slayd kompozitsiyalari (bot/prokit.py). 3D o'z 26 ta dizayni va 3D sahnalari bilan qoladi.
_ARTDIRECT_KEYS = ("slides:pro",)


def _is_pro(chat_id: str) -> bool:
    """Karusel 8 ta art-direktor uslubini ko'rsatadimi (26 ta statik dizayn o'rniga)."""
    return GEN.get(chat_id, {}).get("key") in _ARTDIRECT_KEYS


def _direction_keyboard(idx: int) -> dict:
    d = artdirect.DIRECTIONS[idx]
    total = len(artdirect.DIRECTIONS)
    return {"inline_keyboard": [
        [{"text": "◀️", "callback_data": f"dz:p:{idx}"},
         {"text": f"{idx + 1}/{total}", "callback_data": "dz:x"},
         {"text": "▶️", "callback_data": f"dz:n:{idx}"}],
        [{"text": f"✅ Shu uslub: {d.name}", "callback_data": f"dz:ok:{idx}"}],
        [{"text": "✨ Avtomatik", "callback_data": "dz:mode:auto"},
         {"text": "⬅️ Ortga", "callback_data": "dz:back"}],
    ]}


def _direction_caption(idx: int) -> str:
    d = artdirect.DIRECTIONS[idx]
    return (f"🎨 <b>{d.name}</b>  ·  {idx + 1}/{len(artdirect.DIRECTIONS)}\n<i>{d.tagline}</i>\n\n"
            "Rasmda: muqova va shu uslubdagi ichki slaydlar (kartalar, raqamlar, bosqichlar).\n"
            "Bu — uslub (kompozitsiya va tipografika). Ranglarni AI art-direktor <b>aynan sizning "
            "mavzuingizga</b> moslab tanlaydi, muqovaga mavzuga oid haqiqiy rasm qo'yiladi — shuning "
            "uchun har bir taqdimot takrorlanmas chiqadi.\n\n"
            "◀️ ▶️ bilan ko'ring, «✅ Shu uslub» bilan tanlang — yoki «✨ Avtomatik»: uslubni ham AI tanlaydi.")


async def _send_direction(tg: Telegram, chat_id: str, idx: int, message_id: int | None) -> None:
    idx %= len(artdirect.DIRECTIONS)
    photo = await asyncio.to_thread(artdirect.preview_jpeg, artdirect.DIRECTIONS[idx].id)
    cap, kb = _direction_caption(idx), _direction_keyboard(idx)
    if message_id:
        await tg.edit_message_media(chat_id, message_id, photo, cap, kb)
    else:
        await tg.send_photo(chat_id, photo, cap, kb)


async def _send_design(tg: Telegram, chat_id: str, idx: int, message_id: int | None = None) -> None:
    if _is_pro(chat_id):
        await _send_direction(tg, chat_id, idx, message_id)
        return
    idx %= designs.count()
    if GEN.get(chat_id, {}).get("key") == "slides:3d":
        await _send_design_3d(tg, chat_id, idx, message_id)
        return
    await _send_design_photo(tg, chat_id, idx, message_id)


async def _send_design_photo(tg: Telegram, chat_id: str, idx: int, message_id: int | None = None) -> None:
    photo = await asyncio.to_thread(designs.preview_bytes, designs.keys()[idx])
    if not photo:
        await tg.send_message(chat_id, "❌ Dizayn namunasi yuklanmadi.")
        return
    if message_id:
        await tg.edit_message_media(chat_id, message_id, photo, _design_caption(idx), _design_keyboard(idx))
    else:
        await tg.send_photo(chat_id, photo, _design_caption(idx), _design_keyboard(idx))


async def _pick_design(tg: Telegram, db, chat_id: str, key: str, name: str) -> None:
    """Dizayn tanlangach: AI ulanganini tekshirib, mavzu so'raydi."""
    if not ai.configured_names():
        hint = ("Admin panel → «🤖 AI provayderlar» dan AI kaliti qo'ying va yoqing."
                if await admin.is_admin(db, chat_id)
                else "Admin hali AI provayderini yoqmagan.")
        await tg.send_message(chat_id, f"🎨 Dizayn: <b>{name}</b> tanlandi.\n\n"
                                       f"⚠️ Lekin AI hali ulanmagan. {hint}")
        GEN.pop(chat_id, None)
        return
    if chat_id in GEN:
        GEN[chat_id]["design"] = key
        GEN[chat_id]["await_topic"] = True
    note = ("\n<i>Dizaynni tizim mavzuga qarab o'zi tanlaydi.</i>" if key == "auto" else "")
    await tg.send_message(chat_id, f"🎨 Dizayn: <b>{name}</b>{note}\n\nEndi taqdimot <b>mavzusini</b> "
                                   "yozing (masalan: «Raqamli iqtisodiyot»).\n"
                                   "Ixtiyoriy: «Amir Temur, 12 slayd».\n/bekor — bekor qilish.")


def _topup_hint(chat_id: str) -> str:
    """Balansni qanday to'ldirish: hozircha admin orqali (Click keyinroq). ID — admin topishi uchun."""
    contact = config.TOPUP_CONTACT
    who = f"admin {contact}" if contact else "admin"
    return (f"💳 <b>To'ldirish:</b> {who} ga yozing va ID'ingizni yuboring: <code>{chat_id}</code>\n"
            "🎁 Yoki «Bepul olish» orqali do'st taklif qilib bonus to'plang.")


async def _charge(tg: Telegram, chat_id: str, key: str) -> tuple[bool, int]:
    """Xizmat narxi bo'lsa balansdan ATOMIK yechadi. Yetmasa foydalanuvchiga xabar.

    Qaytaradi: (ok, charged). ok=False => generatsiya to'xtatiladi.
    charged = yechilgan summa (refund uchun)."""
    async with dbm.Session() as db:
        ok, price, bal = await pricing.charge(db, chat_id, key)
    if not ok:
        await tg.send_message(chat_id, "🪙 <b>Mablag' yetarli emas</b>\n\n"
                              f"Bu xizmat narxi: <b>{pricing.fmt(price)}</b>.\n"
                              f"Balansingiz: <b>{pricing.fmt(bal)}</b>.\n\n" + _topup_hint(chat_id))
        return False, 0
    return True, (price if ok else 0)


async def _refund(chat_id: str, amount: int) -> None:
    """Generatsiya muvaffaqiyatsiz bo'lsa yechilgan kreditni qaytaradi."""
    if amount and amount > 0:
        try:
            async with dbm.Session() as db:
                await pricing.refund(db, chat_id, amount)
        except Exception:  # noqa: BLE001 — refund xatosi asosiy oqimni buzmasin
            log.exception("refund xato: %s +%s", chat_id, amount)


async def _run_generation(tg: Telegram, chat_id: str, raw: str) -> None:
    st = GEN.pop(chat_id, None) or {}
    topic, n = _parse_topic(raw, st.get("n", 8))
    if len(topic) < 3:
        await tg.send_message(chat_id, "❗ Mavzu juda qisqa. Qaytadan /start bosing yoki tugmani tanlang.")
        return
    style = st.get("style", "")
    gen_key = st.get("key", "")
    # 3D ham, Professional ham konsalting-daraja (pro) kontent oladi; 3D qo'shimcha
    # ravishda to'liq 3D sahna vizuallari bilan pishiriladi — eng qimmat, eng kuchli tarif.
    threed = gen_key == "slides:3d"
    tier = "pro" if gen_key in ("slides:pro", "slides:3d") else ""
    tier_label = _SLIDE_STYLES.get(gen_key, ("🖥️ Taqdimot",))[0]
    picked = st.get("design")
    # «auto» yoki tanlanmagan bo'lsa — mavzuga mos dizaynni o'zi topadi
    pro_direction = ""
    if gen_key in _ARTDIRECT_KEYS:
        # Professional: dizaynni AI art-direktor generatsiya oldidan tuzadi (bot/artdirect.py).
        pro_direction = picked[4:] if (picked or "").startswith("dir:") else "auto"
        bundle_id, bundle_name = "", ""
    else:
        bundle_id = picked if (picked and picked != "auto" and bundles.is_known(picked)) else bundles.match(topic, 1)[0]
        bundle_name = (bundles.get(bundle_id) or {}).get("name", bundle_id)
    # narx bo'lsa — generatsiyadan oldin atomik yechiladi; xato bo'lsa qaytariladi
    ok, charged = await _charge(tg, chat_id, gen_key)
    if not ok:
        return
    status = await tg.send_message(chat_id, "⏳ Taqdimot tayyorlanmoqda…\n<i>Reja tuzilyapti…</i>")
    msg_id = (status.get("result") or {}).get("message_id")

    async def progress(text: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, f"⏳ Taqdimot tayyorlanmoqda…\n<i>{text}</i>")

    try:
        lang = await _user_lang(chat_id)
        if pro_direction:
            await progress("Dizayn konsepsiyasi tanlanyapti…")
            spec = await artdirect.direct(topic, direction=pro_direction, seed=f"{chat_id}:{time.time_ns()}",
                                          language=config.LANG_NAME.get(lang, "o'zbek"))
            bundle_id, bundle_name = spec.bundle_id, spec.direction.name
            style = f"{style} {spec.story_hint()}".strip()
        deck = await slides.generate(topic, slide_count=n, language=config.LANG_NAME.get(lang, "o'zbek"),
                                     extra=style, progress=progress, tier=tier)
        if progress:
            await progress("Fayl yig'ilyapti…")
        # .pptx yig'ish CPU+tarmoq (bir necha soniya) — boshqa foydalanuvchilarni to'xtatmasin
        data = await asyncio.to_thread(pptx_build.build, deck, bundle_id, language="uz",
                                       threed=threed, topic=topic)
    except ai.ProviderError as e:
        log.warning("provayder xato (taqdimot · %s): %s", topic, e)
        await _refund(chat_id, charged)
        _say = (lambda t: tg.edit_message(chat_id, msg_id, t)) if msg_id else (lambda t: tg.send_message(chat_id, t))
        await _say(USER_BUSY)
        await _notify_admins(tg, f"AI provayder (Taqdimot · «{topic}»): {e}")
        return
    except ai.AIError as e:
        # Mazmunli, mijoz tuzata oladigan xato — xavfsiz ko'rsatiladi.
        await _refund(chat_id, charged)
        if msg_id:
            await tg.edit_message(chat_id, msg_id, f"❌ {e}")
        else:
            await tg.send_message(chat_id, f"❌ {e}")
        return
    except Exception as e:  # noqa: BLE001
        log.exception("generatsiya xato: %s", topic)
        await _refund(chat_id, charged)
        if msg_id:
            await tg.edit_message(chat_id, msg_id, USER_BUSY)
        else:
            await tg.send_message(chat_id, USER_BUSY)
        await _notify_admins(tg, f"Texnik xato (Taqdimot · «{topic}»): {type(e).__name__}: {e}")
        return

    fname = re.sub(r"[^\w\s-]", "", topic)[:40].strip().replace(" ", "_") or "taqdimot"
    res = await tg.send_document(chat_id, data, f"{fname}.pptx",
                                 caption=f"✅ <b>{deck.get('title', topic)}</b>\n"
                                         f"📊 {len(deck.get('slides', []))} slayd  ·  🎨 {bundle_name} — tayyor!")
    if res.get("ok"):
        await _record(chat_id, tier_label, topic, res)
    else:
        await _refund(chat_id, charged)   # fayl yetkazilmadi — kreditni qaytaramiz
    if msg_id:
        if res.get("ok"):
            await tg.edit_message(chat_id, msg_id, "✅ Taqdimot tayyor! 🎉")
        else:
            await tg.edit_message(chat_id, msg_id, "⚠️ Fayl yuborilmadi, qayta urinib ko'ring.")


async def _quiz_menu(tg: Telegram, chat_id: str) -> None:
    """«🧠 Quiz / Test» bosilganda: AI yangi test tuzadimi yoki tayyor testni yechamizmi."""
    kb = {"inline_keyboard": [
        [{"text": "📝 Test yaratish", "callback_data": "quizmenu:create"}],
        [{"text": "🧩 Tayyor testni yechish", "callback_data": "quizmenu:solve"}],
    ]}
    await tg.send_message(
        chat_id,
        "🧠 <b>Quiz / Test</b>\n\n"
        "• <b>Test yaratish</b> — mavzuni yozasiz, AI savollar tuzadi va darhol yechasiz.\n"
        "• <b>Tayyor testni yechish</b> — mavjud testlardan birini tanlaysiz.",
        reply_markup=kb)


async def _choose_subject(tg: Telegram, chat_id: str, mode: str) -> None:
    kb = quiz.subjects_keyboard(mode)
    if kb is None:
        await tg.send_message(chat_id, "📭 Hozircha tayyor test yo'q. «📝 Test yaratish» orqali o'zingiz tuzing.")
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
        # darhol commit: aks holda users qatori shu update oxirigacha qulflangan qoladi va ichkaridagi
        # alohida sessiyalar (_charge, karusel file_id keshi) 30 s kutib «database is locked» bilan
        # yiqiladi — shu vaqt chat navbati ham to'xtaydi (foydalanuvchi bosgan tugmalar javobsiz).
        await db.commit()

    # test qo'shish (UPLOAD/AI holati handler'da — admin modulida emas)
    if data.startswith("adm:tadd:"):
        if not await admin.is_admin(db, chat_id):
            await tg.answer_callback(cq_id)
            return
        kind = data.split(":")[2]
        await tg.answer_callback(cq_id)
        if kind == "file":
            UPLOAD[chat_id] = {"step": "wait_file"}
            await tg.send_message(chat_id, "📎 <b>.txt yoki .docx</b> test faylini yuboring.\n\n"
                                           "Format: har bir savol, keyin 4 variant — to'g'risi oldida "
                                           "<code>+</code>, xatolari oldida <code>=</code>, savollar orasida bo'sh qator.")
        else:  # ai
            if not ai.has_any_key():
                await tg.send_message(chat_id, "❌ AI sozlanmagan — avval 🤖 AI provayderlar bo'limida kalit qo'shing.")
                return
            TGEN[chat_id] = True
            await tg.send_message(chat_id, "🤖 Test <b>mavzusini</b> yozing (masalan «O'zbekiston tarixi, 10 savol»).\n"
                                           "AI avtomatik savol-javob tuzadi.")
        return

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

    if data == "openadmin":
        await tg.answer_callback(cq_id)
        if await admin.is_admin(db, chat_id):
            await admin.panel(tg, chat_id, db)
        return

    if data == "home":
        await tg.answer_callback(cq_id)
        # navigatsiya paneli reply-keyboard — edit emas, yangi xabar bilan ko'rsatamiz
        await _home(tg, chat_id, is_admin=await admin.is_admin(db, chat_id))
        return

    if data.startswith("quizmenu:"):
        await tg.answer_callback(cq_id)
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        if data == "quizmenu:solve":
            await _choose_subject(tg, chat_id, "solo")
        else:  # quizmenu:create
            if not ai.has_any_key():
                await tg.send_message(chat_id, "❌ Hozircha AI sozlanmagan. Birozdan keyin urinib ko'ring.")
                return
            GEN.pop(chat_id, None)
            JOB.pop(chat_id, None)
            TGEN.pop(chat_id, None)
            UGEN[chat_id] = True
            await tg.send_message(
                chat_id,
                "📝 Test <b>mavzusini</b> yozing (masalan «O'zbekiston tarixi, 10 savol»).\n"
                "AI savol-javoblarni tuzadi va darhol yechishni boshlaymiz.")
        return

    if data.startswith(("solo:", "group:")):
        await tg.answer_callback(cq_id)
        mode, filename = data.split(":", 1)
        if mode == "solo":
            await quiz.start_solo(tg, chat_id, filename)
        else:
            admin_ids = set(config.ADMIN_CHAT_IDS) | set(await dbm.get_admins(db))
            await quiz.start_group(tg, chat_id, filename, group_title=chat.get("title") or "",
                                   starter=frm, admin_ids=admin_ids)
        return

    if data.startswith("dz:"):
        parts = data.split(":")
        sub = parts[1]
        if sub in ("p", "n") and len(parts) == 3:
            idx = int(parts[2]) + (1 if sub == "n" else -1)
            await tg.answer_callback(cq_id)
            await _send_design(tg, chat_id, idx, message_id)
        elif sub == "mode" and len(parts) == 3 and parts[2] == "auto":
            await tg.answer_callback(cq_id, "✨ Avtomatik")
            await _pick_design(tg, db, chat_id, "auto", "✨ Avtomatik (mavzuga mos)")
        elif sub == "mode" and len(parts) == 3 and parts[2] == "pick":
            await tg.answer_callback(cq_id)
            await _send_design(tg, chat_id, 0)
        elif sub == "back":
            await tg.answer_callback(cq_id)
            label = _SLIDE_STYLES.get(GEN.get(chat_id, {}).get("key", ""), ("Taqdimot",))[0]
            await _send_design_choice(tg, chat_id, label)
        elif sub == "cancel":
            GEN.pop(chat_id, None)
            await tg.answer_callback(cq_id, "Bekor qilindi")
            await _home(tg, chat_id, is_admin=await admin.is_admin(db, chat_id))
        elif sub == "ok" and len(parts) == 3 and _is_pro(chat_id):
            d = artdirect.DIRECTIONS[int(parts[2]) % len(artdirect.DIRECTIONS)]
            await tg.answer_callback(cq_id, f"✅ {d.name}")
            await _pick_design(tg, db, chat_id, f"dir:{d.id}", d.name)
        elif sub == "ok" and len(parts) == 3:
            idx = int(parts[2]) % designs.count()
            key = designs.keys()[idx]
            m = designs.meta(key)
            await tg.answer_callback(cq_id, f"✅ {m['name']}")
            await _pick_design(tg, db, chat_id, key, m["name"])
        else:
            await tg.answer_callback(cq_id)
        return

    if data.startswith("file:"):
        try:
            gen_id = int(data.split(":", 1)[1])
        except ValueError:
            await tg.answer_callback(cq_id)
            return
        g = await dbm.get_generation(db, gen_id, chat_id)
        if g is None:
            await tg.answer_callback(cq_id, "❌ Fayl topilmadi", alert=True)
            return
        await tg.answer_callback(cq_id, "📤 Yuborilmoqda…")
        cap = f"{g.kind} — {g.topic}"
        # file_id bilan qayta yuborish — baytlar yuklanmaydi, Telegram keshidan (arzon/tez)
        if g.file_type == "photo":
            await tg.call("sendPhoto", chat_id=chat_id, photo=g.file_id, caption=cap, parse_mode="HTML")
        else:
            await tg.call("sendDocument", chat_id=chat_id, document=g.file_id, caption=cap, parse_mode="HTML")
        return

    if data == "titul:skip":
        job = JOB.get(chat_id) or {}
        await tg.answer_callback(cq_id)
        if job.get("step") != "titul":
            return
        JOB.pop(chat_id, None)
        await db.commit()
        await _run_job(tg, chat_id, job["key"], job["topic"], {})
        return
    if data == "set:titul":
        await tg.answer_callback(cq_id)
        info = await _load_titul(chat_id)
        JOB[chat_id] = {"step": "titul_edit"}
        await tg.send_message(chat_id, "🎓 <b>Hozirgi titul ma'lumotlari</b>\n" + titul.show(info) + "\n\n"
                              + titul.PROMPT, reply_markup={"inline_keyboard": [
                                  [{"text": "🗑 Tozalash", "callback_data": "set:titul:clear"}]]})
        return
    if data == "set:titul:clear":
        JOB.pop(chat_id, None)
        await _save_titul(db, chat_id, {})
        await tg.answer_callback(cq_id, "🗑 Tozalandi")
        return

    if data.startswith("set:lang:"):
        code = data.split(":")[2]
        if code in _LANGS:
            u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
            if u is not None:
                u.language = code
                await db.commit()
            await tg.answer_callback(cq_id, f"✅ {_LANGS[code]}")
            await _show_settings(tg, db, chat_id)
        else:
            await tg.answer_callback(cq_id)
        return

    if data.startswith("act:"):
        key = data.split(":", 1)[1]
        await tg.answer_callback(cq_id)
        await _on_action(tg, db, chat_id, uid, key)
        return

    await tg.answer_callback(cq_id)


_LANGS = {"uz": "🇺🇿 O'zbek", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}


async def _show_files(tg: Telegram, db, chat_id: str) -> None:
    gens = await dbm.recent_generations(db, chat_id, 12)
    if not gens:
        await tg.send_message(chat_id, "🗂️ Hali fayl yaratmagansiz.\n"
                                       "Menyudan biror xizmatni tanlang (Taqdimot, Krosvord, hujjat…).")
        return
    rows = [[{"text": f"{g.kind} · {g.topic[:22]}", "callback_data": f"file:{g.id}"}] for g in gens]
    await tg.send_message(chat_id, f"🗂️ <b>Mening fayllarim</b> (oxirgi {len(gens)} ta)\n"
                                   "Qayta yuklab olish uchun bosing:", reply_markup={"inline_keyboard": rows})


async def _show_settings(tg: Telegram, db, chat_id: str) -> None:
    u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
    lang = (getattr(u, "language", "uz") if u else "uz") or "uz"
    joined = u.created_at.strftime("%Y-%m-%d") if (u and u.created_at) else "—"
    txt = (f"⚙️ <b>Sozlamalar</b>\n\n"
           f"👤 Ism: {u.name if u else '—'}\n"
           f"📞 Tel: {u.phone if (u and u.phone) else '—'}\n"
           f"🪙 Balans: {pricing.fmt(u.balance if u else 0)}\n"
           f"📅 Ro'yxatdan: {joined}\n"
           f"🌐 Til: {_LANGS.get(lang, lang)}\n\n"
           "Generatsiya tilini tanlang:")
    rows = [[{"text": ("✅ " if code == lang else "") + name, "callback_data": f"set:lang:{code}"}]
            for code, name in _LANGS.items()]
    rows.append([{"text": "🎓 Titul ma'lumotlari", "callback_data": "set:titul"}])
    await tg.send_message(chat_id, txt, reply_markup={"inline_keyboard": rows})


async def _show_free(tg: Telegram, db, chat_id: str) -> None:
    uname = await _bot_username(tg)
    u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
    cnt = await dbm.referral_count(db, chat_id)
    bal = u.balance if u else 0
    link = f"https://t.me/{uname}?start=ref{chat_id}" if uname else "—"
    txt = (f"🎁 <b>Bepul bonus olish</b>\n\n"
           f"Do'stlaringizni taklif qiling — har bir ro'yxatdan o'tgan do'st uchun "
           f"<b>{pricing.fmt(config.REFERRAL_BONUS)}</b> olasiz (do'stingiz ham {pricing.fmt(config.REFERRAL_WELCOME)}).\n\n"
           f"👥 Takliflaringiz: <b>{cnt}</b>\n"
           f"🪙 Balansingiz: <b>{pricing.fmt(bal)}</b>\n\n"
           f"🔗 Shaxsiy havolangiz:\n<code>{link}</code>")
    kb = None
    if uname:
        share = f"https://t.me/share/url?url={link}&text=Ajoyib%20AI%20bot%20%E2%80%94%20taqdimot%2C%20krosvord%2C%20insho%21"
        kb = {"inline_keyboard": [[{"text": "📤 Do'stlarga ulashish", "url": share}]]}
    await tg.send_message(chat_id, txt, reply_markup=kb)


async def _on_action(tg: Telegram, db, chat_id: str, uid: str, key: str) -> None:
    if key == "tool:quiz":
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        await _quiz_menu(tg, chat_id)
        return
    if key in _SLIDE_STYLES:
        label, style, n = _SLIDE_STYLES[key]
        GEN[chat_id] = {"key": key, "style": style, "n": n, "design": None, "await_topic": False}
        price = await pricing.get_price(db, key)
        if price > 0:
            await tg.send_message(chat_id, f"💵 <b>{label}</b> narxi: <b>{pricing.fmt(price)}</b> "
                                           "(generatsiya boshlanganda yechiladi).")
        await _send_design_choice(tg, chat_id, label)
        return
    if key == "u:balance":
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        await tg.send_message(chat_id, f"💰 Balans: <b>{pricing.fmt(u.balance if u else 0)}</b>\n\n"
                                       + _topup_hint(chat_id))
        return
    if key == "u:files":
        await _show_files(tg, db, chat_id)
        return
    if key == "u:settings":
        await _show_settings(tg, db, chat_id)
        return
    if key == "u:free":
        await _show_free(tg, db, chat_id)
        return
    if key in ("tool:krosvord", "tool:infografika") or docs.is_doc(key):
        if not ai.has_any_key():
            await tg.send_message(chat_id, "❌ Hozircha AI sozlanmagan. Birozdan keyin urinib ko'ring.")
            return
        JOB[chat_id] = {"key": key}
        price = await pricing.get_price(db, key)
        note = f"\n💵 Narxi: <b>{pricing.fmt(price)}</b> (generatsiya boshlanganda yechiladi)." if price > 0 else ""
        await tg.send_message(chat_id, f"<b>{menu.label_of(key)}</b> tanlandi.{note}\n"
                                       "✍️ Endi <b>mavzuni</b> yozib yuboring.")
        return
    await tg.send_message(chat_id, f"<b>{menu.label_of(key)}</b> bo'limi tez orada ishga tushadi.")


async def _run_job(tg: Telegram, chat_id: str, key: str, topic: str, info: dict | None = None) -> None:
    """Krosvord / infografika / hujjat generatsiyasi — mavzu kelgach."""
    label = menu.label_of(key)
    # narx bo'lsa — generatsiyadan oldin atomik yechiladi; xato bo'lsa qaytariladi
    ok, charged = await _charge(tg, chat_id, key)
    if not ok:
        return
    wait = await tg.send_message(chat_id, f"⏳ <b>{label}</b> tayyorlanmoqda…\n<i>{topic}</i>")
    msg_id = (wait or {}).get("result", {}).get("message_id")

    async def done(ok_text: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, ok_text)

    lang = await _user_lang(chat_id)
    lname = config.LANG_NAME.get(lang, "o'zbek")
    try:
        if key == "tool:krosvord":
            puzzle, answers, clues = await krosvord.generate(topic, lname)
            res = await tg.send_photo(chat_id, puzzle, caption=f"🧩 <b>Krossvord</b> — {topic}")
            await tg.send_message(chat_id, clues)
            await tg.send_photo(chat_id, answers, caption="✅ Javoblar")
            await _record(chat_id, "🧩 Krossvord", topic, res)
            await done("✅ Krossvord tayyor! 🎉")
        elif key == "tool:infografika":
            png, caption = await infografika.generate(topic, lname)
            res = await tg.send_photo(chat_id, png, caption=caption)
            await _record(chat_id, "📊 Infografika", topic, res)
            await done("✅ Infografika tayyor! 🎉")
        else:  # insho + barcha hujjat turlari
            async def progress(step: str) -> None:
                if msg_id:
                    try:
                        await tg.edit_message(chat_id, msg_id,
                                              f"⏳ <b>{label}</b> tayyorlanmoqda…\n<i>{topic}</i>\n{step}")
                    except Exception:  # noqa: BLE001 — holat xabari muhim emas
                        pass
            files = await docs.generate(key, topic, lang, info=info, progress=progress)
            data, fname, caption = files[0]
            res = await tg.send_document(chat_id, data, fname, caption=caption)
            await _record(chat_id, label, topic, res)
            for extra, ename, ecap in files[1:]:      # maqola: Acta NUUz .tex
                await tg.send_document(chat_id, extra, ename, caption=ecap)
            await done(f"✅ {label} tayyor! 🎉")
        if not (res or {}).get("ok"):
            await _refund(chat_id, charged)   # fayl yetkazilmadi — kreditni qaytaramiz
    except ai.ProviderError as e:
        log.warning("provayder xato (%s / %s): %s", key, topic, e)
        await _refund(chat_id, charged)
        await done(USER_BUSY)
        await _notify_admins(tg, f"AI provayder ({label} · «{topic}»): {e}")
    except ai.AIError as e:
        # Mazmunli, mijoz tuzata oladigan xato (mavzu qisqa va h.k.) — xavfsiz ko'rsatiladi.
        await _refund(chat_id, charged)
        await done(f"❌ {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("job xato: %s / %s", key, topic)
        await _refund(chat_id, charged)
        await done(USER_BUSY)
        await _notify_admins(tg, f"Texnik xato ({label} · «{topic}»): {type(e).__name__}: {e}")


def _test_sys(language: str) -> str:
    return (
        "Sen test (viktorina) savollari tuzasan. Faqat JSON massiv qaytar: "
        '[{"q":"savol matni","correct":"to\'g\'ri javob","wrong":["xato1","xato2","xato3"]}]. '
        "Qoidalar: 10 ta savol (so'ralsa boshqacha son); har birida aniq bitta to'g'ri javob va "
        "3 ta ishonarli noto'g'ri variant; variantlar qisqa; savollar mavzuni qamrab olsin, takrorlanmasin. "
        f"MUHIM: barcha savol va variantlar {language} tilida bo'lsin."
    )


def _parse_test_topic(raw: str) -> tuple[str, int]:
    """«Mavzu, 15 savol» dan mavzu va sonni ajratadi (standart 10)."""
    n = 10
    m = re.search(r"(\d{1,2})\s*(?:ta|savol|question)?", raw)
    if m:
        n = max(3, min(30, int(m.group(1))))
    topic = re.sub(r"[,\-|]*\s*\d{1,2}\s*(?:ta|savol|question).*$", "", raw, flags=re.IGNORECASE).strip()
    return (topic or raw).strip(), n


async def _run_test_gen(tg: Telegram, chat_id: str, raw: str, *, auto_solo: bool = False) -> None:
    """AI test yaratadi, format D faylini saqlaydi, natijani ko'rsatadi.

    auto_solo=False (admin «🤖 AI yaratadi»): test umumiy bankka qo'shiladi, hamma yechadi.
    auto_solo=True (foydalanuvchi «📝 Test yaratish»): fayl foydalanuvchiga yuboriladi, darhol
    yakka test boshlanadi, so'ng fayl umumiy bankdan o'chiriladi (hammaga ko'rinib qolmasin)."""
    topic, n = _parse_test_topic(raw)
    if len(topic) < 3:
        await tg.send_message(chat_id, "❗ Mavzu juda qisqa. Qaytadan urinib ko'ring.")
        return
    wait = await tg.send_message(chat_id, f"⏳ <b>{topic}</b> bo'yicha {n} ta test savoli tuzilyapti…")
    msg_id = (wait or {}).get("result", {}).get("message_id")

    async def done(t: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, t)
        else:
            await tg.send_message(chat_id, t)

    lang = await _user_lang(chat_id)
    try:
        data = await ai.complete(_test_sys(config.LANG_NAME.get(lang, "o'zbek")),
                                 f"Mavzu: {topic}. {n} ta savol.", json_mode=True,
                                 temperature=0.7, max_tokens=4096)
        if isinstance(data, dict):
            data = data.get("items") or next((v for v in data.values() if isinstance(v, list)), [])
        blocks = []
        for it in (data or []):
            if not isinstance(it, dict):
                continue
            q = (it.get("q") or it.get("question") or "").strip()
            correct = (it.get("correct") or "").strip()
            wrong = [str(w).strip() for w in (it.get("wrong") or []) if str(w).strip()][:3]
            if q and correct and len(wrong) == 3:
                blocks.append(q + "\n+" + correct + "\n" + "\n".join("=" + w for w in wrong))
        if len(blocks) < 3:
            await done("❌ Test tuzilmadi, mavzuni aniqroq yozib ko'ring.")
            return
        test_text = "\n\n".join(blocks) + "\n"
        filename, count = quiz.save_test(topic, test_text)
        if not count:
            await done("❌ Test saqlanmadi (format xatosi), qayta urinib ko'ring.")
            return
        if not auto_solo:
            await done(f"✅ Test tayyor!\n📄 <b>{filename}</b> · {count} ta savol\n"
                       "Foydalanuvchilar «🧠 Quiz / Test» orqali ishlaydi.")
            return
        # Foydalanuvchi o'zi yaratgan test: faylni beramiz, darhol yechamiz, bankdan olib tashlaymiz.
        await done(f"✅ Test tayyor! <b>{topic}</b> · {count} ta savol")
        await tg.send_document(chat_id, test_text.encode("utf-8"), filename,
                               caption="📄 Testingiz (.txt). Keyin yana ishlatishingiz mumkin.")
        await quiz.start_solo(tg, chat_id, filename)
        path = quiz.test_path(filename)      # start_solo savollarni xotiraga oldi — endi faylni olib tashlaymiz
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
    except ai.ProviderError as e:
        log.warning("test-gen provayder xato (%s): %s", topic, e)
        await done(USER_BUSY)
        await _notify_admins(tg, f"AI provayder (Test · «{topic}»): {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("test-gen xato: %s", topic)
        await done(USER_BUSY)
        await _notify_admins(tg, f"Texnik xato (Test · «{topic}»): {type(e).__name__}: {e}")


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
