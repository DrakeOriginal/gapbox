"""Entry point for `python -m gapbox` (run from src) and for the bundled Gapbox.exe."""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False) and __package__ in (None, ""):
    # Run as a plain script: make "gapbox", "setup" and "deps" importable from src.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gapbox.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
