"""Minimal PE reader: imports, delay-load imports, machine type and .NET metadata.

Reads only the bytes it needs with seeks, so scanning a large game folder stays fast.
Standard library only.
"""
import re
import struct

MACHINES = {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64", 0x1C4: "arm"}
TFM_RE = re.compile(rb"\.NET(Framework|CoreApp|Standard),Version=v([0-9][0-9.]*)")


class PEError(Exception):
    pass


class PE:
    """Parsed view of one PE file. Fields stay None/empty when absent."""

    def __init__(self, path):
        self.path = path
        self.machine = None
        self.imports = []          # lowercase dll names, normal imports
        self.delay_imports = []    # lowercase dll names, delay-load imports
        self.managed = False
        self.clr_version = None    # metadata version string, e.g. "v4.0.30319"
        self.target_framework = None  # e.g. ".NETFramework,Version=v4.7.2"
        self.assembly_refs = []    # [(name, "a.b.c.d")]
        self.assembly_name = None
        with open(path, "rb") as f:
            self._f = f
            self._parse()
        self._f = None

    def _read(self, off, n):
        self._f.seek(off)
        b = self._f.read(n)
        if len(b) < n:
            raise PEError("truncated")
        return b

    def _rva2off(self, rva):
        for va, vsize, raw, rsize in self._sections:
            if va <= rva < va + max(vsize, rsize):
                return rva - va + raw
        if rva < self._hdr_size:
            return rva
        raise PEError("rva outside sections")

    def _cstr(self, rva, limit=512):
        off = self._rva2off(rva)
        self._f.seek(off)
        b = self._f.read(limit)
        return b.split(b"\0", 1)[0].decode("ascii", "replace")

    def _parse(self):
        if self._read(0, 2) != b"MZ":
            raise PEError("not MZ")
        pe_off = struct.unpack("<I", self._read(0x3C, 4))[0]
        if self._read(pe_off, 4) != b"PE\0\0":
            raise PEError("not PE")
        machine, nsec, _, _, _, opt_size, _ = struct.unpack("<HHIIIHH", self._read(pe_off + 4, 20))
        self.machine = MACHINES.get(machine, hex(machine))
        opt = pe_off + 24
        magic = struct.unpack("<H", self._read(opt, 2))[0]
        if magic == 0x10B:
            dd_off, nrva_off = opt + 96, opt + 92
        elif magic == 0x20B:
            dd_off, nrva_off = opt + 112, opt + 108
        else:
            raise PEError("bad optional header")
        self._image_base = struct.unpack("<I", self._read(opt + 28, 4))[0] if magic == 0x10B else \
            struct.unpack("<Q", self._read(opt + 24, 8))[0]
        self._hdr_size = struct.unpack("<I", self._read(opt + 60, 4))[0]
        ndirs = min(struct.unpack("<I", self._read(nrva_off, 4))[0], 16)
        dirs = [struct.unpack("<II", self._read(dd_off + 8 * i, 8)) for i in range(ndirs)]
        sec_off = opt + opt_size
        self._sections = []
        for i in range(nsec):
            s = self._read(sec_off + 40 * i, 40)
            vsize, va, rsize, raw = struct.unpack("<IIII", s[8:24])
            self._sections.append((va, vsize, raw, rsize))
        get = lambda i: dirs[i] if i < len(dirs) else (0, 0)
        self.imports = self._import_names(get(1)[0], 20, 12)
        self.delay_imports = self._import_names(get(13)[0], 32, 4, delay=True)
        clr_rva, clr_size = get(14)
        if clr_rva and clr_size:
            try:
                self._parse_clr(clr_rva)
            except (PEError, struct.error, IndexError):
                pass  # a broken CLR header still counts as managed
            self.managed = True

    def _import_names(self, rva, entry, name_at, delay=False):
        out = []
        if not rva:
            return out
        try:
            off = self._rva2off(rva)
            for i in range(4096):
                e = self._read(off + entry * i, entry)
                if not any(e):
                    break
                name_rva = struct.unpack("<I", e[name_at:name_at + 4])[0]
                if delay and not (struct.unpack("<I", e[:4])[0] & 1):
                    # old-style delay descriptors hold VAs, not RVAs
                    name_rva -= self._image_base
                if name_rva:
                    out.append(self._cstr(name_rva).lower())
        except PEError:
            pass
        return out

    def _parse_clr(self, clr_rva):
        clr = self._read(self._rva2off(clr_rva), 72)
        md_rva, md_size = struct.unpack("<II", clr[8:16])
        md = self._rva2off(md_rva)
        if self._read(md, 4) != b"BSJB":
            raise PEError("no metadata")
        vlen = struct.unpack("<I", self._read(md + 12, 4))[0]
        self.clr_version = self._read(md + 16, vlen).split(b"\0", 1)[0].decode("ascii", "replace")
        p = md + 16 + vlen + 2
        nstreams = struct.unpack("<H", self._read(p, 2))[0]
        p += 2
        streams = {}
        for _ in range(nstreams):
            so, ss = struct.unpack("<II", self._read(p, 8))
            p += 8
            name = b""
            while True:
                c = self._read(p, 4)
                p += 4
                name += c
                if b"\0" in c:
                    break
            streams[name.split(b"\0", 1)[0].decode("ascii", "replace")] = (md + so, ss)
        if "#Blob" in streams:
            bo, bs = streams["#Blob"]
            m = TFM_RE.search(self._read(bo, min(bs, 8 << 20)))
            if m:
                self.target_framework = m.group(0).decode("ascii")
        tables = streams.get("#~") or streams.get("#-")
        if tables and "#Strings" in streams:
            so, ss = streams["#Strings"]
            self._strings = self._read(so, min(ss, 16 << 20))
            self._parse_tables(*tables)

    # Row layouts of metadata tables 0x00-0x23 (ECMA-335 II.22). Codes:
    # 2/4 fixed bytes, 's' string idx, 'g' guid idx, 'b' blob idx, ('t', n) table idx, ('c', name) coded idx.
    _CODED = {
        "TypeDefOrRef": (2, [0x02, 0x01, 0x1B]),
        "HasConstant": (2, [0x04, 0x08, 0x17]),
        "HasCustomAttribute": (5, [0x06, 0x04, 0x01, 0x02, 0x08, 0x09, 0x0A, 0x00, 0x0E, 0x17, 0x14,
                                   0x11, 0x1A, 0x1B, 0x20, 0x23, 0x26, 0x27, 0x28, 0x2A, 0x2C, 0x2B]),
        "HasFieldMarshal": (1, [0x04, 0x08]),
        "HasDeclSecurity": (2, [0x02, 0x06, 0x20]),
        "MemberRefParent": (3, [0x02, 0x01, 0x1A, 0x06, 0x1B]),
        "HasSemantics": (1, [0x14, 0x17]),
        "MethodDefOrRef": (1, [0x06, 0x0A]),
        "MemberForwarded": (1, [0x04, 0x06]),
        "Implementation": (2, [0x26, 0x23, 0x27]),
        "CustomAttributeType": (3, [0x06, 0x06, 0x06, 0x0A, 0x06]),
        "ResolutionScope": (2, [0x00, 0x1A, 0x23, 0x01]),
        "TypeOrMethodDef": (1, [0x02, 0x06]),
    }
    _SCHEMA = {
        0x00: [2, "s", "g", "g", "g"],
        0x01: [("c", "ResolutionScope"), "s", "s"],
        0x02: [4, "s", "s", ("c", "TypeDefOrRef"), ("t", 0x04), ("t", 0x06)],
        0x03: [("t", 0x04)],
        0x04: [2, "s", "b"],
        0x05: [("t", 0x06)],
        0x06: [4, 2, 2, "s", "b", ("t", 0x08)],
        0x07: [("t", 0x08)],
        0x08: [2, 2, "s"],
        0x09: [("t", 0x02), ("c", "TypeDefOrRef")],
        0x0A: [("c", "MemberRefParent"), "s", "b"],
        0x0B: [2, ("c", "HasConstant"), "b"],
        0x0C: [("c", "HasCustomAttribute"), ("c", "CustomAttributeType"), "b"],
        0x0D: [("c", "HasFieldMarshal"), "b"],
        0x0E: [2, ("c", "HasDeclSecurity"), "b"],
        0x0F: [2, 4, ("t", 0x02)],
        0x10: [4, ("t", 0x04)],
        0x11: ["b"],
        0x12: [("t", 0x02), ("t", 0x14)],
        0x13: [("t", 0x14)],
        0x14: [2, "s", ("c", "TypeDefOrRef")],
        0x15: [("t", 0x02), ("t", 0x17)],
        0x16: [("t", 0x17)],
        0x17: [2, "s", "b"],
        0x18: [2, ("t", 0x06), ("c", "HasSemantics")],
        0x19: [("t", 0x02), ("c", "MethodDefOrRef"), ("c", "MethodDefOrRef")],
        0x1A: ["s"],
        0x1B: ["b"],
        0x1C: [2, ("c", "MemberForwarded"), "s", ("t", 0x1A)],
        0x1D: [4, ("t", 0x04)],
        0x1E: [4, 4],
        0x1F: [4],
        0x20: [4, 2, 2, 2, 2, 4, "b", "s", "s"],
        0x21: [4],
        0x22: [4, 4, 4],
        0x23: [2, 2, 2, 2, 4, "b", "s", "s", "b"],
    }

    def _parse_tables(self, off, size):
        hdr = self._read(off, 24)
        heap_sizes = hdr[6]
        valid = struct.unpack("<Q", hdr[8:16])[0]
        p = off + 24
        rows = {}
        for t in range(64):
            if valid >> t & 1:
                rows[t] = struct.unpack("<I", self._read(p, 4))[0]
                p += 4
        if heap_sizes & 0x40:  # extra data flag (#- streams)
            p += 4
        sidx = 4 if heap_sizes & 1 else 2
        gidx = 4 if heap_sizes & 2 else 2
        bidx = 4 if heap_sizes & 4 else 2

        def width(col):
            if col in (2, 4):
                return col
            if col == "s":
                return sidx
            if col == "g":
                return gidx
            if col == "b":
                return bidx
            kind, arg = col
            if kind == "t":
                return 2 if rows.get(arg, 0) < 0x10000 else 4
            bits, tabs = self._CODED[arg]
            big = max(rows.get(t, 0) for t in tabs)
            return 2 if big < (1 << (16 - bits)) else 4

        for t in range(0x23 + 1):
            n = rows.get(t, 0)
            if not n:
                continue
            cols = self._SCHEMA[t]
            widths = [width(c) for c in cols]
            rsize = sum(widths)
            if t in (0x20, 0x23):
                data = self._read(p, rsize * n)
                for r in range(n):
                    rec = data[r * rsize:(r + 1) * rsize]
                    vals, q = [], 0
                    for w in widths:
                        vals.append(int.from_bytes(rec[q:q + w], "little"))
                        q += w
                    name_col = 7 if t == 0x20 else 6
                    ver = ".".join(str(v) for v in vals[(0 if t == 0x23 else 1):(4 if t == 0x23 else 5)])
                    name = self._string(vals[name_col])
                    if t == 0x23:
                        self.assembly_refs.append((name, ver))
                    else:
                        self.assembly_name = name
            p += rsize * n

    def _string(self, idx):
        s = self._strings
        end = s.find(b"\0", idx)
        return s[idx:end if end >= 0 else len(s)].decode("utf-8", "replace")


def read_pe(path):
    """Return a PE or None when the file is not a readable PE image."""
    try:
        return PE(path)
    except (OSError, PEError, struct.error, IndexError, ValueError):
        return None
