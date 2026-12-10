"""Acta NUUz (O'zMU xabarlari, «Exact sciences») jurnal shabloni bo'yicha maqola .tex —
plan/akademik-ishlar-standartlari.md §11.

Shablon (`assets/templates/acta_nuuz.tex`, 13.04.2026) preambulasi BAYT-BAYT saqlanadi
(geometriya, kolontitul, paketlar); `\\begin{document}` dan keyingi qism shablon
tuzilmasida qayta yoziladi: sarlavha + Received/Accepted izohi, mualliflar bloki,
ikki chiziq orasidagi Abstract / MSC (2020) / Key words, raqamsiz markaziy bo'limlar,
alifbo tartibidagi AMS-uslub REFERENCES va «Cite this article».

Shablon ingliz tilida va kirill harflari uchun shrift kodlashi (T2A) yo'q, shuning uchun
matn inglizchaga tarjima qilinadi, kirill harflari esa lotinga o'giriladi. MSC kodlari
AI tomonidan to'qilmaydi — muallif o'zi yozadi; son, yil va sanalarni tahririyat qo'yadi.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

from . import ai

TEMPLATE = Path(__file__).parent / "assets" / "templates" / "acta_nuuz.tex"
SECTIONS = ["Introduction", "Literature review and methods", "Results", "Discussion", "Conclusion"]

_CYR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюяў",
                ["a", "b", "v", "g", "d", "e", "yo", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
                 "t", "u", "f", "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya", "o'"]))
_CYR.update({"қ": "q", "ғ": "g'", "ҳ": "h"})
_TEX = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def latin(s: str) -> str:
    """Kirill → lotin (shablonda T2A yo'q); o'zbekcha ʻ ʼ ‘ ’ → '."""
    out = []
    for ch in str(s or ""):
        low = ch.lower()
        if low in _CYR:
            t = _CYR[low]
            out.append(t.capitalize() if ch != low and t else t)
        else:
            out.append(ch)
    return re.sub(r"[ʻʼ‘’`]", "'", "".join(out))


_SAFE = set("ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÑÒÓÔÕÖØÙÚÛÜÝßàáâãäåæçèéêëìíîïñòóôõöøùúûüýÿ")   # pdflatex utf8 + OT1 biladi
_PUNCT = {"–": "--", "—": "---", "‐": "-", "‑": "-", "−": "-", "“": "``", "”": "''", "«": "``", "»": "''",
          "„": ",,", "…": "...", "\u00a0": "~", "\u202f": " ", "•": "-", "·": ".",
          "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i"}


def _ascii(ch: str) -> str:
    """Shablon shrift kodlashi (OT1) bilmaydigan belgi → yaqin lotin harfi yoki tashlab yuboriladi
    (aks holda pdflatex «Unicode character not set up» bilan to'xtaydi)."""
    if ord(ch) < 128 or ch in _SAFE:
        return ch
    if ch in _PUNCT:
        return _PUNCT[ch]
    import unicodedata
    base = "".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) < 128)
    return base


def esc(s: str) -> str:
    """Oddiy matn → xavfsiz LaTeX (maxsus belgilar ekranlanadi, buyruq kiritib bo'lmaydi)."""
    s = latin(s)
    s = "".join(_TEX.get(c, c) for c in s)
    return "".join(_ascii(c) for c in s)


def preamble() -> str:
    """Shablonning `\\begin{document}\\n\\sloppy` gacha bo'lgan qismi — o'zgarishsiz."""
    raw = TEMPLATE.read_text(encoding="utf-8")
    i = raw.index("\\sloppy") + len("\\sloppy")
    return raw[:i] + "\n"


async def _to_english(texts: list[str]) -> list[str]:
    sys = ("Translate the text into formal academic English. Keep every citation marker like [3] or [2, 5] "
           "exactly where it is. Keep paragraph breaks (\\n). Return JSON only: {\"text\":\"...\"}.")
    sem = asyncio.Semaphore(3)

    async def one(t: str) -> str:
        if not t.strip():
            return t
        async with sem:
            d = await ai.complete(sys, t, json_mode=True, temperature=0.2, max_tokens=4096)
        return str((d or {}).get("text") or t) if isinstance(d, dict) else t
    return list(await asyncio.gather(*(one(t) for t in texts)))


def _initials(fio: str) -> str:
    """«Gaybullaev Rustamjon Kakhramonovich» → «Gaybullaev~R.K.» (Cite this article)."""
    t = latin(fio).split()
    if not t:
        return "Author~A."
    return t[0] + "~" + "".join(f"{x[0].upper()}." for x in t[1:3])


def render(title: str, abstract: str, keywords: list[str], sections: list[str], refs_ams: list[str],
           info: dict) -> str:
    fio = (info or {}).get("fio") or "Author Full Name"
    org = ", ".join(x for x in ((info or {}).get("otm"), (info or {}).get("shahar"), "Uzbekistan") if x)
    kw = ", ".join(esc(k).strip().rstrip(".").lower() for k in keywords if str(k).strip())
    body = []
    for name, text in zip(SECTIONS, sections):
        if not text.strip():
            continue
        body.append(f"\\begin{{center}}\n\\textbf{{{name}}}\n\\end{{center}}\n")
        body.append("\n\n".join(esc(p.strip()) for p in text.split("\n") if p.strip()) + "\n\n")
    refs_tex = "\n\n".join(f"\\item {r}" for r in refs_ams)
    t = esc(title)
    return (
        preamble()
        + "\n\\textcolor{red}{!!! PAY ATTENTION: PLEASE, DO NOT USE AUTOMATICAL NUMBERING FOR FORMULAS, "
          "DEFINITIONS, THEOREMS AND etc.!!!}\n\n"
        + "\\renewcommand{\\thefootnote}{}\n\\begin{center}\n"
        + f"\\textsc{{\\textbf{{{t}}}}}\\\\\n"
        + "\\footnotetext{\\textbf{Received:} dd.mm.yyyy, \\textbf{Accepted:} dd.mm.yyyy}\n\\medskip\n\n"
        + f"\\textsc{{\\textbf{{{esc(fio)}*\\footnote{{*Corresponding autor}}}}}}\\\\\n"
        + f"\\textsc{{{esc(org)}}}\\\\\n{{e-mail}}\\\\\n\\end{{center}}\n\n\n"
        + "\\noindent\\rule{\\linewidth}{1.0 pt} % Upper bold line\n\n\\begin{quote}\n"
        + f"\\textsc{{\\textcolor{{blue}}{{\\textbf{{Abstract.}}}}}}\n {esc(abstract)}\n\\\\ [6pt]\n"
        + "\\textcolor{blue}{\\textbf{MSC (2020): {00A00.}}} % TODO: o'z MSC 2020 kodlaringizni yozing\n"
        + "\\\\ [6pt]\n"
        + f"\\textit{{\\textcolor{{blue}}{{\\textbf{{Key words:}}}}}} {kw}.\n\\end{{quote}}\n\n\n"
        + "\\noindent\\rule{\\linewidth}{1.0 pt} % Lower bold line\n\n\\vspace{0.3cm}\n\n\\label{firstpage}\n\n\n"
        + "".join(body)
        + "\n\\begin{center}\\textbf{REFERENCES}\\end{center}\n\\begin{enumerate}\n\n"
        + refs_tex + "\n\n\\end{enumerate}\n\n\n\n\n\\textcolor{blue}{Cite this article}\n\n"
        + f"{_initials(fio)}~ {{\\textit{{{t}}}}},  \\textbf{{Acta~NUUz}},~ 2026, 2/**, pp. "
          "\\pageref{firstpage}-\\pageref{lastpage}.\n\n\n\n\\label{lastpage}\n\n\n\\end{document}\n"
    )


async def build(d: dict, lang: str, info: dict) -> bytes:
    """docs._article natijasi → .tex baytlari (UTF-8)."""
    meta = d.get("meta") or {}
    texts = [p["body"] for p in d["parts"]]
    if lang != "en":
        texts = await _to_english(texts)
    title = str(meta.get("title_en") or d["title"]) if lang != "en" else d["title"]
    abstract = str(meta.get("annotation_en") or "")
    keywords = [str(k) for k in (meta.get("keywords_en") or [])]
    refs_ams = [s.ams() for s in d["sources"]]
    return render(title, abstract, keywords, texts, refs_ams, info).encode("utf-8")
