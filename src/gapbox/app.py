"""Gapbox: the desktop app. Also the entry for the elevated helpers it starts (--runner, --job).

    python src/gapbox/app.py    open the window
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    # Run as a script: make "gapbox", "setup" and "deps" importable from src.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def parse(argv):
    ap = argparse.ArgumentParser(prog="gapbox", description="Play Windows games in a sandbox with no network.")
    ap.add_argument("--data-dir", help="data folder (default: %%ProgramData%%\\Gapbox)")
    ap.add_argument("--resume-setup", action="store_true", help="carry on with setup after the Hyper-V restart")
    ap.add_argument("--job", choices=("setup", "deps"), help=argparse.SUPPRESS)
    ap.add_argument("--game", default="", help=argparse.SUPPRESS)
    ap.add_argument("--iso", default="", help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def start_qt():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    from gapbox.ui import theme as t
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Gapbox")
    t.load_fonts()
    app.setFont(t.font("body"))
    screen = app.primaryScreen()
    t.set_scale(round(screen.availableGeometry().height() * 0.86) if screen else 900)
    app.setStyleSheet(t.qss())
    return app


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--runner"]:
        from gapbox import runner
        return runner.main(argv[1:])
    args = parse(argv)
    if args.job:
        from gapbox import library
        return library.run_job(args.job, args.data_dir, args.game, args.iso)

    import ctypes
    try:  # own taskbar entry and icon instead of Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Gapbox.App")
    except (OSError, AttributeError):
        pass
    app = start_qt()
    from gapbox.ui import theme as t
    from gapbox.ui.window import Context, Window
    win = Window(Context(args.data_dir), resume_setup=args.resume_setup)
    screen = app.primaryScreen().availableGeometry()
    win.resize(min(1600, round(screen.width() * 0.8)), round(screen.height() * 0.86))
    t.set_scale(win.height())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
