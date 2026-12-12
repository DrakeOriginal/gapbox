"""Run slow work on a thread and return the result to the UI thread."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal


class Task(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str, float, float)  # text, done, total

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)
        self._fn, self._args = fn, args
        self.cancel = threading.Event()

    def start(self) -> "Task":
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def report(self, text, done=0, total=0):
        self.progress.emit(str(text), float(done or 0), float(total or 0))

    def _run(self):
        try:
            self.done.emit(self._fn(*self._args))
        except Exception as e:  # the page shows the text
            self.failed.emit(getattr(e, "text", "") or str(e) or type(e).__name__)


_alive: set[Task] = set()


def run(fn, *args, on_done=None, on_fail=None, on_progress=None, with_task=False) -> Task:
    """fn(*args) on a thread; with_task passes the Task itself first so fn can report progress or see cancel."""
    task = Task(fn, *args)
    if with_task:
        task._args = (task,) + args
    _alive.add(task)
    task.done.connect(lambda r: (_alive.discard(task), on_done and on_done(r)))
    task.failed.connect(lambda e: (_alive.discard(task), on_fail and on_fail(e)))
    if on_progress:
        task.progress.connect(on_progress)
    return task.start()
