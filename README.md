# Buyurtma bot

Telegram bot: taqdimotlar, akademik hujjatlar, quiz, krosvord va infografika.
Saytsiz ishlaydi, faqat bot. Boshqaruv ham bot ichida (`/admin`).
O'z tokeni, o'z bazasi bor, OsonSlayd'ga bog'liq emas.

## Foydalanuvchi uchun bo'limlar

| Bo'lim | Nima beradi | Standart narx |
|---|---|---|
| 🖥️ Taqdimot (Slayd) | `.pptx`, 26 ta dizayndan tanlov | 3 000 so'm |
| 💼 Professional slayd | `.pptx`: AI art-direktor muqova, 8 uslub, har uslubning o'z ichki slaydlari | 5 000 so'm |
| 🧊 3D taqdimot | `.pptx`, kanvas bo'ylab zoom (Morph) va 3D modellar; karusel videosi | 7 000 so'm |
| 📑 Mustaqil ish, 🗒️ Referat, 📘 Kurs ishi, 🎓 Diplom ishi | `.docx`, OTM standarti: titul, mundarija, bob-bob hajm, haqiqiy manbalar | 7 000–10 000 so'm |
| 📰 Maqola, 📌 Tezis | `.docx`, maqola uchun `.tex` ham | 10 000 / 4 000 so'm |
| 🖊️ Insho / Essey | `.docx` | 8 000 so'm |
| 🧩 Krosvord | PNG: bo'sh to'r (har javobning bosh harfi bilan), javoblar va savollar | 1 000 so'm |
| 📊 Infografika | PNG | 2 000 so'm |
| 🧠 Quiz / Test | Solo va guruh test, `.txt`/`.docx` dan test yuklash, `/mystats` | bepul |
| 🗂️ Mening fayllarim, 🪙 Balans, 🎁 Bepul olish, ⚙️ Sozlamalar | Fayllar tarixi, balans, taklif havolasi (bonus), generatsiya tili | — |

Narxlarni admin bot ichida o'zgartiradi (1 kredit = 1 so'm).

## Admin panel (`/admin`, faqat adminlar)
- 🤖 **AI provayderlar.** Gemini, DeepSeek, OpenAI, Groq va Anthropic'ni yoqib-o'chirish.
  Biri ishlamasa, keyingisiga o'tiladi.
- 💵 **Narxlar.** Har xizmat narxini o'zgartirish.
- 👥 **Foydalanuvchilar.** Ro'yxat va qidirish. Balansni qo'lda to'ldirish
  (to'lov tizimi ulanmagan: foydalanuvchi adminga yozadi).
- 🗂️ **Testlarni boshqarish.** Quiz testini fayldan qo'shish, AI bilan yaratish yoki o'chirish.
- 📣 **Majburiy obuna.** Quizdan oldin kanalga obunani tekshirish.
- 🛡️ **Adminlar.** Qo'shimcha admin qo'shish.
- 📨 **Reklama (broadcast).** Matn va havola tugmasi bilan xabarni hamma foydalanuvchiga yuborish (shablonlar bor).

## Ishga tushirish

**Tavsiya: Docker.** Batafsil qadamlar [DEPLOY.md](DEPLOY.md) da.
```bash
cp .env.example .env          # TELEGRAM_BOT_TOKEN, TELEGRAM_ADMIN_CHAT_ID, AI kalit(lar)
docker compose up -d --build
docker compose logs -f bot
```

**Docker'siz** (Python 3.12, `ffmpeg` 3D video uchun kerak):
```bash
pip install -r requirements.txt
python run.py
```

### Buyurtmachi beradigan ma'lumotlar (`.env`)
| O'zgaruvchi | Majburiy | Izoh |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | ha | @BotFather'dan |
| `TELEGRAM_ADMIN_CHAT_ID` | ha | egasining Telegram id'si (@userinfobot); bir nechtasi vergul bilan |
| `GEMINI_API_KEY` (va/yoki `DEEPSEEK_`, `OPENAI_`, `GROQ_`, `ANTHROPIC_`) | kamida bittasi | kalitsiz AI xizmatlari ishlamaydi (quiz ishlayveradi) |
| `TOPUP_CONTACT` | tavsiya | balans to'ldirish uchun kimga yozish kerakligi (`@username`) |
| `BRAND`, `WELCOME` | yo'q | bot nomi va salomlashish matni |
| `UNSPLASH_ACCESS_KEY`, `PEXELS_API_KEY` | yo'q | slayd rasmlari; bo'lmasa Wikipedia/Commons |
| `DATABASE_URL` | yo'q | Docker'da SQLite `data/` papkasida saqlanadi; Postgres ham ishlaydi |

`.env` hech qachon git'ga qo'yilmaydi (`.gitignore` da).

### Ma'lumotlar qayerda
- **Baza:** `data/buyurtma.db` (Docker volume).
- **Quiz'ga yuklangan testlar:** `tests/*.txt`, `tests/*.docx` (volume, git'ga tushmaydi).
- **Zaxira:** shu ikkalasini nusxalang.

## Tekshirilganlik holati (2026-12-11)

| Nima | Qanday tekshirildi | Holat |
|---|---|---|
| Avtomatik testlar | `python -m pytest tests` | 109 ta, hammasi o'tadi |
| Taqdimot: Oddiy, Pro (8 uslub), 3D | Keynote'da ochib ko'rildi; Pro generatsiya boshidan oxirigacha | ishlaydi |
| Taqdimot PowerPoint'da | — | **tekshirilmagan** (PowerPoint mavjud emas edi) |
| Hujjatlar, krosvord, infografika, quiz | Testlar va namuna fayllar | ishlaydi |
| Bot polling (test token `@chatboolt_bot`) | macOS'da ishga tushirildi, xabarlarni qabul qiladi | ishlaydi |
| Oxirgi o'zgarishlar Telegram'da qo'lda | — | **qisman** (oxirgi krosvord va quiz o'zgarishlari jonli sinalmagan) |
| Docker image | Shriftlar repoga qo'shildi, `ffmpeg` Dockerfile'da | **build sinalmagan** (Docker bu mashinada yo'q) |

## Tuzilish
- `run.py`: ishga tushirgich (long-polling).
- `bot/config.py`: `.env` sozlamalari.
- `bot/db.py`: baza.
- `bot/handler.py`: update'larni yo'naltirish.
- `bot/menu.py`: menyu.
- `bot/admin.py`: admin panel.
- `bot/pricing.py`: narxlar.
- `bot/ai.py`: ko'p provayderli AI, avtomatik zaxira.
- **Taqdimot:**
  - `slides.py`: kontent;
  - `pptx_build.py`, `pptx_v2.py`: chizish;
  - `artdirect.py`, `procover.py`, `prokit.py`: Professional;
  - `threed.py`, `canvas3d.py`: 3D;
  - `bundles.py`, `design_bundles.json`: dizaynlar.
- **Hujjatlar:**
  - `docs.py`, `docx_fmt.py`, `titul.py`;
  - `refs.py`: haqiqiy manbalar;
  - `acta_tex.py`: maqola `.tex`.
- `quiz.py`, `krosvord.py`, `infografika.py`, `gfx.py`: vositalar.
- `tests/`: avtomatik testlar va namuna decklar.
- `tools/deck_review/`: dizaynni ko'zdan kechirish skriptlari (ishlab chiquvchi uchun).

## Keyingi qadamlar (ixtiyoriy)
- **To'lov tizimi.** Hozir balansni admin qo'lda to'ldiradi; Click yoki Payme ulanmagan.
- **Quiz testlari.** Ularni `tests/` dan `data/quiz_tests/` ga ko'chirish (migratsiya bilan).
- **Taqdimotlar.** Raqamli ko'rsatkichlardan diagramma va bo'lim ajratuvchi slaydlar qo'shish.
- **Bitta jarayon cheklovi.** Bot bitta jarayonda ishlaydi, chunki quiz holati xotirada.
  Bir vaqtda ikki nusxa ishga tushirilmasin.
