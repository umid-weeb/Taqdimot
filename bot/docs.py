"""Hujjat generatori — insho/esse va akademik ishlar (referat, mustaqil ish, kurs ishi,
diplom/BMI, ilmiy maqola, tezis). Qoidalar: plan/akademik-ishlar-standartlari.md.

Oqim (referat, mustaqil ish, kurs ishi, diplom):
  1. reja — AI sarlavha, bob/paragraflar va ingliz tilidagi qidiruv so'rovlarini beradi;
  2. real manbalar — OpenAlex + Wikipedia (`refs`), AI ro'yxat to'qimaydi;
  3. har paragraf alohida (3 tadan parallel) — kerakli hajm shu bilan chiqadi
     (kurs ishi ~25+ bet, BMI ~50+ bet); matnda faqat ro'yxatdagi manbalarga [n];
  4. kirish (dolzarblik, o'rganilganlik, maqsad, vazifalar, obyekt, predmet, usullar),
     boblar bo'yicha xulosalar va umumiy xulosa;
  5. havola qilinmagan manbalar olib tashlanadi, qolganlari qayta raqamlanadi;
  6. `docx_fmt` — OTM formati (TNR 14, 1,5, hoshiyalar, sahifa raqami, mundarija).
Maqola — IMRAD + 3 tilda annotatsiya, alifbo ro'yxati, qo'shimcha Acta NUUz .tex.
Tezis — 1–3 bet, interval 1,0, ≤5 manba. Esse — sarlavhasiz uzluksiz xatboshilar.
AI yo'q → AIError.
"""
from __future__ import annotations

import asyncio
import html
import io
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable, Optional

from . import ai, config, refs
from . import docx_fmt as F

log = logging.getLogger("buyurtma.docs")

Progress = Optional[Callable[[str], Awaitable[None]]]


@dataclass
class Spec:
    name: str              # foydalanuvchiga ko'rinadigan nom
    kind: str              # flat | chapters | imrad | tezis | essay
    prefix: str            # fayl nomi va titul turi
    parts: int = 0         # flat: bo'limlar soni; chapters: boblar soni
    per: int = 0           # chapters: bobdagi paragraflar
    words: int = 0         # bitta bo'lim/paragraf hajmi (so'z)
    refs: int = 0          # nechta real manba izlanadi
    years: int = 15        # manbalar necha yil ichidan
    titul: bool = False
    annotation: bool = False
    full_intro: bool = False


SPECS: dict[str, Spec] = {
    "tool:insho":       Spec("Insho / Esse", "essay", "insho"),
    "doc:referat":      Spec("Referat", "flat", "referat", parts=4, words=650, refs=10, titul=True),
    "doc:mustaqil_ish": Spec("Mustaqil ish", "flat", "mustaqil_ish", parts=3, words=650, refs=8, titul=True),
    "doc:kurs_ishi":    Spec("Kurs ishi", "chapters", "kurs_ishi", parts=2, per=3, words=850, refs=15, years=12,
                             titul=True, full_intro=True),
    "doc:diplom":       Spec("Bitiruv malakaviy ishi", "chapters", "diplom", parts=3, per=3, words=1250, refs=26,
                             years=10, titul=True, annotation=True, full_intro=True),
    # S9: maqola annotatsiya va adabiyotlar bilan 10 betdan oshmasin (650 so'z → 13 bet, 480 → 11 bet; Pages'da o'lchangan)
    "doc:maqola":       Spec("Ilmiy maqola", "imrad", "maqola", words=420, refs=14, years=10),
    "doc:tezis":        Spec("Tezis", "tezis", "tezis", words=800, refs=6, years=10),
}

#: Titul varaqdagi katta sarlavha (docx_fmt.titul)
TYPE_TITLE = {
    "referat":      {"uz": "REFERAT", "ru": "РЕФЕРАТ", "en": "REPORT"},
    "mustaqil_ish": {"uz": "MUSTAQIL ISH", "ru": "САМОСТОЯТЕЛЬНАЯ РАБОТА", "en": "INDEPENDENT WORK"},
    "kurs_ishi":    {"uz": "KURS ISHI", "ru": "КУРСОВАЯ РАБОТА", "en": "COURSE WORK"},
    "diplom":       {"uz": "BITIRUV MALAKAVIY ISHI", "ru": "ВЫПУСКНАЯ КВАЛИФИКАЦИОННАЯ РАБОТА",
                     "en": "BACHELOR'S THESIS"},
}

L = {
    "uz": {"toc": "MUNDARIJA", "intro": "KIRISH", "concl": "XULOSA", "concl_bmi": "XULOSA VA TAKLIFLAR",
           "refs": "FOYDALANILGAN ADABIYOTLAR RO'YXATI", "annot": "ANNOTATSIYA", "chap": "{r} BOB. {t}",
           "chap_sum": "{o} bob bo'yicha xulosa.", "ord": ["Birinchi", "Ikkinchi", "Uchinchi", "To'rtinchi"],
           "kw": "Kalit so'zlar:", "udk": "UO'K", "art_refs": "ADABIYOTLAR RO'YXATI",
           "imrad": ["KIRISH", "ADABIYOTLAR TAHLILI VA METODLAR", "NATIJALAR", "MUHOKAMA", "XULOSA"],
           "tez": ["Kirish.", "Tadqiqot maqsadi.", "Materiallar va usullar.", "Natijalar va muhokama.", "Xulosa."],
           "lit": "Adabiyotlar:", "email": "e-mail"},
    "ru": {"toc": "СОДЕРЖАНИЕ", "intro": "ВВЕДЕНИЕ", "concl": "ЗАКЛЮЧЕНИЕ", "concl_bmi": "ЗАКЛЮЧЕНИЕ И ПРЕДЛОЖЕНИЯ",
           "refs": "СПИСОК ИСПОЛЬЗОВАННОЙ ЛИТЕРАТУРЫ", "annot": "АННОТАЦИЯ", "chap": "ГЛАВА {r}. {t}",
           "chap_sum": "Выводы по {o} главе.", "ord": ["первой", "второй", "третьей", "четвёртой"],
           "kw": "Ключевые слова:", "udk": "УДК", "art_refs": "СПИСОК ЛИТЕРАТУРЫ",
           "imrad": ["ВВЕДЕНИЕ", "ОБЗОР ЛИТЕРАТУРЫ И МЕТОДЫ", "РЕЗУЛЬТАТЫ", "ОБСУЖДЕНИЕ", "ЗАКЛЮЧЕНИЕ"],
           "tez": ["Введение.", "Цель исследования.", "Материалы и методы.", "Результаты и обсуждение.", "Выводы."],
           "lit": "Литература:", "email": "e-mail"},
    "en": {"toc": "CONTENTS", "intro": "INTRODUCTION", "concl": "CONCLUSION",
           "concl_bmi": "CONCLUSIONS AND RECOMMENDATIONS",
           "refs": "REFERENCES", "annot": "ABSTRACT", "chap": "CHAPTER {r}. {t}",
           "chap_sum": "Conclusions to Chapter {n}.", "ord": ["1", "2", "3", "4"],
           "kw": "Keywords:", "udk": "UDC", "art_refs": "REFERENCES",
           "imrad": ["INTRODUCTION", "LITERATURE REVIEW AND METHODS", "RESULTS", "DISCUSSION", "CONCLUSION"],
           "tez": ["Introduction.", "Aim.", "Materials and methods.", "Results and discussion.", "Conclusion."],
           "lit": "References:", "email": "e-mail"},
}

INTRO_KEYS = {
    "uz": [("dolzarblik", "Mavzuning dolzarbligi."), ("organilganlik", "Muammoning o'rganilganlik darajasi."),
           ("maqsad", "Tadqiqotning maqsadi."), ("vazifalar", "Tadqiqotning vazifalari:"),
           ("obyekt", "Tadqiqot obyekti."), ("predmet", "Tadqiqot predmeti."), ("usullar", "Tadqiqot usullari."),
           ("tuzilish", "Ishning tuzilishi.")],
    "ru": [("dolzarblik", "Актуальность темы."), ("organilganlik", "Степень изученности проблемы."),
           ("maqsad", "Цель исследования."), ("vazifalar", "Задачи исследования:"),
           ("obyekt", "Объект исследования."), ("predmet", "Предмет исследования."),
           ("usullar", "Методы исследования."), ("tuzilish", "Структура работы.")],
    "en": [("dolzarblik", "Relevance of the topic."), ("organilganlik", "Degree of study of the problem."),
           ("maqsad", "Aim of the study."), ("vazifalar", "Objectives:"), ("obyekt", "Object of the study."),
           ("predmet", "Subject of the study."), ("usullar", "Research methods."),
           ("tuzilish", "Structure of the work.")],
}
_SHORT_INTRO = ("dolzarblik", "maqsad", "vazifalar", "tuzilish")
ROMAN = ["I", "II", "III", "IV", "V"]


def is_doc(key: str) -> bool:
    return key in SPECS


def needs_titul(key: str) -> bool:
    """Titul/muallif ma'lumoti kerak bo'ladigan turlar (bot mavzudan keyin so'raydi)."""
    s = SPECS.get(key)
    return bool(s and (s.titul or s.kind in ("imrad", "tezis")))


# ====================================================================== AI
_STYLE = ("Uslub: ilmiy-akademik, uchinchi shaxsda; har xatboshi 5–8 to'liq jumla; umumiy, suvli gaplar, "
          "takror va «ushbu bo'limda ko'rib chiqamiz» kabi bo'sh iboralar yo'q; aniq tushunchalar, tasnif, "
          "sabab-oqibat va misollar bo'lsin. Markdown, ** va # ishlatma; sarlavha yozma — faqat matn.")
_CITE_RULE = ("Manbalar ro'yxati quyida berilgan. Fikr manbaga tayansa, jumla oxirida kvadrat qavsda uning "
              "raqamini yoz: [3] yoki [2, 5]. FAQAT ro'yxatdagi raqamlarni ishlat, yangi manba o'ylab topma. "
              "Manbada bo'lmagan aniq statistik raqam, sana yoki foizni to'qima.")


async def _ask(system: str, user: str, *, max_tokens: int = 4096, temperature: float = 0.6) -> dict:
    last: Exception | None = None
    for _ in range(2):   # buzuq/bo'sh javob — bir marta qayta
        try:
            d = await ai.complete(system, user, json_mode=True, temperature=temperature, max_tokens=max_tokens)
            if isinstance(d, dict):
                return d
            last = ai.AIError("JSON obyekt emas")
        except ai.ProviderError:
            raise
        except ai.AIError as e:
            last = e
    raise ai.AIError("Hujjat matni tuzilmadi, birozdan keyin qayta urinib ko'ring.") from last


def _str(v, limit: int = 20000) -> str:
    if isinstance(v, list):
        v = "\n".join(f"- {x}" for x in v if str(x).strip())
    return F.clean(str(v or ""))[:limit]


def _sources_block(sources: list[refs.Source]) -> str:
    if not sources:
        return "Manbalar ro'yxati: (topilmadi — havola [n] yozma)."
    return "Manbalar ro'yxati:\n" + "\n".join(s.brief(i) for i, s in enumerate(sources, 1))


async def _outline(spec: Spec, topic: str, language: str) -> dict:
    if spec.kind == "chapters":
        shape = (f'"chapters":[{{"title":"bob nomi","sections":["paragraf nomi", ...]}}] — {spec.parts} ta bob, '
                 f"har birida {spec.per} ta paragraf. 1-bob nazariy asoslar, keyingilari tahlil va amaliy "
                 "yechimlar/takliflar bo'lsin" + ("; 3-bob natijalar va tavsiyalar" if spec.parts >= 3 else ""))
    else:
        shape = f'"sections":["bo\'lim nomi", ...] — {spec.parts} ta bo\'lim, mantiqiy ketma-ketlikda'
    sys = (f"Sen O'zbekiston OTM uchun akademik «{spec.name}» rejasini tuzasan. Faqat JSON qaytar: "
           '{"title":"mavzuga mos aniq ilmiy sarlavha",' + shape + ',"queries_en":["...","...","..."]}. '
           "Bob/paragraf nomlari mavzuni aniq ochsin, umumiy («Asosiy tushunchalar») bo'lmasin, oxirida nuqta "
           "yo'q. queries_en — ilmiy bazadan manba qidirish uchun 3 ta qisqa INGLIZCHA so'rov (2–5 so'z). "
           f"title va nomlar {language} tilida.")
    d = await _ask(sys, f"Mavzu: {topic}", max_tokens=1500)
    if spec.kind == "chapters":
        ch = [c for c in (d.get("chapters") or []) if isinstance(c, dict) and c.get("title")]
        ch = [{"title": _str(c["title"], 200),
               "sections": [_str(s, 200) for s in (c.get("sections") or []) if str(s).strip()][:spec.per + 1]}
              for c in ch[:spec.parts + 1]]
        if len(ch) < 2 or any(not c["sections"] for c in ch):
            raise ai.AIError("Reja tuzilmadi, mavzuni aniqroq yozib ko'ring.")
        d["chapters"] = ch
    else:
        secs = [_str(s, 200) for s in (d.get("sections") or []) if str(s).strip()][:spec.parts + 1]
        if len(secs) < 2:
            raise ai.AIError("Reja tuzilmadi, mavzuni aniqroq yozib ko'ring.")
        d["sections"] = secs
    d["title"] = _str(d.get("title") or topic, 300).rstrip(".")
    d["queries_en"] = [str(q)[:80] for q in (d.get("queries_en") or []) if str(q).strip()][:3]
    return d


def _plan_text(o: dict) -> str:
    if "chapters" in o:
        return "\n".join(f"{ROMAN[i]} bob. {c['title']}: "
                         + "; ".join(f"{i + 1}.{j + 1}. {s}" for j, s in enumerate(c["sections"]))
                         for i, c in enumerate(o["chapters"]))
    return "\n".join(f"{i}. {s}" for i, s in enumerate(o["sections"], 1))


async def _write_part(spec: Spec, topic: str, o: dict, part: str, chapter: str, focus: list[int],
                      sources: list[refs.Source], language: str) -> dict:
    must = (" Ayniqsa quyidagi manbalarga tayan: " + ", ".join(f"[{n}]" for n in focus) + ".") \
        if focus and sources else ""
    sys = (f"Sen akademik «{spec.name}» ning bitta qismini yozasan. Faqat JSON: "
           '{"body":"matn, xatboshilar \\n bilan","gist":"shu qismning 2 jumlali mazmuni"}. '
           f"Hajm: taxminan {spec.words} so'z (kamida {int(spec.words * 0.85)}). {_STYLE} {_CITE_RULE}{must} "
           f"Butun matn {language} tilida.")
    user = (f"Mavzu: {topic}\nIsh sarlavhasi: {o['title']}\nIsh rejasi:\n{_plan_text(o)}\n\n"
            + (f"Bob: {chapter}\n" if chapter else "") + f"Yoziladigan qism: {part}\n\n{_sources_block(sources)}")
    tokens = max(3000, int(spec.words * 3.2))
    d = await _ask(sys, user, max_tokens=tokens, temperature=0.65)
    b = _str(d.get("body"))
    if len(b) < spec.words * 3:       # juda qisqa (~so'z × 6 belgi kerak) — bir marta qayta
        d = await _ask(sys, user + "\n\nMUHIM: matn juda qisqa bo'ldi, to'liq hajmda yoz.",
                       max_tokens=tokens, temperature=0.7)
        b = _str(d.get("body")) or b
    if not b:
        raise ai.AIError("Matn bo'sh qaytdi, qayta urinib ko'ring.")
    return {"body": b, "gist": _str(d.get("gist"), 600)}


async def _write_intro(spec: Spec, topic: str, o: dict, sources: list[refs.Source], language: str) -> dict:
    keys = [k for k, _ in INTRO_KEYS["uz"] if k != "tuzilish" and (spec.full_intro or k in _SHORT_INTRO)]
    size = "jami 650–800 so'z (2–3 bet)" if spec.full_intro else "jami 300–400 so'z"
    sys = (f"Sen akademik «{spec.name}» ning KIRISH qismini yozasan. Faqat JSON, kalitlar: {', '.join(keys)}. "
           "dolzarblik — mavzu nega muhimligi (2 xatboshi); organilganlik — kimlar o'rgangan, manbalarga [n] "
           "bilan; maqsad — bitta jumla; vazifalar — 3–5 ta band massivi; obyekt, predmet — 1–2 jumla; "
           f"usullar — qo'llangan ilmiy usullar. {size}. {_CITE_RULE} Markdown yo'q. Matn {language} tilida.")
    user = f"Mavzu: {topic}\nSarlavha: {o['title']}\nReja:\n{_plan_text(o)}\n\n{_sources_block(sources)}"
    d = await _ask(sys, user, max_tokens=3000)
    return {k: _str(d.get(k), 6000) for k in keys}


async def _write_conclusion(spec: Spec, o: dict, gists: list[str], language: str) -> dict:
    n_ch = len(o.get("chapters") or [])
    ask = ['"conclusion":"umumiy xulosa' + (" va amaliy takliflar (raqamlangan)" if spec.kind == "chapters" else "")
           + '"']
    if n_ch:
        ask.append(f'"chapter_summaries":[{n_ch} ta bob uchun 4–6 jumlali xulosa]')
    if spec.annotation:
        ask.append('"annotation":"ish annotatsiyasi: mavzu, maqsad, usullar, asosiy natijalar (150–200 so\'z)"')
    size = "600–800 so'z" if spec.kind == "chapters" else "250–350 so'z"
    sys = (f"Sen akademik «{spec.name}» ning yakuniy qismlarini yozasan. Faqat JSON: {{{', '.join(ask)}}}. "
           f"Xulosa hajmi {size}; u qismlar mazmunini takrorlamaydi, sintez qiladi va natijalarni aytadi. "
           f"Markdown va [n] havolalar yo'q. Matn {language} tilida.")
    user = (f"Sarlavha: {o['title']}\nReja:\n{_plan_text(o)}\n\nQismlar mazmuni:\n"
            + "\n".join(f"- {g}" for g in gists))
    d = await _ask(sys, user, max_tokens=3000)
    sums = [_str(s, 3000) for s in (d.get("chapter_summaries") or [])][:n_ch]
    return {"conclusion": _str(d.get("conclusion")), "chapter_summaries": sums + [""] * (n_ch - len(sums)),
            "annotation": _str(d.get("annotation"), 3000)}


# ====================================================== bob-bob generatsiya
async def _academic(spec: Spec, topic: str, lang: str, language: str, progress: Progress) -> dict:
    o = await _outline(spec, topic, language)
    since = datetime.now().year - spec.years
    sources = await refs.search(o["queries_en"], topic, lang, spec.refs, since)
    log.info("hujjat «%s»: %d real manba", topic, len(sources))

    if "chapters" in o:
        jobs = [(ci, c["title"], s) for ci, c in enumerate(o["chapters"]) for s in c["sections"]]
    else:
        jobs = [(None, "", s) for s in o["sections"]]
    # har manba kamida bitta qismga «asosiy» qilib biriktiriladi — ro'yxatdagi hammasi ishlatilsin
    focus = [[n for n in range(1, len(sources) + 1) if (n - 1) % len(jobs) == j] for j in range(len(jobs))]
    sem = asyncio.Semaphore(3)
    done = [0]

    async def one(j: int, job):
        _, ch, part = job
        async with sem:
            r = await _write_part(spec, topic, o, part, ch, focus[j], sources, language)
        done[0] += 1
        if progress:
            await progress(f"✍️ {done[0]}/{len(jobs)} qism yozildi")
        return r

    intro_task = asyncio.create_task(_write_intro(spec, topic, o, sources, language))
    try:
        parts = await asyncio.gather(*(one(j, job) for j, job in enumerate(jobs)))
        intro = await intro_task
    except BaseException:
        intro_task.cancel()
        raise
    if progress:
        await progress("🧾 Xulosa va adabiyotlar tayyorlanmoqda")
    fin = await _write_conclusion(spec, o, [p["gist"] for p in parts], language)

    # havolalar: faqat matnda tilga olingan manbalar, birinchi havola tartibida
    keys = list(intro)
    texts = [intro[k] for k in keys] + [p["body"] for p in parts]
    texts, used = refs.finalize(texts, sources)
    for i, k in enumerate(keys):
        intro[k] = texts[i]
    for i, p in enumerate(parts):
        p["body"] = texts[len(keys) + i]
    return {"outline": o, "title": o["title"], "jobs": jobs, "parts": parts, "intro": intro, "final": fin,
            "sources": used}


def _structure_sentence(d: dict, lang: str) -> str:
    """«Ishning tuzilishi» — AI emas, haqiqiy hujjatdan sanaladi (S2 namunasi)."""
    n_ch = len(d["outline"].get("chapters") or [])
    n_sec = len(d["jobs"])
    n_ref = len(d["sources"])
    tail_ru = f" и списка использованной литературы из {n_ref} источников" if n_ref else ""
    tail_en = f" and a list of {n_ref} references" if n_ref else ""
    tail_uz = f" va {n_ref} ta manbadan iborat foydalanilgan adabiyotlar ro'yxatidan" if n_ref else "dan"
    if lang == "ru":
        body = f"{n_ch} глав, включающих {n_sec} параграфов" if n_ch else f"{n_sec} разделов"
        return f"Работа состоит из введения, {body}, заключения{tail_ru}."
    if lang == "en":
        body = f"{n_ch} chapters with {n_sec} sections" if n_ch else f"{n_sec} sections"
        return f"The work consists of an introduction, {body}, a conclusion{tail_en}."
    body = f"{n_ch} ta bob ({n_sec} ta paragraf)" if n_ch else f"{n_sec} ta bo'lim"
    return f"Ish kirish, {body}, xulosa{tail_uz} tashkil topgan."


def _pages(chars: int, headings: int = 0) -> int:
    return max(1, math.ceil((chars + headings * 160) / F.CHARS_PER_PAGE))


def _save(doc) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _lead_body(doc, lead: str, text: str) -> None:
    first, *rest = text.split("\n")
    F.para(doc, first, lead=lead)
    if rest:
        F.body(doc, "\n".join(rest))


def _build_academic(spec: Spec, d: dict, lang: str, info: dict) -> tuple[bytes, int]:
    T = L.get(lang, L["uz"])
    o, fin, parts = d["outline"], d["final"], d["parts"]
    intro = dict(d["intro"])
    intro["tuzilish"] = _structure_sentence(d, lang)
    labels = INTRO_KEYS.get(lang, INTRO_KEYS["uz"])
    ref_lines = [s.gost() for s in d["sources"]]
    has_annot = spec.annotation and bool(fin.get("annotation"))

    # --- mundarija betlari (taxminiy; Word ochilganda maydon aniq betlarni qo'yadi)
    page = 3 + (1 if has_annot else 0)
    entries: list[tuple[int, str, int]] = [(1, T["intro"], page)]
    page += _pages(sum(len(v) for v in intro.values()), 2)
    if "chapters" in o:
        k = 0
        for ci, c in enumerate(o["chapters"]):
            entries.append((1, T["chap"].format(r=ROMAN[ci], t=c["title"].upper()), page))
            acc = 0
            for si, s in enumerate(c["sections"]):
                entries.append((2, f"{ci + 1}.{si + 1}. {s}", page + acc // F.CHARS_PER_PAGE))
                acc += len(parts[k]["body"]) + 160
                k += 1
            acc += len(fin["chapter_summaries"][ci])
            page += _pages(acc, 1)
    else:
        for si, s in enumerate(o["sections"]):
            entries.append((1, f"{si + 1}. {s}", page))
            page += _pages(len(parts[si]["body"]), 1)
    concl_title = T["concl_bmi"] if spec.prefix == "diplom" else T["concl"]
    entries.append((1, concl_title, page))
    page += _pages(len(fin["conclusion"]), 1)
    if ref_lines:
        entries.append((1, T["refs"], page))
        page += _pages(sum(len(r) + 60 for r in ref_lines), 1)
    total = page - 1

    # --- hujjat
    doc = F.new_document()
    F.titul(doc, spec.prefix, lang, o["title"], info)
    if has_annot:
        F.h1(doc, T["annot"], page_break=True)
        F.body(doc, fin["annotation"])
    F.page_break(doc)
    F.toc(doc, T["toc"], entries)
    F.numbered_section(doc)

    F.h1(doc, T["intro"], page_break=False)
    for key, lab in labels:
        txt = intro.get(key)
        if not txt:
            continue
        if key == "vazifalar" and "\n" in txt:
            F.para(doc, "", lead=lab, keep=True)
            F.body(doc, txt)
        else:
            _lead_body(doc, lab, txt)
    if "chapters" in o:
        k = 0
        for ci, c in enumerate(o["chapters"]):
            F.h1(doc, T["chap"].format(r=ROMAN[ci], t=c["title"]))
            for si, s in enumerate(c["sections"]):
                F.h2(doc, f"{ci + 1}.{si + 1}. {s}")
                F.body(doc, parts[k]["body"])
                k += 1
            summ = fin["chapter_summaries"][ci]
            if summ:
                _lead_body(doc, T["chap_sum"].format(o=T["ord"][min(ci, len(T["ord"]) - 1)], n=ci + 1), summ)
    else:
        for si, s in enumerate(o["sections"]):
            F.h1(doc, f"{si + 1}. {s}")
            F.body(doc, parts[si]["body"])
    F.h1(doc, concl_title)
    F.body(doc, fin["conclusion"])
    if ref_lines:
        F.h1(doc, T["refs"])
        for i, r in enumerate(ref_lines, 1):
            F.para(doc, f"{i}. {r}", align=F.WD_ALIGN_PARAGRAPH.LEFT)
    return _save(doc), total


# ================================================================ maqola
_IMRAD_TASKS = [
    "Kirish: muammo, dolzarblik, maqsad (oxirgi jumla — maqola maqsadi)",
    "Adabiyotlar tahlili va metodlar: kim nima qilgan (manbalarga [n] bilan), ilmiy bo'shliq, qo'llangan usullar",
    "Natijalar: tahlil natijalari, aniq kuzatuvlar va tasnif (manbada yo'q raqamlarni to'qima)",
    "Muhokama: natijalarni boshqa tadqiqotlar bilan solishtirish, amaliy ahamiyati va cheklovlar",
    "Xulosa: asosiy natijalar va tavsiyalar (havolasiz)",
]


async def _article(spec: Spec, topic: str, lang: str, language: str, progress: Progress) -> dict:
    T = L.get(lang, L["uz"])
    sys = ("Sen ilmiy maqola rejasini tuzasan (IMRAD). Faqat JSON: "
           '{"title":"aniq ilmiy sarlavha","queries_en":["...","...","..."]}. '
           f"title {language} tilida; queries_en — 3 ta qisqa inglizcha qidiruv so'rovi.")
    o = await _ask(sys, f"Mavzu: {topic}", max_tokens=600)
    o["title"] = _str(o.get("title") or topic, 300).rstrip(".")
    queries = [str(q)[:80] for q in (o.get("queries_en") or [])][:3]
    sources = await refs.search(queries, topic, lang, spec.refs, datetime.now().year - spec.years)
    focus = [[n for n in range(1, len(sources) + 1) if (n - 1) % 4 == j] for j in range(4)] + [[]]
    sem = asyncio.Semaphore(3)
    plan = {"title": o["title"], "sections": T["imrad"]}

    async def one(i: int):
        sub = Spec(spec.name, "imrad", spec.prefix, words=280 if i in (0, 4) else spec.words)
        async with sem:
            return await _write_part(sub, topic, plan, _IMRAD_TASKS[i], "", focus[i], sources, language)

    parts = await asyncio.gather(*(one(i) for i in range(5)))
    if progress:
        await progress("🧾 Annotatsiya (3 tilda) va adabiyotlar")
    meta_sys = ("Ilmiy maqola uchun annotatsiya va kalit so'zlar. Faqat JSON: "
                '{"annotation_uz":"...","annotation_ru":"...","annotation_en":"...","keywords_uz":[...],'
                '"keywords_ru":[...],"keywords_en":[...],"title_en":"..."}. Har annotatsiya 50–70 so\'z: '
                "muammo, maqsad, usul, natija. Kalit so'zlar 5–6 ta. title_en — sarlavhaning inglizcha tarjimasi.")
    meta = await _ask(meta_sys, f"Sarlavha: {o['title']}\nMazmun:\n" + "\n".join(p["gist"] for p in parts),
                      max_tokens=2000)
    texts, used = refs.finalize([p["body"] for p in parts], sources, alphabetical=True)
    for p, t in zip(parts, texts):
        p["body"] = t
    return {"title": o["title"], "parts": parts, "meta": meta, "sources": used}


def _build_article(d: dict, lang: str, info: dict) -> tuple[bytes, int]:
    T = L.get(lang, L["uz"])
    C, LEFT = F.WD_ALIGN_PARAGRAPH.CENTER, F.WD_ALIGN_PARAGRAPH.LEFT
    doc = F.new_document(indent_cm=1.0, margins_mm=(20, 20, 20, 20))   # jurnal talabi (S9): hoshiya 2 sm, abzats 1 sm
    F.para(doc, f"{T['udk']}: ________", indent=False, align=LEFT)
    F.para(doc, d["title"].upper(), bold=True, indent=False, align=C, space_after=6)
    org = ", ".join(x for x in (info.get("otm"), info.get("shahar")) if x) or F.BLANK
    F.para(doc, info.get("fio") or F.BLANK, bold=True, indent=False, align=C)
    F.para(doc, org, italic=True, indent=False, align=C)
    F.para(doc, f"{T['email']}: ________", italic=True, indent=False, align=C, space_after=10)
    m = d["meta"]
    for code in [lang] + [x for x in ("uz", "ru", "en") if x != lang]:
        ann, kws = _str(m.get(f"annotation_{code}"), 2000), m.get(f"keywords_{code}") or []
        if not ann:
            continue
        F.para(doc, ann, lead={"uz": "Annotatsiya.", "ru": "Аннотация.", "en": "Abstract."}[code], size=12)
        if kws:
            F.para(doc, ", ".join(str(k) for k in kws[:8]) + ".", lead=L[code]["kw"], size=12, space_after=8)
    for i, p in enumerate(d["parts"]):
        h = F.h1(doc, T["imrad"][i], page_break=False)
        h.paragraph_format.space_before = F.Pt(12)
        F.body(doc, p["body"])
    if d["sources"]:
        h = F.h1(doc, T["art_refs"] + ("" if lang == "en" else " (REFERENCES)"), page_break=False)
        h.paragraph_format.space_before = F.Pt(12)
        for i, s in enumerate(d["sources"], 1):
            F.para(doc, f"{i}. {s.gost()}", size=12, align=F.WD_ALIGN_PARAGRAPH.LEFT)
    return _save(doc), _pages(sum(len(p["body"]) for p in d["parts"]) + 3000, 6)


# ================================================================= tezis
_TEZ_KEYS = ["kirish", "maqsad", "usullar", "natijalar", "xulosa"]


async def _thesis(spec: Spec, topic: str, lang: str, language: str) -> dict:
    sources = await refs.search([], topic, lang, spec.refs, datetime.now().year - spec.years)
    sys = ("Sen ilmiy konferensiya uchun TEZIS yozasan. Faqat JSON: "
           '{"title":"...","annotation":"2–3 jumla","keywords":["..."],"kirish":"...","maqsad":"...",'
           '"usullar":"...","natijalar":"...","xulosa":"..."}. '
           f"Jami matn {int(spec.words * 0.8)}–{spec.words + 50} so'z (1–3 bet), qismlar qisqa va zich. Kalit so'zlar 4–6 ta. {_STYLE} "
           f"{_CITE_RULE} Ko'pi bilan 5 ta manbaga havola qil. Matn {language} tilida.")
    d = await _ask(sys, f"Mavzu: {topic}\n\n{_sources_block(sources)}", max_tokens=3500)
    texts = [_str(d.get(k), 5000) for k in _TEZ_KEYS]
    if not any(texts):
        raise ai.AIError("Tezis matni tuzilmadi, mavzuni aniqroq yozib ko'ring.")
    # S11: adabiyotlar 5 tadan ko'p emas — 6-chi va keyingilarga havola olib tashlanadi
    order = [n for n in refs.cited_order(texts) if 1 <= n <= len(sources)][:5]
    texts = refs.renumber(texts, {old: i + 1 for i, old in enumerate(order)})
    return {"title": _str(d.get("title") or topic, 300).rstrip("."), "annotation": _str(d.get("annotation"), 1500),
            "keywords": [str(k) for k in (d.get("keywords") or [])][:6], "parts": texts,
            "sources": [refs.tidy(sources[n - 1], refs.proper_words(texts)) for n in order]}


def _build_thesis(d: dict, lang: str, info: dict) -> tuple[bytes, int]:
    T = L.get(lang, L["uz"])
    C = F.WD_ALIGN_PARAGRAPH.CENTER
    doc = F.new_document(spacing=1.0, indent_cm=1.0, margins_mm=(20, 20, 20, 20))   # S10/S11: interval 1, 2 sm
    F.para(doc, d["title"].upper(), bold=True, indent=False, align=C, space_after=6)
    F.para(doc, info.get("fio") or F.BLANK, bold=True, italic=True, indent=False, align=C)
    org = ", ".join(x for x in (info.get("otm"), info.get("shahar")) if x) or F.BLANK
    F.para(doc, org, italic=True, indent=False, align=C, space_after=8)
    if d["annotation"]:
        F.para(doc, d["annotation"], lead={"uz": "Annotatsiya.", "ru": "Аннотация.", "en": "Abstract."}.get(lang, ""),
               italic=True, size=12)
    if d["keywords"]:
        F.para(doc, ", ".join(d["keywords"]) + ".", lead=T["kw"], italic=True, size=12, space_after=8)
    for lab, txt in zip(T["tez"], d["parts"]):
        if txt:
            _lead_body(doc, lab, txt)
    if d["sources"]:
        F.para(doc, T["lit"], bold=True, indent=False, align=C)
        for i, s in enumerate(d["sources"], 1):
            F.para(doc, f"{i}. {s.gost()}", size=12, align=F.WD_ALIGN_PARAGRAPH.LEFT)
    return _save(doc), max(1, math.ceil((sum(len(t) for t in d["parts"]) + 800) / 3000))


# ================================================================== esse
async def _essay(topic: str, lang: str, language: str, words: int | None = None) -> dict:
    ielts = lang == "en" or "ielts" in topic.lower()
    if ielts:
        sys = ("You write an IELTS Academic Writing Task 2 essay. Return JSON only: "
               '{"title":"...","paragraphs":["...", ...]}. 270–320 words, 4–5 paragraphs: introduction with a '
               "clear position, two body paragraphs each with one main idea, explanation and a specific example, "
               "conclusion restating the position. Formal discursive register, no headings, no bullet points, "
               "no markdown. English.")
        lo = 250
    else:
        sys = ("Sen esse yozasan (BMBA milliy sertifikat mezoni bo'yicha). Faqat JSON: "
               '{"title":"...","paragraphs":["...", ...]}. ' + _essay_len(words) + ', 5 xatboshi: kirish (muammo va tezis); '
               "birinchi qarash va uning dalillari; ikkinchi, qarama-qarshi qarash va uning dalillari; muallifning "
               "shaxsiy, asoslangan fikri; xulosa. Uslub to'liq publitsistik (badiiy yoki so'zlashuv emas), "
               "fikr takrorlanmasin. Sarlavhalar, ro'yxat va markdown yo'q. "
               f"Matn {language} tilida.")
        lo = max(150, int((words or 400) * 0.7))
    tok = max(2500, int((words or 400) * 4))
    d = await _ask(sys, f"Mavzu: {topic}", max_tokens=tok, temperature=0.75)
    paras = [_str(p, 3000) for p in (d.get("paragraphs") or []) if str(p).strip()]
    if sum(len(p.split()) for p in paras) < lo:
        d = await _ask(sys, f"Mavzu: {topic}\nMUHIM: matn juda qisqa bo'ldi, to'liq hajmda yoz.", max_tokens=2500)
        paras = [_str(p, 3000) for p in (d.get("paragraphs") or []) if str(p).strip()] or paras
    if not paras:
        raise ai.AIError("Esse matni tuzilmadi, mavzuni aniqroq yozib ko'ring.")
    return {"title": _str(d.get("title") or topic, 200).rstrip("."), "paragraphs": paras, "ielts": ielts}


def _essay_len(words: int | None) -> str:
    if not words:
        return "330–450 so'z"
    return f"{max(150, words - 50)}–{words + 50} so'z"


# Hujjatning standart hajmi (bet) — Spec.words shu hajmga mos o'lchangan. Foydalanuvchi boshqa bet
# so'rasa, bo'lim hajmi (va kerak bo'lsa bo'limlar soni) mutanosib o'zgaradi.
BASE_PAGES = {"doc:referat": 12, "doc:mustaqil_ish": 10, "doc:kurs_ishi": 30, "doc:diplom": 60,
              "doc:maqola": 8, "doc:tezis": 2}


def scaled(key: str, pages: int | None) -> Spec:
    """Foydalanuvchi so'ragan bet soniga moslangan Spec (asl SPECS o'zgarmaydi)."""
    from dataclasses import replace
    spec = SPECS[key]
    base = BASE_PAGES.get(key)
    if not pages or not base or pages == base:
        return spec
    f = pages / base
    if spec.kind == "tezis":
        return replace(spec, words=max(300, min(1300, int(400 * pages))))
    parts = spec.parts
    if spec.kind == "flat":
        if f >= 1.4:
            parts += 1
        elif f <= 0.75:
            parts = max(2, parts - 1)
        f = f * spec.parts / parts
    words = max(250, min(1800, int(round(spec.words * f))))
    return replace(spec, parts=parts, words=words)


def _build_essay(d: dict) -> tuple[bytes, int]:
    doc = F.new_document()
    F.para(doc, d["title"], bold=True, indent=False, align=F.WD_ALIGN_PARAGRAPH.CENTER, space_after=12)
    for p in d["paragraphs"]:
        F.para(doc, p)
    return _save(doc), _pages(sum(len(p) for p in d["paragraphs"]))


# ============================================================== kirish nuqtasi
def _fname(prefix: str, topic: str, ext: str = "docx") -> str:
    safe = re.sub(r"[^\w\s-]", "", topic)[:40].strip().replace(" ", "_") or prefix
    return f"{prefix}_{safe}.{ext}"


async def generate(key: str, topic: str, lang: str = "uz", info: dict | None = None,
                   progress: Progress = None, size: int | None = None) -> list[tuple[bytes, str, str]]:
    """[(fayl, nom, caption_html), ...] — birinchisi asosiy .docx; maqolada qo'shimcha .tex.
    `info` — titul/muallif maydonlari (otm, fakultet, kafedra, yonalish, fan, guruh, fio, rahbar, shahar)."""
    spec = scaled(key, size) if key in BASE_PAGES else SPECS[key]
    info = info or {}
    language = config.LANG_NAME.get(lang, "o'zbek")
    out: list[tuple[bytes, str, str]] = []
    n_refs = 0
    if spec.kind == "essay":
        d = await _essay(topic, lang, language, size)
        data, pages = await asyncio.to_thread(_build_essay, d)
        extra = f"{sum(len(p.split()) for p in d['paragraphs'])} so'z" + (" · IELTS Task 2" if d["ielts"] else "")
    elif spec.kind == "tezis":
        d = await _thesis(spec, topic, lang, language)
        data, pages = await asyncio.to_thread(_build_thesis, d, lang, info)
        n_refs, extra = len(d["sources"]), f"~{pages} bet"
    elif spec.kind == "imrad":
        d = await _article(spec, topic, lang, language, progress)
        data, pages = await asyncio.to_thread(_build_article, d, lang, info)
        n_refs, extra = len(d["sources"]), f"~{pages} bet · IMRAD · 3 tilda annotatsiya"
        try:
            from . import acta_tex
            tex = await acta_tex.build(d, lang, info)
            out.append((tex, _fname("acta_nuuz", topic, "tex"),
                        "📐 <b>Acta NUUz</b> (O'zMU xabarlari) jurnal shabloni bo'yicha LaTeX varianti — "
                        "ingliz tilida, preambula o'zgartirilmagan. MSC kodlari va Received/Accepted "
                        "sanalarini o'zingiz to'ldirasiz."))
        except Exception as e:  # noqa: BLE001 — .tex qo'shimcha; asosiy .docx baribir yuboriladi
            log.warning("Acta NUUz .tex tuzilmadi: %s", e)
    else:
        d = await _academic(spec, topic, lang, language, progress)
        data, pages = await asyncio.to_thread(_build_academic, spec, d, lang, info)
        n_refs, extra = len(d["sources"]), f"~{pages} bet"
    src = f" · {n_refs} ta real manba (matnda [n] havolalar)" if n_refs else ""
    caption = f"✅ <b>{html.escape(str(d['title']), quote=False)}</b>\n📄 {spec.name} — {extra}{src}"
    if needs_titul(key) and not info.get("fio"):
        caption += "\n✏️ Titul ma'lumotlarini kiritish: ⚙️ Sozlamalar → 🎓 Titul"
    return [(data, _fname(spec.prefix, topic), caption)] + out
