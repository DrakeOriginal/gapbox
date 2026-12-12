"""Library: the added games."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileInfo, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFileIconProvider, QHBoxLayout, QLabel, QScrollArea,
                               QVBoxLayout, QWidget)

from gapbox import library
from gapbox.ui import tasks
from gapbox.ui import theme as t
from gapbox.ui.pages import button_row
from gapbox.ui.widgets import Button, Mark, Page, label, set_tone


def exe_icon(path: Path, size: int):
    """The program's icon as Explorer shows it, None when there is none."""
    if path.exists():
        icon = QFileIconProvider().icon(QFileInfo(str(path)))
        pm = icon.pixmap(QSize(size, size))
        if not pm.isNull():
            return pm
    return None


class GameRow(QWidget):
    def __init__(self, game: dict, on_play, on_remove):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMinimumHeight(t.px(t.ROW + 24))
        row = QHBoxLayout(self)
        row.setContentsMargins(t.px(16), t.px(12), t.px(12), t.px(12))
        row.setSpacing(t.px(16))
        size = t.px(40)
        pm = exe_icon(Path(game["folder"]) / game["exe"], size)
        if pm is not None:
            icon = QLabel()
            icon.setPixmap(pm)
            icon.setFixedSize(size, size)
        else:
            icon = Mark(size, t.FAINT)
        row.addWidget(icon)
        text = QVBoxLayout()
        text.setSpacing(t.px(2))
        text.addWidget(label(game["name"], "label"))
        text.addWidget(label(game["folder"], "mono", "faint"))
        row.addLayout(text, 1)
        need = label(library.deps_text(game), "body", "dim")
        row.addWidget(need)
        remove = Button("Remove")
        remove.clicked.connect(lambda: on_remove(game["id"]))
        play = Button("Play")
        play.clicked.connect(lambda: on_play(game["id"]))
        row.addWidget(remove)
        row.addWidget(play)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.LIFT if self.underMouse() else t.NIGHT))
        p.drawRoundedRect(QRectF(self.rect()), t.CORNER, t.CORNER)


class LibraryPage(Page):
    play_requested = Signal(str)

    def __init__(self, ctx):
        super().__init__(max_width=1440, top=40, center=True)
        self.ctx = ctx
        head = QHBoxLayout()
        head.addWidget(label("Library", "title"), 1)
        add = Button("Add game folder", primary=True)
        add.clicked.connect(self.add_folder)
        head.addWidget(add, 0, Qt.AlignmentFlag.AlignBottom)
        self.body.addLayout(head)
        self.note = label("", "body", "dim", wrap=True)
        self.body.addWidget(self.note)
        self.gap(8)

        self.list = QWidget()
        self.rows = QVBoxLayout(self.list)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(t.px(8))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.list)
        self.body.addWidget(scroll, 1)

        # Shown when one folder holds several programs.
        self.chooser = QWidget()
        c = QVBoxLayout(self.chooser)
        c.setContentsMargins(0, 0, 0, 0)
        c.setSpacing(t.px(12))
        self.chooser_text = label("", "body", "dim", wrap=True)
        self.exe_box = QComboBox()
        ok = Button("Add")
        ok.clicked.connect(self._chosen)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.chooser.hide)
        c.addWidget(self.chooser_text)
        c.addWidget(self.exe_box)
        c.addWidget(button_row(ok, cancel))
        self.chooser.hide()
        self.body.insertWidget(2, self.chooser)
        self._pending = None
        self.refresh()

    def refresh(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)  # deleteLater alone leaves it visible until the event loop runs
                w.deleteLater()
        games = library.games(self.ctx.cfg)
        if not games:
            self.note.setText("The library is empty. Add the folder of an installed game. Gapbox looks for the program that "
                              "starts it and checks which components it needs.")
        else:
            self.note.setText("All games share one sandbox, and your saves are kept in it. The game folders on this PC are "
                              "not changed.")
        for g in games:
            self.rows.addWidget(GameRow(g, self.play_requested.emit, self.remove))
        self.rows.addStretch(1)

    def remove(self, gid):
        library.remove_game(self.ctx.paths, self.ctx.cfg, gid)
        self.refresh()

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Game folder")
        if not folder:
            return
        exes = library.find_exes(folder)
        if not exes:
            self.note.setText("There is no program in that folder. Choose the folder the game is installed in.")
            set_tone(self.note, "rust")
            return
        set_tone(self.note, "dim")
        if len(exes) == 1:
            self._add(folder, exes[0])
            return
        self._pending = (folder, exes)
        self.chooser_text.setText(f"{Path(folder).name} has {len(exes)} programs. Choose the one that starts the game.")
        self.exe_box.clear()
        for e in exes:
            self.exe_box.addItem(str(e.relative_to(folder)))
        self.chooser.show()

    def _chosen(self):
        folder, exes = self._pending
        self.chooser.hide()
        self._add(folder, exes[self.exe_box.currentIndex()])

    def _add(self, folder, exe):
        game = library.add_game(self.ctx.paths, self.ctx.cfg, folder, exe)
        self.refresh()
        self.note.setText(f"Added {game['name']}. Checking which components it needs.")
        tasks.run(library.check_deps, self.ctx.paths, self.ctx.cfg, game,
                  on_done=lambda _: self.refresh(),
                  on_fail=lambda e: self.note.setText(f"Added {game['name']}. Its components are checked on first start."))
