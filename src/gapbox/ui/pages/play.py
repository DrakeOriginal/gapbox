"""Play: start and stop a game. One control row on top, the game edge to edge under it, a status line at the bottom.
The viewer gets this page's viewport handle (--host-hwnd) and draws into it."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from gapbox import config as cfgmod
from gapbox import library, state
from gapbox.ui import tasks
from gapbox.ui import theme as t
from gapbox.ui.widgets import Button, DotMark, ProgressLine, Sheet, label, set_tone

STEPS = ("Getting components", "Starting Windows", "Playing")
WM_HOSTCMD = 0x8003  # WM_APP + 3 to the viewer: wParam 1 fullscreen, 2 Ctrl+Alt+Del, 3 reread audio.txt
READY = "The sandbox is off. Your saves are kept in it."
_user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None


def viewer_window(host: int) -> int:
    """The viewer's window inside this page's viewport, 0 when there is none."""
    if not _user32 or not host:
        return 0
    _user32.FindWindowExW.restype = ctypes.c_void_p
    _user32.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    return _user32.FindWindowExW(host, None, "GapboxViewer", None) or 0


def client_size(w: QWidget) -> tuple[int, int]:
    """A native widget's size in screen pixels, which is what the sandbox's screen is measured in."""
    if _user32:
        r = wintypes.RECT()
        if _user32.GetClientRect(wintypes.HWND(int(w.winId())), ctypes.byref(r)) and r.right > 0 and r.bottom > 0:
            return r.right, r.bottom
    dpr = w.devicePixelRatioF()
    return round(w.width() * dpr), round(w.height() * dpr)


def post_viewer(host: int, wparam: int) -> None:
    h = viewer_window(host)
    if h:
        _user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        _user32.PostMessageW(h, WM_HOSTCMD, wparam, 0)


def read_pairs(path) -> dict:
    """A "name number" per line file such as stats.txt or audio.txt."""
    out = {}
    try:
        for line in path.read_text(encoding="ascii", errors="ignore").splitlines():
            k, _, v = line.partition(" ")
            if v.strip().lstrip("-").isdigit():
                out[k] = int(v)
    except OSError:
        pass
    return out


class Viewport(QWidget):
    """A real native child window the viewer attaches to; black with a centered note until a game runs."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setMinimumHeight(t.px(240))
        self.text = "The game is shown here"
        self.caption = ""
        self.alert = ""  # an error, in rust under the headline
        self.dots = DotMark(self, opacity=0.5)

    def resizeEvent(self, e):
        side = round(min(self.width(), self.height()) * 0.42)
        self.dots.setGeometry((self.width() - side) // 2, (self.height() - side) // 2 - t.px(40), side, side)
        super().resizeEvent(e)

    def update(self):
        self.dots.setVisible(bool(self.text))
        super().update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(t.SCREEN))
        if not self.text:
            return
        y = self.dots.geometry().bottom() + t.px(28)
        p.setFont(t.font("heading"))
        p.setPen(QColor(t.DIM))
        h = p.fontMetrics().height()
        p.drawText(0, y, self.width(), h, Qt.AlignmentFlag.AlignHCenter, self.text)
        if self.caption:
            p.setFont(t.font("caption"))
            p.setPen(QColor(t.FAINT))
            p.drawText(0, y + h + t.px(8), self.width(), t.px(24), Qt.AlignmentFlag.AlignHCenter, self.caption)
        if self.alert:
            p.setFont(t.font("body"))
            p.setPen(QColor(t.RUST))
            w = min(self.width() - t.px(64), t.px(640))
            p.drawText((self.width() - w) // 2, y + h + t.px(12), w, t.px(120),
                       int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.TextFlag.TextWordWrap), self.alert)


def bar(name: str) -> tuple[QWidget, QHBoxLayout]:
    w = QWidget()
    w.setObjectName(name)
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    row = QHBoxLayout(w)
    row.setSpacing(t.px(8))
    return w, row


class PlayPage(QWidget):
    changed = Signal()  # the status in the top bar changed
    shaped = Signal()   # the sandbox screen got a new size; the window takes its shape

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.kind, self.headline, self.stat_parts = "off", "Sandbox off", []
        self.game = None
        self.job = None
        self.task = None
        self.busy = False
        self.muted = not ctx.cfg.get("audio", True)
        self.volume = 100
        self.viewer_try = 0.0
        self.display = None  # (width, height) of the running sandbox's screen
        self.res_pending = False  # the size was changed while the sandbox ran; it applies at Restart

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        self.controls, row = bar("Controls")
        row.setContentsMargins(t.px(16), 0, t.px(16), 0)
        self.controls.setFixedHeight(t.px(t.BAR))
        self.picker = QComboBox()
        self.picker.setObjectName("Chip")
        self.picker.setMinimumWidth(t.px(200))
        self.picker.setMaximumWidth(t.px(340))
        self.picker.activated.connect(lambda i: self.select(self.picker.itemData(i)))
        row.addWidget(self.picker, 1)
        self.res = QComboBox()
        self.res.setObjectName("Chip")
        self.res.setToolTip("The screen size of Windows in the sandbox. Fit window has no black bars.")
        for value, text in cfgmod.RESOLUTIONS:
            self.res.addItem(text, value)
        self.res.activated.connect(lambda i: self.set_resolution(self.res.itemData(i)))
        row.addWidget(self.res)
        row.addSpacing(t.px(4))
        self.start_btn = Button("Start", primary=True, compact=True)
        self.start_btn.clicked.connect(self.start)
        self.restart_btn = Button("Restart", compact=True)
        self.restart_btn.clicked.connect(self.restart)
        self.stop_btn = Button("Stop", compact=True)
        self.stop_btn.clicked.connect(self.stop)
        self.fresh_btn = Button("Start fresh", compact=True)
        self.fresh_btn.clicked.connect(self.ask_fresh)
        for b in (self.start_btn, self.restart_btn, self.stop_btn, self.fresh_btn):
            row.addWidget(b)
        row.addStretch(1)
        self.mute_btn = Button("Mute", compact=True)
        self.mute_btn.clicked.connect(self.toggle_mute)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setObjectName("Chip")
        self.vol.setRange(0, 100)
        self.vol.setFixedWidth(t.px(120))
        self.vol.valueChanged.connect(self.set_volume)
        self.full_btn = Button("Fullscreen (F11)", compact=True)
        self.full_btn.clicked.connect(self.fullscreen)
        self.cad_btn = Button("Ctrl+Alt+Del", compact=True)
        self.cad_btn.clicked.connect(lambda: post_viewer(int(self.view.winId()), 2))
        row.addWidget(self.mute_btn)
        row.addSpacing(t.px(6))
        row.addWidget(self.vol)
        row.addSpacing(t.px(14))
        row.addWidget(self.full_btn)
        row.addWidget(self.cad_btn)
        col.addWidget(self.controls)

        self.line = ProgressLine()
        col.addWidget(self.line)
        self.view = Viewport()
        col.addWidget(self.view, 1)

        foot, frow = bar("Footer")
        frow.setContentsMargins(t.px(20), 0, t.px(20), 0)
        foot.setFixedHeight(t.px(36))
        self.status = label("", "small", "dim")
        frow.addWidget(self.status, 1)
        self.stats = label("", "mono", "faint")
        self.stats.hide()  # shown in the top bar; kept for the old name
        self.facts = label("", "mono", "faint")
        frow.addWidget(self.facts)
        col.addWidget(foot)
        self.step = label()  # the step now shows in the viewport and the top bar
        saved = read_pairs(ctx.paths.run / "audio.txt")
        self.volume = saved.get("volume", 100)
        if "mute" in saved:
            self.muted = bool(saved["mute"])
        self.vol.setValue(self.volume)
        self._paint_mute()

        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.poll)

    def select(self, gid: str):
        self.game = cfgmod.find_game(self.ctx.cfg, gid)
        self.refresh()

    def refresh(self):
        games = library.games(self.ctx.cfg)
        if not self.busy:
            gid = self.game["id"] if self.game else None
            self.game = next((g for g in games if g["id"] == gid), games[0] if games else None)
        g = self.game
        self.picker.clear()
        for x in games:
            self.picker.addItem(x["name"], x["id"])
        if not games:
            self.picker.addItem("No games yet", None)
        self.picker.setCurrentIndex(max(0, self.picker.findData(g["id"])) if g else 0)
        self.start_btn.setEnabled(g is not None)
        self.res.setCurrentIndex(max(0, self.res.findData(self.ctx.cfg.get("resolution", "auto"))))
        self.facts.setText(self._facts())
        self._fit()
        if not self.busy:
            self.poll()
        self.timer.start()

    def _facts(self) -> str:
        c = self.ctx.cfg
        mem = cfgmod.vm_memory_mb(c) / 1024
        res = str(c.get("resolution", "auto"))
        res = {"auto": "screen fits the window", "screen": "same resolution as this screen"}.get(
            res, res.replace("x", " x "))
        gpu = "shared graphics card" if c.get("gpu", "auto") != "off" else "software graphics"
        later = " (at Restart)" if self.res_pending else ""
        return f"{mem:g} GB memory, {cfgmod.vm_cpus(c)} processors, {res}{later}, {gpu}, no network"

    def _show(self, step: int | None, text: str, value=None, tone="dim", wait=False, idle=False):
        """idle: Windows is running, the game is not."""
        caption = "" if step is None else "The sandbox is running" if idle else f"Step {step + 1} of 3: {STEPS[step]}"
        self.step.setText(caption)
        self.view.alert = text if step is None and tone == "rust" else ""
        self.view.caption = f"Step {step + 1} of 3" if step in (0, 1) else ""
        if step is None:
            self.view.text = "Shutting down" if wait else "The game is shown here"
        elif step < 2:
            self.view.text = "Getting the game's components" if step == 0 else "Windows is starting"
        self.status.setText(text)
        set_tone(self.status, tone)
        self.line.set_value(value)
        running = step is not None
        self.start_btn.setVisible((not running or idle) and not wait)
        self.stop_btn.setVisible(running)
        self.restart_btn.setVisible(step == 2)
        self.fresh_btn.setVisible(step in (None, 2) and not wait)
        self.picker.setEnabled(not running or idle)
        for b in (self.full_btn, self.cad_btn):
            b.setEnabled(step == 2)
        if step is None:
            self.kind = "error" if tone == "rust" else "wait" if wait else "off"
            self.headline = {"error": "Stopped", "wait": "Shutting down", "off": "Sandbox off"}[self.kind]
        elif step == 2:
            self.kind, self.headline = "run", "Windows is ready" if idle else "Playing"
        else:
            self.kind, self.headline = "wait", STEPS[step]
        if step != 2:
            self.stat_parts = []
        self.view.update()
        self._fit()
        self.changed.emit()

    def summary(self) -> dict:
        """What the top bar shows: the state, the game and the live numbers."""
        game = self.game["name"] if self.game else ""
        return {"kind": self.kind, "text": self.headline, "game": game, "stats": self.stat_parts}

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        """The machine facts give way to the status note when the window is narrow."""
        need = sum(w.fontMetrics().horizontalAdvance(w.text()) for w in (self.status, self.facts)) + t.px(80)
        self.facts.setVisible(need < self.width())

    def set_resolution(self, value: str):
        if value == self.ctx.cfg.get("resolution", "auto"):
            return
        self.ctx.cfg["resolution"] = value
        self._save()
        self.res_pending = library.runner_alive(self.ctx.paths)
        self.facts.setText(self._facts())
        self._fit()

    def _save(self):
        try:
            self.ctx.save()
        except OSError:
            pass  # the size then applies from the next save; the start still works

    def _remember_size(self):
        """Fit window: the sandbox's screen gets the game area's exact size, so the picture fills it."""
        self.res_pending = False
        self.facts.setText(self._facts())
        if str(self.ctx.cfg.get("resolution", "auto")) == "auto":
            w, h = client_size(self.view)
            self.ctx.cfg["window_size"] = f"{w}x{h}"
            self._save()

    def shape(self) -> tuple[int, int] | None:
        """The running sandbox's screen size, which the window keeps its game area in."""
        return self.display if self.kind == "run" else None

    def fullscreen(self):
        post_viewer(int(self.view.winId()), 1)

    def _paint_mute(self):
        self.mute_btn.setText("Unmute" if self.muted else "Mute")
        self.mute_btn.update()

    def _write_audio(self):
        try:
            self.ctx.paths.run.mkdir(parents=True, exist_ok=True)
            (self.ctx.paths.run / "audio.txt").write_text(f"volume {self.volume}\nmute {int(self.muted)}\n",
                                                          encoding="ascii")
        except OSError:
            return
        post_viewer(int(self.view.winId()), 3)

    def toggle_mute(self):
        self.muted = not self.muted
        self._paint_mute()
        self._write_audio()

    def set_volume(self, v: int):
        self.volume = v
        self._write_audio()

    def start(self):
        if not self.game or self.busy:
            return
        self.busy = True
        self.timer.stop()
        self.muted = not self.ctx.cfg.get("audio", True)  # every start begins with the Sound setting
        self._paint_mute()
        self._write_audio()
        self._show(0, "Checking which components this game needs", None)
        if self.game.get("deps_done") and library.staged_for(self.ctx.paths, self.game):
            self._launch()
            return
        self.task = tasks.run(self._prepare, with_task=True, on_done=lambda _: self._prepared(),
                              on_fail=self._prepare_failed, on_progress=self._need_progress)

    def _prepare(self, task):
        return library.prepare(self.ctx.paths, self.ctx.cfg, self.game, task.report, task.cancel)

    def _need_progress(self, text, done, total):
        if total > 1e6:
            text = f"{text}, {done / 1e6:,.0f} of {total / 1e6:,.0f} MB"
        self._show(0, text, done / total if total else None)

    def _prepared(self):
        if self.task.cancel.is_set():
            self.busy = False
            self.refresh()
        else:
            self._launch()

    def _prepare_failed(self, err):
        if self.task.cancel.is_set():
            return self._prepared()
        # Only an administrator may write to this data folder, so an elevated child does the same work.
        if "denied" in err.lower() or "permission" in err.lower():
            try:
                self.job = library.start_job(self.ctx.paths, "deps", "--game", self.game["id"])
            except PermissionError as e:
                return self._failed(f"{e}. The game's components could not be installed.")
            self.timer.start()
            return
        self._failed(err)

    def _failed(self, text):
        self.busy = False
        self.job = None
        if not library.runner_alive(self.ctx.paths):
            self.timer.stop()  # the next poll would replace the message
        self._show(None, text, None, "rust")

    def _launch(self):
        self._show(1, "Starting Windows in the sandbox. This can take a minute.", None)
        self.view.text = "Windows is starting"
        self.view.update()
        self._remember_size()
        try:
            library.start(self.ctx.paths, self.game, int(self.view.winId()))
        except PermissionError as e:
            return self._failed(f"{e}. Gapbox needs administrator rights to start the sandbox.")
        self.busy = False
        self.viewer_try = time.monotonic()
        self.timer.start()

    def stop(self):
        if self.job is not None:
            library.cancel_file(self.ctx.paths, "deps").set()
        elif self.busy and self.task is not None:
            self.task.cancel.set()
        library.stop(self.ctx.paths)
        self._show(None, "Shutting down the sandbox. Your saves are kept.", None, wait=True)

    def restart(self):
        self._remember_size()
        library.restart(self.ctx.paths)
        self.viewer_try = time.monotonic()
        self._show(1, "Restarting Windows in the sandbox. Your saves are kept.", None)

    def ask_fresh(self):
        Sheet(self.window(), "Start fresh?",
              "This replaces the sandbox's Windows with a new one. On its first start, your Documents, Saved Games "
              "and AppData folders come back from the saves disk; anything else in the old Windows does not. The old "
              "disk is moved to the sessions folder in the data folder. Your games on this PC are not changed.",
              ok="Start fresh", cancel="Cancel", on_ok=self.wipe).show()

    def wipe(self):
        self._remember_size()
        self.busy = True
        self.timer.stop()
        self._show(1, "Moving the old Windows disk aside and starting a new one.", None, wait=True)
        self.view.text = "Windows is starting"
        self.view.update()

        def done(_=None):
            self.busy = False
            self.viewer_try = time.monotonic()
            self.timer.start()
            self.poll()

        tasks.run(library.wipe, self.ctx.paths, on_done=done, on_fail=lambda e: (done(), self._failed(e)))

    def poll(self):
        if self.job is not None:
            rep = library.read_job(self.ctx.paths, "deps")
            if rep:
                self._need_progress(rep.get("text", ""), float(rep.get("done") or 0), float(rep.get("total") or 0))
            if self.job.exit_code() is None:
                return
            self.job = None
            if rep.get("state") == "done":
                self.ctx.cfg = cfgmod.load(self.ctx.paths)
                self.game = cfgmod.find_game(self.ctx.cfg, self.game["id"])
                self._launch()
            else:
                self._failed(rep.get("text") or "The game's components could not be installed.")
            return
        if self.busy:
            return
        s = state.read_state(self.ctx.paths)
        phase, detail = s.get("phase"), s.get("detail", "")
        alive = library.runner_alive(self.ctx.paths)
        if alive and phase == "preparing":
            self._show(1, "Preparing the sandbox disk and the game's files.", None)
        elif alive and phase == "starting":
            self._show(1, "Starting the virtual machine.", None)
        elif alive and phase == "booting":
            self._show(1, "Starting Windows in the sandbox. This can take a minute.", None)
        elif alive and phase == "running":
            self._running(s, detail)
        elif alive and phase == "stopping":
            self._show(None, "Shutting down the sandbox. Your saves are kept.", None, wait=True)
            self.view.text = "Shutting down"
        elif phase == "error":
            self._show(None, detail or "The sandbox stopped because of an error. Settings has a button that opens "
                       "the logs.", None, "rust")
            self.view.text = "The game is shown here"
        else:
            self._show(None, READY if self.game else "Add a game to the library first.", None)
            self.view.text = "The game is shown here"
        self.view.update()

    def _running(self, s: dict, detail: str):
        gpu = s.get("gpu_error") or (detail if detail.lower().startswith("graphics card not attached") else "")
        ended = s.get("game_exit")
        idle = not s.get("game_running", not ended)
        note, tone = "The game is running. Your saves are kept when you stop.", "dim"
        if idle:
            note = f"{ended} Press Start to run it again or Stop to shut down the sandbox." if ended \
                else "Windows is ready. Press Start to run the game."
            tone = "rust" if ended and "has ended" not in ended else "dim"
        if gpu:
            note, tone = f"{gpu.rstrip('. ')}. The game runs on software graphics and will be slow.", "rust"
        self._show(2, note, None, tone, idle=idle)
        self.view.text = ""
        w, _, h = str(s.get("display", "")).partition("x")
        shape = (int(w), int(h)) if w.isdigit() and h.isdigit() and int(h) else None
        if shape != self.display:
            self.display = shape
            if shape:
                self.shaped.emit()
        host = int(self.view.winId())
        if not viewer_window(host) and time.monotonic() - self.viewer_try > 6:
            self.viewer_try = time.monotonic()
            library.show_viewer(self.ctx.paths, host)
        st = self.ctx.paths.run / "stats.txt"
        try:
            fresh = time.time() - st.stat().st_mtime < 5
        except OSError:
            fresh = False
        d = read_pairs(st) if fresh else {}
        if d:
            fps = d.get("game") or d.get("shown", 0)
            pads = d.get("pad", 0)
            pad = "no controller" if not pads else ("1 controller" if pads == 1 else f"{pads} controllers")
            self.stats.setText(f"{fps} fps, {pad}")
            parts = [f"{fps} fps", pad]
        else:
            self.stats.setText("")
            parts = []
        if parts != self.stat_parts:
            self.stat_parts = parts
            self.changed.emit()
