"""Krosvord generatori.

AI mavzu bo'yicha so'z + ta'rif (clue) beradi; interlocking algoritm so'zlarni kesishtirib
to'rga joylaydi; Pillow ikki rasm chizadi — bo'sh krossvord (raqamli kataklar, har javobning
bosh harfi xira rangda yozilgan) va javoblar.
Clue'lar matn sifatida (Gorizontal / Vertikal) yuboriladi. AI yo'q bo'lsa AIError ko'tariladi.
"""
from __future__ import annotations

import asyncio
import html
import io
import re
from dataclasses import dataclass, field

from . import ai, gfx


def _sys(language: str, count: int | None = None) -> str:
    want = f"{count + 4}-{count + 6}" if count else "12-14"
    return (
        "Sen krossvord uchun so'z-ta'rif juftliklarini tuzasan. Faqat JSON massiv qaytar: "
        '[{"word":"...","clue":"..."}]. Qoidalar: word — BITTA so\'z, 3-10 ta harf, '
        "probel va tiresiz, qisqartma emas; o' va g' harflari to'g'ri yozilsin (O'QITUVCHI); "
        "clue — o'sha so'zning qisqa ta'rifi yoki savoli, javob bilan bir xil son va zamonda; "
        f"javob so'zi yoki uning o'zagi clue ichida bo'lmasin. {want} ta juftlik ber, "
        "so'zlar bir-biri bilan umumiy harflarga ega bo'lsin. "
        f"MUHIM: word va clue — barchasi {language} tilida bo'lsin."
    )


Word = tuple  # harflar: o'zbek lotinidagi O' va G' — bitta katak («O'QITUVCHI» → O', Q, I, ...)


@dataclass
class _Placed:
    word: Word
    clue: str
    r: int
    c: int
    horizontal: bool
    number: int = 0


@dataclass
class Puzzle:
    placed: list[_Placed] = field(default_factory=list)
    rows: int = 0
    cols: int = 0


_APOS = "'‘’ʻʼ`´"


def _norm_word(w: str) -> Word:
    """So'z → katta harflar ketma-ketligi. O'zbek lotinidagi O' va G' bitta harf (bitta katak):
    apostrofni olib tashlash so'zni buzardi («O'QITUVCHI» → «OQITUVCHI»). Boshqa apostrof
    (tutuq belgisi: «MA'NO») katak olmaydi. Lotin va kirill harflari saqlanadi."""
    w = (w or "").strip().upper()
    out: list[str] = []
    for ch in w:
        if ch in _APOS:
            if out and out[-1] in ("O", "G"):
                out[-1] += "'"
            continue
        if re.match(r"[A-ZА-ЯЁЎҚҒҲ]", ch):
            out.append(ch)
    return tuple(out)


def _stem_in_clue(word: Word, clue: str) -> bool:
    """Javob (yoki uning birinchi 5 harfi — o'zagi) ta'rif ichida bormi? (S16: javob ta'rifda bo'lmaydi)"""
    flat = "".join(word).replace("'", "")
    c = re.sub(r"[^A-ZА-ЯЁЎҚҒҲ]", "", clue.upper().replace("'", ""))
    return bool(flat) and (flat in c or (len(flat) >= 6 and flat[:5] in c))


async def _ai_words(topic: str, language: str, count: int | None = None) -> list[tuple[Word, str]]:
    try:
        data = await ai.complete(_sys(language, count), f"Mavzu: {topic}", json_mode=True, temperature=0.8,
                                 max_tokens=2600)
    except ai.ProviderError:
        raise
    except ai.AIError:
        # bir martalik buzuq JSON — sovuqroq haroratda yana bir bor (provayder sovutilgan bo'lsa darhol tushadi)
        data = await ai.complete(_sys(language, count), f"Mavzu: {topic}", json_mode=True, temperature=0.5,
                                 max_tokens=2600)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    if isinstance(data, dict):
        data = data.get("items") or data.get("words") or next((v for v in data.values() if isinstance(v, list)), [])
    for it in (data or []):
        if not isinstance(it, dict):
            continue
        w = _norm_word(it.get("word") or it.get("soz") or "")
        clue = (it.get("clue") or it.get("tarif") or it.get("savol") or "").strip()
        if 3 <= len(w) <= 10 and clue and w not in seen and not _stem_in_clue(w, clue):
            seen.add(w)
            out.append((w, clue[:200]))
    return out


def _fits(grid: dict, word: Word, r: int, c: int, horizontal: bool) -> int:
    """Joylash mumkinmi? -1 = yo'q, aks holda kesishishlar soni."""
    crosses = 0
    dr, dc = (0, 1) if horizontal else (1, 0)
    # so'z oldi va keyini bo'sh bo'lishi shart (so'zlar yopishmasin)
    before = (r - dr, c - dc)
    after = (r + dr * len(word), c + dc * len(word))
    if before in grid or after in grid:
        return -1
    for i, ch in enumerate(word):
        rr, cc = r + dr * i, c + dc * i
        cur = grid.get((rr, cc))
        if cur is not None:
            if cur != ch:
                return -1
            crosses += 1
        else:
            # kesishmagan katak: perpendikulyar qo'shnilar bo'sh bo'lishi kerak
            if horizontal:
                if (rr - 1, cc) in grid or (rr + 1, cc) in grid:
                    return -1
            else:
                if (rr, cc - 1) in grid or (rr, cc + 1) in grid:
                    return -1
    return crosses


def _build(words: list[tuple[Word, str]]) -> Puzzle:
    words = sorted(words, key=lambda x: -len(x[0]))
    grid: dict[tuple[int, int], str] = {}
    placed: list[_Placed] = []

    first_w, first_c = words[0]
    for i, ch in enumerate(first_w):
        grid[(0, i)] = ch
    placed.append(_Placed(first_w, first_c, 0, 0, True))

    pending = words[1:]
    for _ in range(3):  # bir necha o'tish — ilk bor joylanmaganini keyin urinamiz
        rest: list[tuple[Word, str]] = []
        for word, clue in pending:
            best = None  # (crosses, r, c, horizontal)
            for i, ch in enumerate(word):
                for (gr, gc), gch in list(grid.items()):
                    if gch != ch:
                        continue
                    # mavjud katakka perpendikulyar joylaymiz
                    for horiz in (True, False):
                        r = gr - (0 if horiz else i)
                        c = gc - (i if horiz else 0)
                        cr = _fits(grid, word, r, c, horiz)
                        if cr >= 1 and (best is None or cr > best[0]):
                            best = (cr, r, c, horiz)
            if best is None:
                rest.append((word, clue))
                continue
            _, r, c, horiz = best
            dr, dc = (0, 1) if horiz else (1, 0)
            for i, ch in enumerate(word):
                grid[(r + dr * i, c + dc * i)] = ch
            placed.append(_Placed(word, clue, r, c, horiz))
        if not rest or rest == pending:
            break
        pending = rest

    # koordinatalarni 0 dan boshlab normallaymiz
    min_r = min(r for r, _ in grid)
    min_c = min(c for _, c in grid)
    for p in placed:
        p.r -= min_r
        p.c -= min_c
    rows = max(r for r, _ in grid) - min_r + 1
    cols = max(c for _, c in grid) - min_c + 1

    # raqamlash: so'z boshi bo'lgan kataklar, o'qish tartibida
    starts = sorted({(p.r, p.c) for p in placed})
    numbers = {cell: i + 1 for i, cell in enumerate(starts)}
    for p in placed:
        p.number = numbers[(p.r, p.c)]
    return Puzzle(placed, rows, cols)


def _render(pz: Puzzle, topic: str, *, answers: bool) -> bytes:
    from PIL import Image, ImageDraw

    cell = 54
    pad = 40
    title_h = 90
    w = pz.cols * cell + pad * 2
    h = pz.rows * cell + pad * 2 + title_h
    bg = (248, 249, 251)
    ink = (17, 24, 39)
    line = (203, 213, 225)
    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)

    d.text((pad, 28), ("Javoblar — " if answers else "Krossvord — ") + topic[:40],
           fill=ink, font=gfx.font(30, bold=True))

    # qaysi kataklar so'z qismi va har birining harfi
    letters: dict[tuple[int, int], str] = {}
    nums: dict[tuple[int, int], int] = {}
    for p in pz.placed:
        dr, dc = (0, 1) if p.horizontal else (1, 0)
        for i, ch in enumerate(p.word):
            letters[(p.r + dr * i, p.c + dc * i)] = ch
        nums[(p.r, p.c)] = p.number

    fnt = gfx.font(28, bold=True)
    nfnt = gfx.font(15, bold=False)
    for (r, c), ch in letters.items():
        x0 = pad + c * cell
        y0 = pad + title_h + r * cell
        d.rectangle([x0, y0, x0 + cell, y0 + cell], fill=(255, 255, 255), outline=line, width=2)
        if (r, c) in nums:
            d.text((x0 + 4, y0 + 2), str(nums[(r, c)]), fill=(100, 116, 139), font=nfnt)
        # bo'sh krossvordda har javobning BOSH HARFI ko'rsatiladi (yordam: egasi qarori 2026-12-11);
        # u o'quvchi yozadigan harfdan farqlanishi uchun xira rangda chiziladi
        hint = not answers and (r, c) in nums
        if answers or hint:
            ch = ch.replace("'", "ʻ")      # O' → Oʻ (o'zbek lotin harfi, bitta katak)
            f = fnt if len(ch) == 1 else gfx.font(24, bold=True)
            tw = d.textlength(ch, font=f)
            d.text((x0 + (cell - tw) / 2, y0 + cell / 2 - 16), ch, fill=(100, 116, 139) if hint else ink, font=f)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _clues_text(pz: Puzzle) -> str:
    across = sorted([p for p in pz.placed if p.horizontal], key=lambda p: p.number)
    down = sorted([p for p in pz.placed if not p.horizontal], key=lambda p: p.number)
    lines = ["<b>➡️ Gorizontal</b>"]
    # oxirida javob uzunligi «(6)» — katak soni (O' bitta katak)
    lines += [f"{p.number}. {html.escape(p.clue, quote=False)} ({len(p.word)})" for p in across] or ["—"]
    lines += ["", "<b>⬇️ Vertikal</b>"]
    lines += [f"{p.number}. {html.escape(p.clue, quote=False)} ({len(p.word)})" for p in down] or ["—"]
    return "\n".join(lines)


def build_n(words: list[tuple[Word, str]], count: int | None) -> Puzzle:
    """Krossvord; `count` berilsa joylangan so'zlar soni undan oshmaydi (ortiqchasi tashlanadi)."""
    pz = _build(words)
    if count and len(pz.placed) > count:
        keep = {p.word for p in pz.placed[:count]}
        pz = _build([w for w in words if w[0] in keep])
    return pz


async def generate(topic: str, language: str = "o'zbek", count: int | None = None) -> tuple[bytes, bytes, str]:
    """(puzzle_png, answers_png, clues_html) qaytaradi. Kamida 4 so'z joylanmasa AIError."""
    words = await _ai_words(topic, language, count)
    if len(words) < 4:
        raise ai.AIError("Bu mavzuga yetarli so'z topilmadi, boshqacha yozib ko'ring.")
    pz = await asyncio.to_thread(build_n, words, count)   # CPU: event loop'ni to'xtatmasin
    if len(pz.placed) < 4:
        raise ai.AIError("Krossvord tuzilmadi, mavzuni aniqroq yozib ko'ring.")
    return await asyncio.to_thread(
        lambda: (_render(pz, topic, answers=False), _render(pz, topic, answers=True), _clues_text(pz)))
