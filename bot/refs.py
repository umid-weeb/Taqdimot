"""Real manbalar — akademik hujjatlar uchun (plan/akademik-ishlar-standartlari.md, P0-1).

AI adabiyot ro'yxatini o'zi to'qimaydi: manbalar OpenAlex (ochiq ilmiy bazadan, 250 mln+
ish, kalitsiz) va Wikipedia'dan olinadi, AI esa matnda faqat shu raqamlangan manbalarga
[n] bilan tayanadi. Ishda havola qilinmagan manba ro'yxatga kirmaydi (S1, S3) —
`renumber` havola qilinmaganlarni olib tashlaydi va qolganlarini qayta raqamlaydi.

Tarmoq yo'q yoki baza javob bermasa — bo'sh ro'yxat (hujjat baribir yoziladi, faqat
manbasiz); bu modul hech qachon generatsiyani yiqitmaydi.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

import httpx

log = logging.getLogger("buyurtma.refs")

OPENALEX = "https://api.openalex.org/works"
WIKI_API = "https://{lang}.wikipedia.org/w/api.php"
# Wikimedia robot siyosati: UA da aloqa manzili bo'lmasa 403 (https://w.wiki/4wJS)
UA = "BuyurtmaBot/1.0 (https://github.com/umid-weeb/Taqdimot; academic references)"
TIMEOUT = 12.0

# OpenAlex til kodi → bet qisqartmasi (GOST 7.1: manba tilida)
_PAGE = {"uz": "B.", "ru": "С.", "kk": "Б.", "uk": "С."}
_PATRONYMIC = re.compile(r"(ovich|evich|ovna|evna|vich|vna|qizi|kizi|o'g'li|ogli|ugli|вич|вна|кизи|угли)$", re.I)
_TITLES = re.compile(r"^(phd|ph\.d\.?|dr\.?|prof\.?|md|dsc|mba|msc|bsc|jr\.?|sr\.?|ii|iii)$", re.I)
# o'zbekcha ota ismi belgisi alohida so'z bo'lib keladi («Alisher qizi», «Komil o‘g‘li», «ўғли»):
# u initsialga aylanmasin («Abdujabborova M. A. Q.» emas, «Abdujabborova M. A.»).
_APOS = str.maketrans({c: "'" for c in "‘’ʻʼ`´"})
_PATRO_WORD = re.compile(r"^(qizi|kizi|qiziy|o'g'li|o'gli|ogli|ugli|ўғли|угли|ўгли|угли|қизи|кизи)$", re.I)
# muallif o'rnida tashkilot — ro'yxatda «Centre W. K. P.» kabi buzuq ism bo'lib chiqardi
_ORG_WORD = re.compile(r"(centre|center|universit|institut|academy|akademiya|ministry|vazirlig|department|"
                       r"laborator|committee|council|association|organi[sz]ation|team|group|bank|"
                       r"agency|company|ltd|inc\.?)$", re.I)


@dataclass
class Source:
    kind: str                       # article | book | book-chapter | web
    title: str
    year: int | None = None
    authors: list[str] = field(default_factory=list)   # «Familiya I. O.» shaklida
    venue: str = ""                 # jurnal / nashriyot / sayt
    volume: str = ""
    issue: str = ""
    pages: str = ""
    doi: str = ""
    url: str = ""
    lang: str = ""
    abstract: str = ""              # AI uchun mazmun (ro'yxatga chiqmaydi)

    # ---------------------------------------------------------------- formatlar
    def gost(self, accessed: str = "") -> str:
        """GOST 7.1-2003 qolipi (O'zbekiston qabul qilgan, S6): «Muallif. Nom // Jurnal. — Yil. — №. — B.»"""
        accessed = accessed or datetime.now().strftime("%d.%m.%Y")
        if self.kind == "web":
            return f"{self.title} // {self.venue}. — URL: {self.url} (murojaat sanasi: {accessed})."
        more = " va boshq." if len(self.authors) > 3 else ""
        head = (", ".join(self.authors[:3]) + more + " ") if self.authors else ""
        p = _PAGE.get(self.lang, "P.")
        if self.kind == "article":
            parts = [f"{head}{self.title}"]
            tail = f" // {self.venue}" if self.venue else ""
            if self.year:
                tail += f". — {self.year}"
            if self.volume:
                tail += f". — Vol. {self.volume}"
            if self.issue:
                tail += f", № {self.issue}"
            if self.pages:
                tail += f". — {p} {self.pages}"
            s = parts[0] + tail
        else:
            s = f"{head}{self.title}"
            if self.venue:
                s += f". — {self.venue}"
            if self.year:
                s += f", {self.year}" if self.venue else f". — {self.year}"
        s = s.rstrip(".") + "."
        if self.doi:
            s += f" — DOI: {self.doi}"
        elif self.url:
            s += f" — URL: {self.url}"
        return s

    def ams(self) -> str:
        """AMS/MathSciNet uslubi (Acta NUUz shabloni):
        «Familiya, I.; ... Nomi. {\\em Jurnal} {\\bf jild} (yil), no. N, bet--bet.»"""
        from .acta_tex import esc
        au = "; ".join(_ams_name(a) for a in self.authors[:6])
        if len(self.authors) > 6:
            au += "; et al"
        lead = f"{esc(au).rstrip('.')}. " if au else ""
        if self.kind == "web":
            return f"{esc(self.title)}. {{\\em {esc(self.venue)}}}. {esc(self.url)}"
        if self.kind == "article":
            s = f"{lead}{esc(self.title)}. {{\\em {esc(self.venue)}}}" if self.venue else f"{lead}{esc(self.title)}."
            if self.volume:
                s += f" {{\\bf {esc(self.volume)}}}"
            if self.year:
                s += f" ({self.year})"
            if self.issue:
                s += f", no. {esc(self.issue)}"
            if self.pages:
                s += ", " + re.sub(r"\s*[–-]+\s*", "--", self.pages)
            return s.rstrip(".") + "."
        s = f"{lead}{{\\em {esc(self.title)}}}."
        if self.venue:
            s += f" {esc(self.venue)},"
        if self.year:
            s += f" {self.year}"
        return s.rstrip(",") + "."

    def brief(self, n: int) -> str:
        """AI promptidagi qator: raqam, muallif, yil, nom va qisqa mazmun."""
        who = self.authors[0] if self.authors else self.venue
        ab = f" — {self.abstract[:260]}" if self.abstract else ""
        return f"[{n}] {who} ({self.year or 'b.y.'}). {self.title}{ab}"

    def sort_key(self) -> str:
        return (self.authors[0] if self.authors else self.title).lower()


# -------------------------------------------------------------------- nomlar
def _initials(names: list[str]) -> str:
    return " ".join(f"{n[0].upper()}." for n in names if n and n[0].isalpha())


def gost_name(raw: str) -> str:
    """«John A. Smith» → «Smith J. A.»; «Olimova Lola Erkinovna» → «Olimova L. E.»;
    allaqachon «Yakhshiboev R. E» bo'lsa — tartiblab qaytaradi."""
    t = [x for x in re.split(r"\s+", raw.replace(",", " ").strip()) if x and not _TITLES.match(x)]
    if any(_ORG_WORD.search(x.rstrip(".")) for x in t):
        return ""
    patro = [i for i, x in enumerate(t) if _PATRO_WORD.match(x.translate(_APOS).rstrip("."))]
    t = [x for i, x in enumerate(t) if i not in patro]
    if not t or len(t) > 5:          # bitta «muallif» ichida butun ro'yxat — buzuq yozuv
        return ""
    # «MELNIK», «ABDURAXMONOV» → «Melnik», «Abduraxmonov» (bosh harflar «A.» tegilmaydi)
    t = [x[0] + x[1:].lower() if len(x) > 3 and "." not in x and x.isupper() else x for x in t]
    if len(t) == 1:
        return t[0]
    if patro:
        # «Familiya Ism Ota qizi» (oxirida) — familiya boshida; «Ism Ota o'g'li Familiya» — oxirida
        if patro[-1] == len(t) + len(patro) - 1:
            return f"{t[0]} {_initials(t[1:])}"
        return f"{t[-1]} {_initials(t[:-1])}"
    # «Familiya I. O.» — keyingi bo'laklar bosh harflar
    if all(len(x.rstrip(".")) <= 2 for x in t[1:]):
        return f"{t[0]} {_initials(t[1:])}"
    # o'zbek/rus tartibi: Familiya Ism Otasining-ismi; yoki oxiri bosh harf («Mo'minova Dilnoza D.»)
    if _PATRONYMIC.search(t[-1]) or len(t[-1].rstrip(".")) <= 2:
        return f"{t[0]} {_initials(t[1:])}"
    return f"{t[-1]} {_initials(t[:-1])}"


def _ams_name(gname: str) -> str:
    """«Smith J. A.» → «Smith, J. A.»"""
    t = gname.split(" ", 1)
    return f"{t[0]}, {t[1]}" if len(t) == 2 else gname


def _abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = sorted(((p, w) for w, ps in inv.items() for p in ps), key=lambda x: x[0])
    return " ".join(w for _, w in pos)[:700]


def _from_openalex(w: dict) -> Source | None:
    title = re.sub(r"<[^>]+>", "", str(w.get("display_name") or "")).strip()
    if not title or len(title) < 8:
        return None
    kind = w.get("type") or "article"
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    bib = w.get("biblio") or {}
    fp, lp = bib.get("first_page"), bib.get("last_page")
    pages = f"{fp}–{lp}" if fp and lp and fp != lp else (str(fp) if fp else "")
    venue = src.get("display_name") or ""
    if kind != "article":
        venue = src.get("host_organization_name") or venue
    if "zenodo" in venue.lower() or "cern" in venue.lower():
        venue = "Zenodo"
    venue = venue.strip().rstrip(".")
    title = re.sub(r"[`´]", "", title).strip()
    authors = [gost_name(a.get("author", {}).get("display_name", "")) for a in (w.get("authorships") or [])]
    doi = str(w.get("doi") or "").replace("https://doi.org/", "")
    return Source(kind="article" if kind == "article" else "book", title=title.rstrip("."),
                  year=w.get("publication_year"), authors=[a for a in authors if a], venue=venue,
                  volume=str(bib.get("volume") or ""), issue=str(bib.get("issue") or ""), pages=pages,
                  doi=doi, lang=str(w.get("language") or ""), abstract=_abstract(w.get("abstract_inverted_index")))


# -------------------------------------------------------------------- qidiruv
async def _openalex(client: httpx.AsyncClient, query: str, since: int, n: int) -> list[Source]:
    try:
        r = await client.get(OPENALEX, params={
            "search": query[:200], "per-page": n,
            "filter": f"from_publication_date:{since}-01-01,type:article|book|book-chapter",
            "select": "display_name,publication_year,authorships,primary_location,biblio,doi,type,language,"
                      "abstract_inverted_index",
        })
        r.raise_for_status()
        return [s for s in (_from_openalex(w) for w in r.json().get("results", [])) if s]
    except Exception as e:  # noqa: BLE001 — manba topilmasa ham hujjat yoziladi
        log.info("OpenAlex «%s»: %s", query, type(e).__name__)
        return []


async def _wikipedia(client: httpx.AsyncClient, query: str, lang: str) -> list[Source]:
    try:
        api = WIKI_API.format(lang=lang)
        r = await client.get(api, params={"action": "query", "list": "search", "srsearch": query[:200],
                                          "format": "json", "srlimit": 1})
        hits = r.json().get("query", {}).get("search", [])
        if not hits:
            return []
        title = hits[0]["title"]
        r = await client.get(api, params={"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1,
                                          "titles": title, "format": "json"})
        page = next(iter(r.json().get("query", {}).get("pages", {}).values()), {})
        name = {"uz": "Vikipediya", "ru": "Википедия"}.get(lang, "Wikipedia")
        url = f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}"
        return [Source(kind="web", title=title, venue=name, url=url, lang=lang,
                       abstract=str(page.get("extract") or "")[:700])]
    except Exception as e:  # noqa: BLE001
        log.info("Wikipedia %s «%s»: %s", lang, query, type(e).__name__)
        return []


def _key(s: Source) -> str:
    return re.sub(r"\W+", "", s.title.lower())[:60]


async def search(queries: list[str], topic: str, lang: str, need: int, since: int) -> list[Source]:
    """`need` taga yaqin real manba: avval ilmiy ishlar (har so'rovdan), keyin 1 ta ensiklopedik sahifa.
    Mazmuni (abstract) bor ishlar oldinga — AI ularga asoslanib yoza oladi."""
    queries = [q for q in dict.fromkeys([*(q.strip() for q in queries if q), topic]) if q][:4]
    per = max(6, need // max(1, len(queries)) + 4)
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": UA}) as client:
        jobs = [_openalex(client, q, since, per) for q in queries]
        jobs.append(_wikipedia(client, topic, lang if lang in ("uz", "ru", "en") else "uz"))
        res = await asyncio.gather(*jobs)
    works, seen = [], set()
    # so'rovlar bo'yicha navbatma-navbat — har so'rovning eng mos ishlari kirsin
    for i in range(max((len(r) for r in res[:-1]), default=0)):
        for r in res[:-1]:
            if i < len(r) and _key(r[i]) not in seen:
                seen.add(_key(r[i]))
                works.append(r[i])
    # mazmuni va muallifi bor, jurnalda chiqqan ishlar oldinda; ombor (Zenodo) yozuvlari oxirida
    works.sort(key=lambda s: (not s.authors, s.venue in ("", "Zenodo"), not s.abstract))
    out = works[:need]
    out += res[-1][:1]
    return out


# ----------------------------------------------------------- havolalar raqami
_CITE = re.compile(r"\[(\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*)(?:,\s*(?:b|bet|s|с|p|pp)\.\s*[\d–-]+)?\]", re.I)


def _nums(inner: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"\s*[,;]\s*", inner):
        m = re.match(r"(\d+)\s*[–-]\s*(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out += list(range(a, b + 1)) if 0 < b - a < 15 else [a, b]
        elif part.isdigit():
            out.append(int(part))
    return out


def cited_order(texts: list[str]) -> list[int]:
    """Matnlardagi [n] havolalar — birinchi uchrash tartibida (takrorsiz)."""
    seen: list[int] = []
    for t in texts:
        for m in _CITE.finditer(t or ""):
            for n in _nums(m.group(1)):
                if n not in seen:
                    seen.append(n)
    return seen


def renumber(texts: list[str], mapping: dict[int, int]) -> list[str]:
    """[eski] → [yangi]; ro'yxatda yo'q (to'qilgan) raqamlar havoladan olib tashlanadi."""
    def sub(m: re.Match) -> str:
        new = sorted({mapping[n] for n in _nums(m.group(1)) if n in mapping})
        if not new:
            return ""
        return "[" + ", ".join(str(n) for n in new) + "]"
    out = []
    for t in texts:
        t = _CITE.sub(sub, t or "")
        out.append(re.sub(r"\s+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", t)))
    return out


# ------------------------------------------------------------- KATTA HARF
_WORD = re.compile(r"[^\W\d_](?:[^\W\d_]|['‘’ʻʼ`-])*")
_SMALL = {"va", "and", "of", "in", "the", "for", "on", "to", "a", "an", "at", "by", "with", "i", "и", "в", "по",
          "на", "для", "da", "de", "der", "und", "et", "la", "le", "les", "des", "du"}


def _mostly_caps(s: str) -> bool:
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 8 and sum(c.isupper() for c in letters) / len(letters) > 0.8


# Matnda uchramasa ham tiklanadigan tez-tez atoqli otlar (mavzular takrorlanadi).
_KNOWN = {w.lower().translate(_APOS): w for w in (
    "O'zbekiston Uzbekistan Ўзбекистон Toshkent Tashkent Samarqand Samarkand Buxoro Bukhara Xiva Khiva "
    "Farg'ona Fergana Namangan Andijon Qoraqalpog'iston Karakalpakstan Navoiy Termiz Qarshi Nukus "
    "Amir Temur Timur Temuriylar Timurids Timurid Ulug'bek Ulugh Beg Bobur Babur Alisher Beruniy Ibn Sino "
    "Avicenna Xorazmiy Khwarazmi Imom Buxoriy Jadid Jadidlar Qozog'iston Kazakhstan Qirg'iziston Kyrgyzstan "
    "Tojikiston Tajikistan Turkmaniston Turkmenistan Afg'oniston Afghanistan Rossiya Russia Xitoy China "
    "Yevropa Europe Osiyo Asia Amerika America Germany Germaniya Japan Yaponiya Korea Koreya Turkiya Turkey "
    "Covid COVID-19 Yevropa Ittifoqi Soviet SSSR USSR OECD UNESCO UNICEF IMF WTO BMT YuNESKO AI IT ICT AKT "
    "YaIM GDP Internet Google Microsoft Telegram ChatGPT Islom Islam Qur'on Quran").split()}


def proper_words(texts: list[str]) -> dict[str, str]:
    """Hujjat matnidan atoqli otlar va qisqartmalar: jumla o'rtasida doim bosh harf bilan
    kelgan so'zlar («O'zbekiston», «Temur») va «IT», «YaIM» kabi. Kalit — kichik harfli shakl."""
    caps: dict[str, str] = {}
    start: dict[str, str] = {}      # faqat jumla boshida bosh harf bilan kelgan (aniq emas)
    lower: set[str] = set()
    for t in texts:
        for sent in re.split(r"(?<=[.!?…])\s+|\n+", t or ""):
            for i, m in enumerate(_WORD.finditer(sent)):
                w = m.group(0)
                k = w.lower().translate(_APOS)
                if w == w.lower():
                    lower.add(k)
                elif i > 0 or (w.isupper() and len(w) <= 5):
                    caps.setdefault(k, w)
                elif len(w) >= 5:
                    start.setdefault(k, w)
    out = dict(_KNOWN)
    # jumla boshidagi so'z — matnda hech qachon kichik harf bilan kelmasa va lug'atdagi nom bilan
    # boshlansa («O'zbekistonda» → O'zbekiston), atoqli ot deb olinadi
    for k, w in start.items():
        if k not in lower and any(k.startswith(x) and len(x) >= 4 for x in _KNOWN):
            out.setdefault(k, w)
    out.update({k: v for k, v in caps.items() if k not in lower})
    return out


def _sentence_case(s: str, proper: dict[str, str]) -> str:
    """«RAQAMLI IQTISODIYOTNING O‘ZBEKISTONDAGI HOLATI» → «Raqamli iqtisodiyotning O‘zbekistondagi holati».
    Atoqli ot hujjat matnidan (proper) tiklanadi; o'zbekcha qo'shimchali shakl ham (O'zbekiston+dagi)."""
    if not _mostly_caps(s):
        return s
    first = True

    def fix(m: re.Match) -> str:
        nonlocal first
        w = m.group(0)
        k = w.lower().translate(_APOS)
        hit = proper.get(k) or next((proper[k[:n]] for n in range(len(k) - 1, 3, -1)
                                     if k[:n] in proper and not proper[k[:n]].isupper()), None)
        if hit and hit.isupper():
            res = hit
        elif hit:
            res = w[0] + w[1:].lower()
        else:
            res = w.lower()
            if first:
                res = w[0] + w[1:].lower()
        first = False
        return res
    out = _WORD.sub(fix, s)
    # yangi jumla (": ", ". ") dan keyin bosh harf
    return re.sub(r"([.:?!]\s+)([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), out)


def _title_case(s: str) -> str:
    """Jurnal nomi KATTA bo'lsa: «MUHANDISLIK VA IQTISODIYOT» → «Muhandislik va Iqtisodiyot».
    3 harfgacha so'z qisqartma deb qoladi (DPI, USA), bog'lovchilar (va, of, и) kichik."""
    if not _mostly_caps(s):
        return s

    def fix(m: re.Match) -> str:
        w = m.group(0)
        lw = w.lower()
        if lw in _SMALL and m.start() > 0:
            return lw
        if len(w) <= 3 and lw not in _SMALL:
            return w
        return w[0] + w[1:].lower()
    return _WORD.sub(fix, s)


def tidy(src: Source, proper: dict[str, str]) -> Source:
    """Bazadan kelgan KATTA HARFLI nom/jurnalni GOST ko'rinishiga keltiradi (asl manbaga tegmaydi)."""
    from dataclasses import replace
    return replace(src, title=_sentence_case(src.title, proper), venue=_title_case(src.venue))


def finalize(texts: list[str], sources: list[Source], alphabetical: bool = False) -> tuple[list[str], list[Source]]:
    """Faqat havola qilingan manbalar qoladi; tartib — birinchi havola bo'yicha (GOST 7.32)
    yoki alifbo bo'yicha (jurnallar, S9 / Acta NUUz). Matndagi raqamlar mos ravishda yangilanadi.
    KATTA HARFLI nomlar oddiy yozuvga o'tkaziladi (atoqli otlar hujjat matnidan tiklanadi)."""
    order = [n for n in cited_order(texts) if 1 <= n <= len(sources)]
    if alphabetical:
        order = sorted(order, key=lambda n: sources[n - 1].sort_key())
    mapping = {old: i + 1 for i, old in enumerate(order)}
    proper = proper_words(texts)
    return renumber(texts, mapping), [tidy(sources[n - 1], proper) for n in order]
