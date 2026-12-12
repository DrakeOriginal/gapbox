"""Read files out of a Windows install ISO as a plain file (UDF 1.02, as Microsoft writes them).

Nothing is attached, mounted or given a drive letter on the host: the image is opened with open()
and its UDF tables are walked by hand. Enough for the setup files (boot.wim, the El Torito image, sources/sxs) and
for the edition list inside install.wim.

  py -3 -I src/deps/udf.py <file.iso> [folder]      list a folder (default: the root)
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

SECTOR = 2048


class UdfError(RuntimeError):
    pass


class Entry:
    def __init__(self, name: str, is_dir: bool, size: int, extents: list[tuple[int, int]]):
        self.name, self.is_dir, self.size, self.extents = name, is_dir, size, extents

    def __repr__(self) -> str:
        return f"<{self.name}{'/' if self.is_dir else ''} {self.size}>"


class UdfImage:
    def __init__(self, path):
        self.path = Path(path)
        self.f = open(self.path, "rb")
        try:
            self._volume()
        except Exception:
            self.f.close()
            raise

    def close(self) -> None:
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _sector(self, n: int, count: int = 1) -> bytes:
        self.f.seek(n * SECTOR)
        return self.f.read(count * SECTOR)

    @staticmethod
    def _tag(b: bytes) -> int:
        return struct.unpack_from("<H", b, 0)[0]

    def _volume(self) -> None:
        avdp = self._sector(256)
        if self._tag(avdp) != 2:
            raise UdfError(f"{self.path.name} has no UDF file system")
        length, loc = struct.unpack_from("<II", avdp, 16)
        self.part_start, fsd = None, None
        for i in range(max(1, length // SECTOR)):
            d = self._sector(loc + i)
            t = self._tag(d)
            if t == 5:      # partition descriptor
                self.part_start = struct.unpack_from("<I", d, 188)[0]
            elif t == 6:    # logical volume descriptor: the file set descriptor's place
                fsd = struct.unpack_from("<I", d, 248 + 4)[0]
            elif t == 8:
                break
        if self.part_start is None or fsd is None:
            raise UdfError(f"{self.path.name}: UDF volume descriptors incomplete")
        fs = self._sector(self.part_start + fsd)
        if self._tag(fs) != 256:
            raise UdfError(f"{self.path.name}: no UDF file set descriptor")
        root_lbn = struct.unpack_from("<I", fs, 400 + 4)[0]
        self.root = self._entry("", root_lbn)

    def _entry(self, name: str, lbn: int) -> Entry:
        b = self._sector(self.part_start + lbn)
        t = self._tag(b)
        if t == 261:
            size = struct.unpack_from("<Q", b, 56)[0]
            l_ea, l_ad = struct.unpack_from("<II", b, 168)
            base = 176
        elif t == 266:
            size = struct.unpack_from("<Q", b, 56)[0]
            l_ea, l_ad = struct.unpack_from("<II", b, 208)
            base = 216
        else:
            raise UdfError(f"{self.path.name}: unexpected descriptor {t} for {name!r}")
        file_type = b[16 + 11]
        flags = struct.unpack_from("<H", b, 16 + 18)[0]
        ads = b[base + l_ea: base + l_ea + l_ad]
        kind = flags & 7
        extents = []
        if kind == 3:           # data inside the entry itself
            extents = [(-1, 0)]
            self._inline = getattr(self, "_inline", {})
            self._inline[(name, lbn)] = ads[:size]
        else:
            step = 8 if kind == 0 else 16
            for o in range(0, len(ads) - step + 1, step):
                ln, pos = struct.unpack_from("<II", ads, o)
                if ln & 0x3FFFFFFF == 0:
                    break
                if ln >> 30 == 0:  # recorded and allocated
                    extents.append(((self.part_start + pos) * SECTOR, ln & 0x3FFFFFFF))
        e = Entry(name, file_type == 4, size, extents)
        e.key = (name, lbn)
        return e

    def _data(self, e: Entry, offset: int = 0, count: int | None = None) -> bytes:
        if e.extents == [(-1, 0)]:
            data = self._inline[e.key]
            return data[offset: None if count is None else offset + count]
        count = e.size - offset if count is None else min(count, e.size - offset)
        out = bytearray()
        pos = 0
        for start, ln in e.extents:
            if count <= 0:
                break
            if offset < pos + ln:
                skip = max(0, offset - pos)
                take = min(ln - skip, count)
                self.f.seek(start + skip)
                out += self.f.read(take)
                offset += take
                count -= take
            pos += ln
        return bytes(out)

    def listdir(self, d: Entry) -> list[Entry]:
        data = self._data(d)
        out, o = [], 0
        while o + 38 <= len(data):
            if struct.unpack_from("<H", data, o)[0] != 257:
                break
            chars, l_fi = data[o + 18], data[o + 19]
            lbn = struct.unpack_from("<I", data, o + 20 + 4)[0]
            l_iu = struct.unpack_from("<H", data, o + 36)[0]
            raw = data[o + 38 + l_iu: o + 38 + l_iu + l_fi]
            o += (38 + l_iu + l_fi + 3) & ~3
            if chars & 0x0C or not raw:        # deleted or parent
                continue
            name = raw[1:].decode("utf-16-be") if raw[0] == 16 else raw[1:].decode("latin-1")
            out.append(self._entry(name, lbn))
        return out

    def find(self, path: str) -> Entry | None:
        e = self.root
        for part in [p for p in re.split(r"[\\/]", path) if p]:
            if not e.is_dir:
                return None
            e = next((c for c in self.listdir(e) if c.name.lower() == part.lower()), None)
            if e is None:
                return None
        return e

    def read(self, path: str, offset: int = 0, count: int | None = None) -> bytes:
        e = self.find(path)
        if e is None or e.is_dir:
            raise UdfError(f"{path} is not in {self.path.name}")
        return self._data(e, offset, count)

    def copy_file(self, e: Entry, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(dst.name + ".part")
        with open(part, "wb") as out:
            if e.extents == [(-1, 0)]:
                out.write(self._data(e))
            else:
                left = e.size
                for start, ln in e.extents:
                    self.f.seek(start)
                    n = min(ln, left)
                    while n > 0:
                        chunk = self.f.read(min(n, 8 << 20))
                        if not chunk:
                            raise UdfError(f"{self.path.name} ends inside {e.name}")
                        out.write(chunk)
                        n -= len(chunk)
                        left -= len(chunk)
        if part.stat().st_size != e.size:
            raise UdfError(f"{e.name}: copied {part.stat().st_size} of {e.size} bytes")
        part.replace(dst)

    def copy(self, path: str, dst: Path) -> None:
        """Copy a file or a whole folder out of the image to dst."""
        e = self.find(path)
        if e is None:
            raise UdfError(f"{path} is not in {self.path.name}")
        if not e.is_dir:
            if not (dst.is_file() and dst.stat().st_size == e.size):
                self.copy_file(e, dst)
            return
        dst.mkdir(parents=True, exist_ok=True)
        for c in self.listdir(e):
            self.copy(f"{path}/{c.name}", dst / c.name)


def wim_images(img: UdfImage, path: str = "sources/install.wim") -> list[dict]:
    """The editions in a WIM on the image, from its XML block: [{"index", "name", "edition"}]."""
    head = img.read(path, 0, 208)
    if head[:8] != b"MSWIM\0\0\0":
        raise UdfError(f"{path} is not a WIM file")
    size = int.from_bytes(head[72:79], "little")
    offset = struct.unpack_from("<Q", head, 80)[0]
    xml = img.read(path, offset, size).decode("utf-16-le", "replace").lstrip("\ufeff")
    out = []
    for m in re.finditer(r'<IMAGE INDEX="(\d+)">(.*?)</IMAGE>', xml, re.S):
        name = re.search(r"<NAME>(.*?)</NAME>", m[2])
        ed = re.search(r"<EDITIONID>(.*?)</EDITIONID>", m[2])
        out.append({"index": int(m[1]), "name": name[1] if name else "", "edition": ed[1] if ed else ""})
    return out


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 2
    with UdfImage(argv[0]) as img:
        e = img.find(argv[1]) if len(argv) > 1 else img.root
        if e is None:
            print("not found")
            return 1
        for c in (img.listdir(e) if e.is_dir else [e]):
            print(f"{'d' if c.is_dir else '-'} {c.size:>12} {c.name}")
        if len(argv) == 1 and img.find("sources/install.wim"):
            for w in wim_images(img):
                print(w)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
