"""The elevated runner: builds the disks, starts the VM through the Host Compute Service, starts the viewer and
then follows commands from the UI (data_dir\\run\\control.cmd), reporting back in data_dir\\run\\state.json.

    runner.py --data-dir <dir> [--game <id>] [--host-hwnd <hwnd>] [--no-viewer] [--wipe]
    runner.py --dry-run --data-dir <dir>    print the VM document; starts nothing, needs no admin
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    # Run as a script (also under `python -I`): make the package importable from its parent folder.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "gapbox"

import argparse
import ctypes
import json
import logging
import os
import re
import subprocess
import time
import uuid

from gapbox import config, disks, gpu, state
from gapbox.hcs import ComputeSystem, Hcs, HcsError
from gapbox.paths import RING_HOST_NAME, RUNNER_MUTEX, VIEWER_EXE, VIEWER_MUTEX, VM_PREFIX, Paths, is_bundled, find_app_file
from gapbox.vm import document
from gapbox.vm.ring import Ring, display_for
from gapbox.vm.serial import SerialLink

log = logging.getLogger("gapbox")

NO_WINDOW = 0x08000000
DETACHED = 0x00000008
ERROR_ALREADY_EXISTS = 183
TOOLS_SYNC_WAIT_S = 10           # after READY from an old guest script, wait this long for its [TOOLS] line
BOOT_SILENT_S = 70        # no COM1 output for this long after start = the boot hung; try again
BOOT_RETRIES = 2
EXIT_SETTLE_S = 15        # a new VM can be missing from the list this long after start
SHUTDOWN_GRACE_S = 30     # time the guest gets to shut down cleanly before the VM is ended
GUEST_SAVE_S = 120        # a ready guest writes the saves to the saves disk before it shuts down
LIVE_STATES = ("running", "created", "starting")
GUEST_LOG_MAX = 5 << 20
MIN_FREE_MB = 8192        # 4 GB for the sandbox and 4 GB that stay with the host; less on a PC with little memory
ERRORS = (HcsError, OSError, RuntimeError, subprocess.SubprocessError)
EVENTS = """foreach ($l in @(@('Worker', 20), @('Compute', 10))) {
    Get-WinEvent -LogName "Microsoft-Windows-Hyper-V-$($l[0])-Admin" -MaxEvents $l[1] -ErrorAction SilentlyContinue |
        ForEach-Object { "$($_.TimeCreated.ToString('s')) $($_.Id) $($_.Message)" }
}"""


def session_plan(paths: Paths, cfg: dict, session_id: str) -> dict:
    """Everything a session needs, computed without touching the system."""
    width, height, hz = display_for(cfg)
    adapters = gpu.adapters() if str(cfg.get("gpu", "auto")).lower() != "off" else None
    doc = document.build(paths.main_disk, disks.game_iso(paths), config.vm_memory_mb(cfg), config.vm_cpus(cfg), width,
                         height, disks.config_iso(paths), paths.saves / "saves.vhdx",
                         gpu.drivers_iso(paths) if adapters else None)
    return {"id": VM_PREFIX + session_id, "width": width, "height": height, "hz": hz, "document": doc,
            "adapters": adapters or [], "gpu": None if adapters is None else gpu.requests(adapters)}


def viewer_args(paths: Paths, host_hwnd: int, runtime_id: str = "", controller: bool = True) -> list[str]:
    exe = find_app_file(VIEWER_EXE)
    args = [str(exe or VIEWER_EXE), "--ring", RING_HOST_NAME, "--mutex", VIEWER_MUTEX,
            "--log", str(paths.viewer_log), "--state", str(paths.state), "--control", str(paths.control),
            "--stats", str(paths.stats), "--audio", str(paths.audio)]
    if not controller:
        args.append("--no-pad")
    if host_hwnd:
        args += ["--host-hwnd", str(host_hwnd)]
    if runtime_id:
        args += ["--vm-guid", runtime_id]
    return args


def dry_run(paths: Paths) -> int:
    cfg = config.load(paths)
    plan = session_plan(paths, cfg, "00000000")
    out = {"ComputeSystem": {"Id": plan["id"], "Document": plan["document"]},
           "GpuPv": plan["gpu"],
           "Session": {"Display": f'{plan["width"]}x{plan["height"]}@{plan["hz"]}',
                       "BaseImage": str(paths.base_vhdx), "BaseImagePresent": paths.base_vhdx.is_file(),
                       "SessionDisk": str(paths.main_disk), "GameImage": str(disks.game_iso(paths)),
                       "ConfigImage": str(disks.config_iso(paths)), "SavesDisk": str(paths.saves / "saves.vhdx"),
                       "Viewer": viewer_args(paths, 0, "<runtime id>", cfg.get("controller", True))}}
    if plan["gpu"] is None:
        del out["GpuPv"]
    print(json.dumps(out, indent=2))
    return 0


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def vm_listed(vm_id: str) -> bool:
    """Whether Windows still lists our VM. A listing that fails says nothing, so it counts as yes."""
    try:
        r = disks.run_cmd(["hcsdiag", "list"], timeout=15)
    except (OSError, subprocess.SubprocessError):
        return True
    return r.returncode != 0 or vm_id.lower() in (r.stdout or "").lower()


def check_windows(paths: Paths) -> None:
    from setup.firstboot import base_expired
    if base_expired(paths):
        raise RuntimeError("The sandbox's trial Windows is about to run out. Open Settings and press Rebuild Windows; "
                           "your saves are kept.")


def check_memory() -> None:
    need = min(MIN_FREE_MB, config.host_memory_mb() * 3 // 8)
    free = config.free_memory_mb()
    if free < need:
        raise RuntimeError(f"Close other programs first: only {free / 1024:.1f} GB of memory is free, and the sandbox "
                           f"needs {need / 1024:.1f} GB.")


def window_exists(hwnd: int) -> bool:
    return bool(hwnd) and bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(hwnd)))


def tail(path: Path, count: int) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:])
    except OSError:
        return ""


def hwnd_arg(text: str) -> int:
    return int(text) if text.isdigit() else 0


class Runner:
    def __init__(self, paths: Paths, args: argparse.Namespace) -> None:
        self.paths, self.args = paths, args
        self.cfg = config.load(paths)
        self.hcs = Hcs()
        self.ring = Ring()
        self.game = config.find_game(self.cfg, args.game) if args.game else None
        self.play = bool(self.game)   # start the game once Windows is ready
        self.cs: ComputeSystem | None = None
        self.serial: SerialLink | None = None
        self.vm_id = ""
        self.runtime_id = ""
        self.gpu_error = ""
        self.game_exit = ""
        self.game_running = False
        self.crashed = False          # a game crashed since the VM started
        self.started_at = 0.0
        self.retries_left = 0
        self.running = False
        self.handed_over = False
        self.hwnd = args.host_hwnd
        self.viewer: tuple[int, int] | None = None   # (pid, creation time)
        self.viewer_started = 0.0
        self.viewer_wait = 0.0
        self.viewer_missing = False
        self.last_list_check = 0.0
        self.saves_handled = False   # this session's restored saves were moved out of saves\\pending
        self.guest_upgraded = False  # restarted once so an updated guest script runs
        self.display = ""            # "WxH" of this session's screen; the UI keeps its window in that shape

    def report(self, phase: str, detail: str) -> None:
        state.write_state(self.paths, phase, detail, game=self.game.get("name", "") if self.game else "",
                          vm_id=self.vm_id, runtime_id=self.runtime_id, gpu_error=self.gpu_error, game_exit=self.game_exit,
                          game_running=self.game_running, display=self.display)

    def boot(self, retries_left: int = BOOT_RETRIES, rebuild_payload: bool = False) -> None:
        self.running, self.retries_left = False, retries_left
        self.gpu_error = self.game_exit = self.vm_id = ""
        self.crashed = False
        self.report("preparing", "building disks")
        check_windows(self.paths)
        check_memory()
        plan = session_plan(self.paths, self.cfg, uuid.uuid4().hex[:8])
        self.display = f'{plan["width"]}x{plan["height"]}'
        self.saves_handled = False
        # Only image files are made here; none of them is ever attached to or mounted on the host.
        game_iso = disks.build_payload_disk(self.paths, self.game, force=rebuild_payload)
        disk, created = disks.ensure_main_disk(self.paths)
        self.report("preparing", "preparing Windows")
        try:
            config_iso = disks.stage_main_disk(self.paths, plan["width"], plan["height"], plan["hz"],
                                               str(self.cfg.get("refresh_hz")).isdigit(), config.host_dpi())
        except ERRORS as e:
            config_iso = disks.config_iso(self.paths)
            if not config_iso.is_file():
                raise
            log.warning("Windows starts with the settings of the last start: %s", e)
        saves = disks.saves_disk(self.paths)
        drivers = None
        if plan["adapters"]:
            self.report("preparing", "checking GPU drivers")
            try:
                drivers = gpu.ensure_drivers(self.paths, plan["adapters"])
            except ERRORS as e:
                log.warning("GPU driver image failed, continuing: %s", e)
                self.gpu_error = f"Graphics driver not copied into Windows: {str(e).strip()[-160:]}"
        plan["document"] = document.build(disk, game_iso, config.vm_memory_mb(self.cfg), config.vm_cpus(self.cfg),
                                          plan["width"], plan["height"], config_iso, saves, drivers)
        if state.pending_control(self.paths) in ("QUIT", "STOP"):
            return   # asked to stop while the disks were built: the main loop takes it from here
        self.rotate_guest_log()
        self.ring.open(plan["hz"])
        self.serial = SerialLink(self.paths)
        self.serial.start()   # before the VM: the worker opens COM1 as it starts
        self.paths.vm_document.write_text(json.dumps(plan["document"], indent=2), encoding="utf-8")
        self.vm_id = plan["id"]
        self.report("starting", "starting the VM")
        self.cs = ComputeSystem.create(self.hcs, plan["id"], plan["document"])
        self.cs.start()
        self.started_at = time.time()
        self.attach_gpu(plan["gpu"])
        props = self.cs.properties() or {}
        self.runtime_id = str(props.get("RuntimeId") or "")
        log.info("VM %s started, runtime id %s", plan["id"], self.runtime_id or "?")
        self.report("booting", "Windows is starting")
        self.start_viewer()

    def rotate_guest_log(self) -> None:
        try:
            if self.paths.guest_log.stat().st_size > GUEST_LOG_MAX:
                os.replace(self.paths.guest_log, self.paths.guest_log.with_suffix(".old.log"))
        except OSError:
            pass

    def attach_gpu(self, req: dict | None) -> None:
        if not req:
            log.info("GPU-PV off: software display")
            return
        ok, msg = self.cs.modify(req["Primary"])
        if not ok and req.get("Fallback"):
            log.info("GPU-PV mirror refused (%s), trying the adapter list", msg.strip()[:200])
            ok, msg = self.cs.modify(req["Fallback"])
        if ok:
            log.info("GPU-PV attached: %s", ", ".join(a["name"] for a in req["Adapters"]) or "mirror")
        else:
            log.warning("GPU-PV not attached, the guest uses a software display: %s", msg.strip()[:300])
            self.gpu_error = f"Graphics card not attached: {msg.strip()[:160]}"

    def exited(self) -> bool:
        if not self.cs or self.cs.exited():
            return True
        props = self.cs.properties()   # None also when the call failed, so None does not mean it ended
        if props and str(props.get("State", "running")).lower() not in LIVE_STATES:
            return True
        now = time.time()
        if now - self.started_at < EXIT_SETTLE_S or now - self.last_list_check < 5:
            return False
        self.last_list_check = now
        return not vm_listed(self.vm_id)

    def stop_vm(self, reason: str) -> None:
        if not self.cs:
            return
        log.info("stopping VM: %s", reason)
        self.report("stopping", reason)
        grace = SHUTDOWN_GRACE_S if self.serial and self.serial.seen else 5
        state.guest_command(self.paths, "CMD:shutdown")
        if self.serial and self.serial.ready:
            # The guest copies the saves to the saves disk, then shuts Windows down itself.
            deadline = time.time() + GUEST_SAVE_S
            while time.time() < deadline and not self.exited():
                time.sleep(0.5)
            if not self.serial.saves_saved:
                log.warning("the guest did not report its saves as written before the stop")
        if not self.exited():
            self.cs.shutdown()
            deadline = time.time() + grace
            while time.time() < deadline and not self.exited():
                time.sleep(0.5)
        if not self.exited():
            log.info("guest did not shut down in %d s, ending the VM", grace)
            self.cs.terminate()
        self.teardown()
        self.save_dumps()

    def teardown(self) -> None:
        if self.cs:
            self.cs.close()
            self.cs = None
        if self.serial:
            self.crashed = self.crashed or self.serial.game_exit.startswith("The game crashed")
            self.serial.stop()
            self.serial = None
        self.runtime_id = ""
        self.running = self.game_running = False

    def save_dumps(self) -> None:
        """After a crash, copy the dumps Windows wrote in the VM to logs\\dumps."""
        if not self.crashed:
            return
        self.crashed = False
        try:
            disks.export_dumps(self.paths)
        except ERRORS as e:
            log.warning("crash dumps not copied: %s", e)

    def crash_report(self, reason: str) -> None:
        """Append what is known about a session that ended badly to logs\\crash.log."""
        try:
            events = disks.powershell(EVENTS, timeout=12).stdout or ""
        except (OSError, subprocess.SubprocessError):
            events = "(the Hyper-V event log did not answer)"
        game = self.game.get("name", "") if self.game else "none"
        text = "\n".join([f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} VM {self.vm_id or '-'}: {reason}", f"game: {game}",
                          "--- Hyper-V events", events.strip(), "--- guest.log", tail(self.paths.guest_log, 60),
                          "--- runner.log", tail(self.paths.runner_log, 30), "", ""])
        try:
            with open(self.paths.crash_log, "a", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            log.warning("crash.log not written: %s", e)

    def viewer_alive(self) -> bool:
        return bool(self.viewer) and state.proc_ctime(self.viewer[0]) == self.viewer[1]

    def start_viewer(self) -> None:
        if self.args.no_viewer or self.viewer_alive():
            return   # still open: it rereads runtime_id from state.json on reconnect
        if self.hwnd and not window_exists(self.hwnd):
            return   # the window is gone; the VM runs on until the app sends a new one
        args = viewer_args(self.paths, self.hwnd, self.runtime_id, self.cfg.get("controller", True))
        if not Path(args[0]).is_file():
            if not self.viewer_missing:   # keep_viewer asks 4 times a second; say it once
                log.warning("viewer not found (%s); the VM runs without a picture", VIEWER_EXE)
            self.viewer_missing = True
            return
        self.viewer_missing = False
        self.viewer_started = time.time()
        try:
            p = subprocess.Popen(args, creationflags=NO_WINDOW | DETACHED, close_fds=True)
        except OSError as e:
            log.warning("viewer did not start: %s", e)
            return
        self.viewer = (p.pid, state.proc_ctime(p.pid))
        log.info("viewer started, pid %d", p.pid)

    def keep_viewer(self) -> None:
        """Bring a viewer that died back while its window is there, waiting longer each time it dies quickly."""
        if not window_exists(self.hwnd) or self.viewer_alive():
            return
        now = time.time()
        if now - self.viewer_started > 60:
            self.viewer_wait = 0.0
        if now - self.viewer_started < self.viewer_wait:
            return
        self.viewer_wait = min(30.0, max(1.0, self.viewer_wait * 2))
        self.start_viewer()

    def use_window(self, hwnd: int) -> None:
        if not hwnd or hwnd == self.hwnd:
            return
        if self.viewer and self.viewer_alive():
            state.proc_ctime(self.viewer[0], kill_if=self.viewer[1])
        self.hwnd, self.viewer, self.viewer_wait = hwnd, None, 0.0
        if self.cs:
            self.start_viewer()

    def run(self) -> int:
        if self.args.wipe:
            self.wipe()
        else:
            self.try_boot()
        while True:
            verb, arg = state.consume_control(self.paths)
            if verb and not self.handle(verb, arg):
                return 0
            if self.cs:
                self.watch()
            time.sleep(0.25)

    def fail(self, e: Exception) -> None:
        log.error("session failed: %s", e)
        if self.vm_id:   # without a VM, runner.log already has the whole story
            self.crash_report(str(e)[:500])
        try:
            if self.cs:
                self.cs.terminate()
            self.teardown()
        except (HcsError, OSError) as e2:
            log.warning("cleanup after failure: %s", e2)
        self.report("error", str(e)[:500])

    def try_boot(self, **kw) -> None:
        try:
            self.boot(**kw)
        except ERRORS as e:
            self.fail(e)

    def restart(self, play: bool = False, **kw) -> None:
        self.play = play
        self.stop_vm("restart")
        self.try_boot(**kw)

    def reload_config(self) -> None:
        self.cfg = config.load(self.paths)
        if self.game:
            self.game = config.find_game(self.cfg, self.game.get("id"))

    def wipe(self) -> None:
        """Start fresh: the old Windows disk is moved aside, and a new one is made and started."""
        self.play = False
        self.stop_vm("starting fresh")
        self.reload_config()
        try:
            check_windows(self.paths)
            disks.retire_main_disk(self.paths)
            disks.drop_pending_saves(self.paths)
            self.boot()
        except ERRORS as e:
            self.fail(e)

    def launch(self) -> None:
        self.play, self.game_exit = False, ""
        if self.serial:
            self.serial.game_exit = ""
        state.guest_command(self.paths, "CMD:launch")
        self.report("running", "ready")

    def handle(self, verb: str, arg: str) -> bool:
        """One UI command. Returns False when the runner should exit."""
        log.info("command %s %s", verb, arg)
        if verb == "STOP":
            self.stop_vm("stop requested")
            self.report("idle", "stopped")
        elif verb == "RESTART":
            self.use_window(hwnd_arg(arg))
            self.reload_config()
            self.restart()
        elif verb == "LOAD_NEW":
            # Settings or staged files changed: reread the config and rebuild the payload disk.
            self.reload_config()
            self.restart(rebuild_payload=True)
        elif verb == "WIPE":
            self.wipe()
        elif verb == "VIEWER":
            self.use_window(hwnd_arg(arg))
        elif verb == "LAUNCH":
            gid, _, hwnd = arg.partition(" ")
            self.use_window(hwnd_arg(hwnd.strip()))
            cfg = config.load(self.paths)
            game = config.find_game(cfg, gid) if gid else self.game
            if not game:
                log.warning("LAUNCH: no game with id %r", gid)
            elif self.cs and self.game and str(game.get("id")) == str(self.game.get("id")):
                self.play = True   # watch() starts it, at once when Windows is ready
            else:
                self.cfg, self.game = cfg, game
                self.restart(play=True)
        elif verb == "RELOAD":
            # Start a fresh runner (after an update) and hand over: the VM is stopped first so its disks are free.
            self.stop_vm("runner reload")
            self.release()
            # Same entry as library._self_command: Gapbox.exe or app.py, with --runner as its first argument.
            cmd = [sys.executable] + ([] if is_bundled() else ["-I", sys.argv[0]])
            cmd += ["--runner"] * ("--runner" in sys.argv) + ["--data-dir", str(self.paths.data_dir)]
            cmd += ["--host-hwnd", str(self.hwnd)] if self.hwnd else []
            cmd += ["--no-viewer"] * self.args.no_viewer
            subprocess.Popen(cmd, creationflags=NO_WINDOW | DETACHED, close_fds=True)
            self.handed_over = True
            return False
        elif verb == "QUIT":
            return False   # main() stops the VM and says so once everything is released
        else:
            log.warning("unknown command %r", verb)
        return True

    def watch(self) -> None:
        if self.exited():
            log.info("VM exited: %s", self.cs.exit_status if self.cs else "")
            if self.cs and re.search("reset|reboot", self.cs.exit_status, re.I):
                self.teardown()
                self.play = False
                self.try_boot()
                return
            self.crash_report("the VM ended without being asked to")
            self.teardown()
            self.save_dumps()
            self.report("idle", "the VM shut down")
            return
        s = self.serial
        if not s.seen and time.time() - self.started_at > BOOT_SILENT_S:
            log.warning("no guest output %d s after start", BOOT_SILENT_S)
            self.crash_report("Windows did not start in the VM")
            left = self.retries_left
            self.stop_vm("boot hung")
            if left > 0:
                self.try_boot(retries_left=left - 1)
            else:
                self.report("error", "Windows did not start in the VM")
            return
        self.keep_viewer()
        if s.saves_restored and not self.saves_handled:
            self.saves_handled = True
            disks.saves_restored(self.paths)
        if s.ready and not self.running:
            if s.version < disks.GUEST_VERSION:
                if not s.tools_synced and not self.guest_upgraded and time.time() - s.ready_at < TOOLS_SYNC_WAIT_S:
                    return   # an old script reports the copy of the new one just after READY
                if "gapbox-guest.ps1" in s.tools_synced and not self.guest_upgraded:
                    # An older guest script just copied the new one in; a restart runs it.
                    log.info("guest script v%d updated itself to v%d, restarting once", s.version, disks.GUEST_VERSION)
                    self.guest_upgraded = True
                    self.restart(play=self.play)
                    return
                log.warning("the guest runs script v%d, not v%d", s.version, disks.GUEST_VERSION)
            self.running = True
            self.report("running", "ready")
        if self.running and self.play:
            self.launch()
        elif (s.game_exit, s.game_running) != (self.game_exit, self.game_running):
            self.game_exit, self.game_running = s.game_exit, s.game_running
            self.crashed = self.crashed or s.game_exit.startswith("The game crashed")
            self.report("running", "ready")

    def release(self) -> None:
        self.ring.close()
        global _mutex
        if _mutex:
            ctypes.windll.kernel32.CloseHandle(_mutex)
            _mutex = None


_mutex = None


def setup_logging(paths: Paths) -> None:
    paths.logs.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
    fh = logging.FileHandler(paths.runner_log, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if sys.stderr:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(sh)
    log.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gapbox-runner", description="Run the Gapbox VM.")
    ap.add_argument("--data-dir", help="data folder (default: %%ProgramData%%\\Gapbox)")
    ap.add_argument("--dry-run", action="store_true", help="print the VM document and exit; starts nothing")
    ap.add_argument("--game", help="id of the game from config.json to put on the payload disk")
    ap.add_argument("--host-hwnd", type=int, default=0, help="window the viewer embeds into")
    ap.add_argument("--no-viewer", action="store_true", help="do not start the viewer")
    ap.add_argument("--wipe", action="store_true", help="move the Windows disk aside and start with a fresh one")
    args = ap.parse_args(argv)
    paths = config.resolve_paths(args.data_dir)
    if args.dry_run:
        return dry_run(paths)

    if not is_admin():
        print("gapbox-runner needs administrator rights (the Host Compute Service requires them)", file=sys.stderr)
        return 2
    global _mutex
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    _mutex = k32.CreateMutexW(None, False, RUNNER_MUTEX)
    if not _mutex or ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        print("another gapbox-runner is already running", file=sys.stderr)
        return 3
    paths.ensure()
    setup_logging(paths)
    try:
        if time.time() - paths.control.stat().st_mtime > 300:   # left by an earlier run, not meant for this one
            os.replace(paths.control, paths.control.with_suffix(".taken"))
    except OSError:
        pass
    config.guest_account(paths)
    for vm in disks.cleanup_stale(VM_PREFIX):
        log.info("ended leftover VM %s", vm)
    runner = Runner(paths, args)
    try:
        return runner.run()
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        log.exception("the runner failed")   # a hidden process has nowhere else to say it
        runner.crash_report(f"the runner failed: {e!r}")
        return 1
    finally:
        try:
            runner.stop_vm("runner exit")
        finally:
            runner.release()
            if not runner.handed_over:
                state.write_state(paths, "stopped", "runner exited")


if __name__ == "__main__":
    sys.exit(main())
