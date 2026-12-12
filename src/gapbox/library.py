"""The game library and everything the UI starts: games in config.json, their dependencies, the runner and the
elevated jobs (setup, dependency staging). Plain Python with no UI imports, so jobs can run in a hidden child.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

from gapbox import config as cfgmod
from gapbox import state
from gapbox.paths import Paths, is_bundled

EVALUATION_DAYS = 90

# Name parts of executables and folders that are rarely the game itself.
_SKIP = ("unins", "setup", "redist", "vcredist", "dxsetup", "crash", "report", "helper", "dotnet", "directx",
         "physx", "ue4prereq", "easyanticheat", "cefprocess", "update")
_SKIP_DIRS = ("_commonredist", "redist", "directx", "support", "__installer")


def games(cfg: dict) -> list[dict]:
    return cfg.setdefault("games", [])


def find_exes(folder: str | Path, limit: int = 40, depth: int = 4) -> list[Path]:
    """Likely game executables in a folder, biggest first."""
    found, level = [], [Path(folder)]
    for _ in range(depth):
        nxt = []
        for d in level:
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                low = e.name.lower()
                if e.is_dir(follow_symlinks=False):
                    if not low.startswith(_SKIP_DIRS):
                        nxt.append(Path(e.path))
                elif low.endswith(".exe") and not any(s in low for s in _SKIP):
                    try:
                        found.append((e.stat().st_size, Path(e.path)))
                    except OSError:
                        pass
        level = nxt
    found.sort(key=lambda x: -x[0])
    return [p for _, p in found[:limit]]


def game_id(folder: str | Path, exe: str) -> str:
    return hashlib.sha1(f"{Path(folder).resolve()}|{exe}".lower().encode()).hexdigest()[:8]


def add_game(paths: Paths, cfg: dict, folder: str | Path, exe: str | Path, name: str = "") -> dict:
    """folder may also be a single program file, for a game that has no folder of its own."""
    folder = Path(folder).resolve()
    if folder.is_file():
        exe_rel = folder.name
    else:
        exe_rel = str(Path(exe).resolve().relative_to(folder)) if Path(exe).is_absolute() else str(exe)
    gid = game_id(folder, exe_rel)
    game = cfgmod.find_game(cfg, gid)
    if game is None:
        game = {"id": gid, "name": name or (folder.stem if folder.is_file() else folder.name), "folder": str(folder), "exe": exe_rel, "args": "",
                "deps_done": False}
        games(cfg).append(game)
    cfgmod.save(paths, cfg)
    return game


def remove_game(paths: Paths, cfg: dict, gid: str) -> None:
    cfg["games"] = [g for g in games(cfg) if g.get("id") != gid]
    cfgmod.save(paths, cfg)


def check_deps(paths: Paths, cfg: dict, game: dict) -> dict:
    """Scan the game folder and remember what it still needs (stored on the game as 'deps')."""
    from deps.resolve import resolve
    r = resolve(game["folder"], paths.data_dir)
    game["deps"] = {"install": [i["id"] for i in r["install"]], "in_base": r["in_base"],
                    "unresolved": len(r["unresolved"]), "checked": time.time()}
    cfgmod.save(paths, cfg)
    return game["deps"]


def deps_text(game: dict) -> str:
    d = game.get("deps")
    if game.get("deps_done"):
        return "Ready to play"
    if not d:
        return "Checked on first start"
    n = len(d["install"])
    return "Nothing extra needed" if not n else f"Needs {n} {'component' if n == 1 else 'components'} on first start"


def staged_for(paths: Paths, game: dict) -> bool:
    """True when stage/deps/manifest.json holds this game's components. It holds only the last prepared game, and a
    fresh Windows (Start fresh, a rebuilt base) installs from it, so deps_done alone is not enough to skip prepare."""
    try:
        m = json.loads((paths.data_dir / "stage" / "deps" / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return m.get("game") == str(game.get("folder"))


def prepare(paths: Paths, cfg: dict, game: dict, progress=None, cancel=None) -> list[str]:
    """Resolve, download and stage what the game needs before it starts. progress(text, done, total)."""
    from deps.common import load_catalog
    from deps.resolve import resolve
    from deps.stage import stage
    say = progress or (lambda *_: None)
    cat = load_catalog()
    say("Looking at what this game uses", 0, 0)
    r = resolve(game["folder"], paths.data_dir, cat)
    ids = [i["id"] for i in r["install"]]
    names = ", ".join(cat["by_id"][i].get("name", i) for i in ids)

    def bytes_progress(done, total):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("cancelled")
        say(f"Downloading {names}", done, total)

    if ids:
        say(f"Getting {names}", 0, 0)
    stage(ids, paths.data_dir, media=cfg.get("iso_path"), game=game["folder"], cat=cat, progress=bytes_progress)
    game["deps"] = {"install": ids, "in_base": r["in_base"], "unresolved": len(r["unresolved"]), "checked": time.time()}
    game["deps_done"] = True
    cfgmod.save(paths, cfg)
    say("Everything this game needs is ready", 1, 1)
    return ids


def _self_command(*args: str) -> tuple[str, str]:
    """(program, parameters) that run this app again without a console window."""
    if is_bundled():
        return sys.executable, subprocess.list2cmdline(args)
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    app = Path(__file__).resolve().parent / "app.py"
    return str(pyw if pyw.exists() else exe), subprocess.list2cmdline(["-I", str(app), *args])


class _SEI(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


class Elevated:
    """A hidden child started as administrator. The process handle tells when it ends and how."""

    def __init__(self, handle):
        self._h = handle

    @classmethod
    def start(cls, *args: str) -> "Elevated":
        program, params = _self_command(*args)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        sei = _SEI(cbSize=ctypes.sizeof(_SEI), fMask=0x40 | 0x100, lpVerb="runas", lpFile=program,
                   lpParameters=params, nShow=0)  # NOCLOSEPROCESS | NOASYNC, hidden
        if not shell32.ShellExecuteExW(ctypes.byref(sei)):
            err = ctypes.get_last_error()
            raise PermissionError("Windows did not give permission" if err == 1223 else f"Could not start ({err})")
        return cls(sei.hProcess)

    def exit_code(self) -> int | None:
        """None while running."""
        code = wintypes.DWORD()
        if not ctypes.windll.kernel32.GetExitCodeProcess(wintypes.HANDLE(self._h), ctypes.byref(code)):
            return 1
        return None if code.value == 259 else code.value  # STILL_ACTIVE


# Jobs: an elevated child reports through a small JSON file and stops when a cancel file appears.

def job_file(paths: Paths, name: str) -> Path:
    return paths.run / f"job-{name}.json"


class CancelFile:
    def __init__(self, path: Path):
        self.path = path

    def is_set(self) -> bool:
        return self.path.exists()

    def set(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("cancel", encoding="utf-8")


def cancel_file(paths: Paths, name: str) -> CancelFile:
    return CancelFile(paths.run / f"job-{name}.cancel")


class JobWriter:
    """Writes progress atomically, at most four times a second unless the stage changes."""

    def __init__(self, path: Path):
        self.path, self._last, self._stage = path, 0.0, None
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, force=False, **data):
        now = time.time()
        if not force and data.get("stage") == self._stage and now - self._last < 0.25:
            return
        self._last, self._stage = now, data.get("stage")
        data["ts"] = now
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def __call__(self, stage, text, done, total):
        self.write(state="running", stage=stage, text=text, done=done, total=total)


def read_job(paths: Paths, name: str) -> dict:
    try:
        return json.loads(job_file(paths, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def clear_job(paths: Paths, name: str) -> None:
    for p in (job_file(paths, name), cancel_file(paths, name).path):
        try:
            os.replace(p, p.with_suffix(".old"))  # a stale report must not look like this run's
        except OSError:
            pass


def start_job(paths: Paths, name: str, *extra: str) -> Elevated:
    paths.run.mkdir(parents=True, exist_ok=True)
    clear_job(paths, name)
    return Elevated.start("--job", name, "--data-dir", str(paths.data_dir), *extra)


def run_job(name: str, data_dir: str, game: str = "", iso: str = "") -> int:
    """Body of the elevated child: runs setup or dependency staging and reports into the job file."""
    paths = cfgmod.resolve_paths(data_dir)
    paths.ensure()
    out = JobWriter(job_file(paths, name))
    cancel = cancel_file(paths, name)
    cfg = cfgmod.load(paths)
    cfg["data_dir"] = str(paths.data_dir)
    try:
        if name == "setup":
            import setup
            from setup import hyperv
            hyperv.set_resume()  # a restart in the middle of setup carries on after sign-in
            res = setup.run(cfg, out, cancel=cancel, iso_path=iso or None)
            if not res["restart_needed"]:
                hyperv.clear_resume()
            out.write(force=True, state="restart" if res["restart_needed"] else "done", stage=res["stage"],
                      text="Restart Windows to finish turning on Hyper-V" if res["restart_needed"] else "Gapbox is ready")
        elif name == "deps":
            g = cfgmod.find_game(cfg, game)
            if g is None:
                raise ValueError("That game is no longer in the library.")
            prepare(paths, cfg, g, lambda text, d, t: out("deps", text, d, t), cancel)
            out.write(force=True, state="done", stage="deps", text="Everything this game needs is ready")
        return 0
    except Exception as e:  # the UI shows the text; a hidden child has nowhere else to report
        cancelled = type(e).__name__ in ("Cancelled", "InterruptedError")
        out.write(force=True, state="cancelled" if cancelled else "error", stage=getattr(e, "stage", name),
                  text="Stopped" if cancelled else (getattr(e, "text", "") or str(e) or type(e).__name__),
                  hint=getattr(e, "hint", "") or "")
        return 1


def runner_alive(paths: Paths) -> bool:
    s = state.read_state(paths)
    pid, ct = s.get("pid"), s.get("pid_ct")
    if not pid or s.get("phase") in ("stopped", None):
        return False
    return bool(ct) and state.proc_ctime(int(pid)) == ct


def _start_runner(paths: Paths, *extra: str) -> Elevated:
    if state.pending_control(paths):   # meant for a runner that has ended; this one must not obey it
        state.consume_control(paths)
    return Elevated.start("--runner", "--data-dir", str(paths.data_dir), *extra)


def _apply_audio_setting(paths: Paths) -> None:
    """Sound switched off in the settings mutes the viewer; the volume stays as it was."""
    if cfgmod.load(paths).get("audio", True):
        return
    try:
        lines = [ln for ln in paths.audio.read_text(encoding="utf-8").splitlines() if ln.startswith("volume ")]
    except OSError:
        lines = []
    paths.run.mkdir(parents=True, exist_ok=True)
    paths.audio.write_text("\n".join([*(lines or ["volume 100"]), "mute 1"]) + "\n", encoding="utf-8")


def start(paths: Paths, game: dict, host_hwnd: int = 0) -> Elevated | None:
    """Starts the game: a running runner gets LAUNCH, otherwise the runner starts elevated with the game."""
    _apply_audio_setting(paths)
    if runner_alive(paths):
        state.send_control(paths, f"LAUNCH {game['id']} {host_hwnd or ''}")
        return None
    return _start_runner(paths, "--game", game["id"], *(["--host-hwnd", str(host_hwnd)] if host_hwnd else []))


def stop(paths: Paths) -> None:
    if runner_alive(paths):
        state.send_control(paths, "STOP")


def restart(paths: Paths, host_hwnd: int = 0) -> None:
    if runner_alive(paths):
        state.send_control(paths, f"RESTART {host_hwnd or ''}")


def show_viewer(paths: Paths, host_hwnd: int) -> None:
    """Show the running VM in this window, for example after the app was opened again."""
    if runner_alive(paths) and not state.pending_control(paths):   # never replaces a command still waiting
        state.send_control(paths, f"VIEWER {host_hwnd}")


def wipe(paths: Paths) -> Elevated | None:
    """Start fresh: the Windows disk is moved aside and a new one starts. Games and settings stay."""
    if runner_alive(paths):
        state.send_control(paths, "WIPE")
        return None
    return _start_runner(paths, "--wipe")


def shut_down(paths: Paths, timeout: float = 90) -> bool:
    """Stop the VM and end the runner. Waits until it is gone, so call it from a thread; True when it ended.
    A runner that is still starting finds the command as soon as it is up."""
    state.send_control(paths, "QUIT")
    deadline = time.time() + timeout
    while runner_alive(paths) and time.time() < deadline:
        time.sleep(0.2)
    return not runner_alive(paths)


def base_days_left(paths: Paths) -> int | None:
    """Days until the Windows evaluation in the base image runs out; None when there is no base image."""
    try:
        made = datetime.fromisoformat(json.loads(paths.base_json.read_text(encoding="utf-8"))["created"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    made = made if made.tzinfo else made.replace(tzinfo=timezone.utc)
    return max(0, EVALUATION_DAYS - (datetime.now(timezone.utc) - made).days)
