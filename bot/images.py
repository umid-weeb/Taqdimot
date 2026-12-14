"""Mavzuga mos rasm qidirish + xavfsiz yuklab olish (OsonSlayd image_search yengil varianti).

Manbalar — barchasi rasmiy, bepul, kalitsiz:
  1. Wikimedia Commons (diagramma, sxema, foto)
  2. Wikipedia PageImages (maqola rasmi)
O'zbekcha mavzu avtomatik inglizchaga o'giriladi (Wikipedia tillararo havolalari).
Ixtiyoriy Unsplash/Pexels kalitlari admin paneldan qo'yilsa, ular ham ishlatiladi.

safe_download_image() — SSRF'dan himoyalangan sinxron yuklovchi (pptx_v2 chaqiradi).
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import time
from typing import Dict, List, Optional
from urllib.parse import urlsplit

import httpx

log = logging.getLogger("buyurtma.images")

WIKIMEDIA_API = "https://commons.wikimedia.org/w/api.php"
WIKIPEDIA_EN_API = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_UZ_API = "https://uz.wikipedia.org/w/api.php"
# Wikimedia robot siyosati: UA da aloqa manzili bo'lmasa 403 (https://w.wiki/4wJS)
USER_AGENT = "BuyurtmaBot/1.0 (https://github.com/umid-weeb/Taqdimot; academic presentations)"
MIN_IMAGE_WIDTH = 500
MAX_IMAGE_BYTES = 12 * 1024 * 1024

# Optional stock-photo keys, set from the admin panel (bot DB) at startup.
_UNSPLASH_KEY = ""
_PEXELS_KEY = ""


def set_stock_keys(unsplash: str = "", pexels: str = "") -> None:
    global _UNSPLASH_KEY, _PEXELS_KEY
    _UNSPLASH_KEY = (unsplash or "").strip()
    _PEXELS_KEY = (pexels or "").strip()


# --------------------------------------------------------------- tiny TTL cache
_CACHE: Dict[str, tuple] = {}
_CACHE_TTL = 86400 * 3


def _cache_get(key: str):
    hit = _CACHE.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    return None


def _cache_set(key: str, val) -> None:
    if len(_CACHE) > 2000:
        _CACHE.clear()
    _CACHE[key] = (time.time() + _CACHE_TTL, val)


# --------------------------------------------------------------- safe download
def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = info[4][0]
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast:
            return False
    return True


def safe_download_image(url: str) -> Optional[bytes]:
    """Rasmni xavfsiz yuklaydi: faqat https, faqat ochiq (public) IP, hajm cheklovi."""
    if not url or not isinstance(url, str):
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return None
    if not _is_public_host(parts.hostname):
        log.info("image host rejected (not public): %s", parts.hostname)
        return None
    try:
        with httpx.Client(follow_redirects=True, timeout=12.0,
                          headers={"User-Agent": USER_AGENT}) as client:
            with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    return None
                ctype = resp.headers.get("content-type", "")
                if not ctype.startswith("image/"):
                    return None
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf += chunk
                    if len(buf) > MAX_IMAGE_BYTES:
                        return None
                return bytes(buf)
    except Exception as exc:  # noqa: BLE001
        log.info("image download failed (%s): %s", url[:70], exc)
        return None


# --------------------------------------------------------------- uz -> en
_UZ_SUFFIX_RE = re.compile(r"\b(\w+)(ning|dagi|dan|ga|da|ni|lar|si|lari)\b", re.IGNORECASE)
_UZ_FILLERS = ("va", "hamda", "haqida", "asosiy", "tuzilishi", "ahamiyati", "tarixi", "asoslari")
_UZ_MARKERS = ("tuzilishi", "tarixi", "asoslari", "tushunchasi", "sohasi", "va", "haqida",
               "bosqichlari", "ahamiyati", "tizimi", "nazariyasi", "qoidalari")


def uz_to_en(term: str) -> str:
    """O'zbekcha atamani inglizcha Wikipedia sarlavhasiga o'giradi (tillararo havola)."""
    if not term or not term.strip():
        return ""
    clean = re.sub(r"['’‘`´ʻʼ]", "", term.strip())
    words = [w for w in clean.split() if w.lower() not in _UZ_FILLERS]
    q = " ".join(words[:4]) if words else clean
    ck = f"uz2en:{q.lower()}"
    cached = _cache_get(ck)
    if isinstance(cached, str):
        return cached
    try:
        r = httpx.get(WIKIPEDIA_UZ_API, timeout=4.0, headers={"User-Agent": USER_AGENT}, params={
            "action": "query", "generator": "search", "gsrsearch": q, "gsrlimit": "1",
            "prop": "langlinks", "lllang": "en", "format": "json"})
        if r.status_code == 200:
            for _, p in (r.json().get("query") or {}).get("pages", {}).items():
                ll = p.get("langlinks") or []
                if ll and ll[0].get("*"):
                    _cache_set(ck, ll[0]["*"])
                    return ll[0]["*"]
    except Exception as exc:  # noqa: BLE001
        log.debug("uz_to_en failed: %s", exc)
    _cache_set(ck, "")
    return ""


# --------------------------------------------------------------- relevance + safety
_STOP = {"the", "and", "for", "with", "from", "this", "that", "of", "in", "on", "at", "to", "by", "an", "a", "or",
         "as", "is", "are", "be", "view", "image", "photo", "picture", "diagram", "illustration", "file",
         "modern", "concept", "general", "structure", "system", "process", "model", "overview", "scheme",
         "chart", "map", "people", "group", "type", "types", "example", "new", "old"}
_WORD_RE = re.compile(r"[a-z][a-z0-9]{2,}")
# Akademik botda ochiq-sochiq kontentni chetlab o'tish uchun minimal bloklist.
_EXPLICIT = re.compile(r"nud|naked|porn|erotic|sex|breast|penis|vagina|genital|nsfw", re.IGNORECASE)
_DIAGRAM_RE = re.compile(r"diagram|scheme|schema|schematic|labell?ed|anatomy|structure|infographic|svg")
# Ilmiy maqola rasmi (tajriba grafigi, taqqoslash) — slaydda tushunarsiz, ko'pincha chet tilidagi yozuvli.
# Faqat maqolaga xos belgilar: «Periodic table», «spectrum», «graph» kabi to'g'ri o'quv rasmlari o'tadi.
# Real misollar (2026-12-14): «CompDepth Exp», «A combined electrochemical–biological system for…»,
# «Natural Photosynthesis vs the Bionic Leaf».
_FIGURE_RE = re.compile(r"\b(exp|fig\.?\s*\d+|figure\s*\d+|et al|vs|versus|system for|journal|abstract|"
                        r"poster|screenshot|statistics)\b", re.I)


# Commons fayl nomidagi til belgisi: «Plant cell structure-ru-v2», «Thylakoid membrane bg» — rasm ichidagi
# yozuvlar o'sha tilda (o'zbek talaba uchun tushunarsiz). Inglizcha (en) va o'zbekcha (uz) o'tadi.
_FOREIGN_LABEL_RE = re.compile(
    r"(?:[-_ (]|^)(ru|bg|de|es|fr|it|pt|nl|pl|cs|sk|uk|be|sr|hr|sl|hu|ro|el|tr|fa|ar|he|zh|ja|ko|ca|sv|fi|da|no|"
    r"vi|id|th|hi)(?:[-_ ]?v?\d+)?\)?\s*$", re.I)


def is_figure(caption: str) -> bool:
    """Slaydga yaramaydigan rasm: ilmiy maqola grafigi yoki chet tilidagi yozuvli sxema."""
    c = (caption or "").strip()
    return bool(_FIGURE_RE.search(c) or _FOREIGN_LABEL_RE.search(c))


def _terms(text: str) -> List[str]:
    out: List[str] = []
    for w in _WORD_RE.findall((text or "").lower()):
        if w in _STOP:
            continue
        stem = w[:5]
        if stem not in out:
            out.append(stem)
    return out


def _relevance(query_terms: List[str], text: str) -> float:
    if not query_terms:
        return 0.0
    hay = set(w[:5] for w in _WORD_RE.findall((text or "").lower()))
    return sum(1 for t in query_terms if t in hay) / len(query_terms)


def _explicit(*texts: str) -> bool:
    return any(_EXPLICIT.search(t or "") for t in texts)


def _plain(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


# --------------------------------------------------------------- stock (optional)
def _unsplash(query: str, limit: int) -> List[Dict]:
    if not _UNSPLASH_KEY:
        return []
    try:
        r = httpx.get("https://api.unsplash.com/search/photos", timeout=6.0,
                      headers={"User-Agent": USER_AGENT, "Authorization": f"Client-ID {_UNSPLASH_KEY}"},
                      params={"query": query, "per_page": min(limit, 10), "orientation": "landscape"})
        if r.status_code != 200:
            return []
        out = []
        for ph in (r.json().get("results") or [])[:limit]:
            url = (ph.get("urls") or {}).get("regular") or (ph.get("urls") or {}).get("full")
            if not url:
                continue
            author = ((ph.get("user") or {}).get("name") or "").strip()
            out.append({"url": url.split("?", 1)[0] + "?w=1600&fm=jpg",
                        "caption": _plain(ph.get("alt_description") or query)[:140],
                        "attribution": (f"{author} / Unsplash" if author else "Unsplash")[:160],
                        "license": "Unsplash", "width": ph.get("width"), "height": ph.get("height"),
                        "about": _plain(ph.get("description") or ph.get("alt_description") or query)[:200]})
        return out
    except Exception as exc:  # noqa: BLE001
        log.info("unsplash failed: %s", exc)
        return []


def _pexels(query: str, limit: int) -> List[Dict]:
    if not _PEXELS_KEY:
        return []
    try:
        r = httpx.get("https://api.pexels.com/v1/search", timeout=6.0,
                      headers={"User-Agent": USER_AGENT, "Authorization": _PEXELS_KEY},
                      params={"query": query, "per_page": min(limit, 10), "orientation": "landscape"})
        if r.status_code != 200:
            return []
        out = []
        for ph in (r.json().get("photos") or [])[:limit]:
            url = (ph.get("src") or {}).get("large") or (ph.get("src") or {}).get("original")
            if not url:
                continue
            author = (ph.get("photographer") or "").strip()
            out.append({"url": url.split("?", 1)[0] + "?auto=compress&w=1600",
                        "caption": _plain(ph.get("alt") or query)[:140],
                        "attribution": (f"{author} / Pexels" if author else "Pexels")[:160],
                        "license": "Pexels", "width": ph.get("width"), "height": ph.get("height"),
                        "about": _plain(ph.get("alt") or query)[:200]})
        return out
    except Exception as exc:  # noqa: BLE001
        log.info("pexels failed: %s", exc)
        return []


# --------------------------------------------------------------- main search
def search_photos(query: str, *, limit: int = 1, lang: str = "uz", prefer_photo: bool = False,
                  must: str = "", relevant_only: bool = True) -> List[Dict]:
    """Mavzuga mos rasm(lar). Wikimedia Commons -> Wikipedia PageImages -> (ixtiyoriy) stock.

    Natija: [{"url","caption","source","attribution","license","width","height","about"}].
    `relevant_only` — faqat so'rov so'zlariga mos rasmlar (noto'g'ri rasm slaydga tushmasin).
    """
    if not query or not query.strip():
        return []
    ck = f"photos:{query.strip().lower()}:{limit}:{int(prefer_photo)}:{must.lower()}:{int(bool(_UNSPLASH_KEY or _PEXELS_KEY))}"
    cached = _cache_get(ck)
    if isinstance(cached, list):
        return cached

    search_en = query.strip()
    has_uz = any(ord(c) > 127 for c in search_en) or any(m in search_en.lower() for m in _UZ_MARKERS)
    if has_uz:
        translated = uz_to_en(search_en)
        search_en = translated or _UZ_SUFFIX_RE.sub(r"\1", search_en).strip()

    q_terms = _terms(search_en)
    must_terms = _terms(must)
    headers = {"User-Agent": USER_AGENT}
    results: List[Dict] = []
    seen: set = set()

    def _accept(hay: str) -> bool:
        if not relevant_only:
            return True
        rel = _relevance(q_terms, hay)
        must_hit = bool(must_terms) and _relevance(must_terms, hay) > 0
        return rel >= 0.5 or (rel > 0 and must_hit)

    # 1. Wikimedia Commons
    try:
        r = httpx.get(WIKIMEDIA_API, timeout=5.0, headers=headers, params={
            "action": "query", "generator": "search", "gsrnamespace": "6",
            "gsrsearch": f"{search_en} filetype:bitmap", "gsrlimit": str(max(limit * 4, 12)),
            "prop": "imageinfo", "iiprop": "url|mime|size|extmetadata", "iiurlwidth": "1600",
            "iiextmetadatafilter": "Artist|LicenseShortName|Categories|ImageDescription|ObjectName",
            "format": "json"})
        if r.status_code == 200:
            cands = []
            pages = (r.json().get("query") or {}).get("pages", {})
            for _, page in sorted(pages.items(), key=lambda x: x[1].get("index", 99)):
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                img_url = (info.get("thumburl") or info.get("url") or "").split("?", 1)[0]
                mime = info.get("mime", "")
                if (info.get("width") or 0) < MIN_IMAGE_WIDTH or mime not in ("image/png", "image/jpeg", "image/webp"):
                    continue
                raw_title = page.get("title", "").replace("File:", "")
                meta = info.get("extmetadata") or {}
                about = " ".join(_plain(str((meta.get(k) or {}).get("value") or ""))
                                 for k in ("ObjectName", "ImageDescription", "Categories"))[:600]
                hay = f"{raw_title} {about}"
                if _explicit(raw_title, about) or not _accept(hay):
                    continue
                w, h = info.get("thumbwidth") or info.get("width") or 0, info.get("thumbheight") or info.get("height") or 1
                is_diagram = bool(_DIAGRAM_RE.search(raw_title.lower())) or mime == "image/png"
                rel = _relevance(q_terms, hay) + (0.5 if must_terms and _relevance(must_terms, hay) > 0 else 0)
                score = rel * 4
                if prefer_photo:
                    score += -4 if is_diagram else 1
                    if h and 1.2 <= w / h <= 2.1:
                        score += 1
                    elif h and w / h < 1:
                        score -= 1
                artist = _plain(((meta.get("Artist") or {}).get("value")) or "")
                cands.append((score, {
                    "url": img_url, "caption": (re.sub(r"\.[a-zA-Z0-9]+$", "", raw_title).replace("_", " ").strip() or query)[:140],
                    "source": "Wikimedia Commons", "width": w, "height": h,
                    "attribution": (f"{artist} / Wikimedia Commons" if artist else "Wikimedia Commons")[:160],
                    "license": _plain(((meta.get("LicenseShortName") or {}).get("value")) or "")[:40],
                    "about": about[:200], "diagram": is_diagram}))
            cands.sort(key=lambda sc: -sc[0])
            for _, c in cands:
                if len(results) >= limit:
                    break
                if c["url"] not in seen:
                    seen.add(c["url"])
                    results.append(c)
    except Exception as exc:  # noqa: BLE001
        log.info("Commons search failed (%s): %s", search_en, exc)

    # 2. optional stock photos (only when a key is set and we still need pictures)
    if len(results) < limit and (_UNSPLASH_KEY or _PEXELS_KEY):
        for c in _unsplash(search_en, limit) + _pexels(search_en, limit):
            if len(results) >= limit:
                break
            if c["url"] not in seen and not _explicit(c.get("caption", ""), c.get("about", "")):
                seen.add(c["url"])
                results.append(c)

    # 3. Wikipedia PageImages (last resort)
    if len(results) < limit:
        try:
            r = httpx.get(WIKIPEDIA_EN_API, timeout=5.0, headers=headers, params={
                "action": "query", "generator": "search", "gsrsearch": search_en,
                "gsrlimit": str(max(limit * 2, 4)), "prop": "pageimages", "piprop": "thumbnail",
                "pithumbsize": "1280", "format": "json"})
            if r.status_code == 200:
                pages = (r.json().get("query") or {}).get("pages", {})
                for _, p in sorted(pages.items(), key=lambda x: x[1].get("index", 99)):
                    if len(results) >= limit:
                        break
                    thumb = p.get("thumbnail") or {}
                    src = thumb.get("source")
                    title = p.get("title", query)
                    if not src or src in seen or _explicit(title):
                        continue
                    if relevant_only and _relevance(q_terms, title) < 0.5:
                        continue
                    seen.add(src)
                    results.append({"url": src.split("?", 1)[0], "caption": title[:140], "source": "Wikipedia",
                                    "width": thumb.get("width"), "height": thumb.get("height"),
                                    "attribution": f"Wikipedia — {title}"[:160], "license": "", "about": title[:200]})
        except Exception as exc:  # noqa: BLE001
            log.info("Wikipedia PageImages failed (%s): %s", search_en, exc)

    if results:
        _cache_set(ck, results)
    return results
