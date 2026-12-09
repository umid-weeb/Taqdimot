"""Dev-only: renders_tmp/<id>/NNN.png -> bot/assets/models3d/frames/<id>.webp (animatsion WebP,
barcha kadrlar bitta faylda, RGBA). Runtime faqat shu faylni o'qiydi."""
import sys
from pathlib import Path
from PIL import Image
HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "bot" / "assets" / "models3d" / "frames"
OUT.mkdir(parents=True, exist_ok=True)
SIZE = int(sys.argv[1]) if len(sys.argv) > 1 else 448
total = 0
for d in sorted((HERE / "renders_tmp").iterdir()):
    frames = [Image.open(p).convert("RGBA").resize((SIZE, SIZE), Image.LANCZOS) for p in sorted(d.glob("*.png"))]
    if not frames:
        continue
    out = OUT / f"{d.name}.webp"
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=40, loop=0,
                   lossless=False, quality=80, method=4, exact=False)
    total += out.stat().st_size
    print(f"{d.name:32s} {len(frames)} kadr {out.stat().st_size/1024:7.0f} KB")
print(f"jami {total/1048576:.1f} MB")
