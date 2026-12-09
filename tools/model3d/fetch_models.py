"""Dev-only: Poly Haven'dan (barcha modellar CC0) tanlangan 3D modellarni yuklab,
PowerPoint uchun yengil .glb ga siqadi va manifest yozadi.

    cd buyurtma/tools/model3d && npm install && python3 fetch_models.py

Natija: bot/assets/models3d/<id>.glb + bot/assets/models3d/manifest.json
Bot runtime'i bu skriptni ishlatmaydi — tayyor fayllar repoda turadi.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
OUT = HERE.parents[1] / "bot" / "assets" / "models3d"
UA = {"User-Agent": "osonslayd-model3d-tools/1.0"}
MAX_BYTES = 3 * 1024 * 1024          # PowerPoint qotib qolmasin
MAX_TRIS = 60_000

# id -> (o'zbekcha nom, teglar: mavzu kalit so'zlari uz/ru/en o'zaklari, lotin, kichik harf)
MODELS: dict[str, tuple[str, list[str]]] = {
    "bunsen_burner": ("Bunzen gorelkasi", [
        "kimyo", "laborator", "modda", "reaksiya", "eksperiment", "tajriba", "химия", "chemistr",
        "experiment"
    ]),
    "vintage_microscope": ("Mikroskop", [
        "biolog", "hujayra", "mikrob", "bakteri", "fan", "ilmiy", "genetik", "биолог", "microscop",
        "science"
    ]),
    "circuit_board": ("Elektron plata", [
        "dastur", "kompyuter", "texnolog", "sun'iy intellekt", "suniy intellekt", "intellekt", "ai", "it",
        "elektron", "robot", "информат", "computer", "tech"
    ]),
    "classic_laptop": ("Noutbuk", [
        "internet", "raqamli", "onlayn", "kiber", "axborot", "web", "sayt", "ilova", "digital", "цифров"
    ]),
    "book_encyclopedia_set_01": ("Ensiklopediya", [
        "tarix", "adabiyot", "kitob", "til", "she'r", "yozuvchi", "история", "литератур", "history",
        "literatur"
    ]),
    "marble_bust_01": ("Marmar byust", [
        "huquq", "falsafa", "qonun", "davlat", "antik", "yunon", "rim", "право", "философ", "law",
        "philosoph"
    ]),
    "chess_set": ("Shaxmat", [
        "strategiya", "menejment", "boshqaruv", "mantiq", "o'yin", "raqobat", "стратег", "strategy",
        "management"
    ]),
    "magnifying_glass_01": ("Lupa", [
        "tadqiqot", "tahlil", "ilmiy ish", "metodolog", "kriminal", "izlanish", "исследов", "research",
        "analysis"
    ]),
    "vintage_binocular": ("Qadimiy durbin", [
        "kosmos", "astronom", "koinot", "kelajak", "startap", "innovatsi", "kuzatuv", "istiqbol", "космос",
        "space", "future", "vision"
    ]),
    "CashRegister_01": ("Kassa apparati", [
        "iqtisod", "savdo", "moliya", "bank", "pul", "soliq", "biznes", "бизнес", "эконом", "econom",
        "finance"
    ]),
    "Megaphone_01": ("Megafon", ["marketing", "reklama", "pr", "brend", "kommunikats", "ommaviy", "маркет", "advert"]),
    "standing_chalkboard_01": ("Doska", [
        "dars", "pedagog", "maktab", "o'qituvchi", "ta'lim", "matemat", "algebra", "geometri", "педагог",
        "teach", "math"
    ]),
    "retro_multimeter": ("Multimetr", [
        "fizika", "elektr", "energ", "o'lchash", "tok", "kuchlanish", "elektronika", "физик", "physic",
        "electric"
    ]),
    "antique_ceramic_vase_01": ("Qadimiy ko'za", [
        "madaniy meros", "arxeolog", "san'at", "hunarmand", "madaniyat", "meros", "археолог", "heritage",
        "culture"
    ]),
    "potted_plant_02": ("O'simlik", [
        "tabiat", "ekolog", "o'simlik", "botanik", "qishloq", "atrof-muhit", "yashil", "эколог", "ecolog",
        "nature"
    ]),
    "seadogs_compass": ("Kompas", [
        "geograf", "sayohat", "turizm", "navigats", "dengiz", "xarita", "география", "geograph", "travel"
    ]),
    "drill_press_01": ("Parmalash dastgohi", [
        "muhandis", "sanoat", "ishlab chiqarish", "zavod", "mexanik", "texnik", "инженер", "engineer",
        "industr"
    ]),
    "vintage_video_camera": ("Videokamera", [
        "media", "kino", "jurnalist", "televidenie", "film", "video", "ommaviy axborot", "журналист",
        "media", "film"
    ]),
    "vintage_grandfather_clock_01": ("Qadimiy soat", ["vaqt", "davr", "asr", "xronolog", "tarixiy", "время", "time"]),
    "binder_notebook": ("Daftar", [
        "konspekt", "ofis", "yozuv", "eslatma", "kundalik", "reja", "ish yuritish", "конспект", "notes",
        "office"
    ]),
    "pocket_watch": ("Cho'ntak soati", [
        "vaqt", "muddat", "rejalashtirish", "samaradorlik", "tezlik", "время", "time", "productiv"
    ]),
    "treasure_chest": ("Xazina sandig'i", [
        "meros", "xazina", "boylik", "qadimiy", "afsona", "sarguzasht", "сокровищ", "treasure", "legacy"
    ]),
    "medical_box": ("Tibbiy quti", [
        "tibbiyot", "salomatlik", "kasallik", "shifokor", "dori", "gigiyen", "birinchi yordam", "медицин",
        "medic", "health"
    ]),
    "Ukulele_01": ("Ukulele", ["musiqa", "qo'shiq", "cholg'u", "san'at", "kuy", "музык", "music"]),
}


def _get(url: str) -> bytes:
    import httpx                       # o'z CA to'plami (certifi) — tizim urllib sertifikat muammosisiz
    r = httpx.get(url, headers=UA, timeout=90, follow_redirects=True)
    r.raise_for_status()
    return r.content


def _fetch(mid: str) -> Path:
    files = json.loads(_get(f"https://api.polyhaven.com/files/{mid}"))
    g = files["gltf"]["1k"]["gltf"]
    d = RAW / mid
    d.mkdir(parents=True, exist_ok=True)
    main = d / Path(g["url"]).name
    if not main.exists():
        main.write_bytes(_get(g["url"]))
    for rel, meta in (g.get("include") or {}).items():
        p = d / rel
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(_get(meta["url"]))
    return main


def _tris(info_polycount: int | None) -> int:
    return int(info_polycount or 0)


def _pack(src: Path, dst: Path, polycount: int) -> None:
    gt = str(HERE / "node_modules" / ".bin" / "gltf-transform")
    tmp = dst.with_suffix(".tmp.glb")
    subprocess.run([gt, "copy", str(src), str(tmp)], check=True, capture_output=True)
    if polycount > MAX_TRIS:
        ratio = max(0.1, MAX_TRIS / polycount)
        subprocess.run([gt, "simplify", str(tmp), str(tmp), "--ratio", f"{ratio:.3f}", "--error", "0.001"],
                       check=True, capture_output=True)
    # PowerPoint: kompressiya kengaytmalarisiz (draco/meshopt/webp yo'q), JPEG/PNG tekstura
    subprocess.run([gt, "prune", str(tmp), str(tmp)], check=True, capture_output=True)
    if tmp.stat().st_size > MAX_BYTES:
        subprocess.run([gt, "resize", str(tmp), str(tmp), "--width", "512", "--height", "512"],
                       check=True, capture_output=True)
    tmp.replace(dst)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for mid, (name, tags) in MODELS.items():
        try:
            info = json.loads(_get(f"https://api.polyhaven.com/info/{mid}"))
            src = _fetch(mid)
            dst = OUT / f"{mid}.glb"
            _pack(src, dst, _tris(info.get("polycount")))
            size = dst.stat().st_size
            ok = size <= MAX_BYTES
            print(f"{'OK ' if ok else 'BIG'} {mid:32s} {size / 1048576:5.2f} MB  tris~{info.get('polycount')}")
            if not ok:
                dst.unlink()
                continue
            manifest.append({"id": mid, "name": name, "tags": tags, "file": f"{mid}.glb",
                             "license": "CC0-1.0", "source": f"https://polyhaven.com/a/{mid}",
                             "authors": list((info.get("authors") or {}).keys()), "bytes": size})
        except Exception as exc:  # noqa: BLE001
            print(f"ERR {mid}: {exc}", file=sys.stderr)
    (OUT / "manifest.json").write_text(json.dumps({"license_note": "All models: Poly Haven, CC0 1.0 (public domain).",
                                                   "models": manifest}, ensure_ascii=False, indent=1))
    print(f"{len(manifest)} model -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
