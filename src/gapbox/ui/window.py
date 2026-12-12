"""The main window: the setup wizard until setup is done, then one emulator-like window: a top bar with the
sandbox status and the tabs, and the pages under it. Play is the home page: controls on top, the game edge to edge."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from html import escape
from pathlib import Path

from PySide6.QtCore import QParallelAnimationGroup, QPoint, QPropertyAnimation, Qt
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QGraphicsOpacityEffect, QHBoxLayout, QMainWindow,
                               QStackedWidget, QVBoxLayout, QWidget)

from gapbox import config as cfgmod
from gapbox import library, state
from gapbox.ui import tasks
from gapbox.ui import theme as t
from gapbox.ui.widgets import DotMark, FocusRing, Mark, NavItem, Sheet, StatusDot, label

WM_SIZING = 0x0214
_user32 = ctypes.WinDLL("user32", use_last_error=True) if hasattr(ctypes, "WinDLL") else None
if _user32:
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
DOT = {"off": (t.FAINT, False), "wait": (t.WAIT, True), "run": (t.GO, False), "error": (t.RUST, False)}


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


def dark_frame(hwnd: int, caption: str = t.VOID) -> None:
    """Give the Windows title bar the colors of the window; caption is the color right under it."""
    try:
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)  # immersive dark mode
        rgb = int(caption.lstrip("#"), 16)
        bg = ctypes.c_uint((rgb & 0xFF) << 16 | (rgb & 0xFF00) | rgb >> 16)  # COLORREF is 0x00BBGGRR
        ink = ctypes.c_uint(0x00F4F1F2)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(bg), 4)  # caption color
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
        col = QVBoxLayout(shell)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("TopBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar.setFixedHeight(t.px(t.BAR))
        row = QHBoxLayout(bar)
        row.setContentsMargins(t.px(20), 0, t.px(12), 0)
        row.setSpacing(0)
        row.addWidget(Mark(22))
        row.addSpacing(t.px(10))
        name = label("Gapbox", "label")
        row.addWidget(name)
        row.addSpacing(t.px(18))
        rule = QWidget()
        rule.setObjectName("Rule")
        rule.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rule.setFixedSize(1, t.px(20))
        row.addWidget(rule)
        row.addSpacing(t.px(12))
        self.dot = StatusDot()
        row.addWidget(self.dot)
        row.addSpacing(t.px(6))
        self.status = label("", "label")
        self.status.setTextFormat(Qt.TextFormat.RichText)
        row.addWidget(self.status, 1)

        self.stack = QStackedWidget()
        self.pages = {
            "play": PlayPage(self.ctx),
            "library": LibraryPage(self.ctx),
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
            row.addWidget(item)

        self.pages["play"].changed.connect(self.show_status)
        self.pages["play"].shaped.connect(self.fit_shape)
        self.pages["library"].play_requested.connect(self.play)
        self.pages["settings"].setup_requested.connect(self.rerun_setup)
        self.pages["settings"].rebuild_requested.connect(self.rebuild)
        col.addWidget(bar)
        col.addWidget(self.stack, 1)
        root.addWidget(shell)
        self.shell = shell
        full = QShortcut(QKeySequence("F11"), shell)
        full.activated.connect(self.pages["play"].fullscreen)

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

    def _shape(self):
        """The sandbox screen size while the game area should keep its shape, else None."""
        play, stack = getattr(self, "pages", {}).get("play"), getattr(self, "stack", None)
        if play is None or stack is None or stack.currentWidget() is not play or self.isFullScreen():
            return None
        return play.shape()

    def fit_shape(self):
        """Size the window once so the game area has the sandbox screen's shape: no black bars."""
        from gapbox.ui.pages.play import client_size
        shape = self._shape()
        if not shape or self.isMaximized():
            return
        gw, gh = shape
        vw, vh = client_size(self.pages["play"].view)
        if not vw or not vh or abs(vw * gh - vh * gw) <= max(gw, gh):
            return
        dpr = self.devicePixelRatioF()
        cw, ch = self.width() - vw / dpr, self.height() - vh / dpr
        view_w, view_h = vw / dpr, vw / dpr * gh / gw
        room = self.screen().availableGeometry().height() - (self.frameGeometry().height() - self.height())
        if ch + view_h > room:
            view_h = room - ch
            view_w = view_h * gw / gh
        self.resize(round(cw + view_w), round(ch + view_h))

    def nativeEvent(self, kind, message):
        if kind == b"windows_generic_MSG" and _user32:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_SIZING:
                self._keep_shape(msg.wParam, msg.lParam)
        return super().nativeEvent(kind, message)

    def _keep_shape(self, edge: int, lparam: int):
        """While the edge is dragged, the window follows the game picture's shape."""
        from gapbox.ui.pages.play import client_size
        shape = self._shape()
        if not shape:
            return
        gw, gh = shape
        vw, vh = client_size(self.pages["play"].view)
        win = wintypes.RECT()
        if not vw or not _user32.GetWindowRect(wintypes.HWND(int(self.winId())), ctypes.byref(win)):
            return
        cw, ch = (win.right - win.left) - vw, (win.bottom - win.top) - vh
        r = wintypes.RECT.from_address(lparam)
        if edge in (3, 6):  # top or bottom edge: the width follows
            r.right = r.left + cw + round(max(1, r.bottom - r.top - ch) * gw / gh)
            return
        h = ch + round(max(1, r.right - r.left - cw) * gh / gw)
        if edge in (4, 5):  # a top corner moves the top
            r.top = r.bottom - h
        else:
            r.bottom = r.top + h

    def showEvent(self, e):
        super().showEvent(e)
        self._frame()

    def _frame(self):
        """The title bar takes the top bar's color in the app and the page color in the wizard."""
        if QApplication.platformName() == "windows" and self.isVisible():
            dark_frame(int(self.winId()), t.NIGHT if self.root.currentWidget() is self.shell else t.VOID)

    def show_status(self):
        s = self.pages["play"].summary()
        color, pulse = DOT[s["kind"]]
        self.dot.set(color, pulse)
        sep = f'<span style="color:{t.FAINT}; font-weight:400">&nbsp;&nbsp;·&nbsp;&nbsp;</span>'
        parts = [f'<span style="color:{t.INK}">{s["text"]}</span>']
        if s["game"]:
            parts.append(f'<span style="color:{t.DIM}; font-weight:400">{escape(s["game"])}</span>')
        for x in s["stats"]:
            parts.append(f'<span style="color:{t.DIM}; font-weight:400">{x}</span>')
        self.status.setText(sep.join(parts))

    def open_app(self, animate=True):
        self.root.setCurrentWidget(self.shell)
        self._frame()
        self.show_page("play" if library.games(self.ctx.cfg) else "library", animate=animate)
        self.show_status()
        if library.runner_alive(self.ctx.paths):  # the sandbox kept running while the app was closed
            name = state.read_state(self.ctx.paths).get("game")
            game = next((g for g in library.games(self.ctx.cfg) if g["name"] == name), None)
            if game:
                self.play(game["id"])

    def rebuild(self):
        self.ctx.cfg["rebuild_base"] = True
        self.ctx.save()
        self.root.setCurrentWidget(self.wizard)
        self._frame()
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
        self._frame()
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
        if key == "play":
            self.fit_shape()
        if animate and key != "play":  # the game picture is a native window; it appears at once, like a screen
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
