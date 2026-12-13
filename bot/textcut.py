"""Matnni qisqartirish — hech qachon so'z o'rtasida emas va «…» siz (mijoz: kesilgan matn ko'rinmasin).

Barcha ko'rinadigan matn kesimlari (slayd sarlavhasi, muqova rejasi, pastki yozuv, 3D kartalar) shu
funksiyadan o'tadi: avval jumla chegarasi (yarmidan keyin bo'lsa), bo'lmasa oxirgi bo'sh joy."""
from __future__ import annotations

import re

_END = re.compile(r"[.!?…](?=\s)")


def cut(v, n: int, *, sentence: bool = True) -> str:
    if v is None:
        return ""
    t = str(v).strip()
    if len(t) <= n:
        return t
    head = t[:n]
    nl = head.rfind("\n")
    if nl >= n * 0.5:                      # ko'p qatorli (adabiyotlar): oxirgi to'liq qatorda to'xtaydi
        return head[:nl].rstrip()
    if sentence:
        ends = [m.end() for m in _END.finditer(head + " ") if m.end() <= n]
        if ends and ends[-1] >= n * 0.5:
            return head[:ends[-1]].strip()
    sp = head.rfind(" ")
    return (head[:sp] if sp >= n * 0.4 else head).rstrip(" ,;:-–—(")
