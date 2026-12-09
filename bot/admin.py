"""Bot ichidagi admin (faqat egasi) — sayt yo'q.

Buyurtmachi so'ragan hamma narsa bitta joyda:
  • AI provayderlarni yoqish/o'chirish,
  • barcha foydalanuvchilar + qidirish + necha kishi bloklangan/to'xtatgan,
  • testlarni boshqarish,
  • majburiy obuna (kanallar) sozlamalari,
  • reklama (broadcast) yuborish.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timezone

from sqlalchemy import select

from bot import ai, config, db as dbm, pricing, quiz
from bot.tg import Telegram

log = logging.getLogger("buyurtma.admin")

# Egasining kutilayotgan kiritishi: chat_id -> rejim ("broadcast" | "search" | "channel" | "addadmin").
PENDING: dict[str, str] = {}

# Reklama qoralamasi (admin bo'yicha): {text, btn_text, url}.
BC_DRAFT: dict[str, dict] = {}

# Reklama shablonlari — tanlab, matn/tugma/URL ni tahrirlab yuboriladi.
# {btn_text, url} bo'sh bo'lsa, xabar tugmasiz (oddiy) yuboriladi.
BC_TEMPLATES: list[dict] = [
    {"name": "📢 Kanalga taklif",
     "text": "📢 <b>Rasmiy kanalimizga qo'shiling!</b>\n\nEng so'nggi testlar, yangiliklar va foydali "
             "materiallar shu yerda. Obuna bo'ling va birinchilardan bo'lib xabardor bo'ling 👇",
     "btn_text": "📢 Kanalga o'tish", "url": "https://t.me/"},
    {"name": "🧠 Yangi test",
     "text": "🧠 <b>Yangi test qo'shildi!</b>\n\nBilimingizni sinab ko'ring — hoziroq ishlang va "
             "reytingdan joy oling. Omad! 🎯",
     "btn_text": "🧠 Testni boshlash", "url": "https://t.me/"},
    {"name": "🖥️ Taqdimot xizmati",
     "text": "🖥️ <b>Bir daqiqada professional taqdimot!</b>\n\nMavzuni yozing — tizim mavzuga mos "
             "dizayn tanlab, tayyor .pptx faylini beradi. Sinab ko'ring 🚀",
     "btn_text": "🚀 Boshlash", "url": "https://t.me/"},
    {"name": "🎁 Aksiya / e'lon",
     "text": "🎁 <b>Maxsus taklif!</b>\n\nCheklangan muddatli aksiya — imkoniyatni boy bermang.",
     "btn_text": "🎁 Batafsil", "url": "https://t.me/"},
    {"name": "✍️ Bo'sh (o'zim yozaman)", "text": "", "btn_text": "", "url": ""},
]


async def is_admin(db, chat_id: str | int) -> bool:
    """Ega: .env dagi doimiy adminlar yoki panelda qo'shilgan (DB) adminlar."""
    if config.is_owner(chat_id):
        return True
    return str(chat_id) in await dbm.get_admins(db)


# Admin navigatsiya bo'limlari: (tugma matni, bo'lim kaliti). Doimiy pastki panel.
NAV: list[tuple[str, str]] = [
    ("🤖 AI provayderlar", "prov"),
    ("💵 Narxlar", "prices"),
    ("👥 Foydalanuvchilar", "users"),
    ("🔎 Foydalanuvchi qidirish", "search"),
    ("🗂️ Testlarni boshqarish", "tests"),
    ("📣 Majburiy obuna", "sub"),
    ("🛡️ Adminlar", "admins"),
    ("📨 Reklama yuborish", "bc"),
]
BACK_LABEL = "🔙 Bosh menyu"
NAV_LABELS: dict[str, str] = {label: key for label, key in NAV}


def panel_keyboard() -> dict:
    """Doimiy pastki navigatsiya paneli (reply-keyboard), 2 ustun — mobil uchun qulay."""
    rows: list = []
    row: list = []
    for label, _ in NAV:
        row.append({"text": label})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": BACK_LABEL}])
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


async def panel(tg: Telegram, chat_id: str, db=None) -> None:
    summary = ""
    if db is not None:
        c = await dbm.counts(db)
        enabled, channels = await quiz.sub_config(db)
        summary = (f"\n👥 {c['total']} · faol {c['active']} · bloklangan {c['blocked']} · to'xtatgan {c['stopped']}"
                   f"\n📂 testlar: {len(quiz.list_test_files())} · 📢 obuna: {'🟢' if enabled else '🔴'} "
                   f"({len(channels)} kanal)")
    await tg.send_message(chat_id, f"🛠 <b>{config.BRAND} — boshqaruv</b>\nBot: <code>{config.masked_token()}</code>{summary}",
                          reply_markup=panel_keyboard())


def _back(cb: str = "adm:home") -> dict:
    return {"inline_keyboard": [[{"text": "⬅️ Orqaga", "callback_data": cb}]]}


def _with_back(rows: list | None, cb: str = "adm:home") -> dict:
    """Istalgan inline klaviaturaga «⬅️ Orqaga» qatorini qo'shadi."""
    rows = list(rows or [])
    rows.append([{"text": "⬅️ Orqaga", "callback_data": cb}])
    return {"inline_keyboard": rows}


async def open_section(tg: Telegram, db, chat_id: str, section: str) -> None:
    """Navigatsiya tugmasidan kelgan bo'limni ochadi (yangi xabar; nav panel pastda qoladi)."""
    if section == "prov":
        t, kb = await _providers_view(db)
    elif section == "prices":
        t, kb = await _prices_view(db)
    elif section == "users":
        await tg.send_message(chat_id, await _users_view(db), reply_markup=_back())
        return
    elif section == "search":
        PENDING[str(chat_id)] = "search"
        await tg.send_message(chat_id, "🔍 ID, @username yoki ismni yuboring. Bekor: /bekor")
        return
    elif section == "tests":
        t, kb = _tests_view()
    elif section == "sub":
        t, kb = await _sub_view(db)
    elif section == "admins":
        t, kb = await _admins_view(db)
    elif section == "bc":
        await start_broadcast(tg, chat_id)
        return
    else:
        return
    await tg.send_message(chat_id, t, reply_markup=kb)


# ----------------------------------------------------------------- AI provayderlar
async def _providers_view(db) -> tuple[str, dict]:
    rows: list = []
    lines = ["🤖 <b>AI provayderlar</b>",
             "Kalitni shu yerda qo'shing, yoqing yoki o'chiring — hammasi botdan.", ""]
    for name in config.PROVIDER_ENV:
        has_key = ai.key_present(name)
        on = ai.is_enabled(name)
        state = "🟢 yoqilgan" if on else ("⚪️ o'chiq" if has_key else "🔒 kalit yo'q")
        extra = ""
        if has_key:
            src = "panel" if ai.db_has_key(name) else ".env"
            extra = f" · <code>{ai.masked(name)}</code> ({src}) · model: <code>{ai.model_label(name)}</code>"
        lines.append(f"• <b>{name}</b> — {state}{extra}")
        # 1-qator: kalit qo'shish/almashtirish + (kalit bo'lsa) yoqish/o'chirish
        row = [{"text": f"🔑 {name} kalit", "callback_data": f"adm:prov:key:{name}"}]
        if has_key:
            row.append({"text": "🔴 O'chirish" if on else "🟢 Yoqish",
                        "callback_data": f"adm:prov:{'off' if on else 'on'}:{name}"})
        rows.append(row)
        # 2-qator (kalit panelda bo'lsa): model + kalitni o'chirish
        if ai.db_has_key(name):
            rows.append([{"text": f"⚙️ {name} model", "callback_data": f"adm:prov:mdl:{name}"},
                         {"text": f"🗑 {name} kalit", "callback_data": f"adm:prov:del:{name}"}])
    return "\n".join(lines), _with_back(rows)


async def _refresh_ai(db) -> None:
    await db.commit()
    await ai.refresh_from_db(db)


def _topup_kb(cid: str) -> dict:
    return {"inline_keyboard": [[{"text": "💳 Balansni to'ldirish", "callback_data": f"adm:topup:{cid}"}]]}


# ----------------------------------------------------------------- narxlar
async def _prices_view(db) -> tuple[str, dict]:
    prices = await pricing.get_all(db)
    lines = ["💵 <b>Xizmat narxlari</b> (so'm; 1 kredit = 1 so'm)",
             "Har bir xizmat narxini o'zgartiring. <b>0</b> = tekin.", ""]
    rows: list = []
    for key, label in pricing.SERVICES:
        p = prices.get(key, 0)
        tag = "🆓 tekin" if p <= 0 else f"🪙 {pricing.fmt(p)}"
        lines.append(f"• {label} — <b>{tag}</b>")
        rows.append([{"text": f"✏️ {label}: {p if p > 0 else 'tekin'}",
                      "callback_data": f"adm:price:set:{key}"}])
    return "\n".join(lines), _with_back(rows)


# ----------------------------------------------------------------- foydalanuvchilar
async def _users_view(db) -> str:
    c = await dbm.counts(db)
    recent = (await db.scalars(select(dbm.User).order_by(dbm.User.created_at.desc()).limit(20))).all()
    lines = ["👥 <b>Foydalanuvchilar</b>",
             f"Jami: <b>{c['total']}</b> · faol: <b>{c['active']}</b> · "
             f"bloklangan: {c['blocked']} · botni to'xtatgan: {c['stopped']}", "", "<b>So'nggi 20 ta:</b>"]
    for u in recent:
        uname = f"@{u.username}" if u.username else "—"
        lines.append(f"• {u.name or 'Ism yo‘q'} ({uname}) · <code>{u.chat_id}</code> · "
                     f"test {u.tests_passed} · to‘g‘ri {u.correct_answers}")
    return "\n".join(lines)


async def user_card(db, u: dbm.User) -> str:
    uname = f"@{u.username}" if u.username else "—"
    return (f"👤 <b>Foydalanuvchi</b>\n🆔 <code>{u.chat_id}</code>\n👤 {u.name or '—'}\n🔗 {uname}\n"
            f"📞 {u.phone or 'kiritilmagan'}\n🪙 balans: <b>{pricing.fmt(u.balance or 0)}</b>\n"
            f"📝 testlar: {u.tests_passed} · ✅ to‘g‘ri: {u.correct_answers}\n"
            f"holat: {'🚫 bloklangan' if u.is_blocked else ('⏸ botni to‘xtatgan' if u.is_stopped else '🟢 faol')}")


# ----------------------------------------------------------------- testlar
def _tests_view() -> tuple[str, dict]:
    files = quiz.list_test_files()
    add_row = [{"text": "📎 Fayldan", "callback_data": "adm:tadd:file"},
               {"text": "🤖 AI yaratadi", "callback_data": "adm:tadd:ai"}]
    if not files:
        return ("📂 Hozircha testlar yo'q.\nFayldan yuklang yoki AI'ga yaratdiring:",
                _with_back([add_row]))
    rows = [add_row]
    rows += [[{"text": f"🗑 {f}", "callback_data": f"adm:tdel:{f}"}] for f in files[:40]]
    return (f"📂 <b>Testlar ({len(files)})</b>\nYangi qo'shish yoki o'chirish uchun bosing:",
            _with_back(rows))


# ----------------------------------------------------------------- majburiy obuna
async def _sub_view(db) -> tuple[str, dict]:
    enabled, channels = await quiz.sub_config(db)
    rows = [[{"text": "🔴 O'chirish" if enabled else "🟢 Yoqish", "callback_data": "adm:sub:toggle"}],
            [{"text": "➕ Kanal qo'shish", "callback_data": "adm:sub:add"}]]
    for idx, ch in enumerate(channels):
        rows.append([{"text": f"🗑 {ch['id']}", "callback_data": f"adm:sub:del:{idx}"}])
    chans = "\n".join(f"• {c['id']} ({c['url']})" for c in channels) or "Kanal yo'q."
    return f"📢 <b>Majburiy obuna</b>\nHolati: {'🟢 yoqilgan' if enabled else '🔴 o‘chiq'}\n\n{chans}", _with_back(rows)


# ----------------------------------------------------------------- adminlar
async def _admins_view(db) -> tuple[str, dict]:
    env_admins = sorted(config.ADMIN_CHAT_IDS)
    db_admins = await dbm.get_admins(db)
    lines = ["👤 <b>Adminlar</b>", "Doimiy (.env):"]
    lines += [f"• <code>{a}</code>" for a in env_admins] or ["• —"]
    lines.append("Qo'shilgan (panel):")
    lines += [f"• <code>{a}</code>" for a in db_admins] or ["• —"]
    rows = [[{"text": "➕ Admin qo'shish", "callback_data": "adm:admins:add"}]]
    for a in db_admins:
        rows.append([{"text": f"🗑 Olib tashlash: {a}", "callback_data": f"adm:admins:del:{a}"}])
    return "\n".join(lines), _with_back(rows)


# ----------------------------------------------------------------- reklama
def _bc_templates_view() -> tuple[str, dict]:
    rows = [[{"text": t["name"], "callback_data": f"adm:bc:tpl:{i}"}] for i, t in enumerate(BC_TEMPLATES)]
    return ("📨 <b>Reklama yuborish</b>\n\nShablon tanlang — keyin matn, tugma va havolani tahrirlab "
            "yuborasiz:", _with_back(rows))


def _bc_composer_view(chat_id: str) -> tuple[str, dict]:
    d = BC_DRAFT.get(str(chat_id)) or {"text": "", "btn_text": "", "url": ""}
    btn = d.get("btn_text") or "—"
    url = d.get("url") or "—"
    preview = (f"👁 <b>Ko'rinishi:</b>\n\n{d.get('text') or '<i>(matn yo‘q)</i>'}\n"
               f"{('🔘 [ ' + d['btn_text'] + ' ]') if d.get('btn_text') and d.get('url') else ''}\n\n"
               f"— — —\n✏️ Matn, 🔗 tugma matni, 🌐 havolani o'zgartiring:")
    rows = [
        [{"text": "✏️ Matn", "callback_data": "adm:bc:edit:text"}],
        [{"text": f"🔗 Tugma: {btn[:20]}", "callback_data": "adm:bc:edit:btn"},
         {"text": f"🌐 URL: {url[:18]}", "callback_data": "adm:bc:edit:url"}],
        [{"text": "🚫 Tugmasiz qilish", "callback_data": "adm:bc:nobtn"}],
        [{"text": "✅ Hammaga yuborish", "callback_data": "adm:bc:send"}],
    ]
    return preview, _with_back(rows, "adm:bc")


async def start_broadcast(tg: Telegram, chat_id: str) -> None:
    t, kb = _bc_templates_view()
    await tg.send_message(chat_id, t, reply_markup=kb)


async def run_broadcast(tg: Telegram, by_chat_id: str, text: str, reply_markup: dict | None = None) -> dict:
    async with dbm.Session() as db:
        users = (await db.scalars(
            select(dbm.User).where(dbm.User.is_blocked.is_(False), dbm.User.is_stopped.is_(False)))).all()
        rec = dbm.Broadcast(by_chat_id=str(by_chat_id), text=text, total=len(users))
        db.add(rec)
        await db.flush()
        rec_id = rec.id
        await db.commit()
    sent = failed = 0
    stopped: list[str] = []
    for i, u in enumerate(users):
        res = await tg.send_message(u.chat_id, text, reply_markup=reply_markup)
        if res.get("ok"):
            sent += 1
        else:
            failed += 1
            d = str(res.get("description", "")).lower()
            if "blocked" in d or "deactivated" in d or "chat not found" in d:
                stopped.append(u.chat_id)
        if i % 20 == 19:
            await asyncio.sleep(1.0)
    async with dbm.Session() as db:
        for cid in stopped:
            uu = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == cid))).first()
            if uu is not None:
                uu.is_stopped = True
        rec = await db.get(dbm.Broadcast, rec_id)
        if rec is not None:
            rec.sent, rec.failed, rec.finished_at = sent, failed, datetime.now(timezone.utc)
        await db.commit()
    return {"total": len(users), "sent": sent, "failed": failed}


# ----------------------------------------------------------------- egasining matnli javobi
async def handle_owner_text(tg: Telegram, db, chat_id: str, text: str, msg_id: int | None = None) -> bool:
    """PENDING rejimdagi egadan kelgan matn. True = ishlov berildi."""
    mode = PENDING.get(str(chat_id))
    if not mode:
        return False
    if text == "/bekor":
        PENDING.pop(str(chat_id), None)
        await tg.send_message(chat_id, "❌ Bekor qilindi.")
        return True
    if mode.startswith("aikey:"):
        name = mode.split(":", 1)[1]
        PENDING.pop(str(chat_id), None)
        key = text.strip()
        if msg_id:  # sirni chatdan darhol o'chiramiz
            await tg.delete_message(chat_id, msg_id)
        if name in config.PROVIDER_ENV and ai.valid_key(key):
            await dbm.set_setting(db, f"aikey:{name}", key)
            await dbm.set_setting(db, f"provider:{name}", "on")  # qo'shilganda avtomatik yoqiladi
            await db.commit()
            await ai.refresh_from_db(db)
            await tg.send_message(chat_id, f"✅ <b>{name}</b> kaliti saqlandi va yoqildi: "
                                           f"<code>{ai.masked(name)}</code>")
        else:
            await tg.send_message(chat_id, "❌ Kalit noto'g'ri formatda. API kalit bo'sh joy yoki emoji'siz, "
                                           "faqat harf/raqam/-/_ belgilaridan iborat bo'lishi kerak "
                                           "(kamida 16 ta belgi). Qayta /admin → AI provayderlar.")
        return True
    if mode.startswith("aimodel:"):
        name = mode.split(":", 1)[1]
        PENDING.pop(str(chat_id), None)
        val = "" if text.strip() in ("-", "") else text.strip()
        if name in config.PROVIDER_ENV:
            await dbm.set_setting(db, f"aimodel:{name}", val)
            await db.commit()
            await ai.refresh_from_db(db)
            await tg.send_message(chat_id, f"✅ <b>{name}</b> model: <code>{ai.model_label(name)}</code>")
        return True
    if mode.startswith("price:"):
        key = mode.split(":", 1)[1]
        PENDING.pop(str(chat_id), None)
        raw = text.strip()
        if not raw.lstrip("-").isdigit() or int(raw) < 0:
            await tg.send_message(chat_id, "❌ Narx — manfiy bo'lmagan butun son, so'mda (0 = tekin). Masalan: 0, 3000, 10000.")
            return True
        if key in pricing.SERVICE_KEYS:
            val = await pricing.set_price(db, key, int(raw))
            await tg.send_message(chat_id, f"✅ <b>{pricing.label_of(key)}</b> narxi: "
                                           f"<b>{val if val > 0 else 'tekin'}</b>"
                                           f"{'' if val <= 0 else ' so' + chr(39) + 'm'}.")
            t, kb = await _prices_view(db)
            await tg.send_message(chat_id, t, reply_markup=kb)
        return True
    if mode.startswith("bc_"):
        field = mode.split("_", 1)[1]  # text | btn | url
        PENDING.pop(str(chat_id), None)
        d = BC_DRAFT.setdefault(str(chat_id), {"text": "", "btn_text": "", "url": ""})
        val = text.strip()
        if field == "text":
            d["text"] = val[:3500]
        elif field == "btn":
            d["btn_text"] = val[:40]
        elif field == "url":
            if not re.match(r"^https?://|^tg://|^https://t\.me/", val):
                await tg.send_message(chat_id, "❌ Havola http(s):// yoki https://t.me/ bilan boshlanishi kerak.")
                return True
            d["url"] = val[:300]
        t, kb = _bc_composer_view(chat_id)
        await tg.send_message(chat_id, t, reply_markup=kb)
        return True
    if mode == "search":
        PENDING.pop(str(chat_id), None)
        u = await dbm.user_by_query(db, text)
        if not u:
            await tg.send_message(chat_id, "❌ Topilmadi.")
            return True
        await tg.send_message(chat_id, await user_card(db, u), reply_markup=_topup_kb(u.chat_id))
        return True
    if mode.startswith("topup:"):
        cid = mode.split(":", 1)[1]
        PENDING.pop(str(chat_id), None)
        raw = text.strip().replace(" ", "").replace("\u202f", "").replace("_", "")
        if not raw.lstrip("+-").isdigit() or int(raw) == 0 or abs(int(raw)) > 10_000_000:
            await tg.send_message(chat_id, "❌ Summa — butun son, so'mda (masalan 10000; ayirish uchun -3000).")
            return True
        amount = int(raw)
        ok, bal = await pricing.topup(db, cid, amount)
        if not ok:
            await tg.send_message(chat_id, f"❌ Bajarilmadi: foydalanuvchi topilmadi yoki balans manfiyga tushadi "
                                           f"(hozir {pricing.fmt(bal)}).")
            return True
        log.info("admin %s balans o'zgartirdi: %s %+d → %d", chat_id, cid, amount, bal)
        await tg.send_message(chat_id, f"✅ <code>{cid}</code> balansi {'+' if amount > 0 else '−'}"
                                       f"{pricing.fmt(abs(amount))} → <b>{pricing.fmt(bal)}</b>")
        if amount > 0:
            try:
                await tg.send_message(cid, f"💳 Balansingiz <b>+{pricing.fmt(amount)}</b> to'ldirildi.\n"
                                           f"🪙 Joriy balans: <b>{pricing.fmt(bal)}</b>")
            except Exception:  # noqa: BLE001 — foydalanuvchi botni to'xtatgan bo'lishi mumkin
                pass
        return True
    if mode == "channel":
        PENDING.pop(str(chat_id), None)
        if "|" not in text:
            await tg.send_message(chat_id, "❌ Format: <code>@kanal | https://t.me/kanal</code>")
            return True
        cid, url = (p.strip() for p in text.split("|", 1))
        _enabled, channels = await quiz.sub_config(db)
        channels.append({"id": cid, "url": url})
        await quiz.save_channels(db, channels)
        await db.commit()
        await tg.send_message(chat_id, f"✅ Kanal qo'shildi: {cid}")
        return True
    if mode == "addadmin":
        PENDING.pop(str(chat_id), None)
        new_id = text.strip().lstrip("@")
        if not new_id.isdigit():
            await tg.send_message(chat_id, "❌ Telegram ID — faqat raqam (masalan 123456789). "
                                           "Foydalanuvchi @userinfobot dan oladi.")
            return True
        await dbm.add_admin(db, new_id)
        await db.commit()
        await tg.send_message(chat_id, f"✅ Admin qo'shildi: <code>{new_id}</code>. Endi u /admin dan foydalana oladi.")
        return True
    return False


# ----------------------------------------------------------------- callback
async def handle_callback(tg: Telegram, db, chat_id: str, message_id: int, data: str) -> bool:
    if not data.startswith("adm:") or not await is_admin(db, chat_id):
        return False
    p = data.split(":")
    action = p[1] if len(p) > 1 else ""
    if action == "home":
        await panel(tg, chat_id, db)
    elif action == "prov" and len(p) == 2:
        t, kb = await _providers_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "prov" and len(p) == 4:
        sub, name = p[2], p[3]
        if name not in config.PROVIDER_ENV:
            return True
        if sub == "key":
            PENDING[str(chat_id)] = f"aikey:{name}"
            await tg.edit_message(chat_id, message_id, f"🔑 <b>{name}</b> uchun API kalitni yuboring.\n"
                                  "Xabaringiz avtomatik o'chiriladi (xavfsizlik uchun). Bekor: /bekor",
                                  reply_markup=_back("adm:prov"))
            return True
        if sub == "mdl":
            PENDING[str(chat_id)] = f"aimodel:{name}"
            await tg.edit_message(chat_id, message_id, f"⚙️ <b>{name}</b> model nomini yuboring "
                                  f"(hozir: <code>{ai.model_label(name)}</code>). Standartga qaytarish: «-». "
                                  "Bekor: /bekor", reply_markup=_back("adm:prov"))
            return True
        if sub in ("on", "off") and ai.key_present(name):
            await dbm.set_setting(db, f"provider:{name}", sub)
            await _refresh_ai(db)
        elif sub == "del":
            await dbm.set_setting(db, f"aikey:{name}", "")
            await dbm.set_setting(db, f"provider:{name}", "off")
            await _refresh_ai(db)
        t, kb = await _providers_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "price" and len(p) == 2:
        t, kb = await _prices_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "price" and len(p) >= 4 and p[2] == "set":
        key = ":".join(p[3:])
        if key not in pricing.SERVICE_KEYS:
            return True
        PENDING[str(chat_id)] = f"price:{key}"
        cur = await pricing.get_price(db, key)
        await tg.edit_message(chat_id, message_id,
                              f"💵 <b>{pricing.label_of(key)}</b> narxini yuboring (so'mda, masalan 3000).\n"
                              f"Hozir: <b>{cur if cur > 0 else 'tekin'}</b>. Tekin qilish uchun <b>0</b> yuboring. "
                              "Bekor: /bekor", reply_markup=_back("adm:price"))
    elif action == "topup" and len(p) == 3 and p[2].lstrip("-").isdigit():
        PENDING[str(chat_id)] = f"topup:{p[2]}"
        await tg.send_message(chat_id, f"💳 <code>{p[2]}</code> uchun summani yuboring (so'mda).\n"
                                       "Masalan: <b>10000</b> — qo'shish, <b>-3000</b> — ayirish. Bekor: /bekor")
    elif action == "users":
        await tg.edit_message(chat_id, message_id, await _users_view(db), reply_markup=_back())
    elif action == "search":
        PENDING[str(chat_id)] = "search"
        await tg.edit_message(chat_id, message_id, "🔍 ID, @username yoki ismni yuboring:", reply_markup=_back())
    elif action == "tests":
        t, kb = _tests_view()
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "tdel" and len(p) >= 3:
        fname = data.split(":", 2)[2]
        path = os.path.join(quiz.TESTS_DIR, fname)
        if os.path.exists(path) and os.path.dirname(os.path.abspath(path)) == os.path.abspath(quiz.TESTS_DIR):
            os.remove(path)
        t, kb = _tests_view()
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "sub" and len(p) == 2:
        t, kb = await _sub_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "sub" and p[2] == "toggle":
        enabled, _ch = await quiz.sub_config(db)
        await dbm.set_setting(db, "sub:enabled", "off" if enabled else "on")
        await db.commit()
        t, kb = await _sub_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "sub" and p[2] == "add":
        PENDING[str(chat_id)] = "channel"
        await tg.edit_message(chat_id, message_id, "Kanalni yuboring:\n<code>@kanal | https://t.me/kanal</code>",
                              reply_markup=_back("adm:sub"))
    elif action == "sub" and p[2] == "del" and len(p) == 4:
        _enabled, channels = await quiz.sub_config(db)
        idx = int(p[3])
        if 0 <= idx < len(channels):
            channels.pop(idx)
            await quiz.save_channels(db, channels)
            await db.commit()
        t, kb = await _sub_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "admins" and len(p) == 2:
        t, kb = await _admins_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "admins" and len(p) >= 3 and p[2] == "add":
        PENDING[str(chat_id)] = "addadmin"
        await tg.edit_message(chat_id, message_id, "👤 Yangi adminning Telegram ID'sini yuboring "
                              "(@userinfobot dan). Bekor: /bekor", reply_markup=_back("adm:admins"))
    elif action == "admins" and len(p) == 4 and p[2] == "del":
        await dbm.remove_admin(db, p[3])
        await db.commit()
        t, kb = await _admins_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and len(p) == 2:
        t, kb = _bc_templates_view()
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "tpl" and len(p) == 4:
        i = int(p[3])
        if 0 <= i < len(BC_TEMPLATES):
            tpl = BC_TEMPLATES[i]
            BC_DRAFT[str(chat_id)] = {"text": tpl["text"], "btn_text": tpl["btn_text"], "url": tpl["url"]}
        t, kb = _bc_composer_view(chat_id)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "edit" and len(p) == 4:
        field = p[3]  # text | btn | url
        PENDING[str(chat_id)] = f"bc_{field}"
        prompt = {"text": "✏️ Reklama <b>matnini</b> yuboring (HTML mumkin).",
                  "btn": "🔗 <b>Tugma matnini</b> yuboring (masalan: «📢 Kanalga o'tish»).",
                  "url": "🌐 <b>Havolani</b> yuboring (masalan: https://t.me/kanal)."}.get(field, "Yuboring:")
        await tg.edit_message(chat_id, message_id, f"{prompt}\nBekor: /bekor", reply_markup=_back("adm:bc:back"))
    elif action == "bc" and p[2] == "back":
        t, kb = _bc_composer_view(chat_id)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "nobtn":
        d = BC_DRAFT.setdefault(str(chat_id), {"text": "", "btn_text": "", "url": ""})
        d["btn_text"] = d["url"] = ""
        t, kb = _bc_composer_view(chat_id)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "send":
        d = BC_DRAFT.get(str(chat_id)) or {}
        if not (d.get("text") or "").strip():
            await tg.edit_message(chat_id, message_id, "❌ Matn bo'sh. Avval «✏️ Matn» ni to'ldiring.",
                                  reply_markup=_back("adm:bc:back"))
            return True
        rm = None
        if d.get("btn_text") and d.get("url"):
            rm = {"inline_keyboard": [[{"text": d["btn_text"], "url": d["url"]}]]}
        await tg.edit_message(chat_id, message_id, "📣 Yuborilyapti…")
        r = await run_broadcast(tg, chat_id, d["text"], reply_markup=rm)
        BC_DRAFT.pop(str(chat_id), None)
        await tg.send_message(chat_id, f"✅ Tayyor. Jami {r['total']}, yuborildi {r['sent']}, yetmadi {r['failed']}.",
                              reply_markup=_back())
    else:
        return False
    return True
