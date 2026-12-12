"""Encrypt data files in place to the Gapbox container (release build step only).

The dev tree keeps plain JSON; the build runs this on the COPIES inside the built app folder so the shipped
data (deps/catalog.json, setup/drivers.json) is not human-readable or hand-editable. The app reads both forms
transparently (src/_gbxdata.py). Usage: py -3 tools/encrypt_data.py <file> [<file> ...]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from _gbxdata import MAGIC, gbx_decrypt, gbx_encrypt  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: encrypt_data.py <file> [<file> ...]", file=sys.stderr)
        return 2
    rc = 0
    for a in argv:
        p = Path(a)
        if not p.is_file():
            print(f"   missing: {p}", file=sys.stderr)
            rc = 1
            continue
        raw = p.read_bytes()
        if raw[:4] == MAGIC:
            print(f"   already encrypted: {p.name}")
            continue
        json.loads(raw.decode("utf-8"))                 # refuse to encrypt anything that is not valid JSON
        blob = gbx_encrypt(raw)
        if gbx_decrypt(blob) != raw:                    # prove the round-trip before we overwrite the file
            print(f"   round-trip failed: {p}", file=sys.stderr)
            return 1
        p.write_bytes(blob)
        print(f"   encrypted: {p.name}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
