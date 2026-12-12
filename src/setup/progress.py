"""Shared progress and error types for the setup pipeline.

Every long step reports through one callable: progress(stage, text, done, total).
`done`/`total` are plain numbers (bytes, percent or steps); total 0 means "unknown".
"""
import sys
import threading
import time
from typing import Callable, Optional

ProgressFn = Callable[[str, str, int, int], None]

STAGES = ("checks", "hyperv", "image", "base", "seal", "done")


class SetupError(RuntimeError):
    """A failure the UI can show as is: `text` is plain language."""

    def __init__(self, stage: str, text: str, hint: str = ""):
        super().__init__(text)
        self.stage = stage
        self.text = text
        self.hint = hint


class Cancelled(SetupError):
    def __init__(self, stage: str):
        super().__init__(stage, "Setup was canceled.")


def null_progress(stage: str, text: str, done: int = 0, total: int = 0) -> None:
    pass


class ConsoleProgress:
    """Prints progress lines, at most one per second for the same stage and text."""

    def __init__(self, stream=None, every: float = 1.0):
        self.stream = stream or sys.stdout
        self.every = every
        self._last = ("", "", 0.0)
        self._lock = threading.Lock()

    def __call__(self, stage: str, text: str, done: int = 0, total: int = 0) -> None:
        now = time.monotonic()
        with self._lock:
            st, tx, t = self._last
            final = total and done >= total
            if st == stage and tx == text and now - t < self.every and not final:
                return
            self._last = (stage, text, now)
        pct = f" {done * 100.0 / total:5.1f}%" if total else ""
        print(f"[{stage}]{pct} {text}", file=self.stream, flush=True)


def check_cancel(cancel: Optional[threading.Event], stage: str) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled(stage)


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GB"
