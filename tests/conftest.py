"""Umumiy test sozlamasi.

MUHIM: `bot.config` `.env` ni o'qiydi, `bot.db` esa import paytida engine yaratadi. Shuning uchun
DATABASE_URL va admin ID shu yerda — hech bir `bot` moduli import qilinishidan OLDIN — vaqtinchalik
qiymatlarga o'rnatiladi. `load_dotenv` mavjud o'zgaruvchilarni almashtirmaydi, demak testlar hech
qachon haqiqiy `data/buyurtma.db` ga yozmaydi va haqiqiy adminga xabar yubormaydi.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="buyurtma-test-")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"
os.environ["TELEGRAM_ADMIN_CHAT_ID"] = "1000"
os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TEST-TOKEN-NOT-REAL"
os.environ.setdefault("TOPUP_CONTACT", "@admin")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
