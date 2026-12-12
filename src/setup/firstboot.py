"""Seal the base image: boot base.vhdx once so Windows finishes its first-boot setup there.

The guest script sees C:\\Gapbox\\firstboot.txt, installs the drivers and runtimes, prints FIRSTBOOT DONE on COM1
and powers off. Then base.json gets "sealed": true and the disk goes back to read-only.

  py -3 -I src/setup/firstboot.py [--data-dir <dir>]              seal the base image (administrator)
  py -3 -I src/setup/firstboot.py --dry-run [--data-dir <dir>]    print the VM document and the steps; starts nothing
"""
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gapbox import config  # noqa: E402
from gapbox.paths import COM1_PIPE, GUEST_DIR, VM_OWNER  # noqa: E402
from setup.checks import is_admin  # noqa: E402
from setup.progress import SetupError, check_cancel, null_progress  # noqa: E402

log = logging.getLogger("gapbox")

VM_ID = "gapbox-seal"
DONE_MARKER = "[GAPBOX] FIRSTBOOT DONE"
STEP_MARKER = "[FIRSTBOOT]"
READY_MARKER = "[DISPLAY] install="    # in a first boot this only comes after a STEP_MARKER line
STALL_S = 20 * 60        # no COM1 line and no disk growth for this long = Windows setup is stuck
MAX_BOOTS = 4            # Windows setup restarts the machine; each restart ends the compute system
OFF_GRACE_S = 120        # after DONE the guest powers off by itself; past this the host shuts it down
MEMORY_MB = 4096
TEXT = "Finishing Windows setup inside the sandbox, one time only"


def read_meta(paths) -> dict:
    try:
        return json.loads(paths.base_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def is_sealed(paths) -> bool:
    return paths.base_vhdx.is_file() and bool(read_meta(paths).get("sealed"))


def base_expired(paths) -> bool:
    """The evaluation Windows stops working 90 days after it was installed; a new one is due after 85."""
    try:
        made = datetime.fromisoformat(read_meta(paths)["created"])
        return (datetime.now(timezone.utc) - made).days > 85
    except (KeyError, TypeError, ValueError):
        return False


def require_sealed(paths) -> None:
    """Raises when the base image is missing or has not finished Windows setup."""
    if not paths.base_vhdx.is_file():
        raise RuntimeError(f"The Windows base image is missing ({paths.base_vhdx}). Run Gapbox setup first.")
    if not read_meta(paths).get("sealed"):
        raise RuntimeError("The Windows base image has not finished its one-time setup yet. "
                           "Open Gapbox and run setup again; it picks up at 'Finishing Windows setup'.")


def document(paths, cfg: dict) -> dict:
    """The VM that boots the base disk itself, writable, with COM1 and no network adapter or GPU."""
    return {
        "SchemaVersion": {"Major": 2, "Minor": 3},
        "Owner": VM_OWNER,
        "ShouldTerminateOnLastHandleClosed": True,
        "VirtualMachine": {
            # A restart inside the guest ends this compute system and the next boot gets a new COM1 pipe.
            # Restarted in place, the VM never opens the pipe again.
            "StopOnReset": True,
            "Chipset": {"Uefi": {"EnableDebugger": False}},
            "ComputeTopology": {
                "Memory": {"AllowOvercommit": True, "SizeInMB": max(MEMORY_MB, min(config.vm_memory_mb(cfg), 8192))},
                "Processor": {"Count": min(config.vm_cpus(cfg), max(8, (os.cpu_count() or 8) * 3 // 4)),
                              "ExposeVirtualizationExtensions": False},
            },
            "Devices": {
                "Scsi": {"Primary": {"Attachments": {"0": {"Type": "VirtualDisk", "Path": str(paths.base_vhdx)}}}},
                "VideoMonitor": {"HorizontalResolution": 1280, "VerticalResolution": 720},
                "ComPorts": {"0": {"NamedPipe": COM1_PIPE}},
            },
        },
    }


STEPS = [
    "check that base.vhdx exists and is not sealed yet",
    "make base.vhdx writable for this one boot",
    f"create and start compute system {VM_ID} (no network adapter, no GPU)",
    "Windows runs specialize, OOBE and the first logon from unattend.xml (restarts are followed, up to "
    f"{MAX_BOOTS} boots)",
    f"guest script sees {GUEST_DIR}\\firstboot.txt, installs drivers and runtimes, prints '{DONE_MARKER}', powers off",
    f"host waits on the VM state; stall = no COM1 line and no disk growth for {STALL_S // 60} min",
    "base.vhdx back to read-only; base.json gets sealed: true and sealed_at",
]


def dry_run(paths) -> int:
    cfg = config.load(paths)
    meta = read_meta(paths)
    print(json.dumps({"ComputeSystem": {"Id": VM_ID, "Document": document(paths, cfg)},
                      "BaseImage": str(paths.base_vhdx), "BaseImagePresent": paths.base_vhdx.is_file(),
                      "Sealed": bool(meta.get("sealed")), "Progress": TEXT,
                      "Steps": [f"{i}. {s}" for i, s in enumerate(STEPS, 1)]}, indent=2))
    return 0


def _new_guest_text(paths, pos: int) -> tuple[str, int]:
    try:
        with open(paths.guest_log, "rb") as f:
            f.seek(pos)
            data = f.read()
        return data.decode("utf-8", "replace"), pos + len(data)
    except OSError:
        return "", pos


def _boot_once(hcs, paths, doc, progress, cancel, boot_no: int) -> bool:
    """One boot of the base disk until the compute system ends. True once the guest reported FIRSTBOOT DONE."""
    from gapbox.hcs import ComputeSystem
    from gapbox.state import guest_command
    from gapbox.vm.serial import SerialLink
    try:
        pos = paths.guest_log.stat().st_size
    except OSError:
        pos = 0
    serial = SerialLink(paths)
    serial.start()            # before the VM: the worker opens COM1 as it starts
    cs = ComputeSystem.create(hcs, VM_ID, doc)
    done, done_at, started = False, 0.0, False
    try:
        cs.start()
        t0 = time.time()
        log.info("seal boot %d started", boot_no)
        progress("seal", TEXT + (f" (restart {boot_no - 1})" if boot_no > 1 else ""), 0, 0)
        last_size, last_change = paths.base_vhdx.stat().st_size, time.time()
        while True:
            if cancel is not None and cancel.is_set():
                cs.terminate()
                check_cancel(cancel, "seal")
            # Asked before the log is read, so the guest's last lines are not missed.
            props = cs.properties()
            ended = (props is None or str(props.get("State", "running")).lower() not in ("running", "created", "starting"))
            text, pos = _new_guest_text(paths, pos)
            for line in text.splitlines():
                if DONE_MARKER in line:
                    done, done_at = True, time.time()
                elif READY_MARKER in line and not started and not done:
                    # No first-boot steps: an earlier, interrupted seal already finished Windows setup on this disk.
                    done, done_at = True, time.time()
                    guest_command(paths, "CMD:shutdown")
                elif STEP_MARKER in line:
                    started = True
                    progress("seal", TEXT + ": " + line.split(STEP_MARKER, 1)[1].strip()[:80], 0, 0)
            if ended:
                log.info("seal boot %d ended after %.0f s (done=%s)", boot_no, time.time() - t0, done)
                serial.stop()     # drains what the guest sent last
                return done or DONE_MARKER in _new_guest_text(paths, pos)[0]
            size = paths.base_vhdx.stat().st_size
            if size != last_size or text:
                last_size, last_change = size, time.time()
            if done and time.time() - done_at > OFF_GRACE_S:
                cs.shutdown()
                time.sleep(15)
                cs.terminate()
                return True
            if not done and time.time() - last_change > STALL_S:
                cs.terminate()
                raise SetupError("seal", "Windows setup inside the sandbox stopped making progress.",
                                 f"No guest output and no disk activity for {STALL_S // 60} minutes; "
                                 f"see {paths.guest_log}. Run setup again to retry.")
            time.sleep(2)
    finally:
        cs.close()
        serial.stop()


def seal(data_dir=None, progress=null_progress, cancel=None) -> dict:
    from gapbox import disks
    from gapbox.hcs import Hcs, HcsError
    paths = config.resolve_paths(data_dir)
    meta = read_meta(paths)
    if not paths.base_vhdx.is_file() or not meta:
        raise SetupError("seal", "The Windows base image is missing; setup has to build it first.")
    if meta.get("sealed"):
        progress("seal", "Windows setup already finished", 1, 1)
        return meta
    if not is_admin():
        raise SetupError("seal", "Finishing Windows setup needs administrator rights.")
    paths.logs.mkdir(parents=True, exist_ok=True)
    disks.cleanup_stale(VM_ID)
    doc = document(paths, config.load(paths))
    os.chmod(paths.base_vhdx, 0o666)
    disks.grant_vm_access(paths.base_vhdx)
    try:
        hcs = Hcs()
        for boot_no in range(1, MAX_BOOTS + 1):
            try:
                if _boot_once(hcs, paths, doc, progress, cancel, boot_no):
                    break
            except HcsError as e:
                raise SetupError("seal", "The sandbox VM could not start to finish Windows setup.", str(e)[:400])
        else:
            raise SetupError("seal", "Windows setup inside the sandbox did not finish.",
                             f"{MAX_BOOTS} boots without the guest's done message; see {paths.guest_log}.")
    finally:
        os.chmod(paths.base_vhdx, 0o444)
    meta.update(sealed=True, sealed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    tmp = paths.base_json.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, paths.base_json)
    progress("seal", "Windows setup finished", 1, 1)
    return meta


def main(argv):
    data_dir = argv[argv.index("--data-dir") + 1] if "--data-dir" in argv else None
    paths = config.resolve_paths(data_dir)
    if "--dry-run" in argv:
        return dry_run(paths)
    from setup.progress import ConsoleProgress
    try:
        print(json.dumps(seal(data_dir, ConsoleProgress()), indent=1))
    except SetupError as e:
        print(f"[{e.stage}] FAILED: {e.text}" + (f"\n  {e.hint}" if e.hint else ""), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
