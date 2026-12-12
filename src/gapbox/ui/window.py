"""The main window: the setup wizard until setup is done, then the side column and the pages."""
from __future__ import annotations

import ctypes
from pathlib import Path

from PySide6.QtCore import QParallelAnimationGroup, QPoint, QPropertyAnimation, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QButtonGroup, QGraphicsOpacityEffect, QHBoxLayout, QMainWindow,
                               QStackedWidget, QVBoxLayout, QWidget)

from gapbox import config as cfgmod
from gapbox import library, state
from gapbox.ui import tasks
from gapbox.ui import theme as t
from gapbox.ui.widgets import DotMark, FocusRing, NavItem, Sheet, Wordmark, label


class Context:
    """What every page shares: the data folder and the settings."""

    def __init__(self, data_dir: str | None = None):
        self.paths = cfgmod.resolve_paths(data_dir)
        self.cfg = cfgmod.load(self.paths)

    def save(self):
        cfgmod.save(self.paths, self.cfg)

    def set_data_dir(self, data_dir: str):
        """Point the default config at a new data folder (resolve_paths follows it) and load from there."""
        new = cfgmod.resolve_paths(data_dir)
        default = cfgmod.Paths(cfgmod.default_data_dir())
        if Path(new.data_dir).resolve() != Path(default.data_dir).resolve():
            pointer = cfgmod.load(default)
            pointer["data_dir"] = str(new.data_dir)
            cfgmod.save(default, pointer)
        new.data_dir.mkdir(parents=True, exist_ok=True)  # created without elevation, so the app can write to it later
        keep = {k: v for k, v in self.cfg.items() if k not in ("setup_stage", "iso_path")}
        self.paths = new
        self.cfg = cfgmod.load(new) | keep
        self.cfg["data_dir"] = str(new.data_dir)
        self.save()

    @property
    def setup_done(self) -> bool:
        return self.cfg.get("setup_stage") == "done"


def dark_frame(hwnd: int) -> None:
    """Give the Windows title bar the colors of the window."""
    try:
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)  # immersive dark mode
        void = ctypes.c_uint(0x00080607)  # COLORREF of Void
        ink = ctypes.c_uint(0x00F4F1F2)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(void), 4)  # caption color
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(ink), 4)  # caption text
    except (OSError, AttributeError):
        pass


class Window(QMainWindow):
    def __init__(self, ctx: Context, resume_setup: bool = False):
        super().__init__()
        from gapbox import __app_name__
        self.ctx = ctx
        self.setWindowTitle(__app_name__)
        icon = t.ASSET_DIR / "gapbox.ico"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.setMinimumSize(960, 640)
        self.ring = None
        self._closing = False
        self._shutting = False
        self._build(resume_setup)

    def _build(self, resume_setup=False):
        from gapbox.ui.pages.about import AboutPage
        from gapbox.ui.pages.library import LibraryPage
        from gapbox.ui.pages.play import PlayPage
        from gapbox.ui.pages.settings import SettingsPage
        from gapbox.ui.pages.setup import SetupWizard

        root = QStackedWidget()
        self.setCentralWidget(root)
        self.root = root

        self.wizard = SetupWizard(self.ctx)
        self.wizard.finished.connect(self.open_app)
        root.addWidget(self.wizard)

        shell = QWidget()
        shell.setObjectName("Shell")
        shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(shell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        nav = QWidget()
        nav.setObjectName("Nav")
        nav.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        nav.setFixedWidth(t.px(t.NAV_WIDTH))
        col = QVBoxLayout(nav)
        col.setContentsMargins(t.px(16), t.px(32), t.px(16), t.px(24))
        col.setSpacing(t.px(4))
        brand = Wordmark(24)
        brand.setContentsMargins(t.px(16), 0, 0, 0)
        col.addWidget(brand)
        col.addSpacing(t.px(40))

        self.stack = QStackedWidget()
        self.pages = {
            "library": LibraryPage(self.ctx),
            "play": PlayPage(self.ctx),
            "settings": SettingsPage(self.ctx),
            "about": AboutPage(self.ctx),
        }
        names = {"library": "Library", "play": "Play", "settings": "Settings", "about": "About"}
        self.nav_items = {}
        group = QButtonGroup(self)
        for key, page in self.pages.items():
            self.stack.addWidget(page)
            item = NavItem(names[key])
            item.clicked.connect(lambda _=False, k=key: self.show_page(k))
            group.addButton(item)
            self.nav_items[key] = item
            if key == "settings":
                col.addStretch(1)
            col.addWidget(item)
        version = label("", "mono", "faint")
        from gapbox import __version__
        version.setText(f"v{__version__}")
        version.setContentsMargins(t.px(16), t.px(12), 0, 0)
        col.addWidget(version)

        self.pages["library"].play_requested.connect(self.play)
        self.pages["settings"].setup_requested.connect(self.rerun_setup)
        self.pages["settings"].rebuild_requested.connect(self.rebuild)
        row.addWidget(nav)
        row.addWidget(self.stack, 1)
        root.addWidget(shell)
        self.shell = shell

        self.mascot = DotMark(shell)
        self.mascot.lower()

        if self.ctx.setup_done and not resume_setup:
            self.open_app(animate=False)
        else:
            root.setCurrentWidget(self.wizard)
            if resume_setup:
                self.wizard.resume()
        self.ring = FocusRing(self)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        side = round(min(self.width(), self.height()) * 0.42)
        self.mascot.setGeometry(self.width() - round(side * 0.82), self.height() - round(side * 0.86), side, side)
        self.mascot.lower()

    def showEvent(self, e):
        super().showEvent(e)
        if QApplication.platformName() == "windows":
            dark_frame(int(self.winId()))

    def open_app(self, animate=True):
        self.root.setCurrentWidget(self.shell)
        self.show_page("library", animate=animate)
        if library.runner_alive(self.ctx.paths):  # the sandbox kept running while the app was closed
            name = state.read_state(self.ctx.paths).get("game")
            game = next((g for g in library.games(self.ctx.cfg) if g["name"] == name), None)
            if game:
                self.play(game["id"])

    def rebuild(self):
        self.ctx.cfg["rebuild_base"] = True
        self.ctx.save()
        self.root.setCurrentWidget(self.wizard)
        self.wizard.start_job()

    def closeEvent(self, e):
        if self._closing or not library.runner_alive(self.ctx.paths):
            e.accept()
            return
        e.ignore()
        if self._shutting:
            return
        self._shutting = True
        sheet = Sheet(self, "Shutting down the sandbox",
                      "Gapbox closes when the sandbox has stopped. Your saves are kept.")
        sheet.show()

        def finish(_=None):
            sheet.close()
            self._closing = True
            self.close()

        tasks.run(library.shut_down, self.ctx.paths, on_done=finish, on_fail=finish)

    def rerun_setup(self):
        self.root.setCurrentWidget(self.wizard)
        self.wizard.goto("drive")

    def play(self, game_id: str):
        self.pages["play"].select(game_id)
        self.show_page("play")

    def show_page(self, key: str, animate: bool = True):
        page = self.pages[key]
        self.nav_items[key].setChecked(True)
        if hasattr(page, "refresh"):
            page.refresh()
        if self.stack.currentWidget() is page:
            return
        self.stack.setCurrentWidget(page)
        if animate:
            arrive(page)


def arrive(w: QWidget, offset: int = t.ARRIVE_OFFSET):
    effect = QGraphicsOpacityEffect(w)
    w.setGraphicsEffect(effect)
    group = QParallelAnimationGroup(w)
    fade = QPropertyAnimation(effect, b"opacity", group)
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    slide = QPropertyAnimation(w, b"pos", group)
    end = w.pos()
    slide.setStartValue(end + QPoint(0, t.px(offset)))
    slide.setEndValue(end)
    for a in (fade, slide):
        a.setDuration(t.PAGE)
        a.setEasingCurve(t.easing("out"))
        group.addAnimation(a)
    group.finished.connect(lambda: w.setGraphicsEffect(None))  # effects break native children such as the viewer
    group.start(QParallelAnimationGroup.DeletionPolicy.DeleteWhenStopped)
