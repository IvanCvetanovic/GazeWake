"""Tests of gazewake_qt/mp4_info.py: the standard-library reader of an MP4 video's index (codec, size, picture count, key frames, B-frames, colour range).

Three kinds of test, so the file is useful on every PC:
  * hand-built boxes and sequence parameter sets (no video, no libraries): run everywhere, with the default Python;
  * clips that PyAV encodes (baseline without B-frames, main with B-frames, full range, the recipes of gazewake_qt/qt_clips.py: neon_like, cloud_like, open_gop_like,
    and hevc_like when libx265 is there): skipped without PyAV;
  * the public sample recordings (read only, never copied into the repository, only into a temporary folder that is removed): skipped unless the environment
    variable GAZEWAKE_SAMPLE_ZIP_DIR names the folder that holds them (see gazewake_qt/qt_clips.py).
Open-GOP leading pictures are tested on hand-assembled indexes and on a clip that x264 writes (the recipe `open_gop_like` of gazewake_qt/qt_clips.py).
Where the pictures lie in the file (`sample_offsets`, `sample_sizes`) and which pictures a file that is cut short loses (`lost_pictures`) are tested on hand-built indexes with a
layout that can be arranged freely, against the packets of PyAV on whole and cut clips (a second implementation of the rule, from PyAV's own positions) and, when the
public samples are there, on those.
Run:   python -I -B -X utf8 tests/test_mp4_info.py
"""
import io
import os
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from gazewake_qt import mp4_info  # noqa: E402  (standard library only)
from gazewake_qt import qt_clips  # noqa: E402  (PyAV is imported lazily inside it)

try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False

STATE: dict = {}


# --------------------------------------------------------------------------------------------------------- builders
class BitWriter:
    def __init__(self):
        self.bits: list[int] = []

    def u(self, n: int, v: int) -> "BitWriter":
        self.bits += [(v >> (n - 1 - i)) & 1 for i in range(n)]
        return self

    def ue(self, v: int) -> "BitWriter":
        code = v + 1
        n = code.bit_length()
        self.bits += [0] * (n - 1)
        return self.u(n, code)

    def se(self, v: int) -> "BitWriter":
        return self.ue(2 * v - 1 if v > 0 else -2 * v)

    def data(self, trailing: bool = True) -> bytes:
        bits = self.bits + ([1] if trailing else [])
        bits += [0] * (-len(bits) % 8)
        return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def escape(rbsp: bytes) -> bytes:
    """Insert the emulation prevention bytes (00 00 0x with x <= 3 becomes 00 00 03 0x)."""
    out, zeros = bytearray(), 0
    for b in rbsp:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def make_sps(profile=66, constraint=0xC0, level=31, mbs_w=100, mbs_h=75, crop=None, vui=None, chroma=1, depth=8, scaling=None, frame_mbs_only=1, poc_type=0,
             truncate_bits: int | None = None, trailing: bool = True) -> bytes:
    """A sequence parameter set NAL unit (with its header byte). `vui`: None (no VUI) or a dict: aspect (idc or None), overscan (bool or None),
    signal (None or (video_format, full_range, (primaries, transfer, matrix) or None)), chroma_loc, timing, hrd, reorder (None or int)."""
    w = BitWriter()
    w.u(8, profile).u(8, constraint).u(8, level).ue(0)
    if profile in mp4_info.HIGH_PROFILES:
        w.ue(chroma)
        if chroma == 3:
            w.u(1, 0)
        w.ue(depth - 8).ue(depth - 8).u(1, 0)
        if scaling is None:
            w.u(1, 0)
        else:
            w.u(1, 1)
            for i in range(8 if chroma != 3 else 12):
                deltas = scaling.get(i)
                if deltas is None:
                    w.u(1, 0)
                else:
                    w.u(1, 1)
                    for d in deltas:
                        w.se(d)
    w.ue(0)                                        # log2_max_frame_num_minus4
    w.ue(poc_type)
    if poc_type == 0:
        w.ue(0)
    elif poc_type == 1:
        w.u(1, 0).se(-1).se(2).ue(2).se(3).se(-4)
    w.ue(1).u(1, 0).ue(mbs_w - 1).ue(mbs_h - 1).u(1, frame_mbs_only)
    if not frame_mbs_only:
        w.u(1, 0)
    w.u(1, 1)
    if crop:
        w.u(1, 1)
        for c in crop:
            w.ue(c)
    else:
        w.u(1, 0)
    make_sps.vui_start = len(w.bits)                # (where the vui_parameters_present_flag sits, for tests that cut the set inside the VUI)
    if vui is None:
        w.u(1, 0)
    else:
        w.u(1, 1)
        aspect = vui.get("aspect")
        if aspect is None:
            w.u(1, 0)
        else:
            w.u(1, 1).u(8, aspect)
            if aspect == 255:
                w.u(16, 4).u(16, 3)
        overscan = vui.get("overscan")
        if overscan is None:
            w.u(1, 0)
        else:
            w.u(1, 1).u(1, int(overscan))
        signal = vui.get("signal")
        if signal is None:
            w.u(1, 0)
        else:
            fmt, full, colour = signal
            w.u(1, 1).u(3, fmt).u(1, int(full))
            if colour is None:
                w.u(1, 0)
            else:
                w.u(1, 1).u(8, colour[0]).u(8, colour[1]).u(8, colour[2])
        if vui.get("chroma_loc"):
            w.u(1, 1).ue(1).ue(2)
        else:
            w.u(1, 0)
        if vui.get("timing"):
            w.u(1, 1).u(32, 1001).u(32, 60000).u(1, 1)
        else:
            w.u(1, 0)
        if vui.get("hrd"):
            w.u(1, 1)
            w.ue(1).u(4, 3).u(4, 4)                   # two cpb entries
            for _ in range(2):
                w.ue(1234).ue(5678).u(1, 1)
            w.u(5, 23).u(5, 23).u(5, 23).u(5, 24)
            w.u(1, 0)                                 # no vcl hrd
            w.u(1, 0)                                 # low_delay_hrd_flag
        else:
            w.u(1, 0).u(1, 0)
        w.u(1, 0)                                     # pic_struct_present_flag
        reorder = vui.get("reorder")
        if reorder is None:
            w.u(1, 0)
        else:
            w.u(1, 1).u(1, 1).ue(2).ue(1).ue(16).ue(16).ue(reorder).ue(reorder + 1)
    rbsp = w.data(trailing)
    if truncate_bits is not None:
        rbsp = rbsp[:(truncate_bits + 7) // 8]
    return bytes([0x67]) + escape(rbsp)


def box(typ: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def full_box(typ: bytes, version: int, payload: bytes) -> bytes:
    return box(typ, struct.pack(">I", version << 24) + payload)


def avcc(sps_nal: bytes, profile=100, level=13) -> bytes:
    return box(b"avcC", bytes([1, profile, 0, level, 0xFF, 0xE1]) + struct.pack(">H", len(sps_nal)) + sps_nal + bytes([1]) + struct.pack(">H", 4) + b"\x68\xce\x3c\x80")


def sample_entry(fourcc: bytes, w: int, h: int, children: bytes) -> bytes:
    body = b"\0" * 6 + struct.pack(">H", 1) + b"\0" * 16 + struct.pack(">HH", w, h) + struct.pack(">II", 0x480000, 0x480000) + b"\0" * 4 + struct.pack(">H", 1) + b"\0" * 32 \
        + struct.pack(">H", 24) + struct.pack(">h", -1)
    return box(fourcc, body + children)


def layout_boxes(per_chunk, offsets, wide=False) -> bytes:
    """The sample-to-chunk box (`per_chunk`: [(first chunk, samples per chunk), ...], 1-based) and the chunk offset box (stco, or co64 when `wide`) of a track."""
    stsc = full_box(b"stsc", 0, struct.pack(">I", len(per_chunk)) + b"".join(struct.pack(">III", first, per, 1) for first, per in per_chunk))
    stco = full_box(b"co64" if wide else b"stco", 0, struct.pack(">I", len(offsets)) + b"".join(struct.pack(">Q" if wide else ">I", o) for o in offsets))
    return stsc + stco


def video_trak(*, w=1600, h=1200, durations=((10, 3000),), ctts=None, ctts_version=0, key=None, sizes=None, timescale=90000, entry=None, no_stsz_count=None,
               handler=b"vide", tkhd_version=0, extra_stbl=b"", constant_size=None, stz2_bits=None) -> bytes:
    """`constant_size`: every sample has this size (stsz without a table); `stz2_bits`: the sizes in a compact size box with 4, 8 or 16 bits for each."""
    n = sum(c for c, _ in durations)
    stts = full_box(b"stts", 0, struct.pack(">I", len(durations)) + b"".join(struct.pack(">II", c, d) for c, d in durations))
    ctts_box = b"" if ctts is None else full_box(b"ctts", ctts_version, struct.pack(">I", len(ctts)) + b"".join(struct.pack(">Ii", c, o) for c, o in ctts))
    sizes = sizes if sizes is not None else [1000] * n
    if constant_size is not None:
        stsz = full_box(b"stsz", 0, struct.pack(">II", constant_size, n))
    elif stz2_bits is not None:
        packed = (b"".join(struct.pack(">H", v) for v in sizes) if stz2_bits == 16 else bytes(sizes) if stz2_bits == 8
                  else bytes((sizes[i] << 4) | (sizes[i + 1] if i + 1 < len(sizes) else 0) for i in range(0, len(sizes), 2)))
        stsz = full_box(b"stz2", 0, bytes([0, 0, 0, stz2_bits]) + struct.pack(">I", len(sizes)) + packed)
    else:
        stsz = full_box(b"stsz", 0, struct.pack(">II", 0, len(sizes) if no_stsz_count is None else no_stsz_count) + b"".join(struct.pack(">I", s) for s in sizes))
    stss = b"" if key is None else full_box(b"stss", 0, struct.pack(">I", len(key)) + b"".join(struct.pack(">I", k) for k in key))
    entry = entry if entry is not None else sample_entry(b"avc1", w, h, avcc(make_sps(mbs_w=w // 16, mbs_h=h // 16)))
    stsd = full_box(b"stsd", 0, struct.pack(">I", 1) + entry)
    stbl = box(b"stbl", stsd + stts + ctts_box + stsz + stss + extra_stbl)
    mdhd = full_box(b"mdhd", 0, struct.pack(">IIII", 0, 0, timescale, sum(c * d for c, d in durations)) + struct.pack(">HH", 0x55C4, 0))
    hdlr = full_box(b"hdlr", 0, struct.pack(">I", 0) + handler + b"\0" * 12 + b"name\0")
    minf = box(b"minf", stbl)
    mdia = box(b"mdia", mdhd + hdlr + minf)
    if tkhd_version == 0:
        tkhd = full_box(b"tkhd", 0, struct.pack(">IIIII", 0, 0, 1, 0, 0) + b"\0" * 8 + struct.pack(">hhhh", 0, 0, 0, 0) + b"\0" * 36 + struct.pack(">II", w << 16, h << 16))
    else:
        tkhd = full_box(b"tkhd", 1, struct.pack(">QQIIQ", 0, 0, 1, 0, 0) + b"\0" * 8 + struct.pack(">hhhh", 0, 0, 0, 0) + b"\0" * 36 + struct.pack(">II", w << 16, h << 16))
    return box(b"trak", tkhd + mdia)


def mp4(*traks: bytes, moov_first=True, mdat_size_field="normal", extra_moov=b"", junk_before=b"") -> bytes:
    ftyp = box(b"ftyp", b"isom" + struct.pack(">I", 512) + b"isomiso2avc1mp41")
    moov = box(b"moov", b"".join(traks) + extra_moov)
    payload = b"\x11" * 300
    if mdat_size_field == "large":
        mdat = struct.pack(">I4sQ", 1, b"mdat", 16 + len(payload)) + payload
    elif mdat_size_field == "to_end":
        mdat = struct.pack(">I4s", 0, b"mdat") + payload
    else:
        mdat = box(b"mdat", payload)
    return ftyp + junk_before + (moov + mdat if moov_first else mdat + moov)


def read(data: bytes) -> "mp4_info.Mp4Info":
    return mp4_info.read_info(io.BytesIO(data))


# --------------------------------------------------------------------------------------------------------- the bit reader and the SPS
class BitsAndExpGolomb(unittest.TestCase):
    def test_exp_golomb_codes(self):
        r = mp4_info.BitReader(bytes([0b10100110, 0b01000010, 0b10000000]))
        self.assertEqual([r.ue() for _ in range(3)], [0, 1, 2])          # 1, 010, 011
        self.assertEqual(r.ue(), 3)                                       # 00100
        self.assertEqual(r.ue(), 4)                                       # 00101 (the next bits are 0 0 1 0 1 ...)

    def test_signed_codes(self):
        w = BitWriter()
        for v in (0, 1, -1, 2, -2, 17, -17):
            w.se(v)
        r = mp4_info.BitReader(w.data())
        self.assertEqual([r.se() for _ in range(7)], [0, 1, -1, 2, -2, 17, -17])

    def test_a_long_code_and_reading_past_the_end(self):
        w = BitWriter().ue(100000).u(3, 5)
        r = mp4_info.BitReader(w.data(trailing=False))
        self.assertEqual(r.ue(), 100000)
        self.assertEqual(r.u(3), 5)
        r2 = mp4_info.BitReader(b"\x00\x00")
        with self.assertRaises(mp4_info._Truncated):
            r2.ue()
        with self.assertRaises(mp4_info._Truncated):
            mp4_info.BitReader(b"\xff").u(9)

    def test_emulation_prevention_bytes_are_removed(self):
        self.assertEqual(mp4_info.unescape(b"\x00\x00\x03\x01\x00\x00\x03\x00\x00\x03"), b"\x00\x00\x01\x00\x00\x00\x00")
        self.assertEqual(mp4_info.unescape(escape(b"\x00\x00\x00\x00\x01\x00\x00\x02\x00\x00\x04")), b"\x00\x00\x00\x00\x01\x00\x00\x02\x00\x00\x04")


class SequenceParameterSet(unittest.TestCase):
    def test_no_vui_means_the_range_is_unspecified(self):
        sps = mp4_info.parse_sps(make_sps(profile=66, level=31, mbs_w=100, mbs_h=75))
        self.assertEqual((sps.profile_idc, sps.level_idc, sps.width, sps.height), (66, 31, 1600, 1200))
        self.assertFalse(sps.vui_present)
        self.assertIsNone(sps.video_full_range_flag)
        self.assertTrue(sps.complete)

    def test_full_and_limited_range_flags(self):
        full = mp4_info.parse_sps(make_sps(vui=dict(signal=(5, True, None))))
        limited = mp4_info.parse_sps(make_sps(vui=dict(signal=(5, False, (1, 1, 1)))))
        self.assertTrue(full.video_full_range_flag)
        self.assertIs(limited.video_full_range_flag, False)
        self.assertEqual((limited.colour_primaries, limited.transfer_characteristics, limited.matrix_coefficients), (1, 1, 1))

    def test_a_vui_without_a_video_signal_type_leaves_the_range_unstated(self):
        sps = mp4_info.parse_sps(make_sps(vui=dict(timing=True, reorder=0)))
        self.assertTrue(sps.vui_present)
        self.assertFalse(sps.video_signal_type_present)
        self.assertIsNone(sps.video_full_range_flag)
        self.assertEqual(sps.max_num_reorder_frames, 0)

    def test_everything_in_front_of_the_signal_type_is_skipped_correctly(self):
        vui = dict(aspect=255, overscan=True, signal=(5, True, (1, 1, 1)), chroma_loc=True, timing=True, hrd=True, reorder=3)
        sps = mp4_info.parse_sps(make_sps(vui=vui))
        self.assertIs(sps.video_full_range_flag, True)
        self.assertEqual(sps.max_num_reorder_frames, 3, "the fields after the HRD parameters were read from the right place")
        self.assertTrue(sps.complete)
        self.assertEqual(mp4_info.parse_sps(make_sps(vui=dict(aspect=1, signal=(5, False, None)))).video_full_range_flag, False)

    def test_cropping_gives_the_shown_size(self):
        sps = mp4_info.parse_sps(make_sps(profile=100, constraint=0, level=40, mbs_w=120, mbs_h=68, crop=(0, 0, 0, 4)))
        self.assertEqual((sps.width, sps.height), (1920, 1080))
        sps = mp4_info.parse_sps(make_sps(mbs_w=40, mbs_h=30, crop=(1, 2, 3, 4)))
        self.assertEqual((sps.width, sps.height), (640 - 2 * 3, 480 - 2 * 7))
        sps = mp4_info.parse_sps(make_sps(profile=100, chroma=3, mbs_w=40, mbs_h=30, crop=(1, 2, 3, 4)))
        self.assertEqual((sps.width, sps.height), (640 - 3, 480 - 7), "4:4:4 crops in single pixels")

    def test_interlaced_height(self):
        sps = mp4_info.parse_sps(make_sps(mbs_w=45, mbs_h=18, frame_mbs_only=0))
        self.assertEqual((sps.width, sps.height, sps.frame_mbs_only), (720, 576, False))

    def test_high_profiles_state_chroma_and_bit_depth(self):
        sps = mp4_info.parse_sps(make_sps(profile=122, constraint=0, chroma=2, depth=10, vui=dict(signal=(5, True, None))))
        self.assertEqual((sps.chroma_format_idc, sps.bit_depth_luma, sps.bit_depth_chroma), (2, 10, 10))
        self.assertIs(sps.video_full_range_flag, True)
        sps = mp4_info.parse_sps(make_sps(profile=100, constraint=0, chroma=0, depth=8))
        self.assertEqual(sps.chroma_format_idc, 0)
        self.assertEqual(mp4_info.parse_sps(make_sps(profile=77, constraint=0x40)).chroma_format_idc, 1, "profiles without the field are 4:2:0 at 8 bits")

    def test_scaling_lists_are_skipped(self):
        # a list whose delta makes the next scale 0 ends there (use the default list): one delta only; the others are coded in full
        lists = {0: [3, -2, 1] + [0] * 13, 3: [-8], 6: [2, 2] + [0] * 62, 7: [-8]}
        sps = mp4_info.parse_sps(make_sps(profile=100, constraint=0, scaling=lists, vui=dict(signal=(5, True, None), reorder=1)))
        self.assertIs(sps.video_full_range_flag, True)
        self.assertEqual(sps.max_num_reorder_frames, 1)
        sps444 = mp4_info.parse_sps(make_sps(profile=244, constraint=0, chroma=3, scaling={11: [1] * 64, 2: [-8]}, vui=dict(signal=(5, False, None))))
        self.assertIs(sps444.video_full_range_flag, False)

    def test_poc_type_one_is_skipped(self):
        sps = mp4_info.parse_sps(make_sps(poc_type=1, vui=dict(signal=(5, True, None))))
        self.assertIs(sps.video_full_range_flag, True)
        self.assertEqual((sps.width, sps.height), (1600, 1200))

    def test_emulation_prevention_inside_the_set_does_not_shift_the_fields(self):
        found = 0
        for k in range(20, 33):                                    # a very wide picture: long runs of zero bits, so that some alignment needs an 0x03 byte
            nal = make_sps(mbs_w=(1 << k) + 1, mbs_h=1, vui=dict(signal=(0, True, None)))
            if b"\x00\x00\x03" in nal:
                found += 1
                sps = mp4_info.parse_sps(nal)
                self.assertIs(sps.video_full_range_flag, True)
                self.assertEqual(sps.width, ((1 << k) + 1) * 16)
        self.assertGreaterEqual(found, 1, "the test must contain an emulation prevention byte")

    def test_a_vui_that_ends_early_keeps_what_was_read(self):
        nal = make_sps(vui=dict(aspect=1, signal=(5, True, (1, 1, 1)), timing=True))
        self.assertTrue(mp4_info.parse_sps(nal).complete)
        cut = mp4_info.parse_sps(nal[:len(nal) - 5])               # cut inside the timing info: the range is already known
        self.assertFalse(cut.complete)
        self.assertIs(cut.video_full_range_flag, True)
        short = make_sps(vui=dict(aspect=1, signal=(5, True, None)))
        start = make_sps.vui_start
        cut2 = mp4_info.parse_sps(make_sps(vui=dict(aspect=1, signal=(5, True, None)), truncate_bits=start + 3))     # cut inside the aspect ratio: before the signal type
        self.assertFalse(cut2.complete)
        self.assertIsNone(cut2.video_full_range_flag)
        self.assertGreater(len(short), len(make_sps(vui=dict(aspect=1, signal=(5, True, None)), truncate_bits=start + 3)))

    def test_what_is_not_a_set_or_ends_before_the_vui_is_refused(self):
        with self.assertRaises(mp4_info.Mp4Error):
            mp4_info.parse_sps(b"\x68\xce\x3c\x80")
        with self.assertRaises(mp4_info.Mp4Error):
            mp4_info.parse_sps(b"\x67\x42")
        with self.assertRaises(mp4_info.Mp4Error):
            mp4_info.parse_sps(make_sps()[:6])


# --------------------------------------------------------------------------------------------------------- the boxes
class Boxes(unittest.TestCase):
    def test_the_facts_of_a_plain_video(self):
        info = read(mp4(video_trak(durations=((20, 3000),), key=[1, 11], sizes=[500] * 20)))
        self.assertEqual((info.codec, info.profile, info.level, info.width, info.height), ("h264", "Constrained Baseline", 3.1, 1600, 1200))
        self.assertEqual((info.picture_count, info.key_frames, info.all_key, info.timescale), (20, [1, 11], False, 90000))
        self.assertEqual(info.key_frame_indices(), [0, 10])
        self.assertFalse(info.has_ctts)
        self.assertFalse(info.reordered)
        self.assertEqual(info.color_range, "unspecified")
        self.assertEqual((info.chroma_format, info.bit_depth), ("4:2:0", 8))
        self.assertEqual(info.stts, [(20, 3000)])
        self.assertEqual(info.duration_histogram_ms(), {33.3: 20})
        self.assertEqual(info.duration_ticks, 60000)
        self.assertEqual(info.sample_durations(), [3000] * 20)

    def test_the_sps_decides_profile_and_level_not_the_avcc_header(self):
        """The camera of the public samples writes profile 100 / level 13 in the avcC header and 66 / 31 in the set itself."""
        info = read(mp4(video_trak(entry=sample_entry(b"avc1", 1600, 1200, avcc(make_sps(profile=66, constraint=0x80, level=31, mbs_w=100, mbs_h=75), profile=100, level=13)))))
        self.assertEqual((info.profile, info.level), ("Baseline", 3.1))

    def test_the_index_may_come_after_the_pictures(self):
        data = mp4(video_trak(durations=((5, 3000),)), moov_first=False)
        self.assertEqual(read(data).picture_count, 5)
        self.assertEqual(read(mp4(video_trak(), moov_first=False, junk_before=box(b"free", b"\0" * 40))).picture_count, 10)

    def test_a_box_with_a_64_bit_size_and_one_that_runs_to_the_end(self):
        self.assertEqual(read(mp4(video_trak(), mdat_size_field="large", moov_first=True)).picture_count, 10)
        self.assertEqual(read(mp4(video_trak(), mdat_size_field="large", moov_first=False)).picture_count, 10)
        self.assertEqual(read(mp4(video_trak(), mdat_size_field="to_end", moov_first=True)).picture_count, 10)

    def test_the_version_one_track_header_and_the_track_header_size(self):
        info = read(mp4(video_trak(tkhd_version=1, w=1280, h=720, entry=sample_entry(b"avc1", 1280, 720, avcc(make_sps(mbs_w=80, mbs_h=45))))))
        self.assertEqual((info.width, info.height), (1280, 720))

    def test_every_sample_is_a_key_frame_without_an_stss_box(self):
        info = read(mp4(video_trak(key=None)))
        self.assertTrue(info.all_key)
        self.assertEqual(info.key_frame_indices(), list(range(10)))

    def test_the_first_video_track_is_used_after_an_audio_track(self):
        audio = video_trak(handler=b"soun", durations=((7, 1024),), entry=box(b"mp4a", b"\0" * 28))
        info = read(mp4(audio, video_trak(durations=((12, 3000),))))
        self.assertEqual((info.picture_count, info.tracks), (12, 2))
        with self.assertRaises(mp4_info.Mp4Error):
            read(mp4(audio))

    def test_timing_of_a_variable_frame_rate(self):
        info = read(mp4(video_trak(durations=((3, 3000), (2, 4500), (1, 1100)))))
        self.assertEqual(info.sample_durations(), [3000, 3000, 3000, 4500, 4500, 1100])
        self.assertEqual(info.duration_histogram_ms(), {12.2: 1, 33.3: 3, 50.0: 2})

    # --- B-frames
    def test_composition_offsets_in_a_closed_stream_mean_reordering(self):
        # decode order I P B B with shown order I B B P: pts 2 5 3 4 (x 1000) on dts 0 1 2 3
        info = read(mp4(video_trak(durations=((4, 1000),), ctts=[(1, 2000), (1, 4000), (2, 1000)], key=[1])))
        self.assertTrue(info.has_ctts)
        self.assertTrue(info.reordered)
        self.assertEqual(info.leading_pictures, 0)

    def test_composition_offsets_that_never_reorder_are_not_b_frames(self):
        info = read(mp4(video_trak(durations=((6, 1000),), ctts=[(6, 2000)], key=[1])))
        self.assertTrue(info.has_ctts)
        self.assertFalse(info.reordered)
        info = read(mp4(video_trak(durations=((6, 1000),), ctts=[(2, 0), (4, 0)], key=[1])))
        self.assertFalse(info.reordered)

    def test_pictures_before_a_key_frame_that_follow_it_are_counted(self):
        # I0 P3 B1 B2 | I7 B5 B6 P10 B8 B9 : shown order 0 1 2 3 | 5 6 7 8 9 10 ; the second key (stream position 5) has the pictures 5 and 6 shown before it
        pts = [0, 3, 1, 2, 7, 5, 6, 10, 8, 9]
        shift = 2
        offsets = [(1, p + shift - i) for i, p in enumerate(pts)]
        info = read(mp4(video_trak(durations=((10, 1),), ctts=offsets, key=[1, 5])))
        self.assertTrue(info.reordered)
        self.assertEqual(info.leading_pictures, 2)

    def test_the_same_stream_with_a_closed_gop_has_no_leading_pictures(self):
        pts = [0, 3, 1, 2, 7, 10, 8, 9, 13, 11, 12][:10]
        info = read(mp4(video_trak(durations=((10, 1),), ctts=[(1, p + 2 - i) for i, p in enumerate(pts)], key=[1, 5])))
        self.assertTrue(info.reordered)
        self.assertEqual(info.leading_pictures, 0)

    def test_negative_offsets_of_a_version_one_ctts_box(self):
        # pts 0 2 1 3 on dts 1 2 3 4 -> offsets -1 0 -2 -1
        info = read(mp4(video_trak(durations=((4, 1),), ctts=[(1, -1), (1, 0), (1, -2), (1, -1)], ctts_version=1, key=[1])))
        self.assertTrue(info.reordered)
        info2 = read(mp4(video_trak(durations=((4, 1),), ctts=[(1, -1), (1, 0), (1, 1), (1, 2)], ctts_version=1, key=[1])))
        self.assertFalse(info2.reordered)

    def test_fragmented_files_say_that_their_pictures_are_not_counted(self):
        info = read(mp4(video_trak(sizes=[], durations=((0, 1),)), extra_moov=box(b"mvex", box(b"trex", b"\0" * 24))))
        self.assertTrue(info.fragmented)
        self.assertIsNone(info.picture_count)
        self.assertTrue(info.notes)

    # --- codecs
    def test_h265_is_named_but_its_colour_range_is_not_read(self):
        hvcc = box(b"hvcC", bytes([1, 0x02]) + b"\0" * 10 + bytes([93]) + b"\0" * 8)
        info = read(mp4(video_trak(w=1280, h=720, entry=sample_entry(b"hvc1", 1280, 720, hvcc))))
        self.assertEqual((info.codec, info.profile, info.color_range), ("hevc", "Main 10", "unknown"))
        self.assertTrue(info.notes)

    def test_an_unknown_codec_has_an_unknown_colour_range(self):
        info = read(mp4(video_trak(entry=sample_entry(b"mp4v", 640, 480, b""))))
        self.assertEqual((info.codec, info.fourcc, info.color_range, info.picture_count), ("mp4v", "mp4v", "unknown", 10))

    def test_a_set_that_cannot_be_read_leaves_the_range_unknown_with_a_note(self):
        info = read(mp4(video_trak(entry=sample_entry(b"avc1", 640, 480, avcc(b"\x67\x42\x00")))))
        self.assertEqual(info.color_range, "unknown")
        self.assertTrue(any("sequence parameter set" in n for n in info.notes), info.notes)
        self.assertEqual(info.picture_count, 10)

    def test_a_vui_that_ends_before_the_signal_type_leaves_the_range_unknown(self):
        make_sps(vui=dict(aspect=1, signal=(5, True, None)))
        short = make_sps(vui=dict(aspect=1, signal=(5, True, None)), truncate_bits=make_sps.vui_start + 3)
        info = read(mp4(video_trak(entry=sample_entry(b"avc1", 1600, 1200, avcc(short)))))
        self.assertEqual(info.color_range, "unknown")

    def test_the_colour_range_words(self):
        for vui, word in ((None, "unspecified"), (dict(signal=(5, True, None)), "full"), (dict(signal=(5, False, None)), "limited"), (dict(timing=True), "unspecified")):
            sps = make_sps(profile=77, constraint=0x40, vui=vui)
            self.assertEqual(read(mp4(video_trak(entry=sample_entry(b"avc1", 1600, 1200, avcc(sps))))).color_range, word, vui)

    # --- bad files
    def test_files_that_are_not_videos_are_refused_with_a_plain_sentence(self):
        good = mp4(video_trak())
        cases = {"empty": b"", "tiny": b"abc", "zeros": b"\0" * 64, "text": b"hello world, this is not an mp4 file at all" * 3,
                 "no index (pictures only)": box(b"ftyp", b"isom\0\0\0\0") + box(b"mdat", b"\1" * 100), "index cut off": good[:len(good) - 330 - 40],
                 "box size garbage": box(b"ftyp", b"isom\0\0\0\0") + struct.pack(">I4s", 3, b"moov") + b"\0" * 20}
        for name, data in cases.items():
            with self.assertRaises(mp4_info.Mp4Error, msg=name):
                read(data)

    def test_damaged_tables_are_refused_not_misread(self):
        good = mp4(video_trak(durations=((10, 3000),)))
        with self.assertRaises(mp4_info.Mp4Error):
            read(mp4(video_trak(sizes=[1000] * 10, no_stsz_count=100000)))
        # an stts box that says it has more entries than it holds
        data = bytearray(good)
        pos = bytes(data).index(b"stts")
        struct.pack_into(">I", data, pos + 8, 50)
        with self.assertRaises(mp4_info.Mp4Error):
            read(bytes(data))

    def test_a_real_file_object_works_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.mp4"
            p.write_bytes(mp4(video_trak(durations=((9, 3000),))))
            with open(p, "rb") as f:
                self.assertEqual(mp4_info.read_info(f).picture_count, 9)


# --------------------------------------------------------------------------------------------------------- the rules the player takes from it
class Advice(unittest.TestCase):
    def info(self, **kw):
        base = dict(codec="h264", fourcc="avc1", picture_count=100, color_range="limited", reordered=False, leading_pictures=0)
        base.update(kw)
        return mp4_info.Mp4Info(**base)

    def test_a_plain_limited_range_video_needs_nothing(self):
        a = mp4_info.decoding_advice(self.info(), 100)
        self.assertEqual((a.software, a.warnings, a.errors), ([], [], []))
        self.assertFalse(a.needs_software)

    def test_a_table_with_more_rows_than_the_video_has_pictures_is_an_error_with_both_numbers(self):
        a = mp4_info.decoding_advice(self.info(), 101)
        self.assertEqual(a.errors, ["The frame table has 101 rows but the video has 100 pictures."])

    def test_a_shorter_table_is_fine_and_so_is_an_unknown_picture_count(self):
        self.assertEqual(mp4_info.decoding_advice(self.info(), 99).errors, [])
        self.assertEqual(mp4_info.decoding_advice(self.info(picture_count=None), 5000).errors, [])
        self.assertEqual(mp4_info.decoding_advice(self.info(), None).errors, [])

    def test_full_range_and_unknown_range_need_software_decoding(self):
        self.assertTrue(mp4_info.decoding_advice(self.info(color_range="full"), 100).needs_software)
        self.assertTrue(mp4_info.decoding_advice(self.info(color_range="unknown"), 100).needs_software)
        for word in ("limited", "unspecified"):
            self.assertFalse(mp4_info.decoding_advice(self.info(color_range=word), 100).needs_software)

    def test_leading_pictures_need_software_decoding_and_b_frames_only_a_warning(self):
        a = mp4_info.decoding_advice(self.info(reordered=True, leading_pictures=3), 100)
        self.assertTrue(a.needs_software)
        self.assertEqual(len(a.picture_risk), 1, "a wrong picture, not only wrong colours")
        self.assertEqual(mp4_info.decoding_advice(self.info(color_range="full"), 100).picture_risk, [], "full range is a colour problem only")
        self.assertTrue(any("B-frames" in w for w in a.warnings), a.warnings)
        b = mp4_info.decoding_advice(self.info(reordered=True), 100)
        self.assertFalse(b.needs_software)
        self.assertTrue(any("B-frames" in w and "unavailable" in w for w in b.warnings), b.warnings)

    def test_an_unreadable_index_uses_software_decoding_and_says_why(self):
        a = mp4_info.decoding_advice(None, 100, "no 'moov' box")
        self.assertTrue(a.needs_software)
        self.assertTrue(any("no 'moov' box" in w for w in a.warnings), a.warnings)


# --------------------------------------------------------------------------------------------------------- clips made by PyAV
@unittest.skipUnless(HAVE_AV, "PyAV (the clip maker) is not installed")
class AgainstPyAV(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw_mp4i_")
        cls.folder = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make(self, name, n=60, gop=20, w=160, h=96, **options):
        opts = {"preset": "veryfast", **options.pop("opts", {})}
        full = options.pop("full_range", False)
        pts = [i * 1000.0 / 30 for i in range(n)]
        qt_clips.encode_clip(self.folder / f"{name}.mp4", pts, width=w, height=h, gop=gop, options=opts, full_range=full, noise_rows=0, bitrate=500_000, **options)
        return self.folder / f"{name}.mp4"

    def facts_of_pyav(self, path):
        import av
        with av.open(str(path)) as c:
            v = c.streams.video[0]
            cc = v.codec_context
            packets = [p for p in c.demux(v) if p.size]
            keys = [i + 1 for i, p in enumerate(packets) if p.is_keyframe]
            pts = [p.pts for p in packets]
            reordered = any(b < a for a, b in zip(pts, pts[1:]))
            leading, last_key = 0, None                                  # (counted from the packets: after a key frame in the stream, shown before it)
            for packet in packets:
                if packet.is_keyframe:
                    last_key = packet.pts
                elif last_key is not None and packet.pts < last_key:
                    leading += 1
            return dict(codec=cc.name, w=cc.width, h=cc.height, n=len(packets), keys=keys, reordered=reordered, range=cc.color_range, profile=cc.profile, level=cc.level,
                        leading=leading)

    def info_of(self, path):
        with open(path, "rb") as f:
            return mp4_info.read_info(f)

    def test_baseline_without_b_frames(self):
        p = self.make("baseline", opts={"profile": "baseline", "bf": "0"})
        info, ref = self.info_of(p), self.facts_of_pyav(p)
        self.assertEqual((info.codec, info.width, info.height, info.picture_count), (ref["codec"], ref["w"], ref["h"], ref["n"]))
        self.assertEqual(info.key_frames, ref["keys"])
        self.assertEqual(info.key_frames, [1, 21, 41])
        self.assertIn("Baseline", info.profile)
        self.assertEqual((info.has_ctts, info.reordered, info.leading_pictures, info.color_range), (False, False, 0, "unspecified"))
        self.assertEqual(info.level, ref["level"] / 10.0)

    def test_main_profile_with_b_frames_is_reordered(self):
        p = self.make("main_b", opts={"profile": "main", "bf": "2"})
        info, ref = self.info_of(p), self.facts_of_pyav(p)
        self.assertTrue(ref["reordered"])
        self.assertEqual((info.has_ctts, info.reordered), (True, True))
        self.assertEqual((info.picture_count, info.key_frames), (ref["n"], ref["keys"]))
        self.assertEqual(info.profile, "Main")
        self.assertEqual((info.leading_pictures, ref["leading"]), (0, 0), "x264 writes closed GOPs unless it is asked for an open one")
        self.assertEqual(info.sps.max_num_reorder_frames, 2)

    def test_the_open_gop_recipe_has_leading_pictures_and_the_reader_counts_what_the_packets_say(self):
        """x264 CAN write an open GOP (the first round said it could not): profile high, B-frames and open-gop=1. The clip is judged by the packets of PyAV first (it
        really has pictures that follow a key frame in the stream and are shown before it), then the reader must say the same."""
        r = qt_clips.RECIPES["open_gop_like"]
        pts = qt_clips.neon_like_times(130, seed=2)
        path = self.folder / "opengop.mp4"
        qt_clips.encode_clip(path, pts, width=160, height=96, gop=r.gop, options=r.options, noise_rows=0, bitrate=500_000)
        info, ref = self.info_of(path), self.facts_of_pyav(path)
        self.assertTrue(ref["reordered"])
        self.assertGreater(ref["leading"], 0, "the clip is not an open GOP: the recipe is broken")
        self.assertEqual((info.has_ctts, info.reordered, info.leading_pictures), (True, True, ref["leading"]))
        self.assertEqual((info.picture_count, info.key_frames, info.profile), (ref["n"], ref["keys"], "High"))
        self.assertGreater(len(info.key_frames), 2, "the clip has several key frames, so several places for leading pictures")
        advice = mp4_info.decoding_advice(info, table_rows=ref["n"])
        self.assertTrue(advice.needs_software)
        self.assertTrue(advice.picture_risk and "open GOP" in advice.picture_risk[0], advice.picture_risk)
        self.assertEqual(advice.errors, [])
        self.assertTrue(any("B-frames" in w for w in advice.warnings), advice.warnings)

    def test_an_h265_clip_is_named_and_its_colour_range_is_not_read_so_it_needs_software_decoding(self):
        """The reader does not parse the H.265 sequence parameter set: the range is "unknown" and that alone sends every H.265 video to software decoding."""
        if qt_clips.find_hevc_encoder() is None:
            self.skipTest("this PyAV has no H.265 encoder that works (libx265), so there is no clip to read")
        r = qt_clips.RECIPES["hevc_like"]
        path = self.folder / "h265.mp4"
        qt_clips.encode_clip(path, qt_clips.neon_like_times(70, seed=2), width=128, height=96, gop=r.gop, options=r.options, noise_rows=0, bitrate=300_000, codec=r.codec)
        info = self.info_of(path)
        self.assertEqual((info.codec, info.color_range, info.picture_count, info.reordered, info.leading_pictures), ("hevc", "unknown", 70, False, 0))
        self.assertTrue(any("H.265" in note and "colour range" in note for note in info.notes), info.notes)
        advice = mp4_info.decoding_advice(info, table_rows=70)
        self.assertTrue(advice.needs_software)
        self.assertEqual((advice.picture_risk, advice.errors), ([], []), "only the colours are unknown, no picture is at risk")

    def test_full_range_is_seen_and_limited_range_is_not(self):
        full = self.info_of(self.make("full", opts={"profile": "main", "bf": "0"}, full_range=True))
        limited = self.info_of(self.make("limited", opts={"profile": "main", "bf": "0"}))
        self.assertEqual(full.color_range, "full")
        self.assertIn(limited.color_range, ("limited", "unspecified"))
        self.assertIs(full.sps.video_full_range_flag, True)

    def test_the_neon_like_recipe(self):
        r = qt_clips.RECIPES["neon_like"]
        pts = qt_clips.neon_like_times(130, seed=2)
        qt_clips.encode_clip(self.folder / "neon.mp4", pts, width=160, height=96, gop=r.gop, options=r.options, noise_rows=0, bitrate=500_000)
        info = self.info_of(self.folder / "neon.mp4")
        self.assertEqual((info.codec, info.picture_count, info.level, info.reordered, info.color_range), ("h264", 130, 3.1, False, "unspecified"))
        self.assertIn("Baseline", info.profile)
        self.assertEqual({b - a for a, b in zip(info.key_frames, info.key_frames[1:])}, {60})
        ticks = [round(t * 90) for t in pts]
        self.assertEqual(info.sample_durations()[:-1], [b - a for a, b in zip(ticks, ticks[1:])])

    def test_the_cloud_like_recipe(self):
        r = qt_clips.RECIPES["cloud_like"]
        pts = qt_clips.cloud_like_times(60, seed=2)
        qt_clips.encode_clip(self.folder / "cloud.mp4", pts, width=160, height=96, gop=r.gop, options=r.options, noise_rows=0, bitrate=500_000)
        info = self.info_of(self.folder / "cloud.mp4")
        self.assertEqual((info.profile, info.level, info.reordered, info.picture_count), ("Main", 4.0, False, 60))
        self.assertEqual({b - a for a, b in zip(info.key_frames, info.key_frames[1:])}, {12})
        hist = info.duration_histogram_ms()
        self.assertTrue(set(hist) <= {33.3, 50.0}, hist)
        self.assertEqual(len(hist), 2)

    def test_the_player_gets_the_zip_members_file_object(self):
        """The reader works on what the player passes: the file object over the stored member of a zip (gazewake_qt.player.open_source)."""
        from gazewake_qt import player
        p = self.make("inzip", opts={"profile": "baseline", "bf": "0"})
        zp = self.folder / "inzip.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:
            z.writestr("a.txt", b"x" * 1234)
            z.write(p, "scene.mp4")
        member = qt_clips.stored_member_of(zp, "scene.mp4")
        f = player.open_source(member)
        try:
            info = mp4_info.read_info(f)
        finally:
            f.close()
        self.assertEqual(info.picture_count, 60)


# --------------------------------------------------------------------------------------------------------- public sample recordings (read only)
def sample_bytes(key):
    """(the scene video's bytes, the number of rows of its frame table) of public sample `key`, or None when the sample is not there. Cached."""
    if key in STATE:
        return STATE[key]
    path = qt_clips.find_sample(key)
    if path is None:
        STATE[key] = None
        return None
    _zn, _subs, vsuffix, tsuffix = qt_clips.SAMPLE_NAMES[key]
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        v = next(n for n in names if n.endswith(vsuffix))
        t = next(n for n in names if n.endswith(tsuffix))
        raw = z.read(t)
        table = qt_clips.read_timestamps_csv(raw) if t.endswith(".csv") else qt_clips.read_time_file(raw)
        STATE[key] = (z.read(v), len(table))
    return STATE[key]


class PublicSamples(unittest.TestCase):
    def need(self, key):
        got = sample_bytes(key)
        if got is None:
            self.skipTest("the public sample recordings are not here (set GAZEWAKE_SAMPLE_ZIP_DIR)")
        return mp4_info.read_info(io.BytesIO(got[0])), got[1]

    def test_native_camera_streams(self):
        for key in qt_clips.NATIVE:
            info, rows = self.need(key)
            self.assertEqual((info.codec, info.width, info.height, info.level), ("h264", 1600, 1200, 3.1), key)
            self.assertEqual(info.profile, "Baseline", key)
            self.assertEqual(info.color_range, "unspecified", key)
            self.assertEqual((info.chroma_format, info.bit_depth), ("4:2:0", 8), key)
            self.assertEqual((info.reordered, info.has_ctts, info.leading_pictures), (False, False, 0), key)
            self.assertEqual(info.picture_count, rows, f"{key}: one table row per picture")
            self.assertEqual({b - a for a, b in zip(info.key_frames, info.key_frames[1:])}, {60}, key)
            self.assertEqual(info.key_frames[0], 1)
            hist = info.duration_histogram_ms()
            near = sum(c for ms, c in hist.items() if 33.1 <= ms <= 33.5)
            self.assertGreaterEqual(near, 0.95 * info.picture_count - 3, (key, hist))

    def test_cloud_style_exports(self):
        for key in qt_clips.CLOUD:
            info, rows = self.need(key)
            self.assertEqual((info.codec, info.profile, info.level, info.width, info.height), ("h264", "Main", 4.0, 1600, 1200), key)
            self.assertEqual((info.color_range, info.reordered), ("unspecified", False), key)
            self.assertEqual(info.picture_count, rows, key)
            self.assertEqual({b - a for a, b in zip(info.key_frames, info.key_frames[1:])}, {12}, key)
            self.assertEqual(max(info.duration_histogram_ms(), key=info.duration_histogram_ms().get), 33.3)
            self.assertIn(50.0, info.duration_histogram_ms())

    @unittest.skipUnless(HAVE_AV, "PyAV is needed to cross-check against a decoder")
    def test_the_picture_counts_agree_with_a_decoder(self):
        import av
        for key in ("simple", "simple2"):
            info, _rows = self.need(key)
            with av.open(io.BytesIO(sample_bytes(key)[0])) as c:
                v = c.streams.video[0]
                n = sum(1 for p in c.demux(v) if p.size)
            self.assertEqual(info.picture_count, n)


# --------------------------------------------------------------------------------------------------------- where the samples lie, and what a cut file loses
def one_chunk_each(offsets):
    """The layout boxes of a track whose every sample is a chunk of its own (so the offsets can be chosen freely)."""
    return layout_boxes([(1, 1)], offsets)


class SampleLayout(unittest.TestCase):
    """`info.sample_offsets` and `info.sample_sizes`: where each picture of the first video track lies in the file, from stsz, stsc and stco / co64."""

    def test_samples_in_chunks_of_several_samples(self):
        sizes = [100, 200, 300, 400, 500, 600, 700, 800]
        info = read(mp4(video_trak(durations=((8, 3000),), sizes=sizes, extra_stbl=layout_boxes([(1, 3), (3, 2)], [1000, 5000, 9000]))))      # chunks 1 and 2 hold 3 samples, chunk 3 the last 2
        self.assertEqual(list(info.sample_sizes), sizes)
        self.assertEqual(list(info.sample_offsets), [1000, 1100, 1300, 5000, 5400, 5900, 9000, 9700])
        self.assertEqual(info.notes, [])

    def test_chunk_offsets_of_64_bits_give_the_same_answer(self):
        sizes = [100, 200, 300, 400]
        narrow = read(mp4(video_trak(durations=((4, 3000),), sizes=sizes, extra_stbl=layout_boxes([(1, 2)], [1000, 5000]))))
        wide = read(mp4(video_trak(durations=((4, 3000),), sizes=sizes, extra_stbl=layout_boxes([(1, 2)], [1000, 5000], wide=True))))
        self.assertEqual(list(narrow.sample_offsets), [1000, 1100, 5000, 5300])
        self.assertEqual(list(wide.sample_offsets), list(narrow.sample_offsets))
        big = read(mp4(video_trak(durations=((2, 3000),), sizes=[10, 10], extra_stbl=layout_boxes([(1, 1)], [2 ** 33, 2 ** 33 + 77], wide=True))))
        self.assertEqual(list(big.sample_offsets), [2 ** 33, 2 ** 33 + 77], "an offset beyond 4 GB is read")

    def test_a_constant_sample_size_and_the_compact_size_box(self):
        info = read(mp4(video_trak(durations=((5, 3000),), constant_size=250, extra_stbl=layout_boxes([(1, 5)], [4000]))))
        self.assertEqual((list(info.sample_sizes), list(info.sample_offsets)), ([250] * 5, [4000, 4250, 4500, 4750, 5000]))
        for bits, sizes in ((8, [10, 200, 30, 40, 50]), (16, [10, 2000, 30, 40, 50]), (4, [1, 2, 3, 4, 5])):
            info = read(mp4(video_trak(durations=((5, 3000),), sizes=sizes, stz2_bits=bits, extra_stbl=layout_boxes([(1, 5)], [100]))))
            self.assertEqual(list(info.sample_sizes), sizes, bits)
            self.assertEqual(info.picture_count, 5)
            self.assertEqual(list(info.sample_offsets), [100 + sum(sizes[:i]) for i in range(5)], bits)

    def test_no_chunk_boxes_means_no_layout_and_no_note(self):
        info = read(mp4(video_trak(durations=((5, 3000),))))
        self.assertEqual((info.sample_offsets, info.sample_sizes), (None, None))
        self.assertEqual(info.notes, [])
        self.assertIsNone(mp4_info.lost_pictures(info, 10 ** 9), "nothing can be said without a layout")

    def test_tables_that_do_not_add_up_leave_the_layout_unknown_and_say_so(self):
        too_few_chunks = read(mp4(video_trak(durations=((8, 3000),), extra_stbl=layout_boxes([(1, 3)], [1000, 5000]))))                 # 6 samples fit, 8 exist
        self.assertIsNone(too_few_chunks.sample_offsets)
        self.assertTrue(any("chunk" in n for n in too_few_chunks.notes), too_few_chunks.notes)
        a_chunk_beyond = read(mp4(video_trak(durations=((4, 3000),), extra_stbl=layout_boxes([(1, 2), (5, 2)], [1000, 5000]))))      # the second entry starts at chunk 5 of 2
        self.assertIsNone(a_chunk_beyond.sample_offsets)
        self.assertTrue(a_chunk_beyond.notes)
        self.assertIsNone(mp4_info.lost_pictures(too_few_chunks, 10 ** 9))

    def test_the_other_tracks_are_laid_out_too(self):
        sound = video_trak(handler=b"soun", durations=((4, 1000),), sizes=[200] * 4, extra_stbl=layout_boxes([(1, 2)], [1100, 1500]))
        info = read(mp4(video_trak(durations=((4, 3000),), sizes=[100] * 4, extra_stbl=one_chunk_each([1000, 1300, 1600, 1900])), sound))
        self.assertEqual(len(info.other_tracks), 1)
        self.assertEqual((list(info.other_tracks[0][0]), list(info.other_tracks[0][1])), ([1100, 1300, 1500, 1700], [200] * 4))
        before = read(mp4(sound, video_trak(durations=((4, 3000),), sizes=[100] * 4, extra_stbl=one_chunk_each([1000, 1300, 1600, 1900]))))
        self.assertEqual((len(before.other_tracks), list(before.sample_offsets)), (1, [1000, 1300, 1600, 1900]), "a track in front of the video counts as well")


def cut_info(sizes, offsets, *, key, durations=None, ctts=None, extra=b"", tracks=()):
    n = len(sizes)
    return read(mp4(video_trak(durations=durations or ((n, 3000),), sizes=sizes, key=key, ctts=ctts, extra_stbl=one_chunk_each(offsets) + extra), *tracks))


class LostPictures(unittest.TestCase):
    """`mp4_info.lost_pictures(info, length)`: which pictures cannot be shown when only the first `length` bytes of the video exist. Hand-built indexes, so that the
    layout of the file can be arranged freely (the same rules are held against PyAV's packets of real clips further down)."""

    def ten(self, **options):
        return cut_info([100] * 10, [1000 + 100 * i for i in range(10)], key=[1, 6], **options)

    def test_a_whole_file_loses_nothing_and_has_no_end(self):
        lost = mp4_info.lost_pictures(self.ten(), 2000)
        self.assertEqual((lost.count, lost.first, lost.end, lost.samples_lost, lost.intact, lost.pictures), (0, None, None, 0, 10, 10))
        self.assertEqual(lost.last_intact, 9)
        self.assertFalse(any(lost.is_lost(i) for i in range(10)))
        self.assertEqual(mp4_info.lost_pictures(self.ten(), 2000 - 1).count, 1, "one byte short: the last sample is lost")

    def test_a_cut_in_the_middle_of_a_sample_loses_it_and_all_that_follow(self):
        lost = mp4_info.lost_pictures(self.ten(), 1750)                               # sample 7 lies at 1700..1800
        self.assertEqual((lost.count, lost.first, lost.end, lost.samples_lost, lost.last_intact), (3, 7, 1700, 3, 6))
        self.assertEqual([i for i in range(10) if lost.is_lost(i)], [7, 8, 9])
        self.assertFalse(lost.is_lost(-1) or lost.is_lost(10), "a number that is no picture is not lost")

    def test_a_cut_exactly_between_two_samples_keeps_the_first_whole(self):
        lost = mp4_info.lost_pictures(self.ten(), 1700)
        self.assertEqual((lost.count, lost.first, lost.end), (3, 7, 1700))

    def test_a_cut_before_the_first_picture_loses_every_picture(self):
        lost = mp4_info.lost_pictures(self.ten(), 1050)
        self.assertEqual((lost.count, lost.intact, lost.last_intact, lost.end), (10, 0, None, 1000))

    def test_a_picture_that_needs_a_lost_sample_is_lost_although_its_own_bytes_are_there(self):
        # the samples of the first group are laid out so that sample 2 is the LAST thing in the file; the file is cut before it. Samples 3 and 4 (the rest of the group) are
        # complete but need it; the second group (key frame at sample 5) does not.
        offsets = [1000, 1100, 1900, 1200, 1300, 1400, 1500, 1600, 1700, 1800]
        lost = mp4_info.lost_pictures(cut_info([100] * 10, offsets, key=[1, 6]), 1950)                         # sample 2 at 1900..2000 is the only one that is not there
        self.assertEqual([i for i in range(10) if lost.is_lost(i)], [2, 3, 4])
        self.assertEqual((lost.end, lost.samples_lost), (1900, 1))

    def test_with_an_open_gop_the_group_before_must_be_whole_too(self):
        offsets = [1000, 1100, 1900, 1200, 1300, 1400, 1500, 1600, 1700, 1800]
        info = cut_info([100] * 10, offsets, key=[1, 6])
        info.leading_pictures = 2                                                      # (pictures that are shown before the key frame they follow: the video has an open GOP)
        lost = mp4_info.lost_pictures(info, 1950)
        self.assertEqual([i for i in range(10) if lost.is_lost(i)], list(range(2, 10)), "the leading pictures of the second group may need the first group: all of it is lost")
        info.leading_pictures = 0
        self.assertEqual([i for i in range(10) if mp4_info.lost_pictures(info, 1950).is_lost(i)], [2, 3, 4])

    def test_pictures_are_numbered_in_the_order_they_are_shown_not_the_order_they_are_stored(self):
        # stored: 0 1 2 3; shown: 0 2 3 1 (ctts); the file ends inside the stored sample 2: stored samples 2 and 3 are lost, which are the pictures numbered 1 and 2
        info = cut_info([100] * 4, [1000, 1100, 1200, 1300], key=[1], durations=((4, 1000),), ctts=[(1, 2000), (1, 4000), (2, 1000)])
        self.assertTrue(info.reordered)
        self.assertEqual(list(info.shown_order), [0, 2, 3, 1])
        lost = mp4_info.lost_pictures(info, 1250)
        self.assertEqual([i for i in range(4) if lost.is_lost(i)], [1, 2])
        self.assertEqual(lost.last_intact, 3)

    def test_a_sample_of_the_sound_that_is_cut_moves_the_end_in_front_of_the_picture_after_it(self):
        sound = video_trak(handler=b"soun", durations=((4, 1000),), sizes=[200] * 4, extra_stbl=one_chunk_each([1100, 1400, 1700, 2000]))
        info = cut_info([100] * 4, [1000, 1300, 1600, 1900], key=[1, 3], tracks=(sound,))
        lost = mp4_info.lost_pictures(info, 1750)                                       # the sound sample at 1700..1900 is cut; picture 2 (1600..1700) is whole; picture 3 (1900) is not there
        self.assertEqual((lost.end, lost.samples_lost), (1700, 3))
        self.assertEqual([i for i in range(4) if lost.is_lost(i)], [3])
        without = mp4_info.lost_pictures(cut_info([100] * 4, [1000, 1300, 1600, 1900], key=[1, 3]), 1750)
        self.assertEqual((without.end, without.samples_lost), (1900, 1), "without the sound the end would lie after the half sample of the sound")

    def test_the_sound_may_be_cut_while_every_picture_is_whole(self):
        sound = video_trak(handler=b"soun", durations=((2, 1000),), sizes=[400, 400], extra_stbl=one_chunk_each([1300, 1700]))
        info = cut_info([100] * 3, [1000, 1100, 1200], key=[1], tracks=(sound,))
        lost = mp4_info.lost_pictures(info, 1800)
        self.assertEqual((lost.count, lost.first, lost.end, lost.samples_lost), (0, None, 1700, 1), "no picture is lost, but the reader must still stop before the half sample")

    def test_the_result_does_not_depend_on_the_player(self):
        self.assertIsNone(mp4_info.lost_pictures(None, 100))
        self.assertEqual(mp4_info.CUT_SHORT, "the video file ends here: it was cut short")


def packets_of(data: bytes):
    """[(stream index, position, size, is key frame, pts)] of every packet of an mp4, from PyAV (an independent reader)."""
    import av
    with av.open(io.BytesIO(data)) as c:
        return [(p.stream.index, p.pos, p.size, p.is_keyframe, p.pts, p.stream.type) for p in c.demux() if p.size > 0 and p.pos is not None and p.pos >= 0]


def truth_lost(data: bytes, length: int, open_gop: bool):
    """(lost flags by picture number, the end) worked out from PyAV's packets by the rule that `lost_pictures` documents. A second implementation on purpose."""
    packets = packets_of(data)
    video = [p for p in packets if p[5] == "video"]
    n = len(video)
    broken = [p[1] for p in packets if p[1] + p[2] > length]
    end = min(broken) if broken else None
    present = [end is None or p[1] + p[2] <= end for p in video]
    keys = [i for i, p in enumerate(video) if p[3]]
    if not keys or keys[0] != 0:
        keys = [0] + keys
    decodable = [False] * n
    previous_whole = True
    for k, stop in zip(keys, keys[1:] + [n]):
        run = previous_whole if open_gop else True
        for s in range(k, stop):
            run = run and present[s]
            decodable[s] = run
        previous_whole = all(present[k:stop])
    order = sorted(range(n), key=lambda s: video[s][4])
    return [not decodable[s] for s in order], end


@unittest.skipUnless(HAVE_AV, "PyAV is needed to cross-check against a decoder")
class CutVideosAgainstPyAV(unittest.TestCase):
    RECIPES = ("neon_like", "cloud_like", "cloud_like_b", "open_gop_like", "hevc_like")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw_mp4cut_")
        folder = Path(cls.tmp.name)
        cls.clips = {}
        for name in cls.RECIPES:
            if name == "hevc_like" and not qt_clips.find_hevc_encoder():
                continue
            made = qt_clips.make_recipe(folder, name, n=60, width=160, height=120)
            cls.clips[name] = Path(made["mp4"]).read_bytes()
        cls.clips["moov_last"] = cls.moov_last(cls.clips["cloud_like_b"], folder)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def moov_last(data: bytes, folder: Path) -> bytes:
        import av
        src, dst = folder / "ml_src.mp4", folder / "ml_dst.mp4"
        src.write_bytes(data)
        with av.open(str(src)) as i, av.open(str(dst), "w", format="mp4") as o:
            s = o.add_stream_from_template(i.streams.video[0])
            for pkt in i.demux(i.streams.video[0]):
                if pkt.dts is not None:
                    pkt.stream = s
                    o.mux(pkt)
        return dst.read_bytes()

    def test_where_the_pictures_lie_is_where_pyav_finds_the_packets(self):
        for name, data in self.clips.items():
            info = mp4_info.read_info(io.BytesIO(data))
            video = [p for p in packets_of(data) if p[5] == "video"]
            self.assertEqual(list(zip(info.sample_offsets, info.sample_sizes)), [(p[1], p[2]) for p in video], name)
            self.assertEqual(info.notes if name != "hevc_like" else [n for n in info.notes if "H.265" not in n], [], name)

    def test_a_whole_clip_loses_nothing_and_has_no_end(self):
        for name, data in self.clips.items():
            lost = mp4_info.lost_pictures(mp4_info.read_info(io.BytesIO(data)), len(data))
            self.assertEqual((lost.count, lost.end, lost.samples_lost), (0, None, 0), name)

    def test_cut_at_30_60_and_90_percent_the_lost_pictures_are_the_ones_the_packets_say(self):
        for name, data in self.clips.items():
            info = mp4_info.read_info(io.BytesIO(data))
            for fraction in (0.3, 0.6, 0.9):
                length = int(len(data) * fraction)
                cut_info_ = mp4_info.read_info(io.BytesIO(data[:length])) if name != "moov_last" else None
                lost = mp4_info.lost_pictures(info, length)               # (the index of the WHOLE clip with the length of the cut one: what the player knows when the index came first)
                flags, end = truth_lost(data, length, open_gop=name == "open_gop_like")
                self.assertEqual((list(lost.lost), lost.end), ([int(f) for f in flags], end), (name, fraction))
                self.assertTrue(0 < lost.count < lost.pictures, (name, fraction, lost.count))
                if cut_info_ is not None:
                    self.assertEqual(cut_info_.picture_count, info.picture_count, "a cut file keeps its index when the index comes first")

    def test_in_a_reordered_clip_a_cut_can_lose_a_picture_that_is_shown_before_one_that_survives(self):
        data = self.clips["cloud_like_b"]
        info = mp4_info.read_info(io.BytesIO(data))
        self.assertTrue(info.reordered)
        interleaved = [cut for cut in range(10, 96) if (lambda lost: lost.last_intact is not None and lost.first is not None and lost.last_intact > lost.first)(
            mp4_info.lost_pictures(info, int(len(data) * cut / 100.0)))]
        self.assertTrue(interleaved, "some cut must leave a lost picture in front of an intact one: that is what B-frames do")
        for cut in interleaved[:3]:
            length = int(len(data) * cut / 100.0)
            self.assertEqual(list(mp4_info.lost_pictures(info, length).lost), [int(f) for f in truth_lost(data, length, False)[0]], cut)

    def test_sound_that_is_interleaved_with_the_pictures_is_part_of_the_end(self):
        try:
            from gazewake_qt import qt_bench
        except ImportError:
            self.skipTest("the audio clip maker (gazewake_qt/qt_bench.py) needs more than PyAV")
        folder = Path(self.tmp.name)
        qt_bench.make_audio_clip(folder / "aac.mp4", [i * 1000.0 / 30 for i in range(90)], width=160, height=120, gop=30, b_frames=0, noise_rows=10, seconds=3.2)
        data = (folder / "aac.mp4").read_bytes()
        info = mp4_info.read_info(io.BytesIO(data))
        self.assertEqual(len(info.other_tracks), 1, "the sound track is laid out")
        self.assertEqual(mp4_info.lost_pictures(info, len(data)).end, None)
        for fraction in (0.2, 0.4, 0.6, 0.8):
            length = int(len(data) * fraction)
            lost = mp4_info.lost_pictures(info, length)
            flags, end = truth_lost(data, length, open_gop=False)
            self.assertEqual((list(lost.lost), lost.end), ([int(f) for f in flags], end), fraction)

@unittest.skipUnless(HAVE_AV, "PyAV is needed to cross-check against a decoder")
class PublicSampleLayout(unittest.TestCase):
    def test_the_layout_of_every_public_sample_is_where_the_decoders_packets_are_and_nothing_is_lost(self):
        seen = 0
        for key in qt_clips.SAMPLE_NAMES:
            got = sample_bytes(key)
            if got is None:
                continue
            seen += 1
            data = got[0]
            info = mp4_info.read_info(io.BytesIO(data))
            video = [p for p in packets_of(data) if p[5] == "video"]
            self.assertEqual(list(zip(info.sample_offsets, info.sample_sizes)), [(p[1], p[2]) for p in video], key)
            lost = mp4_info.lost_pictures(info, len(data))
            self.assertEqual((lost.count, lost.end, lost.samples_lost), (0, None, 0), key)
            self.assertEqual(len(info.other_tracks), 1, f"{key}: the recording has one more track (the sound)")
            for fraction in (0.3, 0.7):
                length = int(len(data) * fraction)
                cut = mp4_info.lost_pictures(info, length)
                flags, end = truth_lost(data, length, False)
                self.assertEqual((list(cut.lost), cut.end), ([int(f) for f in flags], end), (key, fraction))
        if not seen:
            self.skipTest("the public sample recordings are not here (set GAZEWAKE_SAMPLE_ZIP_DIR)")


class CutChecksCanFail(unittest.TestCase):
    """Mutation proofs: with a part of the reader broken in memory, the tests above must notice."""

    def test_a_layout_that_ignores_how_many_samples_a_chunk_holds_is_noticed(self):
        import unittest.mock as mock
        sizes = [100, 200, 300, 400]
        data = mp4(video_trak(durations=((4, 3000),), sizes=sizes, extra_stbl=layout_boxes([(1, 2)], [1000, 5000])))
        self.assertEqual(list(read(data).sample_offsets), [1000, 1100, 5000, 5300])

        def one_per_chunk(sizes_, stsc, chunks):
            return array_of([chunks[min(i, len(chunks) - 1)] for i in range(len(sizes_))])
        with mock.patch.object(mp4_info, "_layout", one_per_chunk):
            self.assertNotEqual(list(read(data).sample_offsets), [1000, 1100, 5000, 5300])

    def test_a_reader_that_forgets_the_sound_puts_the_end_after_the_half_sample_of_the_sound(self):
        import unittest.mock as mock
        sound = video_trak(handler=b"soun", durations=((4, 1000),), sizes=[200] * 4, extra_stbl=one_chunk_each([1100, 1400, 1700, 2000]))
        data = mp4(video_trak(durations=((4, 3000),), sizes=[100] * 4, key=[1, 3], extra_stbl=one_chunk_each([1000, 1300, 1600, 1900])), sound)
        self.assertEqual(mp4_info.lost_pictures(read(data), 1750).end, 1700)
        with mock.patch.object(mp4_info, "_track_extent", lambda buf, a, b: None):
            self.assertEqual(mp4_info.lost_pictures(read(data), 1750).end, 1900)


def array_of(values):
    from array import array
    return array("Q", values)


class ReaderChecksCanFail(unittest.TestCase):
    """Mutation proof: with a part of the reader broken in memory, the tests above must notice."""

    def test_a_bit_reader_that_reads_zeros_loses_the_range_flag(self):
        import unittest.mock as mock
        nal = make_sps(vui=dict(signal=(5, True, None)))
        self.assertIs(mp4_info.parse_sps(nal).video_full_range_flag, True)
        with mock.patch.object(mp4_info.BitReader, "u", lambda self, n: 0):
            sps = mp4_info.parse_sps(nal)
        self.assertNotEqual((sps.width, sps.video_full_range_flag), (1600, True))

    def test_a_reader_that_ignores_composition_offsets_misses_the_b_frames(self):
        import unittest.mock as mock
        data = mp4(video_trak(durations=((4, 1000),), ctts=[(1, 2000), (1, 4000), (2, 1000)], key=[1]))
        self.assertTrue(read(data).reordered)
        with mock.patch.object(mp4_info, "_order", lambda info, ctts: None):
            self.assertFalse(read(data).reordered)

    def test_a_reader_that_counts_pictures_wrongly_changes_the_advice(self):
        info = read(mp4(video_trak(durations=((10, 3000),))))
        self.assertEqual(mp4_info.decoding_advice(info, 11).errors, ["The frame table has 11 rows but the video has 10 pictures."])
        info.picture_count = 11
        self.assertEqual(mp4_info.decoding_advice(info, 11).errors, [])


if __name__ == "__main__":
    unittest.main()
