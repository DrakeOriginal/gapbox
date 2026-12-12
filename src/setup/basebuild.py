"""Build the clean Windows base disk (data_dir\\images\\base.vhdx) from the evaluation ISO.

Needs administrator rights. The host never opens the disk or the ISO as a drive: it reads the
ISO as a file, writes a blank disk file and two CD images, and a setup VM running Windows PE
(winpe/setupvm.py) partitions, fills and makes the disk bootable. The finished disk is read-only;
Gapbox runs from one differencing disk on top of it, which is kept between sessions.

  py -3 -I src/setup/basebuild.py --iso <file.iso> [--data-dir <dir>]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gapbox import disks  # noqa: E402
from gapbox.config import disk_gb, guest_account, load as load_config, resolve_paths  # noqa: E402
from gapbox.disks import ps_quote  # noqa: E402
from gapbox.paths import COMPUTER_NAME, GUEST_DIR, app_dir, find_native_dir  # noqa: E402
from deps import udf  # noqa: E402
from setup import drivers, winimage  # noqa: E402
from winpe import setupvm  # noqa: E402
from setup.checks import is_admin  # noqa: E402
from setup.progress import SetupError, check_cancel, null_progress  # noqa: E402

NO_WINDOW = 0x08000000
DISK_MB = 131072            # dynamic disk, grows only as Windows and games write to it
EDITION_HINT = "LTSC"
VM_GROUP_SID = "*S-1-5-83-0"  # "NT VIRTUAL MACHINE\Virtual Machines": HCS opens the disk as this group

# Microsoft runtimes most games expect. Microsoft download URLs only; each file must carry a
# valid Microsoft Authenticode signature before it goes into the image.
REDISTS = [
    ("vc2015-2022-x64.exe", "https://aka.ms/vs/17/release/vc_redist.x64.exe", "/install /quiet /norestart"),
    ("vc2015-2022-x86.exe", "https://aka.ms/vs/17/release/vc_redist.x86.exe", "/install /quiet /norestart"),
    ("vc2013-x64.exe", "https://aka.ms/highdpimfc2013x64enu", "/install /quiet /norestart"),
    ("vc2013-x86.exe", "https://aka.ms/highdpimfc2013x86enu", "/install /quiet /norestart"),
    ("vc2010-x64.exe", "https://download.microsoft.com/download/1/6/5/165255E7-1014-4D0A-B094-B6A430A6BFFC/"
                       "vcredist_x64.exe", "/q /norestart"),
    ("vc2010-x86.exe", "https://download.microsoft.com/download/1/6/5/165255E7-1014-4D0A-B094-B6A430A6BFFC/"
                       "vcredist_x86.exe", "/q /norestart"),
    ("dotnet8-desktop-x64.exe", "https://aka.ms/dotnet/8.0/windowsdesktop-runtime-win-x64.exe",
     "/install /quiet /norestart"),
    ("dotnet9-desktop-x64.exe", "https://aka.ms/dotnet/9.0/windowsdesktop-runtime-win-x64.exe",
     "/install /quiet /norestart"),
    ("directx-jun2010.exe", "https://download.microsoft.com/download/8/4/A/84A35BF1-DAFE-4AE8-82AF-AD2AE20B6B14/"
                            "directx_Jun2010_redist.exe", "directx"),
]


def ps(script: str, timeout=None) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, timeout=timeout,
                       creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise SetupError("base", "A Windows command failed while building the base image.",
                         (r.stderr or r.stdout).strip()[-400:])
    return r.stdout.strip()


def run(cmd: list, what: str) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise SetupError("base", f"{what} failed (code {r.returncode}).", (r.stdout + r.stderr).strip()[-400:])
    return r.stdout


def make_blank_disk(vhdx: Path, size_mb: int = DISK_MB) -> None:
    """The new disk as a file only. diskpart's create writes the file and leaves it detached; Windows PE in the
    setup VM partitions and fills it. The disk is dynamic, so size_mb is only its cap, not space used now."""
    f = Path(tempfile.gettempdir()) / "gapbox-diskpart.txt"
    f.write_text(f'create vdisk file="{vhdx}" maximum={int(size_mb)} type=expandable\nexit\n', encoding="utf-8")
    run(["diskpart", "/s", str(f)], "Creating the virtual disk")
    if not vhdx.is_file():
        raise SetupError("base", "Creating the virtual disk failed.")


def move_aside(p: Path) -> None:
    if not p.exists():
        return
    d = p.parent / "superseded" / time.strftime("%Y-%m-%d")
    d.mkdir(parents=True, exist_ok=True)
    os.replace(p, d / f"{p.name}.{time.strftime('%H%M%S')}")


def pick_index(media: udf.UdfImage) -> tuple:
    """The edition to install, read from install.wim inside the ISO file."""
    try:
        entries = udf.wim_images(media)
    except (udf.UdfError, OSError) as e:
        raise SetupError("base", "The image has no readable install.wim; it is not a Windows install image.", str(e))
    if not entries:
        raise SetupError("base", "The Windows image lists no editions.")
    for e in entries:
        if EDITION_HINT in e["name"].upper():
            return e["index"], e["name"]
    return entries[0]["index"], entries[0]["name"]


def find_guest_dir() -> Path:
    root = app_dir()
    for d in (root / "guest", root / "src" / "guest"):
        if (d / "gapbox-guest.ps1").is_file():
            return d
    raise SetupError("base", "The guest files are missing from this Gapbox install.", "Reinstall Gapbox.")


def write_unattend(root: Path, guest_dir: Path, password: str) -> None:
    tmpl = guest_dir / "unattend.template.xml"
    if not tmpl.is_file():
        raise SetupError("base", "unattend.template.xml is missing from the guest files.", "Reinstall Gapbox.")
    text = tmpl.read_text(encoding="utf-8").replace("{{PASSWORD}}", escape(password))
    text = text.replace("{{COMPUTER_NAME}}", COMPUTER_NAME)
    panther = root / "Windows" / "Panther"
    panther.mkdir(parents=True, exist_ok=True)
    (panther / "unattend.xml").write_text(text, encoding="utf-8")


def _signed_by_microsoft(path: Path) -> bool:
    out = ps(f"$s = Get-AuthenticodeSignature -LiteralPath {ps_quote(path)};"
             "\"$($s.Status)|$($s.SignerCertificate.Subject)\"")
    status, _, subject = out.partition("|")
    return status == "Valid" and "O=Microsoft Corporation" in subject


def fetch_redists(cache: Path, progress, cancel) -> list:
    """Downloads and signature-checks every runtime, several at once."""
    cache.mkdir(parents=True, exist_ok=True)
    progress("base", "Getting Microsoft runtimes", 0, len(REDISTS))
    with ThreadPoolExecutor(len(REDISTS)) as pool:
        got = list(pool.map(lambda r: _fetch_redist(cache, r[0], r[1], cancel), REDISTS))
    progress("base", "Microsoft runtimes ready", len(REDISTS), len(REDISTS))
    return got


def _fetch_redist(cache: Path, name: str, url: str, cancel) -> str:
    check_cancel(cancel, "base")
    f = cache / name
    if not (f.is_file() and _signed_by_microsoft(f)):
        tmp = f.with_name(name + ".part")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": winimage.UA})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as out:
                shutil.copyfileobj(r, out, 1 << 20)
        except (OSError, urllib.error.URLError) as e:
            raise SetupError("base", f"Could not download {name}.", str(e))
        os.replace(tmp, f)
        if not _signed_by_microsoft(f):
            move_aside(f)
            raise SetupError("base", f"{name} is not signed by Microsoft; refusing to use it.")
    return name


def write_redist_install(root: Path) -> None:
    # Runs once as SYSTEM at the end of Windows setup inside the VM (SetupComplete.cmd), offline.
    # DirectX is not MSI-based, so it runs beside the installer chain; the MSI-based ones run one at a time.
    stamp = "(Get-Date -Format 'HH:mm:ss') + ' '"
    lines = ["$ErrorActionPreference = 'Continue'", f"$r = '{GUEST_DIR}\\redists'",
             f"$log = '{GUEST_DIR}\\redists-install.log'", f"Add-Content $log ({stamp} + 'start')", "$dx = $null"]
    tail = []
    for name, _url, args in sorted(REDISTS, key=lambda r: r[2] != "directx"):   # DirectX first, so it runs beside the chain
        if args == "directx":
            lines += [f"Start-Process -Wait \"$r\\{name}\" -ArgumentList '/Q', \"/T:$r\\dx\"",
                      "$dx = Start-Process -PassThru \"$r\\dx\\DXSETUP.exe\" -ArgumentList '/silent'"]
            tail += ["if ($dx) { $dx.WaitForExit() }", f"Add-Content $log ({stamp} + '{name} done')"]
        else:
            lines += [f"$p = Start-Process -Wait -PassThru \"$r\\{name}\" -ArgumentList '{args}'",
                      f"Add-Content $log ({stamp} + '{name} exit ' + $p.ExitCode)"]
    lines += tail + [f"Add-Content $log ({stamp} + 'end')"]
    (root / GUEST_DIR[3:] / "install-redists.ps1").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    scripts = root / "Windows" / "Setup" / "Scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "SetupComplete.cmd").write_text(
        f"@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File {GUEST_DIR}\\install-redists.ps1\r\n",
        encoding="ascii")


def write_vdd_settings(root: Path, vdd_dir: Path) -> None:
    """The display driver reads its modes from C:\\VirtualDisplayDriver; add the refresh rates above 240 Hz."""
    src = next(vdd_dir.rglob("vdd_settings.xml"), None)
    if src is None:
        raise SetupError("base", "The virtual display driver has no vdd_settings.xml.")
    top = "<g_refresh_rate>240</g_refresh_rate>"
    text = src.read_text(encoding="utf-8-sig")
    text = text.replace(top, top + "".join(f"<g_refresh_rate>{hz}</g_refresh_rate>" for hz in (360, 480, 500)))
    text = text.replace("<max_refresh_rate>240<", "<max_refresh_rate>500<")
    dst = root / "VirtualDisplayDriver"
    dst.mkdir(exist_ok=True)
    (dst / "vdd_settings.xml").write_text(text, encoding="utf-8")


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.cpp", "*.h"))


def build(iso, data_dir=None, progress=null_progress, cancel=None, force=False) -> dict:
    paths = resolve_paths(data_dir)
    base, meta = paths.base_vhdx, paths.base_json
    if base.is_file() and meta.is_file() and not force:
        progress("base", "Base image already built", 1, 1)
        return json.loads(meta.read_text(encoding="utf-8"))
    if not is_admin():
        raise SetupError("base", "Building the base image needs administrator rights.")
    iso = Path(iso)
    guest_dir = find_guest_dir()
    native = find_native_dir()
    if not native:
        raise SetupError("base", "The sandbox helper programs are missing from this Gapbox install.", "Reinstall Gapbox.")
    paths.images.mkdir(parents=True, exist_ok=True)
    progress("base", "Preparing drivers", 0, 0)
    drv = drivers.fetch_all(paths.data_dir, progress, cancel)
    redists = fetch_redists(paths.data_dir / "cache" / "redists", progress, cancel)
    account = guest_account(paths)

    part = paths.images / "base.part.vhdx"
    move_aside(part)
    work = paths.images / "basebuild"
    move_aside(work)
    root = work / "root"          # becomes C:\\ of the new disk
    try:
        with udf.UdfImage(iso) as media:
            if media.find("sources/install.wim") is None:
                raise SetupError("base", "The image has no install.wim; it is not a Windows install image.")
            index, edition = pick_index(media)
            progress("base", "Adding Gapbox guest files", 0, 0)
            target = root / GUEST_DIR[3:]
            copy_tree(guest_dir, target)
            copy_tree(native, target / "tools")
            for d in drv:
                src, dst = Path(d["path"]), target / "drivers" / d["id"]
                if src.is_dir():
                    copy_tree(src, dst)
                else:
                    dst.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst / src.name)
            write_vdd_settings(root, target / "drivers" / "vdd")
            copy_tree(paths.data_dir / "cache" / "redists", target / "redists")
            write_redist_install(root)
            write_unattend(root, guest_dir, account["password"])
            # First-boot marker: the guest script seals the base on its first logon (setup/firstboot.py), then removes it.
            (target / "firstboot.txt").write_text("seal\n", encoding="ascii")
            check_cancel(cancel, "base")
            progress("base", "Preparing the setup VM", 0, 0)
            boot_iso, pay_iso = setupvm.stage(media, work, index, root)
    except (udf.UdfError, OSError, RuntimeError) as e:
        if isinstance(e, SetupError):
            raise
        raise SetupError("base", "Preparing the setup VM failed.", str(e)[-400:]) from e
    make_blank_disk(part, disk_gb(load_config(paths)) * 1024)
    for f, rights in ((part, "F"), (setupvm.report_disk(work), "F"), (boot_iso, "R"), (pay_iso, "R"), (iso, "R")):
        disks.grant_vm_access(f, rights)
    disks.cleanup_stale(setupvm.VM_ID)
    progress("base", "Installing Windows inside the setup VM", 0, 0)
    try:
        result = setupvm.run(paths, part, boot_iso, pay_iso, iso, progress, cancel)
    except RuntimeError as e:
        check_cancel(cancel, "base")
        raise SetupError("base", "Installing Windows inside the setup VM failed.", str(e)[-400:]) from e
    no_defender = result["defender_off"]
    if base.is_file():
        # Last moment before the previous Windows goes, so nothing saved during the build is missed.
        progress("base", "Keeping your saves", 0, 0)
        try:
            disks.export_saves(paths)
            disks.retire_main_disk(paths)
        except Exception as e:
            raise SetupError("base", "Your saves could not be copied out of the previous Windows, so it was kept as it is.",
                             f"Close the game window and run setup again. ({e})") from e
        move_aside(meta)
        move_aside(base)
    os.replace(part, base)
    os.chmod(base, 0o444)
    run(["icacls", str(base), "/grant", f"{VM_GROUP_SID}:(R)"], "Setting disk permissions")
    info = {"id": uuid.uuid4().hex, "build": winimage.BUILD, "edition": edition, "index": index,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "iso_sha256": winimage.SHA256,
            "drivers": [{k: d[k] for k in ("id", "version", "sha256")} for d in drv],
            "redists": redists, "guest_dir": GUEST_DIR,
            "defender_off": no_defender,
            "sealed": False}  # setup/firstboot.py sets True (+ sealed_at) after the one-time Windows setup boot
    meta.write_text(json.dumps(info, indent=2), encoding="utf-8")
    progress("base", "Base image ready", 1, 1)
    return info


def main(argv):
    from setup.progress import ConsoleProgress
    if "--iso" not in argv:
        print(__doc__)
        return 2
    data_dir = argv[argv.index("--data-dir") + 1] if "--data-dir" in argv else None
    print(json.dumps(build(argv[argv.index("--iso") + 1], data_dir, ConsoleProgress(), force="--force" in argv),
                     indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
