"""The HCS compute system document for one session."""
from __future__ import annotations

from pathlib import Path

from ..paths import COM1_PIPE, RING_SECTION, VM_OWNER
from .ring import RING_BYTES

# Input and audio go over hvsockets between the guest programs and the viewer. Everyone may bind and connect;
# an hvsocket links only this VM and the host.
_HVSOCKET_SD = "D:P(A;;FA;;;WD)"


def attachments(session_disk: Path, game_iso: Path, config_iso: Path | None = None, saves_disk: Path | None = None,
                drivers_iso: Path | None = None) -> dict:
    """The VM's drives. The host only ever hands these files to the VM; it never opens one of them as a disk."""
    att = {
        "0": {"Type": "VirtualDisk", "Path": str(session_disk)},
        # The game, its dependencies and the guest tools: a DVD, so nothing in the VM can write back.
        "1": {"Type": "Iso", "Path": str(game_iso)},
    }
    if config_iso:   # this start's display settings, the drop folder and saves waiting to go back in
        att["2"] = {"Type": "Iso", "Path": str(config_iso)}
    if saves_disk:   # the guest keeps the player's saves here; it outlives the Windows disk
        att["3"] = {"Type": "VirtualDisk", "Path": str(saves_disk)}
    if drivers_iso:  # the host GPU drivers the guest copies into its HostDriverStore
        att["4"] = {"Type": "Iso", "Path": str(drivers_iso)}
    return att


def build(session_disk: Path, game_iso: Path, memory_mb: int, cpus: int, width: int, height: int,
          config_iso: Path | None = None, saves_disk: Path | None = None, drivers_iso: Path | None = None) -> dict:
    devices = {
        "HvSocket": {"HvSocketConfig": {"DefaultBindSecurityDescriptor": _HVSOCKET_SD,
                                        "DefaultConnectSecurityDescriptor": _HVSOCKET_SD}},
        "Scsi": {"Primary": {"Attachments": attachments(session_disk, game_iso, config_iso, saves_disk, drivers_iso)}},
        "VideoMonitor": {"HorizontalResolution": int(width), "VerticalResolution": int(height)},
        "EnhancedModeVideo": {},
        "ComPorts": {"0": {"NamedPipe": COM1_PIPE}},
        "SharedMemory": {"Regions": [{
            "SectionName": "\\BaseNamedObjects\\" + RING_SECTION, "StartOffset": 0, "Length": RING_BYTES,
            "AllowGuestWrite": True, "HiddenFromGuest": False}]},
        # No "NetworkAdapters": the VM must not reach the internet, the LAN or the host's services.
    }
    return {
        "SchemaVersion": {"Major": 2, "Minor": 3},
        "Owner": VM_OWNER,
        # If the runner dies the VM goes with it instead of running on unseen.
        "ShouldTerminateOnLastHandleClosed": True,
        "VirtualMachine": {
            # A VM that resets in place does not open COM1 again, so the runner starts a new one.
            "StopOnReset": True,
            # Boot the Windows disk (SCSI LUN 0) straight away, never a DVD or the network first.
            "Chipset": {"Uefi": {"EnableDebugger": False,
                                 "BootThis": {"DevicePath": "Primary", "DeviceType": "ScsiDrive", "DiskNumber": 0}}},
            "ComputeTopology": {
                # The MMIO gaps leave room for the GPU-PV aperture, which is added after start.
                "Memory": {"AllowOvercommit": True, "SizeInMB": int(memory_mb), "LowMmioGapInMB": 3072,
                           "HighMmioBaseInMB": 36864, "HighMmioGapInMB": 32768},
                "Processor": {"Count": int(cpus), "ExposeVirtualizationExtensions": True},
            },
            "Devices": devices,
        },
    }
