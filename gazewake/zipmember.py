"""Find where a STORED (uncompressed) member of a zip file starts, so that it can be read with plain byte ranges.

Eye-tracker exports keep the scene video uncompressed ("stored") inside the zip. Then the video's bytes are simply the zip file's bytes
from `offset` to `offset + size`: no unpacking, no copy on disk, and a browser can seek in it through HTTP range requests.

Why not just use the numbers of the zip's central directory? The data of a member start AFTER its local header, and the local header's
name and extra fields may be longer than the central directory's copy. So the local header is read here.
"""
from __future__ import annotations

import os
import struct
import zipfile
from dataclasses import dataclass

LOCAL_FILE_HEADER = b"PK\x03\x04"


class NotStreamable(Exception):
    """The member cannot be served as a plain byte range (compressed, encrypted, damaged...). The message says why, in plain words."""


@dataclass(frozen=True)
class StoredMember:
    zip_path: str
    name: str
    offset: int      # absolute position in the zip file where the member's data begin
    size: int        # number of data bytes


def find_member(zip_path: str, suffix: str) -> str:
    """Name of the single member whose name ends with `suffix` (case-insensitive). Raises NotStreamable if there is none or several."""
    with zipfile.ZipFile(zip_path) as zf:
        hits = [n for n in zf.namelist() if n.lower().endswith(suffix.lower())]
    if len(hits) != 1:
        raise NotStreamable(f"expected exactly one member ending in {suffix!r} in the zip, found {len(hits)}")
    return hits[0]


def locate_stored(zip_path: str, name: str) -> StoredMember:
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(name)
    if info.flag_bits & 0x1:
        raise NotStreamable(f"{name} is encrypted")
    if info.compress_type != zipfile.ZIP_STORED:
        raise NotStreamable(f"{name} is compressed inside the zip (method {info.compress_type}); it would have to be unpacked to be played")
    with open(zip_path, "rb") as f:
        f.seek(info.header_offset)
        head = f.read(30)
    if len(head) < 30 or head[:4] != LOCAL_FILE_HEADER:
        raise NotStreamable(f"{name}: no valid local file header where the zip index says (damaged or unusual zip)")
    name_len, extra_len = struct.unpack("<HH", head[26:30])
    offset = info.header_offset + 30 + name_len + extra_len
    # The sizes in a zip are only claims. A stored member has the same size packed and unpacked, and its bytes must lie inside the file: otherwise a
    # range request would promise more bytes than the file has (a zip that was copied or downloaded only in part).
    if info.file_size != info.compress_size:
        raise NotStreamable(f"{name}: the sizes in the zip index do not agree (damaged or unusual zip)")
    if offset + info.file_size > os.path.getsize(zip_path):
        raise NotStreamable(f"{name}: the zip index says the member is longer than the file itself (the zip may be incomplete)")
    return StoredMember(zip_path=zip_path, name=name, offset=offset, size=info.file_size)


def read_range(member: StoredMember, start: int, length: int) -> bytes:
    """Bytes [start, start+length) of the member's own data (clipped to its size)."""
    start = max(0, start)
    length = max(0, min(length, member.size - start))
    with open(member.zip_path, "rb") as f:
        f.seek(member.offset + start)
        return f.read(length)
