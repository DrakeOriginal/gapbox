"""Fetch the guest drivers listed in drivers.json from their official GitHub releases.

  py -3 -I src/setup/drivers.py --verify-urls      HEAD each URL and compare sizes
  py -3 -I src/setup/drivers.py --fetch <data_dir>
  py -3 -I src/setup/drivers.py --notices          text for THIRD-PARTY-NOTICES

Every file is checked against its pinned SHA-256 before use.
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from setup.progress import SetupError, check_cancel, null_progress  # noqa: E402
from _gbxdata import read_json  # noqa: E402

MANIFEST = Path(__file__).with_name("drivers.json")
UA = "Gapbox-Setup"
TIMEOUT = 30


def load() -> list:
    return read_json(MANIFEST)["drivers"]


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def _get(url: str, dest: Path) -> None:
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(tmp, "wb") as f:
                while b := r.read(1 << 20):
                    f.write(b)
            os.replace(tmp, dest)
            return
        except (OSError, urllib.error.URLError):
            time.sleep(2 ** attempt)
    raise SetupError("base", f"Could not download {dest.name}.", "Check the internet connection and retry.")


def _safe_extract(zip_path: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    root = out.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            target = (out / m.filename).resolve()
            if root not in target.parents and target != root:
                raise SetupError("base", f"{zip_path.name} contains an unsafe path.")
        z.extractall(out)


def fetch_all(data_dir, progress=null_progress, cancel=None) -> list:
    """Downloads, verifies and unpacks every driver. Returns [{id, version, sha256, path}]."""
    data_dir = Path(data_dir)
    cache = data_dir / "cache" / "drivers"
    cache.mkdir(parents=True, exist_ok=True)
    items = load()
    result = []
    for n, d in enumerate(items):
        check_cancel(cancel, "base")
        progress("base", f"Getting {d['name']} {d['version']}", n, len(items))
        f = cache / d["url"].rsplit("/", 1)[1]
        if not (f.is_file() and _sha256(f) == d["sha256"]):
            _get(d["url"], f)
            if _sha256(f) != d["sha256"]:
                bad = cache / "_bad"
                bad.mkdir(exist_ok=True)
                os.replace(f, bad / f"{f.name}.{int(time.time())}")  # kept for inspection
                raise SetupError("base", f"{d['name']} failed its integrity check.",
                                 "The release may have been changed upstream; update drivers.json.")
        out = data_dir / "drivers" / d["id"]
        if d["kind"] == "zip":
            _safe_extract(f, out)
            path = out
        else:
            out.mkdir(parents=True, exist_ok=True)
            path = out / f.name
            if not path.exists():
                os.link(f, path)  # same data_dir volume, so a hard link instead of a copy
        result.append({"id": d["id"], "version": d["version"], "path": str(path), "sha256": d["sha256"]})
    progress("base", "Drivers ready", len(items), len(items))
    return result


def notices() -> str:
    parts = []
    for d in load():
        parts.append(f"{d['name']} {d['version']}\n{d['project_url']}\nLicense: {d['license']}\n{d['copyright']}\n")
    return "\n".join(parts)


def verify_urls() -> list:
    out = []
    for d in load():
        try:
            req = urllib.request.Request(d["url"], method="HEAD", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                size = int(r.headers.get("Content-Length") or -1)
        except (OSError, urllib.error.URLError) as e:
            size = str(e)
        out.append({"id": d["id"], "size": size, "ok": size == d["size"]})
    return out


def main(argv):
    if "--verify-urls" in argv:
        res = verify_urls()
        print(json.dumps(res, indent=1))
        return 0 if all(r["ok"] for r in res) else 1
    if "--notices" in argv:
        print(notices())
        return 0
    if "--fetch" in argv:
        from setup.progress import ConsoleProgress
        print(json.dumps(fetch_all(argv[argv.index("--fetch") + 1], ConsoleProgress()), indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
