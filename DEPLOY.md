# Buyurtma bot — AWS'ga joylashtirish

Bot — kichik long-polling jarayoni (sayt yo'q, port ochish shart emas). Docker bo'lgan
har qanday serverda ishlaydi. Token `.env`da qoladi, git'ga/image'ga tushmaydi.

## A yo'l — mavjud serverda (tez, alohida konteyner)
OsonSlayd serveriga kiring va alohida papkada ishga tushiring (OsonSlayd'ga tegmaydi):

```bash
cd ~
git clone https://github.com/umid-weeb/Taqdimot.git
cd Taqdimot
cat > .env <<'ENV'
TELEGRAM_BOT_TOKEN=<BOT_TOKENINGIZNI_SHU_YERGA>
TELEGRAM_ADMIN_CHAT_ID=<SIZNING_TELEGRAM_ID>
TELEGRAM_MODE=polling
BRAND=Buyurtma Bot
ENV
# ⚠️ <...> larni haqiqiy qiymat bilan to'ldiring. Bu fayl hech qachon git'ga qo'yilmasin.
docker compose up -d --build
```

Loglar:  `docker compose logs -f bot`
To'xtatish: `docker compose down`

## B yo'l — yangi alohida EC2 (to'liq mustaqil)
1. AWS console → EC2 → Launch instance: Ubuntu 24.04, `t3.micro` (yoki `t4g.small`),
   8–10 GB disk. Xavfsizlik guruhi: faqat 22 (SSH) kirish — boshqa port shart emas.
2. SSH bilan kiring va Docker o'rnating:
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker ubuntu && newgrp docker
   ```
3. Yuqoridagi **A yo'l**dagi `git clone … docker compose up` qadamlarini bajaring.

## O'chirish (buyurtmachiga topshirgach)
- A yo'l (mavjud server):
  ```bash
  cd ~/Taqdimot && docker compose down && cd ~ && rm -rf Taqdimot
  ```
- B yo'l (alohida EC2): AWS console → EC2 → instance'ni **Terminate**. Hammasi o'chadi.

## Haqiqiy botga o'tkazish
`.env` dagi `TELEGRAM_BOT_TOKEN` ni buyurtmachining tokeniga, `TELEGRAM_ADMIN_CHAT_ID`
ni buyurtmachining Telegram id'siga o'zgartirib, `docker compose up -d --build` ni qayta bosing.
AI kalitlarini (`GEMINI_API_KEY`, …) `.env`ga qo'shsangiz, admin paneldan yoqasiz.
