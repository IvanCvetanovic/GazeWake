"""Read the structure of an MP4 file (boxes only, never the picture data): box order, duration, tracks, codec, frame count.

`probe(read, size)` needs a function read(offset, length) -> bytes, so it works on a plain file and on a byte range inside a zip file.
What matters for playing the file in a browser while it is read in pieces:
  * `moov_before_mdat` - if the index (moov) comes first, the browser can start without reading the whole file;
  * `edit_list` - an edit list shifts the presentation time of the first frame (not interpreted here, only reported).
"""
from __future__ import annotations

import struct
from typing import Callable

Reader = Callable[[int, int], bytes]
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
MAX_BOX_READ = 256 * 1024 * 1024
MAX_TOP_LEVEL_BOXES = 50_000       # a normal MP4 has fewer than ten (a 4-hour fragmented one about 30,000); stops a file of millions of tiny boxes (about 2 s)


class Mp4Error(Exception):
    pass


def _boxes(buf: bytes, start: int = 0, end: int | None = None):
    """Yield (type, payload_start, box_end) for the boxes in buf[start:end]."""
    end = len(buf) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack(">I4s", buf[pos:pos + 8])
        header = 8
        if size == 1:
            if pos + 16 > end:
                raise Mp4Error("truncated 64-bit box header")
            size = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise Mp4Error(f"box {typ!r} claims a size that does not fit")
        yield typ, pos + header, pos + size
        pos += size


def top_level(read: Reader, size: int) -> list[dict]:
    """Top-level boxes in file order, reading only their 8/16-byte headers: [{type, offset, size}]. A real video has a handful of top-level boxes
    (ftyp, moov, mdat, ...); more than MAX_TOP_LEVEL_BOXES means the file is not a normal MP4 (every header costs one read), so Mp4Error."""
    # (the probe is optional for the viewer: NeonExport treats Mp4Error as "the index says nothing")
    out, pos = [], 0
    while pos + 8 <= size:
        if len(out) >= MAX_TOP_LEVEL_BOXES:
            raise Mp4Error(f"more than {MAX_TOP_LEVEL_BOXES} top-level boxes: not a normal MP4")
        head = read(pos, 16)
        if len(head) < 8:
            break
        box_size, typ = struct.unpack(">I4s", head[:8])
        if box_size == 1:
            box_size = struct.unpack(">Q", head[8:16])[0]
        elif box_size == 0:
            box_size = size - pos
        if box_size < 8 or pos + box_size > size:
            raise Mp4Error(f"top-level box {typ!r} at {pos} does not fit in the file")
        out.append({"type": typ.decode("latin-1"), "offset": pos, "size": box_size})
        pos += box_size
    return out


def _full(buf: bytes, p: int) -> tuple[int, int]:
    ver_flags = struct.unpack(">I", buf[p:p + 4])[0]
    return ver_flags >> 24, p + 4


def _mvhd_or_mdhd(buf: bytes, p: int) -> tuple[int, int]:
    ver, p = _full(buf, p)
    if ver == 1:
        return struct.unpack(">I", buf[p + 16:p + 20])[0], struct.unpack(">Q", buf[p + 20:p + 28])[0]
    return struct.unpack(">I", buf[p + 8:p + 12])[0], struct.unpack(">I", buf[p + 12:p + 16])[0]


def _track(buf: bytes, start: int, end: int) -> dict:
    t: dict = {"handler": None, "codec": None, "width": None, "height": None, "frames": None, "timescale": None, "duration": None, "edit_list": False}
    for typ, p, e in _boxes(buf, start, end):
        if typ == b"tkhd":
            ver, q = _full(buf, p)
            q += 24 if ver == 1 else 16                       # creation, modification, track id, reserved
            q += 8 if ver == 1 else 4                         # duration
            q += 8 + 2 + 2 + 2 + 2 + 36                       # reserved, layer, alt group, volume, reserved, matrix
            w, h = struct.unpack(">II", buf[q:q + 8])
            t["width"], t["height"] = w / 65536, h / 65536
        elif typ == b"edts":
            t["edit_list"] = True
            for t2, p2, e2 in _boxes(buf, p, e):
                if t2 == b"elst":
                    ver, q = _full(buf, p2)
                    n = struct.unpack(">I", buf[q:q + 4])[0]
                    q += 4
                    entries = []
                    for _ in range(n):
                        if ver == 1:
                            seg, media = struct.unpack(">Qq", buf[q:q + 16])
                            q += 20                           # + media rate (2 + 2)
                        else:
                            seg, media = struct.unpack(">Ii", buf[q:q + 8])
                            q += 12
                        entries.append({"segment_duration": seg, "media_time": media})   # segment in movie timescale, media_time in media timescale (-1 = empty edit)
                    t["edits"] = entries
        elif typ == b"mdia":
            for t2, p2, e2 in _boxes(buf, p, e):
                if t2 == b"mdhd":
                    t["timescale"], t["duration"] = _mvhd_or_mdhd(buf, p2)
                elif t2 == b"hdlr":
                    t["handler"] = buf[p2 + 8:p2 + 12].decode("latin-1")
                elif t2 == b"minf":
                    for t3, p3, e3 in _boxes(buf, p2, e2):
                        if t3 != b"stbl":
                            continue
                        for t4, p4, e4 in _boxes(buf, p3, e3):
                            if t4 == b"stsd":
                                t["codec"] = buf[p4 + 12:p4 + 16].decode("latin-1")
                            elif t4 == b"stts":
                                n = struct.unpack(">I", buf[p4 + 4:p4 + 8])[0]
                                t["frames"] = sum(struct.unpack(">I", buf[p4 + 8 + 8 * i:p4 + 12 + 8 * i])[0] for i in range(n))
    return t


def probe(read: Reader, size: int) -> dict:
    """Structure summary of an MP4: boxes, moov_before_mdat, duration_s, tracks (handler, codec, size, frames, fps)."""
    boxes = top_level(read, size)
    order = [b["type"] for b in boxes]
    moov = next((b for b in boxes if b["type"] == "moov"), None)
    if moov is None:
        raise Mp4Error("no moov box (no index): not a playable MP4")
    if moov["size"] > MAX_BOX_READ:
        raise Mp4Error("moov box is unreasonably large")
    buf = read(moov["offset"], moov["size"])
    info: dict = {"top_level": order, "moov_before_mdat": "mdat" not in order or order.index("moov") < order.index("mdat"),
                  "moov_bytes": moov["size"], "duration_s": None, "movie_timescale": None, "tracks": []}
    for typ, p, e in _boxes(buf, 8, len(buf)):
        if typ == b"mvhd":
            ts, dur = _mvhd_or_mdhd(buf, p)
            info["movie_timescale"] = ts
            info["duration_s"] = dur / ts if ts else None
        elif typ == b"trak":
            tr = _track(buf, p, e)
            if tr["frames"] and tr["timescale"] and tr["duration"]:
                tr["fps"] = tr["frames"] / (tr["duration"] / tr["timescale"])
            info["tracks"].append(tr)
    return info
