"""Taqdimot generatsiyasi — OsonSlayd orchestrator oqimining yengil varianti.

Bosqichlar (Celery/Redis/DB'siz, bot ichida async):
  1. planner  : mavzu -> reja (sections[]) JSON
  2. formatter: reja -> slayd JSON (DeckV2 ko'rinishida) partiyalab
  3. normalize: sxemaga moslash (deterministik, LLM'siz) -> keyin pptx.build()

Slayd sxemasi OsonSlayd `schemas/slides_v2.py` ning qisqartirilgan varianti:
  deck  = {title, slides:[slide]}
  slide = {layout, elements:[element]}
  element turlari: text(role), card, step, stat, table, quote, bullet(list)

Layout to'plami (botga yetarli): title, bullets, two_column, cards, stat_grid,
numbered_list, table, quote, closing. Noma'lum layout -> bullets.
"""
from __future__ import annotations

import logging

from . import ai

log = logging.getLogger("buyurtma.slides")

LAYOUTS = {"title", "bullets", "two_column", "cards", "stat_grid",
           "numbered_list", "table", "quote", "closing"}

# OsonSlayd prompt uslubiga mos: aniq JSON sxema, tilni saqlash, yolg'on raqam yo'q.
_PLANNER_SYS = (
    "Siz tajribali taqdimot arxitektorisiz. Berilgan mavzu bo'yicha ilmiy-mantiqiy, "
    "hikoya izchilligiga ega reja tuzasiz. Har bir bo'lim bitta slaydga aylanadi. "
    "Faqat haqiqiy JSON qaytaring."
)


def _planner_user(topic: str, n: int, lang: str, extra: str) -> str:
    return (
        f"MAVZU: {topic}\n"
        f"TIL: {lang} (butun reja shu tilda)\n"
        f"SLAYDLAR SONI: aniq {n} ta (birinchi — sarlavha, oxirgi — xulosa)\n"
        f"{('QO‘SHIMCHA KO‘RSATMA: ' + extra) if extra else ''}\n\n"
        "Quyidagi JSON ni qaytaring:\n"
        '{"title": "<taqdimot sarlavhasi>", '
        '"sections": [{"heading": "<slayd sarlavhasi>", '
        '"intent": "title|content|stats|compare|list|quote|closing", '
        '"key_points": ["<qisqa fikr>", ...]}]}\n'
        f"Aniq {n} ta section bo'lsin. Yolg'on statistika kiritmang."
    )


_FORMATTER_SYS = (
    "Siz taqdimot dizayneri sisiz. Reja bo'limini chiroyli, aniq slayd JSON ga aylantirasiz. "
    "Matn qisqa va ta'sirli bo'lsin (slayd — kitob emas). Faqat haqiqiy JSON qaytaring."
)


def _formatter_user(title: str, lang: str, sections: list[dict]) -> str:
    import json as _j
    sect_json = _j.dumps(sections, ensure_ascii=False)
    return (
        f"TAQDIMOT: {title}\nTIL: {lang}\n"
        f"BO‘LIMLAR (shu tartibda, har biri 1 slayd):\n{sect_json}\n\n"
        "Har bir bo'lim uchun bitta slayd obyektini yarating. JSON:\n"
        '{"slides": [{"layout": "<layout>", "elements": [<element>, ...]}]}\n\n'
        "LAYOUT variantlari va ularning elementlari:\n"
        "- title: text(role=title), text(role=subtitle)\n"
        "- bullets: text(role=title), bullet(items=[...])\n"
        "- numbered_list: text(role=title), step(step_num,step_title,step_desc) lar\n"
        "- two_column: text(role=title), card(card_title,card_body) x2\n"
        "- cards: text(role=title), card(card_title,card_body) 2-4 ta\n"
        "- stat_grid: text(role=title), stat(stat_val,stat_lbl) 2-4 ta\n"
        "- table: text(role=title), table(columns=[...],rows=[[...]])\n"
        "- quote: quote(text,author)\n"
        "- closing: text(role=title), text(role=subtitle)\n\n"
        "Element shakllari:\n"
        '{"type":"text","role":"title|subtitle|body","text":"..."}\n'
        '{"type":"bullet","items":["...","..."]}\n'
        '{"type":"step","step_num":1,"step_title":"...","step_desc":"..."}\n'
        '{"type":"card","card_title":"...","card_body":"..."}\n'
        '{"type":"stat","stat_val":"42%","stat_lbl":"..."}\n'
        '{"type":"table","columns":["A","B"],"rows":[["1","2"]]}\n'
        '{"type":"quote","text":"...","author":"..."}\n'
        "Birinchi slayd title, oxirgisi closing bo'lsin. Yolg'on raqam ishlatmang."
    )


# --------------------------- normalize (deterministik) ---------------------------
def _as_list(v) -> list:
    return v if isinstance(v, list) else ([] if v is None else [v])


def _norm_element(el: dict) -> dict | None:
    if not isinstance(el, dict):
        return None
    t = str(el.get("type", "")).lower()
    if t == "text":
        txt = str(el.get("text", "")).strip()
        if not txt:
            return None
        role = el.get("role", "body")
        return {"type": "text", "role": role if role in ("title", "subtitle", "body", "caption") else "body",
                "text": txt[:600]}
    if t == "bullet":
        items = [str(x).strip() for x in _as_list(el.get("items")) if str(x).strip()]
        return {"type": "bullet", "items": items[:8]} if items else None
    if t == "step":
        title = str(el.get("step_title", "")).strip()
        if not title:
            return None
        return {"type": "step", "step_num": el.get("step_num") or 0,
                "step_title": title[:120], "step_desc": str(el.get("step_desc", "")).strip()[:300]}
    if t == "card":
        title = str(el.get("card_title", "")).strip()
        if not title:
            return None
        return {"type": "card", "card_title": title[:120],
                "card_body": str(el.get("card_body", "")).strip()[:400]}
    if t == "stat":
        val = str(el.get("stat_val", "")).strip()
        if not val:
            return None
        return {"type": "stat", "stat_val": val[:40], "stat_lbl": str(el.get("stat_lbl", "")).strip()[:120]}
    if t == "table":
        cols = [str(c).strip() for c in _as_list(el.get("columns"))]
        rows = [[str(c).strip() for c in _as_list(r)] for r in _as_list(el.get("rows"))]
        return {"type": "table", "columns": cols, "rows": rows} if cols else None
    if t == "quote":
        txt = str(el.get("text", "")).strip()
        if not txt:
            return None
        return {"type": "quote", "text": txt[:400], "author": str(el.get("author", "")).strip()[:80]}
    return None


def normalize_deck(raw: dict, title: str) -> dict:
    """LLM javobini xavfsiz, sxemaga mos deck ga aylantiradi."""
    slides_out: list[dict] = []
    for s in _as_list(raw.get("slides")):
        if not isinstance(s, dict):
            continue
        layout = str(s.get("layout", "bullets")).lower()
        if layout not in LAYOUTS:
            layout = "bullets"
        els = [e for e in (_norm_element(x) for x in _as_list(s.get("elements"))) if e]
        if not els:
            continue
        slides_out.append({"layout": layout, "elements": els})
    return {"title": title or raw.get("title") or "Taqdimot", "slides": slides_out}


# --------------------------- ommaviy generatsiya ---------------------------
async def generate(topic: str, *, slide_count: int = 8, language: str = "o'zbek",
                   extra: str = "", progress=None) -> dict:
    """Mavzu -> tayyor deck (normalize qilingan). progress(str) — ixtiyoriy status callback.

    AI kalit yo'q bo'lsa yoki hamma provayder ishlamasa ai.AIError ko'tariladi.
    """
    slide_count = max(3, min(int(slide_count or 8), 20))

    if progress:
        await progress("Reja tuzilyapti…")
    plan = await ai.complete(_PLANNER_SYS, _planner_user(topic, slide_count, language, extra),
                             json_mode=True, temperature=0.6, max_tokens=2048)
    title = str(plan.get("title") or topic).strip()
    sections = [s for s in _as_list(plan.get("sections")) if isinstance(s, dict)]
    if not sections:
        raise ai.AIError("Reja bo'sh chiqdi, mavzuni aniqroq yozing.")

    if progress:
        await progress(f"{len(sections)} ta slayd yozilyapti…")
    # partiyalab formatlash (uzun deck ni bo'lib) — token limitidan himoya
    batch = 6
    all_slides: list[dict] = []
    for i in range(0, len(sections), batch):
        chunk = sections[i:i + batch]
        res = await ai.complete(_FORMATTER_SYS, _formatter_user(title, language, chunk),
                                json_mode=True, temperature=0.7, max_tokens=4096)
        all_slides.extend(_as_list(res.get("slides")))

    deck = normalize_deck({"slides": all_slides, "title": title}, title)
    if not deck["slides"]:
        raise ai.AIError("Slaydlar yaratilmadi, qayta urinib ko'ring.")
    log.info("deck tayyor: %s slayd (%s)", len(deck["slides"]), title)
    return deck
