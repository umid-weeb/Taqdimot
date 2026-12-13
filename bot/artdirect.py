"""Professional tarif — AI art-direktor.

Muammo: 26 ta qat'iy dizayn kalit so'z bo'yicha tanlanardi, shuning uchun bir mavzuni
yozgan 10 kishi aynan bir xil taqdimot olardi (rang, shrift, kompozitsiya bir xil).

Yechim (har generatsiyadan oldin, ~1 qisqa AI chaqiruvi):
1. AI mavzu, maqsad va auditoriyani tahlil qiladi va 8 ta professional yo'nalishdan
   (editorial, Swiss, ilmiy jurnal, muzey, kinematik, konsalting, laboratoriya,
   tabiiy) mosini tanlaydi, aniq HEX ranglar, hikoya oqimi va tekstura beradi —
   bitta mavzu uchun 3 ta variant.
2. Kod har variantni TEKSHIRADI: HEX to'g'ri, WCAG kontrast (asosiy matn ≥ 7:1,
   ikkilamchi ≥ 4.5:1, aksent ≥ 3:1), fon xira/neytral, aksent «qip-qizil / yashil /
   ko'k» kabi jarangdor emas — kerak bo'lsa o'zi tuzatadi. AI xato qilsa ham fayl buzilmaydi.
3. Foydalanuvchiga 3 variantdan biri tasodifan beriladi va aksent tusi ozgina buriladi,
   tekstura almashadi — bir mavzuda ham ikki kishi bir xil deck olmaydi.
4. AI javobi mavzu bo'yicha keshlanadi (SHA-256) — takroriy mavzular tekin va tez.
5. AI ishlamasa — qoidaga asoslangan zaxira (mavzuga mos dizayn palitrasi + yo'nalish).

Natija «virtual dizayn» sifatida bundles registriga yoziladi, shuning uchun mavjud
pptx_v2 (tahrirlanadigan matn, native jadval/grafik) o'zgarishsiz ishlaydi; muqova
bot/procover.py da yo'nalishga xos kompozitsiyada chiziladi.
"""
from __future__ import annotations

import colorsys
import hashlib
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import ai, bundles

log = logging.getLogger("buyurtma.artdirect")

CACHE_VERSION = 1
CACHE_TTL = 30 * 24 * 3600


# ============================================================ yo'nalishlar
@dataclass(frozen=True)
class Direction:
    id: str
    name: str                     # o'zbekcha nom (karuselda)
    tagline: str                  # kimga mos
    dark: bool
    title_font: str               # procover (assets/fonts)
    body_font: str
    pptx_display: str             # .pptx sarlavha shrifti (Office'da bor)
    design: dict                  # pptx_v2 genlari
    textures: tuple               # variantlar orasida almashadi
    sample: dict                  # karusel namunasi palitrasi
    story_hint: str = ""
    pieces: tuple = field(default=("flow",))


DIRECTIONS: tuple[Direction, ...] = (
    Direction("editorial", "Editorial jurnal", "Gumanitar, tarix, adabiyot, jamiyat", False,
              "DMSerifDisplay-Regular.ttf", "FiraSans-Regular.ttf", "Georgia",
              {"frame": "rule", "image": "duotone", "cover": "editorial", "header": "eyebrow",
               "card": "outline", "ink": "none", "transition": "fade"},
              ("paper", "none", "newsprint"),
              {"bg": "#F6F3EC", "surface": "#ECE6DA", "ink": "#1E1B16", "muted": "#5E574C",
               "accent": "#9A3B26", "accent2": "#2F4A5A"}),
    Direction("swiss", "Shveytsariya grid", "Har qanday mavzu: aniq, tartibli, kuchli tipografika", False,
              "ArchivoBlack-Regular.ttf", "Barlow-Regular.ttf", "Arial",
              {"frame": "none", "image": "plain", "cover": "band", "header": "index",
               "card": "accent_top", "ink": "none", "transition": "push"},
              ("none", "grid"),
              {"bg": "#F4F4F1", "surface": "#E6E6E1", "ink": "#111111", "muted": "#55565A",
               "accent": "#D2452B", "accent2": "#1F3F8C"}),
    Direction("journal", "Ilmiy jurnal", "Fan, tibbiyot, tadqiqot, kurs ishi himoyasi", False,
              "Spectral-SemiBold.ttf", "FiraSans-Regular.ttf", "Georgia",
              {"frame": "inset", "image": "ink", "cover": "panel", "header": "rail",
               "card": "numbered", "ink": "none", "transition": "fade"},
              ("graph", "dots", "none"),
              {"bg": "#F7F8F6", "surface": "#E9EDEA", "ink": "#16201C", "muted": "#4F5B56",
               "accent": "#1F6F63", "accent2": "#8A5A1C"}),
    Direction("museum", "Muzey katalogi", "San'at, madaniyat, meros, tarixiy shaxslar", False,
              "IBMPlexSerif-Medium.ttf", "Barlow-Regular.ttf", "Georgia",
              {"frame": "double", "image": "sepia", "cover": "center", "header": "eyebrow",
               "card": "soft", "ink": "none", "transition": "fade"},
              ("plaster", "canvas", "paper"),
              {"bg": "#F3EFE7", "surface": "#E7E0D2", "ink": "#2A241C", "muted": "#675D50",
               "accent": "#8C6A2F", "accent2": "#4E3A5C"}),
    Direction("cinematic", "Kinematik qorong'i", "Taqdimot sahnada: startap, media, ilhom", True,
              "BarlowCondensed-SemiBold.ttf", "Barlow-Regular.ttf", "Arial",
              {"frame": "none", "image": "duotone", "cover": "dark_panel", "header": "split",
               "card": "outline", "ink": "none", "transition": "reveal"},
              ("none", "soft"),
              {"bg": "#0E1116", "surface": "#181D25", "ink": "#F2F0EA", "muted": "#A7ABB3",
               "accent": "#E0A84A", "accent2": "#6FA3C7"}),
    Direction("consulting", "Konsalting hisoboti", "Biznes, iqtisod, menejment, strategiya", False,
              "FiraSans-SemiBold.ttf", "FiraSans-Regular.ttf", "Arial",
              {"frame": "rule", "image": "plain", "cover": "split", "header": "index",
               "card": "numbered", "ink": "none", "transition": "push"},
              ("none",),
              {"bg": "#FBFBFA", "surface": "#EEF1F4", "ink": "#151B24", "muted": "#566070",
               "accent": "#1E4E8C", "accent2": "#2E8A72"}),
    Direction("lab", "Texnologik laboratoriya", "IT, sun'iy intellekt, muhandislik, kosmos", True,
              "FiraSans-SemiBold.ttf", "IBMPlexMono-Regular.ttf", "Arial",
              {"frame": "none", "image": "tint", "cover": "poster", "header": "rail",
               "card": "accent_top", "ink": "none", "transition": "slide"},
              ("blueprint", "scanline", "grid"),
              {"bg": "#0B1220", "surface": "#132036", "ink": "#E8EEF6", "muted": "#9AA8BC",
               "accent": "#4FC3B0", "accent2": "#8EA6FF"}),
    Direction("organic", "Tabiiy materiallar", "Ekologiya, biologiya, qishloq xo'jaligi, sog'lom turmush", False,
              "Spectral-SemiBold.ttf", "Barlow-Regular.ttf", "Georgia",
              {"frame": "inset", "image": "tint", "cover": "spot", "header": "eyebrow",
               "card": "soft", "ink": "none", "transition": "fade"},
              ("paper", "topo", "watercolor"),
              {"bg": "#F4F1E8", "surface": "#E6E3D3", "ink": "#1F2A1F", "muted": "#58634F",
               "accent": "#5C7A3A", "accent2": "#B0643A"}),
)
BY_ID = {d.id: d for d in DIRECTIONS}

STORIES = {
    "timeline": "Hikoya oqimi: VAQT CHIZIG'I — davrlar va sanalar (timeline, event elementlari) ustun.",
    "process": "Hikoya oqimi: BOSQICHMA-BOSQICH yo'l — jarayon (flowchart, step elementlari) ustun.",
    "compare": "Hikoya oqimi: TAQQOSLASH — yonma-yon (two_column, comparison_table) ustun.",
    "problem": "Hikoya oqimi: MUAMMO → TAHLIL → YECHIM → NATIJA — har bo'lim shu zanjirga bo'ysunsin.",
    "map": "Hikoya oqimi: TARMOQLANGAN XARITA — parallel bo'limlar (cards, matrix) ustun.",
    "data": "Hikoya oqimi: RAQAMLAR — katta ko'rsatkichlar va grafiklar (stat_grid, chart) ustun; raqam to'qima.",
}


# ============================================================ ranglar (WCAG)
_HEX = re.compile(r"^#?[0-9A-Fa-f]{6}$")
RGB = tuple[int, int, int]


def _rgb(h: str) -> RGB:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(c: RGB) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in c)


def _lin(v: float) -> float:
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def luminance(c: RGB) -> float:
    r, g, b = c
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: RGB, b: RGB) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _hls(c: RGB) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(v / 255 for v in c))


def _from_hls(h: float, l_: float, s: float) -> RGB:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l_)), max(0.0, min(1.0, s)))
    return round(r * 255), round(g * 255), round(b * 255)


def _ensure(fg: RGB, bg: RGB, target: float) -> RGB:
    """fg ni (tusini saqlab) yorug'lik bo'yicha surib, bg ga nisbatan kontrastni target ga yetkazadi."""
    if contrast(fg, bg) >= target:
        return fg
    h, l_, s = _hls(fg)
    darker = luminance(bg) > 0.18
    for _ in range(60):
        l_ = l_ - 0.02 if darker else l_ + 0.02
        cand = _from_hls(h, l_, s)
        if contrast(cand, bg) >= target:
            return cand
        if l_ <= 0 or l_ >= 1:
            break
    return (0, 0, 0) if darker else (255, 255, 255)


def _tame_accent(c: RGB) -> RGB:
    """«Qip-qizil / ochiq yashil / sof ko'k» kabi ekrandagi jarangdor ranglarni professional tusga keltiradi."""
    h, l_, s = _hls(c)
    s = min(s, 0.72)
    l_ = min(max(l_, 0.28), 0.62)
    return _from_hls(h, l_, s)


def _neutral(c: RGB, max_s: float) -> RGB:
    """Matn ranglari neytral bo'lsin (yalt etgan yalpiz/pushti matn — yo'q)."""
    h, l_, s = _hls(c)
    return _from_hls(h, l_, min(s, max_s))


def _tame_bg(c: RGB, dark: bool) -> RGB:
    h, l_, s = _hls(c)
    if dark:
        return _from_hls(h, min(l_, 0.11), min(s, 0.35))
    return _from_hls(h, max(l_, 0.94), min(s, 0.30))


def validate_palette(raw: dict, dark: bool) -> dict:
    """AI (yoki zaxira) palitrasini tekshiradi va kerak bo'lsa tuzatadi. Har doim to'liq palitra qaytaradi."""
    base = DIRECTIONS[0].sample if not dark else BY_ID["cinematic"].sample

    def pick(k: str) -> RGB:
        v = str((raw or {}).get(k) or "").strip()
        return _rgb(v) if _HEX.match(v) else _rgb(base[k])

    bg = _tame_bg(pick("bg"), dark)
    ink = _ensure(_neutral(pick("ink"), 0.30), bg, 7.0)
    # sirt fondan ozgina farq qilsin (kartochka ko'rinsin), lekin matn o'qilsin
    sh, sl, ss = _hls(pick("surface"))
    bl = _hls(bg)[1]
    if not 0.02 <= abs(sl - bl) <= 0.12:
        sl = bl + (0.05 if dark else -0.05)
    surface = _from_hls(sh, sl, min(ss, 0.25))
    ink = _ensure(ink, surface, 7.0)
    muted = _ensure(_neutral(pick("muted"), 0.22), bg, 4.6)
    muted = _ensure(muted, surface, 4.5)
    accent = _ensure(_tame_accent(pick("accent")), bg, 3.2)
    accent2 = _ensure(_tame_accent(pick("accent2")), bg, 3.0)
    return {"bg": _hex(bg), "surface": _hex(surface), "ink": _hex(ink), "muted": _hex(muted),
            "accent": _hex(accent), "accent2": _hex(accent2)}


def _jitter(pal: dict, rnd: random.Random, dark: bool) -> dict:
    """Variantga xoslik: aksent tusini ±14° buradi, kontrastni qayta tekshiradi."""
    out = dict(pal)
    for k, span in (("accent", 14), ("accent2", 18)):
        h, l_, s = _hls(_rgb(pal[k]))
        out[k] = _hex(_from_hls(h + rnd.uniform(-span, span) / 360, l_, s))
    return validate_palette(out, dark)


# ============================================================ spetsifikatsiya
@dataclass
class Spec:
    direction: Direction
    palette: dict
    texture: str
    story: str
    mood: str = ""
    source: str = "ai"
    bundle_id: str = ""

    def story_hint(self) -> str:
        return STORIES.get(self.story, "")

    def to_bundle(self) -> dict:
        p = self.palette
        d = self.direction
        design = dict(d.design)
        design["texture"] = self.texture
        # ichki slaydlar kompozitsiyasi (bot/prokit.py) — Oddiy dizaynlardan farqli grammatika
        from .prokit import KIT_OF
        design["kit"] = KIT_OF.get(d.id, "")
        return {
            "id": "", "name": d.name, "blurb": self.mood or d.tagline,
            "palette": {"bg": p["bg"], "fg": p["ink"], "accent": p["accent"], "accent2": p["accent2"],
                        "card_bg": p["surface"], "muted": p["muted"]},
            "fonts": {"display": d.title_font, "sans": d.body_font, "pptx_display": d.pptx_display},
            "design": design, "category": "pro", "piece": d.pieces[0],
            "direction": d.id, "keywords": [],
        }


_SYS = """Sen tajribali taqdimot art-direktorisan (strateg, tipograf, rang mutaxassisi).
Vazifa: berilgan mavzu uchun taqdimotning VIZUAL KONSEPSIYASINI tanlash. Ish tartibi:
1) mavzu sohasi va asosiy g'oyasini aniqla; 2) maqsadni (o'qitish/ishontirish/hisobot/hikoya)
va auditoriyani (talaba, mutaxassis, investor, keng jamoatchilik) taxmin qil; 3) hikoya oqimini
tanla: timeline (tarix), process (jarayon), compare (taqqoslash), problem (muammo-yechim),
map (parallel bo'limlar), data (raqamlar); 4) quyidagi yo'nalishlardan mavzuga eng mosini tanla
(bezak uchun emas, mazmunni yaxshi tushuntirish uchun); 5) shu mavzu kayfiyatiga mos ANIQ HEX
palitra tuz: bg (fon), surface (kartochka sirti), ink (asosiy matn), muted (ikkilamchi matn),
accent (asosiy urg'u), accent2 (ikkinchi urg'u).
Rang qoidalari: oddiy «qizil/yashil/ko'k» va neon ranglar TAQIQLANADI — soha kayfiyatidan
kelib chiqqan murakkab tuslar (masalan terakota, zaytun, siyoh-ko'k, okra, bordo, shalfey,
grafit) tanla; fon xira va ko'zni charchatmaydigan bo'lsin; matn fonga nisbatan juda kontrast
(WCAG 7:1), urg'u 3:1 dan kam bo'lmasin; qorong'i yo'nalishda fon to'q, matn och.
3 ta BIR-BIRIDAN FARQLI variant ber (turli yo'nalish yoki turli palitra), hammasi shu mavzuga mos.
Faqat JSON qaytar."""


def _user_prompt(topic: str, title: str, direction: str, language: str) -> str:
    dirs = "\n".join(f"- {d.id}: {d.name} — {d.tagline}{' (qorong`i)' if d.dark else ''}" for d in DIRECTIONS)
    fixed = (f"Yo'nalish FOYDALANUVCHI tomonidan tanlangan: «{direction}». Uchala variant shu yo'nalishda, "
             "faqat palitra, hikoya oqimi va kayfiyat farq qilsin.") if direction in BY_ID else \
        "Yo'nalishni o'zing tanla (variantlar orasida kamida 2 xil yo'nalish bo'lsin)."
    return (f"Mavzu: {topic}\nSarlavha: {title or topic}\nTil: {language}\n\nYo'nalishlar:\n{dirs}\n\n{fixed}\n\n"
            'JSON: {"analysis": "<1 gap: soha, maqsad, auditoriya>", "variants": [{"direction": "<id>", '
            '"story": "timeline|process|compare|problem|map|data", "mood": "<2-4 so\'zli kayfiyat>", '
            '"palette": {"bg": "#RRGGBB", "surface": "#RRGGBB", "ink": "#RRGGBB", "muted": "#RRGGBB", '
            '"accent": "#RRGGBB", "accent2": "#RRGGBB"}}]}')


def _parse_variants(obj, direction: str) -> list[dict]:
    out = []
    for v in (obj or {}).get("variants") or []:
        if not isinstance(v, dict):
            continue
        did = str(v.get("direction") or "").strip().lower()
        if direction in BY_ID:
            did = direction
        if did not in BY_ID:
            continue
        story = str(v.get("story") or "").strip().lower()
        out.append({"direction": did, "story": story if story in STORIES else "map",
                    "mood": str(v.get("mood") or "")[:60], "palette": v.get("palette") or {}})
    return out[:3]


# ---- zaxira: AI yo'q yoki xato qilsa
_BUNDLE_DIR = {
    "kod": "lab", "grafit": "lab", "tungi": "lab", "startap": "cinematic", "sahna": "cinematic",
    "bozor": "consulting", "kontrast": "consulting", "huquq": "editorial", "jurnal": "editorial",
    "gazeta": "editorial", "daftar": "editorial", "qum": "museum", "eskiz": "museum",
    "yashil": "organic", "akvarel": "organic", "atlas": "journal", "formula": "journal",
    "tibbiyot": "journal", "kafedra": "journal", "muhandis": "lab", "minimal": "swiss", "mono": "swiss",
    "ustoz": "editorial", "doska": "editorial", "bor": "editorial", "katak": "swiss",
}
_STORY_WORDS = (("timeline", ("tarix", "davr", "asr", "yil", "evolyuts", "rivojlan")),
                ("process", ("jarayon", "bosqich", "usul", "texnolog", "ishlab chiqarish", "algoritm")),
                ("compare", ("taqqos", "farq", "qiyos", "va ", "versus", "vs")),
                ("data", ("statist", "iqtisod", "bozor", "moliya", "ko'rsatkich", "raqam")),
                ("problem", ("muammo", "xavf", "xatar", "inqiroz", "yechim", "ta'sir")))


def _fallback_variants(topic: str, direction: str) -> list[dict]:
    t = bundles.normalize(topic)
    story = next((s for s, ws in _STORY_WORDS if any(w in t for w in ws)), "map")
    out = []
    for bid in bundles.match(topic, 3):
        did = direction if direction in BY_ID else _BUNDLE_DIR.get(bid, "editorial")
        d = BY_ID[did]
        bp = bundles.palette(bid) or {}
        pal = dict(d.sample)
        if bp.get("accent"):
            pal["accent"] = "#" + bp["accent"]            # mavzu rangi, yo'nalish foni
        out.append({"direction": did, "story": story, "mood": "", "palette": pal})
    return out or [{"direction": "editorial", "story": story, "mood": "", "palette": dict(DIRECTIONS[0].sample)}]


def cache_key(topic: str, direction: str) -> str:
    h = hashlib.sha256(f"{bundles.normalize(topic)}|{direction}".encode()).hexdigest()[:32]
    return f"artdir:{CACHE_VERSION}:{h}"


async def _variants(topic: str, title: str, direction: str, language: str) -> tuple[list[dict], str]:
    from . import db as dbm
    key = cache_key(topic, direction)
    try:
        async with dbm.Session() as db:
            raw = await dbm.get_setting(db, key, "")
        if raw:
            obj = json.loads(raw)
            if time.time() - float(obj.get("ts", 0)) < CACHE_TTL and obj.get("variants"):
                return obj["variants"], "cache"
    except Exception:  # noqa: BLE001 — kesh yo'q bo'lsa AI'ga boramiz
        log.debug("artdir kesh o'qilmadi", exc_info=True)
    try:
        obj = await ai.complete(_SYS, _user_prompt(topic, title, direction, language), json_mode=True,
                                temperature=0.85, max_tokens=1400)
        variants = _parse_variants(obj, direction)
    except ai.AIError as exc:
        log.info("art-direktor AI ishlamadi (%s) — zaxira", exc)
        variants = []
    if not variants:
        return _fallback_variants(topic, direction), "rules"
    try:
        async with dbm.Session() as db:
            await dbm.set_setting(db, key, json.dumps({"ts": time.time(), "variants": variants}, ensure_ascii=False))
            await db.commit()
    except Exception:  # noqa: BLE001
        log.debug("artdir kesh yozilmadi", exc_info=True)
    return variants, "ai"


def build_spec(variant: dict, seed: str) -> Spec:
    """Variant + foydalanuvchi urug'i -> tekshirilgan, takrorlanmas Spec (sof funksiya, testlanadi)."""
    d = BY_ID.get(variant.get("direction"), DIRECTIONS[0])
    rnd = random.Random(seed)
    pal = validate_palette(variant.get("palette") or d.sample, d.dark)
    pal = _jitter(pal, rnd, d.dark)
    return Spec(direction=d, palette=pal, texture=rnd.choice(d.textures),
                story=variant.get("story") or "map", mood=variant.get("mood") or "")


async def direct(topic: str, *, title: str = "", direction: str = "auto", seed: str = "",
                 language: str = "o'zbek") -> Spec:
    """Mavzu -> Spec (registrga yozilgan virtual dizayn bilan). Hech qachon xato ko'tarmaydi."""
    try:
        variants, source = await _variants(topic, title, direction, language)
    except Exception:  # noqa: BLE001
        log.exception("art-direktor: kutilmagan xato — zaxira")
        variants, source = _fallback_variants(topic, direction), "rules"
    seed = seed or f"{time.time_ns()}"
    rnd = random.Random(seed)
    spec = build_spec(rnd.choice(variants), seed)
    spec.source = source
    spec.bundle_id = bundles.register_ephemeral(spec.to_bundle())
    log.info("art-direktor: %s · %s · %s · %s (%s)", topic[:40], spec.direction.id, spec.palette["accent"],
             spec.story, source)
    return spec


def sample_spec(direction_id: str) -> Spec:
    """Karusel namunasi: yo'nalishning o'z palitrasi (AI'siz, deterministik)."""
    d = BY_ID.get(direction_id, DIRECTIONS[0])
    spec = Spec(direction=d, palette=validate_palette(d.sample, d.dark), texture=d.textures[0],
                story="map", source="sample")
    spec.bundle_id = bundles.register_ephemeral(spec.to_bundle(), key=f"sample-{d.id}")
    return spec


# ============================================================ karusel namunalari
PREVIEW_VERSION = 3  # rangli fon; so'z o'rtasida kesilmaydi
_SAMPLES = {
    "editorial": ("Jadidlar: ma'rifat orqali uyg'onish", "XX asr boshidagi islohot harakati",
                  ["Usuli jadid maktablari", "Matbuot va teatr", "Merosning bugungi ahamiyati"]),
    "swiss": ("Shahar transporti 2030", "Toshkent uchun strategiya",
              ["Metro va avtobus integratsiyasi", "Velosiped yo'laklari", "Raqamli chiptalar"]),
    "journal": ("Antibiotiklarga chidamlilik", "Sabablar, oqibatlar va yechimlar",
                ["Mikroblar qanday moslashadi", "Klinik ma'lumotlar", "Profilaktika choralari"]),
    "museum": ("Temuriylar me'morchiligi", "Samarqand va Hirot maktabi",
               ["Registon ansambli", "Koshinkorlik san'ati", "Bugungi restavratsiya"]),
    "cinematic": ("Startapdan global brendgacha", "O'sish strategiyasi",
                  ["Mahsulot va bozor mosligi", "Investitsiya bosqichlari", "Xalqaro bozorga chiqish"]),
    "consulting": ("Raqamli iqtisodiyot: imkoniyat va xatarlar", "O'zbekiston misolida tahlil",
                   ["To'lov tizimlari qayerga ketmoqda?", "E-tijorat bozori qancha o'sadi?",
                    "Qaysi xatarlarni boshqarish kerak?"]),
    "lab": ("Sun'iy intellekt ta'limda", "Imkoniyatlar va cheklovlar",
            ["Shaxsiylashtirilgan o'qitish", "Baholashni avtomatlashtirish", "Etika va maxfiylik"]),
    "organic": ("Orol fojiasi va tiklanish yo'llari", "Ekologik tahlil",
                ["Dengiz qurishining sabablari", "Sog'liq va iqlimga ta'siri", "Saksovul o'rmonlari"]),
}


def preview_jpeg(direction_id: str) -> bytes:
    """Karusel uchun yo'nalish namunasi — fayl muqovasi bilan AYNAN bir renderer (procover).
    Diskda keshlanadi; bir marta ~0.1 s."""
    from PIL import Image
    import io
    from . import config, designs
    d = BY_ID.get(direction_id, DIRECTIONS[0])
    # Muqova + 3 ichki slayd lentasi (tools/deck_review/pro_previews.py, Keynote'da oldindan
    # chizilgan) — mijoz uslubni faqat muqova bo'yicha emas, ichki slaydlar bo'yicha tanlaydi.
    strip = Path(__file__).resolve().parent / "assets" / "previews" / f"pro-{d.id}.jpg"
    try:
        return strip.read_bytes()
    except OSError:
        pass
    out = config.DATA_DIR / "previews" / f"pro-{d.id}@{PREVIEW_VERSION}.jpg"
    try:
        return out.read_bytes()
    except OSError:
        pass
    title, sub, agenda = _SAMPLES.get(d.id, _SAMPLES["consulting"])
    png = designs.cover_png(sample_spec(d.id).bundle_id, title, sub, agenda, 12)
    buf = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(buf, "JPEG", quality=90, optimize=True)
    data = buf.getvalue()
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        import os
        import threading
        tmp = out.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        tmp.replace(out)
    except OSError:
        log.warning("pro namuna diskka yozilmadi: %s", out)
    return data
