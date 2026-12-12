"""The setup VM that builds the Windows base disk. The host writes a blank disk file and two CD images; Windows PE
inside the VM partitions the disk, applies the Windows image from the Microsoft ISO, makes it bootable, switches
Defender off in its registry and copies the Gapbox files in, then powers off. Its progress comes back on COM1.

Drives of the VM (SCSI LUNs): 0 = the new disk, 1 = boot image (Windows PE from the ISO + autounattend.xml),
2 = payload image (build script + files for C:\\), 3 = the Microsoft ISO itself (install.wim), 4 = the report disk
(winpe/report.py): every report line also lands in its REPORT.TXT, which the host reads as a plain file once the VM
is gone, so the result comes back even when Windows PE has no COM1. No network."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from winpe import iso, report

VM_ID = "gapbox-basebuild"
DONE = "[BASE] DONE"
FAIL = "[BASE] FAIL"
SAY = "[BASE]"
MEMORY_MB = 8192           # Windows PE runs from RAM; dism decompresses install.wim on every vCPU
STALL_S = 10 * 60          # no COM1 line and no disk growth for this long = the setup VM is stuck
OFF_GRACE_S = 120          # after DONE, Windows PE powers off; past this the host ends the VM
BOOT_FILES = ("efi", "boot", "bootmgr", "bootmgr.efi", "sources/boot.wim")
NOPROMPT = "efi/microsoft/boot/efisys_noprompt.bin"
LETTERS = "D E F G H I J K L M N O P Q R T U V Y Z"

AUTOUNATTEND = f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <SetupUILanguage><UILanguage>en-US</UILanguage></SetupUILanguage>
      <InputLocale>en-US</InputLocale><SystemLocale>en-US</SystemLocale><UILanguage>en-US</UILanguage><UserLocale>en-US</UserLocale>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <RunSynchronous>
        <RunSynchronousCommand wcm:action="add"><Order>1</Order><Path>cmd /c for %d in ({LETTERS}) do @if exist %d:\\gapbox-setup\\build.cmd %d:\\gapbox-setup\\build.cmd %d:</Path></RunSynchronousCommand>
        <RunSynchronousCommand wcm:action="add"><Order>2</Order><Path>wpeutil shutdown</Path></RunSynchronousCommand>
      </RunSynchronous>
    </component>
  </settings>
</unattend>
"""

DISKPART = """select disk 0
clean
convert gpt
create partition efi size=260
format quick fs=fat32 label="SYSTEM"
assign letter=S
create partition msr size=16
create partition primary
format quick fs=ntfs label="Windows"
assign letter=W
exit
"""

# Runs in Windows PE inside the VM; %1 = the payload drive. Every line it reports starts with [BASE] on COM1.
BUILD_CMD = r"""@echo off
setlocal
mode COM1 BAUD=115200 PARITY=n DATA=8 STOP=1 >nul 2>&1
set P=%~1
set F=%P%\gapbox-setup
set R=
for %%d in (C D E F G H I J K L M N O P Q R T U V Y Z) do if exist %%d:\GAPBOX.TAG set R=%%d:
if not defined R (diskpart /s "%F%\report.txt" > X:\gb-report.log 2>&1 & if exist R:\GAPBOX.TAG set R=R:)
call "%F%\vars.cmd"
call :say started index=%INDEX% report=%R%
set M=
for %%d in (C D E F G H I J K L M N O P Q R T U V Y Z) do if exist %%d:\sources\install.wim set M=%%d:
if not defined M (call :fail no Windows install media & goto :off)
call :say step=disk media=%M% payload=%P%
diskpart /s "%F%\disk.txt" > X:\gb-diskpart.log 2>&1
if errorlevel 1 (call :dump X:\gb-diskpart.log & call :fail diskpart & goto :off)
if not exist W:\ (call :dump X:\gb-diskpart.log & call :fail no Windows partition & goto :off)
call :say step=apply
dism /English /Apply-Image /ImageFile:%M%\sources\install.wim /Index:%INDEX% /ApplyDir:W:\ > X:\gb-dism.log 2>&1
if errorlevel 1 (call :dump X:\gb-dism.log & call :fail dism apply & goto :off)
call :say step=boot
bcdboot W:\Windows /s S: /f UEFI > X:\gb-bcd.log 2>&1
if errorlevel 1 (call :dump X:\gb-bcd.log & call :fail bcdboot & goto :off)
set B=S:\EFI\Microsoft\Boot\BCD
set E=
rem testsigning: the virtual display and audio drivers are test-signed builds. No nested hypervisor or VSM.
bcdedit /store %B% /set {default} testsigning on >nul || set E=1
bcdedit /store %B% /set {default} nointegritychecks on >nul || set E=1
bcdedit /store %B% /set {default} hypervisorlaunchtype off >nul || set E=1
bcdedit /store %B% /set {default} vsmlaunchtype off >nul || set E=1
bcdedit /store %B% /set {default} recoveryenabled no >nul || set E=1
bcdedit /store %B% /set {default} bootmenupolicy legacy >nul || set E=1
bcdedit /store %B% /set {bootmgr} timeout 0 >nul || set E=1
if defined E (call :fail bcdedit & goto :off)
call :say step=defender
set DEF=1
reg load HKLM\GBSYS W:\Windows\System32\config\SYSTEM >nul || (call :fail registry SYSTEM & goto :off)
reg add "HKLM\GBSYS\ControlSet001\Services\WinDefend" /v Start /t REG_DWORD /d 4 /f >nul || set DEF=0
reg unload HKLM\GBSYS >nul || set DEF=0
reg load HKLM\GBSOFT W:\Windows\System32\config\SOFTWARE >nul || (call :fail registry SOFTWARE & goto :off)
reg add "HKLM\GBSOFT\Policies\Microsoft\Windows Defender" /v DisableAntiSpyware /t REG_DWORD /d 1 /f >nul || set DEF=0
reg add "HKLM\GBSOFT\Policies\Microsoft\Windows Defender\Real-Time Protection" /v DisableRealtimeMonitoring /t REG_DWORD /d 1 /f >nul || set DEF=0
reg unload HKLM\GBSOFT >nul || set DEF=0
call :say step=files
xcopy "%P%\root\*" W:\ /E /H /I /Y /Q > X:\gb-copy.log 2>&1
if errorlevel 1 (call :dump X:\gb-copy.log & call :fail copying the Gapbox files & goto :off)
attrib -R "W:\Gapbox\*" /S /D >nul
attrib -R "W:\VirtualDisplayDriver\*" /S /D >nul
attrib -R "W:\Windows\Setup\Scripts\*" /S /D >nul
attrib -R "W:\Windows\Panther\unattend.xml" >nul
call :say defender_off=%DEF%
call :say DONE
:off
wpeutil shutdown
exit /b 0
:say
>COM1 echo [BASE] %* t=%TIME%
if defined R >>%R%\REPORT.TXT echo [BASE] %* t=%TIME%
exit /b 0
:fail
>COM1 echo [BASE] FAIL %*
if defined R >>%R%\REPORT.TXT echo [BASE] FAIL %*
exit /b 0
:dump
>COM1 type %1
if defined R type %1 >>%R%\REPORT.TXT
exit /b 0
"""


def stage(media, work: Path, index: int, root: Path) -> tuple[Path, Path]:
    """Write the boot and payload images into work from the Microsoft ISO (read as a file) and the host folder
    root, whose tree lands on the new disk's C:\\. Returns (boot image, payload image)."""
    boot_dir, pay_dir = work / "boot", work / "payload"
    for d in (boot_dir, pay_dir):
        d.mkdir(parents=True, exist_ok=True)
    for rel in BOOT_FILES:
        if media.find(rel) is not None:
            media.copy(rel, boot_dir / rel)
    noprompt = boot_dir / NOPROMPT
    if not noprompt.is_file() or not (boot_dir / "sources" / "boot.wim").is_file():
        raise RuntimeError("the Windows image has no UEFI boot files (efisys_noprompt.bin, boot.wim)")
    for d in (boot_dir, pay_dir):
        (d / "autounattend.xml").write_text(AUTOUNATTEND, encoding="utf-8")
    gs = pay_dir / "gapbox-setup"
    gs.mkdir(exist_ok=True)
    (gs / "build.cmd").write_text(BUILD_CMD.replace("\n", "\r\n"), encoding="ascii")
    (gs / "vars.cmd").write_text(f"@set INDEX={int(index)}\r\n", encoding="ascii")
    (gs / "disk.txt").write_text(DISKPART.replace("\n", "\r\n"), encoding="ascii")
    # Only when Windows PE left the report disk without a letter (it is the second disk, LUN 4).
    (gs / "report.txt").write_text("select disk 1\r\nselect partition 1\r\nassign letter=R\r\nexit\r\n", encoding="ascii")
    report.write(report_disk(work))
    if (pay_dir / "root").exists():
        shutil.move(str(pay_dir / "root"), str(work / f"root.old.{time.strftime('%H%M%S')}"))
    os.replace(root, pay_dir / "root")
    boot_iso = iso.write(work / "basebuild-boot.iso", "GAPBOX_PE", boot_dir, noprompt)
    pay_iso = iso.write(work / "basebuild-payload.iso", "GAPBOX_BASE", pay_dir)
    return boot_iso, pay_iso


def cpu_share() -> int:
    """Three quarters of the host's logical CPUs (the PC stays usable), at least 1."""
    return max(1, (os.cpu_count() or 2) * 3 // 4)


def report_disk(work: Path) -> Path:
    return work / report.NAME


def document(disk: Path, boot_iso: Path, pay_iso: Path, media_iso: Path, cpus: int) -> dict:
    from gapbox.paths import COM1_PIPE, VM_OWNER
    return {
        "SchemaVersion": {"Major": 2, "Minor": 3},
        "Owner": VM_OWNER,
        "ShouldTerminateOnLastHandleClosed": True,
        "VirtualMachine": {
            "StopOnReset": True,
            # Windows PE from the boot image (LUN 1), never the empty disk or the network.
            "Chipset": {"Uefi": {"EnableDebugger": False,
                                 "BootThis": {"DevicePath": "Primary", "DeviceType": "ScsiDrive", "DiskNumber": 1}}},
            "ComputeTopology": {
                "Memory": {"AllowOvercommit": True, "SizeInMB": MEMORY_MB},
                "Processor": {"Count": int(cpus), "ExposeVirtualizationExtensions": False},
            },
            "Devices": {
                "Scsi": {"Primary": {"Attachments": {
                    "0": {"Type": "VirtualDisk", "Path": str(disk)},
                    "1": {"Type": "Iso", "Path": str(boot_iso)},
                    "2": {"Type": "Iso", "Path": str(pay_iso)},
                    "3": {"Type": "Iso", "Path": str(media_iso)},
                    "4": {"Type": "VirtualDisk", "Path": str(report_disk(boot_iso.parent))},
                }}},
                "VideoMonitor": {"HorizontalResolution": 1024, "VerticalResolution": 768},
                "ComPorts": {"0": {"NamedPipe": COM1_PIPE}},
                # No "NetworkAdapters": Windows PE needs nothing from outside the VM.
            },
        },
    }


def _new_text(log: Path, pos: int) -> tuple[str, int]:
    try:
        with open(log, "rb") as f:
            f.seek(pos)
            data = f.read()
        return data.decode("utf-8", "replace"), pos + len(data)
    except OSError:
        return "", pos


def run(paths, disk: Path, boot_iso: Path, pay_iso: Path, media_iso: Path, progress, cancel=None,
        timeout_s: float = 3600) -> dict:
    """Boot the setup VM until Windows PE powers it off. Returns {"lines": [...], "defender_off": bool}; raises
    RuntimeError with the guest's last lines when it reported a failure, stalled or ran out of time."""
    from gapbox.hcs import ComputeSystem, Hcs
    from gapbox.vm.serial import SerialLink
    doc = document(disk, boot_iso, pay_iso, media_iso, cpu_share())
    paths.logs.mkdir(parents=True, exist_ok=True)
    try:
        pos = paths.guest_log.stat().st_size
    except OSError:
        pos = 0
    lines, done, failed, done_at = [], False, "", 0.0
    serial = SerialLink(paths)
    serial.start()            # before the VM: the worker opens COM1 as it starts
    cs = ComputeSystem.create(Hcs(), VM_ID, doc)
    try:
        cs.start()
        start = last_change = time.time()
        last_size = disk.stat().st_size
        while True:
            if cancel is not None and cancel.is_set():
                cs.terminate()
                raise RuntimeError("cancelled")
            ended = cs.exited()
            text, pos = _new_text(paths.guest_log, pos)
            for ln in text.splitlines():
                if ln.strip():
                    lines.append(ln.strip()[:200])   # a failed tool's own output comes just before its FAIL line
                if DONE in ln:
                    done, done_at = True, time.time()
                elif FAIL in ln:
                    failed = ln.split(FAIL, 1)[1].strip()
                elif "step=" in ln:
                    progress("base", "Installing Windows inside the setup VM: " + ln.split("step=", 1)[1].split()[0],
                             0, 0)
            if ended:
                break
            size = disk.stat().st_size
            if size != last_size or text:
                last_size, last_change = size, time.time()
            if done and time.time() - done_at > OFF_GRACE_S:
                cs.terminate()
                break
            if time.time() - last_change > STALL_S or time.time() - start > timeout_s:
                cs.terminate()
                raise RuntimeError("the setup VM stopped making progress; last lines: " + " | ".join(lines[-8:]))
            time.sleep(2)
    finally:
        cs.close()
        serial.stop()
    text, pos = _new_text(paths.guest_log, pos)
    lines += [ln.strip()[:200] for ln in text.splitlines() if ln.strip()]
    # The VM is closed: the report disk is a plain file again. It holds every line COM1 got, so it wins when present.
    rep = report.read(report_disk(boot_iso.parent))
    if rep.strip():
        (paths.logs / "basebuild-report.log").write_text(rep, encoding="utf-8")
        lines = [ln.strip()[:200] for ln in rep.splitlines() if ln.strip()]
        failed = ""
    failed = failed or next((ln.split(FAIL, 1)[1].strip() for ln in lines if FAIL in ln), "")
    done = done or any(DONE in ln for ln in lines)
    if failed or not done:
        raise RuntimeError(f"Windows PE could not build the disk ({failed or 'no done message'}); last lines: "
                           + " | ".join(lines[-12:]))
    return {"lines": lines, "defender_off": any("defender_off=1" in ln for ln in lines)}
