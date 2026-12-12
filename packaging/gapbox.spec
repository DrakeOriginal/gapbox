# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Gapbox.exe (one folder, no console). Run through tools/build-release.ps1, or:
#   python -m PyInstaller --noconfirm packaging/gapbox.spec
# Layout of the finished folder (what the installer and the portable zip contain):
#   Gapbox.exe, _internal/        the app and its Python/Qt runtime
#   bin/gapbox_viewer.exe         host viewer, started by the runner
#   bin/guest/                    guest helpers, guest driver and the public test certificate
#   guest/                        guest scripts and the unattend template
#   LICENSE, README.md, THIRD-PARTY-NOTICES.md
import os
import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
PACKAGING = ROOT / "packaging"
NATIVE = Path(os.environ.get("GAPBOX_NATIVE_DIR") or ROOT / "out" / "native")
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

# Native parts the bundle cannot work without (tools/build-native.ps1, then tools/sign-driver.ps1).
VIEWER = ["gapbox_viewer.exe"]
GUEST_NATIVE = ["gapbox_capture.exe", "gapbox_audio.exe", "gbshm.sys", "gapbox-test.cer"]
missing = [n for n in VIEWER + GUEST_NATIVE if not (NATIVE / n).is_file()]
if missing:
    raise SystemExit(f"gapbox.spec: missing native files in {NATIVE}: {', '.join(missing)} "
                     "(run tools/build-native.ps1 and tools/sign-driver.ps1 first)")

# Version resource from the template, numbers from VERSION.
nums = ([int(p) for p in VERSION.split("-")[0].split(".") if p.isdigit()] + [0, 0, 0, 0])[:4]
version_file = Path(workpath) / "version_info.txt"
version_file.parent.mkdir(parents=True, exist_ok=True)
version_file.write_text((PACKAGING / "version_info.rc").read_text(encoding="utf-8").format(
    v1=nums[0], v2=nums[1], v3=nums[2], v4=nums[3], version=VERSION), encoding="utf-8")

datas = [
    (str(SRC / "gapbox" / "ui" / "fonts"), "gapbox/ui/fonts"),
    (str(SRC / "gapbox" / "ui" / "assets"), "gapbox/ui/assets"),
    (str(SRC / "setup" / "drivers.json"), "setup"),
    # deps modules import each other as top-level names ("from common import ..."), so the catalog is
    # needed beside both copies.
    (str(SRC / "deps" / "catalog.json"), "deps"),
    (str(SRC / "deps" / "catalog.json"), "."),
]

DEPS = ["common", "fetch", "pe", "pin", "resolve", "scan", "stage"]
hiddenimports = (collect_submodules("gapbox") + collect_submodules("setup")
                 + [f"deps.{m}" for m in DEPS] + DEPS)

a = Analysis(
    [str(SRC / "gapbox" / "__main__.py")],
    pathex=[str(SRC), str(SRC / "deps")],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.Qt3DCore", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Gapbox",
    console=False,
    icon=str(PACKAGING / "gapbox.ico"),
    manifest=str(PACKAGING / "gapbox.manifest"),
    version=str(version_file),
    uac_admin=False,
    upx=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name="Gapbox", upx=False)

# Files the app looks up next to Gapbox.exe (gapbox/paths.py find_app_file, setup/basebuild.py).
out = Path(DISTPATH) / "Gapbox"
guest_src = SRC / "guest"
GUEST_SCRIPTS = ["gapbox-guest.ps1", "deps-install.ps1", "launch-gapbox.vbs"]
copies = [(NATIVE / n, out / "bin" / n) for n in VIEWER]
copies += [(NATIVE / n, out / "bin" / "guest" / n) for n in GUEST_NATIVE]
copies += [(guest_src / n, out / "guest" / n) for n in GUEST_SCRIPTS + ["unattend.template.xml", "README.md"]]
copies += [(guest_src / n, out / "bin" / n) for n in GUEST_SCRIPTS]  # find_app_file searches bin/, not guest/
copies += [(ROOT / n, out / n) for n in ("LICENSE", "README.md", "THIRD-PARTY-NOTICES.md")]
for src, dst in copies:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
