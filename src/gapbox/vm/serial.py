"""COM1 over a named pipe: the guest's log lines come in, guest commands go out.

The guest script prints its log to COM1 and reads commands such as CMD:shutdown and CMD:launch from it."""
from __future__ import annotations

import ctypes
import logging
import re
import threading
import time
from ctypes import wintypes

from ..paths import COM1_PIPE, Paths

log = logging.getLogger("gapbox")

READY_MARKER = "[GAPBOX] READY"
PIPE_ACCESS_DUPLEX = 3
PIPE_TYPE_BYTE_WAIT = 0
ERROR_PIPE_CONNECTED = 535
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_k32.CreateNamedPipeW.restype = wintypes.HANDLE
_k32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
_k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
_k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]


def game_exit_text(line: str) -> str | None:
    """What a guest log line says about the game's end: a text, "" when the game runs, None for any other line."""
    if re.search(r"\[GAME\] (started|running)\b", line):
        return ""
    if re.search(r"\[GAME\] crashed\b", line):
        return "The game crashed."
    m = re.search(r"\[GAME\] exited\b.*?\bcode=(-?\w*)(.*)", line)
    if m:
        if m[1] == "0" and "crash-report=yes" not in m[2]:
            return "The game has ended."
        # Windows ends a crashed program with an error status, which reads as a negative number.
        if m[1].startswith("-") or "crash-report=yes" in m[2]:
            return f"The game crashed (code {m[1]})."
        return f"The game closed with an error (code {m[1] or 'unknown'})."
    m = re.search(r"\[GAME\] missing (.+)", line)
    if m:
        return f"The game could not start: {m[1].strip()} is missing."
    if "[GAME] no game.json" in line or "[GAME] refused exe" in line:
        return "The game could not start: its program file was not found."
    return None


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


class SerialLink:
    """One session's COM1 pipe. Created before the VM so the worker process finds it when it starts."""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths
        self.seen = False          # any byte from the guest yet
        self.ready = False         # the guest script reported READY
        self.ready_at = 0.0        # time.time() of READY
        self.game_exit = ""        # how the game ended by itself; empty while it runs
        self.game_running = False  # the guest reported a game and not yet its end
        self.version = 0           # the guest script's version from READY (v=N); 0 = an old script
        self.tools_synced = ""     # what the guest copied from the game image (an old script says it just after READY) ("[TOOLS] synced=...")
        self.saves_restored = False  # the guest put the waiting saves back ("[SAVES] restored")
        self.saves_saved = False   # the guest wrote the profile to the saves disk ("[SAVES] saved")
        self._stop = threading.Event()
        self._handle = None
        self._thread = None
        self._sd = ctypes.create_string_buffer(64)

    def start(self) -> None:
        # A NULL DACL: the pipe is opened by the VM worker process, which runs under its own virtual account.
        _adv.InitializeSecurityDescriptor(self._sd, 1)
        _adv.SetSecurityDescriptorDacl(self._sd, True, None, False)
        sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), ctypes.addressof(self._sd), False)
        h = _k32.CreateNamedPipeW(COM1_PIPE, PIPE_ACCESS_DUPLEX, PIPE_TYPE_BYTE_WAIT, 1, 8192, 8192, 0, ctypes.byref(sa))
        if not h or h == INVALID_HANDLE_VALUE:
            raise OSError(ctypes.get_last_error(), "CreateNamedPipe " + COM1_PIPE)
        self._handle = h
        try:
            self._queue_pos = self.paths.input_queue.stat().st_size
        except OSError:
            self._queue_pos = 0
        self._thread = threading.Thread(target=self._run, name="com1", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        h, self._handle = self._handle, None
        if h:
            # A guest that never opened COM1 leaves _run blocked in a synchronous ConnectNamedPipe, and Disconnect/
            # CloseHandle on that handle wait behind it forever. Connecting as a client releases it.
            c = _k32.CreateFileW(COM1_PIPE, 0xC0000000, 0, None, 3, 0, None)
            if c and c != INVALID_HANDLE_VALUE:
                _k32.CloseHandle(c)
            _k32.DisconnectNamedPipe(h)
            _k32.CloseHandle(h)
        if self._thread:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        # The firmware and Windows may each open COM1, so every connection is served in turn.
        h = self._handle
        while not self._stop.is_set():
            # Blocks until the VM opens COM1; stop() connects to the pipe itself to release it.
            if not _k32.ConnectNamedPipe(h, None) and ctypes.get_last_error() != ERROR_PIPE_CONNECTED:
                if not self._stop.is_set():
                    log.warning("COM1 connect failed: %d", ctypes.get_last_error())
                return
            if self._stop.is_set():
                return
            log.info("COM1 connected")
            self.game_running = False   # a fresh Windows; the guest reports a game again when it starts
            self._serve(h)
            if not self._stop.is_set():
                log.info("COM1 closed")
                _k32.DisconnectNamedPipe(h)

    def _serve(self, h) -> None:
        """Read and write one connection until the VM closes its end."""
        buf = ctypes.create_string_buffer(8192)
        pending = b""
        while not self._stop.is_set():
            avail = wintypes.DWORD(0)
            if not _k32.PeekNamedPipe(h, None, 0, None, ctypes.byref(avail), None):
                break
            if avail.value:
                got = wintypes.DWORD(0)
                if not _k32.ReadFile(h, buf, min(avail.value, 8192), ctypes.byref(got), None):
                    break
                pending += buf.raw[:got.value]
                self.seen = True
                *lines, pending = pending.replace(b"\r", b"").split(b"\n")
                self._log_lines(lines)
            elif not self._forward_queue(h):
                time.sleep(0.015)
        if pending:
            self._log_lines([pending])

    def _log_lines(self, lines: list[bytes]) -> None:
        if not lines:
            return
        text = [ln.decode("utf-8", "replace") for ln in lines]
        for t in text:
            log.info("[guest] %s", t)
            if READY_MARKER in t:
                m = re.search(r"\bv=(\d+)", t)
                self.version = int(m.group(1)) if m else 0
                self.ready = True
                self.ready_at = time.time()
            if "[TOOLS] synced=" in t:
                self.tools_synced = t.split("[TOOLS] synced=", 1)[1].strip()
            if "[SAVES] restored" in t:
                self.saves_restored = True
            if "[SAVES] saved" in t:
                self.saves_saved = True
            change = game_exit_text(t)
            if change is not None:
                # A crashed game stays on screen with Windows' crash message until it reports "exited".
                self.game_running = not change or (self.game_running and "[GAME] crashed" in t)
                after = change.startswith(("The game has ended", "The game closed"))
                if not (after and self.game_exit.startswith("The game crashed")):
                    self.game_exit = change
        try:
            with open(self.paths.guest_log, "a", encoding="utf-8") as f:
                f.write("".join(time.strftime("%H:%M:%S ") + t + "\n" for t in text))
        except OSError:
            pass

    def _forward_queue(self, h) -> bool:
        """Send what was appended to the input queue file since the last call; True when there was something."""
        try:
            size = self.paths.input_queue.stat().st_size
        except OSError:
            return False
        if size < self._queue_pos:
            self._queue_pos = 0
        if size == self._queue_pos:
            return False
        with open(self.paths.input_queue, "rb") as f:
            f.seek(self._queue_pos)
            data = f.read(size - self._queue_pos)
        self._queue_pos = size
        wrote = wintypes.DWORD(0)
        _k32.WriteFile(h, data, len(data), ctypes.byref(wrote), None)
        return True
