"""Buyurtma botning o'z bazasi — OsonSlayd bazasidan butunlay alohida.

Hozir SQLite (standart), keyin DATABASE_URL orqali Postgres. Jadvallar app ishga
tushganda yaratiladi (kichik model — alembic hozircha shart emas; Postgresga
o'tganda qo'shamiz).
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from bot import config


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    """Bir Telegram foydalanuvchisi."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    tg_user_id: Mapped[str] = mapped_column(String(32), default="")
    name: Mapped[str] = mapped_column(String(256), default="")
    username: Mapped[str] = mapped_column(String(128), default="")
    phone: Mapped[str] = mapped_column(String(32), default="")
    role: Mapped[str] = mapped_column(String(32), default="student")
    balance: Mapped[int] = mapped_column(Integer, default=0)        # kreditlar
    language: Mapped[str] = mapped_column(String(8), default="uz")   # sozlamalar: generatsiya tili
    referred_by: Mapped[str] = mapped_column(String(32), default="")  # taklif qilgan foydalanuvchi chat_id
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)  # bot egasi bloklagan
    is_stopped: Mapped[bool] = mapped_column(Boolean, default=False)  # foydalanuvchi botni bloklagan
    tests_passed: Mapped[int] = mapped_column(Integer, default=0)      # quiz: tugatgan testlar
    correct_answers: Mapped[int] = mapped_column(Integer, default=0)   # quiz: to'g'ri javoblar
    # titul varaq ma'lumotlari (JSON: otm, fakultet, kafedra, yonalish, fan, guruh, fio, rahbar, shahar)
    titul: Mapped[str] = mapped_column(Text, default="")
    # foydalanuvchidagi pastki menyu versiyasi («main:<hash>» | «main_a:…» | «panel:…» | «none»; bot/menusync.py)
    menu_ver: Mapped[str] = mapped_column(String(24), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Generation(Base):
    """Foydalanuvchi yaratgan fayl/rasm — «Mening fayllarim» uchun. Faylning o'zi
    emas, Telegram file_id saqlanadi (qayta yuborish arzon va tez)."""
    __tablename__ = "generations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(64), default="")      # ko'rinadigan nom (masalan «Krosvord»)
    topic: Mapped[str] = mapped_column(String(256), default="")
    file_id: Mapped[str] = mapped_column(String(256), default="")
    file_type: Mapped[str] = mapped_column(String(16), default="document")  # document | photo
    price: Mapped[int] = mapped_column(Integer, default=0)            # yechilgan summa (so'm)
    rating: Mapped[int] = mapped_column(Integer, default=0)           # foydalanuvchi bahosi 1–5 (0 = yo'q)
    feedback: Mapped[str] = mapped_column(Text, default="")           # foydalanuvchi izohi (ixtiyoriy)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class Setting(Base):
    """key→value sozlamalar: AI provayder holati va h.k."""
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class Broadcast(Base):
    """Yuborilgan reklama/e'lon tarixi."""
    __tablename__ = "broadcasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    by_chat_id: Mapped[str] = mapped_column(String(32), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    total: Mapped[int] = mapped_column(Integer, default=0)
    sent: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)


class Chat(Base):
    """Bot a'zo bo'lgan guruh/kanal — guruhlarga reklama va statistika uchun.

    Telegram «botning guruhlari ro'yxati»ni bermaydi: guruh bot qo'shilganda (my_chat_member)
    yoki u yerda keyingi faollikda yoziladi; chiqarilganda/403 bo'lganda is_active=False."""
    __tablename__ = "chats"

    chat_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    type: Mapped[str] = mapped_column(String(16), default="group")
    title: Mapped[str] = mapped_column(String(256), default="")
    username: Mapped[str] = mapped_column(String(128), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    added_by: Mapped[str] = mapped_column(String(32), default="")
    quizzes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Ledger(Base):
    """Balans harakatlari jurnali (audit + statistika): charge | refund | topup | referral."""
    __tablename__ = "ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    amount: Mapped[int] = mapped_column(Integer, default=0)        # + kirim, − chiqim (foydalanuvchi nuqtai nazaridan)
    service: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class Payment(Base):
    """Chek orqali balansni to'ldirish arizasi: pending -> approved | rejected (bot/payments.py).

    Ma'lumotlar bazasi darajasidagi kafolatlar (ilova tekshiruvi poyga holatida ham buzilmasin):
      • bitta chek (file_unique_id) bir marta — UNIQUE;
      • bir foydalanuvchida bir vaqtda bitta pending — qisman UNIQUE indeks (SQLite va PostgreSQL)."""
    __tablename__ = "payments"
    __table_args__ = (
        Index("uq_payments_one_pending", "chat_id", unique=True,
              sqlite_where=text("status = 'pending'"), postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(32), index=True)
    amount: Mapped[int] = mapped_column(Integer)                      # foydalanuvchi yozgan summa
    approved_amount: Mapped[int] = mapped_column(Integer, default=0)  # admin tasdiqlagan (o'zgartirgan bo'lishi mumkin)
    card: Mapped[str] = mapped_column(String(160), default="")       # qaysi kartaga (raqam · egasi · bank)
    kind: Mapped[str] = mapped_column(String(16), default="photo")   # photo | document
    file_id: Mapped[str] = mapped_column(String(256))
    file_unique_id: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    reason: Mapped[str] = mapped_column(String(512), default="")
    reviewed_by: Mapped[str] = mapped_column(String(32), default="")
    admin_msgs: Mapped[str] = mapped_column(Text, default="")         # JSON [[chat_id, message_id], ...]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


_IS_SQLITE = config.DATABASE_URL.startswith("sqlite")
# SQLite: parallel update'lar bir vaqtda yozganda «database is locked» bo'lmasin —
# WAL (o'quvchilar yozuvchini kutmaydi) + 30 s kutish. Postgres'ga ta'sir qilmaydi.
engine = create_async_engine(config.DATABASE_URL, pool_pre_ping=True,
                             **({"connect_args": {"timeout": 30}} if _IS_SQLITE else {}))
if _IS_SQLITE:
    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()
Session: async_sessionmaker[AsyncSession] = async_sessionmaker(engine, expire_on_commit=False)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Yengil migratsiya: mavjud «users» jadvaliga yangi ustunlar (create_all ularni qo'shmaydi).
        for col, ddl in (("language", "VARCHAR(8) DEFAULT 'uz'"),
                         ("referred_by", "VARCHAR(32) DEFAULT ''"),
                         ("titul", "TEXT DEFAULT ''"),
                         ("menu_ver", "VARCHAR(24) DEFAULT ''")):
            try:
                await conn.exec_driver_sql(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
            except Exception:  # noqa: BLE001 — ustun allaqachon bor
                pass
        for col, ddl in (("price", "INTEGER DEFAULT 0"), ("rating", "INTEGER DEFAULT 0"),
                         ("feedback", "TEXT DEFAULT ''")):
            try:
                await conn.exec_driver_sql(f"ALTER TABLE generations ADD COLUMN {col} {ddl}")
            except Exception:  # noqa: BLE001
                pass
        await conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_generations_created_at ON generations (created_at)")


async def add_generation(db: AsyncSession, chat_id: str, kind: str, topic: str,
                         file_id: str, file_type: str = "document", price: int = 0) -> int | None:
    """Yozilgan qatorning id si (baholash va admin ko'rigi uchun)."""
    if not file_id:
        return None
    g = Generation(chat_id=str(chat_id), kind=kind, topic=topic[:256], file_id=file_id, file_type=file_type,
                   price=int(price or 0))
    db.add(g)
    await db.flush()
    return g.id


async def recent_generations(db: AsyncSession, chat_id: str, limit: int = 12) -> list["Generation"]:
    rows = await db.scalars(select(Generation).where(Generation.chat_id == str(chat_id))
                            .order_by(Generation.id.desc()).limit(limit))
    return list(rows)


async def get_generation(db: AsyncSession, gen_id: int, chat_id: str) -> "Generation | None":
    g = await db.get(Generation, gen_id)
    return g if (g is not None and g.chat_id == str(chat_id)) else None


async def referral_count(db: AsyncSession, chat_id: str) -> int:
    return int(await db.scalar(select(func.count()).select_from(User)
                               .where(User.referred_by == str(chat_id))) or 0)


async def upsert_user(db: AsyncSession, chat_id: str, frm: dict) -> User:
    """/start yoki har qanday xabarda foydalanuvchini yozib/yangilab qo'yadi."""
    u = (await db.scalars(select(User).where(User.chat_id == str(chat_id)))).first()
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x).strip()
    if u is None:
        u = User(chat_id=str(chat_id), tg_user_id=str(frm.get("id") or ""), name=name,
                 username=frm.get("username") or "")
        db.add(u)
    else:
        u.name = name or u.name
        u.username = frm.get("username") or u.username
        u.last_seen = _now()
        u.is_stopped = False
    await db.flush()
    return u


async def get_setting(db: AsyncSession, key: str, default: str = "") -> str:
    row = await db.get(Setting, key)
    return row.value if row is not None else default


async def set_setting(db: AsyncSession, key: str, value: str) -> None:
    row = await db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


async def counts(db: AsyncSession) -> dict:
    total = (await db.scalar(select(func.count()).select_from(User))) or 0
    blocked = (await db.scalar(select(func.count()).select_from(User).where(User.is_blocked.is_(True)))) or 0
    stopped = (await db.scalar(select(func.count()).select_from(User).where(User.is_stopped.is_(True)))) or 0
    return {"total": total, "blocked": blocked, "stopped": stopped, "active": total - blocked - stopped}


async def user_by_query(db: AsyncSession, query: str) -> "User | None":
    """Admin qidiruvi: ID, @username yoki ism bo'yicha."""
    q = query.strip().lstrip("@").lower()
    if not q:
        return None
    # ID va username (ASCII) — SQL'da; jadval to'liq yuklanmaydi (10k+ foydalanuvchi)
    u = (await db.scalars(select(User).where(or_(
        User.chat_id == q, User.tg_user_id == q, func.lower(User.username) == q)).limit(1))).first()
    if u is not None:
        return u
    # ism — Python'da: SQLite lower() faqat ASCII ni kichraytiradi (kirill/«O'» ismlar topilmay qolardi)
    for uid, name in (await db.execute(select(User.id, User.name))).all():
        if (name or "").lower() == q:
            return await db.get(User, uid)
    return None


async def search_users(db: AsyncSession, query: str, limit: int = 8) -> list["User"]:
    """Qisman qidiruv («abdu» -> Abdulla, Abdumajidov …): ID/username/ism bo'yicha, eng yaqini birinchi.

    Daraja: 0 — aynan mos; 1 — boshidan mos; 2 — ismdagi biror so'z boshidan mos; 3 — ichida bor.
    Faqat 4 ta ustun o'qiladi (10k foydalanuvchida ham bir necha ms); kichraytirish Python'da — SQLite
    lower() kirill harflarni kichraytirmaydi."""
    q = query.strip().lstrip("@").lower()
    if not q:
        return []
    scored: list[tuple[int, int]] = []
    for uid, cid, un, nm in (await db.execute(select(User.id, User.chat_id, User.username, User.name))).all():
        cid, un, nm = cid or "", (un or "").lower(), (nm or "").lower()
        if q in (cid, un, nm):
            rank = 0
        elif cid.startswith(q) or un.startswith(q) or nm.startswith(q):
            rank = 1
        elif any(w.startswith(q) for w in nm.split()):
            rank = 2
        elif q in un or q in nm:
            rank = 3
        else:
            continue
        scored.append((rank, uid))
    ids = [uid for _, uid in sorted(scored)[:limit]]
    if not ids:
        return []
    found = {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(ids)))).all()}
    return [found[i] for i in ids if i in found]


async def bump_stats(db: AsyncSession, chat_id: str, *, correct: int = 0, finished: int = 0) -> None:
    u = (await db.scalars(select(User).where(User.chat_id == str(chat_id)))).first()
    if u is None:
        return
    u.correct_answers += correct
    u.tests_passed += finished


async def get_admins(db: AsyncSession) -> list[str]:
    """Ish vaqtida qo'shilgan adminlar (DB). .env dagilar bundan tashqari, doimiy."""
    import json
    raw = await get_setting(db, "admins", "[]")
    try:
        return [str(x) for x in json.loads(raw)]
    except ValueError:
        return []


async def add_admin(db: AsyncSession, chat_id: str) -> None:
    import json
    cur = await get_admins(db)
    if str(chat_id) not in cur:
        cur.append(str(chat_id))
        await set_setting(db, "admins", json.dumps(cur))


async def remove_admin(db: AsyncSession, chat_id: str) -> None:
    import json
    cur = [x for x in await get_admins(db) if x != str(chat_id)]
    await set_setting(db, "admins", json.dumps(cur))


def ledger(db: AsyncSession, chat_id: str, kind: str, amount: int, service: str = "", note: str = "") -> None:
    """Jurnalga yozuv qo'shadi (commit chaqiruvchida — balans o'zgarishi bilan bitta tranzaksiyada)."""
    db.add(Ledger(chat_id=str(chat_id), kind=kind, amount=int(amount), service=service[:64], note=note[:256]))


_SEEN_CHATS: dict[str, float] = {}
_SEEN_TTL = 6 * 3600.0


def chat_recently_seen(chat_id: str) -> bool:
    """Guruhdagi har xabarda DB'ga yozmaslik uchun: 6 soatda bir marta yangilanadi."""
    import time as _t
    ts = _SEEN_CHATS.get(str(chat_id))
    return ts is not None and _t.monotonic() - ts < _SEEN_TTL


async def upsert_chat(db: AsyncSession, chat: dict, *, active: bool = True, added_by: str = "") -> tuple["Chat", bool]:
    """Guruhni yozadi/yangilaydi. Qaytaradi: (chat, yangi_yoki_qayta_faollashdimi)."""
    import time as _t
    cid = str(chat.get("id"))
    row = await db.get(Chat, cid)
    changed = False
    if row is None:
        row = Chat(chat_id=cid, type=str(chat.get("type") or "group")[:16], title=(chat.get("title") or "")[:256],
                   username=(chat.get("username") or "")[:128], is_active=active, added_by=str(added_by or ""))
        db.add(row)
        changed = active
    else:
        changed = active and not row.is_active
        row.is_active = active
        row.title = (chat.get("title") or row.title or "")[:256]
        row.username = (chat.get("username") or row.username or "")[:128]
        row.type = str(chat.get("type") or row.type)[:16]
        row.updated_at = _now()
        if added_by and active and changed:
            row.added_by = str(added_by)
    await db.flush()
    _SEEN_CHATS[cid] = _t.monotonic()
    return row, changed


async def deactivate_chat(db: AsyncSession, chat_id: str) -> None:
    row = await db.get(Chat, str(chat_id))
    if row is not None:
        row.is_active = False
        row.updated_at = _now()
    _SEEN_CHATS.pop(str(chat_id), None)


async def chat_counts(db: AsyncSession) -> dict:
    total = (await db.scalar(select(func.count()).select_from(Chat))) or 0
    active = (await db.scalar(select(func.count()).select_from(Chat).where(Chat.is_active.is_(True)))) or 0
    return {"total": total, "active": active}


async def is_blocked(db: AsyncSession, chat_id: str) -> bool:
    u = (await db.scalars(select(User).where(User.chat_id == str(chat_id)))).first()
    return bool(u and u.is_blocked)


async def set_blocked(db: AsyncSession, chat_id: str, blocked: bool) -> bool:
    u = (await db.scalars(select(User).where(User.chat_id == str(chat_id)))).first()
    if u is None:
        return False
    u.is_blocked = blocked
    await db.commit()
    return True
