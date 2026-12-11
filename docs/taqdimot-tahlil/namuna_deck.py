"""Build one realistic deck in two looks (a static bundle and a Pro direction) for review."""
import sys, json, pathlib
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
from bot import pptx_build, artdirect, bundles  # noqa: E402

T = lambda text, role="body": {"type": "text", "role": role, "text": text}
deck = {"title": "Raqamli iqtisodiyot: O'zbekiston tajribasi", "slides": [
    {"layout": "title", "elements": [T("Raqamli iqtisodiyot: O'zbekiston tajribasi", "title"),
                                    T("Iqtisodiyot fakulteti · Kurs ishi himoyasi", "subtitle"),
                                    T("Asosiy tushunchalar\nDavlat siyosati\nNatijalar", "agenda")]},
    {"layout": "bento_cards", "elements": [T("Raqamli iqtisodiyotning to'rt ustuni", "title"),
        {"type": "card", "card_title": "Infratuzilma", "card_body": "Keng polosali internet, ma'lumot markazlari va 5G tarmoqlari."},
        {"type": "card", "card_title": "Davlat xizmatlari", "card_body": "my.gov.uz orqali 600 dan ortiq interaktiv xizmat."},
        {"type": "card", "card_title": "Raqamli to'lovlar", "card_body": "Click, Payme va Uzum kabi tizimlar naqdsiz aylanmani oshirdi."},
        {"type": "card", "card_title": "IT eksport", "card_body": "IT Park rezidentlari xorijiy bozorlarga xizmat ko'rsatmoqda."}]},
    {"layout": "stat_grid", "elements": [T("Asosiy ko'rsatkichlar", "title"),
        {"type": "stat", "stat_val": "1 400+", "stat_lbl": "IT Park rezidentlari", "is_estimate": True},
        {"type": "stat", "stat_val": "76%", "stat_lbl": "internetdan foydalanuvchi aholi", "is_estimate": True},
        {"type": "stat", "stat_val": "600+", "stat_lbl": "interaktiv davlat xizmati", "is_estimate": True}]},
    {"layout": "flowchart", "elements": [T("Raqamlashtirish bosqichlari", "title"),
        {"type": "step", "step_num": 1, "step_title": "Strategiya", "step_desc": "«Raqamli O'zbekiston — 2030» qabul qilindi."},
        {"type": "step", "step_num": 2, "step_title": "Infratuzilma", "step_desc": "Optik tolali tarmoq qishloqlargacha kengaydi."},
        {"type": "step", "step_num": 3, "step_title": "Xizmatlar", "step_desc": "Davlat xizmatlari onlayn shaklga o'tdi."},
        {"type": "step", "step_num": 4, "step_title": "Eksport", "step_desc": "IT xizmatlar eksporti yo'lga qo'yildi."}]},
    {"layout": "comparison_table", "elements": [T("An'anaviy va raqamli iqtisodiyot", "title"),
        {"type": "table", "columns": ["Mezon", "An'anaviy", "Raqamli"],
         "rows": [["To'lov", "Naqd pul", "Onlayn, QR"], ["Xizmat", "Navbat, qog'oz", "24/7 onlayn"],
                  ["Bozor", "Mahalliy", "Global"], ["Ma'lumot", "Arxiv", "Bulutli tahlil"]]}]},
    {"layout": "timeline", "elements": [T("Muhim sanalar", "title"),
        {"type": "event", "date": "2017", "title": "Elektron hukumat", "desc": "Yagona portal ishga tushdi."},
        {"type": "event", "date": "2019", "title": "IT Park", "desc": "Soliq imtiyozlari joriy etildi."},
        {"type": "event", "date": "2020", "title": "Strategiya", "desc": "«Raqamli O'zbekiston — 2030»."},
        {"type": "event", "date": "2023", "title": "One Million Coders", "desc": "Dasturchilar tayyorlash dasturi."}]},
    {"layout": "two_column", "elements": [T("Imkoniyatlar va xavflar", "title"),
        {"type": "card", "column": "left", "card_title": "Imkoniyatlar", "card_body": "Yangi ish o'rinlari, eksport, xizmatlar shaffofligi va korrupsiyaning kamayishi."},
        {"type": "card", "column": "right", "card_title": "Xavflar", "card_body": "Kiberxavfsizlik, raqamli tengsizlik va malakali kadrlar tanqisligi."}]},
    {"layout": "quote", "elements": [T("Iqtibos", "title"),
        {"type": "quote", "text": "Raqamli iqtisodiyot — bu texnologiya emas, balki boshqaruv madaniyatining o'zgarishi.", "author": "Muallif fikri"}]},
    {"layout": "closing", "elements": [T("Xulosa", "title"),
        T("Raqamlashtirish iqtisodiy o'sishning yangi manbai bo'ldi.\nInfratuzilma va kadrlar asosiy omil.\nKeyingi qadam — sun'iy intellekt va ma'lumotlar iqtisodiyoti.")]},
]}

out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
print("bundles:", bundles.ids()[:30])
static_id = bundles.match(deck["title"], 1)[0]
(out / "oddiy_static.pptx").write_bytes(pptx_build.build(deck, static_id))
print("static bundle:", static_id)
for d in ("consulting", "editorial", "lab"):
    spec = artdirect.sample_spec(d)
    (out / f"pro_{d}.pptx").write_bytes(pptx_build.build(deck, spec.bundle_id))
    print("pro:", d, spec.bundle_id)
