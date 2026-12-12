"""The file channel between the UI and the elevated runner: control.cmd in, state.json out."""
from __future__ import annotations

import ctypes
import json
import os
import time

from .paths import Paths


def proc_ctime(pid: int, kill_if: int = 0) -> int:
    """Creation time of a process (0 if gone). With kill_if, end it only when the creation time matches,
    so a reused pid never ends the wrong program."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.c_void_p] * 4
    k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    access = 0x1000 | (0x0001 if kill_if else 0)  # QUERY_LIMITED_INFORMATION | TERMINATE
    h = k.OpenProcess(access, False, pid)
    if not h:
        return 0
    created, other = ctypes.c_uint64(), ctypes.c_uint64()
    ok = k.GetProcessTimes(h, ctypes.byref(created), ctypes.byref(other), ctypes.byref(other), ctypes.byref(other))
    ct = created.value if ok else 0
    if kill_if and ct == kill_if:
        k.TerminateProcess(h, 1)
    k.CloseHandle(h)
    return ct


def write_state(paths: Paths, phase: str, detail: str = "", **extra) -> None:
    """Atomic write so the UI never reads half a file."""
    paths.run.mkdir(parents=True, exist_ok=True)
    data = {"phase": phase, "detail": detail, "pid": os.getpid(), "pid_ct": proc_ctime(os.getpid()), "ts": time.time()}
    data.update(extra)
    tmp = paths.state.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, paths.state)
    except OSError:
        pass  # the UI keeps the last state; the next write catches up


def read_state(paths: Paths) -> dict:
    try:
        return json.loads(paths.state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def send_control(paths: Paths, command: str) -> None:
    """Commands: LAUNCH <id> [hwnd], RESTART [hwnd], VIEWER <hwnd>, LOAD_NEW, WIPE, STOP, RELOAD, QUIT."""
    paths.run.mkdir(parents=True, exist_ok=True)
    tmp = paths.control.with_suffix(".tmp")
    tmp.write_text(command.strip() + "\n", encoding="utf-8")
    os.replace(tmp, paths.control)


def consume_control(paths: Paths) -> tuple[str, str]:
    """Take the pending command: (VERB, argument), or ("", "") when there is none."""
    taken = paths.control.with_suffix(".taken")
    try:
        os.replace(paths.control, taken)  # moved first, so a command written while this one is read is not lost
        text = taken.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return "", ""
    verb, _, arg = text.partition(" ")
    return verb.upper(), arg.strip()


def pending_control(paths: Paths) -> str:
    """The verb that waits to be taken, or ""."""
    try:
        return paths.control.read_text(encoding="utf-8-sig").partition(" ")[0].strip().upper()
    except OSError:
        return ""


def guest_command(paths: Paths, line: str) -> None:
    """Queue a line for the guest; the serial thread writes it to COM1, where the guest script reads it."""
    paths.run.mkdir(parents=True, exist_ok=True)
    with open(paths.input_queue, "ab") as f:
        f.write(line.rstrip("\n").encode("utf-8") + b"\n")
