"""Settings of the sandbox and the data folder."""
from __future__ import annotations

import os
import shutil

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QScrollArea, QSlider, QVBoxLayout, QWidget

from gapbox import config as cfgmod
from gapbox import library
from gapbox.ui import theme as t
from gapbox.ui.pages import button_row
from gapbox.ui.widgets import Button, Field, Page, Sheet, label, set_tone

RESOLUTIONS = (("auto", "Same as this screen"), ("1280x720", "1280 x 720"), ("1920x1080", "1920 x 1080"),
               ("2560x1440", "2560 x 1440"), ("3840x2160", "3840 x 2160"))
HERTZ = (("auto", "Same as this screen"), (60, "60 Hz"), (75, "75 Hz"), (120, "120 Hz"), (144, "144 Hz"),
         (165, "165 Hz"), (240, "240 Hz"), (360, "360 Hz"))
CONTROL_W = 280


def combo(items, current) -> QComboBox:
    box = QComboBox()
    box.setFixedWidth(t.px(CONTROL_W))
    for value, text in items:
        box.addItem(text, value)
    i = box.findData(current)
    box.setCurrentIndex(max(0, i))
    return box


class SettingsPage(Page):
    setup_requested = Signal()
    rebuild_requested = Signal()

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.body.addWidget(label("Settings", "title"))
        self.gap(8)

        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, t.px(16), 0)
        col.setSpacing(t.px(8))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(inner)
        self.body.addWidget(scroll, 1)

        def section(name):
            col.addSpacing(t.px(16))
            col.addWidget(label(name, "caption", "faint"))

        section("Sandbox")
        host = cfgmod.host_memory_mb()
        top = max(2048, min(cfgmod.MAX_VM_MEMORY_MB, host - 2048) // 256 * 256)
        mem = QWidget()
        mrow = QHBoxLayout(mem)
        mrow.setContentsMargins(0, 0, 0, 0)
        mrow.setSpacing(t.px(16))
        self.memory = QSlider(Qt.Orientation.Horizontal)
        self.memory.setRange(2048 // 256, top // 256)
        mem.setFixedWidth(t.px(CONTROL_W))
        self.mem_value = label("", "numeral")
        self.mem_value.setMinimumWidth(t.px(56))
        self.memory.valueChanged.connect(lambda v: self.mem_value.setText(f"{v * 256 / 1024:g} GB"))
        mrow.addWidget(self.memory)
        mrow.addWidget(self.mem_value)
        col.addWidget(Field("Memory", mem, f"Used while the sandbox runs. This PC has {host / 1024:.0f} GB."))
        cpus = os.cpu_count() or 4
        self.cpus = combo([(n, f"{n} processors") for n in range(2, cpus + 1)], cfgmod.vm_cpus(ctx.cfg))
        col.addWidget(Field("Processors", self.cpus, "Leave at least two for this PC."))
        self.res = combo(RESOLUTIONS, ctx.cfg.get("resolution", "auto"))
        col.addWidget(Field("Resolution", self.res, "The screen size that games see."))
        self.hz = combo(HERTZ, ctx.cfg.get("refresh_hz", "auto"))
        col.addWidget(Field("Refresh rate", self.hz, "The highest frame rate a game can show."))
        self.gpu = combo((("auto", "Share the graphics card"), ("off", "Software only")), ctx.cfg.get("gpu", "auto"))
        col.addWidget(Field("Graphics", self.gpu, "Software only is slow. Try it if a game shows a black screen."))

        section("Input and sound")
        self.controller = QCheckBox()
        col.addWidget(Field("Controller", self.controller, "Let games use the controllers connected to this PC."))
        self.audio = QCheckBox()
        col.addWidget(Field("Sound", self.audio, "Play the sound of games. The Play page has a mute button."))

        section("Windows")
        self.days = label("", "numeral")
        col.addWidget(Field("Windows evaluation", self.days,
                            "The sandbox uses a 90-day evaluation of Windows. Rebuild Windows before it runs out."))
        self.rebuild_btn = Button("Rebuild Windows")
        self.rebuild_btn.clicked.connect(self.ask_rebuild)
        col.addWidget(button_row(self.rebuild_btn))
        self.rebuild_note = label("Rebuilding keeps your saves.", "label", "faint", wrap=True)
        col.addWidget(self.rebuild_note)

        section("Storage")
        data_root = os.path.splitdrive(str(ctx.cfg.get("data_dir") or ctx.paths.data_dir))[0] + os.sep
        try:
            free_gb = shutil.disk_usage(data_root).free / 1024 ** 3
        except OSError:
            free_gb = cfgmod.DEFAULT_DISK_GB
        disk = QWidget()
        drow = QHBoxLayout(disk)
        drow.setContentsMargins(0, 0, 0, 0)
        drow.setSpacing(t.px(16))
        self.disk = QSlider(Qt.Orientation.Horizontal)
        self.disk.setRange(cfgmod.MIN_DISK_GB, max(cfgmod.MIN_DISK_GB, int(free_gb)))
        disk.setFixedWidth(t.px(CONTROL_W))
        self.disk_value = label("", "numeral")
        self.disk_value.setMinimumWidth(t.px(72))
        self.disk.valueChanged.connect(lambda v: self.disk_value.setText(f"{v} GB"))
        drow.addWidget(self.disk)
        drow.addWidget(self.disk_value)
        col.addWidget(Field("Sandbox disk size", disk,
                            "The most space Windows and games can take in the sandbox; it grows only as it fills. "
                            "Takes effect on Rebuild Windows. Use an M.2 or SATA SSD: on a hard drive games are "
                            "extremely slow."))
        self.folder = label("", "mono", "dim")
        col.addWidget(Field("Data folder", self.folder))
        open_btn = Button("Open folder")
        open_btn.clicked.connect(self.open_folder)
        logs_btn = Button("Open logs")
        logs_btn.clicked.connect(self.open_logs)
        move = Button("Move to another drive")
        move.clicked.connect(self.setup_requested.emit)
        col.addWidget(button_row(open_btn, logs_btn, move))
        col.addStretch(1)

        self.gap(8)
        save = Button("Save", primary=True)
        save.clicked.connect(self.save)
        self.note = label("Changes apply the next time the sandbox starts.", "label", "faint")
        row = button_row(save)
        row.layout().insertWidget(1, self.note, 0, Qt.AlignmentFlag.AlignVCenter)
        self.body.addWidget(row)
        self.refresh()

    def refresh(self):
        c = self.ctx.cfg
        self.memory.setValue(cfgmod.vm_memory_mb(c) // 256)
        self.disk.setValue(cfgmod.disk_gb(c))
        self.disk_value.setText(f"{self.disk.value()} GB")
        self.disk_shown = self.disk.value()
        self.shown = (self.memory.value(), cfgmod.vm_cpus(c))
        self.mem_value.setText(f"{self.memory.value() * 256 / 1024:g} GB")
        self.cpus.setCurrentIndex(max(0, self.cpus.findData(cfgmod.vm_cpus(c))))
        self.res.setCurrentIndex(max(0, self.res.findData(c.get("resolution", "auto"))))
        self.gpu.setCurrentIndex(max(0, self.gpu.findData(c.get("gpu", "auto"))))
        hz = c.get("refresh_hz", "auto")
        self.hz.setCurrentIndex(max(0, self.hz.findData(int(hz) if str(hz).isdigit() else "auto")))
        left = library.base_days_left(self.ctx.paths)
        self.days.setText("Not installed" if left is None else f"{left} days left" if left != 1 else "1 day left")
        set_tone(self.days, "rust" if left is not None and left <= 10 else "")
        self.rebuild_note.setText("Rebuilding keeps your saves.")
        self.controller.setChecked(bool(c.get("controller", True)))
        self.audio.setChecked(bool(c.get("audio", True)))
        self.folder.setText(str(c.get("data_dir") or self.ctx.paths.data_dir))
        self.note.setText("Changes apply the next time the sandbox starts.")

    def save(self):
        c = self.ctx.cfg
        c.update(resolution=self.res.currentData(), refresh_hz=self.hz.currentData(), gpu=self.gpu.currentData(),
                 controller=self.controller.isChecked(), audio=self.audio.isChecked())
        # Values that were not touched stay automatic.
        if self.memory.value() != self.shown[0]:
            c["vm_memory_mb"] = self.memory.value() * 256
        if self.cpus.currentData() != self.shown[1]:
            c["vm_cpus"] = self.cpus.currentData()
        if self.disk.value() != self.disk_shown:
            c["disk_gb"] = self.disk.value()
        self.ctx.save()
        self.note.setText("Saved. Changes apply the next time the sandbox starts.")

    def open_folder(self):
        path = self.folder.text()
        if os.path.isdir(path):
            os.startfile(path)

    def open_logs(self):
        path = self.ctx.paths.logs
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    def ask_rebuild(self):
        if library.runner_alive(self.ctx.paths):
            self.rebuild_note.setText("Stop the sandbox on the Play page first.")
            return
        Sheet(self.window(), "Rebuild Windows?",
              "Gapbox installs Windows in the sandbox again and copies Documents, Saved Games and AppData to the "
              "new one. Anything else a game installed there is not copied.",
              ok="Rebuild", cancel="Cancel", on_ok=self.rebuild_requested.emit).show()
