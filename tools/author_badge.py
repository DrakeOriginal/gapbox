"""The "Made by @drakecoder / Follow on X" badge at the top of the README: docs/img/author.png, drawn at 3x.
    py -3 -I tools/author_badge.py
The avatar comes from docs/img/avatar.png."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
FONT = ROOT / "src" / "gapbox" / "ui" / "fonts" / "IBMPlexSans.ttf"
AVATAR = ROOT / "docs" / "img" / "avatar.png"
OUT = ROOT / "docs" / "img" / "author.png"
HANDLE, SCALE, H = "@drakecoder", 3, 64
X_LOGO = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="#fff" d="M18.901 1.153h3.68l-8.04 '
          b'9.19L24 22.846h-7.406l-5.8-7.584-6.638 7.584H.474l8.6-9.83L0 1.154h7.594l5.243 6.932ZM17.61 20.644h2.039L6.486'
          b' 3.24H4.298Z"/></svg>')


def main():
    from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
    from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QImage, QPainter,
                               QPainterPath, QPen)
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication([])  # noqa: F841 (offscreen, no window)
    fam = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(FONT)))[0]
    small, handle, button = QFont(fam), QFont(fam), QFont(fam)
    small.setPixelSize(13)
    handle.setPixelSize(21)
    handle.setWeight(QFont.Bold)
    button.setPixelSize(16)
    button.setWeight(QFont.DemiBold)
    fs, fh, fb = QFontMetricsF(small), QFontMetricsF(handle), QFontMetricsF(button)

    pad, av, logo = 8, H - 16, 15
    text_x = pad + av + 14
    label = "Follow on"
    btn_w = 22 + fb.horizontalAdvance(label) + 8 + logo + 22
    btn_h = H - 20
    btn_x = text_x + max(fh.horizontalAdvance(HANDLE), fs.horizontalAdvance("Made by")) + 28
    W = btn_x + btn_w + 10

    img = QImage(round(W * SCALE), H * SCALE, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    p.scale(SCALE, SCALE)
    p.setPen(QPen(QColor("#3B3373"), 1))
    p.setBrush(QColor("#14131C"))
    p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), (H - 1) / 2, (H - 1) / 2)

    clip = QPainterPath()
    clip.addEllipse(QRectF(pad, pad, av, av))
    p.save()
    p.setClipPath(clip)
    p.drawImage(QRectF(pad, pad, av, av), QImage(str(AVATAR)))
    p.restore()
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#6D5FE0"), 2))
    p.drawEllipse(QRectF(pad, pad, av, av))

    top = (H - (fs.capHeight() + 7 + fh.capHeight())) / 2
    p.setFont(small)
    p.setPen(QColor("#A39FB6"))
    p.drawText(QPointF(text_x, top + fs.capHeight()), "Made by")
    p.setFont(handle)
    p.setPen(QColor("#F2F1F4"))
    p.drawText(QPointF(text_x - 1, top + fs.capHeight() + 7 + fh.capHeight()), HANDLE)

    by = (H - btn_h) / 2
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#5B4FC8"))
    p.drawRoundedRect(QRectF(btn_x, by, btn_w, btn_h), btn_h / 2, btn_h / 2)
    p.setFont(button)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(QPointF(btn_x + 22, by + (btn_h + fb.capHeight()) / 2), label)
    QSvgRenderer(QByteArray(X_LOGO)).render(
        p, QRectF(btn_x + 22 + fb.horizontalAdvance(label) + 8, by + (btn_h - logo) / 2, logo, logo))
    p.end()
    img.save(str(OUT))
    print(f"{OUT} {img.width()}x{img.height()} (shown at {W:.0f}x{H})")


if __name__ == "__main__":
    sys.exit(main())
