"""The VM's media. Nothing here attaches, mounts or reads a VM disk on the host:

- the lasting Windows disk (a differencing disk on top of the base image), changed only from inside the VM;
- game.iso: the game, the staged files and the guest tools, read-only;
- config.iso: this start's display settings, the drop folder and saves waiting to go back in, read-only;
- saves.vhdx: a disk the guest formats and keeps the player's saves on; it outlives every Windows disk.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import iso
from .paths import Paths, find_app_file, find_native_dir

log = logging.getLogger("gapbox")

NO_WINDOW = 0x08000000
VM_GROUP_SID = "S-1-5-83-0"           # "NT VIRTUAL MACHINE\Virtual Machines": the worker process opens the disks as this
TOOLS_MARKER = "gapbox-tools.txt"     # the guest syncs its tools from the medium that has this file in its root
CONFIG_MARKER = "gapbox-config.txt"   # the medium with this start's settings
GUEST_FILES = ("gapbox-guest.ps1", "deps-install.ps1", "launch-gapbox.vbs")
GUEST_PROGRAMS = ("gapbox_capture.exe", "gapbox_audio.exe", "gbshm.sys")
SAVES_DISK_MB = 65536                 # grows as needed; the guest formats it on first use
GUEST_VERSION = 2                     # the guest script reports this in READY; older ones update themselves and restart


def run_cmd(args: list[str], timeout: float = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                          errors="replace", env={**os.environ, **env} if env else None)


def powershell(script: str, timeout: float = 600, env: dict | None = None) -> subprocess.CompletedProcess:
    # -EncodedCommand avoids every quoting problem with paths and keeps the script off the command line parser.
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return run_cmd(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-EncodedCommand", enc], timeout=timeout, env=env)


def diskpart(lines: list[str], timeout: float = 600) -> tuple[bool, str]:
    fd, script = tempfile.mkstemp(prefix="gapbox-dp-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        r = run_cmd(["diskpart.exe", "/s", script], timeout=timeout)
        return r.returncode == 0, (r.stdout or "") + (r.stderr or "")
    finally:
        try:
            os.unlink(script)
        except OSError:
            pass


def grant_vm_access(path: Path, rights: str = "F") -> None:
    run_cmd(["icacls", str(path), "/grant:r", f"*{VM_GROUP_SID}:({rights})"], timeout=60)


def cleanup_stale(prefix: str) -> list[str]:
    """End compute systems left by an earlier run that crashed, so their disks are free again."""
    killed = []
    try:
        r = run_cmd(["hcsdiag", "list"], timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return killed
    for line in (r.stdout or "").splitlines():
        token = line.strip().split(" ")[0].strip(",")
        if token.lower().startswith(prefix):
            run_cmd(["hcsdiag", "kill", token], timeout=30)
            killed.append(token)
    return killed


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def base_id(paths: Paths) -> str:
    """Which build of the base image this is. A child disk only fits the exact base it was made from."""
    info = read_json(paths.base_json)
    return str(info.get("id") or info.get("created") or "")


def save_record(paths: Paths, folder: Path | None = None, **values) -> None:
    path = (folder or paths.main_session) / paths.main_record.name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**read_json(path), **values}, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _move_aside(path: Path, name: str = "old") -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest, n = path.with_name(f"{name}-{stamp}"), 1
    while dest.exists():
        n += 1
        dest = path.with_name(f"{name}-{stamp}-{n}")
    os.rename(path, dest)
    log.info("moved %s to %s", path, dest)
    return dest


def retire_main_disk(paths: Paths) -> Path | None:
    """Move the lasting Windows disk aside; the next start makes a new one. The saves disk stays."""
    return _move_aside(paths.main_session) if paths.main_session.exists() else None


def drop_pending_saves(paths: Paths) -> None:
    if paths.saves_pending.exists():
        _move_aside(paths.saves_pending)


def saves_restored(paths: Paths) -> None:
    """The guest has put the waiting saves back; they leave the config image at the next start."""
    if paths.saves_pending.exists():
        _move_aside(paths.saves_pending, "restored")


def ensure_main_disk(paths: Paths) -> tuple[Path, bool]:
    """The lasting Windows disk and whether it was just created."""
    base = paths.base_vhdx
    if not base.is_file():
        raise FileNotFoundError(f"base image missing: {base} (run setup first)")
    if not read_json(paths.base_json).get("sealed"):
        raise RuntimeError("The Windows base image has not finished its one-time setup yet. "
                           "Open Gapbox and run setup again; it picks up at 'Finishing Windows setup'.")
    made_from = base_id(paths)
    if paths.main_session.exists():
        if paths.main_disk.is_file() and read_json(paths.main_record).get("base") == made_from:
            return paths.main_disk, False
        log.warning("the Windows disk does not belong to this base image; a new one is made")
        retire_main_disk(paths)
    # Built under another name and renamed when complete, so a half-made disk is never booted.
    new = paths.sessions / "new"
    if new.exists():
        _move_aside(new)
    new.mkdir(parents=True)
    disk = new / paths.main_disk.name
    create = [f'create vdisk file="{disk}" parent="{base}"']   # makes the file only; it is never attached here
    ok, out = diskpart(create, timeout=120)
    if not ok or not disk.is_file():
        # The base is kept read-only so nothing writes into it by accident; some hosts refuse a read-only parent.
        os.chmod(base, 0o666)
        try:
            ok, out = diskpart(create, timeout=120)
        finally:
            os.chmod(base, 0o444)
    if not ok or not disk.is_file():
        raise RuntimeError(f"could not create the Windows disk: {out.strip()[-400:]}")
    grant_vm_access(base, "R")
    grant_vm_access(disk)
    save_record(paths, new, base=made_from)
    os.rename(new, paths.main_session)
    return paths.main_disk, True


def ps_quote(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def saves_disk(paths: Paths) -> Path:
    """The disk the guest keeps the saves on. Made empty once; the guest formats it on first sight."""
    disk = paths.saves / "saves.vhdx"
    if not disk.is_file():
        paths.saves.mkdir(parents=True, exist_ok=True)
        ok, out = diskpart([f'create vdisk file="{disk}" maximum={SAVES_DISK_MB} type=expandable'], timeout=120)
        if not ok or not disk.is_file():
            raise RuntimeError(f"could not create the saves disk: {out.strip()[-400:]}")
        log.info("made the saves disk %s", disk)
    grant_vm_access(disk)
    return disk


def export_saves(paths: Paths) -> None:
    """Before the base is replaced. The saves already sit on the saves disk, which the guest updates at every
    stop and which the next Windows reads back, so nothing is read from the Windows disk here."""
    disk = paths.saves / "saves.vhdx"
    if disk.is_file():
        log.info("saves are kept on %s and go back into the next Windows", disk)
    else:
        log.warning("no saves disk yet; saves made before this version stay in the old Windows disk, which is "
                    "moved aside, not deleted")


def export_dumps(paths: Paths) -> None:
    """Crash dumps stay in the VM (C:\\Gapbox\\logs\\dumps); the host does not open the Windows disk to fetch them."""
    log.info("crash dumps are kept in the VM under C:\\Gapbox\\logs\\dumps; guest.log has the crash events")


def defender_off(disk: Path) -> None:
    """Kept for setup: the host no longer edits a disk's registry. The guest turns Defender off from inside."""
    log.warning("Defender is not switched off offline in %s; the guest script does it from inside", disk.name)


def _files(root: Path | None) -> list[Path]:
    if not root or not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file())


def _tree_sig(root: Path) -> list:
    return [[str(p.relative_to(root)), p.stat().st_size, int(p.stat().st_mtime)] for p in _files(root)]


def tree_stat(root: Path | None) -> list[int]:
    """[file count, total size, newest time] of a folder or a single file."""
    count = size = newest = 0
    for p in [root] if root and root.is_file() else _files(root):
        s = p.stat()
        count, size, newest = count + 1, size + s.st_size, max(newest, int(s.st_mtime))
    return [count, size, newest]


def game_iso(paths: Paths) -> Path:
    return paths.images / "game.iso"


def config_iso(paths: Paths) -> Path:
    return paths.images / "config.iso"


def payload_plan(paths: Paths, game: dict | None) -> dict:
    """What goes on the game image, plus a signature so an unchanged image is reused."""
    guest_files = [p for p in (find_app_file(n) for n in GUEST_FILES) if p]
    native = find_native_dir()
    guest_files += [native / n for n in GUEST_PROGRAMS if native and (native / n).is_file()]
    sig = {"stage": _tree_sig(paths.stage),
           "guest_files": [[str(f), f.stat().st_size, int(f.stat().st_mtime)] for f in guest_files], "game": None}
    if game:
        sig["game"] = [str(game.get("id")), str(game["folder"]), game.get("exe"), game.get("args", ""),
                       *tree_stat(Path(game["folder"]))]
    return {"guest_files": guest_files, "sig": sig}


def build_payload_disk(paths: Paths, game: dict | None, force: bool = False) -> Path:
    """Read-only image with \\game (the game folder), \\stage (staged files plus game.json) and the guest tools in its
    root. Written from the host folders straight into the image file."""
    plan = payload_plan(paths, game)
    out = game_iso(paths)
    if force:
        iso.forget(out)
    folder = Path(game["folder"]) if game else None
    need = tree_stat(paths.stage)[1] + tree_stat(folder)[1] + (256 << 20)
    paths.images.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(paths.images).free + (out.stat().st_size if out.is_file() else 0)
    if need > free:
        raise RuntimeError(f"Not enough free space on {paths.images.anchor} for the game's copy: it needs "
                           f"{need / 2**30:.0f} GB and {free / 2**30:.0f} GB is free.")

    def loose(root: Path) -> None:
        stage = root / "stage"
        stage.mkdir()
        if game:
            (stage / "game.json").write_text(json.dumps(
                {"name": game.get("name", ""), "exe": game.get("exe", ""), "args": game.get("args", "")}), encoding="utf-8")
        if folder and folder.is_file():   # a game that is one program file
            (root / "game").mkdir()
            shutil.copy2(folder, root / "game" / folder.name)
        for f in plan["guest_files"]:
            shutil.copy2(f, root / f.name)
        (root / TOOLS_MARKER).write_text("Gapbox guest tools\n", encoding="utf-8")

    entries = [("stage", paths.stage)] + ([("game", folder)] if folder and folder.is_dir() else [])
    iso.cached(out, plan["sig"], "GAPBOX_GAME", entries, loose)
    grant_vm_access(out, "R")
    return out


def stage_main_disk(paths: Paths, width: int, height: int, hz: int, fixed_hz: bool, dpi: int) -> Path:
    """This start's settings for the guest: the display mode and text size, the drop folder for the desktop, and
    saves that wait to go back into Windows. The guest reads them from the image at logon."""
    settings = {"v": GUEST_VERSION, "width": int(width), "height": int(height), "hz": int(hz),
                "fixed_hz": bool(fixed_hz), "dpi": int(dpi)}
    entries = [("drop", paths.drop), ("saves", paths.saves_pending)]
    sig = {"settings": settings, **{name: _tree_sig(src) for name, src in entries}}

    def loose(root: Path) -> None:
        (root / CONFIG_MARKER).write_text("Gapbox settings for this start\n", encoding="utf-8")
        (root / "config.json").write_text(json.dumps(settings), encoding="utf-8")

    out = iso.cached(config_iso(paths), sig, "GAPBOX_CONFIG", entries, loose)
    grant_vm_access(out, "R")
    return out
