"""Download the official Windows 11 Enterprise LTSC 2024 evaluation ISO from Microsoft.

  py -3 -I src/setup/winimage.py --verify-url          HEAD request, checks the size
  py -3 -I src/setup/winimage.py --download --dest D:\\Gapbox\\cache
  py -3 -I src/setup/winimage.py --hash <file.iso>

Downloads in parallel chunks and resumes from a .part file plus a JSON list of finished chunks.
Microsoft publishes no hash for this ISO, so the pinned SHA-256 below is the reference.
"""
import hashlib
import http.client
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from setup.progress import Cancelled, SetupError, human_bytes, null_progress  # noqa: E402

URL = ("https://software-static.download.prss.microsoft.com/dbazure/888969d5-f34g-4e03-ac9d-1f9786c66749/"
       "26100.1742.240906-0331.ge_release_svc_refresh_CLIENT_LTSC_EVAL_x64FRE_en-us.iso")
FILENAME = "win11_ltsc_2024_eval_26100.1742_x64_en-us.iso"
SIZE = 5112850432
SHA256 = "67cec5865eaa037a72ddc633a717a10a2bed50778862267223ddb9c60ef5da68"
BUILD = "26100.1742"

WORKERS = 16               # measured 2026-12-12: 8 = 12.7 MB/s, 16 = 24.8 MB/s, 32 = 19.5 MB/s
CHUNK = 64 * 1024 * 1024
BLOCK = 1024 * 1024
TIMEOUT = 30
RETRIES = 6
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Gapbox-Setup"


def _request(url, method="GET", headers=None):
    h = {"User-Agent": UA}
    h.update(headers or {})
    return urllib.request.Request(url, method=method, headers=h)


def head(url=URL) -> dict:
    with urllib.request.urlopen(_request(url, "HEAD"), timeout=TIMEOUT) as r:
        return {"status": r.status, "size": int(r.headers.get("Content-Length") or -1),
                "ranges": r.headers.get("Accept-Ranges", ""), "type": r.headers.get("Content-Type", "")}


def sha256_file(path, progress=null_progress, cancel=None) -> str:
    h = hashlib.sha256()
    total = Path(path).stat().st_size
    done = 0
    with open(path, "rb") as f:
        while chunk := f.read(8 * BLOCK):
            if cancel is not None and cancel.is_set():
                raise Cancelled("image")
            h.update(chunk)
            done += len(chunk)
            progress("image", "Checking the download", done, total)
    return h.hexdigest()


def _set_sparse(f, on: bool, size: int = 0) -> None:
    """Python's truncate() writes the zeros itself on Windows (5-26 s for the 5 GB .part before the first byte).
    A sparse file sized with SetEndOfFile grows for free; the flag is cleared again once every chunk is written."""
    if os.name != "nt":
        if size:
            f.truncate(size)
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    flag, ret = ctypes.c_ubyte(1 if on else 0), wintypes.DWORD()
    h = msvcrt.get_osfhandle(f.fileno())
    k32.DeviceIoControl(h, 0x000900C4,  # FSCTL_SET_SPARSE
                        ctypes.byref(flag), 1, None, 0, ctypes.byref(ret), None)  # best effort: a plain file works too
    if size:
        k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wintypes.DWORD]
        k32.SetEndOfFile.argtypes = [wintypes.HANDLE]
        if not (k32.SetFilePointerEx(h, size, None, 0) and k32.SetEndOfFile(h)):
            f.truncate(size)


def _move_aside(p: Path) -> None:
    if not p.exists():
        return
    d = p.parent / "superseded" / time.strftime("%Y-%m-%d")
    d.mkdir(parents=True, exist_ok=True)
    os.replace(p, d / f"{p.name}.{time.strftime('%H%M%S')}")


def _connect(url):
    u = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.netloc, timeout=TIMEOUT), (u.path + ("?" + u.query if u.query else ""))


class _Hasher(threading.Thread):
    """Hashes the .part file in order while later chunks still download, so no second pass is needed."""

    def __init__(self, part: Path, done: set, cancel):
        super().__init__(daemon=True)
        self.part, self.done, self.cancel = part, done, cancel
        self.cond = threading.Condition()
        self.h, self.pos, self.failed, self.stop = hashlib.sha256(), 0, None, False

    def mark(self, off: int) -> None:
        with self.cond:
            self.done.add(off)
            self.cond.notify()

    def run(self):
        try:
            with open(self.part, "rb") as f:
                while self.pos < SIZE:
                    with self.cond:
                        while self.pos not in self.done and not self.stop:
                            self.cond.wait(1)
                        if self.stop:
                            return
                    f.seek(self.pos)
                    left = min(CHUNK, SIZE - self.pos)
                    while left:
                        buf = f.read(min(8 * BLOCK, left))
                        if not buf:
                            raise OSError("short read while hashing")
                        self.h.update(buf)
                        left -= len(buf)
                    self.pos += min(CHUNK, SIZE - self.pos)
        except BaseException as e:  # noqa: BLE001 - reported to the caller through .failed
            self.failed = e

    def digest(self) -> str:
        self.join()
        if self.failed is not None:
            raise self.failed
        return self.h.hexdigest()


class _State:
    """Finished chunk offsets, saved next to the .part file so a stopped download resumes."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        try:
            d = json.loads(path.read_text())
            self.done = set(d["done"]) if d.get("url") == URL and d.get("size") == SIZE else set()
        except (OSError, ValueError, KeyError):
            self.done = set()

    def mark(self, off: int) -> None:
        with self.lock:
            self.done.add(off)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"url": URL, "size": SIZE, "chunk": CHUNK, "done": sorted(self.done)}))
            os.replace(tmp, self.path)


def download(dest_dir, progress=null_progress, cancel=None, url=URL) -> Path:
    """Downloads into dest_dir and returns the verified ISO path. Safe to call again after a stop."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / FILENAME
    if final.is_file() and final.stat().st_size == SIZE:
        progress("image", "Windows image already downloaded", SIZE, SIZE)
        return final
    part = final.with_name(final.name + ".part")
    state = _State(final.with_name(final.name + ".part.json"))
    if not part.exists() or part.stat().st_size != SIZE:
        state.done = set()
        with open(part, "wb") as f:
            _set_sparse(f, True, SIZE)  # workers write at their own offsets
    chunks = [o for o in range(0, SIZE, CHUNK) if o not in state.done]
    lock = threading.Lock()
    hasher = _Hasher(part, set(state.done), cancel)
    hasher.start()
    local = threading.local()
    got = {"bytes": sum(min(CHUNK, SIZE - o) for o in state.done)}
    t0, base = time.monotonic(), got["bytes"]
    last = [0.0]

    def report():
        now = time.monotonic()
        if now - last[0] < 0.25:  # seconds between progress updates
            return
        last[0] = now
        dt = max(now - t0, 0.001)
        speed = (got["bytes"] - base) / dt
        progress("image", f"Downloading Windows 11 ({human_bytes(speed)}/s)", got["bytes"], SIZE)

    def fetch(off):
        end = min(off + CHUNK, SIZE) - 1
        for attempt in range(RETRIES):
            pos = off
            try:
                # One keep-alive connection per worker: no new TLS handshake for every chunk.
                if getattr(local, "conn", None) is None:
                    local.conn, local.path = _connect(url)
                local.conn.request("GET", local.path, headers={"User-Agent": UA, "Range": f"bytes={off}-{end}"})
                r = local.conn.getresponse()
                if r.status != 206:
                    r.read()
                    raise SetupError("image", "The download server does not support resuming.")
                with open(part, "r+b") as f:
                    f.seek(off)
                    while pos <= end:
                        if cancel is not None and cancel.is_set():
                            raise Cancelled("image")
                        buf = r.read(BLOCK)
                        if not buf:
                            break
                        f.write(buf)
                        pos += len(buf)
                        with lock:
                            got["bytes"] += len(buf)
                            report()
                if pos > end:
                    state.mark(off)
                    hasher.mark(off)
                    return
                raise OSError("short read")
            except (OSError, urllib.error.URLError, http.client.HTTPException):
                if getattr(local, "conn", None) is not None:
                    local.conn.close()
                    local.conn = None
                with lock:
                    got["bytes"] -= pos - off
                time.sleep(min(2 ** attempt, 30))
        raise SetupError("image", "The Windows download keeps failing.",
                         "Check the internet connection and start setup again; it resumes where it stopped.")

    report()
    with ThreadPoolExecutor(WORKERS) as pool:
        futs = [pool.submit(fetch, o) for o in chunks]
        try:
            for fu in as_completed(futs):
                fu.result()
        except BaseException:
            if cancel is not None:
                cancel.set()
            with hasher.cond:
                hasher.stop = True
            raise
    progress("image", "Checking the download", SIZE, SIZE)
    digest = hasher.digest()
    if digest != SHA256:
        _move_aside(part)
        _move_aside(state.path)
        raise SetupError("image", "The downloaded Windows image is damaged (hash mismatch).",
                         "Start setup again to download it fresh.")
    with open(part, "r+b") as f:
        _set_sparse(f, False)  # every range is written; Hyper-V gets an ordinary file
    os.replace(part, final)
    _move_aside(state.path)
    return final


def verify_file(path, progress=null_progress, cancel=None) -> bool:
    p = Path(path)
    return p.is_file() and p.stat().st_size == SIZE and sha256_file(p, progress, cancel) == SHA256


def main(argv):
    if "--verify-url" in argv:
        try:
            h = head()
        except (OSError, urllib.error.URLError) as e:
            print(json.dumps({"ok": False, "error": str(e), "url": URL}))
            return 1
        ok = h["status"] == 200 and h["size"] == SIZE
        print(json.dumps({"ok": ok, "expected": SIZE, **h, "url": URL}))
        return 0 if ok else 1
    if "--hash" in argv:
        p = argv[argv.index("--hash") + 1]
        d = sha256_file(p)
        print(json.dumps({"file": p, "sha256": d, "match": d == SHA256}))
        return 0 if d == SHA256 else 1
    if "--download" in argv:
        from setup.progress import ConsoleProgress
        dest = argv[argv.index("--dest") + 1] if "--dest" in argv else "."
        print(download(dest, ConsoleProgress()))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
