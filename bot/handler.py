"""Kirayotgan Telegram update'larini qayta ishlash — menyu + admin + quiz."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time

from bot import (admin, ai, artdirect, author, bundles, config, db as dbm, designs, docs, events, gallery, infografika,
                 krosvord, menu, menusync, partner, payments, pptx_build, pricing, quiz, settings, slides, source, titul, works)
from bot.tg import Telegram
from sqlalchemy import or_, update as sa_update

log = logging.getLogger("buyurtma.handler")

# Test yuklash holati (private): chat_id -> {"step", "file_bytes", ...}
UPLOAD: dict[str, dict] = {}

# Yagona buyurtma oqimi (wizard) holati — har xizmat uchun bir xil qadamlar:
#   xizmat -> manba (mavzu | .docx) -> mavzu/fayl -> ism (taqdimot) -> son -> [dizayn | titul] -> to'lov -> generatsiya.
# chat_id -> {"key", "step", "topic", "src_text", "src_name", "author", "count", "design", ...}
FLOW: dict[str, dict] = {}
# Dizayn karuseli eski nom bilan ham ishlaydi (bitta lug'at).
GEN = FLOW

# Sozlamalar → «🎓 Titul» tahriri (mavzu kutilmaydi): chat_id -> {"step": "titul_edit"}
JOB: dict[str, dict] = {}

# AI test yaratish holati (admin mavzu kutilmoqda): chat_id -> True
TGEN: dict[str, bool] = {}

# Eski nom (foydalanuvchi test yaratishi endi FLOW orqali «tool:quiz» kaliti bilan).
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


async def _record(chat_id: str, kind: str, topic: str, res: dict, price: int = 0) -> int | None:
    """Yuborilgan faylni «Mening fayllarim», baholash va admin ko'rigi uchun qisqa alohida tranzaksiyada
    yozadi. Qaytaradi: yozuv id si (yozilmasa None)."""
    file_id, ftype = _file_id_of(res)
    if not file_id:
        return None
    try:
        async with dbm.Session() as db2:
            gid = await dbm.add_generation(db2, chat_id, kind, topic, file_id, ftype, price=price)
            await db2.commit()
            return gid
    except Exception:  # noqa: BLE001 — tarix yozilmasa ham generatsiya buzilmaydi
        log.warning("fayl tarixi yozilmadi: %s", chat_id)
        return None

# Mijozga ko'rsatiladigan umumiy texnik xato (xom xato/kalit/URL hech qachon ko'rinmaydi).
USER_BUSY = ("⚠️ Hurmatli mijoz, xizmatda vaqtincha texnik nosozlik yuz berdi.\n"
             "Tez orada hal qilinadi — biroz o'tib qayta urinib ko'ring. Noqulaylik uchun uzr. 🙏")


async def _notify_admins(tg: Telegram, detail: str) -> None:
    """Texnik xatoni faqat adminlarga (.env + panel) yoki log-chatga yuboradi (mijoz ko'rmaydi)."""
    await events.send(tg, "error", f"🛠 <b>Texnik xato (admin)</b>\n{events.esc(detail)}")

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
            or t in menu.LEGACY_ADMIN_LABELS or t in admin.LEGACY_BACK_LABELS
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
        if u is not None and phone and not was_registered:
            # birinchi ro'yxatdan o'tish ATOMIK: bir vaqtda kelgan ikki kontaktdan faqat bittasi telefonni yozadi
            # (rowcount=1) — boshlang'ich balans va referal ham faqat o'shanda, bir marta beriladi
            res = await db.execute(sa_update(dbm.User).where(dbm.User.chat_id == chat_id,
                                                             or_(dbm.User.phone == "", dbm.User.phone.is_(None)))
                                   .values(phone=phone))
            was_registered = res.rowcount != 1
            await db.refresh(u)
        elif u is not None and phone:
            u.phone = phone
        starter_note, starter = "", 0
        if u is not None and phone and not was_registered:
            starter = int(await settings.get(db, "pay:starter"))
            if starter > 0:
                await pricing.credit(db, chat_id, starter, "starter", note="boshlang'ich balans")
                starter_note = f"\n🎁 Boshlang'ich balans: +{pricing.fmt(starter)}"
        # referral mukofoti — faqat birinchi ro'yxatdan o'tishda, bir marta; summalar admin panelda
        ref = PENDING_REF.pop(chat_id, None)
        ref_note = ""
        if ref and not was_registered and u is not None and not u.referred_by and await settings.get(db, "ref:enabled"):
            referrer = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == ref))).first()
            if referrer is not None and referrer.chat_id != chat_id and not referrer.is_blocked:
                bonus = int(await settings.get(db, "ref:bonus"))
                welcome = int(await settings.get(db, "ref:welcome"))
                u.referred_by = ref
                await db.flush()
                await pricing.credit(db, chat_id, welcome, "referral", note=f"taklif: {ref}")
                await pricing.credit(db, ref, bonus, "referral", note=f"do'st: {chat_id}")
                ref_note = (f"\n🎁 Taklif qilgan: {await events.who_by_id(ref)} "
                            f"(+{pricing.fmt(bonus)}, yangi do'stga +{pricing.fmt(welcome)})")
                if bonus > 0:
                    try:
                        await tg.send_message(ref, f"🎉 Yangi do'st taklifingiz orqali qo'shildi! "
                                                   f"+{pricing.fmt(bonus)}. Rahmat!")
                    except Exception:  # noqa: BLE001
                        pass
        await db.commit()
        if not was_registered and phone:
            events.fire(tg, "referral" if ref_note else "signup",
                        f"🆕 <b>Yangi foydalanuvchi</b>\n👤 {events.who(frm, uid)}{starter_note}{ref_note}")
        # OsonSlayd bazasiga mirror (fire-and-forget; sozlanmagan bo'lsa no-op)
        name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x).strip() or (u.name if u else "")
        partner.mirror_user(telegram_id=uid, name=name, username=frm.get("username") or "",
                            phone=phone or (u.phone if u else ""))
        gift = f"\n🎁 Balansingizga boshlang'ich {pricing.fmt(starter)} qo'shildi." if starter_note else ""
        await tg.send_message(chat_id, "✅ Raqamingiz qabul qilindi! 🎉" + gift,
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
        me = await dbm.upsert_user(db, chat_id, frm)
        if me.is_blocked and not await admin.is_admin(db, chat_id):
            await tg.send_message(chat_id, "🚫 Sizning hisobingiz bloklangan. Savollar bo'lsa admin bilan bog'laning.",
                                  reply_markup={"remove_keyboard": True})
            return
    elif chat_type in ("group", "supergroup"):
        if msg.get("migrate_to_chat_id"):       # guruh supergroupga aylandi — eski ID o'ladi
            await dbm.deactivate_chat(db, chat_id)
            await dbm.upsert_chat(db, {**chat, "id": msg["migrate_to_chat_id"], "type": "supergroup"})
            return
        if not dbm.chat_recently_seen(chat_id):
            await dbm.upsert_chat(db, chat)

    # MUHIM: navigatsiya tugmasi yoki buyruq hech qachon PENDING kiritma (kalit, reklama,
    # mavzu, fan nomi) sifatida yutilmaydi — tugmaga bosilsa, kutilayotgan holat bekor bo'lib,
    # tugma o'z vazifasini bajaradi. (Avval tugma matni API kalit bo'lib saqlanib qolar edi.)
    if chat_type == "private" and _is_nav(text):
        admin.PENDING.pop(chat_id, None)
        payments.PAY.pop(chat_id, None)
        works.FEEDBACK.pop(chat_id, None)
        UPLOAD.pop(chat_id, None)
        FLOW.pop(chat_id, None)
        JOB.pop(chat_id, None)
        TGEN.pop(chat_id, None)
        UGEN.pop(chat_id, None)

    # admin reklama: istalgan xabar (rasm/video/matn) nusxasi
    if (chat_type == "private" and admin.PENDING.get(chat_id) == "bc_copy" and not _is_nav(text)
            and await admin.is_admin(db, chat_id)):
        await admin.capture_copy(tg, chat_id, msg)
        return

    # admin -> bitta foydalanuvchi: istalgan xabar (tasdiqdan keyin copyMessage)
    if (chat_type == "private" and admin.PENDING.get(chat_id) == "dm_msg" and not _is_nav(text)
            and await admin.is_admin(db, chat_id)):
        await admin.capture_dm(tg, chat_id, msg)
        return
    if (chat_type == "private" and admin.PENDING.get(chat_id) == "dm_edit" and not _is_nav(text)
            and await admin.is_admin(db, chat_id)):
        await admin.capture_dm_edit(tg, chat_id, msg)
        return

    # past baho izohi («Nima yoqmadi?»)
    if chat_type == "private" and chat_id in works.FEEDBACK and text and not _is_nav(text):
        # boshqa kiritma kutilayotgan bo'lsa (to'lov, buyurtma, titul…) — matn o'shanga tegishli, izoh emas
        if (chat_id in payments.PAY or FLOW.get(chat_id) or JOB.get(chat_id) or UPLOAD.get(chat_id)
                or TGEN.get(chat_id) or admin.PENDING.get(chat_id)):
            works.FEEDBACK.pop(chat_id, None)
        else:
            await works.on_feedback(tg, db, chat_id, text)
            return

    # balansni to'ldirish: summa yoki chek (rasm / PDF)
    if chat_type == "private" and chat_id in payments.PAY and await payments.on_message(tg, db, chat_id, msg):
        return

    # buyurtma oqimi: .docx manba fayli
    if msg.get("document") and chat_type == "private" and FLOW.get(chat_id, {}).get("step") == "file":
        await _flow_file(tg, db, chat_id, msg["document"])
        return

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

    # Sozlamalar → 🎓 Titul tahriri
    if (chat_type == "private" and JOB.get(chat_id, {}).get("step") == "titul_edit"
            and text and not text.startswith("/")):
        JOB.pop(chat_id, None)
        info = titul.merge(await _load_titul(chat_id), text)
        await _save_titul(db, chat_id, info)
        await tg.send_message(chat_id, "✅ Titul ma'lumotlari saqlandi:\n" + titul.show(info))
        return

    # buyurtma oqimi: mavzu / ism / son / titul javobi
    if chat_type == "private" and FLOW.get(chat_id) and text and not text.startswith("/"):
        await _flow_text(tg, db, chat_id, text, frm)
        return

    # AI test mavzusi (admin «🤖 AI yaratadi» ni bosgan)
    if chat_type == "private" and TGEN.get(chat_id) and text and not text.startswith("/"):
        TGEN.pop(chat_id, None)
        await db.commit()
        await _run_test_gen(tg, chat_id, text.strip())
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
        admin.DM.pop(chat_id, None)
        admin.DM_EDIT.pop(chat_id, None)
        payments.PAY.pop(chat_id, None)
        UPLOAD.pop(chat_id, None)
        FLOW.pop(chat_id, None)
        JOB.pop(chat_id, None)
        TGEN.pop(chat_id, None)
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
    elif (chat_type == "private" and (text == menu.ADMIN_LABEL or text in menu.LEGACY_ADMIN_LABELS)
          and await admin.is_admin(db, chat_id)):
        await admin.panel(tg, chat_id, db)
    elif (chat_type == "private" and (text == admin.BACK_LABEL or text in admin.LEGACY_BACK_LABELS)
          and await admin.is_admin(db, chat_id)):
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


def _design_keyboard(idx: int, grid: bool = True) -> dict:
    total = designs.count()
    key = designs.keys()[idx]
    m = designs.meta(key)
    rows = [
        [{"text": "◀️", "callback_data": f"dz:p:{idx}"},
         {"text": f"{idx + 1}/{total}", "callback_data": "dz:x"},
         {"text": "▶️", "callback_data": f"dz:n:{idx}"}],
        [{"text": f"✅ Shu dizayn: {m['name']}", "callback_data": f"dz:ok:{idx}"}],
        [{"text": "✨ Avtomatik", "callback_data": "dz:mode:auto"},
         {"text": "⬅️ Ortga", "callback_data": "dz:back"}],
    ]
    if grid:
        rows.insert(2, [{"text": "🔲 Barcha dizaynlar", "callback_data": f"dz:g:{idx // gallery.PER_PAGE}"}])
    return {"inline_keyboard": rows}


def _gallery_total(chat_id: str) -> int:
    return len(artdirect.DIRECTIONS) if _is_pro(chat_id) else designs.count()


def _gallery_keyboard(chat_id: str, page: int) -> dict:
    total = _gallery_total(chat_id)
    npages = gallery.pages(total)
    first = page * gallery.PER_PAGE
    nums = [{"text": str(i + 1), "callback_data": f"dz:v:{i}"}
            for i in range(first, min(first + gallery.PER_PAGE, total))]
    rows = [nums[i:i + 5] for i in range(0, len(nums), 5)]
    if npages > 1:
        rows.append([{"text": "◀️", "callback_data": f"dz:g:{(page - 1) % npages}"},
                     {"text": f"{page + 1}/{npages}", "callback_data": "dz:x"},
                     {"text": "▶️", "callback_data": f"dz:g:{(page + 1) % npages}"}])
    rows.append([{"text": "✨ Avtomatik", "callback_data": "dz:mode:auto"},
                 {"text": "⬅️ Ortga", "callback_data": "dz:back"}])
    return {"inline_keyboard": rows}


def _gallery_items(chat_id: str, page: int) -> list[tuple[int, str, bytes]]:
    first = page * gallery.PER_PAGE
    out = []
    if _is_pro(chat_id):
        for i, d in enumerate(artdirect.DIRECTIONS[first:first + gallery.PER_PAGE], start=first):
            out.append((i + 1, d.name, artdirect.preview_jpeg(d.id)))
    else:
        for i, key in enumerate(designs.keys()[first:first + gallery.PER_PAGE], start=first):
            data = designs.strip_bytes(key)
            if data:
                out.append((i + 1, designs.meta(key)["name"], data))
    return out


async def _send_gallery(tg: Telegram, chat_id: str, page: int, message_id: int | None = None) -> None:
    """Galereya: 9 ta dizayn muqovasi raqamlari bilan bitta rasmda; raqam bosilsa — shu dizayn sahifasi."""
    total = _gallery_total(chat_id)
    page %= gallery.pages(total)
    pro = _is_pro(chat_id)
    title = (f"Uslublar · {total} ta" if pro else f"Dizaynlar · {page + 1}/{gallery.pages(total)} sahifa")

    def _build() -> bytes:
        return gallery.cached_grid(f"{'pro' if pro else 'oddiy'}-{page}", _gallery_items(chat_id, page), title)
    data = await asyncio.to_thread(_build)
    cap = ("🎨 <b>Dizayn tanlang</b>\nRasmdagi raqamni bosing — shu dizaynning muqovasi va ichki slaydlarini "
           "ko'rasiz. Yoki «✨ Avtomatik»: mavzuga mosini tizim o'zi tanlaydi.")
    await gallery.show(tg, chat_id, data, cap, _gallery_keyboard(chat_id, page), message_id)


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
    cap, kb = _design_caption_3d(idx), _design_keyboard(idx, grid=False)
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
    kb["inline_keyboard"].insert(2, [{"text": "🔲 Barcha uslublar", "callback_data": "dz:g:0"}])
    await gallery.show(tg, chat_id, photo, cap, kb, message_id)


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
    is3d = GEN.get(chat_id, {}).get("key") == "slides:3d"
    photo = await asyncio.to_thread(designs.preview_bytes if is3d else designs.strip_bytes, designs.keys()[idx])
    if not photo:
        await tg.send_message(chat_id, "❌ Dizayn namunasi yuklanmadi.")
        return
    await gallery.show(tg, chat_id, photo, _design_caption(idx), _design_keyboard(idx, grid=not is3d), message_id)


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
    st = FLOW.get(chat_id)
    if not st or st.get("step") != "design" or not st.get("topic"):
        await tg.send_message(chat_id, "⌛ Bu tanlov eskirgan. Menyudan xizmatni qaytadan tanlang.")
        return
    st["design"] = key
    note = (" — tizim mavzuga mosini o'zi tanlaydi" if key == "auto" else "")
    await tg.send_message(chat_id, f"🎨 Dizayn: <b>{name}</b>{note}.")
    await db.commit()  # generatsiya uzoq — tashqi tranzaksiyani ushlab turmaymiz
    await _launch(tg, chat_id, FLOW.pop(chat_id))


def _topup_hint(chat_id: str, contact: str | None = None) -> str:
    """Balansni qanday to'ldirish: hozircha admin orqali (Click keyinroq). ID — admin topishi uchun."""
    contact = config.TOPUP_CONTACT if contact is None else contact
    who = f"admin {events.esc(contact)}" if contact else "admin"
    return (f"💳 <b>To'ldirish:</b> «🪙 Balans» → «💳 Balansni to'ldirish» (karta orqali, chek bilan) "
            f"yoki {who} ga yozing, ID: <code>{chat_id}</code>\n"
            "🎁 Yoki «Bepul olish» orqali do'st taklif qilib bonus to'plang.")


async def _topup_contact() -> str:
    try:
        async with dbm.Session() as db:
            return str(await settings.get(db, "misc:topup_contact") or "")
    except Exception:  # noqa: BLE001
        return config.TOPUP_CONTACT


async def _charge(tg: Telegram, chat_id: str, key: str) -> tuple[bool, int]:
    """Xizmat narxi bo'lsa balansdan ATOMIK yechadi. Yetmasa foydalanuvchiga xabar.

    Qaytaradi: (ok, charged). ok=False => generatsiya to'xtatiladi.
    charged = yechilgan summa (refund uchun)."""
    async with dbm.Session() as db:
        ok, price, bal = await pricing.charge(db, chat_id, key)
    if not ok:
        await tg.send_message(chat_id, "🪙 <b>Mablag' yetarli emas</b>\n\n"
                              f"Bu xizmat narxi: <b>{pricing.fmt(price)}</b>.\n"
                              f"Balansingiz: <b>{pricing.fmt(bal)}</b>.\n\n"
                              + _topup_hint(chat_id, await _topup_contact()))
        return False, 0
    return True, (price if ok else 0)


async def _refund(chat_id: str, amount: int, tg: Telegram | None = None, key: str = "") -> None:
    """Generatsiya muvaffaqiyatsiz bo'lsa yechilgan kreditni qaytaradi (va adminga bildiradi)."""
    if amount and amount > 0:
        try:
            async with dbm.Session() as db:
                await pricing.refund(db, chat_id, amount, key)
        except Exception:  # noqa: BLE001 — refund xatosi asosiy oqimni buzmasin
            log.exception("refund xato: %s +%s", chat_id, amount)
            return
        if tg is not None:
            events.fire(tg, "refund", f"↩️ <b>Pul qaytarildi</b>: {pricing.fmt(amount)}\n"
                                      f"👤 {await events.who_by_id(chat_id)}\n🧩 {events.esc(pricing.label_of(key))}")


async def _run_generation(tg: Telegram, chat_id: str, st: dict) -> None:
    """Taqdimot: mavzu, son, muallif va (ixtiyoriy) .docx manba oqimdan keladi."""
    topic = st.get("topic", "")
    gen_key = st.get("key", "slides:taqdimot")
    label, style, default_n = _SLIDE_STYLES.get(gen_key, _SLIDE_STYLES["slides:taqdimot"])
    n = int(st.get("count") or default_n)
    if len(topic) < 3:
        await tg.send_message(chat_id, "❗ Mavzu juda qisqa. Menyudan qaytadan boshlang.")
        return
    # 3D ham, Professional ham konsalting-daraja (pro) kontent oladi; 3D qo'shimcha
    # ravishda to'liq 3D sahna vizuallari bilan pishiriladi — eng qimmat, eng kuchli tarif.
    threed = gen_key == "slides:3d"
    tier = "pro" if gen_key in ("slides:pro", "slides:3d") else ""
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

    async def say(t: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, t)
        else:
            await tg.send_message(chat_id, t)

    token = ai.SOURCE.set(st.get("src_text", ""))
    try:
        lang = await _user_lang(chat_id)
        lname = config.LANG_NAME.get(lang, "o'zbek")
        if pro_direction:
            await progress("Dizayn konsepsiyasi tanlanyapti…")
            spec = await artdirect.direct(topic, direction=pro_direction, seed=f"{chat_id}:{time.time_ns()}",
                                          language=lname)
            bundle_id, bundle_name = spec.bundle_id, spec.direction.name
            style = f"{style} {spec.story_hint()}".strip()
        deck = await slides.generate(topic, slide_count=n, language=lname, extra=style, progress=progress, tier=tier)
        await progress("Foydalanilgan adabiyotlar tuzilyapti…")
        refs_lines = await slides.reference_lines(topic, deck.get("topic_en", ""), lang,
                                                  user_file=st.get("src_name", ""))
        slides.insert_references(deck, refs_lines, lang)
        slides.insert_outline(deck, lang)       # 2-slayd «Reja» — OTM taqdimoti talabi
        if st.get("author"):
            deck["author"] = st["author"]
        await progress("Fayl yig'ilyapti…")
        # .pptx yig'ish CPU+tarmoq (bir necha soniya) — boshqa foydalanuvchilarni to'xtatmasin
        data = await asyncio.to_thread(pptx_build.build, deck, bundle_id, language=lang,
                                       threed=threed, topic=topic)
    except ai.ProviderError as e:
        log.warning("provayder xato (taqdimot · %s): %s", topic, e)
        await _refund(chat_id, charged, tg, gen_key)
        await say(USER_BUSY)
        await _notify_admins(tg, f"AI provayder (Taqdimot · «{topic}»): {e}")
        return
    except ai.AIError as e:
        # Mazmunli, mijoz tuzata oladigan xato — xavfsiz ko'rsatiladi.
        await _refund(chat_id, charged, tg, gen_key)
        await say(f"❌ {events.esc(e)}")
        return
    except Exception as e:  # noqa: BLE001
        log.exception("generatsiya xato: %s", topic)
        await _refund(chat_id, charged, tg, gen_key)
        await say(USER_BUSY)
        await _notify_admins(tg, f"Texnik xato (Taqdimot · «{topic}»): {type(e).__name__}: {e}")
        return
    finally:
        ai.SOURCE.reset(token)

    fname = re.sub(r"[^\w\s-]", "", topic)[:40].strip().replace(" ", "_") or "taqdimot"
    count = len(deck.get("slides", []))
    res = await tg.send_document(chat_id, data, f"{fname}.pptx",
                                 caption=events.clip(
                                     f"✅ <b>{events.esc(str(deck.get('title') or topic)[:300])}</b>\n"
                                     f"📊 {count} slayd (adabiyotlar bilan)  ·  🎨 {events.esc(bundle_name)} — tayyor!",
                                     1024))
    if res.get("ok"):
        gid = await _record(chat_id, label, topic, res, price=charged)
        await say("✅ Taqdimot tayyor! 🎉")
        events.fire(tg, "gen_done", f"✅ <b>Yangi ish: {events.esc(label)}</b>\n"
                                    f"👤 {await events.who_by_id(chat_id)}\n"
                                    f"📝 Mavzu: {events.esc(topic)}{_src_note(st)}\n"
                                    f"💵 Narx: {pricing.fmt(charged) if charged else 'tekin'}\n"
                                    f"📊 {count} slayd · 🎨 {events.esc(bundle_name)}"
                                    + (f"\n✍️ Muallif: {events.esc(st['author'])}" if st.get("author") else "")
                                    + (f"\n🆔 #{gid}" if gid else ""), file=_file_id_of(res))
        await works.ask_rating(tg, chat_id, gid)
    else:
        await _refund(chat_id, charged, tg, gen_key)   # fayl yetkazilmadi — kreditni qaytaramiz
        await say("⚠️ Fayl yuborilmadi, to'lov qaytarildi. Qayta urinib ko'ring.")


def _src_note(st: dict | None) -> str:
    return f" (📄 {events.esc(st['src_name'])} asosida)" if st and st.get("src_name") else ""


async def _quiz_menu(tg: Telegram, chat_id: str, price: int = 0) -> None:
    """«🧠 Quiz / Test» bosilganda: AI yangi test tuzadimi yoki tayyor testni yechamizmi."""
    tag = pricing.fmt(price) if price > 0 else "tekin"
    kb = {"inline_keyboard": [
        [{"text": f"📝 Test yaratish · {tag}", "callback_data": "quizmenu:create"}],
        [{"text": "🧩 Tayyor testni yechish · tekin", "callback_data": "quizmenu:solve"}],
    ]}
    await tg.send_message(
        chat_id,
        "🧠 <b>Quiz / Test</b>\n\n"
        f"• <b>Test yaratish</b> ({tag}) — mavzu yoki .docx fayl berasiz, AI savollar tuzadi va darhol yechasiz.\n"
        "• <b>Tayyor testni yechish</b> (tekin) — mavjud testlardan birini tanlaysiz.\n"
        "• Guruhda: botni guruhga qo'shib /start_test bosing (tekin).",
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
    await tg.send_message(chat_id, f"📊 <b>Statistikangiz</b>\n👤 {events.esc(u.name or '—')}\n📞 {u.phone or 'kiritilmagan'}\n"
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
        me = await dbm.upsert_user(db, chat_id, frm)
        # darhol commit: aks holda users qatori shu update oxirigacha qulflangan qoladi va ichkaridagi
        # alohida sessiyalar (_charge, karusel file_id keshi) 30 s kutib «database is locked» bilan
        # yiqiladi — shu vaqt chat navbati ham to'xtaydi (foydalanuvchi bosgan tugmalar javobsiz).
        await db.commit()
        if me.is_blocked and not await admin.is_admin(db, chat_id):
            await tg.answer_callback(cq_id, "🚫 Hisobingiz bloklangan.", alert=True)
            return

    if data.startswith("wz:"):
        await _flow_callback(tg, db, chat_id, cq, data)
        return

    if data.startswith("rt:"):                  # foydalanuvchi bahosi (1–5 ⭐)
        await works.on_callback(tg, db, cq)
        return

    if data.startswith("pay:"):                 # chek orqali to'lov (foydalanuvchi va admin tugmalari)
        await payments.on_callback(tg, db, cq)
        return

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
        else:  # quizmenu:create — pullik, umumiy oqim orqali
            await _start_flow(tg, db, chat_id, "tool:quiz")
        return

    if data.startswith(("solo:", "group:")):
        await tg.answer_callback(cq_id)
        mode, filename = data.split(":", 1)
        cfg = await settings.get_all(db)
        quiz.TIME_PER_QUESTION = int(cfg["quiz:time"])
        quiz.QUESTIONS_COUNT = int(cfg["quiz:max_q"])
        subject = events.esc(re.sub(r"\.(txt|docx)$", "", filename).replace("_", " "))
        if mode == "solo":
            n = await quiz.start_solo(tg, chat_id, filename)
            where = "🤖 bot (shaxsiy chat)"
        else:
            await db.commit()
            n = await quiz.start_group(tg, chat_id, filename, group_title=chat.get("title") or "", starter=frm)
            where = f"👥 guruh «{events.esc(chat.get('title') or '—')}» (<code>{events.esc(chat_id)}</code>)"
            if n:
                row, _ = await dbm.upsert_chat(db, chat)
                row.quizzes = (row.quizzes or 0) + 1
        if n:
            events.fire(tg, "quiz_start", f"🧠 <b>Quiz boshlandi</b>\n👤 Kim: {events.who(frm, uid)}\n"
                                          f"📍 Qayerda: {where}\n📚 Fan: {subject}\n📌 {n} savol")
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
            if GEN.get(chat_id, {}).get("key") == "slides:3d":
                await _send_design(tg, chat_id, 0)       # 3D — jonli animatsiya karuseli
            else:
                await _send_gallery(tg, chat_id, 0)
        elif sub == "g" and len(parts) == 3 and parts[2].isdigit():
            await tg.answer_callback(cq_id)
            await _send_gallery(tg, chat_id, int(parts[2]), message_id)
        elif sub == "v" and len(parts) == 3 and parts[2].isdigit():
            await tg.answer_callback(cq_id)
            await _send_design(tg, chat_id, int(parts[2]), message_id)
        elif sub == "back":
            await tg.answer_callback(cq_id)
            label = _SLIDE_STYLES.get(GEN.get(chat_id, {}).get("key", ""), ("Taqdimot",))[0]
            await _send_design_choice(tg, chat_id, label)
        elif sub == "cancel":
            FLOW.pop(chat_id, None)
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
        st = FLOW.get(chat_id) or {}
        await tg.answer_callback(cq_id)
        if st.get("step") != "titul":
            return
        FLOW.pop(chat_id, None)
        await db.commit()
        await _launch(tg, chat_id, st, {})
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
           f"👤 Ism: {events.esc(u.name) if (u and u.name) else '—'}\n"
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


# ===================== buyurtma oqimi (wizard) =====================
_CANCEL_ROW = [{"text": "✖️ Bekor qilish", "callback_data": "wz:cancel"}]

_EXAMPLES = {
    "slides": "«Raqamli iqtisodiyot», «Amir Temur davlati»",
    "tool:quiz": "«O'zbekiston tarixi», «Hujayra tuzilishi»",
    "tool:krosvord": "«Kimyoviy elementlar», «O'zbek adabiyoti»",
    "tool:infografika": "«Orol dengizi fojiasi», «Sun'iy intellekt»",
}


def _flow_label(key: str) -> str:
    return "🧠 Test yaratish" if key == "tool:quiz" else menu.label_of(key)


def _is_slides(key: str) -> bool:
    return key in _SLIDE_STYLES


async def _start_flow(tg: Telegram, db, chat_id: str, key: str) -> None:
    """Xizmat tanlandi: avval «mavzudanmi yoki .docx dan?» so'raladi."""
    label = _flow_label(key)
    if not await settings.service_on(db, key):
        await tg.send_message(chat_id, f"⏸ <b>{label}</b> vaqtincha o'chirilgan. Keyinroq urinib ko'ring.")
        return
    if not ai.has_any_key():
        await tg.send_message(chat_id, "❌ Hozircha AI sozlanmagan. Birozdan keyin urinib ko'ring.")
        return
    JOB.pop(chat_id, None)
    TGEN.pop(chat_id, None)
    FLOW[chat_id] = {"key": key, "step": "src"}
    price = await pricing.get_price(db, key)
    price_line = (f"\n💵 Narxi: <b>{pricing.fmt(price)}</b> — ish boshlanganda balansdan yechiladi."
                  if price > 0 else "\n🆓 Bu xizmat hozir tekin.")
    kb = {"inline_keyboard": [
        [{"text": "✍️ Mavzu yozaman", "callback_data": "wz:src:topic"}],
        [{"text": "📄 .docx fayl yuboraman", "callback_data": "wz:src:file"}],
        _CANCEL_ROW]}
    await tg.send_message(chat_id, f"<b>{label}</b>{price_line}\n\nQanday tayyorlaymiz?\n"
                                   "• <b>Mavzudan</b> — mavzuni yozasiz, qolganini AI tayyorlaydi.\n"
                                   "• <b>.docx fayldan</b> — ma'ruza, konspekt yoki maqolangizni yuborasiz, "
                                   "ish shu matn asosida tuziladi.", reply_markup=kb)


async def _ask_topic(tg: Telegram, chat_id: str, st: dict) -> None:
    st["step"] = "topic"
    ex = _EXAMPLES.get("slides" if _is_slides(st["key"]) else st["key"], "«Raqamli iqtisodiyot»")
    await tg.send_message(chat_id, f"✍️ <b>Mavzuni</b> yozing.\nMasalan: {ex}.",
                          reply_markup={"inline_keyboard": [_CANCEL_ROW]})


async def _ask_file(tg: Telegram, db, chat_id: str, st: dict) -> None:
    st["step"] = "file"
    kb = int(await settings.get(db, "misc:docx_kb"))
    await tg.send_message(chat_id, f"📄 <b>.docx</b> (yoki .txt) faylni yuboring — {kb} KB gacha.\n"
                                   "Fayldagi matn manba sifatida ishlatiladi, mavzu sarlavhadan olinadi.",
                          reply_markup={"inline_keyboard": [_CANCEL_ROW]})


async def _after_topic(tg: Telegram, db, chat_id: str, st: dict, frm: dict | None = None) -> None:
    if _is_slides(st["key"]):
        await _ask_name(tg, chat_id, st, frm)
    else:
        await _ask_count(tg, db, chat_id, st)


async def _ask_name(tg: Telegram, chat_id: str, st: dict, frm: dict | None = None) -> None:
    st["step"] = "name"
    rows = []
    tg_name = author.clean(" ".join(x for x in ((frm or {}).get("first_name"), (frm or {}).get("last_name")) if x))
    if author.valid(tg_name):
        st["tg_name"] = tg_name
        rows.append([{"text": f"👤 {tg_name}", "callback_data": "wz:name:tg"}])
    rows.append([{"text": "⏭ Ismsiz", "callback_data": "wz:name:skip"}])
    rows.append(_CANCEL_ROW)
    await tg.send_message(chat_id, "👤 Muqovaga yoziladigan <b>ism va familiyangizni</b> yozing.\n"
                                   "Masalan: «Alisher Karimov».", reply_markup={"inline_keyboard": rows})


async def _ask_count(tg: Telegram, db, chat_id: str, st: dict, error: str = "") -> None:
    lo, hi, d, unit = await settings.count_range(db, st["key"])
    st["step"] = "count"
    st["range"] = (lo, hi)
    picks = sorted({lo, d, (d + hi) // 2, hi})
    row = [{"text": str(v), "callback_data": f"wz:n:{v}"} for v in picks]
    extra = "\n<i>«Foydalanilgan adabiyotlar» slaydi qo'shimcha beriladi.</i>" if _is_slides(st["key"]) else ""
    head = f"❗ {error}\n\n" if error else ""
    await tg.send_message(chat_id, f"{head}🔢 Nechta <b>{unit}</b> bo'lsin? <b>{lo}–{hi}</b> oralig'ida son "
                                   f"yozing yoki tanlang.{extra}", reply_markup={"inline_keyboard": [row, _CANCEL_ROW]})


async def _set_count(tg: Telegram, db, chat_id: str, st: dict, raw: str) -> None:
    lo, hi = st.get("range") or (1, 1000)
    t = raw.strip().split()[0] if raw.strip() else ""
    if not t.isdigit() or not (lo <= int(t) <= hi):
        await _ask_count(tg, db, chat_id, st, f"Son {lo} dan {hi} gacha bo'lishi kerak.")
        return
    st["count"] = int(t)
    await _after_count(tg, db, chat_id, st)


async def _after_count(tg: Telegram, db, chat_id: str, st: dict) -> None:
    key = st["key"]
    if _is_slides(key):
        st["step"] = "design"
        await _send_design_choice(tg, chat_id, _SLIDE_STYLES[key][0])
        return
    if docs.needs_titul(key) and not await _load_titul(chat_id):
        st["step"] = "titul"
        await tg.send_message(chat_id, titul.PROMPT, reply_markup={"inline_keyboard": [
            [{"text": "⏭ O'tkazib yuborish (bo'sh chiziqlar)", "callback_data": "titul:skip"}], _CANCEL_ROW]})
        return
    await db.commit()  # generatsiya uzoq — tashqi tranzaksiyani ushlab turmaymiz
    await _launch(tg, chat_id, FLOW.pop(chat_id, st))


async def _launch(tg: Telegram, chat_id: str, st: dict, info: dict | None = None) -> None:
    key = st["key"]
    if _is_slides(key):
        await _run_generation(tg, chat_id, st)
    elif key == "tool:quiz":
        await _run_test_gen(tg, chat_id, st["topic"], auto_solo=True, count=st.get("count"), st=st)
    else:
        if info is None and docs.needs_titul(key):
            info = await _load_titul(chat_id)
        await _run_job(tg, chat_id, key, st["topic"], info, count=st.get("count"), st=st)


async def _flow_text(tg: Telegram, db, chat_id: str, text: str, frm: dict) -> None:
    st = FLOW[chat_id]
    step = st.get("step")
    t = text.strip()
    if step in ("src", "topic"):
        if not (3 <= len(t) <= 200):
            await tg.send_message(chat_id, "❗ Mavzu 3–200 belgi bo'lsin. Qaytadan yozing.",
                                  reply_markup={"inline_keyboard": [_CANCEL_ROW]})
            st["step"] = "topic"
            return
        st["topic"] = t
        await _after_topic(tg, db, chat_id, st, frm)
    elif step == "file":
        await tg.send_message(chat_id, "📄 Iltimos, <b>.docx</b> faylni yuboring yoki «✖️ Bekor qilish» ni bosing.",
                              reply_markup={"inline_keyboard": [
                                  [{"text": "✍️ Mavzu yozaman", "callback_data": "wz:src:topic"}], _CANCEL_ROW]})
    elif step == "name":
        if not author.valid(t):
            await tg.send_message(chat_id, "❗ Ism-familiya 3–60 belgi, harflardan iborat bo'lsin. Qaytadan yozing.",
                                  reply_markup={"inline_keyboard": [
                                      [{"text": "⏭ Ismsiz", "callback_data": "wz:name:skip"}], _CANCEL_ROW]})
            return
        st["author"] = author.clean(t)
        await _ask_count(tg, db, chat_id, st)
    elif step == "count":
        await _set_count(tg, db, chat_id, st, t)
    elif step == "design":
        await tg.send_message(chat_id, "🎨 Yuqoridagi tugmalardan dizaynni tanlang.")
    elif step == "titul":
        info = titul.parse(t)
        await _save_titul(db, chat_id, info)
        FLOW.pop(chat_id, None)
        await db.commit()
        await _launch(tg, chat_id, st, info)


async def _flow_file(tg: Telegram, db, chat_id: str, doc: dict) -> None:
    st = FLOW[chat_id]
    fname = doc.get("file_name") or "manba.docx"
    if not fname.lower().endswith(source.EXTS):
        await tg.send_message(chat_id, "❌ Faqat <b>.docx</b> yoki <b>.txt</b> fayl qabul qilinadi.")
        return
    limit = int(await settings.get(db, "misc:docx_kb")) * 1024
    if int(doc.get("file_size") or 0) > limit:
        await tg.send_message(chat_id, f"❌ Fayl juda katta. Eng ko'pi {limit // 1024} KB.")
        return
    data = await tg.download_file(doc["file_id"], max_bytes=limit)
    if not data:
        await tg.send_message(chat_id, "❌ Faylni yuklab bo'lmadi. Qayta yuboring.")
        return
    try:
        text = await asyncio.to_thread(source.extract, data, fname)
    except source.SourceError as e:
        await tg.send_message(chat_id, f"❌ {events.esc(e)}")
        return
    st["src_text"] = text[:source.MAX_CHARS]
    st["src_name"] = author.clean(fname)[:60]
    st["topic"] = source.guess_topic(text, fname)
    await tg.send_message(chat_id, f"✅ Fayl qabul qilindi ({len(text):,} belgi).".replace(",", " ")
                          + f"\n📝 Mavzu: <b>{events.esc(st['topic'])}</b>")
    await _after_topic(tg, db, chat_id, st, None)


async def _flow_callback(tg: Telegram, db, chat_id: str, cq: dict, data: str) -> None:
    st = FLOW.get(chat_id)
    parts = data.split(":")
    if parts[1] == "cancel":
        FLOW.pop(chat_id, None)
        await tg.answer_callback(cq["id"], "Bekor qilindi")
        await tg.send_message(chat_id, "✖️ Bekor qilindi.")
        return
    if not st:
        await tg.answer_callback(cq["id"], "⌛ Bu tugma eskirgan. Menyudan qaytadan boshlang.", alert=True)
        return
    await tg.answer_callback(cq["id"])
    if parts[1] == "src" and st.get("step") in ("src", "file", "topic"):
        if parts[2] == "file":
            await _ask_file(tg, db, chat_id, st)
        else:
            await _ask_topic(tg, chat_id, st)
    elif parts[1] == "name" and st.get("step") == "name":
        if parts[2] == "tg" and st.get("tg_name"):
            st["author"] = st["tg_name"]
        else:
            st.pop("author", None)
        await _ask_count(tg, db, chat_id, st)
    elif parts[1] == "n" and st.get("step") == "count" and len(parts) == 3:
        await _set_count(tg, db, chat_id, st, parts[2])


async def _on_action(tg: Telegram, db, chat_id: str, uid: str, key: str) -> None:
    if key == "tool:quiz":
        if not await quiz.gate(tg, db, chat_id, uid):
            return
        if not await settings.service_on(db, key):
            await tg.send_message(chat_id, "⏸ <b>Quiz / Test</b> vaqtincha o'chirilgan. Keyinroq urinib ko'ring.")
            return
        await _quiz_menu(tg, chat_id, await pricing.get_price(db, key))
        return
    if key in _SLIDE_STYLES:
        await _start_flow(tg, db, chat_id, key)
        return
    if key == "u:balance":
        u = (await db.scalars(dbm.select(dbm.User).where(dbm.User.chat_id == chat_id))).first()
        await tg.send_message(chat_id, f"💰 Balans: <b>{pricing.fmt(u.balance if u else 0)}</b>\n\n"
                                       + _topup_hint(chat_id, str(await settings.get(db, "misc:topup_contact"))),
                              reply_markup={"inline_keyboard": [[{"text": "💳 Balansni to'ldirish",
                                                                  "callback_data": "pay:start"}]]})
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
        await _start_flow(tg, db, chat_id, key)
        return
    await tg.send_message(chat_id, f"<b>{menu.label_of(key)}</b> bo'limi tez orada ishga tushadi.")


async def _run_job(tg: Telegram, chat_id: str, key: str, topic: str, info: dict | None = None, *,
                   count: int | None = None, st: dict | None = None) -> None:
    """Krosvord / infografika / hujjat generatsiyasi — mavzu (va ixtiyoriy son, .docx manba) bilan."""
    label = menu.label_of(key)
    st = st or {}
    # narx bo'lsa — generatsiyadan oldin atomik yechiladi; xato bo'lsa qaytariladi
    ok, charged = await _charge(tg, chat_id, key)
    if not ok:
        return
    wait = await tg.send_message(chat_id, f"⏳ <b>{label}</b> tayyorlanmoqda…\n<i>{events.esc(topic)}</i>")
    msg_id = (wait or {}).get("result", {}).get("message_id")

    async def done(ok_text: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, ok_text)
        else:
            await tg.send_message(chat_id, ok_text)

    lang = await _user_lang(chat_id)
    lname = config.LANG_NAME.get(lang, "o'zbek")
    unit = settings.COUNTED.get(key, ("",))[0]
    token = ai.SOURCE.set(st.get("src_text", ""))
    res: dict = {}
    gid: int | None = None
    try:
        if key == "tool:krosvord":
            puzzle, answers, clues = await krosvord.generate(topic, lname, count)
            res = await tg.send_photo(chat_id, puzzle, caption=events.clip(f"🧩 <b>Krossvord</b> — {events.esc(topic)}", 1024))
            await tg.send_message(chat_id, clues)
            await tg.send_photo(chat_id, answers, caption="✅ Javoblar")
            gid = await _record(chat_id, "🧩 Krossvord", topic, res, price=charged)
            await done("✅ Krossvord tayyor! 🎉")
        elif key == "tool:infografika":
            png, caption = await infografika.generate(topic, lname, count)
            res = await tg.send_photo(chat_id, png, caption=events.clip(caption, 1024))
            gid = await _record(chat_id, "📊 Infografika", topic, res, price=charged)
            await done("✅ Infografika tayyor! 🎉")
        else:  # insho + barcha hujjat turlari
            async def progress(step: str) -> None:
                if msg_id:
                    try:
                        await tg.edit_message(chat_id, msg_id,
                                              f"⏳ <b>{label}</b> tayyorlanmoqda…\n<i>{events.esc(topic)}</i>\n{step}")
                    except Exception:  # noqa: BLE001 — holat xabari muhim emas
                        pass
            files = await docs.generate(key, topic, lang, info=info, progress=progress, size=count)
            data, fname, caption = files[0]
            res = await tg.send_document(chat_id, data, fname, caption=events.clip(caption, 1024))
            gid = await _record(chat_id, label, topic, res, price=charged)
            for extra, ename, ecap in files[1:]:      # maqola: Acta NUUz .tex
                await tg.send_document(chat_id, extra, ename, caption=events.clip(ecap, 1024))
            await done(f"✅ {label} tayyor! 🎉")
        if not (res or {}).get("ok"):
            await _refund(chat_id, charged, tg, key)   # fayl yetkazilmadi — kreditni qaytaramiz
            return
        events.fire(tg, "gen_done", f"✅ <b>Yangi ish: {events.esc(label)}</b>\n"
                                    f"👤 {await events.who_by_id(chat_id)}\n"
                                    f"📝 Mavzu: {events.esc(topic)}{_src_note(st)}\n"
                                    f"💵 Narx: {pricing.fmt(charged) if charged else 'tekin'}"
                                    + (f"\n🔢 {count} {unit}" if count else "")
                                    + (f"\n🆔 #{gid}" if gid else ""), file=_file_id_of(res))
        await works.ask_rating(tg, chat_id, gid)
    except ai.ProviderError as e:
        log.warning("provayder xato (%s / %s): %s", key, topic, e)
        await _refund(chat_id, charged, tg, key)
        await done(USER_BUSY)
        await _notify_admins(tg, f"AI provayder ({label} · «{topic}»): {e}")
    except ai.AIError as e:
        # Mazmunli, mijoz tuzata oladigan xato (mavzu qisqa va h.k.) — xavfsiz ko'rsatiladi.
        await _refund(chat_id, charged, tg, key)
        await done(f"❌ {events.esc(e)}")
    except Exception as e:  # noqa: BLE001
        log.exception("job xato: %s / %s", key, topic)
        await _refund(chat_id, charged, tg, key)
        await done(USER_BUSY)
        await _notify_admins(tg, f"Texnik xato ({label} · «{topic}»): {type(e).__name__}: {e}")
    finally:
        ai.SOURCE.reset(token)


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


async def _run_test_gen(tg: Telegram, chat_id: str, raw: str, *, auto_solo: bool = False,
                        count: int | None = None, st: dict | None = None) -> None:
    """AI test yaratadi, format D faylini saqlaydi, natijani ko'rsatadi.

    auto_solo=False (admin «🤖 AI yaratadi»): test umumiy bankka qo'shiladi, hamma yechadi. TEKIN.
    auto_solo=True (foydalanuvchi «📝 Test yaratish»): PULLIK («tool:quiz» narxi) — fayl foydalanuvchiga
    yuboriladi, darhol yakka test boshlanadi, so'ng fayl umumiy bankdan o'chiriladi. Test yetkazilmasa
    (har qanday sabab) yechilgan pul to'liq qaytariladi."""
    st = st or {}
    topic, n = _parse_test_topic(raw)
    if count:
        n = int(count)
    if len(topic) < 3:
        await tg.send_message(chat_id, "❗ Mavzu juda qisqa. Qaytadan urinib ko'ring.")
        return
    charged = 0
    if auto_solo:
        ok, charged = await _charge(tg, chat_id, "tool:quiz")
        if not ok:
            return
    delivered = False
    wait = await tg.send_message(chat_id, f"⏳ <b>{events.esc(topic)}</b> bo'yicha {n} ta test savoli tuzilyapti…")
    msg_id = (wait or {}).get("result", {}).get("message_id")

    async def done(t: str) -> None:
        if msg_id:
            await tg.edit_message(chat_id, msg_id, t)
        else:
            await tg.send_message(chat_id, t)

    lang = await _user_lang(chat_id)
    token = ai.SOURCE.set(st.get("src_text", ""))
    try:
        data = await ai.complete(_test_sys(config.LANG_NAME.get(lang, "o'zbek")),
                                 f"Mavzu: {topic}. Aniq {n} ta savol.", json_mode=True,
                                 temperature=0.7, max_tokens=min(8192, 1200 + 260 * n))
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
        blocks = blocks[:n]
        if len(blocks) < 3:
            await done("❌ Test tuzilmadi, mavzuni aniqroq yozib ko'ring."
                       + (" To'lov qaytarildi." if charged else ""))
            return
        test_text = "\n\n".join(blocks) + "\n"
        filename, qcount = quiz.save_test(topic, test_text)
        if not qcount:
            await done("❌ Test saqlanmadi (format xatosi), qayta urinib ko'ring."
                       + (" To'lov qaytarildi." if charged else ""))
            return
        if not auto_solo:
            delivered = True
            await done(f"✅ Test tayyor!\n📄 <b>{events.esc(filename)}</b> · {qcount} ta savol\n"
                       "Foydalanuvchilar «🧠 Quiz / Test» orqali ishlaydi.")
            return
        # Foydalanuvchi o'zi yaratgan test: faylni beramiz, darhol yechamiz, bankdan olib tashlaymiz.
        try:
            await done(f"✅ Test tayyor! <b>{events.esc(topic)}</b> · {qcount} ta savol")
            res = await tg.send_document(chat_id, test_text.encode("utf-8"), filename,
                                         caption="📄 Testingiz (.txt). Keyin yana ishlatishingiz mumkin.")
            started = await quiz.start_solo(tg, chat_id, filename)
            delivered = bool((res or {}).get("ok")) or bool(started)
        finally:
            path = quiz.test_path(filename)  # start_solo savollarni xotiraga oldi — endi faylni olib tashlaymiz
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        if delivered:
            await _record(chat_id, "🧠 Test", topic, res or {}, price=charged)
            who = await events.who_by_id(chat_id)
            events.fire(tg, "quiz_start", f"🧠 <b>Quiz boshlandi</b>\n👤 Kim: {who}\n"
                                          f"📍 Qayerda: 🤖 bot (shaxsiy chat)\n"
                                          f"📚 Fan: {events.esc(topic)} (AI test){_src_note(st)}\n📌 {qcount} savol")
            events.fire(tg, "gen_done", f"✅ <b>Yangi ish: 🧠 Test yaratish</b>\n👤 {who}\n"
                                        f"📝 Mavzu: {events.esc(topic)}{_src_note(st)}\n"
                                        f"💵 Narx: {pricing.fmt(charged) if charged else 'tekin'}\n🔢 {qcount} savol")
    except ai.ProviderError as e:
        log.warning("test-gen provayder xato (%s): %s", topic, e)
        await done(USER_BUSY)
        await _notify_admins(tg, f"AI provayder (Test · «{topic}»): {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("test-gen xato: %s", topic)
        await done(USER_BUSY)
        await _notify_admins(tg, f"Texnik xato (Test · «{topic}»): {type(e).__name__}: {e}")
    finally:
        ai.SOURCE.reset(token)
        if charged and not delivered:
            await _refund(chat_id, charged, tg, "tool:quiz")


async def _on_my_chat_member(tg: Telegram, db, upd: dict) -> None:
    """Bot guruhga qo'shildi / chiqarildi — guruhlar ro'yxati (reklama uchun) shu yerda yuritiladi."""
    chat = upd.get("chat") or {}
    if chat.get("type") not in ("group", "supergroup", "channel"):
        return
    status = ((upd.get("new_chat_member") or {}).get("status")) or ""
    frm = upd.get("from") or {}
    title = events.esc(chat.get("title") or "—")
    if status in ("member", "administrator"):
        _row, changed = await dbm.upsert_chat(db, chat, active=True, added_by=str(frm.get("id") or ""))
        await db.commit()
        if changed:
            events.fire(tg, "group", f"➕ <b>Bot guruhga qo'shildi</b>\n👥 {title} (<code>{events.esc(chat.get('id'))}</code>)\n"
                                     f"👤 Qo'shdi: {events.who(frm)}")
    elif status in ("left", "kicked"):
        await dbm.deactivate_chat(db, str(chat.get("id")))
        await db.commit()
        events.fire(tg, "group", f"➖ <b>Bot guruhdan chiqarildi</b>\n👥 {title} (<code>{events.esc(chat.get('id'))}</code>)\n"
                                 f"👤 {events.who(frm)}")


# ===================== dispatch =====================
async def handle_update(tg: Telegram, update: dict) -> None:
    if "poll_answer" in update:
        await quiz.on_poll_answer(tg, update["poll_answer"])
        return
    async with dbm.Session() as db:
        try:
            if "message" in update or "callback_query" in update:
                m = update.get("message") or (update["callback_query"].get("message") or {})
                chat = m.get("chat") or {}
                # pastki menyu eskirgan bo'lsa — keyingi oddiy javobga ilinadi (/start shart emas; menusync.py)
                proxy = await menusync.wrap(tg, db, str(chat.get("id") or ""), chat.get("type"))
                if "message" in update:
                    await _on_message(proxy or tg, db, update["message"])
                else:
                    await _on_callback(proxy or tg, db, update["callback_query"])
                await menusync.record(db, proxy)
            elif "my_chat_member" in update:
                await _on_my_chat_member(tg, db, update["my_chat_member"])
            await db.commit()
        except Exception:  # noqa: BLE001
            await db.rollback()
            log.exception("update %s xato", update.get("update_id"))
