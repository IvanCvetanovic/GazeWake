"""Tests of gazewake/audio_track.py (the sound track of the scene video, read from the zip), with MP4 files built here, byte by byte, from the specification.
Run:  python -I -B -X utf8 tests/test_audio_track.py        (GAZEWAKE_SKIP_SLOW=1 skips the 340,000-frame index test)

Everything is made up: no recording, no sound, no person. The MP4 builder and the ADTS bit packer below import nothing from `gazewake`; the expected
values are worked out from what the builder wrote (offsets, sizes, payloads, times), never from the code under test.
Reusable by other tests (the module is import-safe): build_mp4(AudioSpec(...)) -> (bytes, Truth); member_for(folder, mp4) -> a zipmember.StoredMember;
adts_oracle(...) and adts_fields(...) (an independent ADTS packer and reader); pack_bits(...); make_aus(n).
"""
import contextlib
import gc
import io
import json
import math
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
import uuid
import zipfile
from array import array
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import contract  # noqa: E402
import inspect_neon_zip  # noqa: E402
import synthetic  # noqa: E402
from gazewake import audio_track as at  # noqa: E402
from gazewake import neon, zipmember  # noqa: E402

SKIP_SLOW = os.environ.get("GAZEWAKE_SKIP_SLOW") == "1"
RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)      # MPEG-4 sampling_frequency_index 0..12
MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


# =====================================================================================================================
# an independent ADTS packer and reader, and a bit packer (the oracles)
# =====================================================================================================================
def pack_bits(*fields):
    """(value, width in bits) fields, most significant first, packed into bytes (zero bits at the end)."""
    acc = n = 0
    for value, width in fields:
        assert 0 <= value < (1 << width), (value, width)
        acc = (acc << width) | value
        n += width
    pad = -n % 8
    return (acc << pad).to_bytes((n + pad) // 8, "big")


def adts_oracle(object_type, sfi, cc, payload):
    return pack_bits((0xFFF, 12), (0, 1), (0, 2), (1, 1), (object_type - 1, 2), (sfi, 4), (0, 1), (cc, 3), (0, 1), (0, 1), (0, 1), (0, 1),
                     (7 + len(payload), 13), (0x7FF, 11), (0, 2)) + payload


def adts_fields(frame):
    """The header fields of an ADTS frame, read by cutting the text of its 56 bits."""
    bits = "".join(f"{b:08b}" for b in frame[:7])

    def cut(a, b):
        return int(bits[a:b], 2)
    return {"sync": cut(0, 12), "id": cut(12, 13), "layer": cut(13, 15), "protection_absent": cut(15, 16), "profile": cut(16, 18), "sfi": cut(18, 22), "private": cut(22, 23),
            "cc": cut(23, 26), "orig": cut(26, 27), "home": cut(27, 28), "cid": cut(28, 29), "cstart": cut(29, 30), "length": cut(30, 43), "fullness": cut(43, 54), "blocks": cut(54, 56)}


def split_adts(stream):
    """[(fields, payload)] of an ADTS stream, frame by frame; fails if bytes are left over."""
    out, pos = [], 0
    while pos < len(stream):
        f = adts_fields(stream[pos:pos + 7])
        assert f["sync"] == 0xFFF and f["length"] >= 7 and pos + f["length"] <= len(stream), (pos, f)
        out.append((f, stream[pos + 7:pos + f["length"]]))
        pos += f["length"]
    assert pos == len(stream)
    return out


def asc_bytes(aot=2, sfi=3, cc=1, *, frame_length_flag=0, depends=0, tail=()):
    """An AudioSpecificConfig: object type, sampling frequency index, channel configuration, GASpecificConfig flags, then optional extra (value, width) fields."""
    return pack_bits((aot, 5), (sfi, 4), (cc, 4), (frame_length_flag, 1), (depends, 1), (0, 1), *tail)


# =====================================================================================================================
# an MP4 builder (classic layout; a video track that is only a stand-in, and the sound track)
# =====================================================================================================================
def box(typ, payload=b""):
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def fullbox(typ, payload=b"", version=0, flags=0):
    return box(typ, struct.pack(">I", (version << 24) | flags) + payload)


def descr(tag, payload, long_len=False):
    n = len(payload)
    if long_len:
        length = bytes([0x80 | ((n >> 21) & 0x7F), 0x80 | ((n >> 14) & 0x7F), 0x80 | ((n >> 7) & 0x7F), n & 0x7F])
    else:
        assert n < 128
        length = bytes([n])
    return bytes([tag]) + length + payload


def esds_box(asc, oti=0x40, long_len=False, es_flags=0, es_extra=b""):
    specific = descr(5, asc, long_len)
    config = descr(4, bytes([oti, 0x15]) + b"\x00\x10\x00" + struct.pack(">II", 128000, 96000) + specific, long_len)
    return fullbox(b"esds", descr(3, struct.pack(">HB", 1, es_flags) + es_extra + config + descr(6, b"\x02", long_len), long_len))


def mp4a_entry(esds, channels=1, rate_field=48000, version=0, fourcc=b"mp4a"):
    body = bytes(6) + struct.pack(">H", 1) + struct.pack(">HHI", version, 0, 0) + struct.pack(">HHHH", channels, 16, 0, 0) + struct.pack(">I", (rate_field & 0xFFFF) << 16)
    if version == 1:
        body += bytes(16)
    return box(fourcc, body + (esds or b""))


@dataclass
class AudioSpec:
    aus: list                                  # payload bytes of every access unit
    ts: int = 48000                            # media timescale of the sound track
    sfi: int = 3                               # sampling_frequency_index written into the AudioSpecificConfig
    cc: int = 1                                # channel configuration
    deltas: list | None = None                 # duration of every access unit (default 1024)
    chunks: tuple = (4,)                       # access units per chunk, used in turn
    co64: bool = False
    edits: list | None = None                  # [(segment_duration (movie units), media_time or -1, rate_int, rate_frac)] (rate fields optional: 1, 0)
    elst_version: int = 0
    mdhd_version: int = 0
    asc: bytes | None = None
    fourcc: bytes = b"mp4a"
    entry_version: int = 0
    entry_channels: int | None = None
    entry_rate: int | None = None
    esds_kw: dict = field(default_factory=dict)
    no_esds: bool = False
    stsz_const: int = 0                        # >0: a constant sample size and no table
    entry_count: int = 1


@dataclass
class Truth:
    offsets: list                              # where each access unit starts inside the mp4 (as written by the builder)
    sizes: list
    payloads: list
    dts: list                                  # start of each access unit in media units
    chunk_counts: list
    chunk_offsets: list
    size: int


def make_aus(n, seed=1, base=20):
    """n distinct made-up access units of different sizes (the demuxer never decodes them)."""
    rnd = random.Random(seed)
    return [bytes(rnd.randrange(256) for _ in range(base + (i * 7) % 31)) for i in range(n)]


def _stsc_runs(counts):
    runs = []
    for k, c in enumerate(counts):
        if not runs or runs[-1][1] != c:
            runs.append((k + 1, c, 1))
    return runs


def _elst(edits, version):
    if isinstance(edits, tuple) and edits and edits[0] == "raw":                      # ("raw", the count written in the box, the bytes of the rows): a hostile list, built fast
        return box(b"edts", fullbox(b"elst", struct.pack(">I", edits[1]) + edits[2], version=version))
    rows = b""
    for e in edits:
        seg, media = e[0], e[1]
        ri, rf = (e[2], e[3]) if len(e) > 2 else (1, 0)
        rows += (struct.pack(">QqhH", seg, media, ri, rf) if version == 1 else struct.pack(">IihH", seg, media, ri, rf))
    return box(b"edts", fullbox(b"elst", struct.pack(">I", len(edits)) + rows, version=version))


def _mdhd(ts, dur, version):
    if version == 1:
        return fullbox(b"mdhd", struct.pack(">QQIQ", 0, 0, ts, dur) + struct.pack(">HH", 0x55C4, 0), version=1)
    return fullbox(b"mdhd", struct.pack(">IIII", 0, 0, ts, dur) + struct.pack(">HH", 0x55C4, 0))


def _trak(track_id, handler, ts, dur, movie_dur, edits, elst_version, mdhd_version, minf_head, stbl_children, width=0, height=0):
    tkhd = fullbox(b"tkhd", struct.pack(">IIIII", 0, 0, track_id, 0, movie_dur) + bytes(8) + struct.pack(">HHHH", 0, 0, 0x100 if handler == b"soun" else 0, 0)
                   + MATRIX + struct.pack(">II", width << 16, height << 16), flags=3)
    hdlr = fullbox(b"hdlr", bytes(4) + handler + bytes(12) + b"made up\x00")
    minf = box(b"minf", minf_head + box(b"stbl", b"".join(stbl_children)))
    return box(b"trak", tkhd + (_elst(edits, elst_version) if edits else b"") + box(b"mdia", _mdhd(ts, dur, mdhd_version) + hdlr + minf))


def _chunk_counts(n, pattern):
    counts, i, k = [], 0, 0
    while i < n:
        c = min(pattern[k % len(pattern)], n - i)
        counts.append(c)
        i += c
        k += 1
    return counts


def wide_box(typ, payload=b""):
    """A box whose size is written in the 64-bit field (size 1, then the 8-byte largesize): the form of an mdat over 4 GiB."""
    return struct.pack(">I4sQ", 1, typ, 16 + len(payload)) + payload


def be32(values):
    """The unsigned 32-bit big-endian bytes of a sequence of ints (fast for millions)."""
    a = array("I", values)
    if sys.byteorder == "little":
        a.byteswap()
    return a.tobytes()


def build_mp4(audio, *, movie_ts=1000, video_edits=None, moov_first=True, second_audio=None, extra_top=b"", with_video=True, mvex=False, drop_stsz=False,
              truncate_stsz=False, stsc_override=None, bad_stts_total=False, wide_mdat=False, wide_moov=False, sound_children=None, extra_traks=0):
    """A classic MP4: ftyp, moov (mvhd, a video track that is only a stand-in, the sound track) and mdat in which the chunks of video and sound alternate.
    `audio` is an AudioSpec or None (no sound track). Returns (bytes, Truth of the first sound track).
    wide_mdat / wide_moov: write that box with a 64-bit size field. sound_children: a function that gets {"stsd", "stts", "stsc", "stsz", "stco"} (boxes) and returns the
    list of the children of the sound track's stbl (to make a hostile table). extra_traks: that many empty `trak` boxes after the others."""
    n = len(audio.aus) if audio else 0
    counts = _chunk_counts(n, audio.chunks) if audio else []
    rnd = random.Random(7)
    vblobs = [bytes(rnd.randrange(256) for _ in range(9 + (j * 5) % 23)) for j in range(max(len(counts), 3))]
    parts, rel_chunks, rel_aus, rel_video, pos, i = [], [], [], [], 0, 0
    for j in range(len(vblobs)):
        rel_video.append(pos)
        parts.append(vblobs[j])
        pos += len(vblobs[j])
        if j < len(counts):
            rel_chunks.append(pos)
            for _ in range(counts[j]):
                rel_aus.append(pos)
                parts.append(audio.aus[i])
                pos += len(audio.aus[i])
                i += 1
    mdat = b"".join(parts)
    ftyp = box(b"ftyp", b"isom" + struct.pack(">I", 512) + b"isomiso2mp41")
    deltas = (audio.deltas if audio and audio.deltas else [1024] * n)
    dts, t = [], 0
    for d in deltas:
        dts.append(t)
        t += d
    media_total = t

    def sound_trak(spec, base, counts_, offsets_rel_chunks, deltas_, total):
        asc = spec.asc if spec.asc is not None else asc_bytes(2, spec.sfi, spec.cc)
        esds = None if spec.no_esds else esds_box(asc, **spec.esds_kw)
        entry = mp4a_entry(esds, spec.entry_channels or spec.cc, spec.entry_rate if spec.entry_rate is not None else (RATES[spec.sfi] if spec.sfi < 13 else 0),
                           spec.entry_version, spec.fourcc)
        stsd = fullbox(b"stsd", struct.pack(">I", spec.entry_count) + entry * spec.entry_count)
        runs_d = []
        for d in deltas_:
            if runs_d and runs_d[-1][1] == d:
                runs_d[-1][0] += 1
            else:
                runs_d.append([1, d])
        if bad_stts_total:
            runs_d[-1][0] += 1
        stts = fullbox(b"stts", struct.pack(">I", len(runs_d)) + b"".join(struct.pack(">II", c, d) for c, d in runs_d))
        runs_c = stsc_override if stsc_override is not None else _stsc_runs(counts_)
        stsc = fullbox(b"stsc", struct.pack(">I", len(runs_c)) + b"".join(struct.pack(">III", *r) for r in runs_c))
        sizes = [len(a) for a in spec.aus]
        if spec.stsz_const:
            stsz = fullbox(b"stsz", struct.pack(">II", spec.stsz_const, len(sizes)))
        else:
            table = sizes[:-3] if truncate_stsz else sizes
            stsz = fullbox(b"stsz", struct.pack(">II", 0, len(sizes)) + struct.pack(f">{len(table)}I", *table))
        co = [base + r for r in offsets_rel_chunks]
        stco = fullbox(b"co64", struct.pack(">I", len(co)) + struct.pack(f">{len(co)}Q", *co)) if spec.co64 else fullbox(b"stco", struct.pack(">I", len(co)) + struct.pack(f">{len(co)}I", *co))
        children = [stsd, stts, stsc] + ([] if drop_stsz else [stsz]) + [stco]
        if sound_children is not None:
            children = sound_children({"stsd": stsd, "stts": stts, "stsc": stsc, "stsz": stsz, "stco": stco})
        movie_dur = round(total * movie_ts / spec.ts)
        return _trak(2, b"soun", spec.ts, total, movie_dur, spec.edits, spec.elst_version, spec.mdhd_version, fullbox(b"smhd", bytes(4)), children)

    def video_trak(base):
        nv = len(vblobs)
        co = [base + r for r in rel_video]
        stsd = fullbox(b"stsd", struct.pack(">I", 1) + box(b"avc1", bytes(78)))
        stts = fullbox(b"stts", struct.pack(">III", 1, nv, 1001))
        stsc = fullbox(b"stsc", struct.pack(">IIII", 1, 1, 1, 1))
        stsz = fullbox(b"stsz", struct.pack(">II", 0, nv) + struct.pack(f">{nv}I", *[len(v) for v in vblobs]))
        stco = fullbox(b"stco", struct.pack(">I", nv) + struct.pack(f">{nv}I", *co))
        return _trak(1, b"vide", 30000, nv * 1001, round(nv * 1001 * movie_ts / 30000), video_edits, 0, 0, fullbox(b"vmhd", bytes(8), flags=1), [stsd, stts, stsc, stsz, stco], 64, 48)

    def moov(base):
        mvhd = fullbox(b"mvhd", struct.pack(">IIII", 0, 0, movie_ts, 5000) + struct.pack(">IH", 0x10000, 0x100) + bytes(10) + MATRIX + bytes(24) + struct.pack(">I", 3))
        parts = [mvhd]
        if with_video:
            parts.append(video_trak(base))
        if audio:
            parts.append(sound_trak(audio, base, counts, rel_chunks, deltas, media_total))
        if second_audio:
            parts.append(sound_trak(second_audio, base, counts, rel_chunks, [1024] * len(second_audio.aus), 1024 * len(second_audio.aus)))
        if mvex:
            parts.append(box(b"mvex", fullbox(b"trex", struct.pack(">IIIII", 2, 1, 0, 0, 0))))
        parts.extend([box(b"trak")] * extra_traks)
        return (wide_box if wide_moov else box)(b"moov", b"".join(parts))

    head = 16 if wide_mdat else 8                                      # the header of the mdat box
    mdat_box = (wide_box if wide_mdat else box)(b"mdat", mdat)
    if moov_first:
        base = len(ftyp) + len(moov(0)) + head
        data = ftyp + moov(base) + mdat_box + extra_top
    else:
        base = len(ftyp) + head
        data = ftyp + mdat_box + moov(base) + extra_top
    truth = Truth([base + r for r in rel_aus], [len(a) for a in (audio.aus if audio else [])], list(audio.aus) if audio else [], dts, counts, [base + r for r in rel_chunks], len(data))
    return data, truth


def member_for(folder, mp4, name="rec/Scene Video.mp4"):
    """The mp4 as a stored member of a new zip in `folder` (with another member in front of it, so that its offset is not 0)."""
    z = Path(folder) / f"export-{uuid.uuid4()}.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("rec/info.json", b'{"made_up": true}')
        zf.writestr(name, mp4)
    return zipmember.locate_stored(str(z), name)


def expected_ms(i, *, ts=48000, movie_ts=1000, lead=0, media_time=0, video_lead=0, step=1024, dts=None):
    """Recording-clock milliseconds at the start of access unit i, worked out from the numbers of the edit list: 1000 * ((E - V) / movie_ts + (dts - P) / ts)."""
    d = dts[i] if dts is not None else i * step
    return float(1000 * (Fraction(lead - video_lead, movie_ts) + Fraction(d - media_time, ts)))


def refusal_is_plain(tc, err, forbidden=()):
    """The refusal is one plain sentence with a snake_case code and nothing that identifies a file."""
    text = str(err) + " " + repr(err) + " " + " ".join(str(a) for a in err.args) + " " + err.message
    tc.assertRegex(err.code, contract.CODE_RE)
    tc.assertLessEqual(len(err.message), 400)
    tc.assertTrue(err.message.endswith("."), err.message)
    tc.assertEqual(contract.check_banned_words([err.message]), [])
    tc.assertIsNone(re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-", text), text)
    tc.assertIsNone(re.search(r"(?<![0-9A-Za-z])[0-9a-fA-F]{8,}(?![0-9A-Za-z])", text), text)
    tc.assertNotRegex(text, r"[A-Za-z]:[\\/]|\.zip|\.mp4|Traceback|/tmp/|\\\\")
    for bad in forbidden:
        tc.assertNotIn(bad, text)
    tc.assertIsNone(err.__cause__)
    tc.assertIsNone(err.__context__)


class Base(unittest.TestCase):
    @staticmethod
    def opens(member):
        try:
            at.open_index(member)
            return True
        except at.AudioUnavailable:
            return False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw audio ")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        at.clear_cache()
        self.addCleanup(at.clear_cache)

    def open(self, audio=None, **kw):
        data, truth = build_mp4(audio, **kw)
        member = member_for(self.dir, data)
        return member, truth

    def index(self, audio, **kw):
        member, truth = self.open(audio, **kw)
        return at.open_index(member), truth, member

    def refuse(self, audio, code, **kw):
        member, _ = self.open(audio, **kw)
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(member)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        refusal_is_plain(self, cm.exception, forbidden=(str(self.dir), Path(member.zip_path).name, Path(self.dir).name))
        return cm.exception


# =====================================================================================================================
# the sample tables: where every access unit is, how big, what it contains
# =====================================================================================================================
class Tables(Base):
    VARIANTS = {
        "48 kHz mono, stco, several chunk sizes, index first": dict(spec=dict(ts=48000, sfi=3, cc=1, chunks=(4, 3, 5)), kw={}),
        "44.1 kHz stereo, co64, one chunk, index last": dict(spec=dict(ts=44100, sfi=4, cc=2, chunks=(1000,), co64=True), kw=dict(moov_first=False)),
        "16 kHz mono, one access unit per chunk, mdhd version 1": dict(spec=dict(ts=16000, sfi=8, cc=1, chunks=(1,), mdhd_version=1), kw={}),
        "8 kHz mono, runs of 2 then 7, long descriptor lengths": dict(spec=dict(ts=8000, sfi=11, cc=1, chunks=(2, 2, 7), esds_kw=dict(long_len=True)), kw={}),
        "32 kHz stereo, ES descriptor with dependency and OCR fields": dict(spec=dict(ts=32000, sfi=5, cc=2, chunks=(6,), esds_kw=dict(es_flags=0xA0, es_extra=b"\x00\x02\x00\x03")), kw={}),
        "48 kHz, constant frame size, no table": dict(spec=dict(ts=48000, sfi=3, cc=1, chunks=(5,), stsz_const=33), kw={}),
    }

    def test_offset_size_and_payload_of_every_access_unit(self):
        for name, v in self.VARIANTS.items():
            with self.subTest(name):
                const = v["spec"].get("stsz_const", 0)
                aus = [bytes([i % 251]) * const for i in range(40)] if const else make_aus(40, seed=3)
                idx, truth, member = self.index(AudioSpec(aus, **v["spec"]), **v["kw"])
                self.assertEqual(idx.n_au, 40)
                self.assertEqual(idx.sample_rate, RATES[v["spec"]["sfi"]])
                self.assertEqual(idx.channels, v["spec"]["cc"])
                self.assertEqual(idx.media_timescale, v["spec"]["ts"])
                raw = Path(member.zip_path).read_bytes()[member.offset:member.offset + member.size]
                for i in range(40):
                    off, size = idx.au(i)
                    self.assertEqual((off, size), (truth.offsets[i], truth.sizes[i]), f"access unit {i}")
                    self.assertEqual(raw[off:off + size], aus[i])
                self.assertIsNone(idx.dts, "equal frame lengths need no table of times")
                self.assertEqual(idx.delta, 1024)

    def test_hand_worked_chunks_first_chunk_is_one_based_and_persists(self):
        # sizes 5 6 7 8 9 10 11; chunks of 3, 3 and 1 access units -> stsc: (first_chunk 1, 3 per chunk), (first_chunk 3, 1 per chunk)
        aus = [bytes([65 + i]) * (5 + i) for i in range(7)]
        idx, truth, _ = self.index(AudioSpec(aus, chunks=(3, 3, 1)))
        a, b, c = truth.chunk_offsets
        self.assertEqual(truth.chunk_counts, [3, 3, 1])
        self.assertEqual([idx.au(i)[0] for i in range(7)], [a, a + 5, a + 5 + 6, b, b + 8, b + 8 + 9, c])
        self.assertEqual([idx.au(i)[1] for i in range(7)], [5, 6, 7, 8, 9, 10, 11])

    def test_the_index_holds_the_mp4_relative_offset_not_the_zip_offset(self):
        idx, truth, member = self.index(AudioSpec(make_aus(10)))
        self.assertGreater(member.offset, 0)
        self.assertEqual(idx.au(0)[0], truth.offsets[0])

    def test_dts_is_stored_only_when_irregular(self):
        regular, _, _ = self.index(AudioSpec(make_aus(30)))
        self.assertIsNone(regular.dts)
        deltas = [1024] * 10 + [1025] * 5 + [1023] * 5 + [1024] * 10
        irregular, truth, _ = self.index(AudioSpec(make_aus(30), deltas=deltas))
        self.assertIsNotNone(irregular.dts)
        self.assertEqual(list(irregular.dts), truth.dts)
        self.assertEqual(irregular.total_media, sum(deltas))
        self.assertGreater(irregular.nbytes, regular.nbytes)

    def test_a_different_media_timescale_scales_the_frame_length(self):
        # timescale 90000 with 1024 samples at 48 kHz: one frame is 1920 ticks
        idx, _, _ = self.index(AudioSpec(make_aus(20), ts=90000, deltas=[1920] * 20))
        self.assertEqual(idx.delta, 1920)
        self.assertAlmostEqual(idx.start_ms_of(3), 3 * 1024 / 48, places=9)

    def test_moov_after_mdat_and_other_top_level_boxes(self):
        tail = box(b"free", bytes(50)) + box(b"udta", b"made up")
        idx, truth, _ = self.index(AudioSpec(make_aus(25)), moov_first=False, extra_top=tail)
        self.assertEqual([idx.au(i) for i in range(25)], list(zip(truth.offsets, truth.sizes)))


    def test_boxes_with_a_64_bit_size_field_in_front_of_and_around_the_index(self):
        # an mdat over 4 GiB is written with size 1 and an 8-byte largesize; the index box after it is found by skipping it, and the box itself may be wide too
        for name, kw in (("wide mdat, index after it", dict(moov_first=False, wide_mdat=True)),
                         ("wide mdat, index before it", dict(wide_mdat=True)),
                         ("wide index box, mdat after it", dict(wide_moov=True)),
                         ("wide mdat and wide index box, free box between", dict(moov_first=False, wide_mdat=True, wide_moov=True, extra_top=wide_box(b"free", bytes(30))))):
            with self.subTest(name):
                aus = make_aus(25, seed=8)
                idx, truth, member = self.index(AudioSpec(aus, chunks=(4, 3)), **kw)
                raw = Path(member.zip_path).read_bytes()[member.offset:member.offset + member.size]
                self.assertEqual(idx.n_au, 25)
                for i in range(25):
                    off, size = idx.au(i)
                    self.assertEqual((off, size), (truth.offsets[i], truth.sizes[i]), f"access unit {i}")
                    self.assertEqual(raw[off:off + size], aus[i])
        # a wide box in front of the index box (a free box) is skipped by its true size
        data, truth = build_mp4(AudioSpec(make_aus(25)), moov_first=False)
        wide_free = wide_box(b"free", bytes(40))
        at.clear_cache()
        idx = at.open_index(member_for(self.dir, data[:data.index(b"moov") - 4] + wide_free + data[data.index(b"moov") - 4:]))
        self.assertEqual(idx.n_au, 25)


class AdtsStream(Base):
    def test_header_bits_against_the_independent_packer_and_a_hand_worked_header(self):
        # LC (object type 2 -> profile 1), 48 kHz (index 3), mono, payload 100 bytes -> frame length 107: worked out by hand: FF F1 4C 40 0D 7F FC
        self.assertEqual(at.adts_header(2, 3, 1, 100).hex(), "fff14c400d7ffc")
        self.assertEqual(adts_oracle(2, 3, 1, bytes(100))[:7].hex(), "fff14c400d7ffc")
        for obj, sfi, cc, n in [(2, 3, 1, 100), (2, 4, 2, 0), (2, 11, 2, 8184), (2, 0, 1, 1), (2, 12, 2, 4000), (1, 8, 1, 17), (4, 5, 2, 513)]:
            self.assertEqual(at.adts_header(obj, sfi, cc, n), adts_oracle(obj, sfi, cc, bytes(n))[:7], (obj, sfi, cc, n))

    def test_the_longest_frame_has_the_longest_length_the_header_can_hold(self):
        f = adts_fields(at.adts_header(2, 3, 1, 8184))
        self.assertEqual(f["length"], 8191)
        with self.assertRaises(ValueError):
            at.adts_header(2, 3, 1, 8185)
        for size in (8184, 8185):                                        # 8184 is read, 8185 would not fit the 13 bits: the index is refused
            member, _ = self.open(AudioSpec([bytes(size)] + make_aus(5)))
            if size == 8184:
                idx = at.open_index(member)
                self.assertEqual(adts_fields(idx.adts(0, 1))["length"], 8191)
            else:
                with self.assertRaises(at.AudioUnavailable) as cm:
                    at.open_index(member)
                self.assertEqual(cm.exception.code, "damaged")
                refusal_is_plain(self, cm.exception)

    def test_every_frame_has_the_oracle_header_and_the_payload_unchanged(self):
        for name, spec in {"mono 48k": dict(ts=48000, sfi=3, cc=1), "stereo 44.1k": dict(ts=44100, sfi=4, cc=2, co64=True), "mono 8k": dict(ts=8000, sfi=11, cc=1),
                           "stereo 96k": dict(ts=96000, sfi=0, cc=2)}.items():
            with self.subTest(name):
                aus = make_aus(37, seed=5)
                idx, truth, _ = self.index(AudioSpec(aus, chunks=(5, 2, 9), **spec))
                body = idx.adts(0, 37)
                self.assertEqual(body, b"".join(adts_oracle(2, spec["sfi"], spec["cc"], a) for a in aus))
                frames = split_adts(body)
                self.assertEqual([p for _, p in frames], aus)
                self.assertTrue(all(f["profile"] == 1 and f["sfi"] == spec["sfi"] and f["cc"] == spec["cc"] and f["protection_absent"] == 1 and f["fullness"] == 0x7FF
                                    and f["blocks"] == 0 and f["id"] == 0 and f["layer"] == 0 for f, _ in frames))
                self.assertEqual(len(body), sum(len(a) + 7 for a in aus))
                self.assertEqual(at.parse_adts(body)[3]["frame_length"], len(aus[3]) + 7)

    def test_any_range_including_one_that_crosses_chunk_boundaries(self):
        aus = make_aus(60, seed=9)
        idx, truth, _ = self.index(AudioSpec(aus, chunks=(4, 7, 1, 3)))
        for first, n in [(0, 1), (3, 2), (3, 5), (10, 20), (59, 1), (0, 60), (11, 0)]:
            with self.subTest((first, n)):
                body = idx.adts(first, n)
                self.assertEqual(body, b"".join(adts_oracle(2, 3, 1, a) for a in aus[first:first + n]))

    def test_the_file_is_opened_once_and_adjacent_frames_are_read_together(self):
        aus = make_aus(40, seed=2)
        idx, truth, _ = self.index(AudioSpec(aus, chunks=(10,)))               # 4 chunks of 10, with video bytes between them
        reads = []
        real_open = open

        def spy(path, mode="r", *a, **k):
            fh = real_open(path, mode, *a, **k)
            if mode == "rb" and str(path) == idx.member.zip_path:
                reads.append("open")
                orig = fh.read
                fh.read = lambda n=-1: (reads.append(n), orig(n))[1]
            return fh
        with mock.patch("builtins.open", spy):
            idx.adts(0, 40)
        self.assertEqual(reads.count("open"), 1)
        self.assertEqual([r for r in reads if r != "open"], [sum(len(a) for a in aus[i:i + 10]) for i in (0, 10, 20, 30)])

    def test_byte_ranges_of_the_frames(self):
        aus = make_aus(40, seed=2)
        idx, truth, _ = self.index(AudioSpec(aus, chunks=(10,)))                # four chunks of 10 frames with picture bytes between them
        a, b, c, d = truth.chunk_offsets
        sums = [sum(len(x) for x in aus[i:i + 10]) for i in (0, 10, 20, 30)]
        self.assertEqual(idx.ranges(0, 40), [(0, 10, a, sums[0]), (10, 10, b, sums[1]), (20, 10, c, sums[2]), (30, 10, d, sums[3])])
        self.assertEqual(idx.ranges(7, 6), [(7, 3, a + sum(len(x) for x in aus[:7]), sum(len(x) for x in aus[7:10])), (10, 3, b, sum(len(x) for x in aus[10:13]))])
        self.assertEqual(idx.ranges(12, 3), [(12, 3, b + sum(len(x) for x in aus[10:12]), sum(len(x) for x in aus[12:15]))])
        self.assertEqual(idx.ranges(5, 0), [])
        for first, n in [(-1, 2), (0, 41), (1.5, 1), (True, 1)]:
            with self.assertRaises(at.AudioRequestError) as cm:
                idx.ranges(first, n)
            self.assertEqual(cm.exception.code, "bad_range")

    def test_bad_ranges(self):
        idx, _, _ = self.index(AudioSpec(make_aus(10)))
        for first, n in [(-1, 2), (0, 11), (10, 1), (5, -1), (1.5, 1), ("1", 1), (True, 1), (None, 1)]:
            with self.subTest((first, n)), self.assertRaises(at.AudioRequestError) as cm:
                idx.adts(first, n)
            self.assertEqual(cm.exception.code, "bad_range")

    def test_a_file_that_vanishes_or_is_locked_between_the_index_and_the_fetch_is_a_plain_refusal(self):
        idx, _, member = self.index(AudioSpec(make_aus(20)))
        forbidden = (member.zip_path, str(self.dir), Path(member.zip_path).name, Path(self.dir).name)
        # locked: the error text of the operating system names the file
        boom = PermissionError(13, "Permission denied", member.zip_path)
        self.assertIn(Path(member.zip_path).name, str(boom))
        with mock.patch.object(at, "open", side_effect=boom, create=True):
            with self.assertRaises(at.AudioUnavailable) as cm:
                idx.adts(0, 5)
        self.assertEqual(cm.exception.code, "unreadable")
        self.assertFalse(cm.exception.cacheable)
        refusal_is_plain(self, cm.exception, forbidden=forbidden)                            # (this also checks that nothing is chained to the OSError)
        # gone: the real thing
        os.remove(member.zip_path)
        with self.assertRaises(at.AudioUnavailable) as cm:
            idx.adts(0, 5)
        self.assertEqual(cm.exception.code, "unreadable")
        refusal_is_plain(self, cm.exception, forbidden=forbidden)

    def test_a_zip_that_was_cut_short_is_a_plain_refusal_not_a_short_stream(self):
        idx, truth, member = self.index(AudioSpec(make_aus(30)))
        with open(member.zip_path, "r+b") as f:
            f.truncate(member.offset + truth.offsets[20])                         # the file now ends in the middle of the sound
        with self.assertRaises(at.AudioUnavailable) as cm:
            idx.adts(0, 30)
        self.assertEqual(cm.exception.code, "damaged")
        refusal_is_plain(self, cm.exception, forbidden=(str(self.dir),))
        self.assertEqual(len(idx.adts(0, 5)), sum(len(a) + 7 for a in make_aus(30)[:5]))       # the part that is still there is served


def build_fragmented(*, n_video=30, n_audio=45, per_fragment=(10, 15), audio_first_decode=960, aus=None, video_ts=30000, video_dur=1001, audio_ts=48000, movie_ts=1000):
    """A FRAGMENTED mp4 like the one a browser's MediaRecorder writes: ftyp, moov with empty sample tables and an mvex, then moof + mdat pairs, each holding some
    video samples and some sound frames. The first sound sample is stamped `audio_first_decode` ticks, the first picture 0. Returns (bytes, aus, video sizes)."""
    aus = aus if aus is not None else make_aus(n_audio, seed=12)
    rnd = random.Random(5)
    vsizes = [300 + rnd.randrange(200) for _ in range(n_video)]
    vdata = [bytes([i % 251]) * vsizes[i] for i in range(n_video)]

    def trak(track_id, handler, ts, stsd):
        mdia = box(b"mdia", _mdhd(ts, 0, 0) + fullbox(b"hdlr", bytes(4) + handler + bytes(12) + b"made up\x00") + box(b"minf", box(b"stbl", stsd + fullbox(b"stts", struct.pack(">I", 0))
                   + fullbox(b"stsc", struct.pack(">I", 0)) + fullbox(b"stsz", struct.pack(">II", 0, 0)) + fullbox(b"stco", struct.pack(">I", 0)))))
        tkhd = fullbox(b"tkhd", struct.pack(">IIIII", 0, 0, track_id, 0, 0) + bytes(8) + struct.pack(">HHHH", 0, 0, 0, 0) + MATRIX + struct.pack(">II", 0, 0), flags=3)
        return box(b"trak", tkhd + mdia)
    v_stsd = fullbox(b"stsd", struct.pack(">I", 1) + box(b"avc1", bytes(78)))
    a_stsd = fullbox(b"stsd", struct.pack(">I", 1) + mp4a_entry(esds_box(asc_bytes(2, 3, 1)), 1, 48000))
    mvhd = fullbox(b"mvhd", struct.pack(">IIII", 0, 0, movie_ts, 0) + struct.pack(">IH", 0x10000, 0x100) + bytes(10) + MATRIX + bytes(24) + struct.pack(">I", 3))
    mvex = box(b"mvex", b"".join(fullbox(b"trex", struct.pack(">IIIII", tid, 1, 0, 0, 0)) for tid in (1, 2)))
    out = box(b"ftyp", b"iso5" + struct.pack(">I", 512) + b"iso5iso6mp41") + box(b"moov", mvhd + trak(1, b"vide", video_ts, v_stsd) + trak(2, b"soun", audio_ts, a_stsd) + mvex)
    vi = ai = 0
    seq = 1
    v_time, a_time = 0, audio_first_decode
    while vi < n_video or ai < n_audio:
        nv, na = min(per_fragment[0], n_video - vi), min(per_fragment[1], n_audio - ai)
        v_run = [(video_dur, vsizes[vi + k], 0x10000 if k else 0x0, 2002 if k % 2 else 0) for k in range(nv)]
        a_run = [(1024, len(aus[ai + k])) for k in range(na)]

        def moof(data_offset_v, data_offset_a):
            trun_v = fullbox(b"trun", struct.pack(">II", nv, data_offset_v) + b"".join(struct.pack(">IIII", d, s, f, c) for d, s, f, c in v_run), flags=0x1 | 0x100 | 0x200 | 0x400 | 0x800)
            trun_a = fullbox(b"trun", struct.pack(">II", na, data_offset_a) + b"".join(struct.pack(">II", d, s) for d, s in a_run), flags=0x1 | 0x100 | 0x200)
            traf_v = box(b"traf", fullbox(b"tfhd", struct.pack(">I", 1), flags=0x020000) + fullbox(b"tfdt", struct.pack(">Q", v_time), version=1) + trun_v)
            traf_a = box(b"traf", fullbox(b"tfhd", struct.pack(">I", 2), flags=0x020000) + fullbox(b"tfdt", struct.pack(">Q", a_time), version=1) + trun_a)
            return box(b"moof", fullbox(b"mfhd", struct.pack(">I", seq)) + (traf_v if nv else b"") + (traf_a if na else b""))
        head = len(moof(0, 0)) + 8
        v_bytes = b"".join(vdata[vi:vi + nv])
        out += moof(head, head + len(v_bytes)) + box(b"mdat", v_bytes + b"".join(aus[ai:ai + na]))
        vi, ai, seq = vi + nv, ai + na, seq + 1
        v_time += video_dur * nv
        a_time += 1024 * na
    return out, aus, vsizes


# =====================================================================================================================
# plan(): which frames cover a window of the recording clock
# =====================================================================================================================
class Plans(Base):
    """100 frames at 48 kHz (1024 samples = 21.333 ms each, 2133.33 ms in all), no edit list. The numbers in the comments are worked out by hand."""

    def setUp(self):
        super().setUp()
        self.aus = make_aus(100, seed=4)
        self.idx, self.truth, self.member = self.index(AudioSpec(self.aus, chunks=(6, 5)))

    def served(self, a, b):
        return sum(len(x) + 7 for x in self.aus[a:b])

    def check_stream(self, plan, first, last_plus_one):
        body = self.idx.adts(plan.first_au, plan.n_au)
        self.assertEqual(len(body), plan.n_bytes)
        self.assertEqual([p for _, p in split_adts(body)], self.aus[first:last_plus_one])

    def test_a_window_inside_the_file(self):
        # 100 ms = 4800 samples -> frame 4 (4096 <= 4800 < 5120); 200 ms = 9600 samples -> ends in frame 9 (9600 / 1024 = 9.375); two frames of pre-roll: 2 .. 9
        p = self.idx.plan(100, 200)
        self.assertEqual((p.first_au, p.n_au, p.preroll_au), (2, 8, 2))
        self.assertEqual(p.n_bytes, self.served(2, 10))
        self.assertAlmostEqual(p.start_ms, 2048 / 48, places=9)
        self.assertAlmostEqual(p.window_start_ms, 4096 / 48, places=9)
        self.assertAlmostEqual(p.end_ms, 10240 / 48, places=9)
        self.assertAlmostEqual(p.ms_per_sample, 1000 / 48000, places=12)                     # 1024 samples a frame: 1000 / 48000 ms a sample
        self.assertAlmostEqual(p.stretch, 1.0, places=12)
        self.assertAlmostEqual(p.start_ms + 8 * 1024 * p.ms_per_sample, p.end_ms, places=9)
        self.assertEqual((p.from_ms, p.to_ms, p.clamped, p.outside, p.drift_ms, p.timing_gap), (100.0, 200.0, False, None, 0.0, False))
        self.assertEqual((p.sample_rate, p.channels), (48000, 1))
        self.check_stream(p, 2, 10)

    def test_the_end_of_a_window_is_exclusive_and_the_start_is_inclusive(self):
        # 64 ms = 3072 samples = exactly the start of frame 3; 128 ms = 6144 = the start of frame 6 -> frames 3, 4, 5 (+ 2 before)
        p = self.idx.plan(64, 128)
        self.assertEqual((p.first_au, p.n_au, p.preroll_au), (1, 5, 2))
        self.check_stream(p, 1, 6)
        p = self.idx.plan(64, 64.0001)                                  # 3072.0048 samples: just into frame 3
        self.assertEqual((p.first_au, p.n_au), (1, 3))
        p = self.idx.plan(63.9999, 64)                                  # up to exactly the start of frame 3: frame 2 only
        self.assertEqual((p.first_au, p.n_au, p.window_start_ms), (0, 3, 2048 / 48))

    def test_a_window_that_starts_before_the_file_is_cut(self):
        p = self.idx.plan(-5000, 100)                                   # 100 ms = 4800 samples -> frames 0 .. 4; nothing before frame 0 to pre-roll
        self.assertEqual((p.first_au, p.n_au, p.preroll_au, p.clamped), (0, 5, 0, True))
        self.assertEqual((p.start_ms, p.window_start_ms), (0.0, 0.0))
        self.assertEqual(p.from_ms, -5000.0)
        self.check_stream(p, 0, 5)

    def test_a_window_wholly_before_the_file_is_an_empty_plan_not_an_error(self):
        for f, t in [(-5000, -1000), (-100, 0), (-1e12, -1e12 + 5)]:
            p = self.idx.plan(f, t)
            self.assertEqual((p.n_au, p.n_bytes, p.outside, p.start_ms, p.window_start_ms, p.end_ms, p.ms_per_sample, p.stretch, p.first_au, p.preroll_au),
                             (0, 0, "before", None, None, None, None, None, 0, 0))
        self.assertEqual(self.idx.adts(p.first_au, p.n_au), b"")

    def test_a_window_that_ends_past_the_file_is_cut(self):
        # 2000 ms = 96000 samples -> frame 93 (95232 <= 96000); the file has 100 frames; two before: 91 .. 99
        p = self.idx.plan(2000, 9000)
        self.assertEqual((p.first_au, p.n_au, p.preroll_au, p.clamped), (91, 9, 2, True))
        self.assertAlmostEqual(p.end_ms, 102400 / 48, places=9)
        self.check_stream(p, 91, 100)

    def test_a_window_wholly_past_the_file_is_an_empty_plan(self):
        for f, t in [(3000, 4000), (2134, 2200), (1e9, 1e9 + 5)]:
            p = self.idx.plan(f, t)
            self.assertEqual((p.n_au, p.n_bytes, p.outside), (0, 0, "after"))

    def test_the_pre_roll_is_two_frames_and_fewer_at_the_start(self):
        for f, t, pre, first in [(200, 300, 2, 7), (30, 60, 1, 0), (0, 10, 0, 0), (21.4, 30, 1, 0), (43, 60, 2, 0)]:
            p = self.idx.plan(f, t)
            self.assertEqual((p.preroll_au, p.first_au), (pre, first), (f, t))
        p = self.idx.plan(200, 300)                                     # 9600 samples -> frame 9; two frames of pre-roll start at frame 7
        self.assertAlmostEqual(p.start_ms - p.window_start_ms, -2 * 1024 / 48, places=9)

    def test_a_window_across_chunk_boundaries(self):
        # chunks hold 6, 5, 6, 5 ... frames: frames 4 .. 14 lie in three chunks (0-5 | 6-10 | 11-16)
        t0 = 4 * 1024 / 48 + 1.0
        t1 = 15 * 1024 / 48 - 1.0
        p = self.idx.plan(t0, t1)
        self.assertEqual((p.first_au, p.n_au), (2, 13))
        self.assertEqual(self.truth.chunk_counts[:4], [6, 5, 6, 5])
        self.check_stream(p, 2, 15)

    def test_a_window_that_is_not_a_window(self):
        for f, t in [(float("nan"), 1), (1, float("nan")), (float("inf"), 1), (0, float("inf")), (-float("inf"), 5), (5, 5), (10, 5), ("1", 2), (1, "2"), (None, 2), (1, None),
                     (True, 5), (0, 10 ** 400), (10 ** 400, 10 ** 400 + 5)]:
            with self.subTest((f, t)), self.assertRaises(at.AudioRequestError) as cm:
                self.idx.plan(f, t)
            self.assertEqual(cm.exception.code, "bad_window")
            refusal_is_plain(self, cm.exception)

    def test_integers_are_windows_too(self):
        self.assertEqual(self.idx.plan(100, 200).first_au, 2)

    def test_the_plan_is_ready_for_json(self):
        for f, t in [(100, 200), (-9, 5), (5000, 6000)]:
            d = self.idx.plan(f, t).as_dict()
            json.dumps(d, allow_nan=False)
            self.assertEqual(sorted(d), sorted(["from_ms", "to_ms", "first_au", "n_au", "preroll_au", "bytes", "start_ms", "window_start_ms", "end_ms", "ms_per_sample",
                                                "stretch", "sample_rate", "channels", "clamped", "outside", "drift_ms", "timing_gap"]))

    def test_info(self):
        d = self.idx.info()
        json.dumps(d, allow_nan=False)
        self.assertEqual((d["sample_rate"], d["channels"], d["frame_count"], d["frame_samples"], d["codec"]), (48000, 1, 100, 1024, "aac-lc"))
        self.assertAlmostEqual(d["end_ms"], 102400 / 48, places=9)
        self.assertEqual((d["start_ms"], d["max_window_s"], d["max_bytes"], d["preroll_frames"], d["regular_timing"]), (0.0, 300, 8_000_000, 2, True))


class Caps(Base):
    def test_a_request_is_at_most_300_seconds_inclusive(self):
        aus = [bytes([i % 256]) * 12 for i in range(15000)]               # 15000 frames = 320 s at 48 kHz
        idx, _, _ = self.index(AudioSpec(aus, chunks=(47,)))
        p = idx.plan(0, 300_000)                                        # 300 s = 14,400,000 samples = 14062.5 frames -> frames 0 .. 14062
        self.assertEqual((p.first_au, p.n_au), (0, 14063))
        p = idx.plan(1000, 301_000)                                     # the most frames a 300 s window can touch (14064) plus 2 of pre-roll: exactly the limit
        self.assertEqual(p.n_au, 14066)
        self.assertEqual(idx.max_au, 14066)
        self.assertEqual(len(idx.adts(p.first_au, p.n_au)), p.n_bytes)
        with self.assertRaises(at.AudioRequestError) as cm:
            idx.plan(0, 300_000.001)
        self.assertEqual(cm.exception.code, "window_too_long")
        refusal_is_plain(self, cm.exception)
        with self.assertRaises(at.AudioRequestError) as cm:
            idx.plan(-1e12, 1e12)
        self.assertEqual(cm.exception.code, "window_too_long")
        with self.assertRaises(at.AudioRequestError) as cm:
            idx.adts(0, 14067)                                          # the by-frame form has the same limit
        self.assertEqual(cm.exception.code, "window_too_long")

    def build_big(self, last_payload, n=4001):
        # 4000 frames of 1993 payload bytes + 7 header bytes = 2000 bytes each = exactly 8,000,000 bytes (48 kHz: 85.3 s)
        aus = [bytes([i % 256]) * 1993 for i in range(n)]
        aus[3999] = bytes(last_payload)
        return self.index(AudioSpec(aus, chunks=(100,)))[0]

    def test_a_request_is_at_most_8_million_bytes_counted_with_the_headers(self):
        idx = self.build_big(1993)
        self.assertEqual(len(idx.adts(0, 4000)), 8_000_000)               # exactly the limit: allowed
        with self.assertRaises(at.AudioRequestError) as cm:
            idx.adts(0, 4001)
        self.assertEqual(cm.exception.code, "too_many_bytes")
        refusal_is_plain(self, cm.exception)
        p = idx.plan(0, 85333.0)                                        # 4,095,984 samples -> frames 0 .. 3999
        self.assertEqual((p.n_au, p.n_bytes), (4000, 8_000_000))
        with self.assertRaises(at.AudioRequestError) as cm:
            idx.plan(0, 85334.0)                                        # frame 4000 as well
        self.assertEqual(cm.exception.code, "too_many_bytes")

    def test_one_byte_more_or_less_than_the_limit(self):
        self.assertEqual(len(self.build_big(1992).adts(0, 4000)), 7_999_999)
        with self.assertRaises(at.AudioRequestError) as cm:
            self.build_big(1994).adts(0, 4000)                            # 8,000,001
        self.assertEqual(cm.exception.code, "too_many_bytes")


# =====================================================================================================================
# the timeline: edit lists
# =====================================================================================================================
class Timelines(Base):
    CASES = {
        "no edit list": dict(),
        "one edit, media time 1024 (the encoder's first frame is cut)": dict(edits=[(5000, 1024)], media_time=1024),
        "an empty edit of 500 ms and media time 2048": dict(edits=[(500, -1), (4000, 2048)], lead=500, media_time=2048),
        "a start offset only: an empty edit of 250 ms, media time 0": dict(edits=[(250, -1), (4000, 0)], lead=250),
        "two empty edits (200 + 300) and media time 1024": dict(edits=[(200, -1), (300, -1), (4000, 1024)], lead=500, media_time=1024),
        "movie time scale 600: an empty edit of 300 units = 0.5 s": dict(edits=[(300, -1), (2400, 0)], movie_ts=600, lead=300),
        "the picture starts 100 ms late (empty edit in the picture track)": dict(video_edits=[(100, -1), (5000, 0)], video_lead=100),
        "empty edit 500 + media time 2048 and a picture that starts 100 ms late": dict(edits=[(500, -1), (4000, 2048)], lead=500, media_time=2048, video_edits=[(100, -1), (5000, 0)],
                                                                                    video_lead=100),
        "an empty edit after the picture's content is no delay of the picture": dict(video_edits=[(5000, 0), (100, -1)], video_lead=0),
        "version 1 edit list": dict(edits=[(500, -1), (4000, 2048)], lead=500, media_time=2048, elst_version=1),
        "44.1 kHz with a typical encoder delay of 2112 samples": dict(edits=[(3000, 2112)], media_time=2112, ts=44100, sfi=4),
        "an empty edit after the content pads the end only": dict(edits=[(4000, 1024), (700, -1)], media_time=1024),
    }

    def build(self, c):
        ts = c.get("ts", 48000)
        spec = AudioSpec(make_aus(80, seed=6), ts=ts, sfi=c.get("sfi", 3), edits=c.get("edits"), elst_version=c.get("elst_version", 0), chunks=(5, 3))
        return self.index(spec, movie_ts=c.get("movie_ts", 1000), video_edits=c.get("video_edits"))[0]

    def test_where_every_frame_plays(self):
        for name, c in self.CASES.items():
            with self.subTest(name):
                idx = self.build(c)
                kw = dict(ts=c.get("ts", 48000), movie_ts=c.get("movie_ts", 1000), lead=c.get("lead", 0), media_time=c.get("media_time", 0), video_lead=c.get("video_lead", 0))
                for i in (0, 1, 7, 79):
                    self.assertAlmostEqual(idx.start_ms_of(i), expected_ms(i, **kw), places=9, msg=f"frame {i}")
                self.assertAlmostEqual(idx.end_ms, expected_ms(80, **kw), places=9)
                self.assertAlmostEqual(idx.start_ms, expected_ms(0, **kw), places=9)

    def test_the_hand_worked_example_empty_edit_500_and_media_time_2048(self):
        # frame 0 starts at media time 0, which is 2048 ticks (42.667 ms at 48 kHz) BEFORE the media time that the edit shows at 500 ms: 500 - 42.667 = 457.333 ms
        idx = self.build(self.CASES["an empty edit of 500 ms and media time 2048"])
        self.assertAlmostEqual(idx.start_ms, 457.3333333333333, places=9)
        self.assertAlmostEqual(idx.start_ms_of(2), 500.0, places=9)           # frame 2 starts at media time 2048: exactly the start of the edit
        p = idx.plan(500, 520)
        self.assertEqual(p.first_au, 0)                                  # frame 2 is the first of the window; two frames in front of it
        self.assertEqual((p.preroll_au, p.n_au), (2, 3))
        self.assertAlmostEqual(p.start_ms, 457.3333333333333, places=9)
        self.assertAlmostEqual(p.window_start_ms, 500.0, places=9)

    def test_single_edit_with_media_time_the_window_follows_the_cut(self):
        idx = self.build(self.CASES["one edit, media time 1024 (the encoder's first frame is cut)"])
        self.assertAlmostEqual(idx.start_ms, -1024 / 48, places=9)         # frame 0 plays 21.333 ms BEFORE the first picture
        p = idx.plan(0, 50)                                             # recording time 0 = media time 1024 = the start of frame 1; 50 ms = 3424 ticks -> up to frame 3
        self.assertEqual((p.first_au, p.n_au, p.preroll_au), (0, 4, 1))
        self.assertAlmostEqual(p.start_ms, -1024 / 48, places=9)
        self.assertAlmostEqual(p.window_start_ms, 0.0, places=9)
        self.assertAlmostEqual(p.end_ms, 3072 / 48, places=9)

    def test_windows_agree_with_the_times_of_the_frames(self):
        for name, c in self.CASES.items():
            kw = dict(ts=c.get("ts", 48000), movie_ts=c.get("movie_ts", 1000), lead=c.get("lead", 0), media_time=c.get("media_time", 0), video_lead=c.get("video_lead", 0))
            idx = self.build(c)
            for f, t in [(300.5, 400.5), (-200.5, 30.5), (1500.5, 1650.5), (800.25, 801.0), (100.5, 700.5)]:
                with self.subTest((name, f, t)):
                    starts = [expected_ms(i, **kw) for i in range(81)]
                    inside = [i for i in range(80) if starts[i] < t and starts[i + 1] > f]
                    p = idx.plan(f, t)
                    if not inside:
                        self.assertEqual(p.n_au, 0)
                        continue
                    self.assertEqual((p.first_au + p.preroll_au, p.first_au + p.n_au - 1), (inside[0], inside[-1]))
                    self.assertEqual(p.preroll_au, min(2, inside[0]))

    def test_the_timeline_object_alone(self):
        tl = at.Timeline(48000, 600, 2048, 300, 0)
        self.assertAlmostEqual(tl.ms_at_media(0), 457.3333333333333, places=9)
        self.assertEqual(tl.exact_ms_at_media(2048), 500)
        self.assertEqual(tl.lead_s, Fraction(1, 2))
        for media in (0, 1, 2048, 123456, 10 ** 7):
            self.assertEqual(tl.media_at_ms(tl.exact_ms_at_media(media)), media)
        tl = at.Timeline(44100, 90000, 0, 45000, 9000)                    # E = 0.5 s, V = 0.1 s -> media time 0 plays 0.4 s after the first picture
        self.assertAlmostEqual(tl.ms_at_media(0), 400.0, places=9)
        self.assertAlmostEqual(tl.ms_at_media(44100), 1400.0, places=9)

    def test_from_edits_alone(self):
        tl = at.Timeline.from_edits(48000, 1000, [(500, -1, 1), (400, -1, 1), (4000, 2048, 1.0)], [(100, -1, 1), (5000, 0, 1)])
        self.assertEqual((tl.lead_in_units, tl.media_time, tl.video_lead_in_units, tl.media_timescale, tl.movie_timescale), (900, 2048, 100, 48000, 1000))
        self.assertEqual(at.Timeline.from_edits(48000, 1000, None), at.Timeline(48000, 1000, 0, 0, 0))
        self.assertEqual(at.Timeline.from_edits(48000, 1000, []), at.Timeline(48000, 1000, 0, 0, 0))
        for edits, code in [([(1, 5, 1), (1, 9, 1)], "several_edits"), ([(1, 5, 1), (1, -1, 1), (1, 9, 1)], "several_edits"), ([(1, 5, 2.0)], "edit_rate"), ([(1, 5, 0.5)], "edit_rate"),
                            ([(1, 5, 0)], "edit_rate"), ([(1, -1, 1)], "damaged"), ([(1, -5, 1)], "damaged")]:
            with self.assertRaises(at.AudioUnavailable) as cm:
                at.Timeline.from_edits(48000, 1000, edits)
            self.assertEqual(cm.exception.code, code, edits)

    def test_the_movie_and_media_timescales_are_not_mixed_up(self):
        # an empty edit of 600 units at movie scale 600 is 1 s; media time 48000 at scale 48000 is 1 s: both seconds, never ticks of the other
        idx = self.index(AudioSpec(make_aus(60), edits=[(600, -1), (4000, 48000)]), movie_ts=600)[0]
        self.assertAlmostEqual(idx.start_ms, 0.0, places=9)
        self.assertAlmostEqual(idx.start_ms_of(47), 47 * 1024 / 48, places=9)


# =====================================================================================================================
# stretches whose frames are not evenly spaced
# =====================================================================================================================
class Irregular(Base):
    def test_a_dropped_frame_is_flagged_for_the_stretch_that_contains_it(self):
        deltas = [1024] * 50 + [2048] + [1024] * 49                      # frame 50 lasts twice as long: everything after it starts 21.333 ms later than the even grid says
        idx, truth, _ = self.index(AudioSpec(make_aus(100), deltas=deltas))
        self.assertIsNotNone(idx.dts)
        self.assertEqual(idx.total_media, sum(deltas))
        before = idx.plan(100, 300)                                     # frames 4 .. 14
        self.assertEqual((before.drift_ms, before.timing_gap), (0.0, False))
        across = idx.plan(1000, 1300)                                   # 1000 ms = 48000 samples = frame 46 (+ 2 in front: 44) ... 1300 ms = 62400 samples -> frame 59
        self.assertEqual((across.first_au, across.n_au), (44, 16))
        # frame starts: 1024 * i up to frame 50, 1024 * (i + 1) from frame 51 on. The straight line from frame 44 (45056) to the end of frame 59 (61 * 1024 = 62464)
        # rises 1088 ticks a frame; frame 51 starts at 53248 but the line has 45056 + 7 * 1088 = 52672: 576 ticks = 12 ms, the worst of all
        self.assertAlmostEqual(across.drift_ms, 576 / 48, places=6)
        self.assertTrue(across.timing_gap)
        self.assertAlmostEqual(across.ms_per_sample, 1088 / 1024 / 48, places=12)          # a sample of this stretch is 6.25 % longer than 1/48000 s
        self.assertAlmostEqual(across.stretch, 1088 / 1024, places=12)
        after = idx.plan(1500, 1700)                                    # wholly after the gap: the start of the stretch sets the grid again
        self.assertEqual((after.drift_ms, after.timing_gap), (0.0, False))
        # the time of a frame after the gap is where the table puts it, not on the even grid
        self.assertAlmostEqual(idx.start_ms_of(60), (60 * 1024 + 1024) / 48, places=9)

    def test_a_rounding_jitter_of_one_tick_is_not_a_gap(self):
        rnd = random.Random(3)
        starts = [0] + [i * 1024 + rnd.choice((-1, 0, 0, 1)) for i in range(1, 200)]          # every start is within a tick of the even grid (as when times are rounded)
        deltas = [b - a for a, b in zip(starts, starts[1:])] + [1024]
        idx, truth, _ = self.index(AudioSpec(make_aus(200), deltas=deltas))
        p = idx.plan(500, 1500)
        self.assertLess(p.drift_ms, 0.1)
        self.assertFalse(p.timing_gap)
        # frame starts come from the table (bisect on irregular times)
        for f, t in [(333.3, 444.4), (10.1, 99.9), (3000.0, 3100.0)]:
            starts = [Fraction(d, 48) for d in truth.dts] + [Fraction(sum(deltas), 48)]
            inside = [i for i in range(200) if starts[i] < Fraction(t) and starts[i + 1] > Fraction(f)]
            q = idx.plan(f, t)
            if inside:
                self.assertEqual((q.first_au + q.preroll_au, q.first_au + q.n_au - 1), (inside[0], inside[-1]))

    def test_time_stamps_that_run_a_little_fast_stretch_the_mapping_instead_of_drifting(self):
        # every frame stamped 1020 ticks long (0.4 %: accepted): one frame is 21.25 ms of the recording clock but still holds 1024 samples
        idx, _, _ = self.index(AudioSpec(make_aus(400), deltas=[1020] * 400))
        self.assertIsNone(idx.dts)
        p = idx.plan(1000, 5000)
        self.assertAlmostEqual(p.ms_per_sample, 1020 / 1024 / 48, places=12)
        self.assertAlmostEqual(p.stretch, 1020 / 1024, places=12)
        self.assertAlmostEqual(p.start_ms + p.n_au * 1024 * p.ms_per_sample, p.end_ms, places=9)
        self.assertEqual((p.drift_ms, p.timing_gap), (0.0, False))
        # irregular stamps with a slow trend (a clock that runs 0.08 % fast, stamps rounded to whole ticks): over 300 frames the straight line still fits within a tick or two
        starts = [round(i * 1023.2) for i in range(300)]
        deltas = [b - a for a, b in zip(starts, starts[1:])] + [1023]
        idx, truth, _ = self.index(AudioSpec(make_aus(300), deltas=deltas))
        p = idx.plan(500, 5500)
        self.assertLess(p.drift_ms, 0.05)
        self.assertFalse(p.timing_gap)
        self.assertGreater(abs(p.ms_per_sample - 1000 / 48000), 1e-9)                       # not the nominal 1/48000 ms
        # the end of the piece by time stamps (what the straight line is fitted to) differs from the sample-count reckoning by about 0.08 % of the piece
        self.assertLess(abs((p.end_ms - p.start_ms) - p.n_au * 1024 * 1000 / 48000), 0.01 * (p.end_ms - p.start_ms))
        self.assertGreater(abs((p.end_ms - p.start_ms) - p.n_au * 1024 * 1000 / 48000), 0.0005 * (p.end_ms - p.start_ms))

    def test_a_time_table_that_does_not_look_like_1024_samples_a_frame_is_refused(self):
        member, _ = self.open(AudioSpec(make_aus(20), deltas=[2048] * 20))     # 2048 ticks at 48 kHz: twice as long as 1024 samples
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(member)
        self.assertEqual(cm.exception.code, "unsupported_timing")
        refusal_is_plain(self, cm.exception)
        self.index(AudioSpec(make_aus(20), deltas=[1040] * 20))               # 1.6 % off: still accepted


class Edges(Base):
    """Windows whose start or end lies exactly on the start of a frame, worked out by hand. At 32 kHz a frame of 1024 samples is exactly 32 ms, so frame k starts at 32 * k
    ms and every number below is exact in floating point (no rounding can hide a wrong comparison)."""

    def test_the_end_of_the_sound_a_regular_file(self):
        idx, _, _ = self.index(AudioSpec(make_aus(100, seed=2), ts=32000, sfi=5))            # 100 frames: 0 ... 3200 ms
        self.assertEqual(idx.end_ms, 3200.0)
        for f, t in ((3200.0, 3700.0), (3300.0, 3400.0)):
            p = idx.plan(f, t)
            self.assertEqual((p.n_au, p.outside), (0, "after"), (f, t))                      # a window that starts AT the end has no sound in it
        p = idx.plan(3199.999, 3700.0)                                                       # a thousandth of a millisecond before the end: frame 99
        self.assertEqual((p.outside, p.first_au, p.n_au, p.preroll_au, p.clamped), (None, 97, 3, 2, True))
        p = idx.plan(-100.0, 0.0)                                                            # a window that ENDS at the start of the sound has none in it
        self.assertEqual((p.n_au, p.outside), (0, "before"))
        p = idx.plan(-100.0, 0.001)
        self.assertEqual((p.outside, p.first_au, p.n_au, p.preroll_au), (None, 0, 1, 0))

    def test_frames_start_on_the_edge_a_regular_file(self):
        idx, _, _ = self.index(AudioSpec(make_aus(100, seed=2), ts=32000, sfi=5))
        p = idx.plan(640.0, 960.0)                                                           # frames 20 ... 29 (960 ms is the start of frame 30: not included); 2 in front
        self.assertEqual((p.first_au, p.n_au, p.preroll_au, p.window_start_ms, p.end_ms), (18, 12, 2, 640.0, 960.0))
        p = idx.plan(639.999, 960.0)                                                         # just before: frame 19 is in as well
        self.assertEqual((p.first_au, p.n_au), (17, 13))
        p = idx.plan(640.0, 960.001)                                                         # just after: frame 30 is in as well
        self.assertEqual((p.first_au, p.n_au), (18, 13))

    def dropped(self):
        # frame 50 lasts twice as long (a dropped frame): frame k starts at 32 * k ms up to k = 50, and at 32 * (k + 1) ms from k = 51 on; the sound ends at 32 * 101 = 3232 ms
        deltas = [1024] * 50 + [2048] + [1024] * 49
        idx, _, _ = self.index(AudioSpec(make_aus(100, seed=5), ts=32000, sfi=5, deltas=deltas))
        self.assertIsNotNone(idx.dts)
        self.assertEqual((idx.start_ms_of(50), idx.start_ms_of(51), idx.start_ms_of(60), idx.end_ms), (1600.0, 1664.0, 1952.0, 3232.0))
        return idx

    def test_frames_start_on_the_edge_a_file_with_a_dropped_frame(self):
        idx = self.dropped()
        p = idx.plan(1952.0, 2272.0)                                                         # the starts of frames 60 and 70: frames 60 ... 69 (end excluded), 2 in front
        self.assertEqual((p.first_au, p.n_au, p.preroll_au, p.window_start_ms, p.end_ms), (58, 12, 2, 1952.0, 2272.0))
        p = idx.plan(1951.999, 2272.0)                                                       # a thousandth before the start of frame 60: frame 59 is in
        self.assertEqual((p.first_au, p.n_au), (57, 13))
        p = idx.plan(1952.0, 2272.001)                                                       # a thousandth after the start of frame 70: frame 70 is in
        self.assertEqual((p.first_au, p.n_au), (58, 13))
        p = idx.plan(1632.0, 1664.0)                                                         # the gap: frame 50 is [1600, 1664), frame 51 starts at 1664 and is not in
        self.assertEqual((p.first_au, p.n_au, p.preroll_au), (48, 3, 2))                     # ... so only frame 50 plus 2 in front: 48 49 50

    def test_the_end_of_the_sound_a_file_with_a_dropped_frame(self):
        idx = self.dropped()
        self.assertEqual((idx.plan(3232.0, 3500.0).n_au, idx.plan(3232.0, 3500.0).outside), (0, "after"))
        p = idx.plan(3231.999, 3500.0)
        self.assertEqual((p.outside, p.first_au, p.n_au, p.preroll_au), (None, 97, 3, 2))

    def test_the_mean_frame_length_that_is_accepted_is_within_two_percent_of_1024_samples(self):
        # a frame stamped d ticks long (48000 ticks a second, 48000 samples a second): 1024 * 0.98 = 1003.52 and 1024 * 1.02 = 1044.48
        for d in (1004, 1024, 1044):
            self.index(AudioSpec(make_aus(20), deltas=[d] * 20))
            at.clear_cache()
        for d in (1003, 1045, 1050, 998 - 30):
            member, _ = self.open(AudioSpec(make_aus(20), deltas=[d] * 20))
            with self.assertRaises(at.AudioUnavailable) as cm:
                at.open_index(member)
            self.assertEqual((cm.exception.code, d), ("unsupported_timing", d))
            at.clear_cache()


# =====================================================================================================================
# plain refusals
# =====================================================================================================================
class Refusals(Base):
    def test_no_sound_track(self):
        self.refuse(None, "no_audio")
        e = self.refuse(AudioSpec([]), "no_audio")                          # a sound track without a single frame
        self.assertIn("empty", e.message)

    def test_two_sound_tracks(self):
        self.refuse(AudioSpec(make_aus(10)), "several_audio", second_audio=AudioSpec(make_aus(10, seed=2)))

    def test_fragmented_files(self):
        self.refuse(AudioSpec([]), "fragmented", mvex=True)                    # the empty tables and mvex of a fragmented file
        self.refuse(AudioSpec(make_aus(10)), "fragmented", mvex=True)           # mvex with full tables: the file may continue in fragments, so it is not trusted
        e = self.refuse(AudioSpec(make_aus(10)), "fragmented", drop_stsz=True, extra_top=box(b"moof", b"made up"))     # no sample table and a movie fragment after the index
        self.refuse(AudioSpec(make_aus(10)), "damaged", drop_stsz=True)         # no sample table and nothing else: damaged
        self.assertIn("fragments", e.message)

    def test_codecs_that_are_not_read(self):
        e = self.refuse(AudioSpec(make_aus(10), fourcc=b"ac-3"), "unsupported_codec")
        self.assertIn("ac-3", e.message)
        e = self.refuse(AudioSpec(make_aus(10), fourcc=b"\x00\xff\n/"), "unsupported_codec")      # four odd bytes from the file never reach the sentence
        self.assertNotIn("\n", e.message)
        self.assertNotIn("\x00", e.message)
        self.refuse(AudioSpec(make_aus(10), esds_kw=dict(oti=0x6B)), "unsupported_codec")        # MPEG-1 audio (mp3)
        self.refuse(AudioSpec(make_aus(10), entry_count=2), "unsupported_codec")
        self.refuse(AudioSpec(make_aus(10), no_esds=True), "damaged")

    def test_he_aac_in_all_its_signalling_forms(self):
        explicit_sbr = pack_bits((5, 5), (6, 4), (1, 4), (3, 4), (2, 5), (0, 3))                      # object type 5 in front: SBR on top of a 24 kHz core
        explicit_ps = pack_bits((29, 5), (6, 4), (1, 4), (3, 4), (2, 5), (0, 3))
        compatible_sbr = asc_bytes(2, 6, 1, tail=((0x2B7, 11), (5, 5), (1, 1)))                         # LC core, then the 0x2b7 extension: SBR present
        compatible_ps = asc_bytes(2, 6, 1, tail=((0x2B7, 11), (5, 5), (1, 1), (0x548, 11), (1, 1)))
        for name, asc in {"explicit SBR": explicit_sbr, "explicit PS": explicit_ps, "SBR by the compatible extension": compatible_sbr,
                          "PS by the compatible extension": compatible_ps}.items():
            with self.subTest(name):
                e = self.refuse(AudioSpec(make_aus(10), ts=24000, sfi=6, asc=asc), "he_aac")
                self.assertIn("HE-AAC", e.message)
        with self.subTest("implicit: the file's time scale is twice the core rate"):
            self.refuse(AudioSpec(make_aus(10), ts=48000, sfi=6, deltas=[2048] * 10), "he_aac")
        with self.subTest("implicit: the sample entry says twice the core rate"):
            self.refuse(AudioSpec(make_aus(10), ts=24000, sfi=6, entry_rate=48000), "he_aac")
        with self.subTest("an extension that says 'no SBR' is ordinary AAC-LC"):
            self.index(AudioSpec(make_aus(10), ts=24000, sfi=6, asc=asc_bytes(2, 6, 1, tail=((0x2B7, 11), (5, 5), (0, 1)))))

    def test_aac_of_other_kinds(self):
        cases = {
            "AAC Main": asc_bytes(1, 3, 1), "AAC LTP": asc_bytes(4, 3, 1), "an object type from the escape code": pack_bits((31, 5), (2, 6), (3, 4), (1, 4), (0, 3)),
            "frames of 960 samples": asc_bytes(2, 3, 1, frame_length_flag=1), "a core coder dependency": pack_bits((2, 5), (3, 4), (1, 4), (0, 1), (1, 1), (0, 14), (0, 1)),
            "channel configuration 0 (set in the stream)": asc_bytes(2, 3, 0), "three channels": asc_bytes(2, 3, 3), "a reserved sampling index": asc_bytes(2, 13, 1),
            "an explicit sampling rate": pack_bits((2, 5), (15, 4), (44100, 24), (1, 4), (0, 3)),
        }
        for name, asc in cases.items():
            with self.subTest(name):
                self.refuse(AudioSpec(make_aus(10), asc=asc), "unsupported_aac")
        self.refuse(AudioSpec(make_aus(10), entry_version=2), "unsupported_aac")
        self.index(AudioSpec(make_aus(10), entry_version=1))                  # the older sound entry with 16 more bytes is read

    def test_edit_lists_that_cannot_be_trusted(self):
        e = self.refuse(AudioSpec(make_aus(10), edits=[(300, 0), (300, 4096)]), "several_edits")
        self.assertIn("several parts", e.message)
        self.refuse(AudioSpec(make_aus(10), edits=[(300, -1), (300, 0), (300, -1), (300, 4096)]), "several_edits")
        self.refuse(AudioSpec(make_aus(10), edits=[(300, 0, 2, 0)]), "edit_rate")
        self.refuse(AudioSpec(make_aus(10), edits=[(300, 0, 0, 0x8000)]), "edit_rate")
        self.refuse(AudioSpec(make_aus(10), edits=[(300, -1)]), "damaged")
        self.index(AudioSpec(make_aus(10), edits=[(300, -1), (300, -1), (300, 1024), (300, -1)]))     # several EMPTY edits are fine

    def test_damaged_indexes(self):
        self.refuse(AudioSpec(make_aus(30)), "damaged", truncate_stsz=True)
        self.refuse(AudioSpec(make_aus(30)), "damaged", bad_stts_total=True)
        self.refuse(AudioSpec(make_aus(30), chunks=(5,)), "damaged", stsc_override=[(2, 5, 1)])             # the first run must start at chunk 1
        self.refuse(AudioSpec(make_aus(30), chunks=(5,)), "damaged", stsc_override=[(1, 5, 1), (9, 5, 1)])  # a run that starts after the last chunk
        self.refuse(AudioSpec(make_aus(30), chunks=(5,)), "damaged", stsc_override=[(1, 4, 1)])             # six chunks of four: 24 of 30 frames placed
        self.refuse(AudioSpec(make_aus(30), chunks=(5,)), "damaged", stsc_override=[(1, 6, 1)])             # six chunks of six: more than there are
        self.refuse(AudioSpec(make_aus(30), chunks=(5,)), "damaged", stsc_override=[(1, 5, 1), (1, 5, 1)])
        self.refuse(AudioSpec([bytes(10)] + [b""] + make_aus(5)), "damaged")                              # a frame of 0 bytes
        self.refuse(AudioSpec(make_aus(10), deltas=[1024] * 9 + [0]), "damaged")

    def test_a_file_that_ends_before_the_sound_does(self):
        data, truth = build_mp4(AudioSpec(make_aus(30)))
        for cut, label in [(len(data) - 30, "ends inside the last frame"), (truth.offsets[10] + 3, "ends in the middle of the sound")]:
            member = member_for(self.dir, data[:cut])
            with self.subTest(label), self.assertRaises(at.AudioUnavailable) as cm:
                at.open_index(member)
            self.assertEqual(cm.exception.code, "damaged")
            refusal_is_plain(self, cm.exception, forbidden=(str(self.dir),))
        data, _ = build_mp4(AudioSpec(make_aus(30)), moov_first=False)
        member = member_for(self.dir, data[:-40])                              # the index at the end is cut
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(member)
        self.assertEqual(cm.exception.code, "damaged")

    def test_not_an_mp4_at_all(self):
        for name, blob in {"random bytes": bytes(random.Random(1).randrange(256) for _ in range(3000)), "empty": b"", "eight zero bytes": bytes(8), "text": b"just some text " * 40}.items():
            with self.subTest(name), self.assertRaises(at.AudioUnavailable) as cm:
                at.open_index(member_for(self.dir, blob))
            self.assertEqual(cm.exception.code, "damaged")
            refusal_is_plain(self, cm.exception)

    def test_an_index_that_claims_too_many_frames(self):
        data, _ = build_mp4(AudioSpec([], stsz_const=20, deltas=[]))                  # a table-less size field: the count can be patched without a table
        spots = [m.start() for m in re.finditer(b"stsz", data)]
        patched = bytearray(data)
        patched[spots[-1] + 12:spots[-1] + 16] = struct.pack(">I", 3_000_001)           # sample_count of the sound track
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(member_for(self.dir, bytes(patched)))
        self.assertEqual(cm.exception.code, "too_large")
        patched[spots[-1] + 12:spots[-1] + 16] = struct.pack(">I", 0xFFFFFFFF)
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(member_for(self.dir, bytes(patched)))
        self.assertEqual(cm.exception.code, "too_large")

    def test_a_table_that_claims_more_entries_than_its_box_holds_is_refused_before_it_is_allocated(self):
        data, _ = build_mp4(AudioSpec(make_aus(10)))
        spots = [m.start() for m in re.finditer(b"stsz", data)]
        patched = bytearray(data)
        patched[spots[-1] + 12:spots[-1] + 16] = struct.pack(">I", 2_000_000)           # 2 million entries in a box of 10
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(member_for(self.dir, bytes(patched)))
        self.assertEqual(cm.exception.code, "damaged")

    def test_an_index_box_larger_than_the_limit_is_refused_without_reading_it(self):
        big = mock.Mock()
        size = at.mp4probe.MAX_BOX_READ + 10

        def read(off, n):
            big(off, n)
            return struct.pack(">I4s", 0, b"moov") if off == 0 else b""                  # a size of 0 means 'to the end of the file'
        with self.assertRaises(at.AudioUnavailable) as cm:
            at._load_layout(read, size)
        self.assertEqual(cm.exception.code, "damaged")
        self.assertEqual(big.call_count, 1)                                              # only the 16-byte header was asked for

    def test_a_file_that_cannot_be_read_is_unreadable_and_not_remembered(self):
        member, _ = self.open(AudioSpec(make_aus(10)))
        with mock.patch.object(zipmember, "read_range", side_effect=PermissionError(f"[Errno 13] Permission denied: {member.zip_path!r}")):
            with self.assertRaises(at.AudioUnavailable) as cm:
                at.open_index(member)
        self.assertEqual(cm.exception.code, "unreadable")
        refusal_is_plain(self, cm.exception, forbidden=(member.zip_path, str(self.dir)))
        self.assertEqual(at.open_index(member).n_au, 10)                                 # the next call tries again and succeeds
        gone = zipmember.StoredMember(str(self.dir / "not-there.zip"), "x.mp4", 0, 10)
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(gone)
        self.assertEqual(cm.exception.code, "unreadable")
        refusal_is_plain(self, cm.exception, forbidden=("not-there",))

    def test_damaged_files_never_raise_anything_but_a_plain_refusal(self):
        data, truth = build_mp4(AudioSpec(make_aus(40), chunks=(6, 4), edits=[(500, -1), (900, 1024)]))
        moov_at = data.index(b"moov") - 4
        moov_end = moov_at + struct.unpack(">I", data[moov_at:moov_at + 4])[0]
        rnd = random.Random(11)
        ok = refused = 0
        for k in range(400):
            blob = bytearray(data)
            for _ in range(1 + k % 3):
                blob[rnd.randrange(moov_at, moov_end)] = rnd.randrange(256)
            if k % 5 == 0:
                blob = blob[:rnd.randrange(moov_at, len(blob))]
            member = member_for(self.dir, bytes(blob))
            try:
                idx = at.open_index(member)
                idx.plan(0, 500)
                idx.adts(0, min(idx.n_au, 3))
                ok += 1
            except (at.AudioUnavailable, at.AudioRequestError) as e:
                refused += 1
                refusal_is_plain(self, e, forbidden=(str(self.dir),))
            d = at.describe(member)                                                # the structure report copes with the same files
            json.dumps(d, allow_nan=False)
            at.clear_cache()
            self.assertEqual(d["verdict"]["readable"], self.opens(member))
            with contextlib.redirect_stdout(io.StringIO()):
                inspect_neon_zip.audio_report(member.zip_path)
            json.dumps(at.setup_info(member), allow_nan=False)
            at.clear_cache()
            os.remove(member.zip_path)
        self.assertGreater(refused, 20)
        self.assertGreater(ok, 20)

# =====================================================================================================================
# a file that is built to cost memory (reviewers' findings): the counts in a table are checked BEFORE the table is decoded
# =====================================================================================================================
def grown(box_bytes, extra):
    """The same box with `extra` bytes added at the end of its payload and its size field made to match."""
    return struct.pack(">I", struct.unpack(">I", box_bytes[:4])[0] + len(extra)) + box_bytes[4:] + extra


class Hostile(Base):
    """Millions of table entries in a file of a few tens of MB. Each case builds a valid 40-frame file and replaces ONE table: the tracemalloc peak of the whole
    open_index() must stay near the size of the index box itself (the box is read once), whatever the verdict. The numbers measured on the code before the counts were
    checked (2,000,000 entries): stts 14 x the size of the box, stsc 10 x, the list of sample descriptions 24 x, the edit list 10 x, the sample table's children 30 x."""
    N = 2_000_000

    def attempt(self, *, spec=None, no_decode=False, **kw):
        data, _ = build_mp4(AudioSpec(make_aus(40), chunks=(6, 5), **(spec or {})), **kw)
        member = member_for(self.dir, data)
        decoded = []
        real = at._build_arrays

        def spy(*a, **k):
            decoded.append(1)
            return real(*a, **k)
        tracemalloc.start()
        try:
            with mock.patch.object(at, "_build_arrays", spy):
                try:
                    verdict = at.open_index(member).n_au
                except at.AudioUnavailable as e:
                    refusal_is_plain(self, e, forbidden=(str(self.dir),))
                    verdict = e.code
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        if no_decode:
            self.assertEqual(decoded, [], "the tables were decoded although their counts are impossible")
        self.assertLess(peak, 2.5 * len(data) + 3_000_000, f"{peak / 1e6:.0f} MB of memory for a file of {len(data) / 1e6:.0f} MB (verdict {verdict})")
        return verdict, peak, len(data)

    def test_a_time_table_with_more_entries_than_frames(self):
        entries = be32(v for i in range(self.N) for v in (1, 1000 + i % 50))                # (count 1, a delta that changes every time: nothing merges)
        verdict, _, _ = self.attempt(sound_children=lambda c: [c["stsd"], fullbox(b"stts", struct.pack(">I", self.N) + entries), c["stsc"], c["stsz"], c["stco"]], no_decode=True)
        self.assertEqual(verdict, "damaged")

    def test_a_chunk_table_with_more_entries_than_chunks(self):
        entries = be32(v for i in range(self.N) for v in (i + 1, 1, 1))
        verdict, _, _ = self.attempt(sound_children=lambda c: [c["stsd"], c["stts"], fullbox(b"stsc", struct.pack(">I", self.N) + entries), c["stsz"], c["stco"]], no_decode=True)
        self.assertEqual(verdict, "damaged")

    def test_more_chunks_than_frames(self):
        entries = be32(range(1000, 1000 + self.N))
        verdict, _, _ = self.attempt(sound_children=lambda c: [c["stsd"], c["stts"], c["stsc"], c["stsz"], fullbox(b"stco", struct.pack(">I", self.N) + entries)], no_decode=True)
        self.assertEqual(verdict, "damaged")

    def test_millions_of_sample_descriptions_after_the_first(self):
        free = struct.pack(">I4s", 8, b"free") * self.N
        verdict, _, _ = self.attempt(sound_children=lambda c: [grown(c["stsd"], free), c["stts"], c["stsc"], c["stsz"], c["stco"]])
        self.assertEqual(verdict, 40, "only the first description is used; the count field says one")

    def test_millions_of_other_boxes_in_the_sample_table(self):
        junk = be32(v for i in range(self.N) for v in (8, 0x30303030 + i))                  # 8-byte boxes with a different type each
        verdict, _, _ = self.attempt(sound_children=lambda c: [c["stsd"], c["stts"], c["stsc"], c["stsz"], c["stco"], junk])
        self.assertEqual(verdict, 40, "boxes that are never read cost nothing")

    def test_an_edit_list_of_millions_of_entries(self):
        rows = struct.pack(">IihH", 1, -1, 1, 0) * (self.N - 1) + struct.pack(">IihH", 1000, 0, 1, 0)       # empty edits and one real one
        verdict, _, _ = self.attempt(spec=dict(edits=("raw", self.N, rows)))
        self.assertEqual(verdict, "damaged")
        # 64 entries are still read (63 empty edits and a real one); 65 are not: an ordinary list has one to three
        for count, want in ((64, 40), (65, "damaged")):
            rows = struct.pack(">IihH", 1, -1, 1, 0) * (count - 1) + struct.pack(">IihH", 1000, 0, 1, 0)
            self.assertEqual(self.attempt(spec=dict(edits=("raw", count, rows)))[0], want, count)

    def test_more_tracks_than_a_recording_has(self):
        self.assertEqual(self.attempt(extra_traks=62)[0], 40)                               # 64 in all, the video and the sound among them
        self.assertEqual(self.attempt(extra_traks=63)[0], "damaged")
        self.assertEqual(self.attempt(extra_traks=200_000)[0], "damaged")


class Remembered(Base):
    def test_a_remembered_refusal_does_not_keep_the_index_box_alive(self):
        # a sound of a kind that is not read (refused 'unsupported_codec' and remembered) in a file whose index box holds 20 MB of padding. The cache keeps the verdict
        # for as long as the entry lives; what it keeps must be the sentence and the code, not an exception whose traceback reaches the 20 MB.
        pad = box(b"free", bytes(20_000_000))
        data, _ = build_mp4(AudioSpec(make_aus(10), fourcc=b"alac"), sound_children=lambda c: [c["stsd"], c["stts"], c["stsc"], c["stsz"], c["stco"], pad])
        member = member_for(self.dir, data)
        del data
        gc.collect()
        tracemalloc.start()
        try:
            for _ in range(2):
                with self.assertRaises(at.AudioUnavailable) as cm:
                    at.open_index(member)
                self.assertEqual(cm.exception.code, "unsupported_codec")
            gc.collect()
            kept = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        self.assertEqual(at.cache_size(), 1, "the refusal is remembered (this test is about what is kept)")
        self.assertLess(kept, 1_000_000, f"{kept / 1e6:.1f} MB are still held after the refusal")
        at.clear_cache()
        self.assertEqual(at.cache_size(), 0)


# =====================================================================================================================
# the cache
# =====================================================================================================================
class Cache(Base):
    def members(self, k):
        return [self.open(AudioSpec(make_aus(10 + i, seed=i)))[0] for i in range(k)]

    def test_the_same_recording_is_indexed_once(self):
        member, _ = self.open(AudioSpec(make_aus(10)))
        a = at.open_index(member)
        self.assertIs(at.open_index(member), a)
        self.assertIs(at.open_index(zipmember.StoredMember(member.zip_path, member.name, member.offset, member.size)), a)

    def test_at_most_six_are_kept_and_the_least_recently_used_goes_first(self):
        ms = self.members(8)
        first = [at.open_index(m) for m in ms[:6]]
        self.assertEqual(at.cache_size(), 6)
        self.assertIs(at.open_index(ms[0]), first[0])                         # a hit makes it the most recently used
        at.open_index(ms[6])
        self.assertEqual(at.cache_size(), 6)
        self.assertIs(at.open_index(ms[0]), first[0])                         # still there
        self.assertIsNot(at.open_index(ms[1]), first[1])                      # the least recently used was evicted and is built anew
        self.assertEqual(at.cache_size(), 6)
        at.clear_cache()
        self.assertEqual(at.cache_size(), 0)

    def test_many_threads_asking_at_once_build_one_index(self):
        member, _ = self.open(AudioSpec(make_aus(50)))
        calls = []
        real = at._build_index

        def slow(m):
            calls.append(1)
            time.sleep(0.15)
            return real(m)
        results = []
        with mock.patch.object(at, "_build_index", slow):
            threads = [threading.Thread(target=lambda: results.append(at.open_index(member))) for _ in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(results), 12)
        self.assertTrue(all(r is results[0] for r in results))

    def test_a_fact_about_the_file_is_remembered_but_every_caller_gets_a_fresh_exception(self):
        member, _ = self.open(None)
        calls = []
        real = at._build_index

        def counting(m):
            calls.append(1)
            return real(m)
        seen = []
        with mock.patch.object(at, "_build_index", counting):
            for _ in range(3):
                with self.assertRaises(at.AudioUnavailable) as cm:
                    at.open_index(member)
                seen.append(cm.exception)
        self.assertEqual(len(calls), 1)
        self.assertEqual({e.code for e in seen}, {"no_audio"})
        self.assertEqual(len({id(e) for e in seen}), 3)

    def test_threads_that_meet_a_failure_of_the_moment_all_get_the_error_and_none_hangs(self):
        member, _ = self.open(AudioSpec(make_aus(20)))
        results = []

        def always_fails(m):
            time.sleep(0.05)
            raise at.AudioUnavailable("The sound track could not be read from the recording file.", "unreadable", cacheable=False)

        def ask():
            try:
                at.open_index(member)
                results.append("index")
            except at.AudioUnavailable as e:
                results.append(e.code)
        with mock.patch.object(at, "_build_index", always_fails):
            threads = [threading.Thread(target=ask) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(results, ["unreadable"] * 6)
        self.assertEqual(at.open_index(member).n_au, 20)                       # nothing was remembered

    def test_a_rewritten_file_at_the_same_path_is_not_served_from_the_cache(self):
        data1, _ = build_mp4(AudioSpec(make_aus(10)))
        member1 = member_for(self.dir, data1)
        self.assertEqual(at.open_index(member1).n_au, 10)
        path = Path(member1.zip_path)
        data2, _ = build_mp4(AudioSpec(make_aus(25)))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("rec/info.json", b'{"made_up": true}')
            zf.writestr("rec/Scene Video.mp4", data2)
        member2 = zipmember.locate_stored(str(path), "rec/Scene Video.mp4")
        self.assertEqual(at.open_index(member2).n_au, 25)
        # the same size and the same offsets but other content (the sizes of two frames swapped): only the modification time tells
        old = at.open_index(member2)
        stat = path.stat()
        blob = bytearray(path.read_bytes())
        spots = [m.start() for m in re.finditer(b"stsz", bytes(blob))]
        two = spots[-1] + 16                                              # the first two entries of the size table of the sound track
        blob[two:two + 8] = blob[two + 4:two + 8] + blob[two:two + 4]
        path.write_bytes(bytes(blob))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        member3 = zipmember.locate_stored(str(path), "rec/Scene Video.mp4")
        self.assertEqual((member3.offset, member3.size), (member2.offset, member2.size))
        new = at.open_index(member3)
        self.assertIsNot(new, old)
        self.assertEqual(list(new.sizes[:2]), list(reversed(list(old.sizes[:2]))))

    def test_setup_info_is_a_result_not_an_error(self):
        member, _ = self.open(AudioSpec(make_aus(10)))
        d = at.setup_info(member)
        self.assertEqual(d, {"has_audio": True, "reason": None, "code": None, **at.open_index(member).info()})
        json.dumps(d, allow_nan=False)
        for audio, code in [(None, "no_audio"), (AudioSpec(make_aus(10), fourcc=b"ac-3"), "unsupported_codec")]:
            member, _ = self.open(audio)
            d = at.setup_info(member)
            self.assertEqual((d["has_audio"], d["code"], sorted(d)), (False, code, ["code", "has_audio", "reason"]))
            self.assertTrue(d["reason"].endswith("."))
            json.dumps(d, allow_nan=False)

    def test_the_index_is_immutable_enough_to_share(self):
        member, _ = self.open(AudioSpec(make_aus(10)))
        idx = at.open_index(member)
        before = (list(idx.sizes), list(idx.offsets), idx.dts)
        idx.plan(0, 100)
        idx.adts(0, 3)
        self.assertEqual((list(idx.sizes), list(idx.offsets), idx.dts), before)


# =====================================================================================================================
# the size of the index (about 2 hours of sound)
# =====================================================================================================================
@unittest.skipIf(SKIP_SLOW, "GAZEWAKE_SKIP_SLOW=1")
class Big(Base):
    def test_two_hours_of_frames_are_indexed_in_seconds_with_a_small_table(self):
        n = 340_000                                                           # 2 h at 48 kHz = 337,500 frames
        for irregular in (False, True):
            with self.subTest("irregular times" if irregular else "equal frame lengths"):
                aus = [bytes([i % 251]) * 20 for i in range(n)]
                deltas = [1024 + (1 if i % 97 == 0 else 0) for i in range(n)] if irregular else None
                member, truth = self.open(AudioSpec(aus, chunks=(47,), deltas=deltas))
                t0 = time.perf_counter()
                idx = at.open_index(member)
                built = time.perf_counter() - t0
                self.assertLess(built, 8.0, "the index of 2 hours took too long")
                t0 = time.perf_counter()
                self.assertIs(at.open_index(member), idx)
                self.assertLess(time.perf_counter() - t0, 1.0)             # a cache hit, not a second build (the line above checks that it is the same object); wide so that a busy PC does not fail it
                self.assertEqual(idx.n_au, n)
                self.assertLessEqual(idx.nbytes, 12 * n if not irregular else 20 * n)          # 12 bytes a frame (4 size + 8 offset), 8 more with a table of times
                self.assertEqual(idx.au(n - 1), (truth.offsets[-1], 20))
                self.assertEqual(idx.au(123456), (truth.offsets[123456], 20))
                t0 = time.perf_counter()
                p = idx.plan(3_600_000, 3_660_000)
                self.assertLess(time.perf_counter() - t0, 0.5)
                self.assertGreater(p.n_au, 2000)
                at.clear_cache()


# =====================================================================================================================
# the AudioSpecificConfig and the ADTS reader on their own
# =====================================================================================================================
class Config(unittest.TestCase):
    def test_values_known_from_real_files(self):
        c = at.parse_audio_specific_config(bytes([0x11, 0x88]))             # 0x1188: AAC-LC, 48 kHz, mono
        self.assertEqual((c["object_type"], c["freq_index"], c["sample_rate"], c["channel_config"], c["frame_length_flag"], c["he_aac"]), (2, 3, 48000, 1, 0, False))
        c = at.parse_audio_specific_config(bytes([0x12, 0x10]))             # 0x1210: AAC-LC, 44.1 kHz, stereo
        self.assertEqual((c["object_type"], c["sample_rate"], c["channel_config"]), (2, 44100, 2))
        c = at.parse_audio_specific_config(bytes([0x11, 0x90]))             # 0x1190: AAC-LC, 48 kHz, stereo
        self.assertEqual((c["sample_rate"], c["channel_config"]), (48000, 2))

    def test_the_two_escape_codes(self):
        c = at.parse_audio_specific_config(pack_bits((31, 5), (2, 6), (3, 4), (1, 4), (0, 3)))      # object type 32 + 2
        self.assertEqual(c["object_type"], 34)
        c = at.parse_audio_specific_config(pack_bits((2, 5), (15, 4), (44100, 24), (2, 4), (0, 3)))  # explicit sampling frequency
        self.assertEqual((c["freq_index"], c["sample_rate"], c["channel_config"]), (15, 44100, 2))

    def test_every_table_rate(self):
        for i, rate in enumerate(RATES):
            self.assertEqual(at.parse_audio_specific_config(asc_bytes(2, i, 1))["sample_rate"], rate)
            self.assertEqual(at.SAMPLE_RATES[i], rate)
        self.assertIsNone(at.parse_audio_specific_config(asc_bytes(2, 13, 1))["sample_rate"])

    def test_too_short(self):
        for blob in (b"", b"\x11"):
            with self.assertRaises(ValueError):
                at.parse_audio_specific_config(blob)

    def test_the_adts_reader_refuses_what_is_not_adts(self):
        good = adts_oracle(2, 3, 1, b"abc")
        self.assertEqual(len(at.parse_adts(good * 3)), 3)
        for bad in (good + b"\x00", good[:-1], b"\x00" * 7, good[:3], bytes([0xFF, 0xF3]) + good[2:]):          # leftover, cut, no sync, cut header, layer bits set
            with self.assertRaises(ValueError):
                at.parse_adts(bad)
        self.assertEqual(at.parse_adts(b""), [])


# =====================================================================================================================
# the real thing: an eye-tracker export zip made by tests/synthetic.py
# =====================================================================================================================
class InExport(Base):
    def test_the_video_member_of_a_session_gives_the_same_index(self):
        aus = make_aus(120, seed=8)
        data, truth = build_mp4(AudioSpec(aus, chunks=(10, 9)))
        z = self.dir / "export.zip"
        info = synthetic.build_export_zip(z, seconds=20, video_bytes=data, deflate=False)
        export = neon.NeonExport(str(z))
        idx = at.open_index(export.video)
        self.assertEqual(export.video.size, info["video_len"])
        self.assertEqual([idx.au(i) for i in range(120)], list(zip(truth.offsets, truth.sizes)))
        p = idx.plan(1000, 1500)
        self.assertEqual([x for _, x in split_adts(idx.adts(p.first_au, p.n_au))], aus[p.first_au:p.first_au + p.n_au])
        for secret in info["secrets"]:
            self.assertNotIn(secret, json.dumps(idx.info()) + json.dumps(p.as_dict()))

    def test_a_video_without_sound_is_a_plain_refusal(self):
        data, _ = build_mp4(None)
        z = self.dir / "export.zip"
        synthetic.build_export_zip(z, seconds=20, video_bytes=data, deflate=False)
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(neon.NeonExport(str(z)).video)
        self.assertEqual(cm.exception.code, "no_audio")
        refusal_is_plain(self, cm.exception, forbidden=(str(self.dir), "export.zip"))

    def test_random_bytes_as_video_are_a_plain_refusal(self):
        z = self.dir / "export.zip"
        synthetic.build_export_zip(z, seconds=20, deflate=False)
        with self.assertRaises(at.AudioUnavailable) as cm:
            at.open_index(neon.NeonExport(str(z)).video)
        self.assertEqual(cm.exception.code, "damaged")


# =====================================================================================================================
# tools/fmp4.py: the fragmented mp4 of a browser's recorder as a classic file, with the opt-in chunking and edit list
# =====================================================================================================================
class Fmp4Remux(Base):
    def remux(self, movie_ts=1000, **kw):
        import fmp4
        frag, aus, vsizes = build_fragmented(movie_ts=movie_ts)
        facts = {}
        data, pts = fmp4.remux(frag, facts=facts, **kw)
        return data, pts, aus, facts

    def test_the_default_output_is_what_it_always_was(self):
        import fmp4
        import hashlib
        frag, aus, _ = build_fragmented()
        data, pts = fmp4.remux(frag)
        self.assertEqual(hashlib.sha256(data).hexdigest(), "e7cc6bc0cf19cbf9751a80e5b97074e656895c9f9aea25d264073e6f7556f835")      # pinned when the options were added
        self.assertEqual(fmp4.remux(frag, interleave_s=None, audio_edit=None, facts={})[0], data)
        self.assertEqual(fmp4.remux(frag, audio_edit={})[0], data)
        self.assertEqual(fmp4.remux(frag, audio_edit={"empty_ms": 0, "media_time": 0})[0], data)          # an edit that changes nothing writes no edit list

    def test_the_sound_of_the_default_file_is_read_back_exactly(self):
        data, pts, aus, facts = self.remux()
        idx = at.open_index(member_for(self.dir, data))
        self.assertEqual(idx.n_au, len(aus))
        self.assertEqual([p for _, p in split_adts(idx.adts(0, idx.n_au))], aus)
        self.assertEqual((idx.sample_rate, idx.channels, idx.start_ms, idx.dts), (48000, 1, 0.0, None))
        self.assertEqual(facts, {"audio_edit_shift_ms": 0.0, "audio_timescale": 48000, "audio_minus_video_start_ms": 20.0})     # first sound stamp 960 / 48000 s, first picture 0

    def test_interleaved_chunks(self):
        data, pts, aus, _ = self.remux(interleave_s=0.25)
        member = member_for(self.dir, data)
        d = at.describe(member)
        self.assertEqual(d["tracks"][0]["chunks"], 4)                       # 45 frames of 21.33 ms: 12 + 12 + 12 + 9 in quarter seconds
        idx = at.open_index(member)
        self.assertEqual([p for _, p in split_adts(idx.adts(0, idx.n_au))], aus)
        gaps = [i for i in range(idx.n_au - 1) if idx.offsets[i + 1] != idx.offsets[i] + idx.sizes[i]]
        self.assertEqual(gaps, [11, 23, 35])                                # the picture's chunks lie between the sound's chunks
        self.assertEqual([p for _, p in split_adts(idx.adts(9, 6))], aus[9:15])                       # a range across a chunk boundary

    def test_the_edit_list_of_the_sound(self):
        # 45 frames = 46080 ticks = 960 ms of sound; what the edit shows is what is left after media_time: (46080 - 2048) / 48 = 917.3 ms, (46080 - 1024) / 48 = 938.7 ms, 960 ms
        for edit, start_ms, shift, shown in [({"empty_ms": 500, "media_time": 2048}, 457.3333333333333, 457.3333333333333, 0.917), ({"media_time": 1024}, -1024 / 48, -1024 / 48, 0.939),
                                             ({"empty_ms": 250}, 250.0, 250.0, 0.96)]:
            with self.subTest(edit):
                data, pts, aus, facts = self.remux(audio_edit=edit)
                idx = at.open_index(member_for(self.dir, data))
                self.assertAlmostEqual(idx.start_ms, start_ms, places=9)
                self.assertAlmostEqual(facts["audio_edit_shift_ms"], shift, places=9)
                d = at.describe(member_for(self.dir, data))
                rows = d["tracks"][0]["edits"]
                self.assertEqual(len(rows), 2 if "empty_ms" in edit else 1)           # an empty edit, then the content
                self.assertEqual(rows[-1]["segment_s"], shown)
                self.assertEqual(rows[-1]["media_time"], edit.get("media_time", 0))
                if "empty_ms" in edit:
                    self.assertEqual((rows[0]["empty"], rows[0]["segment_s"]), (True, edit["empty_ms"] / 1000))
                self.assertEqual([p for _, p in split_adts(idx.adts(0, idx.n_au))], aus)
                from gazewake import mp4probe
                raw = Path(idx.member.zip_path).read_bytes()[idx.member.offset:idx.member.offset + idx.member.size]
                probed = mp4probe.probe(lambda off, n: raw[off:off + n], len(raw))
                self.assertTrue(next(t for t in probed["tracks"] if t["handler"] == "soun")["edit_list"])
                self.assertFalse(next(t for t in probed["tracks"] if t["handler"] == "vide")["edit_list"])

    def test_the_delay_is_written_in_the_time_scale_of_the_movie(self):
        data, pts, aus, facts = self.remux(movie_ts=600, audio_edit={"empty_ms": 500, "media_time": 2048})
        member = member_for(self.dir, data)
        self.assertAlmostEqual(at.open_index(member).start_ms, 457.3333333333333, places=9)
        rows = at.describe(member)["tracks"][0]["edits"]
        self.assertEqual((rows[0]["segment_s"], rows[1]["segment_s"]), (300 / 600, 550 / 600))          # 500 ms = 300 units of 1/600 s; (46080 - 2048) ticks = 550.4 units
        self.assertEqual(at.describe(member)["movie_timescale"], 600)

    def test_edit_and_interleave_together(self):
        data, pts, aus, facts = self.remux(interleave_s=0.5, audio_edit={"empty_ms": 500, "media_time": 2048})
        idx = at.open_index(member_for(self.dir, data))
        self.assertAlmostEqual(idx.start_ms, 457.3333333333333, places=9)
        self.assertEqual([p for _, p in split_adts(idx.adts(0, idx.n_au))], aus)


# =====================================================================================================================
# the structure report (tools/inspect_neon_zip.py --audio)
# =====================================================================================================================
class Describe(Base):
    def test_a_readable_track(self):
        member, truth = self.open(AudioSpec(make_aus(60, seed=1), chunks=(5, 4), edits=[(500, -1), (900, 2048)]))
        d = at.describe(member)
        self.assertEqual(d["verdict"], {"readable": True, "code": None, "message": None})
        t = d["tracks"][0]
        self.assertEqual((t["codec"], t["object_type"], t["object_type_name"], t["sample_rate"], t["channels"], t["sample_count"], t["first_dts"], t["media_timescale"]),
                         ("mp4a", 2, "AAC-LC", 48000, 1, 60, 0, 48000))
        self.assertEqual((t["regular_timing"], t["delta_min"], t["delta_max"], t["chunks"], t["co64"], t["he_aac"], t["problems"]), (True, 1024, 1024, len(truth.chunk_counts), False, False, []))
        self.assertEqual(t["edits"], [{"empty": True, "segment_s": 0.5, "media_time": -1, "media_time_s": None, "rate": 1.0},
                                      {"empty": False, "segment_s": 0.9, "media_time": 2048, "media_time_s": 2048 / 48000, "rate": 1.0}])
        self.assertAlmostEqual(d["first_frame_ms"], 457.3333333333333, places=9)
        self.assertAlmostEqual(d["end_ms"], 457.3333333333333 + 60 * 1024 / 48, places=6)
        self.assertEqual((d["fragmented"], d["movie_timescale"], d["audio_track_count"], d["video"]["track_count"], d["video"]["edits"], d["video"]["lead_in_s"]), (False, 1000, 1, 1, [], 0.0))
        sizes = sorted(len(a) for a in make_aus(60, seed=1))
        self.assertEqual(t["au_bytes"], {"min": sizes[0], "median": sizes[30], "max": sizes[-1]})
        self.assertAlmostEqual(t["mean_kbps"], sum(sizes) * 8 / (60 * 1024 / 48000) / 1000, places=6)
        json.dumps(d, allow_nan=False)

    def test_no_frame_sizes_beyond_three_numbers_and_no_payload_bytes(self):
        member, _ = self.open(AudioSpec(make_aus(60, seed=1)))
        text = json.dumps(at.describe(member))
        self.assertLess(len(text), 2500)
        self.assertEqual(sorted(at.describe(member)["tracks"][0]["au_bytes"]), ["max", "median", "min"])

    def test_the_numbers_are_shown_even_when_the_file_is_refused(self):
        he = pack_bits((5, 5), (6, 4), (1, 4), (3, 4), (2, 5), (0, 3))
        member, _ = self.open(AudioSpec(make_aus(30), ts=24000, sfi=6, asc=he, edits=[(300, 0), (300, 4096)], deltas=[1024] * 30),
                              video_edits=[(250, -1), (5000, 0)])
        d = at.describe(member)
        self.assertEqual(d["verdict"]["code"], "he_aac")
        t = d["tracks"][0]
        self.assertEqual((t["object_type"], t["object_type_name"], t["he_aac"], t["sample_rate"], t["sample_count"]), (5, "HE-AAC (SBR)", True, 24000, 30))
        self.assertEqual(sorted(t["problems"]), ["he_aac", "several_edits"])
        self.assertEqual(len(t["edits"]), 2)
        self.assertEqual(d["video"]["lead_in_s"], 0.25)
        self.assertIsNone(t["au_bytes"])

    def test_other_files(self):
        member, _ = self.open(None)
        d = at.describe(member)
        self.assertEqual((d["audio_track_count"], d["tracks"], d["verdict"]["code"]), (0, [], "no_audio"))
        member, _ = self.open(AudioSpec(make_aus(10)), mvex=True)
        d = at.describe(member)
        self.assertEqual((d["fragmented"], d["verdict"]["code"]), (True, "fragmented"))
        d = at.describe(member_for(self.dir, b"not an mp4 at all" * 20))
        self.assertEqual(d["verdict"]["code"], "damaged")
        self.assertEqual(d["tracks"], [])
        member, _ = self.open(AudioSpec(make_aus(10)), second_audio=AudioSpec(make_aus(10, seed=2)))
        d = at.describe(member)
        self.assertEqual((d["audio_track_count"], len(d["tracks"]), d["verdict"]["code"]), (2, 2, "several_audio"))


# =====================================================================================================================
# tools/inspect_neon_zip.py --audio
# =====================================================================================================================
INSPECT = ROOT / "tools" / "inspect_neon_zip.py"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]


class InspectAudio(Base):
    def run_tool(self, *args):
        return subprocess.run([*PY, str(INSPECT), *args], capture_output=True, text=True, encoding="utf-8", timeout=120)

    def export(self, data, **kw):
        name = f"Timeseries Data + Scene Video-{uuid.uuid4()}.zip"
        z = self.dir / name
        return name, z, synthetic.build_export_zip(z, seconds=20, video_bytes=data, deflate=False, **kw)

    def test_the_structure_of_a_readable_sound_track_and_nothing_that_identifies_the_recording(self):
        aus = make_aus(100, seed=21)
        data, _ = build_mp4(AudioSpec(aus, chunks=(8, 7), edits=[(500, -1), (2000, 2048)]))
        name, z, info = self.export(data)
        r = self.run_tool("--audio", str(z))
        out = r.stdout
        self.assertEqual(r.returncode, 0, r.stderr)
        for expected in ("AAC object type 2 (AAC-LC)", "48000 Hz", "channel configuration 1", "frames: 100", "time stamps: regular (1024 ticks each)", "first decode time 0",
                         "[empty edit of 0.500 s: a delay]", "[shows 2.000 s from media time 2048 ticks (0.043 s), speed 1]", "the first sound frame starts at 457.333 ms",
                         "GazeWake can read this sound track", "not measured", "picture track edit list: none", "stored in fragments: no", "chunks: 14 (32-bit offsets)"):
            self.assertIn(expected, out)
        # the sound ends at 457.333 + 100 * 1024 / 48 = 2590.667 ms; the stand-in picture track of the builder has 14 samples of 1001 / 30000 s = 0.467 s: 2123.5 ms later
        self.assertIn("the sound ends at 2.591 s, the picture at 0.467 s on that clock: the sound ends 2123.5 ms after the picture", out)
        sizes = sorted(len(a) for a in aus)
        self.assertIn(f"smallest {sizes[0]}, median {sizes[50]}, largest {sizes[-1]} bytes", out)
        self.assertLess(len(out.splitlines()), 25)                                          # a summary: never a line per frame
        for secret in [*info["secrets"], name, name[:-4], str(self.dir)]:
            self.assertNotIn(secret, out + r.stderr)
        folder = info["folder"].strip("/")
        for piece in (folder, folder[-8:], folder[:19], info["video_name"][:8]):
            self.assertNotIn(piece, out)
        self.assertIsNone(re.search(r"\d{17,}", out))
        self.assertIsNone(re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-", out))
        self.assertIsNone(re.search(r"\b\d{4}-\d{2}-\d{2}\b", out))
        self.assertNotIn("Traceback", out + r.stderr)

    def test_a_file_that_is_refused_still_shows_its_numbers(self):
        he = pack_bits((5, 5), (6, 4), (1, 4), (3, 4), (2, 5), (0, 3))
        data, _ = build_mp4(AudioSpec(make_aus(40), ts=24000, sfi=6, asc=he, edits=[(300, 0), (300, 4096)]), video_edits=[(250, -1), (5000, 0)])
        r = self.run_tool("--audio", str(self.export(data)[1]))
        self.assertEqual(r.returncode, 0, r.stderr)
        for expected in ("AAC object type 5 (HE-AAC (SBR))", "24000 Hz", "HE-AAC signalled: yes", "frames: 40", "not readable because: he_aac, several_edits", "cannot read this sound track (he_aac)",
                         "picture track edit list: [empty edit of 0.250 s: a delay]", "after movie time 0"):
            self.assertIn(expected, r.stdout)
        self.assertNotIn("the first sound frame starts", r.stdout)

    def test_no_sound_a_compressed_video_and_not_an_mp4(self):
        data, _ = build_mp4(None)
        r = self.run_tool("--audio", str(self.export(data)[1]))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sound tracks: 0", r.stdout)
        self.assertIn("cannot read this sound track (no_audio)", r.stdout)
        r = self.run_tool("--audio", str(self.export(None, faults=("compressed_video",))[1]))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("cannot be read straight from the zip", r.stdout)
        r = self.run_tool("--audio", str(self.export(None)[1]))                          # random bytes as a video
        self.assertIn("cannot read this sound track (damaged)", r.stdout)
        bad = self.dir / f"{uuid.uuid4()}.zip"
        bad.write_bytes(b"not a zip")
        r = self.run_tool("--audio", str(bad))
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn(bad.name, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_the_old_report_is_unchanged_and_the_usage_is_checked(self):
        data, _ = build_mp4(AudioSpec(make_aus(30)))
        z = self.export(data)[1]
        plain = self.run_tool(str(z))
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertIn("members:", plain.stdout)
        self.assertNotIn("sound track of the scene video", plain.stdout)
        for args in ([], ["--audio"], ["--audio", "--audio", str(z)], [str(z), str(z)]):
            r = self.run_tool(*args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertNotIn("Traceback", r.stderr)
        sys.path.insert(0, str(ROOT / "tools"))
        import inspect_neon_zip
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            inspect_neon_zip.main(str(z))                                                # the old one-argument call
            inspect_neon_zip.main(str(z), audio=True)
        self.assertIn("members:", shown.getvalue())
        self.assertIn("sound track of the scene video", shown.getvalue())


# =====================================================================================================================
# tools/make_synthetic_video.py: the options for the sound (the browser part is run by hand / by the browser tests)
# =====================================================================================================================
class SyntheticVideoTool(unittest.TestCase):
    def setUp(self):
        import make_synthetic_video
        self.m = make_synthetic_video

    def test_the_seeded_noise_is_the_pages_mulberry32(self):
        # the numbers that the page's JavaScript function gives (run with node by the author of the test), seeds 1 and 12345
        self.assertEqual(self.m.seeded_noise(1, 3), [0.6270739405881613, 0.002735721180215478, 0.5274470399599522])
        self.assertEqual(self.m.seeded_noise(12345, 3), [0.9797282677609473, 0.3067522644996643, 0.484205421525985])
        self.assertEqual(self.m.seeded_noise(4294967295, 2), [0.8964226141106337, 0.189478256739676])
        self.assertEqual(self.m.seeded_noise(1, 50)[:3], self.m.seeded_noise(1, 3))
        self.assertTrue(all(0 <= x < 1 for x in self.m.seeded_noise(7, 1000)))

    def test_bursts(self):
        self.assertEqual(self.m.parse_bursts(None, 12), [])
        self.assertEqual(self.m.parse_bursts("2.0,3.7", 8), [2.0, 3.7])
        self.assertEqual(self.m.parse_bursts("0.5", 8), [0.5])
        self.assertEqual(self.m.parse_bursts("7.5", 8), [7.5])
        for text in ("x", "2,,3", "0.4", "7.6", "-1", "nan", "inf", "3,2", "2,2.3", "5,5"):
            with self.subTest(text), self.assertRaises(ValueError):
                self.m.parse_bursts(text, 8)

    def test_the_edit(self):
        self.assertIsNone(self.m.parse_edit(None))
        self.assertEqual(self.m.parse_edit("empty_ms=500,media_time=2048"), {"empty_ms": 500.0, "media_time": 2048})
        self.assertEqual(self.m.parse_edit("media_time=1024"), {"media_time": 1024})
        for text in ("empty=5", "empty_ms=", "media_time=1.5", "empty_ms=-3", "media_time=x", "500"):
            with self.subTest(text), self.assertRaises(ValueError):
                self.m.parse_edit(text)

    def test_the_sidecar_is_what_it_was_unless_a_sound_option_is_used(self):
        pts = [0.0, 33.3, 66.7]
        plain = dict(bursts=[], seed=1, decay_ms=30.0, audio_rate=48000, edit=None, interleave_s=None, facts={"audio_timescale": 48000})
        self.assertEqual(json.dumps(self.m.sidecar_dict(30, pts, **plain)), json.dumps({"fps": 30, "pts_ms": pts}))
        side = self.m.sidecar_dict(30, pts, **{**plain, "bursts": [2.0, 3.7], "seed": 7, "edit": {"empty_ms": 500.0, "media_time": 2048}, "interleave_s": 1.0,
                                               "facts": {"audio_timescale": 48000, "audio_minus_video_start_ms": 0.0, "audio_edit_shift_ms": 457.3333333333333}})
        self.assertEqual(side["clap"]["nominal_times_ms"], [2000.0, 3700.0])
        self.assertNotIn("times_ms", side["clap"], "the sidecar holds NOMINAL times (the page's audio clock); a bare 'times_ms' reads as the truth, which it is not")
        self.assertIn("nominal", side["clap"]["basis"])
        self.assertEqual((side["clap"]["seed"], side["clap"]["decay_ms"], side["clap"]["length_ms"], side["clap"]["audio_rate"]), (7, 30.0, 150, 48000))
        self.assertEqual(side["audio"], {"timescale": 48000, "minus_video_start_ms": 0.0, "edit": {"empty_ms": 500.0, "media_time": 2048}, "edit_shift_ms": 457.3333333333333,
                                         "interleave_s": 1.0})
        self.assertEqual(side["pts_ms"], pts)
        only_edit = self.m.sidecar_dict(30, pts, **{**plain, "edit": {"media_time": 1024}, "facts": {"audio_timescale": 48000, "audio_edit_shift_ms": -21.0}})
        self.assertNotIn("clap", only_edit)
        self.assertEqual(only_edit["audio"]["edit_shift_ms"], -21.0)
        json.dumps(side, allow_nan=False)

    def test_the_page_only_changes_when_bursts_are_asked_for(self):
        base = {"w": 640, "h": 480, "fps": 30, "seconds": 8, "tone": 1, "bursts": "[]", "seed": 1, "decay": "30.0"}
        legacy = self.m.PAGE % base
        seeded = self.m.PAGE % {**base, "bursts": "[2.0, 3.7]", "seed": 7, "decay": "45.0"}
        self.assertIn("BURSTS=[]", legacy)
        self.assertIn("BURSTS=[2.0, 3.7], SEED=7, DECAY_MS=45.0", seeded)
        self.assertIn("(Math.random()*2-1)*Math.exp(-i/(ac.sampleRate*0.03))", legacy)             # the default burst is still the unseeded one ...
        self.assertIn("if(!BURSTS.length) clap.start(ac.currentTime+2);", legacy)                   # ... 2 s after the graph was built, and only when no seeded burst is asked for
        self.assertEqual(legacy.replace("BURSTS=[]", "BURSTS=[2.0, 3.7]").replace("SEED=1", "SEED=7").replace("DECAY_MS=30.0", "DECAY_MS=45.0"), seeded)
        self.assertIn("rec.start(1000);\n  if(ac&&prepared.length){ const t0=ac.currentTime;", legacy)       # seeded bursts are started from the audio clock read right after start()

    @unittest.skipUnless(__import__("shutil").which("node"), "node is not installed")
    def test_the_page_script_is_valid_javascript(self):
        import shutil
        page = self.m.PAGE % {"w": 640, "h": 480, "fps": 30, "seconds": 8, "tone": 1, "bursts": "[2.0]", "seed": 3, "decay": "30.0"}
        script = page.split("<script>", 1)[1].rsplit("</script>", 1)[0]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "page.js"
            f.write_text(script, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), "--check", str(f)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_wrong_options_are_refused_before_anything_starts(self):
        script = str(ROOT / "tools" / "make_synthetic_video.py")
        for args, word in [(["--burst-at", "99", "--seconds", "6"], "does not fit"), (["--burst-at", "1,x"], "commas"), (["--audio-edit", "empty_ms=5"], "needs a sound track"),
                           (["--tone", "--audio-edit", "bogus"], "--audio-edit"), (["--tone", "--burst-decay-ms", "0"], "between 1 and 500"), (["--interleave-s", "0"], "positive")]:
            with self.subTest(args), tempfile.TemporaryDirectory() as d:
                r = subprocess.run([*PY, script, "--out", str(Path(d) / "c.mp4"), "--edge", "nonexistent.exe", *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(word, r.stderr)
                self.assertEqual(list(Path(d).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
