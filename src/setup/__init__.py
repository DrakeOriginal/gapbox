"""First-run setup: host checks, Hyper-V, Windows image download, base image build.

Entry point for the UI: setup.run(config, progress). See pipeline.py.
"""
from setup.progress import STAGES, ConsoleProgress, SetupError, null_progress


def run(config, progress=null_progress, **kw):
    from setup.pipeline import run as _run
    return _run(config, progress, **kw)


__all__ = ["run", "STAGES", "SetupError", "ConsoleProgress", "null_progress"]
