# Assets credits

## 3D models — `models3d/*.glb`, `models3d/frames/*.webp`
All models are from [Poly Haven](https://polyhaven.com/models), released under
**CC0 1.0** (public domain). Per-model id, authors and source URL: `models3d/manifest.json`.
Packed with glTF-Transform (`tools/model3d/fetch_models.py`); turntable frames rendered
with three.js (`tools/model3d/render_turntables.mjs`, `pack_frames.py`).

## Fonts — `fonts/`
From [google/fonts](https://github.com/google/fonts), all under the
SIL Open Font License 1.1 (licence text next to the files, `OFL-<Family>.txt`):
IBM Plex Serif, IBM Plex Mono, Barlow, Barlow Condensed, Spectral, Fira Sans,
DM Serif Display, Archivo Black. Used by the Professional covers (`bot/procover.py`).

## Design picker previews — `previews/oddiy-*.jpg`
Rendered from a sample deck with `tools/deck_review/oddiy_previews.py`. Photos from
Wikimedia Commons, **CC BY-SA 4.0** (the attribution is also printed on each slide):
"Tashkent City at Night" by Drksll; "Tashkent city skyline" and "TashkentCity" by Solijonovm1996.
