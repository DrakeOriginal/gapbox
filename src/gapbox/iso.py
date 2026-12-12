"""Read-only CD images (UDF) that carry files into the VM. An image is a plain file the VM opens as a DVD drive, so
nothing is ever attached to or mounted on the host to fill it."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger("gapbox")

# IMAPI2FS builds the image straight from host folders; its result is a COM IStream that a small C# helper copies
# to the file.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public static class GapboxIsoWriter {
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
    // STGM_READ | STGM_SHARE_DENY_WRITE: the same as AddTree, but a file another program holds is skipped, not fatal
    public static object Open(string path) { IStream s; SHCreateStreamOnFileEx(path, 0x20, 0, false, IntPtr.Zero, out s); return s; }
}
'@
$skipped = New-Object System.Collections.Generic.List[string]
function Add-Folder($dir, [string]$src) {
    # AddTree stops at the first file it cannot open (a driver's log a service keeps open); this adds file by file.
    foreach ($it in (Get-ChildItem -LiteralPath $src -Force)) {
        if ($it.PSIsContainer) {
            $dir.AddDirectory($it.Name)
            Add-Folder $dir.Item($it.Name) $it.FullName
        } else {
            $s = $null
            try { $s = [GapboxIsoWriter]::Open($it.FullName) } catch { $skipped.Add($it.FullName) }
            if ($null -ne $s) { $dir.AddFile($it.Name, $s) }
        }
    }
}
$fsi = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
$fsi.FileSystemsToCreate = 4          # UDF only: long names and files over 4 GB
$fsi.FreeMediaBlocks = 0              # no media size limit
$fsi.VolumeName = $env:GAPBOX_ISO_LABEL
foreach ($e in (Get-Content -LiteralPath $env:GAPBOX_ISO_LIST -Raw -Encoding UTF8 | ConvertFrom-Json)) {
    $d = $fsi.Root
    if ($e.dest) {
        foreach ($part in $e.dest.Split('\')) {
            # IFsiDirectoryItem has no Exists(); Item() throws when the name is missing.
            $next = $null
            try { $next = $d.Item($part) } catch { }
            if ($null -eq $next) { $d.AddDirectory($part); $next = $d.Item($part) }
            $d = $next
        }
    }
    Add-Folder $d $e.src
}
$img = $fsi.CreateResultImage()
$total = [long]$img.TotalBlocks * [long]$img.BlockSize
$n = [GapboxIsoWriter]::Write($img.ImageStream, $env:GAPBOX_ISO_OUT, $total)
if ($n -ne $total) { throw "image cut short: $n of $total bytes" }
foreach ($x in $skipped) { Write-Output "ISO_SKIPPED $x" }
Write-Output "ISO_OK $n"
"""


def build(out: Path, label: str, entries: list[tuple[str, Path]], timeout: float = 3600) -> Path:
    """Write a UDF image whose folder dest holds the contents of the host folder src, for each (dest, src); dest ""
    is the root. The old image is replaced only once the new one is complete."""
    from .disks import powershell   # disks imports this module
    part = out.with_name(out.name + ".part")          # overwritten by the next build if this one fails
    listing = out.with_name(out.name + ".list.json")  # what went into the image; kept for reading
    listing.write_text(json.dumps([{"dest": d.replace("/", "\\").strip("\\"), "src": str(s)}
                                   for d, s in entries if Path(s).is_dir()], indent=1), encoding="utf-8")
    r = powershell(_SCRIPT, timeout=timeout, env={"GAPBOX_ISO_LIST": str(listing), "GAPBOX_ISO_OUT": str(part),
                                                  "GAPBOX_ISO_LABEL": label[:32]})
    text = (r.stdout or "") + (r.stderr or "")
    if "ISO_OK" not in text or not part.is_file():
        raise RuntimeError(f"could not write {out.name}: {text.strip()[-400:]}")
    os.replace(part, out)
    for ln in text.splitlines():
        if ln.startswith("ISO_SKIPPED "):
            log.warning("%s: left out %s (another program holds it)", out.name, ln[12:])
    log.info("wrote %s (%d MB)", out, out.stat().st_size >> 20)
    return out


def signature(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def cached(out: Path, sig: object, label: str, entries, loose=None) -> Path:
    """Build the image unless the last one came from the same signature. loose(folder) writes small generated files
    into a scratch folder that becomes the image root next to the entries."""
    sig_file = out.with_suffix(".sig")
    want = signature(sig)
    try:
        have = sig_file.read_text(encoding="utf-8").strip()
    except OSError:
        have = ""
    if have == want and out.is_file():
        log.info("%s unchanged, reusing it", out.name)
        return out
    if sig_file.exists():
        sig_file.write_text("", encoding="utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    # The generated files live in a fixed folder next to the image; an old one is moved aside, never deleted.
    scratch = out.with_name(out.stem + ".loose")
    if scratch.exists():
        aside = out.parent / "_moved-aside" / time.strftime("%Y-%m-%d")
        aside.mkdir(parents=True, exist_ok=True)
        shutil.move(str(scratch), str(aside / f"{scratch.name}-{time.strftime('%H%M%S')}-{os.getpid()}"))
    scratch.mkdir(parents=True)
    if loose:
        loose(scratch)
    build(out, label, [("", scratch), *entries])
    sig_file.write_text(want, encoding="utf-8")
    return out


def forget(out: Path) -> None:
    """The next cached() call rebuilds the image."""
    sig_file = out.with_suffix(".sig")
    if sig_file.exists():
        sig_file.write_text("", encoding="utf-8")
