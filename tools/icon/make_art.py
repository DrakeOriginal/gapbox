"""Make the reference rasters the code redraw (art/gapbox-redraw.svg) is measured against, from the icon
picture (tools/icon/art/source.png, 4096 px, transparent background).

  py -3 -I tools/icon/make_art.py      needs Pillow (host Python, not the dev venv)
Keeps the framing (no crop) and writes art/gapbox-<px>.png for every icon size (Lanczos on premultiplied alpha).
"""
from pathlib import Path

from PIL import Image

ART = Path(__file__).resolve().parent / "art"
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256, 1024]


def main():
    pre = Image.open(ART / "source.png").convert("RGBA").convert("RGBa")
    for px in SIZES:
        pre.resize((px, px), Image.LANCZOS).convert("RGBA").save(ART / f"gapbox-{px}.png", optimize=True)
    print(f"source {pre.size[0]} px, wrote {len(SIZES)} sizes to {ART}")


if __name__ == "__main__":
    main()
