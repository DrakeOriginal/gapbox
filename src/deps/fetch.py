"""Download runtime packages on the host.

Files land in <data_dir>\\cache\\deps\\, are checked against the catalog's SHA-256 and resume after
an interrupted download. When the pinned link is gone the vendor's stable link is tried; a file from
there is only kept when it carries a valid signature from the catalog's signer.

  py -3 -I fetch.py <package id> [...] [--data-dir D]
  py -3 -I fetch.py --game <folder> [--data-dir D]       everything resolve.py says the game needs
"""
import hashlib
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import data_dir, load_catalog, pkg_file  # noqa: E402

UA = "Gapbox-deps/1"
CHUNK = 1 << 20


class FetchError(Exception):
    pass


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def download(url, dest, progress=None, timeout=60):
    """Download url to dest, resuming from dest.part. Returns the final URL after redirects."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": UA, **({"Range": f"bytes={have}-"} if have else {})})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if not (have and e.code == 416):
            raise
        os.replace(part, dest)  # the .part was already complete; the hash check decides if it is good
        return url
    with resp as r:
        if have and r.status != 206:
            have = 0  # server ignored the range: start over
        total = have + int(r.headers.get("Content-Length") or 0)
        with open(part, "ab" if have else "wb") as f:
            done = have
            for b in iter(lambda: r.read(CHUNK), b""):
                f.write(b)
                done += len(b)
                if progress:
                    progress(done, total)
        final = r.geturl()
    os.replace(part, dest)
    return final


def signed_by(path, signer):
    """True when Windows reports a valid Authenticode signature whose subject names signer."""
    if not signer or os.name != "nt":
        return False
    # The path goes in through the environment: -Command joins extra arguments into the script text.
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "$s = Get-AuthenticodeSignature -LiteralPath $env:GAPBOX_SIGN_PATH; "
           "if ($s.Status -eq 'Valid') { $s.SignerCertificate.Subject }"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                             env={**os.environ, "GAPBOX_SIGN_PATH": str(path)},
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return f"O={signer}," in out or out.strip().endswith(f"O={signer}") or f"CN={signer}," in out


def fetch(pkg, cache_dir, progress=None):
    """Make sure the package file is in cache_dir and matches its pin. Returns its path."""
    if pkg.get("kind") == "feature":
        return None  # comes from the install media, see stage.py
    dest = Path(cache_dir) / pkg_file(pkg)
    want = (pkg.get("sha256") or "").lower()
    if dest.is_file() and want and sha256_of(dest) == want:
        return dest
    errors = []
    if pkg.get("url"):
        try:
            download(pkg["url"], dest, progress)
            got = sha256_of(dest)
            if want and got == want:
                return dest
            errors.append(f"hash mismatch from {pkg['url']}: {got}")
        except OSError as e:
            errors.append(f"{pkg['url']}: {e}")
    if pkg.get("home") and not pkg["home"].startswith("media:"):
        try:
            download(pkg["home"], dest, progress)
            if signed_by(dest, pkg.get("signer")):
                return dest
            errors.append(f"file from {pkg['home']} has no valid {pkg.get('signer') or 'vendor'} signature")
        except OSError as e:
            errors.append(f"{pkg['home']}: {e}")
    if dest.exists():
        bad = dest.with_name(dest.name + ".rejected")
        os.replace(dest, bad)
    raise FetchError(f"{pkg['id']}: " + "; ".join(errors or ["no download link"]))


def cache_dir_for(ddir=None):
    return data_dir(ddir) / "cache" / "deps"


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    ddir = argv[argv.index("--data-dir") + 1] if "--data-dir" in argv else None
    cat = load_catalog()
    if argv[0] == "--game":
        from resolve import resolve
        ids = [i["id"] for i in resolve(Path(argv[1]), ddir, cat)["install"]]
    else:
        ids = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--data-dir")]
    cache = cache_dir_for(ddir)
    failed = 0
    for pid in ids:
        pkg = cat["by_id"].get(pid)
        if not pkg:
            print(f"{pid}: not in the catalog")
            failed += 1
            continue
        try:
            p = fetch(pkg, cache)
            print(f"{pid}: {p or 'from install media'}")
        except FetchError as e:
            print(f"failed: {e}")
            failed += 1
    print(json.dumps({"fetched": len(ids) - failed, "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
