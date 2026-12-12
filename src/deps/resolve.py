"""Work out which runtime packages a game needs inside the sandbox.

  py -3 -I resolve.py <game folder> [--data-dir D] [--json]   packages to install (base image ones removed)
  py -3 -I resolve.py --check [folder ...]                   scan 3 installed games (Steam libraries when
                                                             no folders are given) and print what each needs
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import base_packages, data_dir, load_catalog  # noqa: E402
from scan import scan  # noqa: E402

SYS_DIRS = {"x64": "System32", "arm64": "System32", "x86": "SysWOW64"}


def _pick(cat, base_id, arch):
    """Catalog id for a rule value: exact id, else '<value>-<arch>' (x64 for unknown arches)."""
    ids = cat["by_id"]
    if base_id in ids:
        return base_id
    a = arch if arch in ("x86", "x64") else "x64"
    return base_id + "-" + a if base_id + "-" + a in ids else None


def _system_has(dll, arch):
    windir = os.environ.get("WINDIR", r"C:\Windows")
    return (Path(windir) / SYS_DIRS.get(arch, "System32") / dll).is_file()


def match(facts, cat):
    """Facts from scan() -> (needs {id: [reasons]}, unresolved {dll: [importers]}, notes [str])."""
    rules = cat["rules"]
    needs, unresolved, notes = {}, {}, list(facts.get("hints", []))
    present = set(facts["present_dlls"])
    builtin = set(rules["dll_builtin_in_windows"])

    def need(pid, why):
        if pid:
            needs.setdefault(pid, [])
            if why not in needs[pid] and len(needs[pid]) < 4:
                needs[pid].append(why)

    for dll, info in sorted(facts["imports"].items()):
        if dll in present or dll in builtin or dll.startswith(("api-ms-win-", "ext-ms-")):
            continue
        rule = rules["dll"].get(dll)
        if not rule:
            rule = next((v for k, v in rules["dll_prefix"].items() if dll.startswith(k)), None)
        if rule:
            for arch in info["arch"]:
                need(_pick(cat, rule, arch), f"{info['by'][0]} imports {dll}")
            continue
        if dll == "mscoree.dll":
            continue  # handled by the .NET facts below
        if not all(_system_has(dll, a) for a in info["arch"]):
            unresolved[dll] = info["by"]

    # Framework and XNA needs only count when the game starts through a managed .exe; Unity and other
    # embedded-Mono games ship managed .dll files that never touch the .NET Framework.
    managed_exe = any(m["file"].lower().endswith(".exe") for m in facts["managed"])
    for m in facts["managed"] if managed_exe else []:
        refs = dict(m["refs"])
        tfm = m.get("tfm") or ""
        core = "System.Runtime" in refs or "System.Private.CoreLib" in refs or tfm.startswith(".NETCoreApp")
        if core or tfm.startswith(".NETStandard") or (not refs.get("mscorlib") and "netstandard" in refs):
            pass  # needs come from runtimeconfig.json (apps) or from the app that loads it (libraries)
        elif refs.get("mscorlib", "").startswith("2.") or (m.get("clr") or "").startswith("v2."):
            need("netfx35", f"{m['file']} targets .NET Framework 2.0-3.5")
        elif m.get("clr") or refs.get("mscorlib"):
            need("netfx481", f"{m['file']} targets .NET Framework 4.x")
        for name, ver in refs.items():
            if name.startswith("Microsoft.Xna.Framework") and name.lower() + ".dll" not in present:
                if ver.startswith("4."):
                    need("xna40", f"{m['file']} references {name} {ver}")
                else:
                    notes.append(f"{m['file']} needs XNA {ver}, which is not in the catalog")

    for rc in facts["runtimeconfigs"]:
        # deep runtimeconfigs without their own .exe are build tools and plugins, not the game
        if rc["self_contained"] or (not rc.get("apphost") and rc.get("depth", 0) > 1):
            continue
        for name, ver in rc["frameworks"]:
            major = (ver or "0").split(".")[0]
            if name in ("Microsoft.WindowsDesktop.App", "Microsoft.NETCore.App"):
                pid = _pick(cat, f"dotnet{major}-desktop", rc["arch"])
                if pid:
                    need(pid, f"{rc['file']} needs {name} {ver}")
                else:
                    notes.append(f"{rc['file']} needs {name} {ver}, which is not in the catalog")
            elif name:
                notes.append(f"{rc['file']} needs {name} {ver}, which is not in the catalog")

    for f in facts["redist_files"]:
        name = Path(f).name
        for pat, target in rules["bundled_redist"]:
            mm = re.search(pat, name)
            if not mm:
                continue
            if target.startswith("!"):
                notes.append(f"bundled {f} ({target[1:]}) is not in the catalog")
            elif target == "vcredist?":
                year = re.search(r"(2005|2008|2010|2012|2013|2015|2017|2019|2022)", f)
                if year:
                    y = "2015" if int(year.group(1)) >= 2015 else year.group(1)
                    need(_pick(cat, f"vcredist{y}", mm.group(1) or "x86"), f"game ships {f}")
            else:
                if "{1}" in target:
                    target = target.replace("{1}", mm.group(1))
                arch = "x86" if re.search(r"x86", name, re.I) else "x64"
                need(_pick(cat, target, arch), f"game ships {f}")
            break
    return needs, unresolved, notes


def resolve(folder, ddir=None, cat=None):
    """Result dict: install (ordered, not in base), in_base, unresolved, notes."""
    cat = cat or load_catalog()
    facts = scan(folder, cat)
    needs, unresolved, notes = match(facts, cat)
    base = base_packages(cat, data_dir(ddir))
    order = lambda pid: cat["by_id"][pid].get("order", 999)
    return {
        "folder": str(folder),
        "binaries": facts["binaries"],
        "install": [{"id": p, "why": needs[p]} for p in sorted(set(needs) - base, key=order)],
        "in_base": sorted(set(needs) & base, key=order),
        "unresolved": unresolved,
        "notes": notes,
    }


def steam_game_dirs():
    """Installed Steam games, from the Steam path in the registry and its libraryfolders.vdf."""
    roots = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
    except OSError:
        return []
    libs = []
    for r in roots:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        libs.append(r)
        try:
            libs += [Path(m.replace("\\\\", "\\")) for m in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace"))]
        except OSError:
            pass
    out, seen = [], set()
    for lib in libs:
        common_dir = lib / "steamapps" / "common"
        key = str(common_dir).lower()
        if key in seen or not common_dir.is_dir():
            continue
        seen.add(key)
        out += sorted(d for d in common_dir.iterdir() if d.is_dir())
    return out


def _has_exe(d, depth=3):
    for dirpath, dirnames, files in os.walk(d):
        if any(f.lower().endswith(".exe") for f in files):
            return True
        if len(Path(dirpath).relative_to(d).parts) >= depth:
            dirnames[:] = []
    return False


def check(folders):
    cat = load_catalog()
    if not folders:
        env = os.environ.get("GAPBOX_CHECK_DIRS")
        cands = [Path(p) for p in env.split(os.pathsep)] if env else steam_game_dirs()
        folders = [d for d in cands if _has_exe(d)][:3]
    ran = 0
    for f in folders:
        try:
            r = resolve(f, cat=cat)
        except OSError as e:
            print(f"{f}: scan failed: {e}")
            continue
        ran += 1
        ids = [i["id"] for i in r["install"]]
        print(f"{Path(f).name}: {r['binaries']} binaries; install: {', '.join(ids) or 'nothing'}; "
              f"already in base: {', '.join(r['in_base']) or 'none'}; unresolved dlls: {len(r['unresolved'])}")
        for i in r["install"]:
            print(f"    {i['id']}: {i['why'][0]}")
        for n in r["notes"][:5]:
            print(f"    note: {n}")
    print(f"check: {ran} of {len(folders)} folders scanned")
    return 0 if ran >= 3 else 1


def main(argv):
    sys.stdout.reconfigure(errors="replace")
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[0] == "--check":
        return check([Path(a) for a in argv[1:]])
    ddir = argv[argv.index("--data-dir") + 1] if "--data-dir" in argv else None
    r = resolve(Path(argv[0]), ddir)
    if "--json" in argv:
        print(json.dumps(r, indent=2))
    else:
        print("install:", ", ".join(i["id"] for i in r["install"]) or "nothing")
        print("already in base:", ", ".join(r["in_base"]) or "none")
        for d, by in r["unresolved"].items():
            print(f"unresolved: {d} (used by {by[0]})")
        for n in r["notes"]:
            print("note:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
