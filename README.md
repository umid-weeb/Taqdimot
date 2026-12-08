# Buyurtma bot

Buyurtmachi uchun alohida Telegram bot — OsonSlayd botining funksiyalari asosida,
lekin o'z tokeni, o'z bazasi va o'z boshqaruvi bilan. **Sayt yo'q — faqat bot.**

## Hozircha holat (2-yo'l tanlandi)
Bot **shell**i tayyor va ishlaydi (test token `@chatboolt_bot` bilan tekshirildi):
- `/start` → xush kelibsiz + menyu; kategoriyalar/funksiyalar bo'ylab harakat.
- O'z bazasi (SQLite, standart): `users`, `settings`, `broadcasts`.
- **Bot ichida admin** (faqat egasi, `/admin`): AI provayderlarni yoqish/o'chirish,
  foydalanuvchilarni ko'rish, **reklama (broadcast)** yuborish.
- `.env` da TEST token (git'ga tushmaydi). Oxirida buyurtmachiniki qo'yiladi.

**Quiz / Test** (buyurtmachining `1bot.py` kodidan ko'chirilgan, async) ishlaydi:
- solo test, guruh test, test yuklash (.txt/.docx), `/mystats`;
- majburiy kanal obunasi (admin yoqadi), telefon ulashish;
- admin: foydalanuvchilar + qidirish, testlarni boshqarish, obuna kanallari, broadcast.
- Token hech qayerda yozilmagan — faqat `.env`da (gitignored).

**Hali qolgan (keyingi bosqich):** slayd/hujjat/AI generatsiyasini ulash (OsonSlayd kodidan),
to'lov/kreditlar.

## Ishga tushirish
```bash
cd buyurtma
cp .env.example .env          # tokenni va TELEGRAM_ADMIN_CHAT_ID ni qo'ying
pip install -r requirements.txt
python run.py                 # long-polling
```
Yoki bitta serverda, OsonSlayd yonida alohida:
```bash
cd buyurtma && docker compose up -d --build
```

## Tuzilish
- `run.py` — ishga tushirgich (polling).
- `bot/config.py` — `.env` sozlamalari, ega(lar), provayder kalitlari.
- `bot/db.py` — o'z bazasi (User, Setting, Broadcast).
- `bot/tg.py` — Telegram API mijozi (429/flood'ni hurmat qiladi).
- `bot/menu.py` — buyurtmachi menyusi (belgilangan funksiyalar).
- `bot/admin.py` — provayder, foydalanuvchilar, broadcast.
- `bot/handler.py` — update'larni yo'naltirish.

## Buyurtmachi talablari (xabar + skrinshotlardan)
1. OsonSlayd botidagi funksiyalar: Taqdimot/Slayd, 3D taqdimot, Professional slayd,
   Mustaqil ish, Referat, Kurs ishi, Diplom ishi, Maqola, Tezis, Rasm (AI),
   Quiz/Test, Krosvord, Infografika, Insho/Essey, O'qituvchilar uchun, Mening fayllarim,
   Balans, Bepul olish, Sozlamalar.
2. Admin boshqaruvi: **AI provayderlarni yoqish**, **foydalanuvchilarni ko'rish**,
   **reklama (broadcast) yuborish**.
3. Keyin: buyurtmachining ishlab turgan **quiz boti kodini** qo'shib birlashtirish.
4. Hammasi bitta serverda ishlashi.

## OsonSlayd bot arxitekturasi (manba)
Bot alohida modul emas — backend ichiga chuqur singdirilgan:
- `backend/bot.py` — alohida ishga tushirgich (ixtiyoriy).
- `backend/app/services/telegram_poller.py` — long-polling (uvicorn ichida ham ishlaydi).
- `backend/app/services/telegram_handler.py` (~1800 qator) — asosiy mantiq.
- `backend/app/services/bot_menu.py` — rollar bo'yicha tugma menyulari.
- `backend/app/services/telegram.py`, `telegram_auth.py` — API va login.
- AI: `ai_client.py`, `providers.py`, `claude_provider.py`, `provider_watch.py` (ko'p provayderli).
- Generatsiya: slayd/hujjat/assignment servislari — bot shularni chaqiradi.
- Admin: hozir React web panel; bot ichida faqat egasi uchun (provayder yoqish, kvitansiya).

**Reklama (broadcast) hali yo'q** — uni qurish kerak.
**Bot-only admin** (saytsiz) — qurish kerak: AI provayder, foydalanuvchilar, broadcast.
