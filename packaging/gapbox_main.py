"""Compiled entry point for Gapbox.exe (Nuitka). Kept tiny so the package __main__ path stays unambiguous."""
import sys

from gapbox.app import main

if __name__ == "__main__":
    sys.exit(main())
