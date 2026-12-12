"""Widgets shared by the pages."""
from __future__ import annotations

from PySide6.QtCore import (QEvent, QObject, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, Property)
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QSizePolicy,
                               QVBoxLayout, QWidget)

from gapbox.ui import theme as t

class _Icon:
    """The app icon (assets/gapbox.svg, written by tools/generate_icons.py). Its drawn part, not the 256 canvas, is
    fitted to a rect; its outline (alpha >= 50 %) is the shape of the one-color uses."""
    N = 256
    _self = None

    def __init__(self):
        self.svg = QSvgRenderer(str(t.ASSET_DIR / "gapbox.svg"))
        img = QImage(self.N, self.N, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.svg.render(p, QRectF(0, 0, self.N, self.N))
        p.end()
        raw, line = bytes(img.constBits()), img.bytesPerLine()
        solid = bytes(int(a >= 128) for a in range(256))  # alpha byte -> 1 inside, 0 outside
        self.inside = b"".join(raw[y * line + 3:y * line + 4 * self.N:4].translate(solid) for y in range(self.N))
        rows = [y for y in range(self.N) if 1 in self.inside[y * self.N:(y + 1) * self.N]]
        cols = [x for x in range(self.N) if 1 in self.inside[x::self.N]]
        self.box = QRectF(cols[0], rows[0], cols[-1] + 1 - cols[0], rows[-1] + 1 - rows[0])
        self.pixmaps = {}

    @classmethod
    def get(cls) -> "_Icon":
        if cls._self is None:
            cls._self = cls()
        return cls._self

    def canvas(self, rect: QRectF) -> QRectF:
        """Where the 256 canvas goes so the drawn part fills rect, centered."""
        b = self.box
        k = min(rect.width() / b.width(), rect.height() / b.height())
        return QRectF(rect.x() + (rect.width() - b.width() * k) / 2 - b.x() * k,
                      rect.y() + (rect.height() - b.height() * k) / 2 - b.y() * k, self.N * k, self.N * k)

    def contains(self, canvas: QRectF, pt: QPointF) -> bool:
        k = canvas.width() / self.N
        x, y = int((pt.x() - canvas.x()) / k), int((pt.y() - canvas.y()) / k)
        return 0 <= x < self.N and 0 <= y < self.N and self.inside[y * self.N + x] == 1

    def pixmap(self, side: int, dpr: float, tone: str | None) -> QPixmap:
        """The icon in full color, or (tone) its outline filled with one color, side x side logical pixels."""
        key = (side, dpr, tone)
        if key not in self.pixmaps:
            n = max(1, round(side * dpr))
            img = QImage(n, n, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            self.svg.render(p, self.canvas(QRectF(0, 0, n, n)))
            if tone:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                p.fillRect(img.rect(), QColor(tone))
            p.end()
            pm = QPixmap.fromImage(img)
            pm.setDevicePixelRatio(dpr)
            self.pixmaps[key] = pm
        return self.pixmaps[key]


class Mark(QWidget):
    """The app icon; with a tone, its outline in that one color (a placeholder)."""

    def __init__(self, size: int = 28, tone: str | None = None, parent=None):
        super().__init__(parent)
        self._size, self._tone = size, tone
        self.setFixedSize(t.px(size), t.px(size))

    def paintEvent(self, _):
        p = QPainter(self)
        p.drawPixmap(0, 0, _Icon.get().pixmap(self.width(), self.devicePixelRatioF(), self._tone))


class Wordmark(QWidget):
    """The mark and the name side by side."""

    def __init__(self, size: int = 26, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(t.px(12))
        row.addWidget(Mark(size))
        name = QLabel("Gapbox")
        f = t.font("heading")
        f.setPixelSize(t.px(size * 0.92))
        f.setWeight(t.QFont.Weight(600))
        name.setFont(f)
        row.addWidget(name)
        row.addStretch(1)


class DotMark(QWidget):
    """The icon's outline drawn as a dot matrix, used as a background picture."""

    def __init__(self, parent=None, opacity: float = 0.46, dots: str = t.LIFT, density: float = 34.0):
        super().__init__(parent)
        self._opacity = opacity
        self._dots = dots
        self._density = density
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        icon = _Icon.get()
        canvas = icon.canvas(QRectF(self.rect()))
        step = max(6.0, self.width() / self._density)
        r = step * 0.26
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.color(self._dots, 1.0))
        p.setOpacity(self._opacity)
        y = step / 2
        while y < self.height():
            x = step / 2
            while x < self.width():
                pt = QPointF(x, y)
                if icon.contains(canvas, pt):
                    p.drawEllipse(pt, r, r)
                x += step
            y += step


def label(text: str = "", role: str = "body", tone: str = "", wrap: bool = False) -> QLabel:
    w = QLabel(text)
    w.setProperty("role", role)
    if tone:
        w.setProperty("tone", tone)
    w.setWordWrap(wrap)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    return w


def set_tone(w: QLabel, tone: str) -> None:
    w.setProperty("tone", tone)
    w.style().unpolish(w)
    w.style().polish(w)


class Button(QAbstractButton):
    def __init__(self, text: str, primary: bool = False, parent=None, compact: bool = False):
        super().__init__(parent)
        self.setText(text)
        self._primary = primary
        self._compact = compact
        self._press = 1.0
        self._anim = QPropertyAnimation(self, b"press", self)
        self._anim.setDuration(t.PRESS)
        self._anim.setEasingCurve(t.easing("out"))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.pressed.connect(lambda: self._to(0.97))
        self.released.connect(lambda: self._to(1.0))

    def _to(self, v):
        self._anim.stop()
        self._anim.setEndValue(v)
        self._anim.start()

    def _get(self):
        return self._press

    def _set(self, v):
        self._press = v
        self.update()

    press = Property(float, _get, _set)

    def sizeHint(self):
        fm = self.fontMetrics()
        if self._compact:
            return QSize(max(t.px(76), fm.horizontalAdvance(self.text()) + t.px(36)), t.px(t.CHIP))
        return QSize(max(t.px(120), fm.horizontalAdvance(self.text()) + t.px(48)), t.px(t.CONTROL))

    def event(self, e):
        # Pointing at a button moves the focus ring to it.
        if e.type() == QEvent.Type.HoverEnter and self.isEnabled():
            self.setFocus(Qt.FocusReason.MouseFocusReason)
        return super().event(e)

    def changeEvent(self, e):
        if e.type() == QEvent.Type.FontChange:
            self.updateGeometry()
        super().changeEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        if self._press < 1.0:
            dx, dy = r.width() * (1 - self._press) / 2, r.height() * (1 - self._press) / 2
            r = r.adjusted(dx, dy, -dx, -dy)
        on = self.hasFocus() or self.underMouse()
        if not self.isEnabled():
            bg, fg = QColor(t.SLATE), QColor(t.FAINT)
        elif self._primary:
            bg = QColor(t.EMBER_DEEP if self.isDown() else t.EMBER)
            fg = QColor(t.VOID)
        else:
            bg, fg = QColor(t.LIFT if (on or self.isDown()) else t.SLATE), QColor(t.INK)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, t.CORNER, t.CORNER)
        f = t.font("label")
        p.setFont(f)
        p.setPen(fg)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())


class NavItem(QAbstractButton):
    """One tab in the top bar; the open page is underlined."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFont(t.font("label"))
        self.setFixedHeight(t.px(t.BAR))
        self.setFixedWidth(self.fontMetrics().horizontalAdvance(text) + t.px(40))
        self._tabbed = False

    def focusInEvent(self, e):
        self._tabbed = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        lit = self.underMouse() or (self.hasFocus() and self._tabbed)
        if lit and not self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.SLATE))
            pad = t.px(10)
            p.drawRoundedRect(r.adjusted(t.px(4), pad, -t.px(4), -pad), t.CORNER, t.CORNER)
        p.setFont(t.font("label"))
        p.setPen(QColor(t.INK if self.isChecked() or lit else t.FAINT))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        if self.isChecked():
            w = self.fontMetrics().horizontalAdvance(self.text())
            p.fillRect(QRectF((r.width() - w) / 2, r.height() - t.px(3), w, t.px(3) - 1), QColor(t.EMBER))


class StatusDot(QWidget):
    """The sandbox state as one colored dot; it breathes while something is on its way."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(t.px(22), t.px(22))
        self._color, self._phase = t.FAINT, 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def set(self, color: str, pulse: bool = False):
        self._color = color
        if pulse and not self._timer.isActive():
            self._timer.start()
        elif not pulse:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.04) % 1.0
        self.update()

    def paintEvent(self, _):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        c = QPointF(self.width() / 2, self.height() / 2)
        r = t.px(4.5)
        glow = 0.22 if self._color != t.FAINT else 0.0
        if self._timer.isActive():
            glow = 0.12 + 0.22 * (0.5 - 0.5 * math.cos(self._phase * 2 * math.pi))
        if glow:
            p.setBrush(t.color(self._color, glow))
            p.drawEllipse(c, r * 2.1, r * 2.1)
        p.setBrush(QColor(self._color))
        p.drawEllipse(c, r, r)


class ProgressLine(QWidget):
    """A thin progress bar; value None shows the empty track."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v: float | None = None
        self.setFixedHeight(t.PROGRESS)

    def set_value(self, v: float | None):
        self._v = None if v is None else max(0.0, min(1.0, v))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), t.line())
        if self._v:
            p.fillRect(0, 0, round(self.width() * self._v), self.height(), QColor(t.EMBER))


class FocusRing(QWidget):
    """One overlay that draws the ring around the control that has focus."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._target: QWidget | None = None
        self._watched: list[QWidget] = []
        self.hide()
        QApplication.instance().focusChanged.connect(self._focus)

    def _focus(self, _old, new):
        for w in self._watched:
            w.removeEventFilter(self)
        self._watched, self._target = [], None
        if new is None or new.window() is not self.window() or isinstance(new, NavItem) or not new.isVisible():
            self.hide()
            return
        self._target = new
        # Watch the control and every parent: a layout moving a parent moves the control without telling it.
        w = new
        while w is not None:
            w.installEventFilter(self)
            self._watched.append(w)
            w = w.parentWidget()
        self._place()

    def eventFilter(self, obj: QObject, e):
        if e.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            QTimer.singleShot(0, self._place)  # after the layout has settled
        return False

    def _place(self):
        w = self._target
        try:
            if w is None or not w.isVisible():
                self.hide()
                return
        except RuntimeError:  # the control was deleted while it had focus
            self._target = None
            self.hide()
            return
        g = t.RING_GAP + t.RING
        r = w.rect()
        if isinstance(w, QCheckBox):   # the tick box is smaller than the row-high control around it
            r = QRect(0, (r.height() - r.width()) // 2, r.width(), r.width())
        top_left = w.mapTo(self.parentWidget(), r.topLeft())
        self.setGeometry(top_left.x() - g, top_left.y() - g, r.width() + 2 * g, r.height() + 2 * g)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(t.EMBER), t.RING)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        h = t.RING / 2
        rad = t.CORNER + t.RING_GAP
        p.drawRoundedRect(QRectF(self.rect()).adjusted(h, h, -h, -h), rad, rad)


class Field(QWidget):
    """A settings row: name and optional hint on the left, the control on the right edge."""

    def __init__(self, name: str, control: QWidget, hint: str = "", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, t.px(4), 0, t.px(4))
        row.setSpacing(t.px(24))
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(label(name, "body"))
        if hint:
            text.addWidget(label(hint, "label", "faint", wrap=True))
        row.addLayout(text, 1)
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)


class InfoRow(QWidget):
    """A name on the left and a value on the right."""

    def __init__(self, name: str, value: str = "", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(t.px(24))
        self.name = label(name, "body", "dim")
        self.value = label(value, "mono")
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value.setWordWrap(True)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.name)
        row.addWidget(self.value, 1)
        self.setMinimumHeight(t.px(40))

    def set(self, value: str, tone: str = ""):
        self.value.setText(value)
        set_tone(self.value, tone)


class Card(QWidget):
    """A raised panel that groups rows into one deliberate object."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(t.px(20), t.px(10), t.px(20), t.px(10))
        self.body.setSpacing(t.px(2))

    def add(self, w: QWidget):
        self.body.addWidget(w)
        return w


class Page(QWidget):
    """Base for every page: one left-aligned column with a maximum width."""

    def __init__(self, parent=None, max_width: int = t.CONTENT_MAX, top: int | None = None, center: bool = False):
        super().__init__(parent)
        self.setObjectName("Page")
        self._max = max_width
        self._top = top
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._outer = outer
        if center:
            outer.addStretch(0)
        self.column = QWidget()
        self.column.setMaximumWidth(t.px(max_width))
        self.body = QVBoxLayout(self.column)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(t.px(16))
        outer.addWidget(self.column, 1)
        outer.addStretch(0)

    def resizeEvent(self, e):
        m = t.margin(self.width())
        top = t.px(self._top) if self._top is not None else max(t.px(48), round(self.height() * 0.09))
        self._outer.setContentsMargins(m, top, m, t.px(48))
        super().resizeEvent(e)

    def gap(self, n: int):
        self.body.addSpacing(t.px(n))


class Sheet(QDialog):
    """A small dialog over the app. It is its own window because the game picture, a native child window,
    covers ordinary widgets."""

    def __init__(self, parent: QWidget, title: str, text: str, ok: str = "", cancel: str = "Cancel", on_ok=None):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("Sheet")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f"#Sheet {{ background: {t.NIGHT}; border: 1px solid {t.LIFT}; }}")
        self.setModal(bool(ok))
        col = QVBoxLayout(self)
        col.setContentsMargins(t.px(32), t.px(32), t.px(32), t.px(32))
        col.setSpacing(t.px(16))
        col.addWidget(label(title, "heading"))
        col.addWidget(label(text, "body", "dim", wrap=True))
        if ok:
            row = QHBoxLayout()
            row.setSpacing(t.px(12))
            yes = Button(ok, primary=True)
            no = Button(cancel)
            yes.clicked.connect(lambda: (self.accept(), on_ok and on_ok()))
            no.clicked.connect(self.reject)
            row.addWidget(yes)
            row.addWidget(no)
            row.addStretch(1)
            col.addSpacing(t.px(8))
            col.addLayout(row)
            no.setFocus()
        self.setFixedWidth(t.px(560))
        col.activate()
        self.setFixedHeight(col.heightForWidth(self.width()))

    def showEvent(self, e):
        super().showEvent(e)
        p = self.parentWidget()
        if p:
            c = p.mapToGlobal(p.rect().center())
            self.move(c.x() - self.width() // 2, c.y() - self.height() // 2)
