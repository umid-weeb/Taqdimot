"""Buyurtma botning o'z bazasi — OsonSlayd bazasidan butunlay alohida.

Hozir SQLite (standart), keyin DATABASE_URL orqali Postgres. Jadvallar app ishga
tushganda yaratiladi (kichik model — alembic hozircha shart emas; Postgresga
o'tganda qo'shamiz).
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func, select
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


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
                         ("titul", "TEXT DEFAULT ''")):
            try:
                await conn.exec_driver_sql(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
            except Exception:  # noqa: BLE001 — ustun allaqachon bor
                pass


async def add_generation(db: AsyncSession, chat_id: str, kind: str, topic: str,
                         file_id: str, file_type: str = "document") -> None:
    if not file_id:
        return
    db.add(Generation(chat_id=str(chat_id), kind=kind, topic=topic[:256],
                      file_id=file_id, file_type=file_type))
    await db.flush()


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
    rows = (await db.scalars(select(User))).all()
    for u in rows:
        if u.chat_id == q or u.tg_user_id == q or (u.username or "").lower() == q or (u.name or "").lower() == q:
            return u
    return None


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
