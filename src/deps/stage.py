"""Put a game's runtime packages where the sandbox can pick them up.

Fetches what resolve.py lists, then places each file in <data_dir>\\stage\\deps\\<package>\\ and writes
<data_dir>\\stage\\deps\\manifest.json for src/guest/deps-install.ps1. .NET Framework 3.5 comes from the
Windows install media (sources\\sxs), so it needs no download.

  py -3 -I stage.py <game folder> [--data-dir D] [--media <iso or folder>]
  py -3 -I stage.py --ids id,id [--data-dir D] [--media ...]
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import data_dir, load_catalog, pkg_file  # noqa: E402
from fetch import cache_dir_for, fetch  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _place(src, dst):
    """Hard link when possible (same drive, no extra space), else copy."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        if dst.stat().st_size == src.stat().st_size:
            return
        os.replace(dst, dst.with_name(dst.name + ".old"))
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _find_media(ddir, media):
    if media:
        return Path(media)
    for rel in ("images/base.json", "base.json"):
        p = ddir / rel
        if p.is_file():
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
                for k in ("media", "iso"):
                    if rec.get(k) and Path(rec[k]).exists():
                        return Path(rec[k])
            except (OSError, ValueError):
                pass
    for sub in ("iso", "images", "cache"):
        isos = sorted((ddir / sub).glob("*.iso")) if (ddir / sub).is_dir() else []
        if isos:
            return isos[0]
    return None


def _ps(script, iso):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW,
                       env={**os.environ, "GAPBOX_ISO_PATH": str(iso)})
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"powershell exit {r.returncode}")
    return r.stdout.strip()


def sxs_payload(ddir, media):
    """Copy the NetFx3 payload from the install media into the cache once; returns the cached folder."""
    out = cache_dir_for(ddir) / "sxs"
    if out.is_dir() and any(out.glob("*netfx3*")):
        return out
    src = _find_media(ddir, media)
    if not src:
        raise RuntimeError(".NET 3.5 needs the Windows install media: pass --media <iso or folder>")
    if src.is_file():
        # The ISO is read as a file; it is never mounted on the host.
        import udf
        with udf.UdfImage(src) as img:
            sxs = img.find("sources/sxs")
            files = [e for e in (img.listdir(sxs) if sxs else []) if "netfx3" in e.name.lower()]
            if not files:
                raise RuntimeError(f"no NetFx3 payload in {src}\\sources\\sxs")
            out.mkdir(parents=True, exist_ok=True)
            for e in files:
                img.copy_file(e, out / e.name)
        return out
    sxs = src / "sources" / "sxs"
    files = [f for f in sxs.glob("*") if "netfx3" in f.name.lower()]
    if not files:
        raise RuntimeError(f"no NetFx3 payload in {sxs}")
    out.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy2(f, out / f.name)
    return out


def stage(ids, ddir=None, media=None, game=None, cat=None, progress=None):
    cat = cat or load_catalog()
    ddir = data_dir(ddir)
    cache = cache_dir_for(ddir)
    root = ddir / "stage" / "deps"
    pkgs = sorted((cat["by_id"][i] for i in ids), key=lambda p: p.get("order", 999))
    entries = []
    for pkg in pkgs:
        target = root / pkg["id"]
        if pkg["kind"] == "feature":
            src = sxs_payload(ddir, media)
            for f in src.iterdir():
                _place(f, target / "sxs" / f.name)
            name = "sxs"
        else:
            src = fetch(pkg, cache, progress)
            name = pkg_file(pkg)
            _place(src, target / name)
        entries.append({k: pkg.get(k) for k in ("id", "name", "kind", "arch", "order", "sha256", "silent_args", "ok_codes", "detect")}
                       | {"dir": pkg["id"], "file": name})
    manifest = {"schema": 1, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "game": str(game) if game else None, "packages": entries}
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(tmp, root / "manifest.json")
    return root / "manifest.json"


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    opt = lambda k: argv[argv.index(k) + 1] if k in argv else None
    ddir, media = opt("--data-dir"), opt("--media")
    if argv[0] == "--ids":
        ids, game = [i for i in argv[1].split(",") if i], None
    else:
        from resolve import resolve
        game = Path(argv[0])
        ids = [i["id"] for i in resolve(game, ddir)["install"]]
    try:
        path = stage(ids, ddir, media, game)
    except Exception as e:
        print(f"stage failed: {e}")
        return 1
    print(f"staged {len(ids)} package(s): {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
