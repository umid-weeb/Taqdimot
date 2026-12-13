"""Taqdimot generatsiyasi — OsonSlayd orchestrator oqimining yengil varianti.

Bosqichlar (Celery/Redis/DB'siz, bot ichida async):
  1. planner  : mavzu -> reja (title, subtitle, sections[] + image_query) JSON
  2. formatter: reja -> Slide Schema v2 slaydlar (pptx_v2 o'qiydigan elementlar)
  3. normalize: sxemaga moslash (deterministik, LLM'siz)
  4. rasm boyitish: mavzuga mos foto (Wikipedia/Commons/stock) slaydlarga ulanadi
  -> keyin pptx_build.build(deck, bundle_id) chiroyli dizaynli .pptx chiqaradi.

Slayd sxemasi OsonSlayd `pptx_v2.parse` o'qiydigan ko'rinishda:
  deck  = {title, slides:[{layout, elements:[element]}]}
  element: text(role), card, step, stat, table, quote, event, image(role)
"""
from __future__ import annotations

import asyncio
import logging
import re

from . import ai, images

log = logging.getLogger("buyurtma.slides")

# pptx_v2 taniydigan layoutlar (schema.ts resolveLayout bilan bir xil).
LAYOUTS = {"title", "bento_cards", "two_column", "stat_grid", "flowchart",
           "comparison_table", "quote", "image_showcase", "timeline", "closing"}

# Eski chegara (har ikkinchi slayd, 5 tagacha) olib tashlandi: endi har kontent slaydida rasm bor.
MAX_PHOTOS = 20

_PLANNER_SYS = (
    "Siz tajribali taqdimot arxitektorisiz. Berilgan mavzu bo'yicha ilmiy-mantiqiy, "
    "hikoya izchilligiga ega reja tuzasiz. Har bir bo'lim bitta slaydga aylanadi. "
    "Faqat haqiqiy JSON qaytaring."
)


def _planner_user(topic: str, n: int, lang: str, extra: str) -> str:
    return (
        f"MAVZU: {topic}\n"
        f"TIL: {lang} (butun reja shu tilda, lekin image_query HAR DOIM inglizcha)\n"
        f"SLAYDLAR SONI: aniq {n} ta (1-chi — sarlavha, oxirgi — xulosa)\n"
        f"{('QO‘SHIMCHA KO‘RSATMA: ' + extra) if extra else ''}\n\n"
        "Quyidagi JSON ni qaytaring:\n"
        '{"title": "<taqdimot sarlavhasi>", '
        '"subtitle": "<qisqa izoh yoki soha>", '
        '"topic_en": "<mavzuning inglizcha nomi, rasm qidirish uchun>", '
        '"sections": [{"heading": "<slayd sarlavhasi>", '
        '"intent": "title|content|stats|compare|steps|timeline|quote|closing", '
        '"key_points": ["<aniq fikr: fakt, sabab yoki misol bilan>", ...], '
        '"image_query": "<shu slayd uchun inglizcha rasm qidiruv iborasi yoki bo\'sh>"}]}\n'
        f"Aniq {n} ta section; har bo'limda 4-5 ta key_points. Yolg'on statistika kiritmang. image_query aniq va inglizcha bo'lsin."
    )


_FORMATTER_SYS = (
    "Siz taqdimot dizayneri sisiz. Reja bo'limini chiroyli, aniq Slide Schema v2 slaydga aylantirasiz. "
    "Har slayd mazmunga boy bo'lsin: 3-4 karta yoki band, har card_body 2-3 to'liq jumla (25-45 so'z) — "
    "aniq fakt, sabab-oqibat, misol yoki izoh bilan; umumiy, suvli gaplar va takror yo'q. "
    "Faqat haqiqiy JSON qaytaring."
)


def _position(start: int, count: int, total: int) -> str:
    """Formatter bo'limlarni bo'laklab oladi; har bo'lak o'zini «butun taqdimot» deb o'ylamasin —
    aks holda o'rtada ikkinchi muqova (title) va «Rahmat» (closing) slaydi chiqadi."""
    first, last = start + 1, start + count
    rules = [f"Bu bo'limlar butun taqdimotning {first}–{last}-slaydlari (jami {total} ta)."]
    rules.append("title layout faqat 1-slayd uchun." if first == 1 else
                 "Bu bo'lakda title (muqova) layout ISHLATMANG — muqova allaqachon bor.")
    rules.append("closing faqat eng oxirgi slayd uchun." if last == total else
                 "Bu bo'lakda closing layout va «e'tiboringiz uchun rahmat» ISHLATMANG — taqdimot davom etadi.")
    return "POZITSIYA: " + " ".join(rules) + "\n"


def _formatter_user(title: str, lang: str, sections: list[dict], position: str = "") -> str:
    import json as _j
    sect_json = _j.dumps(sections, ensure_ascii=False)
    return (
        f"TAQDIMOT: {title}\nTIL: {lang}\n{position}"
        f"BO‘LIMLAR (shu tartibda, har biri 1 slayd):\n{sect_json}\n\n"
        "Har bo'lim uchun bitta slayd obyekti. JSON: "
        '{"slides": [{"layout": "<layout>", "elements": [<element>, ...]}]}\n\n'
        "LAYOUT (intent ga qarab tanlang):\n"
        "- title (1-slayd): text(role=title), text(role=subtitle)\n"
        "- bento_cards (content): text(role=title) + 3-4 card(card_title,card_body)\n"
        "- two_column (compare): text(role=title) + card(card_title,card_body,column=left|right) lar\n"
        "- stat_grid (stats): text(role=title) + 2-4 stat(stat_val,stat_lbl)\n"
        "- flowchart (steps): text(role=title) + 2-5 step(step_num,step_title,step_desc)\n"
        "- comparison_table (compare): text(role=title) + table(columns,rows)\n"
        "- timeline (timeline): text(role=title) + 2-5 event(date,title,desc)\n"
        "- quote: quote(text,author)\n"
        "- image_showcase (content+rasm): text(role=title) + 3 card(card_title,card_body)\n"
        "- closing (oxirgi): text(role=title), text(role=body)\n\n"
        "Element shakllari:\n"
        '{"type":"text","role":"title|subtitle|body","text":"..."}\n'
        '{"type":"card","card_title":"...","card_body":"...","column":"left|right"}\n'
        '{"type":"step","step_num":1,"step_title":"...","step_desc":"..."}\n'
        '{"type":"stat","stat_val":"42%","stat_lbl":"..."}\n'
        '{"type":"event","date":"1991","title":"...","desc":"..."}\n'
        '{"type":"table","columns":["A","B"],"rows":[["1","2"]]}\n'
        '{"type":"quote","text":"...","author":"..."}\n'
        "Rasm qo'shmang — rasmlarni tizim o'zi qo'yadi. 1-slayd title, oxirgisi closing. "
        "Content slaydlar uchun image_showcase ni afzal ko'ring. Yolg'on raqam ishlatmang."
    )


# ===================== Professional daraja (konsalting-grade) =====================
_PRO_PLANNER_SYS = (
    "Siz McKinsey/BCG darajasidagi strategiya konsultanti va taqdimot arxitektorisiz. "
    "Barbara Minto 'Pyramid Principle' bo'yicha ishlaysiz: butun taqdimot bitta asosiy "
    "xulosaga xizmat qiladi, har bo'lim — MUSTAQIL, to'liq fikr beradigan 'action title' "
    "(ya'ni sarlavha — xulosa gap, 'Bozor 3 omil tufayli o'smoqda' kabi, 'Bozor haqida' kabi EMAS). "
    "Hikoya chizig'i: kontekst → muammo/imkoniyat → tahlil → yechim → tavsiyalar. "
    "MECE (bir-birini takrorlamaydigan, to'liq qamrab oladigan) struktura. Chuqur, aniq, "
    "ma'lumotga asoslangan — umumiy gaplar emas. Yolg'on raqam IXTIRO QILMANG. Faqat haqiqiy JSON."
)


def _pro_planner_user(topic: str, n: int, lang: str, extra: str) -> str:
    return (
        f"MAVZU: {topic}\n"
        f"TIL: {lang} (butun reja shu tilda; image_query HAR DOIM inglizcha)\n"
        f"SLAYDLAR SONI: aniq {n} ta\n"
        f"{('QO‘SHIMCHA KO‘RSATMA: ' + extra) if extra else ''}\n\n"
        "STRUKTURA (konsalting oqimi):\n"
        "  1-slayd: title (muqova)\n"
        "  2-slayd: executive summary — asosiy xulosa va 3 ta tayanch fikr\n"
        "  o'rta slaydlar: tahlil — har biri bitta action-title + dalillar (raqam/misol/taqqoslash)\n"
        "  oxirgidan oldin: tavsiyalar / keyingi qadamlar\n"
        "  oxirgi: closing — asosiy xabarni mustahkamlovchi yakun\n\n"
        "Har bo'lim uchun JSON:\n"
        '{"heading": "<ACTION TITLE — to\'liq xulosa gap>", '
        '"key_message": "<shu slaydning bitta asosiy xabari>", '
        '"intent": "title|summary|content|stats|compare|steps|timeline|recommend|closing", '
        '"key_points": ["<aniq, dalilli fikr>", "..."], '
        '"evidence": ["<raqam yoki aniq misol, FAQAT haqiqiy>", "..."], '
        '"speaker_notes": "<ma\'ruzachi shu slaydda aytadigan 2-3 gap>", '
        '"image_query": "<inglizcha rasm iborasi yoki bo\'sh>"}\n\n'
        "Natija JSON: "
        '{"title":"<taqdimot nomi>","subtitle":"<soha/kontekst>","topic_en":"<inglizcha nom>",'
        '"sections":[<yuqoridagi obyekt> ...]}\n'
        f"Aniq {n} ta section. Har heading — action title. Yolg'on statistika YO'Q."
    )


_PRO_FORMATTER_SYS = (
    "Siz konsalting darajasidagi taqdimot dizayneri sisiz. Har bo'limni aniq, ta'sirli, "
    "vizual boy Slide Schema v2 slaydga aylantirasiz. Qoidalar: (1) sarlavha — action title "
    "(xulosa gap); (2) oddiy bullet o'rniga tuzilgan layoutlarni afzal ko'ring (stat_grid, "
    "comparison_table, flowchart, timeline, two_column); (3) matn zich va mazmunli — har karta 2-3 jumla, aniq dalil bilan; (4) har slaydga "
    "'notes' — ma'ruzachi izohi. Faqat haqiqiy JSON."
)


def _pro_formatter_user(title: str, lang: str, sections: list[dict], position: str = "") -> str:
    import json as _j
    sect_json = _j.dumps(sections, ensure_ascii=False)
    return (
        f"TAQDIMOT: {title}\nTIL: {lang}\n{position}"
        f"BO‘LIMLAR (shu tartibda, har biri 1 slayd):\n{sect_json}\n\n"
        "Har bo'lim uchun bitta slayd obyekti. JSON: "
        '{"slides": [{"layout":"<layout>","elements":[<element>...],"notes":"<ma\'ruzachi izohi>"}]}\n\n'
        "LAYOUT (intent/kontentga qarab — xilma-xil tanlang, bento_cards ni haddan ko'p ishlatmang):\n"
        "- title (1-slayd): text(role=title) + text(role=subtitle)\n"
        "- stat_grid (summary/stats): text(role=title) + 2-4 stat(stat_val,stat_lbl) — raqamlar bor joyda\n"
        "- comparison_table (compare): text(role=title) + table(columns,rows)\n"
        "- two_column (compare/qarshi): text(role=title) + card(...,column=left|right)\n"
        "- flowchart (steps/jarayon): text(role=title) + 2-5 step(step_num,step_title,step_desc)\n"
        "- timeline (vaqt/bosqich): text(role=title) + 2-5 event(date,title,desc)\n"
        "- bento_cards (content): text(role=title) + 3-4 card(card_title,card_body)\n"
        "- image_showcase (content+rasm): text(role=title) + 3 card(card_title,card_body)\n"
        "- quote: quote(text,author)\n"
        "- closing (oxirgi): text(role=title) + text(role=body)\n\n"
        "Element shakllari:\n"
        '{"type":"text","role":"title|subtitle|body","text":"..."}\n'
        '{"type":"card","card_title":"...","card_body":"...","column":"left|right"}\n'
        '{"type":"step","step_num":1,"step_title":"...","step_desc":"..."}\n'
        '{"type":"stat","stat_val":"42%","stat_lbl":"..."}\n'
        '{"type":"event","date":"1991","title":"...","desc":"..."}\n'
        '{"type":"table","columns":["A","B"],"rows":[["1","2"]]}\n'
        '{"type":"quote","text":"...","author":"..."}\n'
        "Sarlavha HAR DOIM action title. Rasm qo'shmang (tizim o'zi qo'yadi). 1-slayd title, oxirgi closing. "
        "Har slaydga qisqa 'notes'. Yolg'on raqam ishlatmang."
    )


# --------------------------- normalize (deterministik) ---------------------------
def _as_list(v) -> list:
    return v if isinstance(v, list) else ([] if v is None else [v])


def _s(v, n: int) -> str:
    return str(v).strip()[:n] if v is not None else ""


def _norm_element(el: dict) -> dict | None:
    if not isinstance(el, dict):
        return None
    t = str(el.get("type", "")).lower()
    if t == "text":
        txt = _s(el.get("text"), 1200)
        if not txt:
            return None
        role = el.get("role", "body")
        return {"type": "text", "role": role if role in ("title", "subtitle", "body", "agenda") else "body", "text": txt}
    if t in ("bullet", "list"):
        items = [str(x).strip() for x in _as_list(el.get("items")) if str(x).strip()]
        return {"type": "text", "role": "body", "text": "\n".join(items[:8])} if items else None
    if t == "step":
        title = _s(el.get("step_title") or el.get("text"), 120)
        if not title:
            return None
        return {"type": "step", "step_num": el.get("step_num") or 0, "step_title": title,
                "step_desc": _s(el.get("step_desc"), 300)}
    if t == "card":
        title = _s(el.get("card_title"), 120)
        body = _s(el.get("card_body") or el.get("text"), 400)
        if not (title or body):
            return None
        out = {"type": "card", "card_title": title, "card_body": body}
        if el.get("column") in ("left", "right"):
            out["column"] = el["column"]
        return out
    if t == "stat":
        val = _s(el.get("stat_val"), 40)
        return {"type": "stat", "stat_val": val, "stat_lbl": _s(el.get("stat_lbl"), 120)} if val else None
    if t == "event":
        title = _s(el.get("title"), 120)
        return {"type": "event", "date": _s(el.get("date"), 16), "title": title,
                "desc": _s(el.get("desc"), 300)} if title else None
    if t == "table":
        cols = [_s(c, 40) for c in _as_list(el.get("columns"))]
        rows = [[_s(c, 80) for c in _as_list(r)] for r in _as_list(el.get("rows"))]
        return {"type": "table", "columns": cols, "rows": rows} if cols else None
    if t == "quote":
        txt = _s(el.get("text"), 400)
        return {"type": "quote", "text": txt, "author": _s(el.get("author"), 80)} if txt else None
    return None


def normalize_deck(raw: dict, title: str) -> dict:
    slides_out: list[dict] = []
    for s in _as_list(raw.get("slides")):
        if not isinstance(s, dict):
            continue
        layout = str(s.get("layout", "bento_cards")).lower()
        if layout not in LAYOUTS:
            layout = "bento_cards"
        els = [e for e in (_norm_element(x) for x in _as_list(s.get("elements"))) if e]
        if not els:
            continue
        out = {"layout": layout, "elements": els}
        notes = _s(s.get("notes") or s.get("speaker_notes"), 1600)
        if notes:
            out["notes"] = notes
        slides_out.append(out)
    return {"title": title or raw.get("title") or "Taqdimot", "slides": slides_out}


_THANKS_TITLE = re.compile(r"^\s*(e['ʼ‘’`]?tiboringiz uchun (katta )?rahmat|rahmat|спасибо( за внимание)?|thank you)\W*$",
                          re.IGNORECASE)


def fix_positions(deck: dict, sections: list[dict] | None = None) -> None:
    """Himoya: muqova faqat 1-slayd, yakun faqat oxirgi. O'rtadagi «title» — mazmunli slayd
    (subtitle tana matniga o'tadi), o'rtadagi «closing» — oddiy kontent slaydi; sarlavhasi
    «Rahmat» bo'lsa, rejadagi shu bo'lim sarlavhasi (yoki matnning birinchi jumlasi) qo'yiladi."""
    heads = [str((sec or {}).get("heading") or "").strip() for sec in (sections or [])]
    slides_ = deck.get("slides") or []
    last = len(slides_) - 1
    for i, sl in enumerate(slides_):
        if 0 < i < last and sl["layout"] == "title":
            sl["layout"] = "bento_cards"
            for e in sl["elements"]:
                if e.get("type") == "text" and e.get("role") in ("subtitle", "agenda"):
                    e["role"] = "body"
        elif i < last and sl["layout"] == "closing":
            sl["layout"] = "bento_cards"
            texts = [e for e in sl["elements"] if e.get("type") == "text"]
            head = next((e for e in texts if e.get("role") == "title"), None)
            body = next((e for e in texts if e.get("role") == "body" and e.get("text")), None)
            if head and _THANKS_TITLE.match(head.get("text", "")):
                planned = heads[i] if len(heads) == len(slides_) and not _THANKS_TITLE.match(heads[i] or "x") else ""
                if planned:
                    head["text"] = planned[:300]
                elif body and ". " in body["text"]:
                    first, _, rest = body["text"].partition(". ")
                    head["text"] = first.rstrip(".")[:160]
                    body["text"] = rest.strip()
                elif body:
                    head["text"], body["text"] = body["text"][:300], ""
                    sl["elements"].remove(body)
                else:
                    sl["elements"].remove(head)
        elif i == last and sl["layout"] == "title" and i > 0:
            sl["layout"] = "closing"


# --------------------------- rasm boyitish ---------------------------
def _slide_title(slide: dict) -> str:
    for e in slide.get("elements", []):
        if e.get("type") == "text" and e.get("role") == "title":
            return e.get("text", "")
    return ""


# Kartochkali layoutlar rasm topilganda «rasm + matn» (image_showcase) ga o'tadi.
_INLINE_LAYOUTS = ("bento_cards", "two_column", "image_showcase")
ENRICH_TIMEOUT = 40.0      # sekin Wikimedia pullik buyurtmani to'xtatib qo'ymasin
_SEARCH_CONCURRENCY = 6


def _english_query(sec: dict, topic_en: str, title: str) -> str:
    """Faqat inglizcha qidiruv: reja image_query; bo'lmasa inglizcha mavzu + slayd sarlavhasi tarjimasi.
    Xom o'zbekcha sarlavha bilan qidirilmaydi (noto'g'ri rasm — «harbiy kema» — shu yo'ldan tushardi)."""
    q = (sec.get("image_query") or "").strip()
    if q and all(ord(c) < 128 for c in q):
        return q[:120]
    tr = images.uz_to_en(title) if title else ""
    base = topic_en.strip()
    if tr and all(ord(c) < 128 for c in tr) and tr.lower() not in base.lower():
        return f"{base} {tr}".strip()[:120]
    return base


async def _enrich_images(deck: dict, sections: list[dict], topic: str, topic_en: str, lang: str) -> None:
    """Har bir kontent slaydiga mavzuga mos, litsenziyasi toza rasm (Wikimedia Commons / Wikipedia).

    Tartib: slaydning o'z so'rovi -> mavzu bo'yicha umumiy rasm hovuzi (takrorsiz). Rasm topilmagan
    slaydni pptx_v2 dizaynga mos vizual (motiv) bilan to'ldiradi — bo'sh slayd qolmaydi.
    `must` filtri saqlanadi: noto'g'ri rasm umuman rasm yo'qligidan yomonroq."""
    slides = deck["slides"]
    if not slides:
        return
    last = len(slides) - 1
    content = [i for i, sl in enumerate(slides)
               if i and not sl.get("references") and not (i == last and sl.get("layout") == "closing")
               and not any(e.get("type") == "image" for e in sl.get("elements", []))]

    def _plan_queries() -> tuple[str, dict[int, str], str]:   # uz_to_en — sinxron HTTP, shuning uchun threadda
        ten = (topic_en or images.uz_to_en(topic) or topic).strip()
        qs = {i: _english_query(sections[i] if i < len(sections) else {}, ten, _slide_title(slides[i]))
              for i in content}
        return ten, qs, _english_query(sections[0] if sections else {}, ten, "")

    try:
        topic_en, queries, cover_q = await asyncio.wait_for(asyncio.to_thread(_plan_queries), 15)
    except asyncio.TimeoutError:
        topic_en = topic_en or topic
        queries, cover_q = {i: topic_en for i in content}, topic_en
    must = topic_en
    sem = asyncio.Semaphore(_SEARCH_CONCURRENCY)

    async def _search(q: str, limit: int, photo: bool = False) -> list[dict]:
        async with sem:
            try:
                return await asyncio.to_thread(images.search_photos, q, limit=limit, lang="en",
                                               prefer_photo=photo, must=must)
            except Exception as exc:  # noqa: BLE001
                log.info("rasm qidiruvi xato (%s): %s", q, exc)
                return []

    async def _all():
        cover = asyncio.create_task(_search(cover_q, 2, True))
        pool = asyncio.create_task(_search(topic_en, max(8, len(content) + 2)))
        own = await asyncio.gather(*[_search(queries[i], 3) for i in content])
        return await cover, await pool, own

    try:
        cover, pool, own = await asyncio.wait_for(_all(), ENRICH_TIMEOUT)
    except asyncio.TimeoutError:
        log.info("rasm qidiruvi %ss dan oshdi — topilganicha qoladi", ENRICH_TIMEOUT)
        return

    used: set[str] = set()
    if cover:
        slides[0]["elements"].append(_image_el(cover[0], role="hero"))
        used.add(cover[0]["url"])
    for i, found in zip(content, own):
        pick = next((im for im in list(found) + list(pool) if im["url"] not in used), None)
        if not pick:
            continue
        used.add(pick["url"])
        sl = slides[i]
        # pptx_v2 rasmni har layoutda ko'rsatadi: kartochkali slayd «rasm + matn» bo'ladi, jadval/vaqt
        # chizig'i/raqamlar/sxema esa o'ng ustunda rasm bilan; o'rtadagi bo'lim slaydi ham rasmli.
        sl["elements"].append(_image_el(pick, role="inline"))
        if sl.get("layout") in _INLINE_LAYOUTS or sl.get("layout") == "closing":
            sl["layout"] = "image_showcase"


def _image_el(img: dict, role: str) -> dict:
    return {"type": "image", "role": role, "url": img["url"],
            "caption": img.get("caption", ""), "attribution": img.get("attribution", ""),
            "license": img.get("license", "")}


def _add_agenda(deck: dict, sections: list[dict]) -> None:
    """Muqovaga reja (birinchi bo'lim sarlavhalari) qo'shadi — bo'sh ko'rinmasin."""
    if not deck["slides"]:
        return
    cover = deck["slides"][0]
    if cover["layout"] != "title":
        return
    headings = [s.get("heading", "").strip() for s in sections[1:4] if s.get("heading")]
    if headings and not any(e.get("role") == "agenda" for e in cover["elements"]):
        cover["elements"].append({"type": "text", "role": "agenda", "text": "\n".join(headings[:3])})


# --------------------------- ommaviy generatsiya ---------------------------
async def generate(topic: str, *, slide_count: int = 8, language: str = "o'zbek",
                   extra: str = "", with_images: bool = True, progress=None, tier: str = "") -> dict:
    """Mavzu -> tayyor deck (v2, rasmlar bilan). progress(str) — ixtiyoriy status callback.

    tier="pro" — Professional daraja: konsalting-grade promptlar (action-title, MECE,
    executive summary, tavsiyalar), boy layoutlar, ma'ruzachi izohlari (notes) va
    provayderning KUCHLI modeli (ai.complete(pro=True)). Gemini kaliti bilan ham ishlaydi;
    kuchli model (gemini-2.5-pro / Opus) sozlansa avtomatik ishlatadi.

    AI kalit yo'q yoki hamma provayder ishlamasa ai.AIError ko'tariladi.
    """
    pro = (tier == "pro")
    slide_count = max(3, min(int(slide_count or 8), 20))

    if progress:
        await progress("Reja tuzilyapti…" if not pro else "Konsalting rejasi tuzilyapti…")
    planner_sys = _PRO_PLANNER_SYS if pro else _PLANNER_SYS
    planner_usr = (_pro_planner_user if pro else _planner_user)(topic, slide_count, language, extra)
    plan = await ai.complete(planner_sys, planner_usr, json_mode=True,
                             temperature=0.5 if pro else 0.6, max_tokens=min(8192, (4096 if pro else 3072) + 220 * slide_count), pro=pro)
    title = str(plan.get("title") or topic).strip()
    subtitle = str(plan.get("subtitle") or "").strip()
    topic_en = str(plan.get("topic_en") or "").strip()
    sections = [s for s in _as_list(plan.get("sections")) if isinstance(s, dict)]
    if not sections:
        raise ai.AIError("Reja bo'sh chiqdi, mavzuni aniqroq yozing.")

    if progress:
        await progress(f"{len(sections)} ta slayd yozilyapti…")
    formatter_sys = _PRO_FORMATTER_SYS if pro else _FORMATTER_SYS
    formatter_fn = _pro_formatter_user if pro else _formatter_user
    batch = 4 if pro else 6
    all_slides: list[dict] = []
    for i in range(0, len(sections), batch):
        chunk = sections[i:i + batch]
        res = await ai.complete(formatter_sys, formatter_fn(title, language, chunk,
                                                            _position(i, len(chunk), len(sections))),
                                json_mode=True, temperature=0.6 if pro else 0.7,
                                max_tokens=6144 if pro else 4096, pro=pro)
        all_slides.extend(_as_list(res.get("slides")))

    deck = normalize_deck({"slides": all_slides, "title": title}, title)
    if not deck["slides"]:
        raise ai.AIError("Slaydlar yaratilmadi, qayta urinib ko'ring.")
    fix_positions(deck, sections)

    # pro: ma'ruzachi izohi bo'lmagan slaydlarga rejadagi speaker_notes ni ulaymiz
    if pro:
        for i, sl in enumerate(deck["slides"]):
            if "notes" not in sl and i < len(sections):
                sn = _s(sections[i].get("speaker_notes"), 1600)
                if sn:
                    sl["notes"] = sn

    # muqova subtitle + agenda
    if subtitle and deck["slides"][0]["layout"] == "title":
        if not any(e.get("role") == "subtitle" for e in deck["slides"][0]["elements"]):
            deck["slides"][0]["elements"].append({"type": "text", "role": "subtitle", "text": subtitle[:160]})
    _add_agenda(deck, sections)

    if with_images:
        if progress:
            await progress("Mavzuga mos rasmlar tanlanyapti…")
        lang2 = "uz" if "zbek" in language.lower() or language.lower() in ("uz", "o'zbek", "o‘zbek") else "en"
        try:
            await _enrich_images(deck, sections, topic, topic_en, lang2)
        except Exception as exc:  # noqa: BLE001 — rasm ixtiyoriy, hech qachon generatsiyani buzmaydi
            log.info("rasm boyitish o'tkazib yuborildi: %s", exc)

    deck["topic_en"] = topic_en
    log.info("deck tayyor: %s slayd (%s)", len(deck["slides"]), title)
    return deck


# --------------------------- foydalanilgan adabiyotlar ---------------------------
REF_HEADING = {"uz": "Foydalanilgan adabiyotlar", "ru": "Список использованной литературы", "en": "References"}
MAX_REFS = 6


async def reference_lines(topic: str, topic_en: str, lang: str, *, user_file: str = "") -> list[str]:
    """Taqdimot oxiri uchun REAL manbalar (OpenAlex + Wikipedia, `refs.search`) — AI to'qimaydi.

    Tarmoq bo'lmasa bir marta qayta uriniladi. Baribir topilmasa — ensiklopediyadagi mavzu sahifasiga
    havola (haqiqiy, tekshiriladigan manzil) qo'yiladi; soxta kitob/maqola hech qachon yozilmaydi."""
    from datetime import datetime

    from . import refs
    lines: list[str] = []
    if user_file:
        lines.append(f"{user_file} — foydalanuvchi taqdim etgan manba.")
    queries = [q for q in (topic_en, topic) if q]
    found: list = []
    for _ in range(2):
        try:
            found = await refs.search(queries, topic, lang if lang in ("uz", "ru", "en") else "uz",
                                      MAX_REFS, datetime.now().year - 15)
        except Exception as exc:  # noqa: BLE001 — manba qidiruvi hech qachon deckni yiqitmaydi
            log.info("manba qidiruvi xato: %s", exc)
            found = []
        if found:
            break
    for src in found:
        try:
            lines.append(src.gost())
        except Exception:  # noqa: BLE001
            continue
    if len(lines) <= (1 if user_file else 0):
        from urllib.parse import quote
        wl = lang if lang in ("uz", "ru", "en") else "uz"
        lines.append(f"Vikipediya — «{topic}». — URL: https://{wl}.wikipedia.org/w/index.php?search="
                     f"{quote(topic)} (erkin ensiklopediya).")
    return lines[:MAX_REFS]


def insert_references(deck: dict, lines: list[str], lang: str = "uz") -> None:
    """«Foydalanilgan adabiyotlar» slaydini yakuniy (closing) slayddan OLDIN qo'yadi: deck tartibi
    «… → Xulosa → Adabiyotlar → Rahmat» bo'ladi va uchala quruvchi (Oddiy, Professional, 3D) yakuniy
    slaydni avvalgidek oxirida ko'radi. Takror chaqirilsa ikkinchi slayd qo'shilmaydi."""
    if not lines:
        return
    slides_ = deck.setdefault("slides", [])
    if any(sl.get("references") for sl in slides_):
        return
    heading = REF_HEADING.get(lang, REF_HEADING["uz"])
    ref = {"layout": "bento_cards", "references": True,
           "elements": [{"type": "text", "role": "title", "text": heading},
                        {"type": "text", "role": "body", "text": "\n".join(x[:300] for x in lines[:MAX_REFS])}]}
    pos = len(slides_) - 1 if (len(slides_) > 1 and slides_[-1].get("layout") == "closing") else len(slides_)
    slides_.insert(pos, ref)
