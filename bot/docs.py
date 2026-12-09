"""Hujjat generatori — insho/essey + ilmiy hujjatlar (referat, mustaqil ish, kurs ishi,
diplom, maqola, tezis). AI tuzilgan matn beradi; python-docx .docx yig'adi (titul varaq,
mundarija, kirish/xulosa, foydalanilgan adabiyotlar — hujjat turiga qarab). AI yo'q → AIError.
"""
from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from datetime import datetime

from . import ai, config


@dataclass
class Spec:
    name: str          # foydalanuvchiga ko'rinadigan nom
    title_page: bool   # titul varaq
    toc: bool          # mundarija
    intro_outro: bool  # kirish + xulosa
    references: bool   # foydalanilgan adabiyotlar
    article: bool      # maqola (annotatsiya + kalit so'zlar)
    sections: int      # asosiy bo'limlar soni (AI uchun yo'riqnoma)
    prefix: str        # fayl nomi


SPECS: dict[str, Spec] = {
    "tool:insho":        Spec("Insho / Essey", False, False, False, False, False, 3, "insho"),
    "doc:referat":       Spec("Referat", True, True, True, True, False, 4, "referat"),
    "doc:mustaqil_ish":  Spec("Mustaqil ish", True, True, True, True, False, 4, "mustaqil_ish"),
    "doc:kurs_ishi":     Spec("Kurs ishi", True, True, True, True, False, 5, "kurs_ishi"),
    "doc:diplom":        Spec("Diplom ishi", True, True, True, True, False, 6, "diplom_ishi"),
    "doc:maqola":        Spec("Ilmiy maqola", False, False, True, True, True, 3, "maqola"),
    "doc:tezis":         Spec("Tezis", False, False, False, True, True, 2, "tezis"),
}


# Hujjat turi nomi — titul varaqdagi katta sarlavha uchun (generatsiya tilida).
TYPE_NAME = {
    "tool:insho":       {"ru": "ЭССЕ", "en": "ESSAY"},
    "doc:referat":      {"ru": "РЕФЕРАТ", "en": "ABSTRACT PAPER"},
    "doc:mustaqil_ish": {"ru": "САМОСТОЯТЕЛЬНАЯ РАБОТА", "en": "INDEPENDENT WORK"},
    "doc:kurs_ishi":    {"ru": "КУРСОВАЯ РАБОТА", "en": "COURSE WORK"},
    "doc:diplom":       {"ru": "ДИПЛОМНАЯ РАБОТА", "en": "DIPLOMA THESIS"},
    "doc:maqola":       {"ru": "НАУЧНАЯ СТАТЬЯ", "en": "SCIENTIFIC ARTICLE"},
    "doc:tezis":        {"ru": "ТЕЗИСЫ", "en": "THESIS"},
}


def is_doc(key: str) -> bool:
    return key in SPECS


# Tuzilma sarlavhalari — generatsiya tiliga qarab (AI kontent + struktura bir tilda bo'lsin).
LABELS = {
    "uz": {"country": "O'ZBEKISTON RESPUBLIKASI", "edu": "OLIY TA'LIM MUASSASASI",
           "mavzu": "Mavzu", "bajardi": "Bajardi", "tekshirdi": "Tekshirdi", "yil": "yil",
           "mundarija": "MUNDARIJA", "kirish": "Kirish", "xulosa": "Xulosa",
           "KIRISH": "KIRISH", "XULOSA": "XULOSA", "ADAB": "FOYDALANILGAN ADABIYOTLAR",
           "adab": "Foydalanilgan adabiyotlar", "annot": "Annotatsiya",
           "keywords": "Kalit so'zlar", "bolim": "Bo'lim"},
    "ru": {"country": "РЕСПУБЛИКА УЗБЕКИСТАН", "edu": "ВЫСШЕЕ УЧЕБНОЕ ЗАВЕДЕНИЕ",
           "mavzu": "Тема", "bajardi": "Выполнил", "tekshirdi": "Проверил", "yil": "год",
           "mundarija": "СОДЕРЖАНИЕ", "kirish": "Введение", "xulosa": "Заключение",
           "KIRISH": "ВВЕДЕНИЕ", "XULOSA": "ЗАКЛЮЧЕНИЕ", "ADAB": "СПИСОК ЛИТЕРАТУРЫ",
           "adab": "Список литературы", "annot": "Аннотация",
           "keywords": "Ключевые слова", "bolim": "Раздел"},
    "en": {"country": "REPUBLIC OF UZBEKISTAN", "edu": "HIGHER EDUCATION INSTITUTION",
           "mavzu": "Topic", "bajardi": "Author", "tekshirdi": "Reviewed by", "yil": "",
           "mundarija": "CONTENTS", "kirish": "Introduction", "xulosa": "Conclusion",
           "KIRISH": "INTRODUCTION", "XULOSA": "CONCLUSION", "ADAB": "REFERENCES",
           "adab": "References", "annot": "Abstract",
           "keywords": "Keywords", "bolim": "Section"},
}


def _sys(spec: Spec, language: str) -> str:
    extra = []
    if spec.intro_outro:
        extra.append('"intro" (kirish, 1-2 abzats) va "conclusion" (xulosa, 1-2 abzats)')
    if spec.references:
        extra.append('"references" (5-8 ta real uslubdagi manba)')
    if spec.article:
        extra.append('"annotation" (3-4 jumla) va "keywords" (5-7 kalit so\'z massiv)')
    tail = (" Qo'shimcha: " + ", ".join(extra) + ".") if extra else ""
    return (
        f"Sen akademik '{spec.name}' hujjatini yozasan. Faqat JSON qaytar: "
        '{"title":"...","intro":"...","sections":[{"heading":"...","body":"..."}],'
        '"conclusion":"...","references":["..."],"annotation":"...","keywords":["..."]}. '
        f"Qoidalar: title mavzuга mos ilmiy sarlavha; sections — {spec.sections} ta bo'lim, "
        "har birida heading (ilmiy bo'lim nomi) va body (3-5 to'liq abzats, chuqur mazmunli matn, "
        "mavzuni haqiqatan ochib beradigan). Yuzaki yozma, aniq faktlar va tahlil bo'lsin." + tail +
        f" MUHIM: butun hujjat matni (title, heading, body, intro, conclusion, annotation, "
        f"keywords, references) {language} tilida bo'lsin."
    )


async def _content(spec: Spec, topic: str, language: str) -> dict:
    d = await ai.complete(_sys(spec, language), f"Mavzu: {topic}", json_mode=True, temperature=0.65, max_tokens=4096)
    if not isinstance(d, dict) or not d.get("sections"):
        raise ai.AIError("Hujjat matni tuzilmadi, mavzuni aniqroq yozib ko'ring.")
    d["sections"] = [s for s in d["sections"] if isinstance(s, dict) and s.get("body")]
    if not d["sections"]:
        raise ai.AIError("Hujjat matni bo'sh qaytdi, qayta urinib ko'ring.")
    d.setdefault("title", topic)
    return d


def _body_paragraphs(doc, text: str, style_font: int = 12) -> None:
    from docx.shared import Pt
    for para in str(text).split("\n"):
        para = para.strip()
        if not para:
            continue
        p = doc.add_paragraph()
        p.paragraph_format.first_line_indent = Pt(18)
        p.paragraph_format.line_spacing = 1.5
        run = p.add_run(para)
        run.font.size = Pt(style_font)


def _build(spec: Spec, topic: str, d: dict, lang: str = "uz", type_title: str = "") -> bytes:
    L = LABELS.get(lang, LABELS["uz"])
    type_title = type_title or spec.name.upper()
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    for s in doc.sections:
        s.top_margin = s.bottom_margin = Pt(56)
        s.left_margin = Pt(85)
        s.right_margin = Pt(42)
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)

    title = d.get("title", topic)
    year = datetime.now().year

    # ---- titul varaq ----
    if spec.title_page:
        for _ in range(3):
            doc.add_paragraph()
        for line in (L["country"], L["edu"]):
            p = doc.add_paragraph(line)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.runs[0].font.size = Pt(13)
            p.runs[0].font.bold = True
        for _ in range(4):
            doc.add_paragraph()
        p = doc.add_paragraph(type_title)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.runs[0].font.size = Pt(20)
        p.runs[0].font.bold = True
        p = doc.add_paragraph(f"{L['mavzu']}: {title}")
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.runs[0].font.size = Pt(15)
        for _ in range(6):
            doc.add_paragraph()
        for line in (f"{L['bajardi']}: ______________________", f"{L['tekshirdi']}: ______________________"):
            p = doc.add_paragraph(line)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            p.runs[0].font.size = Pt(12)
        for _ in range(3):
            doc.add_paragraph()
        p = doc.add_paragraph(f"{year}-{L['yil']}" if L["yil"] else str(year))
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        doc.add_page_break()

    # ---- mundarija ----
    if spec.toc:
        h = doc.add_heading(L["mundarija"], level=1)
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER
        items = (([L["kirish"]] if spec.intro_outro else [])
                 + [s.get("heading") or L["bolim"] for s in d["sections"]])
        items += ([L["xulosa"]] if spec.intro_outro else []) + ([L["adab"]] if spec.references else [])
        for i, it in enumerate(items, 1):
            doc.add_paragraph(f"{i}. {it}")
        doc.add_page_break()

    # ---- sarlavha (titul yo'q bo'lsa) ----
    if not spec.title_page:
        h = doc.add_heading(title, level=0)
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # ---- maqola: annotatsiya + kalit so'zlar ----
    if spec.article:
        if d.get("annotation"):
            p = doc.add_paragraph()
            p.add_run(f"{L['annot']}. ").bold = True
            p.add_run(str(d["annotation"]))
        if d.get("keywords"):
            kw = ", ".join(str(k) for k in d["keywords"])
            p = doc.add_paragraph()
            p.add_run(f"{L['keywords']}: ").bold = True
            p.add_run(kw)
        doc.add_paragraph()

    # ---- kirish ----
    if spec.intro_outro and d.get("intro"):
        doc.add_heading(L["KIRISH"], level=1)
        _body_paragraphs(doc, d["intro"])

    # ---- asosiy bo'limlar ----
    for i, s in enumerate(d["sections"], 1):
        heading = s.get("heading") or L["bolim"]
        doc.add_heading(f"{i}. {heading}", level=1)
        _body_paragraphs(doc, s.get("body", ""))

    # ---- xulosa ----
    if spec.intro_outro and d.get("conclusion"):
        doc.add_heading(L["XULOSA"], level=1)
        _body_paragraphs(doc, d["conclusion"])

    # ---- adabiyotlar ----
    if spec.references and d.get("references"):
        doc.add_heading(L["ADAB"], level=1)
        for i, ref in enumerate(d["references"], 1):
            doc.add_paragraph(f"{i}. {ref}")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def generate(key: str, topic: str, lang: str = "uz") -> tuple[bytes, str, str]:
    """(docx_bytes, filename, caption_html). Noma'lum key → KeyError oldini olamiz."""
    spec = SPECS[key]
    language = config.LANG_NAME.get(lang, "o'zbek")
    type_title = TYPE_NAME.get(key, {}).get(lang, "") or spec.name.upper()
    d = await _content(spec, topic, language)
    data = await asyncio.to_thread(_build, spec, topic, d, lang, type_title)   # python-docx — thread'da
    import re
    safe = re.sub(r"[^\w\s-]", "", topic)[:40].strip().replace(" ", "_") or spec.prefix
    fname = f"{spec.prefix}_{safe}.docx"
    caption = f"✅ <b>{d.get('title', topic)}</b>\n📄 {spec.name} — tayyor!"
    return data, fname, caption
