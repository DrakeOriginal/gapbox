"""Scan a game folder for what it needs at run time.

Collects, read only: PE imports (normal and delay-load) of every .exe/.dll, .NET facts
(CLR metadata version, target framework, referenced assemblies, runtimeconfig.json),
and redistributable installers the game ships itself (_CommonRedist, Redist, ...).

Usage: py -3 -I scan.py <game folder> [--json]
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_catalog  # noqa: E402
from pe import read_pe  # noqa: E402

BIN_EXT = {".exe", ".dll"}
MAX_BINARIES = 20000
MAX_BIN_SIZE = 2 << 30


def _walk(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            yield Path(dirpath) / name


def scan(folder, cat=None):
    cat = cat or load_catalog()
    root = Path(folder)
    redist_dirs = set(cat["rules"]["redist_dirs"])
    present = set()          # dll names shipped anywhere in the folder
    binaries, redist_files, runtimeconfigs = [], [], []
    for p in _walk(root):
        rel = p.relative_to(root)
        low = p.name.lower()
        in_redist = any(part.lower() in redist_dirs for part in rel.parts[:-1])
        if in_redist and p.suffix.lower() in (".exe", ".msi", ".zip", ".cab"):
            redist_files.append(str(rel))
            continue
        if low.endswith(".runtimeconfig.json"):
            runtimeconfigs.append(p)
            continue
        if p.suffix.lower() not in BIN_EXT:
            continue
        if low.endswith(".dll"):
            present.add(low)
        if in_redist or len(binaries) >= MAX_BINARIES:
            continue
        try:
            if p.stat().st_size > MAX_BIN_SIZE:
                continue
        except OSError:
            continue
        binaries.append(p)

    facts = {"folder": str(root), "binaries": 0, "imports": {}, "managed": [], "runtimeconfigs": [],
             "redist_files": sorted(redist_files), "present_dlls": sorted(present), "hints": []}
    for p in binaries:
        pe = read_pe(p)
        if pe is None:
            continue
        facts["binaries"] += 1
        rel = str(p.relative_to(root))
        for dll in set(pe.imports) | set(pe.delay_imports):
            e = facts["imports"].setdefault(dll, {"arch": [], "by": []})
            if pe.machine not in e["arch"]:
                e["arch"].append(pe.machine)
            if len(e["by"]) < 5:
                e["by"].append(rel)
        if pe.managed:
            refs = [(n, v) for n, v in pe.assembly_refs
                    if n in ("mscorlib", "System.Runtime", "netstandard", "System.Private.CoreLib") or n.startswith("Microsoft.Xna.")]
            facts["managed"].append({"file": rel, "arch": pe.machine, "clr": pe.clr_version,
                                     "tfm": pe.target_framework, "refs": refs, "name": pe.assembly_name})
    for rc in runtimeconfigs:
        try:
            opts = json.loads(rc.read_text(encoding="utf-8-sig")).get("runtimeOptions", {})
        except (OSError, ValueError):
            continue
        fws = opts.get("frameworks") or ([opts["framework"]] if opts.get("framework") else [])
        host = rc.with_name(rc.name[: -len(".runtimeconfig.json")] + ".exe")
        hpe = read_pe(host) if host.is_file() else None
        facts["runtimeconfigs"].append({
            "file": str(rc.relative_to(root)),
            "frameworks": [(f.get("name", ""), f.get("version", "")) for f in fws],
            "self_contained": bool(opts.get("includedFrameworks")),
            "arch": hpe.machine if hpe else "x64",
            "apphost": hpe is not None,
            "depth": len(rc.relative_to(root).parts) - 1,
        })
    names = {Path(b).name.lower() for b in facts["present_dlls"]}
    if "unityplayer.dll" in names:
        facts["hints"].append("engine: Unity")
    if any(n.startswith("monogame.framework") for n in names):
        facts["hints"].append("engine: MonoGame (ships its own runtime pieces)")
    if "fna.dll" in names:
        facts["hints"].append("engine: FNA (ships its own runtime pieces)")
    if any(re.match(r"physx3|physx_64|physx_32|physx\.dll", n) for n in names):
        facts["hints"].append("PhysX 3+ bundled by the game")
    return facts


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    facts = scan(argv[0])
    if "--json" in argv:
        print(json.dumps(facts, indent=2))
    else:
        print(f"{facts['folder']}: {facts['binaries']} binaries, {len(facts['imports'])} imported dlls, "
              f"{len(facts['managed'])} managed, {len(facts['redist_files'])} bundled installers")
        for h in facts["hints"]:
            print("  hint:", h)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
