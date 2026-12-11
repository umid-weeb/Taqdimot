# Taqdimotni yaxshilash rejasi (buyurtma bot)

Sana: 2026-12-11. Talab: taqdimotni noldan qayta qurmasdan, borini takomillashtirish. Asosiy yo'nalish — **Oddiy va Professional bir-biridan aniq farq qilsin, Professional sezilarli darajada chiroyliroq bo'lsin**, va bu ish bir martalik emas, takrorlanadigan sikl bo'lsin.

Dalillar: bitta namunaviy deck (`docs/taqdimot-tahlil/namuna_deck.py`, 9 slayd, barcha layoutlar) hozirgi kod bilan yig'ildi va Keynote'da rasmga aylantirildi:
- `docs/taqdimot-tahlil/oddiy-hozir.jpg` — statik dizayn (mavzu bo'yicha avtomatik tanlangan: `kod`)
- `docs/taqdimot-tahlil/professional-hozir.jpg` — Professional, «Konsalting» yo'nalishi

---

## 1. Hozirgi holat — nima uchun ikkalasi bir xil

| # | Muammo | Qayerda | Dalil |
|---|---|---|---|
| 1 | **Oddiy ham AI art-direktordan o'tadi.** `_ARTDIRECT_KEYS = ("slides:taqdimot", "slides:pro")` — ikkala tarif bir xil 8 uslubli karuselni ko'rsatadi va bir xil yo'l bilan quriladi. `tier="pro"` faqat matnga (prompt + kuchli model) ta'sir qiladi. | `bot/handler.py:480`, `:605–613` | Buyurtmachi aytgani: «ikkalasida ham bir xil designlar» |
| 2 | **Ichki slaydlar hamma dizaynda bir xil skelet.** Faqat ranglar va muqova o'zgaradi; kartalar, raqamlar, jadval, timeline geometriyasi aynan bir xil. Professional muqovasi farqli, lekin 2-slayddan boshlab farq yo'qoladi. | `bot/pptx_v2.py` (`cards_grid`, `stat_grid`, `two_column`, …) | Ikki rasmni yonma-yon solishtiring: 2–9 slaydlar bir xil |
| 3 | **Matn kichik, qutilar bo'sh.** Karta matni ~12 pt, qutining 70–80 %i bo'sh (ayniqsa «Imkoniyatlar va xavflar», raqamlar kartalari). Layout kontent hajmiga moslashmaydi. | `two_column`, `stat_grid`, `cards_grid` | `professional-hozir.jpg`, 3- va 7-slayd |
| 4 | **Statik dizayn mavzuga noto'g'ri tushadi.** «Raqamli iqtisodiyot» → `kod` (dasturlash, qorong'i yashil), `bozor` emas. | `bot/bundles.py` `match()` kalit so'zlari | `oddiy-hozir.jpg` |
| 5 | **Yakuniy va iqtibos slaydlari zaif.** Xulosada chap yarmi bo'sh, «Rahmat»/savollar yo'q; iqtibosda «IQTIBOS» yorlig'i ortiqcha. | `closing_slide`, `quote_slide` | 8- va 9-slayd |
| 6 | **Raqamlar grafikka aylanmaydi**, jadval bezaksiz, bo'lim ajratuvchi slaydlar yo'q — 12+ slaydli deck monoton. | `layout_of`, `table` | — |

Xulosa: farq va sifatning asosiy qismi **ichki slaydlar kompozitsiyasida**. Ranglar va muqovani almashtirish yetarli emas.

---

## 2. Uch yo'l

### 1-yo'l — Tezkor (1–2 kun)
- Oddiy tarifni yana **26 ta statik dizayn**ga qaytarish (`_ARTDIRECT_KEYS` dan `slides:taqdimot` chiqadi). Karuselda Oddiy va Professional darhol farq qiladi.
- Umumiy sifat tuzatishlari (ikkala tarifga): matn o'lchamini qutiga moslash, bo'sh qutilarni kontentga qarab qisqartirish, stat yorlig'ini kattalashtirish, yakuniy slaydga «Rahmat / Savollar», `bozor`/`kod` kalit so'zlarini tuzatish.
- **+** Tez, xavf past. **−** Professional ichki slaydlari baribir Oddiydagi skelet; «ancha yaxshiroq» talabi to'liq bajarilmaydi.

### 2-yo'l — Optimal (tavsiya etiladi, ~1–1,5 hafta, bosqichma-bosqich)
1-yo'l + **Professional uchun alohida ichki slayd to'plami** (mavjud `pptx_v2` ustiga, yangi dvigatel emas):
- **Har yo'nalishga o'z kompozitsiyasi** (`design` genlariga yangi «layout kit» kaliti). Masalan:
  - *Konsalting*: action-title (sarlavha = xulosa), pastda «so what» chizig'i, manba izohi, raqamlardan native grafik.
  - *Editorial*: katta raqamli bo'lim ochuvchi slaydlar, pull-quote, 2–3 ustunli matn panjarasi.
  - *Laboratoriya*: qorong'i blueprint panjara, mono yorliqlar, diagramma ramkalari.
- **Professionalga xos slayd turlari:** bo'lim ajratuvchi, to'liq ekranli foto + matn (hero), stat → native bar/donut grafik, kun tartibi bo'yicha progress ko'rsatkichi, kuchli yakun (asosiy 3 xulosa + savollar).
- **Kontentga moslashuvchi o'lcham:** matn hajmiga qarab shrift va karta balandligi tanlanadi (bo'sh qutilar yo'q, toshib chiqish yo'q).
- **Karusel:** Professional uslubi faqat muqova emas, 3 ta ichki slayd (muqova + kartalar + raqamlar) lentasi bilan ko'rsatiladi — mijoz farqni tanlashdan oldin ko'radi.
- Bosqichlar: avval 3 yo'nalish (konsalting, editorial, laboratoriya), keyin qolgan 5 tasi.
- **+** Buyurtmachi talabini to'liq qoplaydi, mavjud kodni saqlaydi, har bosqich alohida tekshiriladi. **−** Ko'proq ish; har yangi kompozitsiyani PowerPoint va Keynote'da tekshirish kerak.

### 3-yo'l — Maksimal
2-yo'l + **avtomatik vizual sifat nazorati va fikr-mulohaza sikli**:
- Har deck yig'ilgach serverda render (LibreOffice/Docker) va avtomatik tekshiruv: toshib chiqish, minimal shrift, bo'sh joy ulushi, kontrast. Muammoli slayd boshqa layoutga o'tkaziladi.
- AI «art-tanqidchi»: render rasmiga qarab har slaydni baholaydi va zaiflarini qayta tuzdiradi.
- Botda baho (1–5) va «shu slaydni qayta yasash» tugmasi; past baholar tahlilga tushadi.
- **+** Sifat o'z-o'zidan o'sadi. **−** CPU va AI xarajati sezilarli oshadi (har deck +10–30 s, +1–2 AI chaqiruvi), murakkab infratuzilma.

**Tavsiya: 2-yo'l.** Talabni to'liq yopadi, «noldan emas, borini yaxshilash» shartiga mos, xarajat deyarli o'zgarmaydi (kompozitsiya kodi lokal, AI chaqiruvlari soni o'sha). 3-yo'ldagi avtomatik render-tekshiruvning **yengil varianti** (quyidagi sikl) 2-yo'lga qo'shiladi.

---

## 3. «Yana va yana» — doimiy takomillashtirish sikli

Har iteratsiya bir xil tartibda (yarim kun – 1 kun):
1. **Oltin to'plam:** 10 ta haqiqiy mavzu (tarix, iqtisod, tibbiyot, IT, ekologiya, huquq, pedagogika, adabiyot, biznes, kimyo) × 2 tarif — bir xil buyruq bilan yig'iladi va Keynote'da rasmga aylanadi (`namuna_deck.py` kengaytiriladi).
2. **Baholash:** har slayd 4 mezon bo'yicha — o'qilishi (shrift, kontrast), joy (bo'sh/toshgan), ierarxiya (bir qarashda asosiy fikr), farq (Professional Oddiydan aniq yaxshiroqmi).
3. **Eng yomon 3 ta muammo** tanlanadi va tuzatiladi; boshqasiga tegilmaydi.
4. **Oldin/keyin** rasm lentasi saqlanadi (`docs/taqdimot-tahlil/iter-NN/`), egasiga ko'rsatiladi.
5. Buyurtmachining yangi izohlari keyingi iteratsiyaning birinchi bandi bo'ladi.

---

## 4. 2-yo'l bo'yicha bosqichlar

| Bosqich | Ish | Tayyor deganda |
|---|---|---|
| 0 | Oltin to'plam va render skripti | 10 mavzu × 2 tarif bitta buyruq bilan rasmga chiqadi |
| 1 | Oddiy → statik dizaynlar; bundle kalit so'zlari tuzatiladi | Karuselda ikki tarif har xil; «Raqamli iqtisodiyot» → mos dizayn |
| 2 | Umumiy sifat: moslashuvchi shrift/karta, yakuniy va iqtibos slaydlari | Oltin to'plamda bo'sh quti va toshgan matn yo'q |
| 3 | Professional layout kit: konsalting, editorial, laboratoriya | Shu 3 yo'nalishda ichki slaydlar Oddiydan ko'rinib turadigan darajada farq qiladi |
| 4 | Pro slayd turlari: bo'lim ajratuvchi, hero foto, stat → grafik, progress | Har Pro deckda kamida 3 xil kompozitsiya, raqam bo'lsa grafik |
| 5 | Karusel: ichki slaydlar lentasi | Tanlash ekranida 3 slaydlik namuna |
| 6 | Qolgan 5 yo'nalish | 8 yo'nalishning hammasi o'z kompozitsiyasida |

Har bosqich oxirida: oltin to'plam qayta yig'iladi, PowerPoint va Keynote'da ochiladi, egasiga oldin/keyin ko'rsatiladi, keyin deploy (egasi tasdig'i bilan).

---

## 5. Holat — 1-iteratsiya (2026-12-11, 2-yo'l tasdiqlangan)

| Bosqich | Holat | Nima qilindi |
|---|---|---|
| 0 | ✅ | `tools/deck_review/`: `make_fixtures.py` (haqiqiy AI deck'lar → `tests/decks/*.json`, 3 Oddiy + 3 Professional), `golden.py` (fixture'lar + min/max stress deck'lar × Oddiy va 8 uslub), `render.py` (Keynote → PNG + kontakt varag'i) |
| 1 | ✅ | `handler._ARTDIRECT_KEYS = ("slides:pro",)` — Oddiy yana 26 statik dizaynda. `design_bundles.json`: «raqamli iqtisod…» → `bozor`, «raqamli/masofaviy ta'lim» → `ustoz` |
| 2 | ✅ | `pptx_v2`: `fit()`/`text_h()` — kartalar, raqamlar, ustunlar, bosqichlar kontentga moslashadi (bo'sh quti ham, toshgan matn ham yo'q); iqtibosda «Iqtibos» yorlig'i yo'q; oxirgi slaydda «Rahmat / savollar», matndagi takror «rahmat» olib tashlanadi |
| 3 | ✅ (3 oila) | `bot/prokit.py`: consulting (swiss), editorial (journal, museum, organic), lab (cinematic) kompozitsiyalari; xato bo'lsa slayd klassik layoutga qaytadi |
| 4 | qisman | Faqat sarlavhali slayd → «statement»; foizlar → progress chizig'i; bo'lim ajratuvchi va grafik — keyingi iteratsiya |
| 5 | ✅ | `bot/assets/previews/pro-*.jpg` — muqova + 3 ichki slayd (`tools/deck_review/pro_previews.py`) |
| 6 | keyingi | swiss/journal/museum/organic/cinematic hozir eng yaqin oilaning grammatikasida; o'z kompozitsiyasi keyingi iteratsiyada |

Qo'shimcha topilgan xato (tuzatildi): Professional formatter slaydlarni 4 tadan yozgani uchun o'rtada ikkinchi muqova va «E'tiboringiz uchun rahmat» slaydi chiqardi. `slides._position()` har bo'lakka o'rnini aytadi, `slides.fix_positions()` himoya qatlami.

Tekshiruv: Keynote'da render (`docs/taqdimot-tahlil/iter-01/`), `tests/test_prokit.py` (8 deck × 8 uslub, slayd chegarasidan chiqmaslik, kit xatosida klassikka qaytish). **PowerPoint'da hali ochib ko'rilmagan.**

Keyingi iteratsiya uchun nomzodlar: kartalarda qisqa matn uchun yanada kattaroq shrift; o'rtadagi bo'lim ajratuvchi slaydlar; solishtirsa bo'ladigan raqamlardan native grafik; qolgan 5 uslubga o'z kompozitsiyasi.

## 6. Holat — 2-iteratsiya (2026-12-11)

6-bosqich bajarildi: Professional'ning 8 uslubidan har biri o'z ichki slayd kompozitsiyasiga ega (`bot/prokit.py`, `KIT_OF` har uslubni o'z kitiga bog'laydi).

| Uslub | Ichki slaydlar grammatikasi |
|---|---|
| Shveytsariya grid | qalin qora chiziqlar, katta indeks raqami, qutisiz modul to'r, bitta modul aksent rangda; taqqoslash — qora/oq yarmlar |
| Ilmiy jurnal | «2.» bo'lim raqami, «2.1» kichik bo'limlar, ko'rsatkichlar ilmiy jadval (booktabs) ko'rinishida, metod — doirali vertikal oqim |
| Muzey katalogi | markazlashgan serif, rim raqamlari, qo'sh ramkali eksponat yorliqlari, bezak chiziq-nuqta |
| Tabiiy materiallar | yumaloq yuzalar, doira-nishonlar, raqamlar doira ichida, to'yinib boruvchi bosqich kartalari |
| Kinematik | kino kadri polosalari, plakat-panellar, markazlashgan katta raqamlar, kinolenta bosqichlar |

Qo'shimcha: sarlavha + bitta qisqa jumladan iborat slayd endi «statement» (katta fikr + izoh), kichik yolg'iz satr emas.
Tekshiruv: Keynote'da haqiqiy deck, stress-max va rasmli deck × 5 yangi uslub (`docs/taqdimot-tahlil/iter-02/`); karusel namunalari qayta yaratildi. PowerPoint'da hali ochib ko'rilmagan.
Keyingi nomzodlar: solishtiriladigan raqamlardan native grafik; o'rtadagi bo'lim ajratuvchi slaydlar.
