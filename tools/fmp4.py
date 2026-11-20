"""Remux a fragmented MP4 (what a browser's MediaRecorder writes: ftyp, moov with empty tables, then moof+mdat pairs) into a classic MP4 with the
index first (ftyp, moov with full sample tables, mdat) - the layout of the real eye-tracker videos - and return the presentation time of every frame.

Only what MediaRecorder's output needs: one video track, optionally one more track (the AAC sound), no encryption. By default there is no edit list and
every track becomes one chunk of the classic file (the tracks are not interleaved: fine for test clips of a few MB). Standard library only.
    remux(data: bytes) -> (classic_mp4_bytes, pts_ms: list[float])   # pts_ms of the video track, starts at 0.0

Three options, all off by default (the default output is byte for byte what it always was), make the classic file look more like the real eye-tracker
videos, so that code which reads the sound track can be tried on them:
    remux(data, interleave_s=1.0)       # chunks of about that many seconds, and the chunks of the tracks alternate in the file (several stco entries, stsc runs)
    remux(data, audio_edit={"empty_ms": 500, "media_time": 2048})
                                        # an edit list on the sound track: an empty edit of 500 ms (written in the movie time scale), then the sound from
                                        # media time 2048 on (the media time scale of the sound track); either key may be left out
    remux(data, facts=d)                # d (a dict) is filled with facts that the classic file no longer holds: audio_timescale, audio_edit_shift_ms (how much
                                        # later than without the edit list the sound plays), audio_minus_video_start_ms (how much later the first sound sample
                                        # was stamped than the first picture in the fragmented source; the classic file starts both tracks at 0 and drops it)
"""
from __future__ import annotations

import struct


def _parse(buf: bytes, start: int = 0, end: int | None = None):
    end = len(buf) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack(">I4s", buf[pos:pos + 8])
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        yield typ, pos, pos + hdr, pos + size
        pos += size


def _box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def _full(typ: bytes, version_flags: int, payload: bytes) -> bytes:
    return _box(typ, struct.pack(">I", version_flags) + payload)


def _child(buf: bytes, box: tuple, typ: bytes):
    for t, s, p, e in _parse(buf, box[2], box[3]):
        if t == typ:
            return (t, s, p, e)
    return None


def _children(buf: bytes, box: tuple, typ: bytes) -> list:
    return [(t, s, p, e) for t, s, p, e in _parse(buf, box[2], box[3]) if t == typ]


def _track_info(data: bytes, trak: tuple, trexes: dict) -> dict:
    """What one track of the fragmented file needs to be rebuilt: its boxes, id, time scale and the defaults of its fragments."""
    mdia = _child(data, trak, b"mdia")
    mdhd = _child(data, mdia, b"mdhd")
    minf = _child(data, mdia, b"minf")
    stbl = _child(data, minf, b"stbl")
    tkhd = _child(data, trak, b"tkhd")
    hdlr = _child(data, mdia, b"hdlr")
    ver = data[tkhd[2]]
    id_at = tkhd[2] + 4 + (16 if ver == 1 else 8)                                                 # after version/flags, creation, modification
    track_id = struct.unpack(">I", data[id_at:id_at + 4])[0]
    timescale = struct.unpack(">I", data[mdhd[2] + 12:mdhd[2] + 16])[0] if data[mdhd[2]] == 0 else struct.unpack(">I", data[mdhd[2] + 20:mdhd[2] + 24])[0]
    trex = trexes.get(track_id)
    defaults = struct.unpack(">III", data[trex[2] + 12:trex[2] + 24]) if trex else (0, 0, 0)       # default duration, size, flags (after version/flags, track id, description index)
    return {"trak": trak, "mdia": mdia, "mdhd": mdhd, "minf": minf, "stsd": _child(data, stbl, b"stsd"), "tkhd": tkhd, "id": track_id, "timescale": timescale,
            "defaults": defaults, "video": hdlr is not None and data[hdlr[2] + 8:hdlr[2] + 12] == b"vide",
            "sound": hdlr is not None and data[hdlr[2] + 8:hdlr[2] + 12] == b"soun", "samples": []}


def _read_fragment(data: bytes, moof: tuple, tracks: dict) -> None:
    """Adds the samples of every track fragment (traf) of one moof to its track: (decode_time, duration, size, flags, cts_offset, file_offset)."""
    for traf in _children(data, moof, b"traf"):
        tfhd = _child(data, traf, b"tfhd")
        tfdt = _child(data, traf, b"tfdt")
        flags = struct.unpack(">I", data[tfhd[2]:tfhd[2] + 4])[0] & 0xFFFFFF
        q = tfhd[2] + 4
        track = tracks[struct.unpack(">I", data[q:q + 4])[0]]
        q += 4
        base_off = None
        d_dur, d_size, d_flags = track["defaults"]
        if flags & 0x1:
            base_off = struct.unpack(">Q", data[q:q + 8])[0]
            q += 8
        if flags & 0x2:
            q += 4
        if flags & 0x8:
            d_dur = struct.unpack(">I", data[q:q + 4])[0]
            q += 4
        if flags & 0x10:
            d_size = struct.unpack(">I", data[q:q + 4])[0]
            q += 4
        if flags & 0x20:
            d_flags = struct.unpack(">I", data[q:q + 4])[0]
            q += 4
        if base_off is None:
            base_off = moof[1]                    # default-base-is-moof (what MediaRecorder writes) or the moof start
        ver = data[tfdt[2]]
        decode = struct.unpack(">Q", data[tfdt[2] + 4:tfdt[2] + 12])[0] if ver == 1 else struct.unpack(">I", data[tfdt[2] + 4:tfdt[2] + 8])[0]
        for t2, s2, p2, e2 in _parse(data, traf[2], traf[3]):
            if t2 != b"trun":
                continue
            vf = struct.unpack(">I", data[p2:p2 + 4])[0]
            tver, tflags = vf >> 24, vf & 0xFFFFFF
            n = struct.unpack(">I", data[p2 + 4:p2 + 8])[0]
            r = p2 + 8
            data_off = 0
            if tflags & 0x1:
                data_off = struct.unpack(">i", data[r:r + 4])[0]
                r += 4
            first_flags = None
            if tflags & 0x4:
                first_flags = struct.unpack(">I", data[r:r + 4])[0]
                r += 4
            pos = base_off + data_off
            for i in range(n):
                dur, size, fl, cts = d_dur, d_size, d_flags, 0
                if tflags & 0x100:
                    dur = struct.unpack(">I", data[r:r + 4])[0]
                    r += 4
                if tflags & 0x200:
                    size = struct.unpack(">I", data[r:r + 4])[0]
                    r += 4
                if tflags & 0x400:
                    fl = struct.unpack(">I", data[r:r + 4])[0]
                    r += 4
                elif i == 0 and first_flags is not None:
                    fl = first_flags
                if tflags & 0x800:
                    cts = struct.unpack(">i" if tver else ">I", data[r:r + 4])[0]
                    r += 4
                track["samples"].append((decode, dur, size, fl, cts, pos))
                decode += dur
                pos += size


def _sample_tables(samples: list, chunk_counts: list | None = None) -> bytes:
    """stts, ctts (when needed), stsc, stsz and stss (when not every sample is a sync sample); the samples are in ONE chunk unless chunk_counts (samples per
    chunk, in order) says otherwise."""
    stts_runs: list[list[int]] = []
    for s in samples:
        if stts_runs and stts_runs[-1][1] == s[1]:
            stts_runs[-1][0] += 1
        else:
            stts_runs.append([1, s[1]])
    stts = _full(b"stts", 0, struct.pack(">I", len(stts_runs)) + b"".join(struct.pack(">II", c, d) for c, d in stts_runs))
    stsz = _full(b"stsz", 0, struct.pack(">II", 0, len(samples)) + b"".join(struct.pack(">I", s[2]) for s in samples))
    runs: list[tuple[int, int]] = []                                                  # stsc: (first chunk (1-based), samples per chunk) for each run of equal chunks
    for k, c in enumerate(chunk_counts or [len(samples)]):
        if not runs or runs[-1][1] != c:
            runs.append((k + 1, c))
    stsc = _full(b"stsc", 0, struct.pack(">I", len(runs)) + b"".join(struct.pack(">III", first, c, 1) for first, c in runs))
    sync = [i + 1 for i, s in enumerate(samples) if not (s[3] & 0x10000)]
    stss = _full(b"stss", 0, struct.pack(">I", len(sync)) + b"".join(struct.pack(">I", i) for i in sync)) if len(sync) != len(samples) else b""
    ctts = b""
    if any(s[4] for s in samples):
        neg = any(s[4] < 0 for s in samples)
        runs: list[list[int]] = []
        for s in samples:
            if runs and runs[-1][1] == s[4]:
                runs[-1][0] += 1
            else:
                runs.append([1, s[4]])
        ctts = _full(b"ctts", (1 << 24) if neg else 0, struct.pack(">I", len(runs)) + b"".join(struct.pack(">I" + ("i" if neg else "I"), c, o) for c, o in runs))
    return stts + ctts + stsc + stsz + stss


def _chunk_plan(track: dict, interleave_s: float | None) -> list[int]:
    """Samples per chunk: one chunk for the whole track, or runs of consecutive samples that fall in the same interleave_s seconds of the track's own time."""
    if not interleave_s:
        return [len(track["samples"])]
    counts, slot, at = [], None, 0
    for s in track["samples"]:
        k = int(at / track["timescale"] / interleave_s)
        if k != slot:
            counts.append(0)
            slot = k
        counts[-1] += 1
        at += s[1]
    return counts


def remux(data: bytes, *, interleave_s: float | None = None, audio_edit: dict | None = None, facts: dict | None = None) -> tuple[bytes, list[float]]:
    top = list(_parse(data))
    ftyp = next((data[s:e] for t, s, p, e in top if t == b"ftyp"), None)
    moov = next(((t, s, p, e) for t, s, p, e in top if t == b"moov"), None)
    if ftyp is None or moov is None:
        raise ValueError("not an MP4 with ftyp and moov")
    mvhd = _child(data, moov, b"mvhd")
    mvex = _child(data, moov, b"mvex")
    trexes = {}
    for trex in (_children(data, mvex, b"trex") if mvex else []):
        trexes[struct.unpack(">I", data[trex[2] + 4:trex[2] + 8])[0]] = trex
    tracks = {}
    for trak in _children(data, moov, b"trak"):
        info = _track_info(data, trak, trexes)
        tracks[info["id"]] = info
    if not tracks:
        raise ValueError("no track in the file")
    for moof in (b for b in top if b[0] == b"moof"):
        _read_fragment(data, moof, tracks)
    used = [t for t in tracks.values() if t["samples"]]
    if not used:
        raise ValueError("no samples found in the fragments")
    video = next((t for t in used if t["video"]), used[0])

    # The classic file stores only durations, so decode times there are the running sum of the durations (a gap between two fragments, i.e. a jump of
    # the fragment's own start time, disappears). The presentation times returned here are the ones the CLASSIC file encodes.
    pts_ms, dts = [], 0
    for _, dur, _, _, cts, _ in video["samples"]:
        pts_ms.append((dts + cts) * 1000.0 / video["timescale"])
        dts += dur
    mv = data[mvhd[2]]
    movie_ts = struct.unpack(">I", data[mvhd[2] + (20 if mv == 1 else 12):mvhd[2] + (24 if mv == 1 else 16)])[0]
    for t in used:
        t["total"] = sum(s[1] for s in t["samples"])                                    # duration in the media timescale
        t["movie_total"] = round(t["total"] * movie_ts / t["timescale"])
        t["chunks"] = _chunk_plan(t, interleave_s)
        t["tables"] = _sample_tables(t["samples"], t["chunks"])
        t["payload"] = b"".join(data[s[5]:s[5] + s[2]] for s in t["samples"])
        t["edts"] = b""
    sound = next((t for t in used if t["sound"]), None)
    if facts is not None:
        facts["audio_edit_shift_ms"] = 0.0
        if sound is not None:
            facts["audio_timescale"] = sound["timescale"]
            facts["audio_minus_video_start_ms"] = (sound["samples"][0][0] / sound["timescale"] - video["samples"][0][0] / video["timescale"]) * 1000.0
    if audio_edit and sound is not None:
        empty = round(float(audio_edit.get("empty_ms", 0)) * movie_ts / 1000)
        media_time = int(audio_edit.get("media_time", 0))
        if empty or media_time:
            shown = max(0, round((sound["total"] - media_time) * movie_ts / sound["timescale"]))
            entries = ([(empty, -1)] if empty else []) + [(shown, media_time)]
            sound["edts"] = _box(b"edts", _full(b"elst", 0, struct.pack(">I", len(entries)) + b"".join(struct.pack(">IiHH", seg, mt, 1, 0) for seg, mt in entries)))
            sound["movie_total"] = empty + shown
            if facts is not None:
                facts["audio_edit_shift_ms"] = float(audio_edit.get("empty_ms", 0)) - media_time * 1000.0 / sound["timescale"]

    def build_moov(chunk_offsets: list[list[int]]) -> bytes:
        traks = b""
        for t, offsets in zip(used, chunk_offsets):
            stco = _full(b"stco", 0, struct.pack(">I", len(offsets)) + b"".join(struct.pack(">I", o) for o in offsets))
            new_stbl = _box(b"stbl", data[t["stsd"][1]:t["stsd"][3]] + t["tables"] + stco)
            minf = t["minf"]
            minf_children = b"".join(data[s:e] for ty, s, p, e in _parse(data, minf[2], minf[3]) if ty != b"stbl") + new_stbl
            mdhd_b = _patch_duration(bytearray(data[t["mdhd"][1]:t["mdhd"][3]]), t["total"], kind="mdhd")                 # media timescale
            mdia = t["mdia"]
            mdia_children = mdhd_b + b"".join(data[s:e] for ty, s, p, e in _parse(data, mdia[2], mdia[3]) if ty not in (b"mdhd", b"minf")) + _box(b"minf", minf_children)
            tkhd_b = _patch_duration(bytearray(data[t["tkhd"][1]:t["tkhd"][3]]), t["movie_total"], kind="tkhd")           # movie timescale
            traks += _box(b"trak", tkhd_b + t["edts"] + _box(b"mdia", mdia_children))
        mvhd_b = _patch_duration(bytearray(data[mvhd[1]:mvhd[3]]), max(t["movie_total"] for t in used), kind="mvhd")
        return _box(b"moov", mvhd_b + traks)

    placeholder = build_moov([[0] * len(t["chunks"]) for t in used])
    mdat_start = len(ftyp) + len(placeholder) + 8
    # the chunks of all tracks in the order of their number (chunk k of every track, then chunk k + 1 ...); without interleave_s every track is one chunk, so
    # the order is track after track, as it always was
    pieces, at = [], mdat_start
    offsets: list[list[int]] = [[] for _ in used]
    cursor = [0] * len(used)                                                       # position in the payload of each track where its next chunk starts
    first_sample = [0] * len(used)
    for k in range(max(len(t["chunks"]) for t in used)):
        for ti, t in enumerate(used):
            if k < len(t["chunks"]):
                n = t["chunks"][k]
                length = sum(s[2] for s in t["samples"][first_sample[ti]:first_sample[ti] + n])
                first_sample[ti] += n
                offsets[ti].append(at)
                pieces.append(t["payload"][cursor[ti]:cursor[ti] + length])
                cursor[ti] += length
                at += length
    moov_new = build_moov(offsets)
    assert len(moov_new) == len(placeholder)
    return ftyp + moov_new + _box(b"mdat", b"".join(pieces)), pts_ms


def _patch_duration(b: bytearray, duration: int, kind: str) -> bytes:
    """Set the duration field of an mvhd / mdhd / tkhd box given as bytes including its 8-byte header (the caller passes the number in the
    timescale that belongs to that box: movie timescale for mvhd and tkhd, media timescale for mdhd)."""
    ver = b[8]
    if kind == "tkhd":
        off = 8 + 4 + (8 + 8 + 4 + 4 if ver == 1 else 4 + 4 + 4 + 4)          # after version/flags, creation, modification, track id, reserved
    else:
        off = 8 + 4 + (8 + 8 + 4 if ver == 1 else 4 + 4 + 4)                    # after version/flags, creation, modification, timescale
    if ver == 1:
        b[off:off + 8] = struct.pack(">Q", duration)
    else:
        b[off:off + 4] = struct.pack(">I", duration)
    return bytes(b)
