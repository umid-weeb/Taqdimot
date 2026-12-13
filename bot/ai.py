"""Yengil ko'p-provayderli AI client — buyurtmachi `.env` dagi o'z kalitlarini ishlatadi.

OsonSlayd `ai_client.py` + `orchestrator._json` strukturasiga mos, lekin Redis/Postgres/Celery'siz:
  - provayder `.env` dan quriladi (DB registry yo'q);
  - kaskad: kaliti bor provayderlar ketma-ket sinaladi;
  - circuit breaker: 429/5xx bergan provayder xotirada 60s (yomon kalit 401/403 → 900s) sovutiladi;
  - `complete()` matn yoki `json_mode=True` da lenient-parse qilingan JSON qaytaradi.

Provayder tartibi: AI_PROVIDER_ORDER (.env) yoki standart [gemini, deepseek, openai, groq, anthropic].
Faqat kaliti bor provayderlar faol bo'ladi.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import time
from dataclasses import dataclass, replace

import httpx

from . import config

# Foydalanuvchi yuborgan .docx matni (bot/source.py). O'rnatilgan bo'lsa har so'rovga qo'shiladi.
SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("buyurtma_source", default="")

log = logging.getLogger("buyurtma.ai")

TIMEOUT = float(config._clean(os.getenv("AI_TIMEOUT_SECONDS")) or 120)

# --- bazadan boshqariladigan sozlamalar (admin paneldan) keshi ---
# Admin paneldan kalit/model/yoqish o'zgarganda refresh_from_db() yangilaydi.
_db_keys: dict[str, str] = {}       # name -> API kalit (bazada)
_db_models: dict[str, str] = {}     # name -> model override (bazada)
_db_pro_models: dict[str, str] = {}  # name -> Professional (kuchli) model override (bazada)
_db_flag: dict[str, str] = {}       # name -> "on" | "off" | "" (sozlanmagan)

# Professional daraja uchun har provayderning kuchliroq modeli (standart).
# Admin panel (aimodel_pro:<name>) yoki .env (<NAME>_PRO_MODEL) bilan almashtiriladi.
# complete(pro=True) avval shuni sinaydi; model mavjud emas yoki band bo'lsa
# (400/403/404/429/503) jim asosiy modelга qaytadi — flash-only yoki kvotasi kam
# Gemini kaliti ham ishlayveradi (pro va flash kvotalari alohida).
_PRO_DEFAULTS = {
    "gemini": "gemini-pro-latest",
    "deepseek": "deepseek-reasoner",
    "openai": "gpt-4o",
    "groq": "llama-3.3-70b-versatile",
    "anthropic": "claude-opus-4-1",
}

# Asosiy model band/mavjud emas bo'lsa oxirgi zaxira (shu provayder ichida).
# Gemini: flash-latest ko'pincha 503 (overload) bo'ladi — lite har doim ochiq.
_FALLBACK_MODELS = {
    "gemini": ["gemini-flash-lite-latest"],
}


async def refresh_from_db(db) -> None:
    """Admin paneldagi provayder sozlamalarini bazadan keshga yuklaydi."""
    from . import db as dbm  # kech import — tsikldan qochish
    for name in config.PROVIDER_ENV:
        _db_keys[name] = (await dbm.get_setting(db, f"aikey:{name}", "")).strip()
        _db_models[name] = (await dbm.get_setting(db, f"aimodel:{name}", "")).strip()
        _db_pro_models[name] = (await dbm.get_setting(db, f"aimodel_pro:{name}", "")).strip()
        _db_flag[name] = (await dbm.get_setting(db, f"provider:{name}", "")).strip()
    log.info("AI kesh yangilandi: faol=%s", configured_names())


def _pro_model(name: str) -> str:
    """Professional daraja uchun provayderning kuchli modeli (bazada/.env/standart)."""
    return (_db_pro_models.get(name) or _env(f"{name.upper()}_PRO_MODEL")
            or _PRO_DEFAULTS.get(name, "")).strip()


# API kalit faqat ASCII harf/raqam va - _ . belgilaridan iborat (bo'sh joy/emoji bo'lmaydi).
# Bu tugma matni ("🤖 AI provayderlar") yoki tasodifiy matn kalit sifatida ishlatilishini to'xtatadi.
_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]{16,200}$")


def valid_key(k: str | None) -> bool:
    return bool(k) and bool(_KEY_RE.match((k or "").strip()))


def _key_of(name: str) -> str:
    """Yaroqli bazadagi kalit ustun; bo'lmasa .env. Yaroqsiz (bo'sh joy/emoji) kalit e'tiborsiz."""
    db = (_db_keys.get(name) or "").strip()
    if valid_key(db):
        return db
    env = config.provider_key(name).strip()
    return env if valid_key(env) else ""


def _enabled(name: str) -> bool:
    """Provayder ishlatilsinmi: yoqilgan-flag; .env kaliti uchun default yoqilgan."""
    flag = _db_flag.get(name, "")
    if flag == "on":
        return True
    if flag == "off":
        return False
    # flag sozlanmagan: .env da kalit bo'lsa avtomatik yoqilgan (orqaga-moslik)
    return bool(config.provider_key(name)) and not _db_keys.get(name)


COOLDOWN = 60.0          # oddiy xatolik
DEAD_COOLDOWN = 900.0    # yomon kalit / kredit yo'q
_DEAD_STATUSES = {401, 402, 403}

# Provayder -> (base_url, standart model, env-model-kaliti). Barchasi .env dan override qilsa bo'ladi.
_DEFAULTS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-flash-latest", "GEMINI_MODEL"),
    "deepseek": ("https://api.deepseek.com", "deepseek-chat", "DEEPSEEK_MODEL"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_MODEL"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_MODEL"),
    "anthropic": ("https://api.anthropic.com/v1", "claude-3-5-sonnet-latest", "ANTHROPIC_MODEL"),
}
_OPENAI_COMPAT = {"deepseek", "openai", "groq"}


class AIError(RuntimeError):
    """AI generatsiya xatosi. Odatda mijozga ko'rsatiladigan mazmunli xabar
    (masalan: «mavzu juda qisqa») — chunki foydalanuvchi tuzatishi mumkin."""


class _BadJSON(ValueError):
    """Model javobi JSON emas (ichki: keyingi modelga o'tish uchun)."""


class ProviderError(AIError):
    """Provayder/texnik nosozlik (kalit yo'q, 404/429/5xx, hammasi sovutilgan).
    Mijozga XOM ko'rsatilmaydi — faqat adminга xabar beriladi, mijoz chiroyli
    «tez orada hal qilinadi» xabarini ko'radi."""


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str

    @property
    def kind(self) -> str:
        if self.name == "gemini":
            return "gemini"
        if self.name == "anthropic":
            return "anthropic"
        return "openai"  # openai-mos: openai/groq/deepseek


# xotiradagi circuit breaker: provayder nomi -> qachongacha sovutilgan (epoch)
_cooldown: dict[str, float] = {}


def _env(key: str, default: str = "") -> str:
    return config._clean(os.getenv(key)) or default


def _order() -> list[str]:
    raw = _env("AI_PROVIDER_ORDER")
    if raw:
        names = [x.strip().lower() for x in raw.replace(";", ",").split(",") if x.strip()]
        return [n for n in names if n in _DEFAULTS]
    return ["gemini", "deepseek", "openai", "groq", "anthropic"]


def available() -> list[Provider]:
    """Yoqilgan, kaliti bor va hozir sovutilmagan provayderlar (tartib bo'yicha)."""
    now = time.time()
    out: list[Provider] = []
    for name in _order():
        key = _key_of(name)
        if not key or not _enabled(name):
            continue
        if _cooldown.get(name, 0) > now:
            continue
        base, model, model_env = _DEFAULTS[name]
        chosen_model = _db_models.get(name) or _env(model_env, model)
        out.append(Provider(name=name, base_url=base, api_key=key, model=chosen_model))
    return out


def has_any_key() -> bool:
    """Biror provayderda kalit bormi (bazada yoki .env da)."""
    return any(_key_of(n) for n in _DEFAULTS)


def configured_names() -> list[str]:
    """Yoqilgan va kaliti bor provayderlar nomi (ishlatiladiganlar)."""
    return [n for n in _order() if _key_of(n) and _enabled(n)]


# --- admin panel uchun ommaviy yordamchilar ---
def key_present(name: str) -> bool:
    return bool(_key_of(name))


def is_enabled(name: str) -> bool:
    return _enabled(name) and key_present(name)


def db_has_key(name: str) -> bool:
    """Kalit bazadan (admin paneldan) qo'yilganmi — .env dan emas."""
    return bool(_db_keys.get(name))


def model_label(name: str) -> str:
    base, model, model_env = _DEFAULTS.get(name, ("", "", ""))
    return _db_models.get(name) or _env(model_env, model)


def masked(name: str) -> str:
    k = _key_of(name)
    if not k:
        return ""
    return f"{k[:4]}…{k[-4:]}" if len(k) > 10 else "••••"


# --------------------------- lenient JSON (orchestrator._json dan) ---------------------------
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


_SECRET_RE = re.compile(r"((?:key|api_key|token)=)[^&\s'\"]+", re.I)


def _safe(err: object) -> str:
    """Xato matnidan API kalitini olib tashlaydi (URL ?key=... loglar va admin xabariga tushmasin)."""
    return _SECRET_RE.sub(r"\1***", str(err))


def extract_json(text: str):
    """Kod-fence va ortiqcha vergullarni tozalab JSON parse qiladi; bo'lmasa xato."""
    s = (text or "").strip()
    s = _FENCE.sub("", s).strip()
    # birinchi { yoki [ dan oxirgi } yoki ] gacha kesib olish
    start = min((i for i in (s.find("{"), s.find("[")) if i >= 0), default=-1)
    if start > 0:
        s = s[start:]
    # yopuvchi belgi ochuvchiga mos: massiv javobda oxirgi «}» gacha kesilsa «]» yo'qolib,
    # JSON buzilardi (krosvord va test savollari massiv qaytaradi)
    end_ch = "]" if s.startswith("[") else "}"
    idx = s.rfind(end_ch)
    if idx >= 0:
        s = s[: idx + 1]
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        repaired = re.sub(r",(\s*[}\]])", r"\1", s)  # trailing comma
        return json.loads(repaired)


# --------------------------- provayder dispatch ---------------------------
async def _call_gemini(client: httpx.AsyncClient, p: Provider, system: str, user: str,
                       json_mode: bool, temperature: float, max_tokens: int) -> str:
    url = f"{p.base_url}/models/{p.model}:generateContent?key={p.api_key}"
    body: dict = {
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        # Gemini 2.5+ «thinking» modellarida o'ylash tokenlari ham shu limitga kiradi — javob kesilmasin
        # deb zaxira beramiz (faqat ishlatilgan token uchun to'lanadi; javob hajmini prompt belgilaydi).
        "generationConfig": {"temperature": temperature, "maxOutputTokens": min(max_tokens * 2 + 2048, 16384)},
        "safetySettings": [
            {"category": c, "threshold": "BLOCK_ONLY_HIGH"}
            for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                      "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
        ],
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    r = await client.post(url, json=body)
    r.raise_for_status()
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        raise AIError("gemini: javob bo'sh")
    parts = cands[0].get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    if json_mode and cands[0].get("finishReason") == "MAX_TOKENS":
        raise _BadJSON(f"gemini {p.model}: javob token limitida kesildi ({len(text)} belgi)")
    return text


async def _call_openai(client: httpx.AsyncClient, p: Provider, system: str, user: str,
                       json_mode: bool, temperature: float, max_tokens: int) -> str:
    url = f"{p.base_url}/chat/completions"
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": user})
    body: dict = {"model": p.model, "messages": messages,
                  "temperature": temperature, "max_tokens": max_tokens}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    r = await client.post(url, json=body, headers={"Authorization": f"Bearer {p.api_key}"})
    r.raise_for_status()
    data = r.json()
    return data["choices"][0]["message"]["content"] or ""


async def _call_anthropic(client: httpx.AsyncClient, p: Provider, system: str, user: str,
                          json_mode: bool, temperature: float, max_tokens: int) -> str:
    url = f"{p.base_url}/messages"
    sys_text = system or ""
    if json_mode:
        sys_text = (sys_text + "\n\nFaqat haqiqiy JSON qaytaring, boshqa matnsiz.").strip()
    body = {"model": p.model, "max_tokens": max_tokens, "temperature": temperature,
            "messages": [{"role": "user", "content": user}]}
    if sys_text:
        body["system"] = sys_text
    r = await client.post(url, json=body, headers={
        "x-api-key": p.api_key, "anthropic-version": "2023-06-01"})
    r.raise_for_status()
    data = r.json()
    blocks = data.get("content") or []
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


_DISPATCH = {"gemini": _call_gemini, "openai": _call_openai, "anthropic": _call_anthropic}


# --------------------------- ommaviy API ---------------------------
async def complete(system: str, user: str, *, json_mode: bool = False,
                   temperature: float = 0.7, max_tokens: int = 4096, pro: bool = False):
    """Kaskad bo'yicha AI'ga so'rov. json_mode=True → parse qilingan obyekt, aks holda matn.

    pro=True (Professional daraja) — har provayderning KUCHLI modeli (gemini-2.5-pro,
    gpt-4o, ...) avval sinaladi; u mavjud bo'lmasa (400/403/404) jim asosiy modelга
    qaytadi (provayder sovutilmaydi). Shuning uchun flash-only Gemini kaliti bilan ham
    Professional ishlayveradi — kuchli kalit qo'shilsa avtomatik kuchli modelga o'tadi.

    Barcha provayderlar ishlamasa AIError.
    """
    src = SOURCE.get()
    if src:
        from .source import block
        user = user + block(src)
    provs = available()
    if not provs:
        if not has_any_key():
            raise ProviderError("Hech qanday AI kalit sozlanmagan. buyurtma/.env ga GEMINI_API_KEY "
                                "(yoki boshqa provayder kaliti) qo'ying.")
        raise ProviderError("Barcha AI provayderlar vaqtincha sovutilgan, biroz keyin urinib ko'ring.")

    last_err: Exception | None = None
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for p in provs:
            fn = _DISPATCH[p.kind]
            # Model zanjiri (shu provayder ichida): [pro?] -> asosiy -> zaxira(lar).
            # Biri mavjud emas yoki band bo'lsa (400/403/404/429/503) keyingisiga o'tadi;
            # faqat zanjir tugagachгina provayder sovutiladi. Modellar kvotasi alohida.
            attempts: list[str] = []
            if pro:
                pm = _pro_model(p.name)
                if pm:
                    attempts.append(pm)
            attempts.append(p.model)
            for fb in _FALLBACK_MODELS.get(p.name, []):
                if fb not in attempts:
                    attempts.append(fb)
            # takrorlarни olib tashlaymiz (tartibni saqlab)
            attempts = list(dict.fromkeys(attempts))
            for mi, model in enumerate(attempts):
                has_next = mi < len(attempts) - 1
                prov = replace(p, model=model) if model != p.model else p
                try:
                    for parse_try in range(2):
                        text = await fn(client, prov, system, user, json_mode, temperature, max_tokens)
                        if not (text or "").strip():
                            raise AIError(f"{p.name}: bo'sh javob")
                        if not json_mode:
                            log.info("AI ok: %s (%s)", p.name, model)
                            return text
                        try:
                            obj = extract_json(text)
                            log.info("AI ok: %s (%s)", p.name, model)
                            return obj
                        except ValueError as je:
                            # buzuq JSON — modelning bir martalik xatosi, provayder sog': shu modelda yana 1 marta
                            if parse_try == 0:
                                log.info("model %s buzuq JSON qaytardi (%s) — qayta so'raladi", model, je)
                                continue
                            raise _BadJSON(str(je)) from je
                except _BadJSON as e:
                    last_err = e
                    if has_next:
                        log.info("model %s ikki marta buzuq JSON → keyingi model", model)
                        continue
                    log.warning("AI %s: buzuq JSON (provayder sovutilmadi)", p.name)
                    break
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code
                    # Model mavjud emas/yaroqsiz yoki band → zanjirdagi keyingi modelга o'tadi
                    if has_next and code in (400, 403, 404, 429, 503):
                        log.info("model %s ishlamadi (HTTP %s) → keyingi model", model, code)
                        continue
                    cd = DEAD_COOLDOWN if code in _DEAD_STATUSES else COOLDOWN
                    _cooldown[p.name] = time.time() + cd
                    last_err = e
                    log.warning("AI %s HTTP %s — %gs sovutildi", p.name, code, cd)
                    break
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    # Kuchli model sekin/uzildi → shu provayderning keyingi modeli (foydalanuvchi «AI band» ko'rmasin)
                    if has_next:
                        log.info("model %s ishlamadi (%s) → keyingi model", model, type(e).__name__)
                        continue
                    _cooldown[p.name] = time.time() + COOLDOWN
                    last_err = e
                    log.warning("AI %s tarmoq xatosi: %s %s", p.name, type(e).__name__, _safe(e))
                    break
                except Exception as e:  # noqa: BLE001
                    _cooldown[p.name] = time.time() + COOLDOWN
                    last_err = e
                    log.warning("AI %s xato: %s %s", p.name, type(e).__name__, _safe(e))
                    break
    raise ProviderError(f"Barcha provayderlar ishlamadi: {type(last_err).__name__} {_safe(last_err)}")
