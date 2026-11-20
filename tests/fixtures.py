"""Synthetic test data (made up; no real recording is involved)."""
from __future__ import annotations

import random
import struct
import zlib
from pathlib import Path


def build_zip(path: Path, members: list[tuple[str, bytes, bytes, bytes]]) -> None:
    """Write a zip by hand, every member STORED: members = [(name, data, local_extra, central_extra)].
    The local and the central extra fields may differ in length - real exports do that, and a reader that takes the data position from the
    central directory's numbers instead of the local header would then read the wrong bytes."""
    out = bytearray()
    central = bytearray()
    for name, data, local_extra, central_extra in members:
        nb = name.encode("utf-8")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        offset = len(out)
        out += struct.pack("<4sHHHHHIIIHH", b"PK\x03\x04", 20, 0, 0, 0, 0x21, crc, len(data), len(data), len(nb), len(local_extra)) + nb + local_extra + data
        central += struct.pack("<4sHHHHHHIIIHHHHHII", b"PK\x01\x02", 20, 20, 0, 0, 0, 0x21, crc, len(data), len(data), len(nb), len(central_extra), 0, 0, 0, 0, offset)
        central += nb + central_extra
    cd_offset = len(out)
    out += central
    out += struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, len(members), len(members), len(central), cd_offset, 0)
    Path(path).write_bytes(bytes(out))


def random_bytes(n: int, seed: int = 1) -> bytes:
    return random.Random(seed).randbytes(n)
