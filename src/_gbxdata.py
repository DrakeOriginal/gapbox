"""Transparent read for bundled data files.

In the dev tree the data files (deps/catalog.json, setup/drivers.json) are plain JSON and are read as-is.
The release build encrypts them in place (tools/encrypt_data.py) to a small keyed container so the shipped
copies are not human-readable and cannot be edited by hand. read_json() detects the container by its magic
header and decrypts it; otherwise it parses plain JSON. Same call site works for both, so behaviour is identical.

This is obfuscation-grade, not secrecy: the key is derived from a constant and is present in the compiled
binary. Combined with the native Nuitka compile it removes the last readable/editable surface in the build.
Format: b"GBX1" + HMAC-SHA256(key, ciphertext)[32] + ciphertext, where ciphertext = plaintext XOR keystream and
keystream = SHA-256(key || counter_le64) blocks. The HMAC rejects a tampered or corrupt file instead of
returning garbage.
"""
import hashlib
import hmac
import json
from pathlib import Path

MAGIC = b"GBX1"
_KEY = hashlib.sha256(b"Gapbox/air-gapped/data/v1").digest()


def _keystream(n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hashlib.sha256(_KEY + counter.to_bytes(8, "little")).digest()
        counter += 1
    return bytes(out[:n])


def _xor(data: bytes) -> bytes:
    if not data:
        return b""
    ks = _keystream(len(data))
    return (int.from_bytes(data, "big") ^ int.from_bytes(ks, "big")).to_bytes(len(data), "big")


def gbx_encrypt(plain: bytes) -> bytes:
    ct = _xor(plain)
    tag = hmac.new(_KEY, ct, hashlib.sha256).digest()
    return MAGIC + tag + ct


def gbx_decrypt(blob: bytes) -> bytes:
    tag, ct = blob[4:36], blob[36:]
    if not hmac.compare_digest(tag, hmac.new(_KEY, ct, hashlib.sha256).digest()):
        raise ValueError("Gapbox data file failed its integrity check.")
    return _xor(ct)


def read_json(path):
    raw = Path(path).read_bytes()
    if raw[:4] == MAGIC:
        raw = gbx_decrypt(raw)
    return json.loads(raw.decode("utf-8"))
