"""About: version, what Gapbox does in two lines, and the licenses of everything it ships or downloads."""
from __future__ import annotations

import os
import webbrowser

from PySide6.QtWidgets import QHBoxLayout, QWidget

from gapbox import __version__
from gapbox.paths import app_dir
from gapbox.ui import theme as t
from gapbox.ui.pages import button_row
from gapbox.ui.widgets import Button, Page, Wordmark, label

PROJECT = "https://github.com/drakeoriginal/gapbox"
LICENSES = (
    ("Python 3.12", "PSF License 2.0"),
    ("Qt 6 and PySide6", "LGPL-3.0"),
    ("IBM Plex Sans and Mono", "SIL Open Font License 1.1"),
    ("DotGothic16", "SIL Open Font License 1.1"),
    ("ViGEmBus", "BSD-3-Clause"),
    ("Virtual Display Driver", "MIT"),
    ("Virtual Audio Driver", "MIT"),
    ("Windows 11 Enterprise evaluation", "Microsoft evaluation license"),
)


class AboutPage(Page):
    def __init__(self, ctx):
        super().__init__(top=40, center=True)
        self.ctx = ctx
        self.body.addWidget(Wordmark(44))
        self.body.addWidget(label(f"Version {__version__}", "mono", "faint"))
        self.gap(8)
        self.body.addWidget(label("Gapbox runs Windows games in a virtual machine that has no network connection.",
                                  "body", "dim", wrap=True))
        self.gap(16)
        self.body.addWidget(label("Licenses", "caption", "faint"))
        for name, lic in LICENSES:
            row = QWidget()
            r = QHBoxLayout(row)
            r.setContentsMargins(0, 0, 0, 0)
            r.addWidget(label(name, "body"), 1)
            r.addWidget(label(lic, "label", "dim"))
            row.setFixedHeight(t.px(36))
            self.body.addWidget(row)
        self.gap(16)
        notices = Button("Open license file")
        notices.clicked.connect(self.open_notices)
        project = Button("Project page")
        project.clicked.connect(lambda: webbrowser.open(PROJECT))
        self.body.addWidget(button_row(notices, project))
        self.body.addStretch(1)

    def open_notices(self):
        for base in (app_dir(), app_dir().parent, app_dir().parent.parent):
            f = base / "THIRD-PARTY-NOTICES.md"
            if f.exists():
                os.startfile(f)
                return
