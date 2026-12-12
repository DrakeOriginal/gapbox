"""The Gapbox icon in code: art/gapbox-redraw.svg is the icon picture (art/source.png) redrawn as
vector paths with fitted gradients (sticker, ink, cube faces and gloss, port, plug, cable, bolt), traced from and
measured against art/gapbox-1024.png. write_all() puts it under every name generate_icons.py reads."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
ART = HERE / "art"
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def write_all():
    svg = (ART / "gapbox-redraw.svg").read_text(encoding="utf-8")
    names = ["gapbox.svg", "gapbox-mark.svg", "gapbox-mark-dark.svg"] + [f"gapbox-{n}.svg" for n in SIZES]
    for name in names:
        (HERE / name).write_text(svg, encoding="utf-8")
    return names


if __name__ == "__main__":
    print("wrote", ", ".join(write_all()))
