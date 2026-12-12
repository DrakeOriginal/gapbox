"""The pages of the Gapbox window."""
from PySide6.QtWidgets import QHBoxLayout, QWidget

from gapbox.ui import theme as t


def button_row(*buttons, stretch=True) -> QWidget:
    """Buttons side by side, left aligned like all text."""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(t.px(12))
    for b in buttons:
        row.addWidget(b)
    if stretch:
        row.addStretch(1)
    return w
