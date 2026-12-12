"""GPU paravirtualization (GPU-PV) for NVIDIA, AMD and Intel.

The VM gets a virtual GPU that shares the host's real one. Inside the guest, Windows loads the host's own
user-mode driver from C:\\Windows\\System32\\HostDriverStore, so the host's driver store folders for its GPUs
are put on a read-only image the guest copies them from, again after a host driver update."""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from . import disks, iso
from .paths import Paths

log = logging.getLogger("gapbox")

GPU_RESOURCE = "VirtualMachine/ComputeTopology/Gpu"
GPU_PV_INTERFACE = "{064092b3-625e-43bf-9eb5-dc845897dd59}"   # device interface class of GPU-PV capable adapters
MICROSOFT_VENDOR = "1414"                                    # Basic Display / Hyper-V video: nothing to share

# Vendor libraries apps load from System32 directly (control APIs, Vulkan and OpenCL drivers), not through the
# driver store. 10DE = NVIDIA, 1002 = AMD, 8086 = Intel.
VENDOR_DLLS = {
    "10DE": ["nv*.dll"],
    "1002": ["amd*.dll", "ati*.dll"],
    "8086": ["igd*.dll", "igc*.dll", "ig*icd*.dll", "intelocl*.dll"],
}
COMMON_DLLS = ["vulkan-1.dll", "OpenCL.dll"]


def _vendor(pnp_id: str) -> str:
    up = pnp_id.upper()
    i = up.find("VEN_")
    return up[i + 4:i + 8] if i >= 0 else ""


def _store_folders(installed: str) -> list[str]:
    """Driver store folders (FileRepository\\<name>) behind an adapter's InstalledDisplayDrivers list."""
    folders = []
    for part in (installed or "").split(","):
        p = part.strip()
        key = "\\filerepository\\"
        i = p.lower().find(key)
        if i < 0:
            continue
        folder = p[: i + len(key)] + p[i + len(key):].split("\\")[0]
        if folder not in folders:
            folders.append(folder)
    return folders


def adapters() -> list[dict]:
    """Every real PCI display adapter. Hybrid laptops have two; both are shared so either can render."""
    q = ("Get-CimInstance Win32_VideoController | Select-Object Name,PNPDeviceID,InstalledDisplayDrivers,"
         "DriverVersion | ConvertTo-Json -Compress")
    try:
        r = disks.powershell(q, timeout=60)
        data = json.loads(r.stdout or "[]")
    except (OSError, ValueError, disks.subprocess.TimeoutExpired) as e:
        log.warning("could not list display adapters: %s", e)
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for a in data or []:
        pnp = a.get("PNPDeviceID") or ""
        vendor = _vendor(pnp)
        if not pnp.upper().startswith("PCI\\") or vendor in ("", MICROSOFT_VENDOR):
            continue
        out.append({"name": a.get("Name") or "", "instance_id": pnp, "vendor": vendor,
                    "driver_version": a.get("DriverVersion") or "",
                    "folders": _store_folders(a.get("InstalledDisplayDrivers") or "")})
    return out


def interface_path(instance_id: str) -> str:
    return "\\\\?\\" + instance_id.replace("\\", "#") + "#" + GPU_PV_INTERFACE


def requests(adapter_list: list[dict]) -> dict:
    """The ModifyComputeSystem requests that add the GPU after the VM has started. Mirror mode (what Windows
    Sandbox uses) shares every GPU-PV capable adapter; the List request names them one by one and is the
    fallback for hosts that refuse Mirror."""
    mirror = {"ResourcePath": GPU_RESOURCE, "RequestType": "Update",
              "Settings": {"AssignmentMode": "Mirror", "AllowVendorExtension": True}}
    listed = None
    if adapter_list:
        # 65535 = the largest share of the adapter's partitions the host may give this VM.
        listed = {"ResourcePath": GPU_RESOURCE, "RequestType": "Update",
                  "Settings": {"AssignmentMode": "List",
                               "AssignmentRequest": {interface_path(a["instance_id"]): 65535 for a in adapter_list},
                               "AllowVendorExtension": True}}
    return {"AttachAfterStart": True, "Primary": mirror, "Fallback": listed,
            "Adapters": [{"name": a["name"], "vendor": a["vendor"], "driver_folders": [Path(f).name for f in a["folders"]]}
                         for a in adapter_list]}


GPU_MARKER = "gapbox-gpu.txt"   # root of the drivers image; holds the signature the guest compares with C:\Gapbox\gpu.txt


def drivers_iso(paths: Paths) -> Path:
    return paths.images / "gpu-drivers.iso"


def ensure_drivers(paths: Paths, adapter_list: list[dict]) -> Path | None:
    """A read-only image with the host GPU drivers: FileRepository\\<folder> for the driver store and System32 /
    SysWOW64 for the vendor libraries. The guest copies them into its own HostDriverStore when gapbox-gpu.txt
    differs from what it copied last time. Built again after a host driver update; never touches a VM disk."""
    want = sorted([a["driver_version"], *(Path(f).name for f in a["folders"])] for a in adapter_list if a["folders"])
    if not want:
        return None
    patterns = list(COMMON_DLLS)
    for v in sorted({a["vendor"] for a in adapter_list}):
        patterns += VENDOR_DLLS.get(v, [])
    sysroot = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    dlls = {d: sorted({p for pat in patterns for p in (sysroot / d).glob(pat) if p.is_file()})
            for d in ("System32", "SysWOW64")}
    sig_text = json.dumps(want)

    def loose(root: Path) -> None:
        (root / GPU_MARKER).write_text(sig_text, encoding="utf-8")
        for d, files in dlls.items():
            (root / d).mkdir()
            for f in files:
                try:
                    shutil.copy2(f, root / d / f.name)
                except OSError as e:
                    log.warning("GPU library %s not copied: %s", f, e)

    entries = []
    seen = set()
    for a in adapter_list:
        for folder in a["folders"]:
            if Path(folder).is_dir() and Path(folder).name not in seen:
                seen.add(Path(folder).name)
                entries.append((f"FileRepository/{Path(folder).name}", Path(folder)))
    sig = {"drivers": want, "dlls": {d: [[f.name, f.stat().st_size, int(f.stat().st_mtime)] for f in fs]
                                     for d, fs in dlls.items()}}
    out = iso.cached(drivers_iso(paths), sig, "GAPBOX_GPU", entries, loose)
    disks.grant_vm_access(out, "R")
    log.info("GPU drivers image ready: %s", want)
    return out
