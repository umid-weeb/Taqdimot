"""Ishlar sifati: foydalanuvchi bahosi va admin «🗂 So'nggi ishlar» (egasi talabi, 2026-12-14).

  • har yetkazilgan taqdimot/hujjatdan keyin foydalanuvchi 1–5 ⭐ beradi; ≤3 bo'lsa nima yoqmaganini so'raymiz;
  • baho va izoh adminlarga fayli bilan boradi (ev:rating) — sifatni o'z ko'zi bilan ko'radi;
  • admin bo'limi: so'nggi ishlar, filtr (past baholar / tarif / foydalanuvchi), tarif bo'yicha o'rtacha baho,
    istalgan ishning faylini ochish.
Baho atomik: `UPDATE … WHERE rating = 0` — ikki marta bosish yoki boshqa foydalanuvchining ishi o'tmaydi.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select, update

from . import db as dbm, events, menu

log = logging.getLogger("buyurtma.works")

FEEDBACK: dict[str, int] = {}      # chat_id -> generation id (izoh kutilmoqda)
PAGE = 8
RATE_PROMPT = "⭐ Ish sizga qanchalik yoqdi? Baholang — sifatni shu asosida yaxshilaymiz:"

# filtr kodi -> (tugma, kind qiymatlari | None)
_TIERS = {"t": "slides:taqdimot", "3": "slides:3d", "r": "slides:pro"}
_DOCS = ("doc:mustaqil_ish", "doc:referat", "doc:kurs_ishi", "doc:diplom", "doc:maqola", "doc:tezis")
_FILTERS = [("a", "Hammasi"), ("l", "⭐≤3"), ("t", "Oddiy"), ("3", "3D"), ("r", "Pro"), ("d", "Hujjatlar")]


def _stars(n: int) -> str:
    return "⭐" * n if n else "—"


def _when(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (dt + timedelta(hours=5)).strftime("%d.%m %H:%M")   # Toshkent vaqti


def rate_kb(gid: int) -> dict:
    return {"inline_keyboard": [[{"text": f"{n}⭐", "callback_data": f"rt:{gid}:{n}"} for n in range(1, 6)]]}


async def ask_rating(tg, chat_id: str, gid: int | None) -> None:
    if gid:
        await tg.send_message(chat_id, RATE_PROMPT, reply_markup=rate_kb(gid))


async def _gen(db, gid: int):
    return await db.get(dbm.Generation, gid)


async def on_callback(tg, db, cq: dict) -> None:
    """rt:<id>:<1..5> — baho; rt:skip:<id> — izohsiz yakunlash."""
    data = cq.get("data") or ""
    m = cq.get("message") or {}
    chat_id = str((m.get("chat") or {}).get("id") or "")
    mid = m.get("message_id")
    p = data.split(":")
    if len(p) == 3 and p[1] == "skip" and p[2].isdigit():
        FEEDBACK.pop(chat_id, None)
        await tg.answer_callback(cq.get("id"))
        if mid:
            await tg.edit_message(chat_id, mid, "🙏 Rahmat! Bahoyingiz qabul qilindi.")
        return
    if len(p) != 3 or not p[1].isdigit() or p[2] not in ("1", "2", "3", "4", "5"):
        await tg.answer_callback(cq.get("id"))
        return
    gid, n = int(p[1]), int(p[2])
    res = await db.execute(update(dbm.Generation).where(
        dbm.Generation.id == gid, dbm.Generation.chat_id == chat_id, dbm.Generation.rating == 0).values(rating=n))
    await db.commit()
    if not res.rowcount:
        await tg.answer_callback(cq.get("id"), "Bu ish allaqachon baholangan.")
        return
    await tg.answer_callback(cq.get("id"), "Rahmat!")
    g = await _gen(db, gid)
    if n <= 3:
        FEEDBACK[chat_id] = gid
        text = (f"Bahoyingiz: {_stars(n)}\n\nNima yoqmadi? Bir-ikki gap bilan yozib yuboring — "
                "albatta ko'rib chiqamiz va tuzatamiz.")
        kb = {"inline_keyboard": [[{"text": "O'tkazib yuborish", "callback_data": f"rt:skip:{gid}"}]]}
    else:
        text, kb = f"🙏 Rahmat! Bahoyingiz: {_stars(n)}", None
    if mid:
        await tg.edit_message(chat_id, mid, text, reply_markup=kb)
    log.info("baho: %s -> #%s = %s", chat_id, gid, n)
    events.fire(tg, "rating", f"{_stars(n)} <b>Baho: {n}/5</b> — {events.esc(g.kind)}\n"
                              f"👤 {await events.who_by_id(chat_id)}\n📝 {events.esc(g.topic)}\n🆔 #{gid}",
                file=(g.file_id, g.file_type) if n <= 3 else None)


async def on_feedback(tg, db, chat_id: str, text: str) -> None:
    gid = FEEDBACK.pop(str(chat_id), None)
    if not gid:
        return
    body = text.strip()[:1000]
    await db.execute(update(dbm.Generation).where(dbm.Generation.id == gid, dbm.Generation.chat_id == str(chat_id))
                     .values(feedback=body))
    await db.commit()
    g = await _gen(db, gid)
    await tg.send_message(chat_id, "✅ Rahmat! Izohingiz yetkazildi — shu asosida yaxshilaymiz.")
    if g is not None:
        events.fire(tg, "rating", f"💬 <b>Izoh</b> ({_stars(g.rating)}) — {events.esc(g.kind)}\n"
                                  f"👤 {await events.who_by_id(chat_id)}\n📝 {events.esc(g.topic)}\n"
                                  f"🗒 {events.esc(body)}\n🆔 #{gid}", file=(g.file_id, g.file_type))


# ------------------------------------------------------------------ admin bo'limi
def _kinds(flt: str) -> list[str] | None:
    if flt in _TIERS:
        return [menu.label_of(_TIERS[flt])]
    if flt == "d":
        return [menu.label_of(k) for k in _DOCS]
    return None


def _where(q, flt: str):
    if flt == "l":
        return q.where(dbm.Generation.rating.between(1, 3))
    if flt.startswith("u"):
        return q.where(dbm.Generation.chat_id == flt[1:])
    kinds = _kinds(flt)
    return q.where(dbm.Generation.kind.in_(kinds)) if kinds else q


async def _summary(db) -> str:
    since = datetime.now(timezone.utc) - timedelta(days=30)
    rated = case((dbm.Generation.rating > 0, dbm.Generation.rating))
    rows = (await db.execute(select(dbm.Generation.kind, func.count(), func.avg(rated), func.count(rated))
                             .where(dbm.Generation.created_at >= since)
                             .group_by(dbm.Generation.kind).order_by(func.count().desc()).limit(8))).all()
    if not rows:
        return "Oxirgi 30 kunda ish yo'q."
    lines = ["<b>Oxirgi 30 kun</b> (ish · o'rtacha baho):"]
    for kind, n, avg, nr in rows:
        score = f"⭐ {avg:.1f} ({nr} baho)" if nr else "baho yo'q"
        lines.append(f"• {events.esc(kind)}: <code>{n}</code> · {score}")
    return "\n".join(lines)


async def view(db, page: int = 0, flt: str = "a") -> tuple[str, dict]:
    page = max(0, page)
    rows = list((await db.scalars(_where(select(dbm.Generation), flt).order_by(dbm.Generation.id.desc())
                                  .offset(page * PAGE).limit(PAGE + 1))).all())
    more, rows = len(rows) > PAGE, rows[:PAGE]
    users = {}
    if rows:
        users = {u.chat_id: u for u in (await db.scalars(select(dbm.User).where(
            dbm.User.chat_id.in_({g.chat_id for g in rows})))).all()}
    title = dict(_FILTERS).get(flt, "Foydalanuvchi ishlari" if flt.startswith("u") else "Hammasi")
    lines = [f"🗂 <b>So'nggi ishlar</b> · {events.esc(title)} · {page + 1}-sahifa", "", await _summary(db), ""]
    if not rows:
        lines.append("Bu filtrda ish yo'q.")
    for g in rows:
        u = users.get(g.chat_id)
        who = events.esc((u.name if u else "") or g.chat_id) + (f" @{events.esc(u.username)}" if u and u.username else "")
        fb = f"\n   🗒 {events.esc(g.feedback[:80])}" if g.feedback else ""
        lines.append(f"<b>#{g.id}</b> {_stars(g.rating)} · {events.esc(g.kind)} · {_when(g.created_at)}\n"
                     f"   📝 {events.esc(g.topic[:60])}\n   👤 {who} · {g.price:,} so'm".replace(",", " ") + fb)
    kb: list = []
    files = [{"text": f"📄 #{g.id}", "callback_data": f"adm:wf:{g.id}"} for g in rows]
    for i in range(0, len(files), 4):
        kb.append(files[i:i + 4])
    nav = []
    if page > 0:
        nav.append({"text": "◀️", "callback_data": f"adm:wk:{page - 1}:{flt}"})
    if more:
        nav.append({"text": "▶️", "callback_data": f"adm:wk:{page + 1}:{flt}"})
    if nav:
        kb.append(nav)
    fl = [{"text": ("• " if code == flt else "") + name, "callback_data": f"adm:wk:0:{code}"} for code, name in _FILTERS]
    kb += [fl[:3], fl[3:]]
    return "\n".join(lines), {"inline_keyboard": kb}


async def send_file(tg, db, admin_chat: str, gid: int) -> None:
    g = await _gen(db, gid)
    if g is None:
        await tg.send_message(admin_chat, "❌ Ish topilmadi.")
        return
    cap = (f"<b>#{g.id}</b> · {events.esc(g.kind)} · {_when(g.created_at)}\n👤 {await events.who_by_id(g.chat_id)}\n"
           f"📝 {events.esc(g.topic)}\n⭐ {_stars(g.rating)} · 💵 {g.price:,} so'm".replace(",", " ")
           + (f"\n🗒 {events.esc(g.feedback)}" if g.feedback else ""))
    kb = {"inline_keyboard": [[{"text": "👤 Foydalanuvchi", "callback_data": f"adm:card:{g.chat_id}"},
                               {"text": "✉️ Xabar yozish", "callback_data": f"adm:dm:to:{g.chat_id}"}]]}
    method, field = ("sendPhoto", "photo") if g.file_type == "photo" else ("sendDocument", "document")
    res = await tg.call(method, chat_id=admin_chat, **{field: g.file_id}, caption=events.clip(cap, 1024),
                        parse_mode="HTML", reply_markup=kb)
    if not res.get("ok"):
        await tg.send_message(admin_chat, f"❌ Fayl ochilmadi: {events.esc(str(res.get('description', ''))[:200])}\n\n"
                                          + cap, reply_markup=kb)
