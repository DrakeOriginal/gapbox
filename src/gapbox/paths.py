"""Names and file locations. Everything Gapbox writes lives under one data folder (data_dir)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Gapbox"
VM_PREFIX = "gapbox-"                 # HCS compute system ids are gapbox-<8 hex>
VM_OWNER = "Gapbox"
COMPUTER_NAME = "GAPBOX"
GUEST_USER = "player"
# The host creates the ring as Global\<name>; HCS must be given \BaseNamedObjects\<name> for the same section
# (passing Global\ to HCS fails with 0x800700A1).
RING_SECTION = "GapboxRing"
RING_HOST_NAME = "Global\\" + RING_SECTION
VIEWER_MUTEX = "Local\\GapboxViewer"
RUNNER_MUTEX = "Global\\GapboxRunner"
COM1_PIPE = r"\\.\pipe\gapbox-com1"
PAYLOAD_LABEL = "GAPBOX_RO"
VIEWER_EXE = "gapbox_viewer.exe"
GUEST_DIR = r"C:\Gapbox"              # where the guest script and guest tools live inside the VM


def default_data_dir() -> Path:
    return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / APP_NAME


def is_bundled() -> bool:
    """True in a shipped build: PyInstaller sets sys.frozen, Nuitka sets the module global __compiled__."""
    return bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


def app_dir() -> Path:
    """The install folder in a shipped build, the repository root in a source checkout."""
    if is_bundled():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def find_app_file(*names: str) -> Path | None:
    """Find a shipped file (viewer exe, guest script) in the install or build folders."""
    root = app_dir()
    for base in (root / "bin", root / "guest", root, root / "out" / "bin", root / "out", root / "src" / "guest"):
        for name in names:
            p = base / name
            if p.is_file():
                return p
    return None


def find_native_dir() -> Path | None:
    """The folder with the guest's programs and ring driver."""
    root = app_dir()
    for d in (root / "bin" / "guest", root / "out" / "native", root / "out" / "guest", root / "native"):
        if d.is_dir() and any(d.glob("*.exe")):
            return d
    return None


@dataclass(frozen=True)
class Paths:
    data_dir: Path

    @property
    def config(self) -> Path:
        return self.data_dir / "config.json"

    # The base disk built by setup and the read-only payload disk of the current game.
    @property
    def images(self) -> Path:
        return self.data_dir / "images"

    @property
    def base_vhdx(self) -> Path:
        return self.images / "base.vhdx"

    @property
    def base_json(self) -> Path:
        return self.images / "base.json"

    @property
    def payload_vhdx(self) -> Path:
        return self.images / "payload.vhdx"

    @property
    def payload_sig(self) -> Path:
        return self.images / "payload.sig"

    # The file channel between the UI and the elevated runner.
    @property
    def run(self) -> Path:
        return self.data_dir / "run"

    @property
    def control(self) -> Path:
        return self.run / "control.cmd"

    @property
    def state(self) -> Path:
        return self.run / "state.json"

    @property
    def stats(self) -> Path:
        return self.run / "stats.txt"

    @property
    def audio(self) -> Path:
        return self.run / "audio.txt"

    @property
    def input_queue(self) -> Path:
        return self.run / "guest-input.queue"

    @property
    def vm_document(self) -> Path:
        return self.run / "vm.json"

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    @property
    def runner_log(self) -> Path:
        return self.logs / "runner.log"

    @property
    def guest_log(self) -> Path:
        return self.logs / "guest.log"

    @property
    def viewer_log(self) -> Path:
        return self.logs / "viewer.log"

    @property
    def crash_log(self) -> Path:
        return self.logs / "crash.log"

    # Game dependencies for the guest, copied onto the payload disk.
    @property
    def stage(self) -> Path:
        return self.data_dir / "stage"

    @property
    def sessions(self) -> Path:
        return self.data_dir / "sessions"

    # The one lasting Windows disk, and the record of which base and GPU driver it holds.
    @property
    def main_session(self) -> Path:
        return self.sessions / "main"

    @property
    def main_disk(self) -> Path:
        return self.main_session / "os.vhdx"

    @property
    def main_record(self) -> Path:
        return self.main_session / "disk.json"

    # Saves taken from the old Windows disk, waiting to go into the next one.
    @property
    def saves(self) -> Path:
        return self.data_dir / "saves"

    @property
    def saves_pending(self) -> Path:
        return self.saves / "pending"

    # Files in this folder are copied to the guest desktop at the next start.
    @property
    def drop(self) -> Path:
        return self.data_dir / "drop"

    @property
    def secrets(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def guest_account(self) -> Path:
        return self.secrets / "guest-account.json"

    def ensure(self) -> None:
        for d in (self.images, self.run, self.logs, self.stage, self.sessions, self.drop):
            d.mkdir(parents=True, exist_ok=True)
