"""Infografika generatori.

AI mavzu bo'yicha sarlavha + 3-4 statistika + 4-6 fakt beradi; Pillow toza vertikal
infografika (PNG) chizadi. Rang mavzuga mos bundle paletasidan olinadi (AI-look emas:
cheklangan, bitta urg'u rang). AI yo'q bo'lsa AIError.

Raqamlar to'qilmaydi (plan/akademik-ishlar-standartlari.md §13, P0): AI'ga real manba
matni (Wikipedia + OpenAlex annotatsiyalari) beriladi, har statistika qaysi manbadan
olingani bilan qaytadi va kod raqam haqiqatan o'sha matnda borligini tekshiradi —
topilmasa kartochka tashlanadi. Pastda «Manba: …» satri chiziladi. Foiz qiymatlar
kartochkada chiziq (ulush) bilan ham ko'rsatiladi.
"""
from __future__ import annotations

import asyncio
import io
import re

from . import ai, bundles, gfx, refs


def _sys(language: str, count: int | None = None) -> str:
    facts = f"aniq {count} ta" if count else "4-6 ta"
    return (
        "Sen infografika uchun ma'lumot tayyorlaysan. Faqat JSON qaytar: "
        '{"title":"...","subtitle":"...","stats":[{"value":"72%","label":"...","src":1}],'
        '"facts":[{"heading":"...","text":"..."}]}. Qoidalar: title qisqa (3-5 so\'z); '
        "subtitle bitta jumla; stats — 0-4 ta, FAQAT quyidagi manba matnlarida aynan yozilgan raqamlar, "
        "src — o'sha manba raqami; manbada raqam bo'lmasa stats bo'sh massiv; hech qachon raqam to'qima. "
        f"value qisqa raqam/foiz, label 2-4 so'z; facts — {facts}, heading 2-4 so'z, text bitta aniq jumla "
        "(manbalarga tayan). "
        f"MUHIM: barcha matn (title, subtitle, label, heading, text) {language} tilida bo'lsin."
    )


_LANG = {"o'zbek": "uz", "русский": "ru", "English": "en"}


def _digits(v: str) -> str:
    return re.sub(r"[^\d]", "", str(v))


def _grounded(stat: dict, sources: list) -> bool:
    """Statistika raqami ko'rsatilgan manba matnida haqiqatan bormi? Har bir raqam
    ajratgichlarsiz solishtiriladi («1 250 000» = «1,250,000» = «1250000»; «72%» = «72»).
    Yo'q bo'lsa — to'qilgan deb hisoblanadi va kartochka chiqmaydi."""
    try:
        src = sources[int(stat.get("src")) - 1]
    except (TypeError, ValueError, IndexError):
        return False
    num = _digits(stat.get("value", ""))
    if not num:
        return False
    found = {_digits(m) for m in re.findall(r"\d[\d\s.,\u202f\u00a0]*\d|\d", f"{src.title} {src.abstract}")}
    return num in found


async def _data(topic: str, language: str, count: int | None = None) -> dict:
    sources = await refs.search([], topic, _LANG.get(language, "uz"), 4, 2008)
    block = "\n".join(f"[{i}] {s.title}: {s.abstract}" for i, s in enumerate(sources, 1) if s.abstract)
    user = f"Mavzu: {topic}\n\nManba matnlari:\n{block or '(topilmadi — stats bo‘sh bo‘lsin)'}"
    d = await ai.complete(_sys(language, count), user, json_mode=True, temperature=0.4, max_tokens=1600)
    if not isinstance(d, dict):
        raise ai.AIError("Infografika ma'lumoti noto'g'ri formatda.")
    d.setdefault("title", topic)
    d.setdefault("subtitle", "")
    stats = [s for s in (d.get("stats") or []) if isinstance(s, dict) and s.get("value")]
    d["stats"] = [s for s in stats if _grounded(s, sources)][:4]
    used = sorted({int(s["src"]) for s in d["stats"]})
    d["sources"] = [sources[i - 1] for i in used] or [s for s in sources if s.kind == "web"][:1]
    d["facts"] = [f for f in (d.get("facts") or []) if isinstance(f, dict) and f.get("text")][:(count or 6)]
    if not d["facts"]:
        raise ai.AIError("Bu mavzuga infografika tuzilmadi, aniqroq yozib ko'ring.")
    return d


def _render(d: dict, topic: str) -> bytes:
    from PIL import Image, ImageDraw

    pal = bundles.palette(bundles.match(topic, 1)[0])
    accent = gfx.hex_rgb(pal.get("accent", "#2563EB"))
    ink = (17, 24, 39)
    muted = (100, 116, 139)
    W = 900
    pad = 56

    # balandlikni oldindan hisoblaymiz
    tmp = Image.new("RGB", (W, 10))
    td = ImageDraw.Draw(tmp)
    body_font = gfx.font(22)
    head_font = gfx.font(26, bold=True)
    fact_blocks: list[tuple[str, list[str]]] = []
    for f in d["facts"]:
        lines = gfx.wrap(td, f.get("text", ""), body_font, W - pad * 2 - 56)
        fact_blocks.append((f.get("heading", ""), lines))

    header_h = 210
    stats_h = 150 if d["stats"] else 0
    facts_h = sum(44 + len(ls) * 30 + 22 for _, ls in fact_blocks)
    src_lines = gfx.wrap(td, _source_line(d.get("sources") or []), gfx.font(16), W - pad * 2) \
        if d.get("sources") else []
    footer_h = (16 + len(src_lines) * 22) if src_lines else 0
    H = header_h + stats_h + facts_h + footer_h + pad

    img = Image.new("RGB", (W, H), (255, 255, 255))
    dr = ImageDraw.Draw(img)

    # header band
    dr.rectangle([0, 0, W, header_h], fill=accent)
    tcol = (255, 255, 255) if not gfx.is_light(accent) else ink
    title_lines = gfx.wrap(dr, d["title"], gfx.font(40, bold=True), W - pad * 2)
    y = 44
    for ln in title_lines[:2]:
        dr.text((pad, y), ln, fill=tcol, font=gfx.font(40, bold=True))
        y += 50
    if d.get("subtitle"):
        for ln in gfx.wrap(dr, d["subtitle"], gfx.font(22), W - pad * 2)[:2]:
            dr.text((pad, y), ln, fill=tcol, font=gfx.font(22))
            y += 30

    yy = header_h + 28
    # stats
    if d["stats"]:
        n = len(d["stats"])
        gap = 20
        cw = (W - pad * 2 - gap * (n - 1)) // n
        for i, s in enumerate(d["stats"]):
            x0 = pad + i * (cw + gap)
            dr.rectangle([x0, yy, x0 + cw, yy + 110], fill=(246, 248, 251), outline=(226, 232, 240), width=2)
            val = str(s.get("value", ""))[:8]
            vf = gfx.font(44, bold=True)
            vw = dr.textlength(val, font=vf)
            dr.text((x0 + (cw - vw) / 2, yy + 16), val, fill=accent, font=vf)
            pct = _percent(val)
            if pct is not None:    # ulush chizig'i — raqamni ko'z bilan solishtirish uchun
                bx0, bx1, by = x0 + 14, x0 + cw - 14, yy + 98
                dr.rectangle([bx0, by, bx1, by + 5], fill=(226, 232, 240))
                dr.rectangle([bx0, by, bx0 + (bx1 - bx0) * pct, by + 5], fill=accent)
            for j, ln in enumerate(gfx.wrap(dr, s.get("label", ""), gfx.font(17), cw - 16)[:2]):
                lw = dr.textlength(ln, font=gfx.font(17))
                dr.text((x0 + (cw - lw) / 2, yy + 68 + j * 20), ln, fill=muted, font=gfx.font(17))
        yy += stats_h

    # facts
    for i, (heading, lines) in enumerate(fact_blocks, 1):
        dr.ellipse([pad, yy + 2, pad + 32, yy + 34], fill=accent)
        nw = dr.textlength(str(i), font=gfx.font(18, bold=True))
        dr.text((pad + 16 - nw / 2, yy + 7), str(i), fill=(255, 255, 255), font=gfx.font(18, bold=True))
        if heading:
            dr.text((pad + 48, yy + 4), heading, fill=ink, font=head_font)
            yy += 40
        else:
            yy += 6
        for ln in lines:
            dr.text((pad + 48, yy), ln, fill=(55, 65, 81), font=body_font)
            yy += 30
        yy += 22

    if src_lines:
        dr.line([pad, yy, W - pad, yy], fill=(226, 232, 240), width=1)
        yy += 10
        for ln in src_lines:
            dr.text((pad, yy), ln, fill=muted, font=gfx.font(16))
            yy += 22

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _percent(val: str) -> float | None:
    m = re.fullmatch(r"\s*(\d{1,3}(?:[.,]\d+)?)\s*%\s*", val)
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return v / 100 if 0 <= v <= 100 else None


def _source_line(sources: list) -> str:
    parts = []
    for s in sources:
        who = s.venue if s.kind == "web" else (s.authors[0] if s.authors else s.venue)
        parts.append(f"{who}, {s.year}" if s.year else f"{who} — {s.title}")
    return "Manba: " + "; ".join(parts)


async def generate(topic: str, language: str = "o'zbek", count: int | None = None) -> tuple[bytes, str]:
    """(png, caption_html) qaytaradi."""
    import html
    d = await _data(topic, language, count)
    title = html.escape(str(d.get("title", topic)), quote=False)
    caption = f"📊 <b>{title}</b>\nMavzu: {html.escape(topic, quote=False)}"
    for s in d.get("sources") or []:
        link = s.url or (f"https://doi.org/{s.doi}" if s.doi else "")
        caption += f"\n🔗 {html.escape(s.title[:90], quote=False)} — {html.escape(link)}"
    return await asyncio.to_thread(_render, d, topic), caption   # PIL render — thread'da
