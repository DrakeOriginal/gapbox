"""Render every Gapbox icon, logo and preview-card file from the SVGs in tools/icon/.

  .venv/Scripts/python.exe -I tools/generate_icons.py           build everything
  .venv/Scripts/python.exe -I tools/generate_icons.py --card    only the social preview card
  .venv/Scripts/python.exe -I tools/generate_icons.py --check   exit 0 only when every output exists, decodes,
                                                                 both gapbox.ico hold all 9 sizes, the app's
                                                                 copies in src/gapbox/ui/assets match and the
                                                                 social preview card is 1280 x 640
Outputs: packaging/gapbox.ico (the .exe and installer icon), assets/branding/* (README, installer and
GitHub art, including gapbox_social_preview.png for the repository's social preview) and the app's copies.
Needs PySide6 (QtSvg) and fontTools in the dev venv. The name is set in IBM Plex Sans SemiBold
(SIL OFL 1.1) and turned into outlines, so the logo files need no font.
"""
import io
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "tools" / "icon"
PACKAGING = ROOT / "packaging"
BRAND = ROOT / "assets" / "branding"
ASSETS = ROOT / "src" / "gapbox" / "ui" / "assets"  # the window icon and the mark the app draws (widgets.py)
FONT = ROOT / "src" / "gapbox" / "ui" / "fonts" / "IBMPlexSans.ttf"
ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
NAME = "Gapbox"
INK, VOID = "#F2F1F4", "#070608"
TAGLINE = "Play PC games you don't fully trust\nin a separate, offline Windows 11"
EYEBROW = "HYPER-V  ·  GPU SHARING  ·  NO NETWORK"
TAGS = ("No network adapter", "Read-only game copy", "Save backup")
SOCIAL = BRAND / "gapbox_social_preview.png"
SOCIAL_SIZE = (1280, 640)

OUTPUTS = [PACKAGING / "gapbox.ico"] + [
    BRAND / n for n in (
        "gapbox_wordmark.png", "gapbox_wordmark@2x.png", "gapbox_social_preview.png", "gapbox_icon.svg", "gapbox_icon.png", "gapbox_logo.svg", "gapbox_logo.png", "gapbox_logo_dark.svg",
        "gapbox_logo_dark.png", "gapbox_icon_with_logo.png", "gapbox_icon_with_logo_light.png",
        "gapbox_icon-16.png", "gapbox_icon-32.png", "gapbox_icon-256.png")] + [
    ASSETS / "gapbox.ico", ASSETS / "gapbox.svg"]


def ico_sizes(data):
    """Sizes listed in an .ico file (0 in the directory means 256)."""
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind != 1:
        return []
    out = []
    for i in range(count):
        w, h = struct.unpack_from("<BB", data, 6 + 16 * i)
        size, off = struct.unpack_from("<II", data, 6 + 16 * i + 8)
        if off + size > len(data) or data[off:off + 8] != b"\x89PNG\r\n\x1a\n":
            return []
        out.append(w or 256)
    return sorted(out)


def check():
    bad = [f"missing {p}" for p in OUTPUTS if not p.is_file() or p.stat().st_size == 0]
    for ico in (PACKAGING / "gapbox.ico", ASSETS / "gapbox.ico"):
        if ico.is_file():
            got = ico_sizes(ico.read_bytes())
            if got != ICO_SIZES:
                bad.append(f"{ico} sizes {got}, want {ICO_SIZES}")
    for copy, source in ((ASSETS / "gapbox.ico", PACKAGING / "gapbox.ico"), (ASSETS / "gapbox.svg", ICON / "gapbox.svg")):
        if copy.is_file() and source.is_file() and copy.read_bytes() != source.read_bytes():
            bad.append(f"{copy} differs from {source}")
    from PySide6.QtGui import QImage
    for p in OUTPUTS:
        if p.suffix == ".png" and p.is_file() and QImage(str(p)).isNull():
            bad.append(f"does not decode: {p}")
    if SOCIAL.is_file():
        img = QImage(str(SOCIAL))
        if (img.width(), img.height()) != SOCIAL_SIZE:
            bad.append(f"{SOCIAL} is {img.width()} x {img.height()}, want {SOCIAL_SIZE[0]} x {SOCIAL_SIZE[1]}")
    for line in bad:
        print(line)
    print(f"check: {len(OUTPUTS) - len(bad)}/{len(OUTPUTS)} ok" if not bad else f"check: {len(bad)} problem(s)")
    return 0 if not bad else 1


def main():
    if "--check" in sys.argv:
        return check()
    card_only = "--card" in sys.argv
    if not card_only:
        sys.path.insert(0, str(ICON))
        import art
        art.write_all()

    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
    from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QImage, QPainter, QPainterPath
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication([])  # noqa: F841 (offscreen, no window)
    BRAND.mkdir(parents=True, exist_ok=True)

    def render(svg_text, w, h=None):
        img = QImage(w, h or w, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        QSvgRenderer(QByteArray(svg_text.encode())).render(p, QRectF(0, 0, w, h or w))
        p.end()
        return img

    def png_bytes(img):
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data())

    svg = {n: (ICON / n).read_text(encoding="utf-8") for n in
           ["gapbox.svg", "gapbox-mark.svg", "gapbox-mark-dark.svg"] + [f"gapbox-{px}.svg" for px in ICO_SIZES]}

    def icon_svg(px):
        """The drawing for exactly this size."""
        return svg[f"gapbox-{px}.svg"] if px in ICO_SIZES else svg["gapbox.svg"]

    # the name in IBM Plex Sans SemiBold, shaped and kerned by Qt, saved as outlines
    vf = TTFont(str(FONT))
    inst = instantiateVariableFont(vf, {"wght": 600, "wdth": 100})
    for rec in inst["name"].names:  # a private family name, so an installed Plex never takes its place
        if rec.nameID in (1, 4, 16):
            rec.string = "Gapbox Plex SemiBold"
        elif rec.nameID == 6:
            rec.string = "GapboxPlex-SemiBold"
    bio = io.BytesIO()
    inst.save(bio)
    fid = QFontDatabase.addApplicationFontFromData(QByteArray(bio.getvalue()))
    fam = QFontDatabase.applicationFontFamilies(fid)[0]
    if card_only:
        social_card(render, svg["gapbox.svg"], fam)
        print(f"built {SOCIAL}")
        return 0

    # app icon: .ico with PNG entries, one drawing per size
    entries = [(px, png_bytes(render(icon_svg(px), px))) for px in ICO_SIZES]
    head = struct.pack("<HHH", 0, 1, len(entries))
    off, dirs, blobs = 6 + 16 * len(entries), b"", b""
    for px, data in entries:
        dirs += struct.pack("<BBBBHHII", px % 256, px % 256, 0, 0, 1, 32, len(data), off)
        blobs += data
        off += len(data)
    (PACKAGING / "gapbox.ico").write_bytes(head + dirs + blobs)
    (ASSETS / "gapbox.ico").write_bytes(head + dirs + blobs)
    (ASSETS / "gapbox.svg").write_text(svg["gapbox.svg"], encoding="utf-8")
    render(svg["gapbox.svg"], 1024).save(str(BRAND / "gapbox_icon.png"))
    (BRAND / "gapbox_icon.svg").write_text(svg["gapbox.svg"], encoding="utf-8")
    for px in (16, 32, 256):
        render(icon_svg(px), px).save(str(BRAND / f"gapbox_icon-{px}.png"))

    upm = inst["head"].unitsPerEm
    cap = inst["OS/2"].sCapHeight / upm  # cap height as a share of the em

    P = 200.0  # font pixel size in the logo drawing
    f = QFont(fam)
    f.setPixelSize(int(P))
    f.setKerning(True)
    qp = QPainterPath()
    qp.addText(0, 0, f, NAME)
    tb = qp.boundingRect()

    def d_of(pp, dx, dy):
        parts, i, n = [], 0, pp.elementCount()
        while i < n:
            e = pp.elementAt(i)
            t = e.type
            if t == QPainterPath.ElementType.MoveToElement:
                parts.append(f"M{e.x + dx:.2f} {e.y + dy:.2f}")
            elif t == QPainterPath.ElementType.LineToElement:
                parts.append(f"L{e.x + dx:.2f} {e.y + dy:.2f}")
            elif t == QPainterPath.ElementType.CurveToElement:
                c2, c3 = pp.elementAt(i + 1), pp.elementAt(i + 2)
                parts.append(f"C{e.x + dx:.2f} {e.y + dy:.2f} {c2.x + dx:.2f} {c2.y + dy:.2f} {c3.x + dx:.2f} {c3.y + dy:.2f}")
                i += 2
            i += 1
        return "".join(parts) + "Z"

    # layout: the mark is 2.2 cap heights tall, centered on the capitals, 0.2 mark heights before the name
    caph = cap * P
    mh = 2.2 * caph
    gap = 0.2 * mh
    tx = mh + gap - tb.left()
    W = mh + gap + tb.width()
    H = mh
    base = H / 2 + caph / 2  # baseline so the capitals sit centered on the box

    def logo_svg(text_fill, mark_name):
        inner = svg[mark_name].split("\n", 1)[1].rsplit("</svg>", 1)[0]
        s = mh / 256
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.2f} {H:.2f}" '
                f'width="{W:.0f}" height="{H:.0f}">\n'
                f'  <g transform="translate(0.00 0) scale({s:.5f})">\n{inner}  </g>\n'
                f'  <path fill="{text_fill}" d="{d_of(qp, tx, base)}"/>\n</svg>\n')

    light, dark = logo_svg(INK, "gapbox-mark.svg"), logo_svg(VOID, "gapbox-mark-dark.svg")
    (BRAND / "gapbox_logo.svg").write_text(light, encoding="utf-8")
    (BRAND / "gapbox_logo_dark.svg").write_text(dark, encoding="utf-8")
    aspect = W / H

    def logo_png(text, h):
        return render(text, round(h * aspect), h)

    logo_png(light, 256).save(str(BRAND / "gapbox_logo.png"))
    logo_png(dark, 256).save(str(BRAND / "gapbox_logo_dark.png"))
    logo_png(light, 48).save(str(BRAND / "gapbox_wordmark.png"))
    logo_png(light, 96).save(str(BRAND / "gapbox_wordmark@2x.png"))

    # README hero: 1280 x 320, transparent, the logo centered at 140 px tall
    for text, name in ((light, "gapbox_icon_with_logo.png"), (dark, "gapbox_icon_with_logo_light.png")):
        hero = QImage(1280, 320, QImage.Format_ARGB32_Premultiplied)
        hero.fill(Qt.transparent)
        lg = logo_png(text, 140)
        p = QPainter(hero)
        p.drawImage((1280 - lg.width()) // 2, (320 - lg.height()) // 2, lg)
        p.end()
        hero.save(str(BRAND / name))
    social_card(render, svg["gapbox.svg"], fam)
    print(f"built {len(OUTPUTS)} files into {PACKAGING}, {BRAND} and {ASSETS}")
    return check()


def social_card(render, icon_svg, fam):
    """GitHub social preview, 1280 x 640: the icon fills most of the height on a violet glow, the name, the tagline
    and a row of tags beside it."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPen,
                               QRadialGradient)
    W2, H2 = SOCIAL_SIZE
    card = QImage(W2, H2, QImage.Format_ARGB32_Premultiplied)
    card.fill(QColor(VOID))
    p = QPainter(card)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)

    # the art inside gapbox.svg spans x 44-982, y 110-908 of 1024; scale it to ART_H px tall, centered vertically
    art_h, left, gap = 476, 60, 52
    s = art_h / 798
    side = round(1024 * s)
    ax, ay = left - 44 * s, (H2 - art_h) / 2 - 110 * s
    cx, cy = ax + 513 * s, ay + 509 * s
    glow = QRadialGradient(QPointF(cx, cy), 620)
    glow.setColorAt(0.0, QColor(104, 82, 236, 150))
    glow.setColorAt(0.35, QColor(70, 52, 178, 70))
    glow.setColorAt(1.0, QColor(7, 6, 8, 0))
    p.fillRect(card.rect(), glow)
    p.setPen(Qt.NoPen)
    for gy in range(16, H2, 32):  # a faint dot grid that fades out toward the text
        for gx in range(16, W2, 32):
            a = max(0, 26 - int(abs(gx - cx) / 28))
            if a:
                p.setBrush(QColor(200, 190, 255, a))
                p.drawEllipse(QPointF(gx, gy), 1.3, 1.3)
    p.drawImage(round(ax), round(ay), render(icon_svg, side))

    x = left + 938 * s + gap
    right = W2 - 56
    reg = QFontDatabase.addApplicationFont(str(FONT))
    body_fam = QFontDatabase.applicationFontFamilies(reg)[0] if reg >= 0 else fam
    eyebrow, name_font, body, tag_font = QFont(fam), QFont(fam), QFont(body_fam), QFont(body_fam)
    eyebrow.setPixelSize(19)
    eyebrow.setLetterSpacing(QFont.AbsoluteSpacing, 3.2)
    name_font.setPixelSize(150)
    name_font.setLetterSpacing(QFont.AbsoluteSpacing, -3)
    body.setPixelSize(30)
    tag_font.setPixelSize(19)
    fe, fn, fb, ft = (QFontMetricsF(f) for f in (eyebrow, name_font, body, tag_font))
    lines = TAGLINE.split("\n")
    tag_h, gaps = 40.0, (30.0, 16.0, 32.0)
    block = fe.capHeight() + gaps[0] + fn.capHeight() + fn.descent() + gaps[1] + fb.lineSpacing() * len(lines) \
        + gaps[2] + tag_h
    y = (H2 - block) / 2

    p.setFont(eyebrow)
    p.setPen(QColor("#9D8FFF"))
    y += fe.capHeight()
    p.drawText(QPointF(x, y), EYEBROW)
    y += gaps[0] + fn.capHeight()
    p.setFont(name_font)
    p.setPen(QColor(INK))
    p.drawText(QPointF(x - 6, y), NAME)
    y += fn.descent() + gaps[1]
    p.setFont(body)
    p.setPen(QColor("#B7B2C7"))
    for line in lines:
        p.drawText(QPointF(x, y + fb.ascent()), line)
        y += fb.lineSpacing()
    y += gaps[2]
    p.setFont(tag_font)
    tx = x
    for tag in TAGS:
        w = ft.horizontalAdvance(tag) + 28
        if tx + w > right:
            break
        p.setPen(QPen(QColor("#3B3373"), 1.5))
        p.setBrush(QColor(22, 19, 36, 230))
        p.drawRoundedRect(QRectF(tx, y, w, tag_h), 9, 9)
        p.setPen(QColor("#DCD8EA"))
        p.drawText(QRectF(tx, y, w, tag_h), Qt.AlignCenter, tag)
        tx += w + 10
    p.end()
    card.save(str(SOCIAL))


if __name__ == "__main__":
    sys.exit(main())
