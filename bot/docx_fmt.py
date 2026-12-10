"""Akademik .docx formati — O'zbekiston OTM uslubiy ko'rsatmalari bo'yicha
(plan/akademik-ishlar-standartlari.md §1, S1–S5):

A4; hoshiyalar chap 30, o'ng 15, tepa/past 20 mm; Times New Roman 14, interval 1,5;
xatboshi 1,25 sm; ikki tomonlama tekislash. Tarkibiy qismlar (KIRISH, boblar, XULOSA,
ADABIYOTLAR) KATTA HARFDA, qalin, o'rtada, nuqtasiz va yangi sahifadan. Sahifa raqami
pastda o'rtada; titul va mundarija sanaladi, lekin raqam qo'yilmaydi (kirish = 3).
"""
from __future__ import annotations

import re
from datetime import datetime

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Mm, Pt, RGBColor

FONT = "Times New Roman"
BLACK = RGBColor(0, 0, 0)
CHARS_PER_PAGE = 2100        # TNR 14, interval 1,5, shu hoshiyalarda: Pages'da o'lchangan (29,9k belgi → 15 bet matn)


def _fonts(rpr_owner, name: str = FONT) -> None:
    """Shriftni barcha yozuv tizimlari uchun qat'iy belgilash (mavzu shriftlari — Calibri — o'chadi)."""
    rpr = rpr_owner.get_or_add_rPr() if hasattr(rpr_owner, "get_or_add_rPr") else rpr_owner
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rf.attrib.pop(qn(a), None)
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(a), name)


def new_document(size: int = 14, spacing: float = 1.5, indent_cm: float = 1.25,
                 margins_mm: tuple = (20, 15, 20, 30)) -> Document:
    """margins_mm: (tepa, o'ng, past, chap)."""
    doc = Document()
    for s in doc.sections:
        s.page_width, s.page_height = Mm(210), Mm(297)
        s.top_margin, s.right_margin, s.bottom_margin, s.left_margin = (Mm(m) for m in margins_mm)
        s.footer_distance = Mm(10)
    st = doc.styles["Normal"]
    st.font.name, st.font.size, st.font.color.rgb = FONT, Pt(size), BLACK
    _fonts(st.element)
    pf = st.paragraph_format
    pf.line_spacing, pf.space_before, pf.space_after = spacing, Pt(0), Pt(0)
    pf.first_line_indent = Cm(indent_cm)
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.widow_control = True
    for name, center in (("Heading 1", True), ("Heading 2", False), ("Heading 3", False), ("Title", True)):
        h = doc.styles[name]
        h.font.name, h.font.size, h.font.bold, h.font.italic = FONT, Pt(size), True, False
        h.font.color.rgb = BLACK
        h.font.all_caps = False
        _fonts(h.element)
        hp = h.paragraph_format
        hp.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
        hp.first_line_indent = Cm(0) if center else Cm(indent_cm)
        hp.line_spacing = spacing
        hp.space_before = Pt(0) if name == "Heading 1" else Pt(12)
        hp.space_after = Pt(12) if name == "Heading 1" else Pt(6)
        hp.keep_with_next = True
        # Word «Heading» uslublaridagi pastki chiziq/rang chegarasi bo'lmasin
        ppr = h.element.get_or_add_pPr()
        for b in ppr.findall(qn("w:pBdr")):
            ppr.remove(b)
    return doc


_MD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")


def clean(text: str) -> str:
    """AI markdown qoldiqlari (**, ##, `) olib tashlanadi."""
    t = re.sub(r"^\s*#{1,6}\s*", "", str(text or ""), flags=re.M)
    # o' / g' va tutuq belgisi bitta hujjatda har xil (‘ ’ ʻ ʼ `) bo'lmasin — oddiy apostrof
    t = re.sub(r"(?<=\w)[‘’ʻʼ`´](?=\w)", "'", t)
    return t.replace("`", "").strip()


def para(doc, text: str, *, lead: str = "", align=None, indent: bool = True, italic: bool = False,
         bold: bool = False, size: int | None = None, space_after: int = 0, keep: bool = False):
    """Bitta xatboshi. `lead` — qalin boshlovchi so'z («Tadqiqot maqsadi.»). **x** — qalin."""
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    if not indent:
        p.paragraph_format.first_line_indent = Cm(0)
    if space_after:
        p.paragraph_format.space_after = Pt(space_after)
    if keep:
        p.paragraph_format.keep_with_next = True
    if lead:
        r = p.add_run(lead.rstrip() + " ")
        r.bold = True
        if size:
            r.font.size = Pt(size)
    pos = 0
    text = str(text or "")
    for m in _MD.finditer(text):
        if m.start() > pos:
            r = p.add_run(text[pos:m.start()])
            r.italic, r.bold = italic, bold
            if size:
                r.font.size = Pt(size)
        r = p.add_run(m.group(1) or m.group(2))
        r.bold, r.italic = True, italic
        if size:
            r.font.size = Pt(size)
        pos = m.end()
    if pos < len(text):
        r = p.add_run(text[pos:])
        r.italic, r.bold = italic, bold
        if size:
            r.font.size = Pt(size)
    return p


def body(doc, text: str, **kw) -> int:
    """Ko'p xatboshili matn; «- » bilan boshlangan qatorlar ro'yxat bandi bo'ladi. Belgilar soni qaytadi."""
    n = 0
    for line in clean(text).split("\n"):
        line = line.strip()
        if not line:
            continue
        if re.match(r"^[-•*–]\s+", line):
            line = "– " + re.sub(r"^[-•*–]\s+", "", line)
        para(doc, line, **kw)
        n += len(line)
    return n


def h1(doc, text: str, page_break: bool = True):
    h = doc.add_heading(text.strip().rstrip(".").upper(), level=1)
    h.paragraph_format.page_break_before = page_break
    return h


def h2(doc, text: str):
    return doc.add_heading(text.strip().rstrip("."), level=2)


def page_break(doc) -> None:
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _field(run, instr: str, placeholder: str = "") -> None:
    def fc(kind):
        e = OxmlElement("w:fldChar")
        e.set(qn("w:fldCharType"), kind)
        return e
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instr} "
    run._r.append(fc("begin"))
    run._r.append(it)
    run._r.append(fc("separate"))
    t = OxmlElement("w:t")
    t.text = placeholder
    run._r.append(t)
    run._r.append(fc("end"))


def numbered_section(doc):
    """Yangi bo'lim (yangi sahifadan): pastda o'rtada sahifa raqami. Oldingi bo'lim
    (titul, mundarija) raqamsiz qoladi, lekin sanaladi — kirish 3-betdan boshlanadi."""
    sec = doc.add_section(WD_SECTION.NEW_PAGE)
    ft = sec.footer
    ft.is_linked_to_previous = False
    p = ft.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Cm(0)
    r = p.add_run()
    r.font.size = Pt(12)
    _field(r, "PAGE", "3")
    first = doc.sections[0]
    first.footer.is_linked_to_previous = False
    return sec


def _toc_styles(doc, width):
    """Word'ning o'rnatilgan «toc 1/2» uslublari — maydon yangilanganda ham TNR 14 va nuqtali qator qoladi."""
    from docx.enum.style import WD_STYLE_TYPE
    out = []
    for lvl in (1, 2):
        name = f"toc {lvl}"
        try:
            st = doc.styles[name]
        except KeyError:
            st = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
            st.base_style = doc.styles["Normal"]
        st.font.name, st.font.size, st.font.bold = FONT, Pt(14), False
        _fonts(st.element)
        pf = st.paragraph_format
        pf.first_line_indent, pf.left_indent = Cm(0), Cm(0.75 * (lvl - 1))
        pf.alignment, pf.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
        # raqam uchun joy: matn o'ngdan 1 sm oldin buklanadi, raqam esa chetda turadi
        pf.right_indent = Cm(1)
        pf.tab_stops.add_tab_stop(width - Mm(1), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        out.append(st)
    return out


def toc(doc, title: str, entries: list[tuple[int, str, int]]) -> None:
    """Mundarija: Word TOC maydoni, ichi oldindan to'ldirilgan (Telegram/telefon ko'rinishida
    ham bo'sh bo'lmaydi); Word ochilganda haqiqiy betlar bilan yangilaydi."""
    # sarlavha oddiy xatboshi: Heading bo'lsa, Word/Pages «MUNDARIJA» ning o'zini ham ro'yxatga qo'shadi
    para(doc, title.upper(), bold=True, indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=12)
    sec = doc.sections[-1]
    width = sec.page_width - sec.left_margin - sec.right_margin
    styles = _toc_styles(doc, width)
    paras = []
    for level, text, page in entries:
        p = doc.add_paragraph(style=styles[min(level, 2) - 1])
        p.add_run(f"{text}\t{page}")
        paras.append(p)
    if not paras:
        return
    # maydon: birinchi qatorning boshida begin…separate, oxirgisining oxirida end
    first, last = paras[0], paras[-1]

    def fc(kind):
        e = OxmlElement("w:fldChar")
        e.set(qn("w:fldCharType"), kind)
        return e
    r0 = OxmlElement("w:r")
    r0.append(fc("begin"))
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = ' TOC \\o "1-2" \\h \\z \\u '
    r0.append(it)
    r0.append(fc("separate"))
    first._p.insert(1 if first._p.pPr is not None else 0, r0)
    r1 = OxmlElement("w:r")
    r1.append(fc("end"))
    last._p.append(r1)
    # Word ochilganda maydonlarni (betlar) yangilasin
    settings = doc.settings.element
    if settings.find(qn("w:updateFields")) is None:
        u = OxmlElement("w:updateFields")
        u.set(qn("w:val"), "true")
        settings.append(u)


# ------------------------------------------------------------------ titul
TITUL = {
    "uz": {"country": "O'ZBEKISTON RESPUBLIKASI", "ministry": "OLIY TA'LIM, FAN VA INNOVATSIYALAR VAZIRLIGI",
           "fak": "fakulteti", "kaf": "kafedrasi", "yon": "ta'lim yo'nalishi", "fan": "Fan", "mavzu": "Mavzu",
           "bajardi": "Bajardi", "guruh": "guruh talabasi", "rahbar": "Ilmiy rahbar", "tekshirdi": "Tekshirdi",
           "topshirish": "Topshirish sanasi", "himoya": "Himoya sanasi", "baho": "Baho",
           "manuscript": "Qo'lyozma huquqida", "bmi_for": "bakalavr darajasini olish uchun yozilgan",
           "otm": "[OTM nomi]", "year": "yil"},
    "ru": {"country": "РЕСПУБЛИКА УЗБЕКИСТАН", "ministry": "МИНИСТЕРСТВО ВЫСШЕГО ОБРАЗОВАНИЯ, НАУКИ И ИННОВАЦИЙ",
           "fak": "факультет", "kaf": "кафедра", "yon": "направление образования", "fan": "Дисциплина",
           "mavzu": "Тема", "bajardi": "Выполнил(а)", "guruh": "студент(ка) группы", "rahbar": "Научный руководитель",
           "tekshirdi": "Проверил", "topshirish": "Дата сдачи", "himoya": "Дата защиты", "baho": "Оценка",
           "manuscript": "На правах рукописи", "bmi_for": "на соискание степени бакалавра",
           "otm": "[Название вуза]", "year": "г."},
    "en": {"country": "REPUBLIC OF UZBEKISTAN", "ministry": "MINISTRY OF HIGHER EDUCATION, SCIENCE AND INNOVATION",
           "fak": "Faculty", "kaf": "Department", "yon": "programme", "fan": "Subject", "mavzu": "Topic",
           "bajardi": "Author", "guruh": "group", "rahbar": "Supervisor", "tekshirdi": "Reviewed by",
           "topshirish": "Submitted", "himoya": "Defended", "baho": "Grade",
           "manuscript": "As a manuscript", "bmi_for": "submitted for the Bachelor's degree",
           "otm": "[University]", "year": ""},
}
BLANK = "____________________"


def _tline(doc, text: str, *, bold=False, size=14, align=WD_ALIGN_PARAGRAPH.CENTER, before=0, caps=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.alignment, pf.first_line_indent, pf.line_spacing = align, Cm(0), 1.15
    pf.space_before = Pt(before)
    r = p.add_run(text.upper() if caps else text)
    r.bold, r.font.size = bold, Pt(size)
    return p


def titul(doc, kind: str, lang: str, title: str, info: dict) -> None:
    """Titul varaq (§10). `kind`: referat | mustaqil_ish | kurs_ishi | diplom.
    `info` — foydalanuvchi bergan maydonlar; berilmaganlari bo'sh chiziq bo'lib qoladi."""
    L = TITUL.get(lang, TITUL["uz"])
    g = lambda k: (info or {}).get(k, "").strip()  # noqa: E731
    if kind == "diplom":
        _tline(doc, L["manuscript"], size=12, align=WD_ALIGN_PARAGRAPH.RIGHT)
    _tline(doc, L["country"], bold=True)
    _tline(doc, L["ministry"], bold=True)
    _tline(doc, g("otm") or L["otm"], bold=True, before=6, caps=True)
    if g("fakultet"):
        _tline(doc, f"{g('fakultet')} {L['fak']}" if lang == "uz" else f"{L['fak']} {g('fakultet')}",
               size=13, before=6)
    if g("kafedra"):
        _tline(doc, f"{g('kafedra')} {L['kaf']}" if lang == "uz" else f"{L['kaf']} {g('kafedra')}", size=13)
    if g("yonalish"):
        _tline(doc, f"{g('yonalish')} {L['yon']}" if lang == "uz" else f"{L['yon']}: {g('yonalish')}",
               size=13, before=6)

    from .docs import TYPE_TITLE
    big = TYPE_TITLE.get(kind, {}).get(lang) or TYPE_TITLE.get(kind, {}).get("uz", kind.upper())
    _tline(doc, big, bold=True, size=20, before=90)
    if kind == "diplom" and g("yonalish"):
        _tline(doc, f"({g('yonalish')} {L['yon']} {L['bmi_for']})", size=12)
    if g("fan") and kind != "diplom":
        _tline(doc, f"{L['fan']}: {g('fan')}", size=14, before=12)
    _tline(doc, f"{L['mavzu']}: «{title}»", bold=True, size=16, before=12)

    right = WD_ALIGN_PARAGRAPH.LEFT
    who = g("fio") or BLANK
    grp = f"{g('guruh')}-{L['guruh']} " if g("guruh") else ""
    blk = [(f"{L['bajardi']}:", f"{grp}{who}"),
           (f"{L['rahbar'] if kind in ('kurs_ishi', 'diplom') else L['tekshirdi']}:", g("rahbar") or BLANK)]
    if kind == "kurs_ishi":
        blk += [(f"{L['topshirish']}:", "«___» ________ 20__"), (f"{L['himoya']}:", "«___» ________ 20__"),
                (f"{L['baho']}:", "________")]
    for i, (k, v) in enumerate(blk):
        p = _tline(doc, "", align=right, before=90 if i == 0 else 4)
        p.paragraph_format.left_indent = Cm(8)
        r = p.add_run(k + " ")
        r.bold, r.font.size = True, Pt(14)
        r = p.add_run(v)
        r.font.size = Pt(14)
    year = datetime.now().year
    city = g("shahar")   # taxmin qilinmaydi: talaba boshqa shahardan bo'lishi mumkin
    _tline(doc, f"{city} – {year}" if city else str(year), bold=True, before=120)
