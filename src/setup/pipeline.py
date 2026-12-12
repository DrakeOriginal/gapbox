"""Run every first-run setup stage in order.

The UI calls run(config, progress); the stage reached is saved in config.json
(setup_stage), so setup picks up where it stopped, also after the Hyper-V restart.

  py -3 -I src/setup/pipeline.py --yes --data-dir <dir> [--iso <file.iso>]

Without --yes it only runs the checks and prints what setup would do.
"""
import json
import logging
import sys
import threading
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gapbox import config as cfgmod  # noqa: E402
from setup import basebuild, drivers, firstboot, hyperv, winimage  # noqa: E402
from setup.checks import run_checks  # noqa: E402
from setup.progress import STAGES, ConsoleProgress, SetupError, check_cancel, null_progress  # noqa: E402

log = logging.getLogger("gapbox")


def defender_exclusion(paths, wanted: bool) -> None:
    """Add or remove Gapbox's own disk folders in Defender's exclusions. Never stops setup."""
    folders = ",".join("'" + str(p).replace("'", "''") + "'" for p in (paths.images, paths.sessions))
    have = f"$have = @((Get-MpPreference).ExclusionPath | Where-Object {{ $_ -in {folders} }});"
    act = f"Add-MpPreference -ExclusionPath {folders}" if wanted else \
        "if ($have) { Remove-MpPreference -ExclusionPath $have }"
    try:
        basebuild.ps(f"$ErrorActionPreference = 'Stop'; {have} {act}", timeout=60)
    except Exception as e:
        log.warning("Defender exclusion not changed: %s", e)


def _prefetch(paths, cancel) -> threading.Thread:
    """Gets the drivers and runtimes while the Windows image downloads; the base stage then finds them cached.
    A failure here is not reported: the base stage fetches again and reports it."""
    def work():
        try:
            drivers.fetch_all(paths.data_dir, null_progress, cancel)
            basebuild.fetch_redists(paths.data_dir / "cache" / "redists", null_progress, cancel)
        except Exception as e:  # noqa: BLE001
            log.info("prefetch of drivers and runtimes left to the base stage: %s", e)
    t = threading.Thread(target=work, name="gapbox-prefetch", daemon=True)
    t.start()
    return t


class _Timer:
    """Logs how long each stage took, so a slow setup shows where its time went."""

    def __init__(self):
        self.t = time.monotonic()

    def lap(self, stage: str) -> None:
        now = time.monotonic()
        log.info("setup stage %s took %.1f s", stage, now - self.t)
        self.t = now


def _stage_index(name: str) -> int:
    return STAGES.index(name) if name in STAGES else 0


def run(config: dict, progress=null_progress, cancel=None, iso_path=None, save=None) -> dict:
    """Runs every stage not yet done. Returns {"stage", "restart_needed", "base"}.

    config: the loaded config dict (data_dir, setup_stage). save(config) persists it;
    by default it is written to data_dir\\config.json.
    """
    paths = cfgmod.resolve_paths(config.get("data_dir") or None)
    if save is None:
        def save(c):
            cfgmod.save(paths, c)

    def reach(stage):
        config["setup_stage"] = stage
        save(config)

    start = _stage_index(config.get("setup_stage") or "checks")
    result = {"stage": STAGES[start], "restart_needed": False, "base": None}

    timer = _Timer()
    # Checks always run: hardware or disk space can change between attempts.
    progress("checks", "Checking this PC", 0, 1)
    checks = run_checks(paths.data_dir)
    result["checks"] = checks
    if not checks["ok"]:
        bad = next(c for c in checks["checks"] if c["level"] == "fail")
        raise SetupError("checks", bad["text"])
    progress("checks", "This PC is ready", 1, 1)
    defender_exclusion(paths, bool(config.get("defender_exclude")))
    timer.lap("checks")

    rebuild = paths.base_vhdx.is_file() and (bool(config.get("rebuild_base")) or firstboot.base_expired(paths))
    if rebuild:
        if start > _stage_index("image"):
            reach("image")
    if iso_path:
        config["iso_path"] = str(iso_path)  # kept for after the Hyper-V restart
    elif Path(config.get("iso_path") or "").is_file():
        iso_path = config["iso_path"]
    if start <= _stage_index("hyperv"):
        reach("hyperv")

    check_cancel(cancel, "hyperv")
    if _stage_index(config["setup_stage"]) <= _stage_index("hyperv"):
        hv = hyperv.enable(progress)
        if hv["restart_needed"]:
            result.update(stage="hyperv", restart_needed=True)
            return result
        hyperv.clear_resume()
        reach("image")
    timer.lap("hyperv")

    check_cancel(cancel, "image")
    iso = Path(iso_path) if iso_path else paths.data_dir / "cache" / winimage.FILENAME
    prefetch = None
    if _stage_index(config["setup_stage"]) <= _stage_index("base") and (rebuild or not paths.base_vhdx.is_file()):
        prefetch = _prefetch(paths, cancel)
    if _stage_index(config["setup_stage"]) <= _stage_index("image"):
        if iso_path:
            progress("image", "Checking the Windows image", 0, 1)
            if not winimage.verify_file(iso, progress, cancel):
                raise SetupError("image", "That file is not the expected Windows 11 evaluation image.")
        else:
            iso = winimage.download(iso.parent, progress, cancel)
        config["iso_path"] = str(iso)
        reach("base")
    timer.lap("image")
    if prefetch is not None:
        prefetch.join()

    check_cancel(cancel, "base")
    if _stage_index(config["setup_stage"]) <= _stage_index("base"):
        iso = Path(config.get("iso_path") or iso)
        result["base"] = basebuild.build(iso, paths.data_dir, progress, cancel, force=rebuild)
        config["rebuild_base"] = False
        reach("seal")
    timer.lap("base")

    check_cancel(cancel, "seal")
    # The disk's own record counts, not only the saved stage: an unsealed base would redo Windows setup on first use.
    if _stage_index(config["setup_stage"]) <= _stage_index("seal") or not firstboot.is_sealed(paths):
        progress("seal", firstboot.TEXT, 0, 0)
        result["base"] = firstboot.seal(paths.data_dir, progress, cancel)
        reach("done")
    timer.lap("seal")

    progress("done", "Gapbox is ready", 1, 1)
    result["stage"] = "done"
    return result


def plan_text(checks: dict) -> str:
    lines = [f"{c['level'].upper():5} {c['id']:15} {c['text']}" for c in checks["checks"]]
    lines += ["", "Setup would:", " 1. turn on Hyper-V if needed (one restart)",
              f" 2. download Windows 11 Enterprise LTSC evaluation ({winimage.SIZE / 1024 ** 3:.1f} GB) from Microsoft",
              " 3. build the clean base disk with drivers and Microsoft runtimes",
              " 4. finish Windows setup inside the sandbox, one time only (offline boot)",
              "Run again with --yes to start."]
    return "\n".join(lines)


def main(argv):
    data_dir = argv[argv.index("--data-dir") + 1] if "--data-dir" in argv else None
    iso = argv[argv.index("--iso") + 1] if "--iso" in argv else None
    paths = cfgmod.resolve_paths(data_dir)
    if "--yes" not in argv:
        print(plan_text(run_checks(paths.data_dir)))
        return 0
    config = cfgmod.load(paths)
    config["data_dir"] = str(paths.data_dir)
    try:
        res = run(config, ConsoleProgress(), iso_path=iso)
    except SetupError as e:
        print(f"[{e.stage}] FAILED: {e.text}" + (f"\n  {e.hint}" if e.hint else ""), file=sys.stderr)
        return 1
    if res["restart_needed"]:
        print("Restart Windows to finish turning on Hyper-V; setup continues after you sign in.")
        return 3
    print(json.dumps({"stage": res["stage"], "base": res["base"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
