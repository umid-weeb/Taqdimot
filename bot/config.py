"""Buyurtma bot sozlamalari — `buyurtma/.env` dan o'qiladi (OsonSlayd'dan alohida)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent          # buyurtma/
load_dotenv(ROOT / ".env")


def _clean(v: str | None) -> str:
    return (v or "").strip()


# --- bot ---
TELEGRAM_BOT_TOKEN = _clean(os.getenv("TELEGRAM_BOT_TOKEN"))
TELEGRAM_MODE = _clean(os.getenv("TELEGRAM_MODE")) or "polling"

# Egalar (bir nechta bo'lishi mumkin): vergul bilan ajratilgan chat_id lar.
ADMIN_CHAT_IDS: set[str] = {
    x.strip() for x in _clean(os.getenv("TELEGRAM_ADMIN_CHAT_ID")).replace(";", ",").split(",") if x.strip()
}

# --- brend (saytsiz, bot ichida ko'rinadi) ---
BRAND = _clean(os.getenv("BRAND")) or "Buyurtma Bot"
WELCOME = _clean(os.getenv("WELCOME")) or (
    f"Assalomu alaykum! {BRAND} ga xush kelibsiz.\n"
    "Quyidagi menyudan kerakli xizmatni tanlang."
)

# --- baza ---
# Standart: buyurtma/data/ ichida SQLite fayl (Docker'da /app/data volume'ga ulanadi,
# shunda konteyner qayta qurilganda ham saqlanadi). Keyin Postgres (DATABASE_URL) qo'yiladi.
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DATABASE_URL = _clean(os.getenv("DATABASE_URL")) or f"sqlite+aiosqlite:///{DATA_DIR / 'buyurtma.db'}"

# --- AI provayderlar (kalitlar shu yerda; yoqish/o'chirish admin paneldan, bazada) ---
# Provayder nomi -> .env dagi kalit o'zgaruvchisi.
PROVIDER_ENV = {
    "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "groq": "GROQ_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}


# --- rasm manbalari (ixtiyoriy; bo'lmasa Wikipedia/Commons bepul ishlatiladi) ---
UNSPLASH_ACCESS_KEY = _clean(os.getenv("UNSPLASH_ACCESS_KEY"))
PEXELS_API_KEY = _clean(os.getenv("PEXELS_API_KEY"))

# --- OsonSlayd hamkorlik ulanishi (ixtiyoriy) ---
# Har bir ro'yxatdan o'tgan user OsonSlayd bazasiga yuboriladi (ingest API). Sozlanmagan
# bo'lsa — mutlaqo no-op (bot mustaqil ishlayveradi). URL + token ikkalasi kerak.
PARTNER_INGEST_URL = _clean(os.getenv("PARTNER_INGEST_URL"))
PARTNER_INGEST_TOKEN = _clean(os.getenv("PARTNER_INGEST_TOKEN"))
PARTNER_SOURCE = _clean(os.getenv("PARTNER_SOURCE")) or "taqdimot"
# OsonSlayd botiga deep-link (user to'g'ridan reachable bo'lishi uchun). Bo'lsa — taklif tugmasi.
OSONSLAYD_BOT_URL = _clean(os.getenv("OSONSLAYD_BOT_URL"))

# Til kodi -> AI promptida ishlatiladigan til nomi (generatsiya tili).
LANG_NAME = {"uz": "o'zbek", "ru": "русский", "en": "English"}

# --- referral (bepul bonus, so'mda; 1 kredit = 1 so'm) ---
# Taklif qilingan do'st ro'yxatdan o'tganda: taklif qilgan va yangi foydalanuvchi oladigan kredit.
REFERRAL_BONUS = int(_clean(os.getenv("REFERRAL_BONUS")) or "500")    # so'm
# Balans to'ldirish uchun murojaat (masalan @admin_username); bo'sh bo'lsa «admin».
TOPUP_CONTACT = _clean(os.getenv("TOPUP_CONTACT")) or ""
REFERRAL_WELCOME = int(_clean(os.getenv("REFERRAL_WELCOME")) or "300")  # so'm


def provider_key(name: str) -> str:
    return _clean(os.getenv(PROVIDER_ENV.get(name, ""), ""))


def is_owner(chat_id: str | int) -> bool:
    return str(chat_id) in ADMIN_CHAT_IDS


def masked_token() -> str:
    t = TELEGRAM_BOT_TOKEN
    return f"{t[:10]}…{t[-4:]}" if len(t) > 16 else "(yo'q)"
