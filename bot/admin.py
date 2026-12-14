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

from datetime import timedelta

from sqlalchemy import func, select

from bot import ai, config, db as dbm, events, pricing, quiz, settings, works
from bot.tg import Telegram

log = logging.getLogger("buyurtma.admin")

# Egasining kutilayotgan kiritishi: chat_id -> rejim ("broadcast" | "search" | "channel" | "addadmin").
PENDING: dict[str, str] = {}

# Reklama qoralamasi (admin bo'yicha): {text, btn_text, url}.
BC_DRAFT: dict[str, dict] = {}
# Bitta foydalanuvchiga xabar: admin chat_id -> {"to": chat_id, "from": admin, "mid": message_id}
DM: dict[str, dict] = {}
# Yetkazilgan xabarni tahrirlash: admin chat_id -> {"to", "mid", "kind": "t" (matn) | "c" (izoh)}
DM_EDIT: dict[str, dict] = {}
_CAPTIONED = ("photo", "video", "document", "audio", "animation", "voice")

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
    ("📊 Statistika", "stats"),
    ("📨 Reklama yuborish", "bc"),
    ("👥 Foydalanuvchilar", "users"),
    ("🔎 Foydalanuvchi qidirish", "search"),
    ("✉️ Foydalanuvchiga xabar", "dm"),
    ("🗂 So'nggi ishlar", "works"),
    ("💵 Narxlar", "prices"),
    ("🎁 Referal tizimi", "ref"),
    ("🧩 Xizmatlar", "svc"),
    ("📏 Son chegaralari", "limits"),
    ("🔔 Xabarnomalar", "ev"),
    ("🫂 Guruhlar", "groups"),
    ("💳 To'lovlar", "pay"),
    ("🗂️ Testlarni boshqarish", "tests"),
    ("🧠 Quiz sozlamalari", "quiz"),
    ("📣 Majburiy obuna", "sub"),
    ("🤖 AI provayderlar", "prov"),
    ("🛡️ Adminlar", "admins"),
    ("⚙️ Boshqa sozlamalar", "misc"),
]
BACK_LABEL = "🔙 Bosh menyu"
NAV_LABELS: dict[str, str] = {label: key for label, key in NAV}
# avvalgi versiyalardagi admin tugmalari (panel klaviaturasi yangilanmagan adminlar uchun)
for _old, _key in (("👤 Adminlar", "admins"), ("📂 Testlarni boshqarish", "tests"), ("📢 Majburiy obuna", "sub"),
                   ("📣 Reklama yuborish", "bc"), ("🔍 Foydalanuvchi qidirish", "search")):
    NAV_LABELS.setdefault(_old, _key)
LEGACY_BACK_LABELS = ("⬅️ Bosh menyu",)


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
        g = await dbm.chat_counts(db)
        summary = (f"\n👥 {c['total']} · faol {c['active']} · bloklangan {c['blocked']} · to'xtatgan {c['stopped']}"
                   f"\n🫂 guruhlar: {g['active']} faol · 📂 testlar: {len(quiz.list_test_files())} · "
                   f"📢 obuna: {'🟢' if enabled else '🔴'} ({len(channels)} kanal)")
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
    elif section == "works":
        t, kb = await works.view(db, 0, "a")
        await tg.send_message(chat_id, t, reply_markup=kb)
        return
    elif section == "dm":
        DM.pop(str(chat_id), None)
        PENDING[str(chat_id)] = "dm_to"
        await tg.send_message(chat_id, "✉️ <b>Foydalanuvchiga xabar</b>\nKimga? ID, @username yoki ismni yuboring. "
                                       "Bekor: /bekor")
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
    elif section == "stats":
        t, kb = await _stats_view(db)
    elif section == "ref":
        t, kb = await _ref_view(db)
    elif section == "groups":
        t, kb = await _groups_view(db)
    elif section == "pay":
        from . import payments  # kech import: payments admin'ni import qiladi
        t, kb = await payments.section_view(db)
    elif section in ("svc", "limits", "ev", "quiz", "misc"):
        t, kb = await _cfg_view(db, section)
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


def _topup_kb(cid: str, blocked: bool = False) -> dict:
    rows = [[{"text": "💳 Balansni o'zgartirish", "callback_data": f"adm:topup:{cid}"}]]
    if not config.is_owner(cid):
        rows.append([{"text": "✅ Blokdan chiqarish" if blocked else "🚫 Bloklash",
                      "callback_data": f"adm:{'unblk' if blocked else 'blk'}:{cid}"}])
    rows.append([{"text": "📜 Balans tarixi", "callback_data": f"adm:led:{cid}"}])
    rows.append([{"text": "✉️ Xabar yozish", "callback_data": f"adm:dm:to:{cid}"},
                 {"text": "🗂 Ishlari", "callback_data": f"adm:wk:0:u{cid}"}])
    return {"inline_keyboard": rows}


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
        uname = events.esc(f"@{u.username}") if u.username else "—"
        lines.append(f"• {events.esc(u.name or 'Ism yo‘q')} ({uname}) · <code>{u.chat_id}</code> · "
                     f"test {u.tests_passed} · to‘g‘ri {u.correct_answers}")
    return "\n".join(lines)


async def user_card(db, u: dbm.User) -> str:
    uname = events.esc(f"@{u.username}") if u.username else "—"
    return (f"👤 <b>Foydalanuvchi</b>\n🆔 <code>{u.chat_id}</code>\n👤 {events.esc(u.name or '—')}\n🔗 {uname}\n"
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


# ----------------------------------------------------------------- sozlamalar (umumiy ro'yxatdan)
_CFG_TITLE = {"svc": "🧩 <b>Xizmatlar</b>\nO'chirilgan xizmat menyuda qoladi, lekin bosilganda «vaqtincha o'chirilgan» deydi.",
              "limits": "📏 <b>Son chegaralari</b>\nFoydalanuvchi so'raydigan son (slayd, savol, so'z, bet) shu oraliqda bo'ladi.",
              "ev": "🔔 <b>Admin xabarnomalari</b>\nQaysi hodisalar haqida xabar kelsin. Log-chat berilsa, hammasi o'sha yerga.",
              "quiz": "🧠 <b>Quiz sozlamalari</b>\n«Test yaratish» narxi — «💵 Narxlar» bo'limida.",
              "misc": "⚙️ <b>Boshqa sozlamalar</b>",
              "pay": "💳 <b>To'lov sozlamalari</b>\nChek orqali to'ldirish: summa oralig'i, kunlik ariza soni va "
                     "yangi foydalanuvchiga beriladigan boshlang'ich balans.",
              "ref": "🎁 <b>Referal tizimi</b>"}
_IDX = {spec.key: i for i, spec in enumerate(settings.SPECS)}


def _cfg_rows(cur: dict, group: str) -> tuple[list[str], list]:
    lines, rows, pair = [], [], []
    for spec in settings.SPECS:
        if spec.group != group:
            continue
        val = cur.get(spec.key, spec.default)
        lines.append(f"• {spec.label}: <b>{settings.show(spec, val)}</b>")
        i = _IDX[spec.key]
        if spec.kind == "bool":
            btn = {"text": ("🟢 " if val else "🔴 ") + spec.label[:28], "callback_data": f"adm:cfg:t:{i}"}
        else:
            btn = {"text": f"✏️ {spec.label[:30]}", "callback_data": f"adm:cfg:e:{i}"}
        pair.append(btn)
        if len(pair) == (2 if group in ("limits", "svc", "ev") else 1):
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    return lines, rows


async def _cfg_view(db, group: str) -> tuple[str, dict]:
    cur = await settings.get_all(db)
    lines, rows = _cfg_rows(cur, group)
    return _CFG_TITLE.get(group, "⚙️") + "\n\n" + "\n".join(lines), _with_back(rows)


async def _ref_view(db) -> tuple[str, dict]:
    cur = await settings.get_all(db)
    lines, rows = _cfg_rows(cur, "ref")
    invited = int(await db.scalar(select(func.count()).select_from(dbm.User).where(dbm.User.referred_by != "")) or 0)
    paid = int(await db.scalar(select(func.coalesce(func.sum(dbm.Ledger.amount), 0))
                               .where(dbm.Ledger.kind == "referral")) or 0)
    top = (await db.execute(select(dbm.User.referred_by, func.count().label("n")).where(dbm.User.referred_by != "")
                            .group_by(dbm.User.referred_by).order_by(func.count().desc()).limit(10))).all()
    tops = []
    for i, (cid, n) in enumerate(top, 1):
        u = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == cid))).first()
        nm = events.esc((u.name if u else "") or "—")
        tops.append(f"{i}. {nm} · <code>{cid}</code> — <b>{n}</b>")
    text = (_CFG_TITLE["ref"] + "\n\n" + "\n".join(lines) +
            f"\n\n👥 Taklif orqali kelganlar: <b>{invited}</b>\n🪙 Jami bonus: <b>{pricing.fmt(paid)}</b>"
            "\n\n🏆 <b>Eng faol taklif qiluvchilar</b>\n" + ("\n".join(tops) or "—"))
    return text, _with_back(rows)


async def _groups_view(db) -> tuple[str, dict]:
    g = await dbm.chat_counts(db)
    rows_db = (await db.scalars(select(dbm.Chat).where(dbm.Chat.is_active.is_(True))
                                .order_by(dbm.Chat.updated_at.desc()).limit(30))).all()
    lines = ["🫂 <b>Guruhlar</b>", f"Faol: <b>{g['active']}</b> · jami ko'rilgan: {g['total']}",
             "<i>Bot qo'shilgan guruh shu ro'yxatga qo'shilganda yoki u yerda keyingi xabar yozilganda tushadi.</i>",
             ""]
    for c in rows_db:
        uname = f" @{c.username}" if c.username else ""
        lines.append(f"• {events.esc(c.title or '—')}{events.esc(uname)} · <code>{c.chat_id}</code> · quiz {c.quizzes}")
    rows = [[{"text": "📨 Guruhlarga reklama", "callback_data": "adm:bc:target:groups"}]]
    out: list[str] = []
    for ln in lines:                      # qatorlar butunligicha: `[:n]` teg/`&amp;` ni yarmidan kesardi
        if sum(len(x) + 1 for x in out) + len(ln) > 3900:
            break
        out.append(ln)
    return "\n".join(out), _with_back(rows)


def _since(days: int):
    return datetime.now(timezone.utc) - timedelta(days=days)


async def _sum(db, kind: str, days: int | None = None) -> int:
    q = select(func.coalesce(func.sum(dbm.Ledger.amount), 0)).where(dbm.Ledger.kind == kind)
    if days is not None:
        q = q.where(dbm.Ledger.created_at >= _since(days))
    return int(await db.scalar(q) or 0)


async def _stats_view(db) -> tuple[str, dict]:
    c = await dbm.counts(db)
    g = await dbm.chat_counts(db)
    new1 = int(await db.scalar(select(func.count()).select_from(dbm.User).where(dbm.User.created_at >= _since(1))) or 0)
    new7 = int(await db.scalar(select(func.count()).select_from(dbm.User).where(dbm.User.created_at >= _since(7))) or 0)
    gen1 = int(await db.scalar(select(func.count()).select_from(dbm.Generation)
                               .where(dbm.Generation.created_at >= _since(1))) or 0)
    gen_all = int(await db.scalar(select(func.count()).select_from(dbm.Generation)) or 0)
    kinds = (await db.execute(select(dbm.Generation.kind, func.count()).group_by(dbm.Generation.kind)
                              .order_by(func.count().desc()).limit(8))).all()
    rev = {d: -(await _sum(db, "charge", d)) - (await _sum(db, "refund", d)) for d in (1, 7, None)}
    top = await _sum(db, "topup")
    bal = int(await db.scalar(select(func.coalesce(func.sum(dbm.User.balance), 0))) or 0)
    lines = ["📊 <b>Statistika</b>", "",
             f"👥 Foydalanuvchilar: <b>{c['total']}</b> (faol {c['active']}, bloklangan {c['blocked']}, "
             f"to'xtatgan {c['stopped']})",
             f"🆕 Yangi: bugun <b>{new1}</b> · 7 kun <b>{new7}</b>",
             f"🫂 Faol guruhlar: <b>{g['active']}</b>",
             f"📄 Yaratilgan ishlar: bugun <b>{gen1}</b> · jami <b>{gen_all}</b>"]
    lines += [f"   • {events.esc(k)}: {n}" for k, n in kinds]
    lines += ["", f"💵 Tushum (yechilgan − qaytarilgan): bugun <b>{pricing.fmt(rev[1])}</b> · "
              f"7 kun <b>{pricing.fmt(rev[7])}</b> · jami <b>{pricing.fmt(rev[None])}</b>",
              f"💳 Admin to'ldirgan: <b>{pricing.fmt(top)}</b>",
              f"🪙 Foydalanuvchilar balansi jami: <b>{pricing.fmt(bal)}</b>"]
    return "\n".join(lines), _with_back([[{"text": "🔄 Yangilash", "callback_data": "adm:stats"}]])


async def _ledger_view(db, cid: str) -> str:
    rows = (await db.scalars(select(dbm.Ledger).where(dbm.Ledger.chat_id == str(cid))
                             .order_by(dbm.Ledger.id.desc()).limit(15))).all()
    names = {"charge": "yechildi", "refund": "qaytarildi", "topup": "to'ldirildi", "referral": "referal",
             "starter": "boshlang'ich balans"}
    out = [f"📜 <b>Balans tarixi</b> · <code>{events.esc(cid)}</code>"]
    for r in rows:
        when = r.created_at.strftime("%m-%d %H:%M") if r.created_at else ""
        out.append(f"<code>{when}</code> {'+' if r.amount > 0 else '−'}{pricing.fmt(abs(r.amount))} · "
                   f"{names.get(r.kind, r.kind)} {events.esc(pricing.label_of(r.service)) if r.service else ''}")
    return "\n".join(out if rows else out + ["—"])


# ----------------------------------------------------------------- reklama
def _bc_templates_view() -> tuple[str, dict]:
    rows = [[{"text": t["name"], "callback_data": f"adm:bc:tpl:{i}"}] for i, t in enumerate(BC_TEMPLATES)]
    return ("📨 <b>Reklama yuborish</b>\n\nShablon tanlang — keyin matn, tugma va havolani tahrirlab "
            "yuborasiz:", _with_back(rows))


_TARGETS = {"users": "👤 Foydalanuvchilar", "groups": "🫂 Guruhlar", "all": "👥 Hammasi"}
_TARGET_SHORT = {"users": "👤 Shaxsiy", "groups": "🫂 Guruhlar", "all": "👥 Ikkalasi"}
_NEXT_TARGET = {"users": "groups", "groups": "all", "all": "users"}
_BC_TASKS: set[asyncio.Task] = set()
BC_RUNNING: dict[str, bool] = {"on": False}


def _draft(chat_id) -> dict:
    return BC_DRAFT.setdefault(str(chat_id), {"text": "", "btn_text": "", "url": "", "target": "users", "copy": None})


def _bc_composer_view(chat_id: str) -> tuple[str, dict]:
    d = _draft(chat_id)
    btn = d.get("btn_text") or "—"
    url = d.get("url") or "—"
    target = d.get("target") or "users"
    if d.get("copy"):
        body = f"📎 <b>Nusxa:</b> siz yuborgan xabar (#{d['copy']['mid']}) — rasm/video/matn o'zgarishsiz ketadi."
    else:
        body = d.get("text") or "<i>(matn yo‘q)</i>"
    preview = (f"👁 <b>Ko'rinishi:</b>\n\n{body}\n"
               f"{('🔘 [ ' + d['btn_text'] + ' ]') if d.get('btn_text') and d.get('url') else ''}\n\n"
               f"🎯 Kimga: <b>{_TARGETS[target]}</b>\n— — —\nMatn, tugma va havolani tahrirlang; "
               f"pastdagi qatordan <b>kimga</b> yuborilishini tanlang:")
    rows = [
        [{"text": "✏️ Matn", "callback_data": "adm:bc:edit:text"},
         {"text": "📎 Istalgan xabar (rasm/video)", "callback_data": "adm:bc:copy"}],
        [{"text": f"🔗 Tugma: {btn[:20]}", "callback_data": "adm:bc:edit:btn"},
         {"text": f"🌐 URL: {url[:18]}", "callback_data": "adm:bc:edit:url"}],
        [{"text": "🚫 Tugmasiz qilish", "callback_data": "adm:bc:nobtn"}],
        # Kimga: uchala tanlov doim ko'rinadi, tanlangani belgilangan (yashirin aylanma tugma emas).
        [{"text": ("✅ " if k == target else "") + _TARGET_SHORT[k], "callback_data": f"adm:bc:to:{k}"}
         for k in _TARGETS],
        [{"text": "✅ Yuborishga tayyorlash", "callback_data": "adm:bc:send"}],
    ]
    return preview, _with_back(rows, "adm:bc")


async def start_broadcast(tg: Telegram, chat_id: str) -> None:
    t, kb = _bc_templates_view()
    await tg.send_message(chat_id, t, reply_markup=kb)


async def capture_copy(tg: Telegram, chat_id: str, msg: dict) -> None:
    """Admin yuborgan istalgan xabar reklama sifatida eslab qolinadi (copyMessage bilan tarqatiladi)."""
    PENDING.pop(str(chat_id), None)
    d = _draft(chat_id)
    d["copy"] = {"from": str(chat_id), "mid": msg.get("message_id")}
    t, kb = _bc_composer_view(chat_id)
    await tg.send_message(chat_id, "✅ Xabar qabul qilindi.\n\n" + t, reply_markup=kb)


async def _recipients(target: str) -> tuple[list[str], list[str]]:
    async with dbm.Session() as db:
        users: list[str] = []
        groups: list[str] = []
        if target in ("users", "all"):
            users = list((await db.scalars(select(dbm.User.chat_id).where(
                dbm.User.is_blocked.is_(False), dbm.User.is_stopped.is_(False)))).all())
        if target in ("groups", "all"):
            groups = list((await db.scalars(select(dbm.Chat.chat_id).where(dbm.Chat.is_active.is_(True)))).all())
    return users, groups


_GONE = ("blocked", "deactivated", "chat not found", "kicked", "not a member", "upgraded to a supergroup",
         "have no rights", "not enough rights", "bot was removed")


async def run_broadcast(tg: Telegram, by_chat_id: str, text: str, reply_markup: dict | None = None,
                        target: str = "users", copy: dict | None = None) -> dict:
    """Reklamani yuboradi (fon vazifadan chaqiriladi). Yetib bormagan va botni bloklagan/chiqargan
    foydalanuvchi va guruhlar belgilab qo'yiladi — keyingi safar ularga urinilmaydi."""
    users, groups = await _recipients(target)
    async with dbm.Session() as db:
        rec = dbm.Broadcast(by_chat_id=str(by_chat_id), text=(text or f"[copy {copy}]")[:4000],
                            total=len(users) + len(groups))
        db.add(rec)
        await db.flush()
        rec_id = rec.id
        await db.commit()
    sent = failed = 0
    gone_users: list[str] = []
    gone_groups: list[str] = []
    stats = {"users": 0, "groups": 0}
    for i, (kind, cid) in enumerate([("users", u) for u in users] + [("groups", g) for g in groups]):
        if copy:
            params = {"chat_id": cid, "from_chat_id": copy["from"], "message_id": copy["mid"]}
            if reply_markup:
                params["reply_markup"] = reply_markup
            res = await tg.call("copyMessage", **params)
        else:
            res = await tg.send_message(cid, text, reply_markup=reply_markup)
        if res.get("ok"):
            sent += 1
            stats[kind] += 1
        else:
            failed += 1
            d = str(res.get("description", "")).lower()
            if res.get("error_code") == 403 or any(x in d for x in _GONE):
                (gone_users if kind == "users" else gone_groups).append(cid)
        if i % 20 == 19:
            await asyncio.sleep(1.0)
    async with dbm.Session() as db:
        for cid in gone_users:
            uu = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == cid))).first()
            if uu is not None:
                uu.is_stopped = True
        for cid in gone_groups:
            await dbm.deactivate_chat(db, cid)
        rec = await db.get(dbm.Broadcast, rec_id)
        if rec is not None:
            rec.sent, rec.failed, rec.finished_at = sent, failed, datetime.now(timezone.utc)
        await db.commit()
    return {"total": len(users) + len(groups), "sent": sent, "failed": failed,
            "users": stats["users"], "groups": stats["groups"]}


async def _broadcast_job(tg: Telegram, chat_id: str, d: dict) -> None:
    try:
        rm = {"inline_keyboard": [[{"text": d["btn_text"], "url": d["url"]}]]} if d.get("btn_text") and d.get("url") \
            else None
        r = await run_broadcast(tg, chat_id, d.get("text", ""), reply_markup=rm, target=d.get("target", "users"),
                                copy=d.get("copy"))
        await tg.send_message(chat_id, f"✅ <b>Reklama yakunlandi</b>\nJami {r['total']} · yetkazildi {r['sent']} "
                                       f"(👤 {r['users']}, 🫂 {r['groups']}) · yetmadi {r['failed']}.")
    except Exception as e:  # noqa: BLE001
        log.exception("reklama xato")
        await tg.send_message(chat_id, f"⚠️ Reklama to'xtadi: {type(e).__name__}")
    finally:
        BC_RUNNING["on"] = False


def launch_broadcast(tg: Telegram, chat_id: str, d: dict) -> bool:
    """Fon vazifa: admin chati qotmaydi (10k foydalanuvchiga ~10 daqiqa). Bir vaqtda faqat bittasi."""
    if BC_RUNNING["on"]:
        return False
    BC_RUNNING["on"] = True
    t = asyncio.get_running_loop().create_task(_broadcast_job(tg, chat_id, dict(d)))
    _BC_TASKS.add(t)
    t.add_done_callback(_BC_TASKS.discard)
    return True


# ----------------------------------------------------------------- egasining matnli javobi
async def _find(db, text: str):
    """(aniq bitta foydalanuvchi | None, bir nechta yaqin moslar)."""
    u = await dbm.user_by_query(db, text)
    if u is not None:
        return u, []
    many = await dbm.search_users(db, text)
    return (many[0], []) if len(many) == 1 else (None, many)


def _pick_text(query: str, users: list) -> str:
    return (f"🔎 «{events.esc(query.strip()[:40])}» bo'yicha eng yaqin {len(users)} ta. Keraklisini tanlang "
            "(ro'yxatda yo'q bo'lsa — aniqroq yozing):")


def _pick_kb(users: list, prefix: str) -> dict:
    rows = []
    for u in users:
        label = (u.name or "—") + (f" @{u.username}" if u.username else "")
        rows.append([{"text": f"{label[:44]} · {u.chat_id}", "callback_data": f"{prefix}:{u.chat_id}"}])
    return {"inline_keyboard": rows}


async def _dm_ask(tg: Telegram, db, chat_id: str, to: str) -> None:
    DM[str(chat_id)] = {"to": str(to)}
    PENDING[str(chat_id)] = "dm_msg"
    await tg.send_message(chat_id, f"✉️ Kimga: {await events.who_by_id(to)}\n\nEndi xabarni yuboring — matn, rasm, "
                                   "video, fayl yoki ovozli xabar (aynan shu ko'rinishda yetkaziladi). Bekor: /bekor")


async def capture_dm(tg: Telegram, chat_id: str, msg: dict) -> None:
    """Admin yuborgan xabar — tasdiqdan keyin foydalanuvchiga copyMessage bilan yetkaziladi."""
    PENDING.pop(str(chat_id), None)
    d = DM.get(str(chat_id))
    if not d:
        return
    kind = "t" if msg.get("text") else ("c" if any(msg.get(k) for k in _CAPTIONED) else "n")
    d.update({"from": str(chat_id), "mid": msg.get("message_id"), "kind": kind})
    await tg.send_message(chat_id, f"👆 Shu xabar {await events.who_by_id(d['to'])} ga yuborilsinmi?",
                          reply_markup={"inline_keyboard": [
                              [{"text": "✅ Yuborish", "callback_data": "adm:dm:send"},
                               {"text": "✖️ Bekor", "callback_data": "adm:dm:cancel"}],
                              [{"text": "✏️ Boshqa xabar yozish", "callback_data": "adm:dm:redo"}]]})


async def _dm_send(tg: Telegram, db, chat_id: str) -> None:
    d = DM.pop(str(chat_id), None)          # pop: ikki marta bosilsa ikkinchi xabar ketmaydi
    if not d or not d.get("mid"):
        await tg.send_message(chat_id, "ℹ️ Yuboriladigan xabar yo'q (allaqachon yuborilgan yoki bekor qilingan).")
        return
    res = await tg.call("copyMessage", chat_id=d["to"], from_chat_id=d["from"], message_id=d["mid"])
    who = await events.who_by_id(d["to"])
    if res.get("ok"):
        log.info("admin %s -> %s xabar yubordi", chat_id, d["to"])
        mid = (res.get("result") or {}).get("message_id")
        rows = []
        if mid:
            if d.get("kind") in ("t", "c"):
                rows.append({"text": "✏️ Tahrirlash", "callback_data": f"adm:dm:ed:{d['to']}:{mid}:{d['kind']}"})
            rows.append({"text": "🗑 O'chirish", "callback_data": f"adm:dm:del:{d['to']}:{mid}"})
        note = "\n<i>Xato bo'lsa — 48 soat ichida tahrirlash yoki o'chirish mumkin.</i>" if rows else ""
        await tg.send_message(chat_id, f"✅ Yetkazildi: {who}{note}",
                              reply_markup={"inline_keyboard": [rows]} if rows else None)
        return
    desc = str(res.get("description", ""))
    if any(g in desc.lower() for g in _GONE):
        uu = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == d["to"]))).first()
        if uu is not None:
            uu.is_stopped = True
            await db.commit()
        await tg.send_message(chat_id, f"❌ Yetkazilmadi: {who} botni bloklagan yoki o'chirgan.")
    else:
        await tg.send_message(chat_id, f"❌ Yetkazilmadi: {events.esc(desc[:200]) or 'noma`lum xato'}")


_EDIT_HINT = "Eslatma: Telegram faqat oxirgi 48 soat ichida yuborilgan xabarlarni tahrirlash/o'chirishga ruxsat beradi."


async def capture_dm_edit(tg: Telegram, chat_id: str, msg: dict) -> None:
    """Yetkazilgan xabarning yangi matni/izohi (formatlash entities orqali saqlanadi)."""
    text = msg.get("text") or ""
    if not text.strip():
        await tg.send_message(chat_id, "❌ Faqat matn yuboring (yangi matn yoki izoh). Bekor: /bekor")
        return
    PENDING.pop(str(chat_id), None)
    e = DM_EDIT.pop(str(chat_id), None)
    if not e:
        return
    if e["kind"] == "c":
        if len(text) > 1024:
            await tg.send_message(chat_id, f"❌ Izoh 1024 belgidan oshmasin (hozir {len(text)}).")
            return
        p = {"caption": text}
        if msg.get("entities"):
            p["caption_entities"] = msg["entities"]
        res = await tg.call("editMessageCaption", chat_id=e["to"], message_id=e["mid"], **p)
    else:
        p = {"text": text, "disable_web_page_preview": True}
        if msg.get("entities"):
            p["entities"] = msg["entities"]
        res = await tg.call("editMessageText", chat_id=e["to"], message_id=e["mid"], **p)
    desc = str(res.get("description", ""))
    if res.get("ok") or "not modified" in desc:
        log.info("admin %s -> %s xabarni tahrirladi (%s)", chat_id, e["to"], e["mid"])
        await tg.send_message(chat_id, f"✏️ Tahrirlandi: {await events.who_by_id(e['to'])}")
    else:
        await tg.send_message(chat_id, f"❌ Tahrirlanmadi: {events.esc(desc[:200]) or 'noma`lum xato'}\n{_EDIT_HINT}")


async def _dm_delete(tg: Telegram, chat_id: str, to: str, mid: int) -> None:
    res = await tg.delete_message(to, mid)
    if res.get("ok"):
        log.info("admin %s -> %s xabarni o'chirdi (%s)", chat_id, to, mid)
        await tg.send_message(chat_id, f"🗑 O'chirildi: {await events.who_by_id(to)}")
    else:
        await tg.send_message(chat_id, f"❌ O'chirilmadi: {events.esc(str(res.get('description', ''))[:200])}\n"
                                       f"{_EDIT_HINT}")


async def handle_owner_text(tg: Telegram, db, chat_id: str, text: str, msg_id: int | None = None) -> bool:
    """PENDING rejimdagi egadan kelgan matn. True = ishlov berildi."""
    mode = PENDING.get(str(chat_id))
    if not mode:
        return False
    if text == "/bekor":
        PENDING.pop(str(chat_id), None)
        DM.pop(str(chat_id), None)
        DM_EDIT.pop(str(chat_id), None)
        await tg.send_message(chat_id, "❌ Bekor qilindi.")
        return True
    if mode.startswith("pay_"):
        from . import payments
        return await payments.on_admin_text(tg, db, str(chat_id), mode, text)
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
    if mode.startswith("cfg:"):
        PENDING.pop(str(chat_id), None)
        try:
            spec = settings.SPECS[int(mode.split(":", 1)[1])]
        except (ValueError, IndexError):
            return True
        try:
            val = await settings.set_value(db, spec.key, text)
        except ValueError as e:
            await tg.send_message(chat_id, f"❌ {spec.label}: {events.esc(e)}. Qayta urinib ko'ring.")
            return True
        log.info("admin %s sozlama: %s = %r", chat_id, spec.key, val)
        await tg.send_message(chat_id, f"✅ {spec.label}: <b>{settings.show(spec, val)}</b>")
        t, kb = await (_ref_view(db) if spec.group == "ref" else _cfg_view(db, spec.group))
        await tg.send_message(chat_id, t, reply_markup=kb)
        return True
    if mode.startswith("bc_"):
        field = mode.split("_", 1)[1]  # text | btn | url
        PENDING.pop(str(chat_id), None)
        d = _draft(chat_id)
        val = text.strip()
        if field == "text":
            d["text"] = val[:3500]
            d["copy"] = None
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
    if mode == "dm_to":
        u, many = await _find(db, text)
        if u is not None:
            await _dm_ask(tg, db, chat_id, u.chat_id)
        elif many:
            await tg.send_message(chat_id, _pick_text(text, many), reply_markup=_pick_kb(many, "adm:dm:to"))
        else:
            await tg.send_message(chat_id, "❌ Topilmadi. Ism, @username yoki ID ning bir qismini yuboring. "
                                           "Bekor: /bekor")
        return True
    if mode == "search":
        PENDING.pop(str(chat_id), None)
        u, many = await _find(db, text)
        if u is not None:
            await tg.send_message(chat_id, await user_card(db, u), reply_markup=_topup_kb(u.chat_id, u.is_blocked))
        elif many:
            await tg.send_message(chat_id, _pick_text(text, many), reply_markup=_pick_kb(many, "adm:card"))
        else:
            await tg.send_message(chat_id, "❌ Topilmadi.")
        return True
    if mode.startswith("topup:"):
        cid = mode.split(":", 1)[1]
        PENDING.pop(str(chat_id), None)
        raw = text.strip().replace(" ", "").replace("\u202f", "").replace("_", "")
        if not raw.lstrip("+-").isdigit() or int(raw) == 0 or abs(int(raw)) > 10_000_000:
            await tg.send_message(chat_id, "❌ Summa — butun son, so'mda (masalan 10000; ayirish uchun -3000).")
            return True
        amount = int(raw)
        ok, bal = await pricing.topup(db, cid, amount, by=str(chat_id))
        if not ok:
            await tg.send_message(chat_id, f"❌ Bajarilmadi: foydalanuvchi topilmadi yoki balans manfiyga tushadi "
                                           f"(hozir {pricing.fmt(bal)}).")
            return True
        log.info("admin %s balans o'zgartirdi: %s %+d → %d", chat_id, cid, amount, bal)
        events.fire(tg, "topup", f"💳 <b>Balans o'zgartirildi</b>: {'+' if amount > 0 else '−'}{pricing.fmt(abs(amount))}"
                                 f" → {pricing.fmt(bal)}\n👤 {await events.who_by_id(cid)}\n🛠 Admin: <code>{chat_id}</code>")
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
    elif action == "dm":
        sub = p[2] if len(p) > 2 else ""
        if sub == "to" and len(p) > 3:
            await _dm_ask(tg, db, chat_id, p[3])
        elif sub == "send":
            if message_id:   # tasdiq tugmalari olib tashlanadi — qayta bosib bo'lmaydi
                await tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                              reply_markup={"inline_keyboard": []})
            await _dm_send(tg, db, chat_id)
        elif sub == "cancel":
            DM.pop(str(chat_id), None)
            PENDING.pop(str(chat_id), None)
            await tg.send_message(chat_id, "❌ Bekor qilindi.")
        elif sub == "redo" and DM.get(str(chat_id), {}).get("to"):
            await _dm_ask(tg, db, chat_id, DM[str(chat_id)]["to"])
        elif sub == "ed" and len(p) == 6 and p[4].isdigit() and p[5] in ("t", "c"):
            DM_EDIT[str(chat_id)] = {"to": p[3], "mid": int(p[4]), "kind": p[5]}
            PENDING[str(chat_id)] = "dm_edit"
            await tg.send_message(chat_id, f"✏️ {await events.who_by_id(p[3])} dagi xabarning yangi "
                                           f"{'matnini' if p[5] == 't' else 'izohini'} yuboring (formatlash saqlanadi). "
                                           f"Bekor: /bekor\n<i>{_EDIT_HINT}</i>")
        elif sub == "del" and len(p) == 5 and p[4].isdigit():
            await _dm_delete(tg, chat_id, p[3], int(p[4]))
    elif action == "wk" and len(p) == 4 and p[2].isdigit():
        t, kb = await works.view(db, int(p[2]), p[3])
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "wf" and len(p) == 3 and p[2].isdigit():
        await works.send_file(tg, db, chat_id, int(p[2]))
    elif action == "card" and len(p) > 2:
        u = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == p[2]))).first()
        if u is None:
            await tg.send_message(chat_id, "❌ Topilmadi.")
        else:
            await tg.send_message(chat_id, await user_card(db, u), reply_markup=_topup_kb(u.chat_id, u.is_blocked))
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
            d = _draft(chat_id)
            d.update({"text": tpl["text"], "btn_text": tpl["btn_text"], "url": tpl["url"], "copy": None})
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
        d = _draft(chat_id)
        d["btn_text"] = d["url"] = ""
        t, kb = _bc_composer_view(chat_id)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "tg":
        d = _draft(chat_id)
        d["target"] = _NEXT_TARGET.get(d.get("target", "users"), "users")
        t, kb = _bc_composer_view(chat_id)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "to" and len(p) == 4 and p[3] in _TARGETS:
        d = _draft(chat_id)
        if d.get("target") != p[3]:        # o'sha tugma qayta bosilsa Telegram «o'zgarmadi» xatosini bermasin
            d["target"] = p[3]
            t, kb = _bc_composer_view(chat_id)
            await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    elif action == "bc" and p[2] == "target" and len(p) == 4 and p[3] in _TARGETS:
        _draft(chat_id)["target"] = p[3]
        t, kb = _bc_templates_view()
        await tg.send_message(chat_id, f"🎯 Qabul qiluvchi: <b>{_TARGETS[p[3]]}</b>.\n\n" + t, reply_markup=kb)
    elif action == "bc" and p[2] == "copy":
        PENDING[str(chat_id)] = "bc_copy"
        await tg.edit_message(chat_id, message_id, "📎 Reklama sifatida <b>istalgan xabarni</b> yuboring — rasm, "
                              "video, fayl yoki formatlangan matn. U o'zgarishsiz tarqatiladi. Bekor: /bekor",
                              reply_markup=_back("adm:bc:back"))
    elif action == "bc" and p[2] == "send":
        d = _draft(chat_id)
        if not d.get("copy") and not (d.get("text") or "").strip():
            await tg.edit_message(chat_id, message_id, "❌ Matn bo'sh. Avval «✏️ Matn» ni to'ldiring yoki xabar yuboring.",
                                  reply_markup=_back("adm:bc:back"))
            return True
        users, groups = await _recipients(d.get("target", "users"))
        await tg.edit_message(chat_id, message_id,
                              f"📣 <b>Tasdiqlang</b>\n👤 {len(users)} foydalanuvchi · 🫂 {len(groups)} guruh\n"
                              f"Jami: <b>{len(users) + len(groups)}</b> ta chatga yuboriladi.",
                              reply_markup={"inline_keyboard": [
                                  [{"text": "✅ Ha, yuborish", "callback_data": "adm:bc:go"}],
                                  [{"text": "⬅️ Tahrirlash", "callback_data": "adm:bc:back"}]]})
    elif action == "bc" and p[2] == "go":
        d = BC_DRAFT.get(str(chat_id)) or {}
        if not d.get("copy") and not (d.get("text") or "").strip():
            return True
        if not launch_broadcast(tg, chat_id, d):
            await tg.edit_message(chat_id, message_id, "⏳ Boshqa reklama hali yuborilmoqda. Tugashini kuting.",
                                  reply_markup=_back())
            return True
        BC_DRAFT.pop(str(chat_id), None)
        await tg.edit_message(chat_id, message_id, "📣 Yuborish boshlandi (fon rejimida). Tugagach hisobot keladi.",
                              reply_markup=_back())
    elif action == "cfg" and len(p) == 4 and p[3].isdigit() and int(p[3]) < len(settings.SPECS):
        spec = settings.SPECS[int(p[3])]
        if p[2] == "t" and spec.kind == "bool":
            await settings.toggle(db, spec.key)
            t, kb = await (_ref_view(db) if spec.group == "ref" else _cfg_view(db, spec.group))
            await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
        elif p[2] == "e":
            PENDING[str(chat_id)] = f"cfg:{p[3]}"
            cur = await settings.get(db, spec.key)
            rng = f" ({spec.lo}–{spec.hi})" if spec.kind == "int" else ""
            await tg.send_message(chat_id, f"✏️ <b>{spec.label}</b>{rng}\nHozir: <b>{settings.show(spec, cur)}</b>\n"
                                           f"{spec.hint + chr(10) if spec.hint else ''}Yangi qiymatni yuboring. Bekor: /bekor")
    elif action in ("blk", "unblk") and len(p) == 3 and p[2].lstrip("-").isdigit():
        if config.is_owner(p[2]):
            return True
        ok = await dbm.set_blocked(db, p[2], action == "blk")
        u = (await db.scalars(select(dbm.User).where(dbm.User.chat_id == p[2]))).first()
        if ok and u is not None:
            log.info("admin %s %s: %s", chat_id, action, p[2])
            await tg.edit_message(chat_id, message_id, await user_card(db, u), reply_markup=_topup_kb(u.chat_id, u.is_blocked))
    elif action == "led" and len(p) == 3:
        await tg.send_message(chat_id, await _ledger_view(db, p[2]), reply_markup=_back())
    elif action == "stats":
        t, kb = await _stats_view(db)
        await tg.edit_message(chat_id, message_id, t, reply_markup=kb)
    else:
        return False
    return True
