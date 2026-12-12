"""Turn on Hyper-V and resume setup after the restart.

Needs administrator rights. Never restarts the PC itself: it reports that a restart is
needed and leaves a RunOnce entry that starts Gapbox at the next setup stage after logon.
"""
import subprocess
import sys
import winreg
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from setup.checks import hyperv_state, is_admin  # noqa: E402
from setup.progress import SetupError, null_progress  # noqa: E402

NO_WINDOW = 0x08000000
# Gapbox uses the Host Compute Service, so the separate Windows Hypervisor Platform feature is not needed.
FEATURES = ("Microsoft-Hyper-V-All",)
RUNONCE = r"Software\Microsoft\Windows\CurrentVersion\RunOnce"
RUNONCE_NAME = "GapboxSetup"
DISM_RESTART = 3010


def resume_command() -> str:
    """Command line that opens Gapbox and continues setup."""
    from gapbox.paths import is_bundled
    if is_bundled():
        return f'"{sys.executable}" --resume-setup'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    app = Path(__file__).resolve().parent.parent / "gapbox" / "app.py"
    return f'"{pyw if pyw.exists() else exe}" "{app}" --resume-setup'


def set_resume(cmd: str = "") -> None:
    # HKCU: setup resumes under the same account, unelevated like a normal start.
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUNONCE) as k:
        winreg.SetValueEx(k, RUNONCE_NAME, 0, winreg.REG_SZ, cmd or resume_command())


def clear_resume() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUNONCE, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, RUNONCE_NAME)
    except OSError:
        pass


def enable(progress=null_progress, resume_cmd: str = "") -> dict:
    """Turns on Hyper-V. Returns {"restart_needed": bool, "state": ...}."""
    st = hyperv_state()
    if st["state"] == "running":
        progress("hyperv", "Hyper-V is already on", 1, 1)
        return {"restart_needed": False, "state": st}
    if st["state"] == "restart-needed":
        if st["vmcompute"] and not st["hypervisor_present"] and is_admin():
            # The feature can be on while the boot entry keeps the hypervisor off; a restart alone would not help then.
            subprocess.run(["bcdedit", "/set", "hypervisorlaunchtype", "auto"], capture_output=True,
                           creationflags=NO_WINDOW)
        set_resume(resume_cmd)
        progress("hyperv", "Hyper-V is on; restart Windows to finish", 1, 1)
        return {"restart_needed": True, "state": st}
    if not is_admin():
        raise SetupError("hyperv", "Turning on Hyper-V needs administrator rights.",
                         "Start Gapbox setup again and accept the administrator prompt.")
    restart = False
    for n, feat in enumerate(FEATURES):
        progress("hyperv", f"Turning on {feat}", n, len(FEATURES))
        r = subprocess.run(["dism", "/English", "/Online", "/Enable-Feature", f"/FeatureName:{feat}",
                            "/All", "/NoRestart", "/Quiet"],
                           capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode == DISM_RESTART:
            restart = True
        elif r.returncode != 0:
            tail = (r.stdout or r.stderr or "").strip().splitlines()[-3:]
            raise SetupError("hyperv", f"Windows could not turn on {feat} (DISM error {r.returncode}).",
                             " ".join(tail))
    st = hyperv_state()
    restart = restart or st["state"] != "running"
    if restart:
        set_resume(resume_cmd)
    progress("hyperv", "Restart Windows to finish turning on Hyper-V" if restart else "Hyper-V is on",
             len(FEATURES), len(FEATURES))
    return {"restart_needed": restart, "state": st}


if __name__ == "__main__":
    import json
    print(json.dumps(hyperv_state(), indent=1))
