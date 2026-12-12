"""Host checks before setup: Windows edition, virtualization, Hyper-V, admin, disk, RAM, GPU.

  py -3 -I src/setup/checks.py --json [--data-dir D:\\Gapbox]

Each check is {id, level: pass|warn|fail, value, text}. Setup can go on when no check is "fail".
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path

NO_WINDOW = 0x08000000
MIN_FREE_GB = 40
MIN_RAM_GB = 8
GOOD_RAM_GB = 16
# Editions that ship Hyper-V. Home and S mode do not.
HYPERV_EDITIONS = {"Professional", "ProfessionalN", "ProfessionalWorkstation", "ProfessionalWorkstationN",
                   "ProfessionalEducation", "ProfessionalEducationN", "Enterprise", "EnterpriseN", "EnterpriseS",
                   "EnterpriseSN", "EnterpriseG", "Education", "EducationN", "IoTEnterprise", "IoTEnterpriseS",
                   "ServerStandard", "ServerDatacenter"}
GPU_VENDORS = {"10DE": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel", "5143": "Qualcomm"}


def default_data_dir() -> Path:
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Gapbox"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def _reg(path: str, name: str, root=winreg.HKEY_LOCAL_MACHINE):
    try:
        with winreg.OpenKey(root, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _service_exists(name: str) -> bool:
    try:
        winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}").Close()
        return True
    except OSError:
        return False


def _cim() -> dict:
    """One PowerShell call for the WMI facts (processor, system, GPUs)."""
    script = (
        "$p = Get-CimInstance Win32_Processor | Select-Object -First 1 Name,VirtualizationFirmwareEnabled,"
        "SecondLevelAddressTranslationExtensions,NumberOfLogicalProcessors;"
        "$c = Get-CimInstance Win32_ComputerSystem | Select-Object HypervisorPresent,TotalPhysicalMemory;"
        "$g = @(Get-CimInstance Win32_VideoController | Select-Object Name,PNPDeviceID,DriverVersion);"
        "@{cpu=$p; sys=$c; gpu=$g} | ConvertTo-Json -Depth 4 -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        return json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def _dism_feature(name: str):
    """'Enabled' / 'Disabled' / 'Enable Pending' ...; None without admin."""
    if not is_admin():
        return None
    try:
        r = subprocess.run(["dism", "/English", "/Online", "/Get-FeatureInfo", f"/FeatureName:{name}"],
                           capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in r.stdout.splitlines():
        if line.strip().startswith("State :"):
            return line.split(":", 1)[1].strip()
    return None


def _item(cid, level, value, text):
    return {"id": cid, "level": level, "value": value, "text": text}


def check_os():
    cv = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    edition = _reg(cv, "EditionID") or "?"
    build = int(_reg(cv, "CurrentBuildNumber") or 0)
    name = "Windows 11" if build >= 22000 else "Windows 10"
    value = {"name": name, "edition": edition, "build": build}
    if build < 19041:
        return _item("os", "fail", value, f"{name} build {build} is too old. Gapbox needs Windows 10 version 2004 or newer.")
    if edition not in HYPERV_EDITIONS:
        return _item("os", "fail", value,
                     f"{name} {edition} does not include Hyper-V. Gapbox needs Pro, Enterprise or Education.")
    return _item("os", "pass", value, f"{name} {edition} (build {build})")


def check_virtualization(cim):
    cpu = cim.get("cpu") or {}
    hv_present = bool((cim.get("sys") or {}).get("HypervisorPresent"))
    fw = cpu.get("VirtualizationFirmwareEnabled")
    value = {"cpu": (cpu.get("Name") or "").strip(), "firmware_enabled": fw, "hypervisor_present": hv_present}
    # Windows reports the firmware flag as false while a hypervisor runs.
    if hv_present or fw:
        return _item("virtualization", "pass", value, "CPU virtualization is on")
    if fw is None:
        return _item("virtualization", "warn", value, "Could not read the CPU virtualization state")
    return _item("virtualization", "fail", value,
                 "CPU virtualization is off. Turn on Intel VT-x or AMD-V (SVM) in the BIOS or UEFI settings.")


def hyperv_state(cim=None) -> dict:
    cim = cim if cim is not None else _cim()
    hv_present = bool((cim.get("sys") or {}).get("HypervisorPresent"))
    feature = _dism_feature("Microsoft-Hyper-V-All")
    compute = _service_exists("vmcompute")
    if compute and hv_present:
        state = "running"
    elif feature == "Enable Pending" or (compute and not hv_present):
        state = "restart-needed"
    else:
        state = "off"
    return {"state": state, "feature": feature, "vmcompute": compute,
            "hypervisor_present": hv_present}


def check_hyperv(cim):
    v = hyperv_state(cim)
    if v["state"] == "running":
        return _item("hyperv", "pass", v, "Hyper-V is on and running")
    if v["state"] == "restart-needed":
        return _item("hyperv", "warn", v, "Hyper-V is on, but Windows has to restart first")
    return _item("hyperv", "warn", v, "Hyper-V is off. Setup turns it on, with one restart")


def check_admin():
    a = is_admin()
    return _item("admin", "pass" if a else "warn", a,
                 "Running as administrator" if a else "Setup asks for administrator permission once")


def check_space(data_dir: Path):
    probe = Path(data_dir)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return _item("space", "fail", {"path": str(data_dir)}, f"The drive for {data_dir} was not found")
    gb = free / 1024 ** 3
    value = {"path": str(data_dir), "drive": probe.anchor, "free_gb": round(gb, 1), "need_gb": MIN_FREE_GB}
    if gb < MIN_FREE_GB:
        return _item("space", "fail", value,
                     f"{gb:.0f} GB free on {probe.anchor}, {MIN_FREE_GB} GB needed")
    return _item("space", "pass", value, f"{gb:.0f} GB free on {probe.anchor}")


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def check_ram():
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    gb = m.ullTotalPhys / 1024 ** 3
    value = {"total_gb": round(gb, 1), "cores": os.cpu_count()}
    if gb < MIN_RAM_GB - 0.5:
        return _item("ram", "fail", value, f"{gb:.0f} GB of memory. Gapbox needs at least {MIN_RAM_GB} GB.")
    if gb < GOOD_RAM_GB - 0.5:
        return _item("ram", "warn", value, f"{gb:.0f} GB of memory. Games run better with {GOOD_RAM_GB} GB or more.")
    return _item("ram", "pass", value, f"{gb:.0f} GB, {os.cpu_count()} CPU threads")


def check_gpu(cim):
    gpus = []
    for g in cim.get("gpu") or []:
        pnp = (g.get("PNPDeviceID") or "").upper()
        ven = pnp.split("VEN_", 1)[1][:4] if "VEN_" in pnp else ""
        if ven in GPU_VENDORS:
            gpus.append({"name": (g.get("Name") or "").strip(), "vendor": GPU_VENDORS[ven],
                         "driver": g.get("DriverVersion")})
    if not gpus:
        return _item("gpu", "warn", gpus, "No supported graphics card. Games run without GPU acceleration.")
    best = next((g for g in gpus if g["vendor"] in ("NVIDIA", "AMD")), gpus[0])
    name = best["name"] if best["vendor"].lower() in best["name"].lower() else f"{best['vendor']} {best['name']}"
    return _item("gpu", "pass", gpus, name)


def run_checks(data_dir=None) -> dict:
    data_dir = Path(data_dir) if data_dir else default_data_dir()
    cim = _cim()
    items = [check_os(), check_virtualization(cim), check_hyperv(cim), check_admin(),
             check_space(data_dir), check_ram(), check_gpu(cim)]
    return {"ok": all(i["level"] != "fail" for i in items), "checks": items,
            **{i["id"]: i for i in items}}


def main(argv):
    data_dir = argv[argv.index("--data-dir") + 1] if "--data-dir" in argv else None
    res = run_checks(data_dir)
    if "--json" in argv:
        print(json.dumps(res, indent=1))
        return 0
    for i in res["checks"]:
        print(f"{i['level'].upper():5} {i['id']:15} {i['text']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
