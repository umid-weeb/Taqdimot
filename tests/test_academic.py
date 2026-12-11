"""Akademik ishlar standarti — tarmoqsiz testlar (plan/akademik-ishlar-standartlari.md)."""
import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from bot import acta_tex, ai, docs, krosvord, refs, titul  # noqa: E402
from bot.infografika import _grounded  # noqa: E402

SRC = [refs.Source(kind="article", title=f"Work {i}", year=2020 + i, authors=[f"Author{i} A."], venue="J. Econ",
                   volume="3", issue="1", pages="10–20", lang="en") for i in range(1, 7)]


def test_uncited_sources_dropped_and_renumbered_by_first_mention():
    texts = ["Fikr [3]. Boshqa [5, 3].", "Yana [1] va to'qilgan [42]."]
    out, used = refs.finalize(texts, SRC)
    assert [s.title for s in used] == ["Work 3", "Work 5", "Work 1"]
    assert out[0] == "Fikr [1]. Boshqa [1, 2]."
    assert out[1] == "Yana [3] va to'qilgan."          # ro'yxatda yo'q raqam havoladan olib tashlanadi


def test_alphabetical_order_for_journals():
    src = [refs.Source(kind="article", title="t", authors=[a]) for a in ("Zaripov A.", "Abdullaev B.")]
    out, used = refs.finalize(["[1] va [2]"], src, alphabetical=True)
    assert [s.authors[0] for s in used] == ["Abdullaev B.", "Zaripov A."] and out == ["[2] va [1]"]


def test_gost_record_and_author_names():
    s = refs.Source(kind="article", title="Digital economy", year=2023, authors=["Smith J. A.", "Karimov A. B."],
                    venue="World Econ. Bull", volume="16", issue="2", pages="38–40", lang="uz", doi="10.1/x")
    assert s.gost() == ("Smith J. A., Karimov A. B. Digital economy // World Econ. Bull. — 2023. — Vol. 16, № 2. "
                        "— B. 38–40. — DOI: 10.1/x")
    assert refs.gost_name("Chukwuemeka Ifeanyi Eze PhD") == "Eze C. I."
    assert refs.gost_name("Olimova Lola Erkinovna") == "Olimova L. E."
    assert refs.gost_name("Mo'minova Dilnoza D.") == "Mo'minova D. D."
    assert refs.gost_name("A B C D E F") == ""         # bitta «muallif» ichida butun ro'yxat


def test_titul_parse_positional_and_labelled():
    info = titul.parse("TDIU\nRaqamli iqtisodiyot\n-\nIqtisodiyot\n\nRI-21")
    assert info == {"otm": "TDIU", "fakultet": "Raqamli iqtisodiyot", "yonalish": "Iqtisodiyot", "fan": "RI-21"}
    info = titul.parse("F.I.Sh.: Karimov Aziz\nIlmiy rahbar: dots. Rahimova N.\nShahar: Samarqand")
    assert info == {"fio": "Karimov Aziz", "rahbar": "dots. Rahimova N.", "shahar": "Samarqand"}
    assert titul.loads(titul.dumps({"otm": "<b>X</b>", "evil": "y"})) == {"otm": "<b>X</b>"}
    assert "<" not in titul.parse("<script>alert(1)</script>")["otm"]
    old = {"otm": "TDIU", "fio": "Karimov A."}
    assert titul.merge(old, "Shahar: Samarqand") == {"otm": "TDIU", "fio": "Karimov A.", "shahar": "Samarqand"}
    assert titul.merge(old, "SamDU\nTarix") == {"otm": "SamDU", "fakultet": "Tarix"}


def test_krosvord_keeps_uzbek_letters_in_one_cell():
    assert krosvord._norm_word("O'qituvchi") == ("O'", "Q", "I", "T", "U", "V", "C", "H", "I")
    assert krosvord._norm_word("ma'no") == ("M", "A", "N", "O")       # tutuq belgisi katak olmaydi
    assert krosvord._stem_in_clue(krosvord._norm_word("kitob"), "Kitoblar saqlanadigan joy")


def test_extract_json_keeps_closing_bracket_of_arrays():
    assert ai.extract_json('[{"a": 1},\n {"b": {"c": 2}}\n]') == [{"a": 1}, {"b": {"c": 2}}]
    assert ai.extract_json('text {"x": [1, 2]} tail') == {"x": [1, 2]}


def test_infografika_numbers_must_be_in_the_source():
    src = [refs.Source(kind="web", title="X", abstract="Aholi 37 543 200 kishi, internet 72% ga yetdi.")]
    assert _grounded({"value": "72%", "src": 1}, src)
    assert _grounded({"value": "37 543 200", "src": 1}, src)
    assert not _grounded({"value": "99%", "src": 1}, src)
    assert not _grounded({"value": "72%", "src": 3}, src)


def test_tex_keeps_preamble_and_escapes_everything():
    tex = acta_tex.render("Title & 50% $x$", "Abstract — test ‐ ł", ["k1", "k2"],
                          ["Intro [1].", "", "Res", "Disc", "Concl"], [SRC[0].ams()], {"fio": "Karimov Aziz Botir"})
    tpl = acta_tex.TEMPLATE.read_text(encoding="utf-8")
    assert tex.startswith(tpl[: tpl.index("\\sloppy") + 7])
    body = tex[tpl.index("\\sloppy") + 7:]
    assert "Title \\& 50\\% \\$x\\$" in body and "Literature review" not in body   # bo'sh bo'lim chiqmaydi
    assert all(ord(c) < 128 for c in body), "pdflatex OT1 bilmaydigan belgi qoldi"
    flat = re.sub(r"\\[{}]", "", body)
    assert flat.count("{") == flat.count("}")
    assert "10--20" in body and "--- " not in SRC[0].ams()
    assert "Karimov~A.B." in body


def _fake_academic(spec):
    o = {"title": "Sinov mavzusi", "chapters": [{"title": "Nazariy asoslar", "sections": ["Tushuncha", "Tasnif"]},
                                                {"title": "Tahlil", "sections": ["Holat", "Takliflar"]}]}
    jobs = [(0, "", "Tushuncha"), (0, "", "Tasnif"), (1, "", "Holat"), (1, "", "Takliflar")]
    parts = [{"body": ("Matn jumlasi [1]. " * 60 + "\n") * 3, "gist": "g"} for _ in jobs]
    intro = {"dolzarblik": "Dolzarb.", "organilganlik": "O'rganilgan [1].", "maqsad": "Maqsad.",
             "vazifalar": "- bir\n- ikki", "obyekt": "O.", "predmet": "P.", "usullar": "U."}
    fin = {"conclusion": "Xulosa.", "chapter_summaries": ["S1", "S2"], "annotation": "Annot."}
    return {"outline": o, "title": o["title"], "jobs": jobs, "parts": parts, "intro": intro, "final": fin,
            "sources": SRC[:1]}


def test_course_work_layout_follows_the_standard():
    spec = docs.SPECS["doc:kurs_ishi"]
    data, pages = docs._build_academic(spec, _fake_academic(spec), "uz", {"otm": "TDIU", "fio": "Karimov A."})
    d = Document(io.BytesIO(data))
    normal = d.styles["Normal"]
    assert normal.font.name == "Times New Roman" and normal.font.size.pt == 14
    assert round(normal.paragraph_format.first_line_indent.cm, 2) == 1.25
    assert normal.paragraph_format.line_spacing == 1.5
    s0, s1 = d.sections[0], d.sections[1]
    assert round(s0.left_margin.mm) == 30 and round(s0.right_margin.mm) == 15 and round(s0.top_margin.mm) == 20
    # titul+mundarija raqamsiz, kirishdan boshlab pastda sahifa raqami
    assert "PAGE" not in s0.footer._element.xml and "PAGE" in s1.footer._element.xml
    heads = [(p.style.name, p.text) for p in d.paragraphs if p.style.name.startswith("Heading")]
    assert heads[0] == ("Heading 1", "KIRISH")
    assert ("Heading 1", "I BOB. NAZARIY ASOSLAR") in heads and ("Heading 2", "1.1. Tushuncha") in heads
    assert heads[-1] == ("Heading 1", "FOYDALANILGAN ADABIYOTLAR RO'YXATI")
    assert not any(t == "MUNDARIJA" for _, t in heads)            # mundarija o'zini ro'yxatga qo'shmasin
    texts = [p.text for p in d.paragraphs]
    assert any(t.startswith("Birinchi bob bo'yicha xulosa.") for t in texts)
    assert any("1 ta manbadan" in t for t in texts)                # «Ishning tuzilishi» haqiqiy sanoq
    assert "TOC \\o" in d.element.xml and d.settings.element.find(qn("w:updateFields")) is not None
    assert "KURS ISHI" in texts and any("Topshirish sanasi" in t for t in texts)
    assert pages >= 5


def test_diploma_title_and_annotation():
    spec = docs.SPECS["doc:diplom"]
    data, _ = docs._build_academic(spec, _fake_academic(spec), "uz", {})
    texts = [p.text for p in Document(io.BytesIO(data)).paragraphs]
    assert "BITIRUV MALAKAVIY ISHI" in texts and "Qo'lyozma huquqida" in texts and "ANNOTATSIYA" in texts
    assert "XULOSA VA TAKLIFLAR" in texts
    assert any(t.startswith("[OTM") for t in texts)                # berilmagan maydon — to'ldiriladigan joy


def test_uzbek_patronymic_and_org_authors():
    assert refs.gost_name("Abdujabborova Malika Alisher qizi") == "Abdujabborova M. A."
    assert refs.gost_name("Sobirov Bekzod Komil o‘g‘li") == "Sobirov B. K."
    assert refs.gost_name("WIUT Knowledge Production Centre") == ""


def test_all_caps_titles_become_sentence_case_with_proper_nouns():
    texts = ["O'zbekistonda raqamli iqtisodiyot rivojlanmoqda. Amir Temur davrida soliq bor edi. Toshkent shahri."]
    src = [refs.Source(kind="article", title="RAQAMLI IQTISODIYOTNING O’ZBEKISTONDAGI HOLATI",
                       venue="MUHANDISLIK VA IQTISODIYOT", authors=["Toshov M."]),
           refs.Source(kind="article", title="Digital economy in Uzbekistan", venue="World Econ. Bull")]
    _, used = refs.finalize(["Fikr [1] va [2]."] + texts, src)
    assert used[0].title == "Raqamli iqtisodiyotning O’zbekistondagi holati"
    assert used[0].venue == "Muhandislik va Iqtisodiyot"
    assert used[1].title == "Digital economy in Uzbekistan" and used[1].venue == "World Econ. Bull"
    assert src[0].title.isupper()                     # asl manba o'zgarmaydi


def test_all_caps_surname():
    assert refs.gost_name("MELNIK Y.") == "Melnik Y."
    assert refs.gost_name("GANIEV Bobur M.") == "Ganiev B. M."
