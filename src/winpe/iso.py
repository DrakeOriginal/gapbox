"""CD images written from host folders with IMAPI2FS. The image is a plain file the VM opens as a DVD drive; nothing
is attached to or mounted on the host. A boot image gets an El Torito UEFI boot record (no-prompt boot sector), so
the VM's firmware starts Windows PE from it without waiting for a key."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

NO_WINDOW = 0x08000000

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public static class GapboxPeIso {
    public static long Write(object stream, string path, long total) {
        var src = (IStream)stream;
        var buf = new byte[1 << 20];
        IntPtr got = Marshal.AllocHGlobal(4);
        long done = 0;
        try {
            using (var f = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.None, 1 << 20)) {
                while (done < total) {
                    Marshal.WriteInt32(got, 0);
                    src.Read(buf, buf.Length, got);
                    int n = Marshal.ReadInt32(got);
                    if (n <= 0) break;
                    f.Write(buf, 0, n);
                    done += n;
                }
            }
        } finally { Marshal.FreeHGlobal(got); }
        return done;
    }
    [DllImport("shlwapi.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHCreateStreamOnFileEx(string file, int mode, int attrs, bool create, IntPtr template, out IStream stream);
    public static object Open(string path) { IStream s; SHCreateStreamOnFileEx(path, 0x20, 0, false, IntPtr.Zero, out s); return s; }
}
'@
function Add-Folder($dir, [string]$src) {
    foreach ($it in (Get-ChildItem -LiteralPath $src -Force)) {
        if ($it.PSIsContainer) {
            $dir.AddDirectory($it.Name)
            Add-Folder $dir.Item($it.Name) $it.FullName
        } else {
            $dir.AddFile($it.Name, [GapboxPeIso]::Open($it.FullName))
        }
    }
}
$fsi = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
$fsi.FreeMediaBlocks = 0
$fsi.VolumeName = $env:GAPBOX_ISO_LABEL
if ($env:GAPBOX_ISO_BOOT) {
    $fsi.FileSystemsToCreate = 7          # ISO 9660 + Joliet + UDF: the El Torito record lives in ISO 9660
    $bo = New-Object -ComObject IMAPI2FS.BootOptions
    $bo.AssignBootImage([GapboxPeIso]::Open($env:GAPBOX_ISO_BOOT))
    $bo.PlatformId = 0xEF                 # UEFI
    $bo.Emulation = 0                     # no emulation
    $bo.Manufacturer = 'Gapbox'
    $fsi.BootImageOptions = $bo
} else {
    $fsi.FileSystemsToCreate = 4          # UDF only: long names and big files
}
Add-Folder $fsi.Root $env:GAPBOX_ISO_SRC
$img = $fsi.CreateResultImage()
$total = [long]$img.TotalBlocks * [long]$img.BlockSize
$n = [GapboxPeIso]::Write($img.ImageStream, $env:GAPBOX_ISO_OUT, $total)
if ($n -ne $total) { throw "image cut short: $n of $total bytes" }
Write-Output "ISO_OK $n"
"""


def write(out: Path, label: str, src: Path, boot_image: Path | None = None, timeout: float = 1800) -> Path:
    """Write the folder src as the CD image out; boot_image (efisys_noprompt.bin) makes it UEFI-bootable.
    The old image is replaced only once the new one is complete."""
    out = Path(out)
    part = out.with_name(out.name + ".part")
    env = {**os.environ, "GAPBOX_ISO_SRC": str(src), "GAPBOX_ISO_OUT": str(part), "GAPBOX_ISO_LABEL": label[:16],
           "GAPBOX_ISO_BOOT": str(boot_image) if boot_image else ""}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _SCRIPT],
                       capture_output=True, text=True, timeout=timeout, env=env, creationflags=NO_WINDOW,
                       errors="replace")
    text = (r.stdout or "") + (r.stderr or "")
    if "ISO_OK" not in text or not part.is_file():
        raise RuntimeError(f"could not write {out.name}: {text.strip()[-400:]}")
    os.replace(part, out)
    return out


if __name__ == "__main__":
    import sys
    a = sys.argv[1:]
    print(json.dumps(str(write(Path(a[0]), a[1], Path(a[2]), Path(a[3]) if len(a) > 3 else None))))
