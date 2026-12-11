"""Render .pptx files to PNG slides with Keynote (macOS) and make one contact sheet per deck.

Usage: python3 tools/deck_review/render.py OUT_DIR deck1.pptx [deck2.pptx ...]
Writes OUT_DIR/<deck>/slide-NNN.png and OUT_DIR/<deck>-sheet.jpg.
Review tool only; the bot never calls it.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from PIL import Image

_SCRIPT = '''
on run argv
  set src to POSIX file (item 1 of argv)
  set dst to POSIX file (item 2 of argv)
  with timeout of 140 seconds
    tell application "Keynote"
      set d to open src
      export d to dst as slide images with properties {image format:PNG, skipped slides:false}
      close d saving no
    end tell
  end timeout
end run
'''


def render(pptx: Path, out_dir: Path) -> list[Path]:
    target = out_dir / pptx.stem
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob("*.png"):
        old.unlink()
    for attempt in (1, 2):
        try:
            subprocess.run(["osascript", "-e", _SCRIPT, str(pptx.resolve()), str(target.resolve())],
                           check=True, timeout=150)
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            # Keynote ba'zan ko'p fayldan keyin AppleEvent'ga javob bermay qoladi — qayta ishga tushiramiz.
            subprocess.run(["killall", "Keynote"], check=False)
            time.sleep(3)
            if attempt == 2:
                raise
    return sorted(target.glob("*.png"))


def sheet(pngs: list[Path], dest: Path, cols: int = 3, width: int = 640) -> None:
    if not pngs:
        return
    imgs = [Image.open(p).convert("RGB") for p in pngs]
    h = round(width * imgs[0].height / imgs[0].width)
    rows = (len(imgs) + cols - 1) // cols
    gap = 12
    board = Image.new("RGB", (cols * width + (cols + 1) * gap, rows * h + (rows + 1) * gap), (40, 40, 44))
    for i, im in enumerate(imgs):
        board.paste(im.resize((width, h), Image.LANCZOS),
                    (gap + (i % cols) * (width + gap), gap + (i // cols) * (h + gap)))
    board.save(dest, "JPEG", quality=82)


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for f in sys.argv[2:]:
        p = Path(f)
        pngs = render(p, out)
        sheet(pngs, out / f"{p.stem}-sheet.jpg")
        print(p.stem, len(pngs))


if __name__ == "__main__":
    main()
