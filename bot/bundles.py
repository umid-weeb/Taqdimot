"""Design bundles (plan/feature-design-bundles-4.md, Phase B).

A bundle is a deck design: palette + font pair + the font PowerPoint gets.
The registry lives in `app/agents/design_bundles.json`; the frontend keeps a
byte-identical copy (`frontend/src/features/presentation/bundles.json`,
guarded by tests/test_design_bundles.py) and runs the same matcher in
`match.ts`, so the design suggested while typing is the one the server
would pick.

Matching is a keyword lookup, not a model call: it costs nothing per
keystroke and gives the same answer every time for the same topic.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

_PATH = Path(__file__).resolve().parent / "design_bundles.json"

# Uzbek and Russian Cyrillic → the Latin spelling the keywords use.
_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
}
_APOSTROPHES = re.compile(r"[ʻʼ‘’'`´]")
_NON_WORD = re.compile(r"[^a-z0-9]+")
# "miyya" and "miya", "kasallik" and "kasalik" are the same word to a student typing fast.
_DOUBLE = re.compile(r"([a-z])\1+")


@lru_cache(maxsize=1)
def registry() -> dict:
    with _PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=1)
def _by_id() -> Dict[str, dict]:
    return {b["id"]: b for b in registry()["bundles"]}


def get(bundle_id: Optional[str]) -> Optional[dict]:
    return _by_id().get(bundle_id or "")


def ids() -> List[str]:
    return list(_by_id())


def normalize(text: str) -> str:
    """Lower-case Latin words separated by single spaces ("Oʻrta Osiyo" → "orta osiyo")."""
    s = _APOSTROPHES.sub("", (text or "").lower())
    s = "".join(_CYR.get(ch, ch) for ch in s)
    return _DOUBLE.sub(r"\1", _NON_WORD.sub(" ", s)).strip()


def _hits(words: List[str], joined: str, keyword: str) -> bool:
    if " " in keyword:
        return f" {keyword}" in f" {joined}"
    # Short stems ("ai", "it", "sud") must be the whole word; longer ones are
    # stems ("iqtisod" → "iqtisodiyot", "iqtisodiy").
    if len(keyword) <= 3:
        return keyword in words
    return any(w.startswith(keyword) for w in words)


@lru_cache(maxsize=None)
def _keywords(bundle_id: str) -> tuple:
    """Keywords in the same normalized form as topics (doubled letters collapsed)."""
    return tuple(dict.fromkeys(normalize(k) for k in _by_id()[bundle_id]["keywords"]))


def scores(topic: str) -> Dict[str, int]:
    joined = normalize(topic)
    words = joined.split()
    out: Dict[str, int] = {}
    for b in registry()["bundles"]:
        n = 0
        for k in _keywords(b["id"]):
            if _hits(words, joined, k):
                n += 2 if " " in k else 1
        if n:
            out[b["id"]] = n
    return out


def match(topic: str, k: int = 3) -> List[str]:
    """Best `k` bundle ids for a topic, best first; generic designs fill the rest."""
    s = scores(topic)
    order = {bid: i for i, bid in enumerate(ids())}
    ranked = sorted(s, key=lambda bid: (-s[bid], order[bid]))
    for bid in registry()["fallback_order"]:
        if bid not in ranked:
            ranked.append(bid)
    return ranked[:k]


def palette(bundle_id: str) -> Optional[Dict[str, str]]:
    b = get(bundle_id)
    if not b:
        return None
    return {key: value.lstrip("#").upper() for key, value in b["palette"].items()}


def pptx_display_font(bundle_id: Optional[str]) -> str:
    b = get(bundle_id)
    return (b or {}).get("fonts", {}).get("pptx_display") or "Arial"


def is_known(theme: Optional[str]) -> bool:
    """A known bundle id."""
    return bool(theme) and theme in _by_id()


def resolve(theme: Optional[str], topic: str) -> str:
    """The design a new deck gets: the one asked for, else the topic's best match."""
    if theme and theme != "auto" and is_known(theme):
        return theme
    return match(topic, 1)[0]
