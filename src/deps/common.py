"""Shared helpers for the dependency system: catalog, data folder, base image record."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATALOG = HERE / "catalog.json"

_SRC = str(HERE.parent)
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
from _gbxdata import read_json  # noqa: E402


def load_catalog(path=CATALOG):
    cat = read_json(path)
    cat["by_id"] = {p["id"]: p for p in cat["packages"]}
    return cat


def save_catalog(cat, path=CATALOG):
    out = {k: v for k, v in cat.items() if k != "by_id"}
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def data_dir(explicit=None):
    """Explicit argument, then GAPBOX_DATA_DIR, then the app config, then %ProgramData%\\Gapbox."""
    if explicit:
        return Path(explicit)
    if os.environ.get("GAPBOX_DATA_DIR"):
        return Path(os.environ["GAPBOX_DATA_DIR"])
    src = HERE.parent
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    try:
        from gapbox import config
    except ImportError:  # the deps scripts also run without the app beside them
        return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Gapbox"
    return config.resolve_paths().data_dir


def base_packages(cat, ddir):
    """Package ids already inside the base image: base.json 'deps' when present, else the catalog's in_base flags."""
    for rel in ("images/base.json", "base.json"):
        p = Path(ddir) / rel
        if p.is_file():
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                break
            deps = rec.get("deps") or rec.get("packages")
            if isinstance(deps, list):
                return {d if isinstance(d, str) else d.get("id") for d in deps} - {None}
            break
    return {p["id"] for p in cat["packages"] if p.get("in_base")}


def pkg_file(pkg):
    """Cache file name for a package; .NET entries get theirs from the pinned url."""
    if pkg.get("file"):
        return pkg["file"]
    url = pkg.get("url") or ""
    return url.rsplit("/", 1)[-1] or pkg["id"] + ".bin"
