"""The setup VM's way back to the host that never needs COM1 and never attaches a disk on the host.

The host writes a small fixed VHD as a plain file: an MBR with one FAT16 partition holding GAPBOX.TAG. Windows PE
sees it as a second disk, gives it a letter, finds it by the tag and appends every report line to REPORT.TXT. After
the VM is gone the host reads REPORT.TXT straight out of the file bytes (MBR -> FAT16 root -> cluster chain)."""
from __future__ import annotations

import struct
import time
import uuid
from pathlib import Path

NAME = "basebuild-report.vhd"
TAG = "GAPBOX.TAG"
FILE = "REPORT.TXT"
SECTOR = 512
DISK_SECTORS = 16384          # 8 MiB
PART_LBA = 2048
ROOT_ENTRIES = 512
LABEL = b"GBREPORT   "


def _short(name: str) -> bytes:
    base, _, ext = name.partition(".")
    return base.ljust(8).encode("ascii") + ext.ljust(3).encode("ascii")


def _geometry(sectors: int) -> tuple[int, int, int]:
    """CHS from the VHD spec (appendix: CHS calculation)."""
    sectors = min(sectors, 65535 * 16 * 255)
    if sectors >= 65535 * 16 * 63:
        spt, heads = 255, 16
        cth = sectors // spt
    else:
        spt = 17
        cth = sectors // spt
        heads = max(4, (cth + 1023) // 1024)
        if cth >= heads * 1024 or heads > 16:
            spt, heads = 31, 16
            cth = sectors // spt
        if cth >= heads * 1024:
            spt, heads = 63, 16
            cth = sectors // spt
    return cth // heads, heads, spt


def _footer(size: int) -> bytes:
    c, h, s = _geometry(size // SECTOR)
    f = bytearray(struct.pack(">8sIIQI4sI4sQQHBBII16sB", b"conectix", 2, 0x00010000, 0xFFFFFFFFFFFFFFFF,
                              int(time.time()) - 946684800, b"gbx ", 0x00010000, b"Wi2k", size, size, c, h, s,
                              2, 0, uuid.uuid4().bytes, 0))
    f += bytes(SECTOR - len(f))
    struct.pack_into(">I", f, 64, ~sum(f) & 0xFFFFFFFF)
    return bytes(f)


def _layout(total: int) -> tuple[int, int, int]:
    """(sectors per FAT, root dir sectors, cluster count) for a FAT16 volume of total sectors, 1 sector per cluster."""
    root = ROOT_ENTRIES * 32 // SECTOR
    fat = 1
    while True:
        clusters = total - 1 - root - 2 * fat
        if (clusters + 2) * 2 <= fat * SECTOR:
            return fat, root, clusters
        fat += 1


def write(path: Path) -> Path:
    """Write the empty report disk (fixed VHD) to path and return it."""
    total = DISK_SECTORS - PART_LBA
    fat, root, clusters = _layout(total)
    if not 4085 <= clusters < 65525:
        raise RuntimeError(f"report disk layout is not FAT16 ({clusters} clusters)")
    img = bytearray(DISK_SECTORS * SECTOR)
    # MBR: disk signature, one FAT16 (LBA) partition
    struct.pack_into("<I", img, 440, uuid.uuid4().int & 0xFFFFFFFF)
    struct.pack_into("<B3sB3sII", img, 446, 0, b"\xfe\xff\xff", 0x0E, b"\xfe\xff\xff", PART_LBA, total)
    img[510:512] = b"\x55\xaa"
    p = PART_LBA * SECTOR
    bs = struct.pack("<3s8sHBHBHHBHHHII", b"\xeb\x3c\x90", b"MSDOS5.0", SECTOR, 1, 1, 2, ROOT_ENTRIES,
                     total if total < 65536 else 0, 0xF8, fat, 63, 255, PART_LBA, 0 if total < 65536 else total)
    bs += struct.pack("<BBBI11s8s", 0x80, 0, 0x29, uuid.uuid4().int & 0xFFFFFFFF, LABEL, b"FAT16   ")
    img[p:p + len(bs)] = bs
    img[p + 510:p + 512] = b"\x55\xaa"
    for i in range(2):
        struct.pack_into("<HH", img, p + (1 + i * fat) * SECTOR, 0xFFF8, 0xFFFF)
    r = p + (1 + 2 * fat) * SECTOR
    img[r:r + 11] = LABEL
    img[r + 11] = 0x08
    img[r + 32:r + 43] = _short(TAG)
    img[r + 43] = 0x20
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(bytes(img) + _footer(len(img)))
    tmp.replace(path)
    return path


def read(path: Path) -> str:
    """REPORT.TXT from the report disk file, "" when the guest never wrote it. Plain file reads only."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return ""
    if len(data) < 2 * SECTOR or data[510:512] != b"\x55\xaa":
        return ""
    p = struct.unpack_from("<I", data, 454)[0] * SECTOR
    bps, spc, res, nfat, nroot, _t16, _m, fat = struct.unpack_from("<HBHBHHBH", data, p + 11)
    if bps != SECTOR or not spc or not fat:
        return ""
    fat_at = p + res * bps
    root_at = fat_at + nfat * fat * bps
    data_at = root_at + nroot * 32
    want = _short(FILE)
    for i in range(nroot):
        e = data[root_at + i * 32:root_at + i * 32 + 32]
        if not e or e[0] == 0:
            break
        if e[0] == 0xE5 or e[11] & 0x0F == 0x0F or e[11] & 0x18:
            continue
        if e[:11].upper() != want:
            continue
        cluster, size = struct.unpack_from("<H", e, 26)[0], struct.unpack_from("<I", e, 28)[0]
        out, seen, csize = bytearray(), set(), spc * bps
        while 2 <= cluster < 0xFFF8 and cluster not in seen and len(out) < size:
            seen.add(cluster)
            at = data_at + (cluster - 2) * csize
            out += data[at:at + csize]
            cluster = struct.unpack_from("<H", data, fat_at + cluster * 2)[0]
        return bytes(out[:size]).decode("utf-8", "replace")
    return ""
