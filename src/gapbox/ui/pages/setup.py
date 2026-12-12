"""First-run setup. The work runs in a hidden elevated child (app.py --job setup) that reports through a job file;
closing the window does not stop it.
"""
from __future__ import annotations

import ctypes
import re
import shutil
import string
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QFileDialog, QHBoxLayout, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from gapbox import config as cfgmod
from gapbox import library
from gapbox.paths import default_data_dir
from gapbox.ui import tasks
from gapbox.ui import theme as t
from gapbox.ui.pages import button_row
from gapbox.ui.widgets import (Button, Card, DotMark, Field, InfoRow, Mark, Page, ProgressLine, Wordmark, label,
                               set_tone)
from setup import hyperv

NEED_GB = 40
STEPS = ("This PC", "Storage", "Hyper-V", "Done")  # step 3 is only shown when Hyper-V has to be turned on
CHECK_NAMES = {"os": "Windows", "virtualization": "Virtualization", "hyperv": "Hyper-V", "admin": "Administrator",
               "space": "Free space", "ram": "Memory", "gpu": "Graphics"}
STAGE_NAMES = {"checks": "This PC", "hyperv": "Hyper-V", "image": "Windows download", "base": "Windows install",
               "seal": "First start"}


def step_caption(n: int) -> str:
    return f"Step {n} of {len(STEPS)}: {STEPS[n - 1]}"


class Step(Page):
    def __init__(self, n: int, title: str, text: str = ""):
        super().__init__()
        self.body.addStretch(1)  # with each page's trailing stretch this centers the step in the pane
        self.caption = label(step_caption(n), "caption", "faint")
        self.title = label(title, "title", wrap=True)
        self.text = label(text, "body", "dim", wrap=True)
        self.body.addWidget(self.caption)
        self.gap(8)
        self.body.addWidget(self.title)
        self.body.addWidget(self.text)
        self.text.setVisible(bool(text))
        self.gap(16)


class DriveOption(QAbstractButton):
    def __init__(self, root: str, name: str, free_gb: float):
        super().__init__()
        self.root, self.name, self.free = root, name, free_gb
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setEnabled(free_gb >= NEED_GB)
        self.setFixedHeight(t.px(t.ROW))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.LIFT if on or (self.underMouse() and self.isEnabled()) else t.SLATE))
        p.drawRoundedRect(r, t.CORNER, t.CORNER)
        pad = t.px(16)
        main = QColor(t.INK if self.isEnabled() else t.FAINT)
        p.setFont(t.font("label"))
        p.setPen(main)
        p.drawText(r.adjusted(pad, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.root.rstrip("\\"))
        p.setFont(t.font("body"))
        p.setPen(QColor(t.DIM if self.isEnabled() else t.FAINT))
        p.drawText(r.adjusted(pad + t.px(56), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.name)
        p.setFont(t.font("numeral"))
        p.setPen(main if self.isEnabled() else QColor(t.FAINT))
        right = f"{self.free:,.0f} GB free" if self.isEnabled() else f"{self.free:,.0f} GB free, needs {NEED_GB}"
        p.drawText(r.adjusted(0, 0, -pad, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, right)


def local_drives() -> list[tuple[str, str, float]]:
    """Fixed local drives as (root, volume name, free GB)."""
    k = ctypes.windll.kernel32
    mask = k.GetLogicalDrives()
    out = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask >> i & 1:
            continue
        root = f"{letter}:\\"
        if k.GetDriveTypeW(root) != 3:  # DRIVE_FIXED
            continue
        buf = ctypes.create_unicode_buffer(261)
        k.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
        try:
            free = shutil.disk_usage(root).free / 1024 ** 3  # the same unit as setup.checks
        except OSError:
            continue
        out.append((root, buf.value or "Local disk", free))
    return out


def data_dir_for(root: str) -> str:
    system = str(default_data_dir())
    return system if system[:2].upper() == root[:2].upper() else str(Path(root) / "Gapbox")


class BrandPanel(QWidget):
    """The right half of the wizard. The mark as quiet brand art over one line of what Gapbox is, so the window
    reads as a composed two-pane layout instead of a column against empty space."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Brand")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        col = QVBoxLayout(self)
        col.setContentsMargins(t.px(56), t.px(56), t.px(56), t.px(56))
        col.setSpacing(0)
        col.addStretch(3)
        self.art = DotMark(opacity=0.85, dots=t.FAINT, density=30.0)
        self.art.setFixedSize(t.px(344), t.px(344))
        col.addWidget(self.art, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(t.px(44))
        tag = label("Windows games in a sandbox\nwith no network", "heading", "dim")
        tag.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        col.addWidget(tag)
        col.addStretch(4)


class SetupWizard(QWidget):
    finished = Signal()

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setObjectName("Wizard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.iso = ""
        self.checks: dict = {}
        self.job = None
        self._rate = None
        self._last = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        leftpane = QWidget()
        lcol = QVBoxLayout(leftpane)
        lcol.setContentsMargins(0, 0, 0, 0)
        lcol.setSpacing(0)
        self.top = QWidget()
        top = QHBoxLayout(self.top)
        top.addWidget(Wordmark(24))
        lcol.addWidget(self.top)
        self.stack = QStackedWidget()
        lcol.addWidget(self.stack, 1)
        self.progress = ProgressLine()
        lcol.addWidget(self.progress)
        outer.addWidget(leftpane, 46)
        self.brand = BrandPanel()
        outer.addWidget(self.brand, 54)

        self.steps = {}
        self._welcome()
        self._checks()
        self._drive()
        self._hyperv()
        self._work()
        self._done()
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._poll)
        self.goto("welcome")

    def resizeEvent(self, e):
        m = t.margin(round(self.width() * 0.46))  # the left pane's width, so the wordmark lines up with the pages
        self.top.layout().setContentsMargins(m, t.px(32), m, 0)
        super().resizeEvent(e)

    def _add(self, key, page):
        self.steps[key] = page
        self.stack.addWidget(page)
        return page

    def goto(self, key):
        self.stack.setCurrentWidget(self.steps[key])
        if key != "work":
            self.progress.set_value(None)
        if key == "checks":
            self.run_checks()
        if key == "drive":
            self.fill_drives(local_drives())

    def _welcome(self):
        p = self._add("welcome", Page())
        p.body.addStretch(1)
        p.body.addWidget(label("Set up Gapbox", "display", wrap=True))
        p.gap(8)
        p.body.addWidget(label("Gapbox runs Windows games in a virtual machine that has no network connection. Setup "
                               "downloads a Windows 11 evaluation from Microsoft, installs it on a virtual disk and "
                               "adds the drivers and runtimes that games need.", "body", "dim", wrap=True))
        p.gap(4)
        p.body.addWidget(label("Setup downloads about 5 GB and needs 40 GB of free space. If Hyper-V is off, "
                               "Windows restarts once.", "label", "faint", wrap=True))
        p.gap(32)
        go = Button("Start setup", primary=True)
        go.clicked.connect(lambda: self.goto("checks"))
        iso = Button("Use my own Windows ISO")
        iso.clicked.connect(self.pick_iso)
        p.body.addWidget(button_row(go, iso))
        self.iso_note = label("", "label", "faint", wrap=True)
        self.iso_note.hide()
        p.body.addWidget(self.iso_note)
        p.body.addStretch(2)

    def pick_iso(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose the Windows 11 evaluation ISO", "", "Disk image (*.iso)")
        if path:
            self.iso = path
            self.iso_note.setText(f"Setup will use {Path(path).name} instead of downloading Windows. It must be the "
                                  "same Windows 11 evaluation that Gapbox downloads.")
            self.iso_note.show()

    def _checks(self):
        p = self._add("checks", Step(1, "Checking this PC"))
        self.check_rows = {}
        card = Card()
        for cid, name in CHECK_NAMES.items():
            row = InfoRow(name, "")
            row.value.setProperty("role", "body")
            set_tone(row.value, "faint")
            self.check_rows[cid] = row
            card.add(row)
        p.body.addWidget(card)
        p.gap(16)
        self.check_note = label("", "body", "dim", wrap=True)
        p.body.addWidget(self.check_note)
        p.gap(16)
        back = Button("Back")
        back.clicked.connect(lambda: self.goto("welcome"))
        self.check_go = Button("Continue", primary=True)
        self.check_go.clicked.connect(lambda: self.goto("drive"))
        self.check_again = Button("Check again")
        self.check_again.clicked.connect(self.run_checks)
        p.body.addWidget(button_row(self.check_go, self.check_again, back))
        p.body.addStretch(1)

    def run_checks(self):
        for row in self.check_rows.values():
            row.set("Checking", "faint")
        self.check_note.setText("")
        self.check_go.setEnabled(False)
        self.progress.set_value(None)
        from setup.checks import run_checks
        tasks.run(run_checks, str(self.ctx.paths.data_dir), on_done=self.show_checks,
                  on_fail=lambda e: self.check_note.setText(f"The checks could not run: {e}"))

    def show_checks(self, res: dict):
        self.checks = res
        for c in res.get("checks", []):
            row = self.check_rows.get(c["id"])
            if row:
                row.set(c["text"], {"pass": "dim", "warn": "", "fail": "rust"}[c["level"]])
        failed = [c["id"] for c in res.get("checks", []) if c["level"] == "fail"]
        bad = [cid for cid in failed if cid != "space"]  # the next step offers the other drives
        hyperv_off = res.get("hyperv", {}).get("level") not in (None, "pass")
        if bad:
            self.check_note.setText("Gapbox cannot run on this PC until the problems marked above are fixed.")
            set_tone(self.check_note, "rust")
        else:
            self.check_note.setText("This PC can run Gapbox."
                                    + (" Choose a drive with more space in the next step." if failed else "")
                                    + (" Setup turns on Hyper-V in a later step." if hyperv_off else ""))
            set_tone(self.check_note, "dim")
        self.check_go.setEnabled(not bad)
        self.check_again.setVisible(bool(failed))
        if self.stack.currentWidget() is self.steps["checks"]:
            (self.check_again if bad else self.check_go).setFocus()

    def _drive(self):
        p = self._add("drive", Step(2, "Where should Gapbox keep its files?",
                                    "Gapbox stores the Windows download and the virtual machine's disks here. The drive needs "
                                    f"{NEED_GB}\u00a0GB of free space. Use an M.2 SSD or a SATA SSD: on a mechanical hard "
                                    "drive games are extremely slow."))
        self.drive_box = QVBoxLayout()
        self.drive_box.setSpacing(t.px(8))
        p.body.addLayout(self.drive_box)
        p.gap(8)
        self.drive_note = label("", "label", "faint", wrap=True)
        p.body.addWidget(self.drive_note)
        p.gap(16)
        sizebox = QWidget()
        sizebox.setFixedWidth(t.px(300))
        srow = QHBoxLayout(sizebox)
        srow.setContentsMargins(0, 0, 0, 0)
        srow.setSpacing(t.px(16))
        self.size = QSlider(Qt.Orientation.Horizontal)
        self.size.setRange(cfgmod.MIN_DISK_GB, cfgmod.MIN_DISK_GB)
        self.size_value = label("", "numeral")
        self.size_value.setMinimumWidth(t.px(72))
        self.size.valueChanged.connect(lambda v: self.size_value.setText(f"{v} GB"))
        srow.addWidget(self.size)
        srow.addWidget(self.size_value)
        p.body.addWidget(Field("Sandbox disk size", sizebox,
                               "The most space Windows and your games can take in the sandbox. It grows only as it "
                               "fills, up to this. Change it later with Rebuild Windows."))
        p.gap(8)
        self.defender = QCheckBox()
        p.body.addWidget(Field("Exclude this folder from Defender scans", self.defender,
                               "Games load faster, but Defender no longer scans the files in this folder."))
        p.gap(16)
        back = Button("Back")
        back.clicked.connect(lambda: self.goto("checks"))
        self.drive_go = Button("Continue", primary=True)
        self.drive_go.clicked.connect(self.drive_chosen)
        p.body.addWidget(button_row(self.drive_go, back))
        p.body.addStretch(1)

    def fill_drives(self, drives):
        while self.drive_box.count():
            w = self.drive_box.takeAt(0).widget()
            if w:
                w.setParent(None)  # deleteLater alone leaves it visible until the event loop runs
                w.deleteLater()
        self.drive_options = []
        best = max((d for d in drives if d[2] >= NEED_GB), key=lambda d: d[2], default=None)
        for root, name, free in drives:
            opt = DriveOption(root, name, free)
            opt.toggled.connect(self._drive_note)
            self.drive_box.addWidget(opt)
            self.drive_options.append(opt)
            if best and root == best[0]:
                opt.setChecked(True)
        self.drive_go.setEnabled(best is not None)
        self.defender.setChecked(bool(self.ctx.cfg.get("defender_exclude")))
        self._drive_note()
        self.size.setValue(max(cfgmod.MIN_DISK_GB, min(self.size.maximum(), cfgmod.disk_gb(self.ctx.cfg))))
        if best is None:
            self.drive_note.setText(f"No drive has {NEED_GB} GB free. Free up space, then go back and continue again.")
        else:
            self.drive_go.setFocus()

    def chosen_root(self) -> str:
        return next((o.root for o in getattr(self, "drive_options", []) if o.isChecked()), "")

    def _drive_note(self, *_):
        opt = next((o for o in getattr(self, "drive_options", []) if o.isChecked()), None)
        if opt:
            self.drive_note.setText(f"Folder: {data_dir_for(opt.root)}")
            self.size.setRange(cfgmod.MIN_DISK_GB, max(cfgmod.MIN_DISK_GB, int(opt.free)))

    def drive_chosen(self):
        root = self.chosen_root()
        if not root:
            return
        self.ctx.cfg["defender_exclude"] = self.defender.isChecked()
        self.ctx.cfg["disk_gb"] = self.size.value()
        self.ctx.set_data_dir(data_dir_for(root))
        if self.checks.get("hyperv", {}).get("level", "pass") != "pass":
            self.show_hyperv(restart=False)
        else:
            self.start_job()

    def _hyperv(self):
        p = self._add("hyperv", Step(3, "Turn on Hyper-V"))
        self.hv_text = p.text
        self.hv_title = p.title
        p.text.show()
        back = Button("Back")
        back.clicked.connect(lambda: self.goto("drive"))
        self.hv_go = Button("Turn on Hyper-V", primary=True)
        self.hv_go.clicked.connect(self._hv_go)
        self.hv_later = Button("Restart later")
        self.hv_later.clicked.connect(lambda: self.window().close())
        self.hv_back = back
        p.gap(16)
        p.body.addWidget(button_row(self.hv_go, self.hv_later, back))
        p.body.addStretch(1)
        self._hv_restart = False

    def show_hyperv(self, restart: bool):
        self._hv_restart = restart
        if restart:
            self.hv_title.setText("Restart Windows")
            self.hv_text.setText("Hyper-V is on. Windows has to restart before Gapbox can use it, so save your work "
                                 "first. Setup continues after you sign in again.")
            self.hv_go.setText("Restart now")
        else:
            self.hv_title.setText("Turn on Hyper-V")
            self.hv_text.setText("Gapbox needs Hyper-V, the part of Windows that runs virtual machines. Windows asks "
                                 "for administrator permission first and has to restart afterwards.")
            self.hv_go.setText("Turn on Hyper-V")
        self.hv_later.setVisible(restart)
        self.hv_back.setVisible(not restart)
        self.hv_go.updateGeometry()
        self.goto("hyperv")

    def _hv_go(self):
        if not self._hv_restart:
            self.start_job()
            return
        subprocess.Popen(["shutdown", "/r", "/t", "0"], creationflags=0x08000000)

    def _work(self):
        p = self._add("work", Page(max_width=4096))  # full width, so the block is centered in the window
        p.body.addStretch(3)
        self.work_caption = label("", "caption", "faint")
        self.work_caption.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.work_mark = Mark(72)
        self.work_text = label("Starting setup", "body", "dim", wrap=True)
        self.work_text.setMaximumWidth(t.px(t.CONTENT_MAX))
        self.work_count = label("", "numeral")
        self.work_extra = label("", "label", "faint")
        for w in (self.work_text, self.work_count, self.work_extra):
            w.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        p.body.addWidget(self.work_mark, 0, Qt.AlignmentFlag.AlignHCenter)
        p.gap(24)
        p.body.addWidget(self.work_caption)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.work_text, 100)
        row.addStretch(1)
        p.body.addLayout(row)
        p.body.addWidget(self.work_count)
        p.body.addWidget(self.work_extra)
        p.gap(32)
        self.work_cancel = Button("Stop setup")
        self.work_cancel.clicked.connect(self.cancel_job)
        self.work_retry = Button("Try again", primary=True)
        self.work_retry.clicked.connect(self.start_job)
        self.work_back = Button("Back")
        self.work_back.clicked.connect(lambda: self.goto("drive"))
        p.body.addWidget(button_row(self.work_retry, self.work_cancel, self.work_back, stretch=False), 0,
                         Qt.AlignmentFlag.AlignHCenter)
        p.body.addStretch(4)
        self.work_retry.hide()
        self.work_back.hide()

    def resume(self):
        self.start_job()

    def start_job(self):
        self.goto("work")
        self._error(None)
        self.work_text.setText("Waiting for administrator permission")
        self.work_count.setText("")
        self.work_extra.setText("")
        self._rate, self._last = None, None
        self.stopping = False
        try:
            self.job = library.start_job(self.ctx.paths, "setup", *(["--iso", self.iso] if self.iso else []))
        except PermissionError as e:
            self._error(f"{e}. Setup needs administrator rights to turn on Hyper-V and install Windows on "
                        "the virtual disk.")
            return
        self.work_text.setText("Starting setup")
        self.timer.start()

    def cancel_job(self):
        if self.job is not None:
            library.cancel_file(self.ctx.paths, "setup").set()
            self.stopping = True
            self.work_text.setText("Stopping after the current step")
        else:
            self.goto("drive")

    def _poll(self):
        rep = library.read_job(self.ctx.paths, "setup")
        code = self.job.exit_code() if self.job else 1
        if rep:
            self.show_report(rep)
        if code is None:
            return
        self.timer.stop()
        self.job = None
        st = rep.get("state")
        if st == "done":
            self.ctx.cfg = cfgmod.load(self.ctx.paths)
            self.goto("done")
        elif st == "restart":
            # Setup may have run under another administrator's account; this one has to carry on after sign-in.
            hyperv.set_resume()
            self.show_hyperv(restart=True)
        elif st == "cancelled":
            self._error("Setup stopped. Finished parts do not run again.", retry="Continue setup")
        elif st != "error":
            self._error("Setup ended unexpectedly. Try again to continue from the last finished part.")

    def show_report(self, rep: dict):
        stage, text = rep.get("stage", ""), rep.get("text", "")
        done, total = float(rep.get("done") or 0), float(rep.get("total") or 0)
        order = ("checks", "hyperv", "image", "base", "seal")
        n = order.index(stage) + 1 if stage in order else 0
        self.work_caption.setText(f"Part {n} of {len(order)}: {STAGE_NAMES.get(stage, stage)}" if n else "")
        if rep.get("state") == "error":
            self._error(text + (f" {rep['hint']}" if rep.get("hint") else ""))
            return
        if stage == "image" and text.startswith("Downloading"):
            self.work_text.setText(f"Downloading Windows 11 from Microsoft, {done / 1e9:.1f} of {total / 1e9:.1f} GB")
            speed = re.search(r"\(([^)]*?/s)\)", text)
            left = self._eta(done, total, rep.get("ts", time.time()))
            self.work_count.setText(", ".join(x for x in (speed.group(1) if speed else "", left) if x))
            self.work_extra.setText("If the download is interrupted, it continues where it stopped.")
        else:
            self.work_text.setText(text)
            self.work_count.setText(f"{done / total * 100:.0f}%" if total > 1 else "")
            self.work_extra.setText({"base": "This part can take a while.",
                                     "seal": "Windows starts for the first time, without a network."}.get(stage, ""))
        if self.stopping:
            self.work_text.setText("Stopping after the current step")
        self.progress.set_value(done / total if total > 0 else None)

    def _eta(self, done, total, ts) -> str:
        if self._last:
            d0, t0 = self._last
            if ts > t0 and done >= d0:
                r = (done - d0) / (ts - t0)
                self._rate = r if self._rate is None else self._rate * 0.85 + r * 0.15
        self._last = (done, ts)
        if not self._rate:
            return ""
        mins = (total - done) / self._rate / 60
        return "under a minute left" if mins < 1 else f"about {mins:.0f} min left"

    def _error(self, text, retry="Try again"):
        failed = text is not None
        if failed:
            self.goto("work")
            self.work_text.setText(text)
            set_tone(self.work_text, "rust")
            self.work_count.setText("")
            self.work_extra.setText("")
            self.work_retry.setText(retry)
        else:
            set_tone(self.work_text, "dim")
        self.work_retry.setVisible(failed)
        self.work_back.setVisible(failed)
        self.work_cancel.setVisible(not failed)
        if failed:
            self.work_retry.setFocus()

    def _done(self):
        p = self._add("done", Page())
        p.body.addStretch(1)
        p.body.addWidget(label(step_caption(4), "caption", "faint"))
        p.gap(8)
        p.body.addWidget(label("Setup is complete", "display", wrap=True))
        p.gap(8)
        p.body.addWidget(label("Next, add the folder of an installed game to the library. When you play it, Gapbox "
                               "fetches the components it needs and shows the game in this window.", "body", "dim",
                               wrap=True))
        p.gap(32)
        go = Button("Open library", primary=True)
        go.clicked.connect(self.finished.emit)
        p.body.addWidget(button_row(go))
        p.body.addStretch(2)
