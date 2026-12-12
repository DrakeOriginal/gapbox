"""Colors, fonts, sizes and timings of the UI. White marks only focus, progress and the primary button.
Sizes are pixels at a 1080 px high window; px() scales them.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPointF
from PySide6.QtGui import QColor, QFont, QFontDatabase

# Palette
VOID = "#070608"        # page background
NIGHT = "#0F0E11"       # top bar, control row, status line, sheets
CARD = "#141217"        # raised panel that groups rows
SLATE = "#19171C"       # controls at rest
LIFT = "#26232A"        # focused or pressed control
BORDER = "#2A2730"      # hairline edge on a raised panel
INK = "#F2F1F4"         # primary text
DIM = "#B1AFB5"         # supporting text, values
FAINT = "#85838A"       # section names, units, disabled
EMBER = "#FFFFFF"       # focus ring, progress, primary button
EMBER_DEEP = "#BDBDC4"  # primary button while pressed
RUST = "#E0855A"        # errors and warnings
GO = "#6BD49B"          # status dot: the sandbox runs
WAIT = "#E8B25A"        # status dot: starting or stopping
SCREEN = "#000000"      # the game viewport, the same black as the viewer's letterbox bars
LINE_ALPHA = 0.11       # empty progress and slider tracks

# Type: (size px, weight, leading)
SANS, MONO, DOTS = "IBM Plex Sans", "IBM Plex Mono", "DotGothic16"
TYPE = {
    "display": (44, 500, 1.1),
    "title": (29, 600, 1.15),
    "heading": (22, 600, 1.3),
    "body": (17, 400, 1.5),
    "label": (15, 600, 1.4),
    "caption": (12, 600, 1.4),   # all caps
    "numeral": (15, 400, 1.4),   # tabular figures
    "mono": (14, 400, 1.5),      # small values
    "small": (14, 400, 1.4),     # status bar text
    "hero": (40, 400, 1.12),     # a number that stands alone, in the dot font
}

# Shape
CORNER = 6
CONTROL = 48
ROW = 56
RING = 2          # focus ring width
RING_GAP = 3      # drawn this far outside the element
PROGRESS = 2      # progress line height
CONTENT_MAX = 720
BAR = 56          # top bar and control row height
CHIP = 38         # compact control in the bars

# Motion (ms)
PRESS, PAGE = 90, 420
ARRIVE_OFFSET = 16
_CURVES = {"out": (0.16, 1, 0.3, 1), "in": (0.4, 0, 1, 1), "move": (0.65, 0, 0.35, 1)}

FONT_DIR = Path(__file__).resolve().parent / "fonts"
ASSET_DIR = Path(__file__).resolve().parent / "assets"

_scale = 1.0


def set_scale(window_height: int) -> bool:
    """Follow the window height (0.75 to 1.0). True when the scale changed."""
    global _scale
    s = round(max(0.75, min(1.0, window_height / 1080)) * 20) / 20
    if s == _scale:
        return False
    _scale = s
    return True


def px(n: float) -> int:
    return max(1, round(n * _scale))


def color(name: str, alpha: float = 1.0) -> QColor:
    c = QColor(name)
    c.setAlphaF(alpha)
    return c


def line() -> QColor:
    return color(INK, LINE_ALPHA)


def load_fonts() -> None:
    for f in sorted(FONT_DIR.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))


def font(role: str) -> QFont:
    size, weight, _ = TYPE[role]
    family = MONO if role == "mono" else DOTS if role == "hero" else SANS
    f = QFont(family)
    f.setPixelSize(px(size))
    f.setWeight(QFont.Weight(weight))
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if role == "caption":
        f.setCapitalization(QFont.Capitalization.AllUppercase)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 110)
    if role == "numeral":
        f.setFeature(QFont.Tag("tnum"), 1)  # equal digit widths keep changing numbers still
    return f


def easing(kind: str = "out") -> QEasingCurve:
    x1, y1, x2, y2 = _CURVES[kind]
    e = QEasingCurve(QEasingCurve.Type.BezierSpline)
    e.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return e


def margin(width: int) -> int:
    """Page margin: 5% of the width, 40 to 128 px."""
    return max(40, min(128, round(width * 0.05)))


def _role_qss(role: str) -> str:
    size, weight, _ = TYPE[role]
    family = MONO if role == "mono" else DOTS if role == "hero" else SANS
    extra = "letter-spacing: 1px;" if role == "caption" else ""
    return f'font-family: "{family}"; font-size: {px(size)}px; font-weight: {weight}; {extra}'


def qss() -> str:
    """The app's style sheet. Labels pick a font with the `role` property and a color with `tone`."""
    c, r = px(CONTROL), CORNER
    line_rgba = f"rgba(242, 241, 244, {int(LINE_ALPHA * 255)})"
    roles = "\n".join(f'QLabel[role="{k}"] {{ {_role_qss(k)} }}' for k in TYPE)
    return f"""
* {{ font-family: "{SANS}"; font-size: {px(17)}px; color: {INK}; outline: none; }}
QMainWindow, QWidget#Shell, QWidget#Wizard {{ background: {VOID}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QWidget#TopBar {{ background: {NIGHT}; border-bottom: 1px solid {BORDER}; }}
QWidget#Controls {{ background: {NIGHT}; }}
QWidget#Footer {{ background: {NIGHT}; border-top: 1px solid {BORDER}; }}
QWidget#Rule {{ background: {BORDER}; }}
QWidget#Brand {{ background: {NIGHT}; border-left: 1px solid {BORDER}; }}
QWidget#Card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: {px(12)}px; }}
QLabel {{ background: transparent; color: {INK}; }}
{roles}
QLabel[tone="dim"] {{ color: {DIM}; }}
QLabel[tone="faint"] {{ color: {FAINT}; }}
QLabel[tone="rust"] {{ color: {RUST}; }}
QLineEdit, QComboBox, QSpinBox {{
    background: {SLATE}; color: {INK}; border: none; border-radius: {r}px;
    min-height: {c}px; max-height: {c}px; padding: 0 {px(16)}px; selection-background-color: {LIFT};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QComboBox:hover, QSpinBox:hover {{ background: {LIFT}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {FAINT}; }}
QComboBox::drop-down {{ border: none; width: {px(40)}px; }}
QComboBox::down-arrow {{ image: url("{(ASSET_DIR / 'chevron.svg').as_posix()}"); width: {px(18)}px; height: {px(18)}px; }}
QComboBox QAbstractItemView {{
    background: {NIGHT}; color: {INK}; border: none; padding: {px(4)}px; selection-background-color: {LIFT};
}}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QCheckBox {{ spacing: 0px; min-height: {c}px; }}
QCheckBox::indicator {{ width: {px(20)}px; height: {px(20)}px; border-radius: {r}px; border: 1px solid {FAINT}; background: {SLATE}; }}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ background: {LIFT}; }}
QCheckBox::indicator:checked {{ background: {EMBER}; border-color: {EMBER}; image: url("{(ASSET_DIR / 'tick.svg').as_posix()}"); }}
QSlider {{ min-height: {c}px; }}
QComboBox#Chip, QSlider#Chip {{ min-height: {px(CHIP)}px; max-height: {px(CHIP)}px; }}
QComboBox#Chip {{ padding: 0 {px(12)}px; font-size: {px(15)}px; font-weight: 600; }}
QSlider::groove:horizontal {{ height: 2px; background: {line_rgba}; }}
QSlider::sub-page:horizontal {{ height: 2px; background: {EMBER}; }}
QSlider::handle:horizontal {{ background: {EMBER}; width: {px(16)}px; height: {px(16)}px; margin: -{px(7)}px 0; border-radius: {px(8)}px; }}
QScrollBar:vertical {{ background: transparent; width: {px(8)}px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {LIFT}; border-radius: 3px; min-height: {px(32)}px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
QToolTip {{ background: {NIGHT}; color: {INK}; border: none; padding: {px(8)}px; }}
QMenu {{ background: {NIGHT}; color: {INK}; border: none; padding: {px(4)}px; }}
QMenu::item {{ padding: {px(10)}px {px(24)}px; border-radius: {r}px; }}
QMenu::item:selected {{ background: {LIFT}; }}
"""
