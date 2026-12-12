"""Maintainer tool: refresh download links and pin SHA-256 + size for every catalog package.

.NET entries take the newest patch of their channel from Microsoft's release metadata (checked
against its published SHA-512); entries with only a vendor link get the link it redirects to.
Every file is downloaded once and must carry a valid signature when the entry names a signer.

  py -3 -I pin.py [--cache DIR] [--only id,id]
"""
import functools
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_catalog, pkg_file, save_catalog  # noqa: E402
from fetch import UA, cache_dir_for, download, sha256_of, signed_by  # noqa: E402

META = "https://dotnetcli.blob.core.windows.net/dotnet/release-metadata/{ch}/releases.json"


@functools.lru_cache(maxsize=None)
def _json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
        return json.load(r)


def dotnet_file(channel, rid):
    meta = _json(META.format(ch=channel))
    latest = meta["latest-release"]
    rel = next(r for r in meta["releases"] if r["release-version"] == latest)
    files = (rel.get("windowsdesktop") or {}).get("files", [])
    f = next(f for f in files if f.get("rid") == rid and f["name"].endswith(".exe"))
    return f["url"], f.get("hash", "").lower(), (rel.get("windowsdesktop") or {}).get("version", latest)


def main(argv):
    cache = Path(argv[argv.index("--cache") + 1]) if "--cache" in argv else cache_dir_for()
    only = set(argv[argv.index("--only") + 1].split(",")) if "--only" in argv else None
    cat = load_catalog()
    bad = 0
    for pkg in cat["packages"]:
        if pkg["kind"] == "feature" or (only and pkg["id"] not in only):
            continue
        sha512 = ""
        try:
            if pkg.get("channel"):
                url, sha512, ver = dotnet_file(pkg["channel"], pkg["rid"])
                pkg["url"], pkg["file"], pkg["version"] = url, url.rsplit("/", 1)[-1], ver
            dest = cache / pkg_file(pkg) if pkg.get("file") or pkg.get("url") else cache / (pkg["id"] + ".bin")
            final = download(pkg.get("url") or pkg["home"], dest)
            if not pkg.get("url"):
                pkg["url"] = final
            if sha512:
                h = hashlib.sha512()
                with open(dest, "rb") as f:
                    for b in iter(lambda: f.read(1 << 20), b""):
                        h.update(b)
                if h.hexdigest() != sha512:
                    raise ValueError("SHA-512 differs from Microsoft's release metadata")
            if pkg.get("signer") and not signed_by(dest, pkg["signer"]):
                raise ValueError(f"no valid signature from {pkg['signer']}")
            pkg["sha256"], pkg["size"] = sha256_of(dest), dest.stat().st_size
            print(f"{pkg['id']}: {pkg['sha256']} {pkg['size']}")
        except Exception as e:  # report every package, then fail at the end
            bad += 1
            print(f"{pkg['id']}: FAILED {e}")
        save_catalog(cat)
    print(f"pin: {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
