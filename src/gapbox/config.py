"""Settings (data_dir\\config.json) and the per-install guest account."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import secrets
import subprocess
import winreg
from pathlib import Path

from .paths import GUEST_USER, Paths, default_data_dir

log = logging.getLogger("gapbox")

NO_WINDOW = 0x08000000
MAX_VM_MEMORY_MB = 16384
DEFAULT_DISK_GB = 128     # the sandbox's Windows+games disk; dynamic, so it only uses what is written
MIN_DISK_GB = 64          # Windows plus a little room; below this a single game can fill it

DEFAULTS: dict = {
    "data_dir": "",
    "disk_gb": DEFAULT_DISK_GB,  # chosen at setup; takes effect on a fresh base build or "Rebuild Windows"
    "vm_memory_mb": "auto",   # half of host RAM, at most 16 GB, leaving 4 GB free
    "vm_cpus": "auto",        # host logical cores minus 2, so the host and the viewer stay responsive
    "resolution": "auto",     # "auto" = fit the game area (window_size), "screen" = the largest monitor, or "WxH"
    "window_size": "",        # the game area in pixels at the last start; "auto" uses it so there are no black bars
    "refresh_hz": "auto",     # "auto" = that monitor's refresh rate
    "gpu": "auto",            # "auto" = GPU paravirtualization, "off" = software display
    "audio": True,
    "controller": True,
    "games": [],              # [{id, name, folder, exe, args, deps_done}]
    "setup_stage": "",
    "rebuild_base": False,      # set by "Rebuild Windows"; setup then builds a new base image
    "defender_exclude": False,  # leave the disk images out of Defender scans
}


def resolve_paths(data_dir: str | os.PathLike | None = None) -> Paths:
    """The data folder from the argument, else from the default config file, else the default."""
    if data_dir:
        return Paths(Path(data_dir))
    default = Paths(default_data_dir())
    try:
        moved = json.loads(default.config.read_text(encoding="utf-8-sig")).get("data_dir")
        if moved:
            return Paths(Path(moved))
    except (OSError, ValueError):
        pass
    return default


def load(paths: Paths) -> dict:
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(paths.config.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            cfg.update(data)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        log.warning("config.json unreadable, using defaults: %s", e)
    return cfg


def save(paths: Paths, cfg: dict) -> None:
    paths.config.parent.mkdir(parents=True, exist_ok=True)
    tmp = paths.config.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, paths.config)


RESOLUTIONS = (("auto", "Fit window"), ("screen", "Screen size"), ("1280x720", "1280 x 720"),
               ("1600x900", "1600 x 900"), ("1920x1080", "1920 x 1080"), ("2560x1440", "2560 x 1440"),
               ("3840x2160", "3840 x 2160"))


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _memory_mb() -> tuple[int, int, int]:
    """(total RAM, free RAM, free commit)."""
    ms = _MemoryStatus()
    ms.dwLength = ctypes.sizeof(ms)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        return ms.ullTotalPhys >> 20, ms.ullAvailPhys >> 20, ms.ullAvailPageFile >> 20
    return 8192, 8192, 8192


def host_memory_mb() -> int:
    return _memory_mb()[0]


def auto_memory_mb(total: int, free: int, commit: int) -> int:
    return max(4096, min(total // 2, free - 4096, commit - 4096))


def free_memory_mb() -> int:
    """What programs can still take: the smaller of free RAM and free commit."""
    return min(_memory_mb()[1:])


def host_dpi() -> int:
    """The host's text scale; the guest uses the same."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop\WindowMetrics") as k:
            return max(96, min(288, int(winreg.QueryValueEx(k, "AppliedDPI")[0])))
    except (OSError, ValueError):
        return 120


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def vm_memory_mb(cfg: dict) -> int:
    mb = _as_int(cfg.get("vm_memory_mb")) or auto_memory_mb(*_memory_mb())
    # HCS wants a multiple of 2 MB; 256 MB steps satisfy that.
    return max(2048, min(MAX_VM_MEMORY_MB, mb) // 256 * 256)


def vm_cpus(cfg: dict) -> int:
    host = os.cpu_count() or 4
    n = _as_int(cfg.get("vm_cpus")) or host - 2
    return max(2, min(host, n))


def disk_gb(cfg: dict) -> int:
    """How big the sandbox's Windows+games disk may grow, in GB. Clamped to a safe floor."""
    return max(MIN_DISK_GB, _as_int(cfg.get("disk_gb")) or DEFAULT_DISK_GB)


def find_game(cfg: dict, game_id: str) -> dict | None:
    for g in cfg.get("games") or []:
        if isinstance(g, dict) and str(g.get("id")) == str(game_id):
            return g
    return None


def _lock_to_admins(path: Path) -> None:
    # Only Administrators and SYSTEM may read the guest account file; inheritance off so nothing widens it later.
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"],
                   capture_output=True, text=True, creationflags=NO_WINDOW)


def guest_account(paths: Paths) -> dict:
    """The guest login, created on first use with a random password."""
    try:
        return json.loads(paths.guest_account.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    paths.secrets.mkdir(parents=True, exist_ok=True)
    _lock_to_admins(paths.secrets)
    account = {"user": GUEST_USER, "password": secrets.token_urlsafe(18)}
    tmp = paths.guest_account.with_suffix(".tmp")
    tmp.write_text(json.dumps(account), encoding="utf-8")
    os.replace(tmp, paths.guest_account)
    return account
