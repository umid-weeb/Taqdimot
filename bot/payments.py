"""Chek orqali balansni to'ldirish: foydalanuvchi kartaga o'tkazadi, chekni yuboradi, admin tasdiqlaydi.

Oqim (foydalanuvchi, faqat shaxsiy chat):
  «💳 Balansni to'ldirish» (pay:start) -> summa (tugma yoki matn, panel min/max) -> karta raqami <code> da
  -> chek (rasm yoki PDF/rasm-hujjat) -> `payments` jadvaliga pending ariza -> barcha adminlar + log-kanalga
  chek nusxasi va tugmalar: ✅ Tasdiqlash · ✏️ Summani o'zgartirib tasdiqlash · ❌ Rad etish (sabab bilan).

Kafolatlar (10k foydalanuvchi, bir nechta admin):
  • tasdiqlash ATOMIK va IDEMPOTENT: `UPDATE ... WHERE id=? AND status='pending'` + rowcount, pul shu
    tranzaksiyada jurnal (ledger «topup») orqali qo'shiladi — ikki admin bir vaqtda bossa ham bir marta;
  • bitta chek (file_unique_id) bir marta — DB UNIQUE; bir foydalanuvchida bitta pending — DB qisman UNIQUE;
  • kunlik ariza chegarasi, bloklangan foydalanuvchi ariza yubora olmaydi;
  • log-kanalda tugmani kim bosgani tekshiriladi (chat emas) — kanal a'zosi admin bo'lmasa hech narsa bo'lmaydi.

Kartalar `pay:cards` sozlamasida JSON ro'yxat: [{number, holder, bank, on}]. Limitlar — `pay:*` (settings).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from . import admin, config, db as dbm, events, pricing, settings

log = logging.getLogger("buyurtma.payments")

PAY: dict[str, dict] = {}            # chat_id -> {"step": "amount" | "receipt", "amount": int, "card": str}
CARDS_KEY = "pay:cards"
TZ = timezone(timedelta(hours=5))     # Toshkent: «bugun» va «shu oy» yig'indilari mahalliy vaqt bo'yicha
PRESETS = (10_000, 20_000, 50_000, 100_000, 200_000)
DOC_MIMES = ("application/pdf", "image/jpeg", "image/png", "image/webp", "image/heic", "image/heif")
DOC_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".heic")
_NAME_OK = re.compile(r"^[^<>&\n]{2,60}$")

CLOSED = "💳 To'lov vaqtincha yopiq. Keyinroq urinib ko'ring yoki admin bilan bog'laning."
ASK_RECEIPT = "📎 Iltimos, to'lov <b>chek</b>ini rasm (skrinshot) yoki PDF fayl sifatida yuboring."
CANCEL_KB = {"inline_keyboard": [[{"text": "✖️ Bekor qilish", "callback_data": "pay:cancel"}]]}


# ================================================================ yordamchilar
def parse_card(line: str) -> dict | None:
    """«8600 1234 5678 9012 | Ism Familiya | Bank» -> dict yoki None (16 xonali raqam, ism va bank shart)."""
    parts = [x.strip() for x in str(line or "").split("|")]
    if len(parts) != 3:
        return None
    number = re.sub(r"[\s\-]", "", parts[0])
    if not re.fullmatch(r"\d{16}", number):
        return None
    holder, bank = parts[1], parts[2]
    if not (_NAME_OK.match(holder) and _NAME_OK.match(bank)):
        return None
    return {"number": number, "holder": holder, "bank": bank}


def fmt_card(number: str) -> str:
    return " ".join(number[i:i + 4] for i in range(0, len(number), 4))


def card_label(c: dict) -> str:
    return f"{fmt_card(c['number'])} · {c['holder']} · {c['bank']}"


def parse_amount(text: str) -> int | None:
    """«50 000», «50,000 so'm» -> 50000. Kasr, manfiy va so'zli matn — None."""
    t = str(text or "").lower().replace(" ", " ").replace("\xa0", " ")
    t = re.sub(r"\s*(so['ʻ‘’`]?m|sum|сум|uzs)\s*$", "", t.strip())
    t = re.sub(r"[\s,_']", "", t)
    return int(t) if re.fullmatch(r"\d{1,9}", t) and int(t) > 0 else None


async def load_cards(db) -> list[dict]:
    try:
        cards = json.loads(await dbm.get_setting(db, CARDS_KEY, "[]") or "[]")
    except ValueError:
        return []
    return [c for c in cards if isinstance(c, dict) and c.get("number")]


async def save_cards(db, cards: list[dict]) -> None:
    await dbm.set_setting(db, CARDS_KEY, json.dumps(cards, ensure_ascii=False))
    await db.commit()


async def _admin_chats(db) -> list[str]:
    """Chek boradigan joylar: .env + panel adminlari va (bo'lsa) log-kanal."""
    out = sorted(set(config.ADMIN_CHAT_IDS) | set(await dbm.get_admins(db)))
    log_chat = str(await settings.get(db, "ev:log_chat") or "").strip()
    if log_chat and log_chat not in out:
        out.append(log_chat)
    return out


def _loc(dt: datetime | None, fmt: str) -> str:
    """Vaqtni Toshkent bo'yicha. SQLite tz'siz qaytaradi — u UTC deb olinadi (server TZ'iga bog'liq emas)."""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).strftime(fmt)


def _local_midnight(now: datetime) -> datetime:
    loc = now.astimezone(TZ)
    return loc.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


async def _pending_of(db, chat_id: str):
    q = select(dbm.Payment).where(dbm.Payment.chat_id == chat_id, dbm.Payment.status == "pending")
    return (await db.scalars(q)).first()


async def _today_count(db, chat_id: str) -> int:
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    return int(await db.scalar(select(func.count()).select_from(dbm.Payment).where(
        dbm.Payment.chat_id == chat_id, dbm.Payment.created_at >= since)) or 0)


def _caption(p, who: str) -> str:
    when = _loc(p.created_at, "%Y-%m-%d %H:%M")
    return (f"🧾 <b>Yangi to'lov arizasi #{p.id}</b>\n👤 {who}\n💵 Summa: <b>{pricing.fmt(p.amount)}</b>\n"
            f"💳 Karta: {events.esc(p.card)}\n🕒 {when}")


def _decision_kb(pid: int) -> dict:
    return {"inline_keyboard": [
        [{"text": "✅ Tasdiqlash", "callback_data": f"pay:ok:{pid}"}],
        [{"text": "✏️ Summani o'zgartirib tasdiqlash", "callback_data": f"pay:edit:{pid}"}],
        [{"text": "❌ Rad etish", "callback_data": f"pay:rej:{pid}"}]]}


async def _send_receipt(tg, chat: str, p, caption: str, kb: dict | None) -> int | None:
    method, field = ("sendPhoto", "photo") if p.kind == "photo" else ("sendDocument", "document")
    params = {"chat_id": chat, field: p.file_id, "caption": events.clip(caption, 1024), "parse_mode": "HTML"}
    if kb:
        params["reply_markup"] = kb
    res = await tg.call(method, **params)
    if res.get("ok"):
        return (res.get("result") or {}).get("message_id")
    log.warning("chek %s ga yuborilmadi: %s", chat, res.get("description"))
    return None


# ================================================================ foydalanuvchi oqimi
async def start(tg, db, chat_id: str) -> None:
    PAY.pop(chat_id, None)
    if await dbm.is_blocked(db, chat_id):
        await tg.send_message(chat_id, "🚫 Hisobingiz bloklangan.")
        return
    if not [c for c in await load_cards(db) if c.get("on", True)]:
        await tg.send_message(chat_id, CLOSED)
        return
    if await _pending_of(db, chat_id):
        await tg.send_message(chat_id, "⏳ Oldingi arizangiz hali tekshirilmoqda. Natija chiqqach yangi ariza "
                                       "yuborishingiz mumkin.")
        return
    limit = int(await settings.get(db, "pay:daily"))
    if await _today_count(db, chat_id) >= limit:
        await tg.send_message(chat_id, f"⛔ Bugungi kunlik ariza chegarasi tugadi ({limit} ta). Ertaga urinib ko'ring.")
        return
    lo, hi = int(await settings.get(db, "pay:min")), int(await settings.get(db, "pay:max"))
    PAY[chat_id] = {"step": "amount"}
    presets = [v for v in PRESETS if lo <= v <= hi][:4]
    rows = [[{"text": f"{v:,}".replace(",", " "), "callback_data": f"pay:amt:{v}"} for v in presets[i:i + 2]]
            for i in range(0, len(presets), 2)]
    rows.append([{"text": "✖️ Bekor qilish", "callback_data": "pay:cancel"}])
    await tg.send_message(chat_id, f"💳 <b>Balansni to'ldirish</b>\n\nQancha summa o'tkazasiz? "
                                   f"{pricing.fmt(lo)} dan {pricing.fmt(hi)} gacha — raqam bilan yozing "
                                   f"yoki tanlang.", reply_markup={"inline_keyboard": rows})


async def _ask_amount_again(tg, db, chat_id: str, why: str = "") -> None:
    lo, hi = int(await settings.get(db, "pay:min")), int(await settings.get(db, "pay:max"))
    await tg.send_message(chat_id, (why + "\n" if why else "") +
                          f"Summani raqam bilan yozing: {pricing.fmt(lo)} dan {pricing.fmt(hi)} gacha "
                          f"(masalan 50000).", reply_markup=CANCEL_KB)


async def _set_amount(tg, db, chat_id: str, amount: int | None) -> None:
    lo, hi = int(await settings.get(db, "pay:min")), int(await settings.get(db, "pay:max"))
    if amount is None:
        await _ask_amount_again(tg, db, chat_id)
        return
    if not lo <= amount <= hi:
        await _ask_amount_again(tg, db, chat_id, "❗ Summa chegaradan tashqarida.")
        return
    active = [c for c in await load_cards(db) if c.get("on", True)]
    if not active:
        PAY.pop(chat_id, None)
        await tg.send_message(chat_id, CLOSED)
        return
    # kartalar navbat bilan (yuk bir kartaga tushmasin): jami arizalar soni bo'yicha
    total = int(await db.scalar(select(func.count()).select_from(dbm.Payment)) or 0)
    taken = sum(1 for st in PAY.values() if st.get("step") == "receipt")
    card = active[(total + taken) % len(active)]
    PAY[chat_id] = {"step": "receipt", "amount": amount, "card": card_label(card)}
    await tg.send_message(
        chat_id,
        f"💳 <b>To'lov: {pricing.fmt(amount)}</b>\n\nQuyidagi kartaga aynan shu summani o'tkazing "
        f"(raqamni bosib nusxa oling):\n\n<code>{fmt_card(card['number'])}</code>\n"
        f"👤 {events.esc(card['holder'])} · 🏦 {events.esc(card['bank'])}\n\n"
        f"So'ng to'lov <b>chek</b>ini (skrinshot yoki PDF) shu yerga yuboring. Admin tekshirgach "
        f"balansingizga tushadi.", reply_markup=CANCEL_KB)


def _receipt_of(msg: dict) -> tuple[str, str, str] | None:
    """(kind, file_id, file_unique_id) yoki None — chek rasm yoki PDF/rasm-hujjat bo'lishi kerak."""
    if msg.get("photo"):
        big = max(msg["photo"], key=lambda ph: (ph.get("width", 0) * ph.get("height", 0), ph.get("file_size", 0)))
        return "photo", big["file_id"], big["file_unique_id"]
    d = msg.get("document")
    if d:
        mime = str(d.get("mime_type") or "").lower()
        name = str(d.get("file_name") or "").lower()
        if mime in DOC_MIMES or name.endswith(DOC_EXTS):
            return "document", d["file_id"], d["file_unique_id"]
    return None


async def on_message(tg, db, chat_id: str, msg: dict) -> bool:
    """To'lov oqimidagi xabar. True = ishlov berildi. Buyruq (/...) oqimni yopadi va handler'ga qaytadi."""
    st = PAY.get(chat_id)
    if not st:
        return False
    text = (msg.get("text") or "").strip()
    if text.startswith("/"):
        PAY.pop(chat_id, None)
        return False
    if st["step"] == "amount":
        await _set_amount(tg, db, chat_id, parse_amount(text) if text else None)
        return True
    found = _receipt_of(msg)
    if not found:
        await tg.send_message(chat_id, ASK_RECEIPT, reply_markup=CANCEL_KB)
        return True
    await _submit(tg, db, chat_id, st, *found)
    return True


async def _submit(tg, db, chat_id: str, st: dict, kind: str, file_id: str, uniq: str) -> None:
    if (await db.scalars(select(dbm.Payment.id).where(dbm.Payment.file_unique_id == uniq))).first():
        await tg.send_message(chat_id, "⚠️ Bu chek avval yuborilgan. Yangi to'lovning chekini yuboring.",
                              reply_markup=CANCEL_KB)
        return
    p = dbm.Payment(chat_id=chat_id, amount=int(st["amount"]), card=st.get("card", ""), kind=kind,
                    file_id=file_id, file_unique_id=uniq)
    db.add(p)
    try:
        await db.commit()
    except IntegrityError:                     # poyga: shu chek yoki ikkinchi pending bir vaqtda kelgan
        await db.rollback()
        PAY.pop(chat_id, None)
        await tg.send_message(chat_id, "⚠️ Bu chek avval yuborilgan yoki sizda tekshirilayotgan ariza bor.")
        return
    PAY.pop(chat_id, None)
    await tg.send_message(chat_id, f"✅ Chek qabul qilindi va tekshiruvga yuborildi (#{p.id}, "
                                   f"{pricing.fmt(p.amount)}). Admin tasdiqlagach balansingizga tushadi.")
    caption = _caption(p, await events.who_by_id(chat_id))
    sent = []
    for chat in await _admin_chats(db):
        mid = await _send_receipt(tg, chat, p, caption, _decision_kb(p.id))
        if mid:
            sent.append([chat, mid])
    await db.execute(update(dbm.Payment).where(dbm.Payment.id == p.id).values(admin_msgs=json.dumps(sent)))
    await db.commit()
    # chek tarqatilayotganda admin allaqachon hal qilgan bo'lsa — nusxalar baribir yangilansin
    fresh = (await db.scalars(select(dbm.Payment).where(dbm.Payment.id == p.id)
                              .execution_options(populate_existing=True))).one()
    if fresh.status != "pending":
        await _mark_copies(tg, fresh, await events.who_by_id(chat_id), await _decided_mark(fresh))


# ================================================================ admin qarori
async def decide(tg, db, pid: int, admin_id: str, *, approve: bool, amount: int | None = None,
                 reason: str = "") -> bool:
    """Arizani bir marta hal qiladi. False = allaqachon ko'rib chiqilgan (yoki topilmadi)."""
    now = datetime.now(timezone.utc)
    vals: dict = {"status": "approved" if approve else "rejected", "reviewed_by": str(admin_id),
                  "reviewed_at": now, "reason": reason[:500]}
    if approve:
        vals["approved_amount"] = int(amount) if amount else dbm.Payment.amount
    res = await db.execute(update(dbm.Payment)
                           .where(dbm.Payment.id == pid, dbm.Payment.status == "pending").values(**vals))
    if res.rowcount != 1:
        await db.rollback()
        return False
    p = (await db.scalars(select(dbm.Payment).where(dbm.Payment.id == pid)
                          .execution_options(populate_existing=True))).one()
    if approve:
        await pricing.credit(db, p.chat_id, p.approved_amount, "topup", note=f"chek #{pid} · admin {admin_id}")
    await db.commit()                          # holat + balans + jurnal — bitta tranzaksiya
    await _after_decision(tg, db, p, str(admin_id))
    return True


async def _after_decision(tg, db, p, admin_id: str) -> None:
    who_admin = await events.who_by_id(admin_id)
    who_user = await events.who_by_id(p.chat_id)
    if p.status == "approved":
        mark = f"✅ <b>{who_admin} tasdiqladi</b> · {pricing.fmt(p.approved_amount)}"
        bal = await pricing._balance(db, p.chat_id)
        changed = f" (siz yozgan: {pricing.fmt(p.amount)})" if p.approved_amount != p.amount else ""
        await tg.send_message(p.chat_id, f"✅ To'lovingiz tasdiqlandi: <b>+{pricing.fmt(p.approved_amount)}</b>"
                                         f"{changed}\n🪙 Balans: <b>{pricing.fmt(bal)}</b>")
        events.fire(tg, "payment", f"✅ <b>To'lov tasdiqlandi #{p.id}</b>\n👤 {who_user}\n"
                                   f"💵 {pricing.fmt(p.approved_amount)}\n🛡 {who_admin}")
    else:
        mark = f"❌ <b>{who_admin} rad etdi</b>" + (f": {events.esc(p.reason)}" if p.reason else "")
        await tg.send_message(p.chat_id, f"❌ To'lov arizangiz (#{p.id}, {pricing.fmt(p.amount)}) rad etildi."
                                         + (f"\nSabab: {events.esc(p.reason)}" if p.reason else "")
                                         + "\nSavol bo'lsa admin bilan bog'laning.")
        events.fire(tg, "payment", f"❌ <b>To'lov rad etildi #{p.id}</b>\n👤 {who_user}\n"
                                   f"💵 {pricing.fmt(p.amount)}\n🛡 {who_admin}"
                                   + (f"\nSabab: {events.esc(p.reason)}" if p.reason else ""))
    await _mark_copies(tg, p, who_user, mark)


async def _decided_mark(p) -> str:
    who_admin = await events.who_by_id(p.reviewed_by)
    if p.status == "approved":
        return f"✅ <b>{who_admin} tasdiqladi</b> · {pricing.fmt(p.approved_amount)}"
    return f"❌ <b>{who_admin} rad etdi</b>" + (f": {events.esc(p.reason)}" if p.reason else "")


async def _mark_copies(tg, p, who_user: str, mark: str) -> None:
    """Adminlardagi chek nusxalari: tugmalar olinadi, kim hal qilgani yoziladi."""
    caption = events.clip(_caption(p, who_user) + "\n\n" + mark, 1024)
    try:
        msgs = json.loads(p.admin_msgs or "[]")
    except ValueError:
        msgs = []
    for chat, mid in msgs:
        await tg.call("editMessageCaption", chat_id=chat, message_id=mid, caption=caption, parse_mode="HTML")


async def _reviewed_alert(tg, cq_id: str, db, pid: int) -> None:
    p = await db.get(dbm.Payment, pid)
    if p is None:
        await tg.answer_callback(cq_id, "Ariza topilmadi.", alert=True)
    else:
        await tg.answer_callback(cq_id, f"Bu ariza allaqachon ko'rib chiqilgan ({p.status}).", alert=True)


# ================================================================ callbacklar
async def on_callback(tg, db, cq: dict) -> None:
    data = cq.get("data") or ""
    m = cq.get("message") or {}
    chat_id = str((m.get("chat") or {}).get("id") or "")
    uid = str((cq.get("from") or {}).get("id") or chat_id)
    cq_id = cq["id"]
    p = data.split(":")
    act = p[1] if len(p) > 1 else ""
    private = ((m.get("chat") or {}).get("type")) == "private"

    if act == "start" and private:
        await tg.answer_callback(cq_id)
        await start(tg, db, chat_id)
        return
    if act == "amt" and private and len(p) == 3 and p[2].isdigit():
        await tg.answer_callback(cq_id)
        if PAY.get(chat_id, {}).get("step") == "amount":
            await _set_amount(tg, db, chat_id, int(p[2]))
        return
    if act == "cancel" and private:
        PAY.pop(chat_id, None)
        await tg.answer_callback(cq_id, "Bekor qilindi")
        await tg.send_message(chat_id, "To'lov bekor qilindi.")
        return

    if not await admin.is_admin(db, uid):      # qolganlari faqat admin uchun — bosgan odam tekshiriladi
        await tg.answer_callback(cq_id)
        return
    pid = int(p[2]) if len(p) == 3 and p[2].isdigit() else 0
    if act == "ok" and pid:
        ok = await decide(tg, db, pid, uid, approve=True)
        if ok:
            await tg.answer_callback(cq_id, "✅ Tasdiqlandi")
        else:
            await _reviewed_alert(tg, cq_id, db, pid)
    elif act in ("edit", "rej") and pid:
        pay = await db.get(dbm.Payment, pid)
        if pay is None or pay.status != "pending":
            await _reviewed_alert(tg, cq_id, db, pid)
            return
        admin.PENDING[uid] = f"pay_{'amt' if act == 'edit' else 'rej'}:{pid}"
        await tg.answer_callback(cq_id)
        if act == "edit":
            await tg.send_message(uid, f"✏️ Ariza #{pid}: foydalanuvchi yozgan summa {pricing.fmt(pay.amount)}.\n"
                                       "Tasdiqlanadigan summani raqam bilan yuboring. Bekor: /bekor")
        else:
            await tg.send_message(uid, f"❌ Ariza #{pid}: rad etish sababini yozing (foydalanuvchiga boradi). "
                                       "Bekor: /bekor")
    elif act == "show" and pid:
        await tg.answer_callback(cq_id)
        await _show(tg, db, uid, pid)
    elif act == "list" and len(p) == 3:
        await tg.answer_callback(cq_id)
        t, kb = await (_pending_view(db) if p[2] == "pending" else _history_view(db))
        await tg.send_message(uid, t, reply_markup=kb)
    elif act == "cards":
        await tg.answer_callback(cq_id)
        t, kb = await cards_view(db)
        await tg.send_message(uid, t, reply_markup=kb)
    elif act == "limits":
        await tg.answer_callback(cq_id)
        t, kb = await admin._cfg_view(db, "pay")
        await tg.send_message(uid, t, reply_markup=kb)
    elif act == "home":
        await tg.answer_callback(cq_id)
        await section(tg, db, uid)
    elif act == "card" and len(p) >= 3:
        await _card_action(tg, db, uid, cq_id, p)
    else:
        await tg.answer_callback(cq_id)


async def _card_action(tg, db, uid: str, cq_id: str, p: list[str]) -> None:
    cards = await load_cards(db)
    if p[2] == "add":
        admin.PENDING[uid] = "pay_card_add"
        await tg.answer_callback(cq_id)
        await tg.send_message(uid, "🏦 Karta ma'lumotini bitta qatorda yuboring:\n"
                                   "<code>8600 1234 5678 9012 | Ism Familiya | Bank nomi</code>\nBekor: /bekor")
        return
    # karta raqami bo'yicha (indeks emas): eski xabardagi tugma o'chirilgandan keyin boshqa kartaga tegmasin
    num = p[3] if len(p) == 4 else ""
    i = next((k for k, c in enumerate(cards) if c["number"] == num), -1)
    if i < 0:
        await tg.answer_callback(cq_id, "Karta topilmadi", alert=True)
        return
    if p[2] == "t":
        cards[i]["on"] = not cards[i].get("on", True)
        note = "🟢 Yoqildi" if cards[i]["on"] else "🔴 O'chirildi"
    elif p[2] == "d":
        cards.pop(i)
        note = "🗑 O'chirildi"
    else:
        await tg.answer_callback(cq_id)
        return
    await save_cards(db, cards)
    await tg.answer_callback(cq_id, note)
    t, kb = await cards_view(db)
    await tg.send_message(uid, t, reply_markup=kb)


async def on_admin_text(tg, db, chat_id: str, mode: str, text: str) -> bool:
    """admin.PENDING dagi to'lov rejimlari: pay_amt:<id>, pay_rej:<id>, pay_card_add."""
    if mode == "pay_card_add":
        admin.PENDING.pop(chat_id, None)
        card = parse_card(text)
        if card is None:
            await tg.send_message(chat_id, "❌ Format noto'g'ri. Karta raqami 16 xonali bo'lsin, ism va bank "
                                           "«|» bilan ajratilsin:\n"
                                           "<code>8600 1234 5678 9012 | Ism Familiya | Bank</code>")
            return True
        cards = await load_cards(db)
        if any(c["number"] == card["number"] for c in cards):
            await tg.send_message(chat_id, "ℹ️ Bu karta allaqachon ro'yxatda.")
            return True
        cards.append({**card, "on": True})
        await save_cards(db, cards)
        t, kb = await cards_view(db)
        await tg.send_message(chat_id, "✅ Karta qo'shildi.\n\n" + t, reply_markup=kb)
        return True
    kind, _, sid = mode.partition(":")
    if not sid.isdigit():
        admin.PENDING.pop(chat_id, None)
        return True
    pid = int(sid)
    if kind == "pay_amt":
        amount = parse_amount(text)
        if amount is None or amount > 50_000_000:
            await tg.send_message(chat_id, "❗ Summani raqam bilan yuboring (masalan 45000). Bekor: /bekor")
            return True
        admin.PENDING.pop(chat_id, None)
        if not await decide(tg, db, pid, chat_id, approve=True, amount=amount):
            await tg.send_message(chat_id, "ℹ️ Bu ariza allaqachon ko'rib chiqilgan.")
        else:
            await tg.send_message(chat_id, f"✅ #{pid} tasdiqlandi: {pricing.fmt(amount)}")
        return True
    if kind == "pay_rej":
        if not text.strip():
            await tg.send_message(chat_id, "❗ Rad etish sababini matn bilan yozing. Bekor: /bekor")
            return True
        admin.PENDING.pop(chat_id, None)
        if not await decide(tg, db, pid, chat_id, approve=False, reason=text.strip()):
            await tg.send_message(chat_id, "ℹ️ Bu ariza allaqachon ko'rib chiqilgan.")
        else:
            await tg.send_message(chat_id, f"❌ #{pid} rad etildi.")
        return True
    admin.PENDING.pop(chat_id, None)
    return True


# ================================================================ admin panel: «💳 To'lovlar»
_STARTER_IDX = next(i for i, sp in enumerate(settings.SPECS) if sp.key == "pay:starter")

async def _sum_since(db, since: datetime) -> tuple[int, int]:
    row = (await db.execute(select(func.coalesce(func.sum(dbm.Payment.approved_amount), 0), func.count())
                            .where(dbm.Payment.status == "approved", dbm.Payment.reviewed_at >= since))).one()
    return int(row[0] or 0), int(row[1] or 0)


async def section_view(db) -> tuple[str, dict]:
    now = datetime.now(timezone.utc)
    today = _local_midnight(now)
    month = _local_midnight(now.astimezone(TZ).replace(day=1))
    pending = int(await db.scalar(select(func.count()).select_from(dbm.Payment)
                                  .where(dbm.Payment.status == "pending")) or 0)
    d_sum, d_n = await _sum_since(db, today)
    m_sum, m_n = await _sum_since(db, month)
    cards = await load_cards(db)
    active = [c for c in cards if c.get("on", True)]
    cur = await settings.get_all(db)
    card_line = (f"Kartalar: {len(cards)} ta (faol {len(active)})" if active else
                 "⚠️ Karta kiritilmagan yoki hammasi o'chiq — foydalanuvchilarga to'lov yopiq.")
    t = (f"💳 <b>To'lovlar (chek orqali)</b>\n\nKutilayotgan: <b>{pending}</b>\n"
         f"Bugun: <b>{pricing.fmt(d_sum)}</b> ({d_n} ta) · Shu oy: <b>{pricing.fmt(m_sum)}</b> ({m_n} ta)\n"
         f"{card_line}\nLimit: {pricing.fmt(cur['pay:min'])} – {pricing.fmt(cur['pay:max'])}, "
         f"kuniga {cur['pay:daily']} ta ariza\n"
         f"🎁 Boshlang'ich balans (yangi foydalanuvchiga): <b>{pricing.fmt(cur['pay:starter'])}</b>")
    rows = [[{"text": f"⏳ Kutilayotganlar ({pending})", "callback_data": "pay:list:pending"},
             {"text": "📜 Tarix", "callback_data": "pay:list:hist"}],
            [{"text": "🏦 Kartalar", "callback_data": "pay:cards"},
             {"text": "⚙️ Limitlar", "callback_data": "pay:limits"}],
            [{"text": "🎁 Boshlang'ich balans", "callback_data": f"adm:cfg:e:{_STARTER_IDX}"}]]
    return t, admin._with_back(rows)


async def section(tg, db, chat_id: str) -> None:
    t, kb = await section_view(db)
    await tg.send_message(chat_id, t, reply_markup=kb)


async def _pending_view(db) -> tuple[str, dict]:
    rows_db = (await db.scalars(select(dbm.Payment).where(dbm.Payment.status == "pending")
                                .order_by(dbm.Payment.id).limit(20))).all()
    lines = ["⏳ <b>Kutilayotgan arizalar</b>", ""]
    rows = []
    for p in rows_db:
        when = _loc(p.created_at, "%m-%d %H:%M")
        lines.append(f"#{p.id} · <code>{events.esc(p.chat_id)}</code> · <b>{pricing.fmt(p.amount)}</b> · {when}")
        rows.append([{"text": f"🧾 #{p.id} — {p.amount:,}".replace(",", " "), "callback_data": f"pay:show:{p.id}"}])
    if not rows_db:
        lines.append("Hozircha yo'q.")
    return "\n".join(lines), admin._with_back(rows, "pay:home")


async def _history_view(db) -> tuple[str, dict]:
    rows_db = (await db.scalars(select(dbm.Payment).where(dbm.Payment.status != "pending")
                                .order_by(dbm.Payment.reviewed_at.desc()).limit(20))).all()
    lines = ["📜 <b>So'nggi 20 ta qaror</b>", ""]
    for p in rows_db:
        mark = "✅" if p.status == "approved" else "❌"
        amt = pricing.fmt(p.approved_amount if p.status == "approved" else p.amount)
        when = _loc(p.reviewed_at, "%m-%d %H:%M")
        lines.append(f"{mark} #{p.id} · <code>{events.esc(p.chat_id)}</code> · {amt} · {when} · "
                     f"admin <code>{events.esc(p.reviewed_by)}</code>")
    if not rows_db:
        lines.append("Hozircha yo'q.")
    return "\n".join(lines), admin._with_back([], "pay:home")


async def cards_view(db) -> tuple[str, dict]:
    cards = await load_cards(db)
    lines = ["🏦 <b>To'lov kartalari</b>",
             "Foydalanuvchiga faol kartalar navbat bilan ko'rsatiladi.", ""]
    rows = []
    for i, c in enumerate(cards):
        on = c.get("on", True)
        lines.append(f"{i + 1}. <code>{fmt_card(c['number'])}</code> · {events.esc(c['holder'])} · "
                     f"{events.esc(c['bank'])} — {'🟢 faol' if on else '🔴 o‘chiq'}")
        tail = c["number"][-4:]
        rows.append([{"text": f"{'🔴 O‘chirish' if on else '🟢 Yoqish'} ·{tail}",
                      "callback_data": f"pay:card:t:{c['number']}"},
                     {"text": f"🗑 ·{tail}", "callback_data": f"pay:card:d:{c['number']}"}])
    if not cards:
        lines.append("Karta kiritilmagan — foydalanuvchilarga to'lov yopiq.")
    rows.append([{"text": "➕ Karta qo'shish", "callback_data": "pay:card:add"}])
    return "\n".join(lines), admin._with_back(rows, "pay:home")


async def _show(tg, db, chat_id: str, pid: int) -> None:
    p = await db.get(dbm.Payment, pid)
    if p is None:
        await tg.send_message(chat_id, "Ariza topilmadi.")
        return
    caption = _caption(p, await events.who_by_id(p.chat_id))
    if p.status != "pending":
        caption += f"\n\nHolat: <b>{p.status}</b>"
    mid = await _send_receipt(tg, chat_id, p, caption, _decision_kb(p.id) if p.status == "pending" else None)
    if mid and p.status == "pending":          # bu nusxa ham qarordan keyin yangilansin
        try:
            msgs = json.loads(p.admin_msgs or "[]")
        except ValueError:
            msgs = []
        msgs.append([chat_id, mid])
        await db.execute(update(dbm.Payment).where(dbm.Payment.id == pid).values(admin_msgs=json.dumps(msgs)))
        await db.commit()
