"""Infografika generatori.

AI mavzu bo'yicha sarlavha + 3-4 statistika + 4-6 fakt beradi; Pillow toza vertikal
infografika (PNG) chizadi. Rang mavzuga mos bundle paletasidan olinadi (AI-look emas:
cheklangan, bitta urg'u rang). AI yo'q bo'lsa AIError.
"""
from __future__ import annotations

import asyncio
import io

from . import ai, bundles, gfx

def _sys(language: str) -> str:
    return (
        "Sen infografika uchun ma'lumot tayyorlaysan. Faqat JSON qaytar: "
        '{"title":"...","subtitle":"...","stats":[{"value":"72%","label":"..."}],'
        '"facts":[{"heading":"...","text":"..."}]}. Qoidalar: title qisqa (3-5 so\'z); '
        "subtitle bitta jumla; stats — 3 yoki 4 ta, value qisqa raqam/foiz, label 2-4 so'z; "
        "facts — 4-6 ta, heading 2-4 so'z, text bitta aniq jumla. Mavzuga oid aniq faktlar. "
        f"MUHIM: barcha matn (title, subtitle, label, heading, text) {language} tilida bo'lsin."
    )


async def _data(topic: str, language: str) -> dict:
    d = await ai.complete(_sys(language), f"Mavzu: {topic}", json_mode=True, temperature=0.6, max_tokens=1600)
    if not isinstance(d, dict):
        raise ai.AIError("Infografika ma'lumoti noto'g'ri formatda.")
    d.setdefault("title", topic)
    d.setdefault("subtitle", "")
    d["stats"] = [s for s in (d.get("stats") or []) if isinstance(s, dict) and s.get("value")][:4]
    d["facts"] = [f for f in (d.get("facts") or []) if isinstance(f, dict) and f.get("text")][:6]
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
    H = header_h + stats_h + facts_h + pad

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

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def generate(topic: str, language: str = "o'zbek") -> tuple[bytes, str]:
    """(png, caption_html) qaytaradi."""
    d = await _data(topic, language)
    caption = f"📊 <b>{d.get('title', topic)}</b>\nMavzu: {topic}"
    return await asyncio.to_thread(_render, d, topic), caption   # PIL render — thread'da
