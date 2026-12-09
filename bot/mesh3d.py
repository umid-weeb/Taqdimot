"""Haqiqiy 3D geometriya — faqat `slides:3d` tarifi uchun.

Uch narsa beradi, hammasi BITTA geometriyadan (preview = fayl):

1. ``anim_path(key)`` — dizayn karuseli uchun aylanuvchi 3D sahna MP4'i (Telegram
   sendAnimation). Uchburchakli mesh numpy bilan proyeksiya qilinadi, yuzalar
   Lambert + Blinn-Phong + rim yorug'lik bilan bo'yaladi, painter algoritmi bilan
   chiziladi, 2× supersampling. Pol to'ri harakatlanadi, obyekt 360° aylanadi —
   bu tekis rasm emas, haqiqiy 3D proyeksiya.
2. ``glb_bytes(key)`` — o'sha modelning glTF 2.0 binary (.glb) fayli; pptx_v2 uni
   PowerPoint'ning o'z 3D model elementi (``am3d:model3d``) sifatida joylaydi.
3. ``poster_png(key)`` — modelning shaffof fonli renderi: am3d raster keshi va
   3D'ni bilmaydigan dasturlar (Keynote, Google Slides, eski Office) uchun zaxira.

Tashqi xizmat yo'q (Meshy va h.k. emas) — geometriya kodda quriladi, shuning uchun
natija deterministik, bepul va bir marta render qilinib diskda keshlanadi.
"""
from __future__ import annotations

import io
import json
import logging
import math
import os
import shutil
import struct
import subprocess
import threading
from dataclasses import dataclass

import numpy as np

from . import bundles, config
from .designs import DEFAULT_KEY, Pal, _display_font, _lum, _mix, _mono, _sans

log = logging.getLogger("buyurtma.mesh3d")

ANIM_VERSION = 1
ANIM_DIR = config.DATA_DIR / "anim3d"
ANIM_DIR.mkdir(exist_ok=True)

# karusel animatsiyasi: 960×540 chiqish, 2× ichki render, 4 s sikl (24 fps)
OUT_W, OUT_H = 960, 540
SS = 2
FW, FH = OUT_W * SS, OUT_H * SS
FPS = 24
FRAMES = 96

RGB = tuple[int, int, int]


# ============================================================ primitivlar
@dataclass
class Part:
    """Bitta rangli mesh bo'lagi. V: (n,3) float, F: (m,3) int (tashqariga CCW)."""
    V: np.ndarray
    F: np.ndarray
    color: RGB
    shine: float = 0.5      # spekulyar kuch (0..1)
    metal: float = 0.1      # .glb metallicFactor


def _orient(V: np.ndarray, F: np.ndarray, outward: np.ndarray) -> np.ndarray:
    """Har yuza normali `outward` (yuza markazidagi tashqi yo'nalish) bilan bir
    tomonga qarashini kafolatlaydi — backface-culling va yorug'lik uchun shart."""
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    n = np.cross(b - a, c - a)
    flip = (n * outward).sum(1) < 0
    F = F.copy()
    F[flip] = F[flip][:, [0, 2, 1]]
    return F


def _convex(V: np.ndarray, F: np.ndarray) -> np.ndarray:
    """Qavariq jism: tashqi yo'nalish = markazdan yuzaga."""
    cen = V.mean(0)
    fc = V[F].mean(1)
    return _orient(V, F, fc - cen)


def icosphere(r: float = 1.0, sub: int = 2) -> tuple[np.ndarray, np.ndarray]:
    t = (1 + 5 ** 0.5) / 2
    verts = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t),
             (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4),
             (11, 10, 2), (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8),
             (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    vs = [np.array(v, float) / np.linalg.norm(v) for v in verts]
    for _ in range(sub):
        cache: dict[tuple[int, int], int] = {}

        def mid(i: int, j: int) -> int:
            k = (min(i, j), max(i, j))
            if k not in cache:
                m = vs[i] + vs[j]
                vs.append(m / np.linalg.norm(m))
                cache[k] = len(vs) - 1
            return cache[k]
        nf = []
        for a, b, c in faces:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        faces = nf
    V = np.array(vs) * r
    F = np.array(faces, int)
    return V, _convex(V, F)


def torus(R: float, r: float, nu: int = 48, nv: int = 12) -> tuple[np.ndarray, np.ndarray]:
    u = np.linspace(0, 2 * np.pi, nu, endpoint=False)
    v = np.linspace(0, 2 * np.pi, nv, endpoint=False)
    uu, vv = np.meshgrid(u, v, indexing="ij")
    x = (R + r * np.cos(vv)) * np.cos(uu)
    z = (R + r * np.cos(vv)) * np.sin(uu)
    y = r * np.sin(vv)
    V = np.stack([x, y, z], -1).reshape(-1, 3)
    F = []
    for i in range(nu):
        for j in range(nv):
            a = i * nv + j
            b = ((i + 1) % nu) * nv + j
            c = ((i + 1) % nu) * nv + (j + 1) % nv
            d = i * nv + (j + 1) % nv
            F += [(a, b, c), (a, c, d)]
    F = np.array(F, int)
    fc = V[F].mean(1)
    ring = np.stack([np.cos(np.arctan2(fc[:, 2], fc[:, 0])) * R, np.zeros(len(F)),
                     np.sin(np.arctan2(fc[:, 2], fc[:, 0])) * R], -1)
    return V, _orient(V, F, fc - ring)


def cylinder(r: float, h: float, n: int = 32, r2: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Y o'qi bo'ylab, y∈[0,h]. r2 — yuqori radius (konus/kesik konus uchun)."""
    r2 = r if r2 is None else r2
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    bot = np.stack([np.cos(a) * r, np.zeros(n), np.sin(a) * r], -1)
    top = np.stack([np.cos(a) * r2, np.full(n, h), np.sin(a) * r2], -1)
    V = np.vstack([bot, top, [[0, 0, 0]], [[0, h, 0]]])
    cb, ct = 2 * n, 2 * n + 1
    F = []
    for i in range(n):
        j = (i + 1) % n
        F += [(i, j, n + j), (i, n + j, n + i), (cb, j, i), (ct, n + i, n + j)]
    F = np.array(F, int)
    # konus uchi (r2=0) degenerat yuzalarni tashlab yuboramiz
    a_, b_, c_ = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    F = F[np.linalg.norm(np.cross(b_ - a_, c_ - a_), axis=1) > 1e-9]
    return V, _convex(V, F)


def box(sx: float, sy: float, sz: float) -> tuple[np.ndarray, np.ndarray]:
    x, y, z = sx / 2, sy / 2, sz / 2
    V = np.array([[-x, -y, -z], [x, -y, -z], [x, y, -z], [-x, y, -z],
                  [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]], float)
    F = np.array([(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                  (3, 6, 2), (3, 7, 6), (1, 2, 6), (1, 6, 5), (0, 4, 7), (0, 7, 3)], int)
    return V, _convex(V, F)


def _rx(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def _ry(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _rz(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def _part(geo, color, *, R=None, t=(0, 0, 0), shine=0.5, metal=0.1) -> Part:
    V, F = geo
    if R is not None:
        V = V @ np.asarray(R).T
    return Part(V + np.asarray(t, float), F, tuple(int(c) for c in color), shine, metal)


# ============================================================ qahramon obyektlar
# Har dizayn mavzusiga mos bitta "hero" model. t ∈ [0,1) — ichki animatsiya fazasi
# (elektronlar orbitada, ustunlar o'sadi...). Butun sikllar => uzluksiz loop.
_METAL = (214, 218, 226)
_DARK = (58, 62, 72)


def _hero_atom(acc, acc2, t):
    parts = [_part(icosphere(0.42, 3), acc, shine=0.9)]
    for k, (ax, az) in enumerate([(0.0, 0.0), (1.05, 0.5), (-1.05, -0.5)]):
        R = _rz(az) @ _rx(ax)
        parts.append(_part(torus(1.05, 0.028, 72, 8), _METAL, R=R, shine=0.7, metal=0.6))
        a = 2 * np.pi * (t + k / 3)
        pos = R @ np.array([1.05 * math.cos(a), 0, 1.05 * math.sin(a)])
        parts.append(_part(icosphere(0.1, 2), acc2, t=pos, shine=1.0))
    return parts


def _hero_dna(acc, acc2, t):
    parts = []
    n = 11
    for i in range(n):
        y = -1.15 + i * 0.23
        a = i * 0.62 + 2 * np.pi * t
        p1 = np.array([0.55 * math.cos(a), y, 0.55 * math.sin(a)])
        p2 = -p1 * np.array([1, 0, 1]) + np.array([0, y, 0])
        parts.append(_part(icosphere(0.12, 2), acc, t=p1, shine=0.9))
        parts.append(_part(icosphere(0.12, 2), acc2, t=p2, shine=0.9))
        d = p2 - p1
        L = float(np.linalg.norm(d))
        yaw = math.atan2(d[0], d[2])
        R = _ry(yaw) @ _rx(math.pi / 2)          # Y o'qi -> d yo'nalishi
        parts.append(_part(cylinder(0.035, L, 10), _METAL, R=R, t=p1, shine=0.4, metal=0.5))
    return parts


def _hero_bars(acc, acc2, t):
    parts = [_part(box(2.3, 0.14, 1.2), _DARK, t=(0, -0.9, 0), shine=0.3)]
    hs = [0.55, 0.85, 1.2, 1.65]
    for i, h in enumerate(hs):
        h *= 1 + 0.06 * math.sin(2 * np.pi * (t + i * 0.25))
        col = _mix(acc, acc2, i / 3)
        parts.append(_part(box(0.38, h, 0.38), col, t=(-0.8 + i * 0.53, -0.83 + h / 2, 0), shine=0.7))
    # o'sish strelkasi: (-1.05,-0.3) -> (0.8,0.95), ustunlar oldida
    p0, p1 = np.array([-1.05, -0.3, 0.42]), np.array([0.8, 0.95, 0.42])
    d = p1 - p0
    L = float(np.linalg.norm(d))
    R = _rz(-math.atan2(d[0], d[1]))                     # Y o'qi -> d
    parts.append(_part(cylinder(0.04, L - 0.24, 12), _METAL, R=R, t=p0, metal=0.6, shine=0.8))
    parts.append(_part(cylinder(0.12, 0.28, 16, r2=0.0), acc2, R=R, t=p0 + d / L * (L - 0.26), shine=0.9))
    return parts


def _hero_column(acc, acc2, t):
    return [
        _part(box(1.3, 0.16, 1.3), _METAL, t=(0, -1.12, 0), shine=0.4),
        _part(box(1.1, 0.14, 1.1), _METAL, t=(0, -0.97, 0), shine=0.4),
        _part(cylinder(0.36, 1.75, 18, r2=0.31), _mix(_METAL, acc, 0.12), t=(0, -0.9, 0), shine=0.5),
        _part(cylinder(0.42, 0.12, 24, r2=0.5), _METAL, t=(0, 0.85, 0)),
        _part(box(1.15, 0.16, 1.15), acc, t=(0, 1.04, 0), shine=0.6),
        _part(icosphere(0.16, 2), acc2, t=(0, 1.32 + 0.06 * math.sin(2 * np.pi * t), 0), shine=1.0),
    ]


def _hero_books(acc, acc2, t):
    parts = []
    cols = [acc, acc2, _mix(acc, (255, 255, 255), 0.35)]
    for i, (w, rot) in enumerate([(1.7, 0.0), (1.55, 0.18), (1.4, -0.12)]):
        y = -0.95 + i * 0.36
        R = _ry(rot)
        parts.append(_part(box(w, 0.32, 1.1), cols[i], R=R, t=(0, y, 0), shine=0.4))
        parts.append(_part(box(w - 0.06, 0.24, 1.12), (240, 236, 226), R=R, t=(0.04, y, 0), shine=0.1))
    # bitiruvchi qalpoq
    y = -0.95 + 3 * 0.36 + 0.02
    parts.append(_part(cylinder(0.36, 0.26, 24), _DARK, t=(0, y - 0.1, 0)))
    parts.append(_part(box(1.1, 0.06, 1.1), _DARK, R=_ry(math.pi / 4), t=(0, y + 0.19, 0), shine=0.3))
    parts.append(_part(icosphere(0.07, 1), acc2, t=(0, y + 0.25, 0), shine=1.0))
    return parts


def _hero_chip(acc, acc2, t):
    parts = [_part(box(1.9, 0.16, 1.9), _DARK, shine=0.3),
             _part(box(1.05, 0.22, 1.05), acc, t=(0, 0.17, 0), shine=0.8),
             _part(box(0.6, 0.06, 0.6), _mix(acc, (255, 255, 255), 0.45), t=(0, 0.31, 0), shine=1.0)]
    for side in range(4):
        R = _ry(side * math.pi / 2)
        for k in range(6):
            x = -0.62 + k * 0.248
            parts.append(_part(box(0.1, 0.06, 0.32), _METAL, R=R, t=R @ np.array([x, -0.02, 1.08]),
                               shine=0.8, metal=0.8))
    a = 2 * np.pi * t
    parts.append(_part(torus(1.45, 0.022, 72, 8), acc2, R=_rx(0.25 * math.sin(a)), t=(0, 0.1, 0), shine=0.8))
    return parts


def _hero_planet(acc, acc2, t):
    V, F = icosphere(0.82, 2)
    rng = np.random.default_rng(7)
    V = V * (1 + rng.uniform(-0.035, 0.035, (len(V), 1)))     # past-poly "relyef"
    return [_part((V, _convex(V, F)), acc, shine=0.35),
            _part(torus(1.32, 0.09, 72, 6), acc2, R=_rx(0.42) @ _rz(0.18), shine=0.7),
            _part(icosphere(0.12, 2), _METAL,
                  t=(1.55 * math.cos(2 * np.pi * t), 0.5, 1.55 * math.sin(2 * np.pi * t)), shine=0.9)]


def _hero_gem(acc, acc2, t):
    V, F = icosphere(1.0, 0)
    V = V * np.array([0.9, 1.25, 0.9])
    return [_part((V, _convex(V, F)), acc, R=_rx(0.2), t=(0, 0.1 + 0.06 * math.sin(2 * np.pi * t), 0), shine=1.0),
            _part(cylinder(0.75, 0.12, 6), _METAL, t=(0, -1.25, 0), metal=0.6),
            _part(torus(1.15, 0.02, 72, 8), acc2, R=_rx(math.pi / 2 - 0.3), shine=0.8)]


def _hero_gear(acc, acc2, t):
    a0 = 2 * np.pi * t / 6                               # 12 tish => 1/12 siklda uzluksiz
    tilt = _rx(1.05)                                     # disk kameraga qiyshaygan
    R0 = tilt @ _ry(a0)
    parts = [_part(cylinder(0.85, 0.3, 36), acc, R=R0, shine=0.6),
             _part(cylinder(0.3, 0.42, 24), _METAL, R=R0, t=tilt @ np.array([0, -0.06, 0]), metal=0.7)]
    for k in range(12):
        a = 2 * np.pi * k / 12
        R = tilt @ _ry(a0 + a)
        parts.append(_part(box(0.26, 0.3, 0.26), acc, R=R, t=R @ np.array([0, 0.15, 0.95]), shine=0.6))
    return parts


def _hero_pencil(acc, acc2, t):
    R = _rz(-0.55)
    body = [
        _part(cylinder(0.2, 1.5, 6), acc, R=R, t=R @ np.array([0, -0.9, 0]), shine=0.5),
        _part(cylinder(0.2, 0.42, 6, r2=0.06), (232, 200, 150), R=R, t=R @ np.array([0, 0.6, 0]), shine=0.2),
        _part(cylinder(0.06, 0.14, 12, r2=0.0), _DARK, R=R, t=R @ np.array([0, 1.02, 0]), shine=0.6),
        _part(cylinder(0.205, 0.2, 18), _METAL, R=R, t=R @ np.array([0, -1.1, 0]), metal=0.8, shine=0.9),
        _part(cylinder(0.2, 0.22, 18), _mix(acc2, (255, 170, 170), 0.6), R=R, t=R @ np.array([0, -1.32, 0])),
    ]
    return body


_HEROES = {"atom": _hero_atom, "dna": _hero_dna, "bars": _hero_bars, "column": _hero_column,
           "books": _hero_books, "chip": _hero_chip, "planet": _hero_planet, "gem": _hero_gem,
           "gear": _hero_gear, "pencil": _hero_pencil}

_BY_KEY = {"atlas": "dna", "tibbiyot": "dna", "formula": "atom", "kod": "chip", "grafit": "chip",
           "tungi": "planet", "yashil": "planet", "bozor": "bars", "startap": "bars", "kontrast": "bars",
           "muhandis": "gear", "huquq": "column", "daftar": "column", "jurnal": "column", "qum": "column",
           "sahna": "gem", "mono": "gem", "ustoz": "books", "minimal": "books", "kafedra": "books"}
_BY_CAT = {"fan": "atom", "biznes": "bars", "gumanitar": "column", "talim": "books",
           "akademik": "books", "qolda": "pencil"}


def _bid(key: str) -> str:
    return key if bundles.is_known(key) else DEFAULT_KEY


def hero_of(key: str) -> str:
    bid = _bid(key)
    if bid in _BY_KEY:
        return _BY_KEY[bid]
    cat = ""
    try:
        cat = str((bundles.get(bid) or {}).get("category") or "")
    except Exception:  # noqa: BLE001
        pass
    return _BY_CAT.get(cat, "atom")


def _colors(pal: Pal) -> tuple[RGB, RGB]:
    acc = pal.accent if _lum(pal.accent) >= 0.42 else _mix(pal.accent, (255, 255, 255), 0.35)
    acc2 = pal.accent2 if _lum(pal.accent2) >= 0.40 else _mix(pal.accent2, (255, 255, 255), 0.4)
    if sum(abs(a - b) for a, b in zip(acc, acc2)) < 60:      # deyarli bir xil => kontrast ikkinchi rang
        acc2 = _mix(acc, (255, 255, 255), 0.55)
    return acc, acc2


def build_parts(key: str, t: float = 0.0) -> list[Part]:
    pal = Pal(_bid(key))
    acc, acc2 = _colors(pal)
    return _HEROES[hero_of(key)](acc, acc2, t)


# ============================================================ rasterizator
_L_KEY = np.array([-0.45, 0.75, 0.5]) / np.linalg.norm([-0.45, 0.75, 0.5])
_L_FILL = np.array([0.8, 0.15, 0.35]) / np.linalg.norm([0.8, 0.15, 0.35])


def _merge(parts: list[Part]):
    Vs, Fs, cols, shines = [], [], [], []
    off = 0
    for p in parts:
        Vs.append(p.V)
        Fs.append(p.F + off)
        off += len(p.V)
        cols.append(np.tile(np.array(p.color, float), (len(p.F), 1)))
        shines.append(np.full(len(p.F), p.shine))
    return np.vstack(Vs), np.vstack(Fs), np.vstack(cols), np.concatenate(shines)


def draw_mesh(dr, parts: list[Part], *, cx: float, cy: float, scale: float, yaw: float,
              pitch: float = 0.32, dist: float = 6.0, rim: RGB = (255, 255, 255),
              fill_tint: RGB = (120, 150, 255)) -> None:
    """Mesh'ni ImageDraw'ga perspektiv proyeksiya qilib chizadi (painter + culling)."""
    V, F, col, shine = _merge(parts)
    R = _rx(pitch) @ _ry(yaw)
    Vr = V @ R.T
    a, b, c = Vr[F[:, 0]], Vr[F[:, 1]], Vr[F[:, 2]]
    n = np.cross(b - a, c - a)
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    fc = (a + b + c) / 3
    view = np.array([0, 0, dist]) - fc
    view /= np.linalg.norm(view, axis=1, keepdims=True)
    vis = (n * view).sum(1) > 0
    if not vis.any():
        return
    n, fc, view, col, shine, F = n[vis], fc[vis], view[vis], col[vis], shine[vis], F[vis]
    diff = np.clip(n @ _L_KEY, 0, 1)
    fill = np.clip(n @ _L_FILL, 0, 1)
    h = view + _L_KEY
    h /= np.linalg.norm(h, axis=1, keepdims=True)
    spec = np.clip((n * h).sum(1), 0, 1) ** 36 * shine
    rimk = (1 - np.clip((n * view).sum(1), 0, 1)) ** 2.6
    shade = (col * (0.24 + 0.76 * diff)[:, None]
             + np.array(fill_tint) * (0.22 * fill)[:, None]
             + 255 * (0.85 * spec)[:, None]
             + np.array(rim) * (0.38 * rimk)[:, None])
    shade = np.clip(shade, 0, 255).astype(int)
    # proyeksiya
    z = dist - Vr[:, 2]
    f = scale * dist
    sx = cx + f * Vr[:, 0] / z
    sy = cy - f * Vr[:, 1] / z
    order = np.argsort(fc[:, 2])                 # uzoqdan yaqinga
    pts = np.stack([sx[F], sy[F]], -1)[order]
    cols = shade[order]
    for poly, cc in zip(pts.tolist(), cols.tolist()):
        cl = (cc[0], cc[1], cc[2])
        dr.polygon([tuple(p) for p in poly], fill=cl, outline=cl)


# ============================================================ sahna (karusel kadri)
def _gradient(w: int, h: int, top: RGB, mid: RGB, bot: RGB):
    from PIL import Image
    t = np.linspace(0, 1, h)[:, None]
    up = np.clip(t * 1.6, 0, 1)
    lo = np.clip((t - 0.5) * 2, 0, 1)
    c_up = np.array(top) * (1 - up) + np.array(mid) * up
    c_lo = np.array(mid) * (1 - lo) + np.array(bot) * lo
    col = np.where(t < 0.5, c_up, c_lo)
    arr = np.repeat(col[:, None, :], w, axis=1).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


class _Stage:
    """Bir dizayn uchun statik qatlamlar + har kadrni chizish."""

    def __init__(self, key: str):
        from PIL import Image, ImageDraw, ImageFilter
        self.key = _bid(key)
        self.pal = Pal(self.key)
        self.acc, self.acc2 = _colors(self.pal)
        base = self.pal.dark_field()
        self.base = base
        bg = _gradient(FW, FH, _mix(base, self.acc, 0.16), _mix(base, (0, 0, 0), 0.1), _mix(base, (0, 0, 0), 0.45))
        glow = Image.new("RGBA", (FW, FH), (0, 0, 0, 0))
        gx, gy, r = int(FW * 0.69), int(FH * 0.42), int(FH * 0.5)
        ImageDraw.Draw(glow).ellipse([gx - r, gy - r, gx + r, gy + r], fill=self.acc + (64,))
        bg = bg.convert("RGBA")
        bg.alpha_composite(glow.filter(ImageFilter.GaussianBlur(FH * 0.12)))
        self.bg = bg.convert("RGB")
        self.horizon = int(FH * 0.66)
        self.vx = FW * 0.69
        self.obj_cx, self.obj_cy, self.obj_scale = FW * 0.69, FH * 0.43, FH * 0.205
        # soya sprite
        sw, sh = int(FH * 0.62), int(FH * 0.12)
        sm = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(sm).ellipse([sw * 0.1, sh * 0.15, sw * 0.9, sh * 0.85], fill=170)
        self.shadow = sm.filter(ImageFilter.GaussianBlur(sh * 0.22))
        self.overlay = self._overlay()
        self.grid_col = _mix(self.acc, base, 0.35)

    def _overlay(self):
        """Matn qatlami (statik, RGBA): dizayn nomi, yo'nalish, 3D belgilar + vignette."""
        from PIL import Image, ImageDraw, ImageFilter
        m = bundles.get(self.key) or {}
        ov = Image.new("RGBA", (FW, FH), (0, 0, 0, 0))
        dr = ImageDraw.Draw(ov)
        ink, sub = (238, 240, 245), (176, 182, 196)
        x = int(FW * 0.065)
        dr.text((x, int(FH * 0.2)), "3D  ·  HAQIQIY MODEL", font=_mono(int(FH * 0.03)), fill=self.acc + (255,))
        name = str(m.get("name") or "3D dizayn")
        size = int(FH * 0.1)
        f = _display_font(self.pal, size)
        while dr.textlength(name, font=f) > FW * 0.44 and size > FH * 0.05:
            size -= 4
            f = _display_font(self.pal, size)
        dr.text((x, int(FH * 0.27)), name, font=f, fill=ink + (255,))
        blurb = str(m.get("blurb") or "")[:48]
        dr.text((x, int(FH * 0.27) + size * 1.25), blurb, font=_sans(int(FH * 0.038)), fill=sub + (255,))
        # xususiyat chiplari — faqat faylda haqiqatan bor narsalar
        y = int(FH * 0.56)
        cf = _sans(int(FH * 0.034), True)
        for label in ("Aylanuvchi 3D model", "Morph o'tishlar", "Har slayd 3D sahna"):
            tw = dr.textlength(label, font=cf)
            pad = FH * 0.02
            dr.rounded_rectangle([x, y, x + tw + 2 * pad, y + FH * 0.07], radius=int(FH * 0.012),
                                 fill=(255, 255, 255, 18), outline=(255, 255, 255, 46), width=2)
            dr.text((x + pad, y + FH * 0.015), label, font=cf, fill=ink + (235,))
            y += int(FH * 0.088)
        dr.text((x, int(FH * 0.9)), "OSONSLAYD 3D", font=_mono(int(FH * 0.022)), fill=sub + (200,))
        # vignette
        vig = Image.new("L", (FW, FH), 0)
        ImageDraw.Draw(vig).rectangle([0, 0, FW, FH], outline=255, width=int(FH * 0.14))
        vig = vig.filter(ImageFilter.GaussianBlur(FH * 0.08)).point(lambda v: int(v * 0.55))
        dark = Image.new("RGBA", (FW, FH), (0, 0, 0, 255))
        dark.putalpha(vig)
        dark.alpha_composite(ov)
        return dark

    def _grid(self, dr, t: float) -> None:
        hy, vx = self.horizon, self.vx
        col = self.grid_col
        # chuqurlikka yuguruvchi ko'ndalang chiziqlar (t bilan siljiydi => harakat)
        for i in range(14):
            zz = (i + 1 - t) * 0.55 + 0.25
            y = hy + (FH * 0.36) / zz
            if y > FH:
                continue
            a = int(190 * min(1.0, (y - hy) / (FH * 0.3)))
            dr.line([(0, y), (FW, y)], fill=col + (a,), width=2)
        for k in range(-16, 17):
            x_far = vx + k * FW * 0.035
            x_near = vx + k * FW * 0.33
            dr.line([(x_far, hy), (x_near, FH)], fill=col + (95,), width=2)

    def frame(self, t: float):
        from PIL import ImageDraw
        img = self.bg.copy()
        dr = ImageDraw.Draw(img, "RGBA")
        self._grid(dr, t)
        bob = 0.05 * math.sin(2 * np.pi * t)
        # soya: obyekt ko'tarilganda kichrayadi va xiralashadi
        s = 1 - bob * 1.6
        from PIL import Image
        sh = self.shadow.resize((int(self.shadow.width * s), int(self.shadow.height * s)))
        sh = sh.point(lambda v: int(v * (1 - bob * 2.5)))
        black = Image.new("RGB", sh.size, (0, 0, 0))
        img.paste(black, (int(self.obj_cx - sh.width / 2), int(FH * 0.7 - sh.height / 2)), sh)
        parts = build_parts(self.key, t)
        draw_mesh(dr, parts, cx=self.obj_cx, cy=self.obj_cy - bob * self.obj_scale, scale=self.obj_scale,
                  yaw=2 * np.pi * t + 0.5, rim=_mix(self.acc2, (255, 255, 255), 0.5),
                  fill_tint=_mix(self.acc2, (255, 255, 255), 0.3))
        img.paste(self.overlay, (0, 0), self.overlay)
        return img.reduce(SS)


# ============================================================ animatsiya kesh
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def anim_cache_key(key: str) -> str:
    return f"{_bid(key)}@{ANIM_VERSION}"


def _anim_file(key: str, ext: str):
    return ANIM_DIR / f"{_bid(key)}@{ANIM_VERSION}.{ext}"


def _encode_mp4(frames, out) -> bool:
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    tmp = out.with_suffix(".tmp.mp4")
    cmd = [ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
           "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        for fr in frames:
            proc.stdin.write(fr.tobytes())
        proc.stdin.close()
        err = proc.stderr.read()
        if proc.wait(timeout=120) != 0:
            log.warning("ffmpeg xato: %s", err[-400:])
            tmp.unlink(missing_ok=True)
            return False
        os.replace(tmp, out)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("ffmpeg ishlamadi: %s", exc)
        tmp.unlink(missing_ok=True)
        return False


def _encode_gif(frames, out) -> None:
    """ffmpeg yo'q muhit uchun zaxira (kattaroq, sifati pastroq)."""
    small = [f.resize((640, 360)) for f in frames[::2]]
    tmp = out.with_suffix(".tmp.gif")
    small[0].save(tmp, save_all=True, append_images=small[1:], duration=int(2000 / FPS), loop=0, optimize=True)
    os.replace(tmp, out)


def anim_path(key: str):
    """Karusel animatsiyasi faylini qaytaradi (yo'q bo'lsa render qiladi). Bloklovchi —
    asyncio'dan `asyncio.to_thread` bilan chaqiring. Xato bo'lsa None."""
    mp4, gif = _anim_file(key, "mp4"), _anim_file(key, "gif")
    for p in (mp4, gif):
        if p.exists():
            return p
    with _lock(_bid(key)):
        for p in (mp4, gif):
            if p.exists():
                return p
        try:
            stage = _Stage(key)
            frames = [stage.frame(i / FRAMES) for i in range(FRAMES)]
            if _encode_mp4(frames, mp4):
                return mp4
            _encode_gif(frames, gif)
            return gif
        except Exception:  # noqa: BLE001
            log.exception("3D animatsiya yaratilmadi: %s", key)
            return None


def _clean_stale() -> None:
    try:
        for f in ANIM_DIR.iterdir():
            if f"@{ANIM_VERSION}." not in f.name or ".tmp." in f.name:
                f.unlink(missing_ok=True)
    except OSError:
        pass


def warm_all_async(keys: list[str]) -> None:
    """Startup'da barcha dizayn animatsiyalarini fon thread'da (bittadan) tayyorlaydi —
    birinchi foydalanuvchi kutmasin. Bot ishini to'xtatmaydi."""
    def _run():
        _clean_stale()
        for k in keys:
            anim_path(k)
        log.info("3D animatsiyalar tayyor: %d ta", len(keys))
    threading.Thread(target=_run, name="anim3d-warm", daemon=True).start()


# ============================================================ poster + .glb
def poster_png(key: str, size: int = 1100, yaw: float = 0.5, pitch: float = 0.32) -> bytes:
    """Model renderi shaffof fonda (kvadrat PNG) — am3d raster va zaxira rasm."""
    from PIL import Image, ImageDraw
    big = size * 2
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    pal = Pal(_bid(key))
    _, acc2 = _colors(pal)
    draw_mesh(dr, build_parts(key, 0.0), cx=big / 2, cy=big / 2, scale=big * 0.25, yaw=yaw, pitch=pitch,
              rim=_mix(acc2, (255, 255, 255), 0.5), fill_tint=_mix(acc2, (255, 255, 255), 0.3))
    img = img.reduce(2)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _lin(c: int) -> float:
    """sRGB 0..255 -> chiziqli (glTF baseColorFactor chiziqli fazoda)."""
    v = c / 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def glb_bytes(key: str) -> tuple[bytes, np.ndarray, np.ndarray]:
    """glTF 2.0 binary. Qaytaradi: (glb, bbox_min, bbox_max).

    Tekis (flat) shading: har yuza o'z uchlari va normaliga ega — PowerPoint
    renderi ham karuseldagi qirrali ko'rinishni beradi. Bir xil rangli bo'laklar
    bitta primitive'ga birlashtiriladi (draw-call kam)."""
    parts = build_parts(key, 0.0)
    groups: dict[tuple, list[Part]] = {}
    for p in parts:
        groups.setdefault((p.color, round(p.metal, 2), round(p.shine, 2)), []).append(p)
    bin_chunks: list[bytes] = []
    views, accessors, materials, prims = [], [], [], []
    offset = 0
    allv = []

    def add_view(data: bytes, target: int) -> int:
        nonlocal offset
        pad = (-len(data)) % 4
        bin_chunks.append(data + b"\x00" * pad)
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(data), "target": target})
        offset += len(data) + pad
        return len(views) - 1

    for (color, metal, shine), ps in groups.items():
        tri = np.vstack([p.V[p.F] for p in ps]).reshape(-1, 3).astype(np.float32)   # (3m,3)
        a, b, c = tri[0::3], tri[1::3], tri[2::3]
        n = np.cross(b - a, c - a)
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
        nrm = np.repeat(n, 3, axis=0).astype(np.float32)
        allv.append(tri)
        pv = add_view(tri.tobytes(), 34962)
        nv = add_view(nrm.tobytes(), 34962)
        accessors.append({"bufferView": pv, "componentType": 5126, "count": len(tri), "type": "VEC3",
                          "min": tri.min(0).tolist(), "max": tri.max(0).tolist()})
        pa = len(accessors) - 1
        accessors.append({"bufferView": nv, "componentType": 5126, "count": len(nrm), "type": "VEC3"})
        na = len(accessors) - 1
        materials.append({"name": f"m{len(materials)}", "pbrMetallicRoughness": {
            "baseColorFactor": [_lin(color[0]), _lin(color[1]), _lin(color[2]), 1.0],
            "metallicFactor": float(metal), "roughnessFactor": float(max(0.18, 0.8 - 0.6 * shine))}})
        prims.append({"attributes": {"POSITION": pa, "NORMAL": na}, "material": len(materials) - 1, "mode": 4})
    gltf = {"asset": {"version": "2.0", "generator": "OsonSlayd mesh3d"},
            "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "name": hero_of(key)}],
            "meshes": [{"name": hero_of(key), "primitives": prims}],
            "materials": materials, "accessors": accessors, "bufferViews": views,
            "buffers": [{"byteLength": offset}]}
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binb = b"".join(bin_chunks)
    total = 12 + 8 + len(js) + 8 + len(binb)
    out = (struct.pack("<III", 0x46546C67, 2, total)
           + struct.pack("<II", len(js), 0x4E4F534A) + js
           + struct.pack("<II", len(binb), 0x004E4942) + binb)
    av = np.vstack(allv)
    return out, av.min(0), av.max(0)
