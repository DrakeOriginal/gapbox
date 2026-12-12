"""The shared-memory ring: one 128 MiB section the guest writes frames into and the viewer reads.

The host creates the section, HCS maps the same section into the VM as a shared memory region, and the viewer
opens it by name. The header layout is defined in src/guest/native/ring.h."""
from __future__ import annotations

import ctypes
import logging
import struct
from ctypes import wintypes

from ..paths import RING_HOST_NAME

log = logging.getLogger("gapbox")

RING_BYTES = 128 << 20
MIN_W, MIN_H, MAX_W, MAX_H = 640, 480, 3840, 2160   # capture.cpp read_config and ring.h GB_MAX_WIDTH/HEIGHT
GB_HOST_MAGIC = 0x31474E52584F4247   # ring.h: written by the host so the guest knows the region is live
OFF_MAGIC, OFF_HOST_HZ = 0, 144

PAGE_READWRITE = 0x04
SEC_COMMIT = 0x08000000
FILE_MAP_ALL_ACCESS = 0xF001F
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
# SYSTEM and Administrators: full; the VM worker group: full (it maps the section into the guest);
# interactive accounts: read, so the non-elevated viewer can show frames.
RING_SDDL = "D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;S-1-5-83-0)(A;;GR;;;IU)"


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_k32.CreateFileMappingW.restype = wintypes.HANDLE
_k32.CreateFileMappingW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR]
_k32.MapViewOfFile.restype = ctypes.c_void_p
_k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
_k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]


class Ring:
    """Holds the section open for the life of the runner: if the last handle closes, the guest loses its ring."""

    def __init__(self) -> None:
        self.handle = None
        self.view = None

    def open(self, host_hz: int) -> None:
        if not self.handle:
            sd = ctypes.c_void_p()
            if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(RING_SDDL, 1, ctypes.byref(sd), None):
                raise OSError(ctypes.get_last_error(), "ring security descriptor")
            sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), sd, False)
            h = _k32.CreateFileMappingW(INVALID_HANDLE_VALUE, ctypes.byref(sa), PAGE_READWRITE | SEC_COMMIT,
                                        0, RING_BYTES, RING_HOST_NAME)
            ctypes.windll.kernel32.LocalFree(sd)
            if not h:
                raise OSError(ctypes.get_last_error(), "CreateFileMapping " + RING_HOST_NAME)
            view = _k32.MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, RING_BYTES)
            if not view:
                err = ctypes.get_last_error()
                _k32.CloseHandle(h)
                raise OSError(err, "MapViewOfFile " + RING_HOST_NAME)
            self.handle, self.view = h, view
        self.reset(host_hz)

    def reset(self, host_hz: int) -> None:
        """Clear the ring for a new VM so the viewer never shows the previous session's last frame."""
        ctypes.memset(self.view, 0, RING_BYTES)
        ctypes.memmove(self.view + OFF_MAGIC, struct.pack("<QQ", GB_HOST_MAGIC, RING_BYTES), 16)
        ctypes.memmove(self.view + OFF_HOST_HZ, struct.pack("<I", int(host_hz)), 4)
        log.info("ring %s ready (%d MiB, host %d Hz)", RING_HOST_NAME, RING_BYTES >> 20, host_hz)

    def close(self) -> None:
        if self.view:
            _k32.UnmapViewOfFile(self.view)
        if self.handle:
            _k32.CloseHandle(self.handle)
        self.handle = self.view = None


def host_display() -> tuple[int, int, int]:
    """(width, height, refresh) of the largest attached monitor; the guest renders at that size."""
    user32 = ctypes.windll.user32
    best = (0, 0, 0)
    dev = 0
    while True:
        # DISPLAY_DEVICEW is 840 bytes; DeviceName is the first WCHAR[32] after cb.
        dd = ctypes.create_string_buffer(840)
        struct.pack_into("<I", dd, 0, 840)
        if not user32.EnumDisplayDevicesW(None, dev, dd, 0):
            break
        dev += 1
        flags = struct.unpack_from("<I", dd, 4 + 64 + 256)[0]
        if not flags & 0x1:   # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        name = ctypes.wstring_at(ctypes.addressof(dd) + 4, 32).split("\0", 1)[0]
        dm = ctypes.create_string_buffer(220)
        struct.pack_into("<H", dm, 68, 220)
        if user32.EnumDisplaySettingsW(name, -1, dm):   # ENUM_CURRENT_SETTINGS
            w, h = struct.unpack_from("<II", dm, 172)
            hz = struct.unpack_from("<I", dm, 184)[0]
            if w * h > best[0] * best[1]:
                best = (w, h, hz)
    if best[0]:
        return best[0], best[1], best[2] if best[2] > 1 else 60
    user32.GetDC.restype = ctypes.c_void_p
    hdc = user32.GetDC(None)
    hz = ctypes.windll.gdi32.GetDeviceCaps(ctypes.c_void_p(hdc), 116)   # VREFRESH
    user32.ReleaseDC(None, ctypes.c_void_p(hdc))
    return user32.GetSystemMetrics(0) or 1920, user32.GetSystemMetrics(1) or 1080, hz if hz > 1 else 60


def display_for(cfg: dict) -> tuple[int, int, int]:
    """Resolution and refresh from config: "auto" is the game area at the last start, "screen" the host monitor."""
    w, h, hz = host_display()
    res = str(cfg.get("resolution") or "auto").lower()
    if res == "auto":
        res = str(cfg.get("window_size") or "").lower()
    if "x" in res:
        try:
            w, h = (int(v) for v in res.split("x", 1))
        except ValueError:
            log.warning("bad resolution %r in config, using the monitor size", res)
    rate = str(cfg.get("refresh_hz"))
    if rate.isdecimal():
        hz = int(rate)
    w, h = max(1, w), max(1, h)
    # Scaled into the guest's limits with the shape kept, so a fitted picture still has no black bars.
    s = min(1.0, MAX_W / w, MAX_H / h)
    s = max(s, MIN_W / w, MIN_H / h) if s == 1.0 else s
    w, h = round(w * s), round(h * s)
    # Width a multiple of 8 and height even, which every display mode list takes; the viewer fills the small rest.
    return max(MIN_W, min(MAX_W, w // 8 * 8)), max(MIN_H, min(MAX_H, h // 2 * 2)), max(30, hz)
