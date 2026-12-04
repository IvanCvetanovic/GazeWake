"""A small reader of the index of an MP4 video, from the standard library alone (no PyAV, no Qt, no FFmpeg).

    info = read_info(file_object)          # a seekable binary file (a zip member's file object, or open(path, "rb"))
    info.codec, info.profile, info.width, info.height, info.picture_count, info.key_frames, info.reordered, info.color_range ...
    advice = decoding_advice(info, table_rows=len(frame_table))     # what a player should do about this video, in plain sentences

Why it exists: the Qt Multimedia player (`qt_player.py`) cannot find out by itself, from inside Qt, three things that decide whether Qt can show this video
correctly, so it asks the video's own index before it starts (the measurements are in `gazewake_qt/README.txt`):

* how many pictures the video has (a frame table with MORE rows than the video has pictures can never be answered);
* whether pictures are stored out of order (B-frames: `ctts` box) and whether a key frame has pictures that are shown before it but come after it in the
  stream (an open GOP with leading B-frames: hardware decoding showed a wrong picture under the right number there);
* the colour range of the video (the flag `video_full_range_flag` in the VUI of the H.264 sequence parameter set): hardware decoding of full-range video is
  about 11 of 255 off.

Only the `moov` box is read (it holds the index of the whole video: it is read into memory, at most MAX_MOOV bytes), never the pictures. Only the first
video track is looked at. Nothing here decodes video. A video that cannot be read raises `Mp4Error` with a plain sentence (and ONLY that: a crafted or damaged index
that makes the reader run out of memory, overflow or trip over a table gives an `Mp4Error` too); a part that is missing or cannot be understood (no VUI in the SPS, a
codec other than H.264 / H.265) leaves the matching field None or "unknown" and says so in `info.notes`.

The index is untrusted: every count in it is checked against the box that holds the entries and against MAX_SAMPLES (the video track and the first sound track) or
MAX_OTHER_SAMPLES (every other track: its layout is skipped when it has more, and `info.skipped` says so) BEFORE anything is allocated, and a table of samples of one
constant size must fit into the file (the number of bytes the file has, or its `mdat` box says it has when the file was cut).
"""
from __future__ import annotations

import bisect
import struct
from array import array
from collections import Counter
from dataclasses import dataclass, field

__all__ = ["Mp4Error", "Mp4Info", "Sps", "Advice", "Lost", "read_info", "parse_sps", "decoding_advice", "lost_pictures", "CUT_SHORT", "MAX_MOOV", "MAX_SAMPLES", "MAX_OTHER_SAMPLES",
           "INTERLEAVE_MAX_S", "sound_is_apart", "SOUND_APART", "BIT_DEPTH_REFUSED", "CUT_AND_APART", "layout_numbers"]

MAX_MOOV = 256 * 1024 * 1024
MAX_SAMPLES = 1_000_000                                 # the most samples (and entries of a table) that the video track and the first sound track may have: 9 hours of pictures at 30 a second
MAX_OTHER_SAMPLES = 200_000                             # the same for every other track (a data or text track, a second sound track): above it the track is skipped
INTERLEAVE_MAX_S = 10.0                                 # sound and pictures count as interleaved when neither kind is written more than this many seconds of media time ahead of the other
MAX_TOP_BOXES = 8                                       # boxes at the top level that are looked at after the index (only to learn how long the pictures' box says it is)
SOUND_APART = "stores its sound apart from its pictures"
BIT_DEPTH_REFUSED = "This video has {bits} bits per colour, and this player cannot show video with more than 8 bits per colour."
CUT_AND_APART = "This video file is cut short and " + SOUND_APART + ", so it cannot be played reliably."
HIGH_PROFILES = frozenset((100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135))
PROFILE_NAMES = {66: "Baseline", 77: "Main", 88: "Extended", 100: "High", 110: "High 10", 122: "High 4:2:2", 244: "High 4:4:4 Predictive", 44: "CAVLC 4:4:4 Intra",
                 83: "Scalable Baseline", 86: "Scalable High", 118: "Multiview High", 128: "Stereo High"}
HEVC_PROFILES = {1: "Main", 2: "Main 10", 3: "Main Still Picture", 4: "Range Extensions"}
CHROMA = {0: "4:0:0", 1: "4:2:0", 2: "4:2:2", 3: "4:4:4"}
FOURCC_CODEC = {"avc1": "h264", "avc3": "h264", "hvc1": "hevc", "hev1": "hevc"}


class Mp4Error(Exception):
    """The video's index cannot be read. The message is a plain sentence."""


class _TooMany(Mp4Error):
    """A table or a track claims more samples than MAX_SAMPLES / MAX_OTHER_SAMPLES allow (checked before anything is allocated)."""


class _Truncated(Exception):
    """The bits of the sequence parameter set ended before a field that was being read."""


# --------------------------------------------------------------------------------------------------------- bits (H.264 uses exp-Golomb codes)
class BitReader:
    """MSB-first bit reader with the exp-Golomb codes of H.264 (`ue`, `se`)."""

    def __init__(self, data: bytes):
        self.data, self.pos, self.size = data, 0, len(data) * 8

    def bit(self) -> int:
        if self.pos >= self.size:
            raise _Truncated()
        b = (self.data[self.pos >> 3] >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return b

    def u(self, n: int) -> int:
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit()
        return v

    def ue(self) -> int:
        zeros = 0
        while self.bit() == 0:
            zeros += 1
            if zeros > 32:
                raise _Truncated()
        return (1 << zeros) - 1 + (self.u(zeros) if zeros else 0)

    def se(self) -> int:
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def unescape(nal: bytes) -> bytes:
    """The payload of a NAL unit without the emulation prevention bytes (00 00 03 -> 00 00)."""
    return nal.replace(b"\x00\x00\x03", b"\x00\x00")


# --------------------------------------------------------------------------------------------------------- the H.264 sequence parameter set
@dataclass
class Sps:
    profile_idc: int = 0
    constraint_flags: int = 0
    level_idc: int = 0
    chroma_format_idc: int = 1
    bit_depth_luma: int = 8
    bit_depth_chroma: int = 8
    width: int | None = None
    height: int | None = None
    frame_mbs_only: bool | None = None
    vui_present: bool = False
    video_signal_type_present: bool = False
    video_full_range_flag: bool | None = None          # None: not stated (no VUI, or no video signal type in it, or the bits ended before it)
    colour_description_present: bool = False
    colour_primaries: int | None = None
    transfer_characteristics: int | None = None
    matrix_coefficients: int | None = None
    max_num_reorder_frames: int | None = None
    complete: bool = True                              # False: the bits ended inside the VUI (what was read before is still right)


def _skip_scaling_list(r: BitReader, size: int) -> None:
    last = nxt = 8
    for _ in range(size):
        if nxt != 0:
            nxt = (last + r.se() + 256) % 256
        last = last if nxt == 0 else nxt


def _skip_hrd(r: BitReader) -> None:
    cpb_cnt = r.ue() + 1
    r.u(8)                                             # bit_rate_scale, cpb_size_scale
    for _ in range(min(cpb_cnt, 32)):
        r.ue()
        r.ue()
        r.u(1)
    r.u(20)                                            # four 5-bit lengths


def parse_sps(nal: bytes) -> Sps:
    """Read a sequence parameter set (a NAL unit WITH its one header byte). Raises Mp4Error when it is not one or ends inside the part before the VUI."""
    if len(nal) < 4 or (nal[0] & 0x1F) != 7:
        raise Mp4Error("The video's sequence parameter set is not one.")
    rbsp = unescape(nal[1:])
    sps = Sps(profile_idc=rbsp[0], constraint_flags=rbsp[1], level_idc=rbsp[2])
    r = BitReader(rbsp)
    r.pos = 24
    try:
        r.ue()                                          # seq_parameter_set_id
        if sps.profile_idc in HIGH_PROFILES:
            sps.chroma_format_idc = r.ue()
            separate_planes = r.u(1) if sps.chroma_format_idc == 3 else 0
            sps.bit_depth_luma = 8 + r.ue()
            sps.bit_depth_chroma = 8 + r.ue()
            r.u(1)                                      # qpprime_y_zero_transform_bypass_flag
            if r.u(1):                                  # seq_scaling_matrix_present_flag
                for i in range(8 if sps.chroma_format_idc != 3 else 12):
                    if r.u(1):
                        _skip_scaling_list(r, 16 if i < 6 else 64)
        else:
            separate_planes = 0
        r.ue()                                          # log2_max_frame_num_minus4
        poc_type = r.ue()
        if poc_type == 0:
            r.ue()
        elif poc_type == 1:
            r.u(1)
            r.se()
            r.se()
            for _ in range(min(r.ue(), 256)):
                r.se()
        r.ue()                                          # max_num_ref_frames
        r.u(1)                                          # gaps_in_frame_num_value_allowed_flag
        mbs_w, mbs_h = r.ue() + 1, r.ue() + 1
        sps.frame_mbs_only = bool(r.u(1))
        if not sps.frame_mbs_only:
            r.u(1)                                      # mb_adaptive_frame_field_flag
        r.u(1)                                          # direct_8x8_inference_flag
        left = right = top = bottom = 0
        if r.u(1):                                      # frame_cropping_flag
            left, right, top, bottom = r.ue(), r.ue(), r.ue(), r.ue()
        chroma = 0 if separate_planes else sps.chroma_format_idc
        unit_x = 1 if chroma in (0, 3) else 2
        unit_y = (1 if chroma in (2, 3) else 2) if chroma else 1
        unit_y *= 1 if sps.frame_mbs_only else 2
        sps.width = mbs_w * 16 - unit_x * (left + right)
        sps.height = mbs_h * 16 * (1 if sps.frame_mbs_only else 2) - unit_y * (top + bottom)
    except _Truncated:
        raise Mp4Error("The video's sequence parameter set ends too early to be read.") from None
    try:
        sps.vui_present = bool(r.u(1))
        if not sps.vui_present:
            return sps
        if r.u(1):                                      # aspect_ratio_info_present_flag
            if r.u(8) == 255:
                r.u(32)
        if r.u(1):                                      # overscan_info_present_flag
            r.u(1)
        sps.video_signal_type_present = bool(r.u(1))
        if sps.video_signal_type_present:
            r.u(3)                                      # video_format
            sps.video_full_range_flag = bool(r.u(1))
            sps.colour_description_present = bool(r.u(1))
            if sps.colour_description_present:
                sps.colour_primaries, sps.transfer_characteristics, sps.matrix_coefficients = r.u(8), r.u(8), r.u(8)
        if r.u(1):                                      # chroma_loc_info_present_flag
            r.ue()
            r.ue()
        if r.u(1):                                      # timing_info_present_flag
            r.u(32)
            r.u(32)
            r.u(1)
        nal_hrd = r.u(1)
        if nal_hrd:
            _skip_hrd(r)
        vcl_hrd = r.u(1)
        if vcl_hrd:
            _skip_hrd(r)
        if nal_hrd or vcl_hrd:
            r.u(1)                                      # low_delay_hrd_flag
        r.u(1)                                          # pic_struct_present_flag
        if r.u(1):                                      # bitstream_restriction_flag
            r.u(1)
            for _ in range(4):
                r.ue()
            sps.max_num_reorder_frames = r.ue()
    except _Truncated:
        sps.complete = False
    return sps


# --------------------------------------------------------------------------------------------------------- the result
@dataclass
class Mp4Info:
    codec: str = "unknown"                              # "h264", "hevc", or the sample entry's four letters
    fourcc: str = ""
    profile: str | None = None
    profile_idc: int | None = None
    level: float | None = None                          # 3.1, 4.0 ...
    width: int = 0
    height: int = 0
    chroma_format: str | None = None                    # "4:2:0" ...
    bit_depth: int | None = None
    picture_count: int | None = None                    # stsz: the number of samples = pictures (None: a fragmented file, the index is not in the moov)
    key_frames: list = field(default_factory=list)      # stss: 1-based numbers of the key samples in stream order; EMPTY LIST and `all_key` True: every sample is one
    all_key: bool = False
    has_ctts: bool = False                              # composition offsets exist
    reordered: bool = False                             # pictures are shown in another order than they are stored (B-frames)
    leading_pictures: int = 0                           # pictures that come after a key frame in the stream but are shown before it (open GOP)
    timescale: int = 0                                  # ticks per second of the video track
    duration_ticks: int = 0
    stts: list = field(default_factory=list)            # [(sample count, ticks per sample), ...]
    color_range: str = "unknown"                        # "full", "limited", "unspecified" (the stream does not say: players treat it as limited), "unknown" (not read)
    sps: Sps | None = None
    fragmented: bool = False
    tracks: int = 0                                     # tracks of the file (all kinds)
    notes: list = field(default_factory=list)           # plain sentences about what could not be read
    sample_offsets: "array | None" = field(default=None, repr=False)    # where each sample (picture, in stream order) starts in the file; None: the index has no readable sample layout
    sample_sizes: "array | None" = field(default=None, repr=False)      # how many bytes each sample has
    shown_order: "array | None" = field(default=None, repr=False)       # reordered video only: the stream position of the picture that is shown n-th (None: the same order)
    other_tracks: list = field(default_factory=list, repr=False)        # (offsets, sizes) of the samples of every other track whose tables could be read (sound ...): see `lost_pictures`
    skipped: list = field(default_factory=list)         # plain sentences about tracks (not the video) whose sample layout was NOT read (too many samples, tables that do not fit): they cannot move `Lost.end`
    sound_gap_s: float | None = None                    # how many seconds of media time the sound or the pictures are written ahead of the other kind, at the worst place of the file
                                                        # (None: not known: no sound track, or no layout or no times for it); see `sound_is_apart`
    index_first: bool | None = None                     # the index (moov) lies in front of the pictures (mdat)
    video_chunks: int = 0                               # chunks of the pictures / of the first sound track (what the layout probe `layout_numbers` counts)
    sound_chunks: int = 0
    sound_samples: int = 0                              # samples of the first sound track whose layout was read

    def key_frame_indices(self) -> list[int]:
        """0-based stream positions of the key frames."""
        return list(range(self.picture_count or 0)) if self.all_key else [k - 1 for k in self.key_frames]

    def sample_durations(self) -> list[int]:
        """The duration of every sample in ticks (stts expanded)."""
        out: list[int] = []
        for count, delta in self.stts:
            out.extend([delta] * count)
        return out

    def duration_histogram_ms(self) -> dict:
        """{duration in ms rounded to 0.1: number of samples}"""
        if not self.timescale:
            return {}
        c: Counter = Counter()
        for count, delta in self.stts:
            c[round(delta * 1000.0 / self.timescale, 1)] += count
        return dict(sorted(c.items()))


# --------------------------------------------------------------------------------------------------------- boxes
def _children(buf: bytes, start: int, end: int):
    """(type, payload start, payload end) of the boxes between `start` and `end`."""
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack_from(">I4s", buf, pos)
        head = 8
        if size == 1:
            if pos + 16 > end:
                raise Mp4Error("A box of the video's index is cut off.")
            size, head = struct.unpack_from(">Q", buf, pos + 8)[0], 16
        elif size == 0:
            size = end - pos
        if size < head or pos + size > end:
            raise Mp4Error("A box of the video's index is damaged (its size does not fit).")
        yield typ.decode("latin-1"), pos + head, pos + size
        pos += size


def _find(buf: bytes, start: int, end: int, name: str):
    for typ, a, b in _children(buf, start, end):
        if typ == name:
            return a, b
    return None


def _read_moov(f) -> tuple[bytes, int, bool]:
    """(the payload of the moov box, how many bytes the pictures' box (mdat) says the file has: at least the length of the file, whether the index comes in front of the
    pictures). The second number is only a bound for the sample sizes of the index: a file that was cut short keeps its index, which describes the whole file, so the bound
    must not be the length of the cut file."""
    f.seek(0, 2)
    total = f.tell()
    pos, seen, found, after = 0, [], None, 0
    extent = total
    while pos + 8 <= total and after < MAX_TOP_BOXES:
        f.seek(pos)
        head = f.read(16)
        if len(head) < 8:
            break
        size, typ = struct.unpack(">I4s", head[:8])
        hsize = 8
        if size == 1:
            if len(head) < 16:
                break
            size, hsize = struct.unpack(">Q", head[8:16])[0], 16
        elif size == 0:
            size = total - pos
        if size < hsize:
            if found is not None:
                break                                           # (rubbish after the index: the index that was found stays)
            raise Mp4Error("The file is not an MP4 video (a box of the file has an impossible size).")
        seen.append(typ.decode("latin-1", "replace"))
        if typ == b"mdat":
            extent = max(extent, pos + size)
        if typ == b"moov" and found is None:
            if size - hsize > MAX_MOOV:
                raise Mp4Error("The video's index is larger than this program reads.")
            f.seek(pos + hsize)
            data = f.read(size - hsize)
            if len(data) != size - hsize:
                raise Mp4Error("The video's index is cut off (the file is incomplete).")
            found = data
        elif found is not None:
            after += 1
        pos += size
    if found is not None:
        return found, extent, "mdat" not in seen[:seen.index("moov")]
    if not seen:
        raise Mp4Error("The file is empty or not an MP4 video.")
    raise Mp4Error("The file has no video index (no 'moov' box), so it cannot be played" + (" (it may be incomplete)." if "mdat" in seen else "."))


def _full(buf: bytes, a: int) -> tuple[int, int]:
    """(version, flags) of a 'full box' payload."""
    v = struct.unpack_from(">I", buf, a)[0]
    return v >> 24, v & 0xFFFFFF


def _set_profile(info: Mp4Info, profile_idc: int, constraint_flags: int, level_idc: int) -> None:
    info.profile_idc = profile_idc
    info.level = 1.0 if level_idc == 9 else level_idc / 10.0     # level_idc 9 = level 1b
    info.profile = "Constrained Baseline" if profile_idc == 66 and constraint_flags & 0x40 else PROFILE_NAMES.get(profile_idc, f"profile {profile_idc}")


def _parse_avcc(buf: bytes, a: int, b: int, info: Mp4Info) -> None:
    if b - a < 7:
        info.notes.append("The avcC box of the video is too short to read.")
        return
    _set_profile(info, buf[a + 1], buf[a + 2], buf[a + 3])      # (the camera of the public samples writes a different profile and level here than in the SPS: the SPS wins below)
    pos = a + 6
    n_sps = buf[a + 5] & 0x1F
    if n_sps == 0:
        info.notes.append("The video has no sequence parameter set in its index, so its colour range is not known.")
        return
    if pos + 2 > b:
        return
    length = struct.unpack_from(">H", buf, pos)[0]
    nal = bytes(buf[pos + 2:pos + 2 + length])
    try:
        info.sps = parse_sps(nal)
    except Mp4Error as e:
        info.notes.append(str(e))
        return
    sps = info.sps
    _set_profile(info, sps.profile_idc, sps.constraint_flags, sps.level_idc)
    info.chroma_format, info.bit_depth = CHROMA.get(sps.chroma_format_idc), max(sps.bit_depth_luma, sps.bit_depth_chroma)
    if sps.video_full_range_flag is True:
        info.color_range = "full"
    elif sps.video_full_range_flag is False:
        info.color_range = "limited"
    elif sps.complete:
        info.color_range = "unspecified"                        # no VUI, or no video signal type in it
    else:
        info.notes.append("The video's VUI ends early: its colour range could not be read.")


def _parse_hvcc(buf: bytes, a: int, b: int, info: Mp4Info) -> None:
    if b - a < 13:
        info.notes.append("The hvcC box of the video is too short to read.")
        return
    info.profile_idc = buf[a + 1] & 0x1F
    info.profile = HEVC_PROFILES.get(info.profile_idc, f"profile {info.profile_idc}")
    info.level = buf[a + 12] / 30.0
    if b - a >= 19:                                             # (the record has its chroma format and bit depths in bytes 16 to 18)
        info.chroma_format = CHROMA.get(buf[a + 16] & 3)
        info.bit_depth = 8 + max(buf[a + 17] & 7, buf[a + 18] & 7)
    info.notes.append("The colour range of an H.265 video is not read by this program.")


def _parse_stsd(buf: bytes, a: int, b: int, info: Mp4Info) -> None:
    count = struct.unpack_from(">I", buf, a + 4)[0]
    if count < 1:
        info.notes.append("The video track has no sample description.")
        return
    for typ, ea, eb in _children(buf, a + 8, b):
        info.fourcc = typ
        info.codec = FOURCC_CODEC.get(typ, typ)
        if eb - ea >= 78:
            info.width, info.height = struct.unpack_from(">HH", buf, ea + 24)
            for ct, ca, cb in _children(buf, ea + 78, eb):
                if ct == "avcC":
                    _parse_avcc(buf, ca, cb, info)
                elif ct == "hvcC":
                    _parse_hvcc(buf, ca, cb, info)
        if info.codec not in ("h264", "hevc"):
            info.notes.append(f"The video codec '{typ}' is not one this program reads the colour range of.")
        return                                                  # the first sample description only


def _entries(buf: bytes, ba: int, bb: int, width: int, name: str, limit: int | None = None) -> int:
    """The number of entries of a table box (the count sits after the version and flags), checked BEFORE anything is built from it: the entries must lie inside the
    box, and there must not be more than `limit` (MAX_SAMPLES unless said otherwise). Raises Mp4Error."""
    n = struct.unpack_from(">I", buf, ba + 4)[0]
    if ba + 8 + width * n > bb:
        raise Mp4Error(f"The video's {name} is cut off.")
    if n > (MAX_SAMPLES if limit is None else limit):
        raise _TooMany(f"The video's {name} has {n:,} entries, more than this program reads.")
    return n


def _u32_table(buf: bytes, start: int, count: int) -> array:
    """`count` big-endian 32-bit numbers from `buf` as an array of 64-bit numbers (no list of Python numbers in between)."""
    small = array("I")
    small.frombytes(buf[start:start + 4 * count])
    if small.itemsize != 4:                                     # (an unusual platform: slow and plain)
        return array("Q", struct.unpack_from(f">{count}I", buf, start))
    if struct.pack("=I", 1) == b"\x01\x00\x00\x00":
        small.byteswap()
    return array("Q", small)


def _sample_sizes(buf: bytes, ba: int, bb: int, extent: int, limit: int | None = None) -> array:
    """The sizes of the samples of an stsz box. Checked before anything is allocated: the count against `limit` (MAX_SAMPLES unless said otherwise), a table against the box
    that holds it, a constant size (the box has no table: every sample is that big) against `extent`, the number of bytes the file has or says it has. Raises Mp4Error."""
    size, count = struct.unpack_from(">II", buf, ba + 4)
    if count > (MAX_SAMPLES if limit is None else limit):
        raise _TooMany(f"The video's sample size table (stsz) has {count:,} samples, more than this program reads.")
    if size == 0:
        if ba + 12 + 4 * count > bb:
            raise Mp4Error("The video's sample sizes (stsz) are cut off.")
        return _u32_table(buf, ba + 12, count)
    if count * size > extent:
        raise Mp4Error("The video's sample sizes (stsz) add up to more bytes than the file has.")
    return array("Q", [size]) * count


def _parse_stbl(buf: bytes, a: int, b: int, info: Mp4Info, extent: int):
    """Read the sample tables of the video track into `info`. Returns what `_chunk_spans` needs to tell where its chunks lie in time, (stsc, chunk offsets, number of samples), or None."""
    ctts: list = []
    has_stss = False
    sizes: array | None = None
    stsc: list | None = None
    chunks: array | None = None
    for typ, ba, bb in _children(buf, a, b):
        if typ == "stsd":
            _parse_stsd(buf, ba, bb, info)
        elif typ == "stts":
            n = _entries(buf, ba, bb, 8, "time table (stts)")
            info.stts = list(struct.iter_unpack(">II", buf[ba + 8:ba + 8 + 8 * n]))
        elif typ == "ctts":
            n = _entries(buf, ba, bb, 8, "composition offsets (ctts)")
            ctts = list(struct.iter_unpack(">Ii", buf[ba + 8:ba + 8 + 8 * n]))      # offsets are read as signed in both versions: writers that need negative ones use either
            info.has_ctts = True
        elif typ == "stsz":
            sizes = _sample_sizes(buf, ba, bb, extent)
            info.picture_count = len(sizes)
        elif typ == "stz2":
            count = struct.unpack_from(">I", buf, ba + 8)[0]
            if count > MAX_SAMPLES:
                raise _TooMany(f"The video's sample size table (stz2) has {count:,} samples, more than this program reads.")
            info.picture_count = count
            sizes = _compact_sizes(buf, ba, bb, count)
        elif typ == "stsc":
            n = _entries(buf, ba, bb, 12, "sample-to-chunk table (stsc)")
            stsc = list(struct.iter_unpack(">III", buf[ba + 8:ba + 8 + 12 * n]))
        elif typ in ("stco", "co64"):
            n = _entries(buf, ba, bb, 4 if typ == "stco" else 8, f"chunk offsets ({typ})")
            chunks = _offset_table(buf, ba + 8, n, typ)
        elif typ == "stss":
            n = _entries(buf, ba, bb, 4, "key frame table (stss)")
            info.key_frames = list(struct.unpack_from(f">{n}I", buf, ba + 8))
            has_stss = True
    info.all_key = not has_stss and bool(info.picture_count)        # no stss box: every sample is a sync sample
    _order(info, ctts)
    if sizes is not None and stsc is not None and chunks is not None:
        offsets = _layout(sizes, stsc, chunks)
        if isinstance(offsets, str):
            info.notes.append(offsets)
        else:
            info.sample_offsets, info.sample_sizes = offsets, sizes
            return stsc, chunks, len(sizes)
    return None


def _offset_table(buf: bytes, start: int, n: int, typ: str) -> array:
    """The chunk offsets of an stco (32 bits each) or co64 (64 bits each) box."""
    if typ == "stco":
        return _u32_table(buf, start, n)
    return array("Q", struct.unpack_from(f">{n}Q", buf, start))


def _compact_sizes(buf: bytes, a: int, b: int, count: int):
    """The sizes of a compact sample size box (stz2: 4, 8 or 16 bits each), or None when the box is not readable."""
    field_size = buf[a + 7]
    if field_size not in (4, 8, 16) or a + 12 + (count * field_size + 7) // 8 > b:
        return None
    raw = buf[a + 12:b]
    if field_size == 16:
        return array("Q", struct.unpack_from(f">{count}H", raw, 0))
    if field_size == 8:
        return array("Q", list(raw[:count]))
    return array("Q", [(raw[i >> 1] >> (4 if i % 2 == 0 else 0)) & 15 for i in range(count)])


def _time_of(stts: list):
    """A function k -> the decode time, in ticks, of sample k (0-based; the time after the last sample for k = the number of samples), from the time table."""
    firsts, starts, deltas = [], [], []
    k = t = 0
    for count, delta in stts:
        firsts.append(k)
        starts.append(t)
        deltas.append(delta)
        k += count
        t += count * delta
    total_k, total_t = k, t

    def at(sample: int) -> int:
        if sample >= total_k or not firsts:
            return total_t
        i = bisect.bisect_right(firsts, sample) - 1
        return starts[i] + (sample - firsts[i]) * deltas[i]
    return at


def _chunk_spans(stsc: list, chunks: array, count: int, stts: list, timescale: int):
    """[(offset of the chunk, time of its first sample in seconds, time after its last sample in seconds)] in chunk order, or None when the tables do not give it
    (no time table or time scale, a sample-to-chunk table that does not fit the chunks). Only used to see how far apart in time neighbouring chunks of two tracks lie."""
    if not timescale or not stts or not chunks or not stsc:
        return None
    at = _time_of(stts)
    out, sample = [], 0
    for i, (first, per, _desc) in enumerate(stsc):
        last = stsc[i + 1][0] - 1 if i + 1 < len(stsc) else len(chunks)
        if first < 1 or last < first - 1 or last > len(chunks):
            return None
        for c in range(first, last + 1):
            if sample >= count:
                break
            k = min(per, count - sample)
            out.append((chunks[c - 1], at(sample) / timescale, at(sample + k) / timescale))
            sample += k
    return out or None


def _layout(sizes: array, stsc: list, chunks: array) -> "array | str":
    """Where every sample lies in the file (an array of offsets, one per sample) from the sample-to-chunk table, the chunk offsets and the sample sizes. A table that
    does not add up (the chunks do not hold all the samples, or a chunk is missing) gives a plain sentence instead; nothing is guessed."""
    count = len(sizes)
    offsets = array("Q")
    for i, (first, per, _desc) in enumerate(stsc):
        last = stsc[i + 1][0] - 1 if i + 1 < len(stsc) else len(chunks)             # the chunks first..last (1-based) hold `per` samples each
        if first < 1 or last < first - 1 or last > len(chunks):
            return "The video's sample-to-chunk table does not fit its chunk offsets, so where its pictures lie in the file is not known."
        for c in range(first, last + 1):
            pos = chunks[c - 1]
            for _ in range(per):
                if len(offsets) >= count:
                    break
                offsets.append(pos)
                pos += sizes[len(offsets) - 1]
    if len(offsets) != count:
        return "The video's chunk table does not hold all of its pictures, so where they lie in the file is not known."
    return offsets


def _track_extent(buf: bytes, a: int, b: int, extent: int = 0, limit: int | None = None, timescale: int = 0, why: list | None = None):
    """(offsets, sizes, chunk spans) of every sample of a track that is not the video (its stbl is at `a`..`b`), or None when its tables cannot be read or it has more than
    `limit` samples (MAX_OTHER_SAMPLES unless said otherwise; the reason, in a plain sentence, is appended to `why`): only used to know where the first sample that is not
    completely in the file starts, and (with `timescale`, the track's ticks per second) how far its chunks are from the chunks of the pictures in time. The spans are None
    without a time scale or time table."""
    sizes = stsc = chunks = None
    stts: list = []
    cap = MAX_OTHER_SAMPLES if limit is None else limit
    try:
        for typ, ba, bb in _children(buf, a, b):
            if typ == "stsz":
                sizes = _sample_sizes(buf, ba, bb, extent, cap)
            elif typ == "stz2":
                count = struct.unpack_from(">I", buf, ba + 8)[0]
                if count > cap:
                    raise _TooMany("too many samples")
                sizes = _compact_sizes(buf, ba, bb, count)
            elif typ == "stsc":
                n = _entries(buf, ba, bb, 12, "sample-to-chunk table (stsc)", cap)
                stsc = list(struct.iter_unpack(">III", buf[ba + 8:ba + 8 + 12 * n]))
            elif typ in ("stco", "co64"):
                n = _entries(buf, ba, bb, 4 if typ == "stco" else 8, f"chunk offsets ({typ})", cap)
                chunks = _offset_table(buf, ba + 8, n, typ)
            elif typ == "stts" and timescale:
                n = _entries(buf, ba, bb, 8, "time table (stts)", cap)
                stts = list(struct.iter_unpack(">II", buf[ba + 8:ba + 8 + 8 * n]))
    except (struct.error, Mp4Error) as e:
        if why is not None:
            why.append(f"it has more samples than this program reads ({cap:,})" if isinstance(e, _TooMany) else "its tables are damaged, cut off or do not fit the file")
        return None
    if sizes is None or stsc is None or chunks is None:
        return None
    offsets = _layout(sizes, stsc, chunks)
    if isinstance(offsets, str):
        return None
    return offsets, sizes, (_chunk_spans(stsc, chunks, len(sizes), stts, timescale) if timescale else None)


def _order(info: Mp4Info, ctts: list) -> None:
    """Fill `reordered` and `leading_pictures` from the decode times (stts) and the composition offsets (ctts)."""
    n = info.picture_count or 0
    if not ctts or not n:
        return
    offsets = array("q")
    for count, off in ctts:
        offsets.extend([off] * min(count, n - len(offsets)))
        if len(offsets) >= n:
            break
    if len(offsets) < n:
        offsets.extend([offsets[-1]] * (n - len(offsets)))
    durations = array("q")
    for count, delta in info.stts:
        durations.extend([delta] * min(count, n - len(durations)))
        if len(durations) >= n:
            break
    if len(durations) < n:
        durations.extend([durations[-1] if durations else 0] * (n - len(durations)))
    dts, pts = 0, array("q")
    for i in range(n):
        pts.append(dts + offsets[i])
        dts += durations[i]
    info.reordered = any(pts[i + 1] < pts[i] for i in range(n - 1))
    if not info.reordered:
        return
    info.shown_order = array("q", sorted(range(n), key=pts.__getitem__))
    keys = info.key_frame_indices()
    bound = keys[1:] + [n]
    lead = 0
    for k, end in zip(keys, bound):
        lead += sum(1 for j in range(k + 1, min(end, n)) if pts[j] < pts[k])
    info.leading_pictures = lead


def _parse_track(buf: bytes, a: int, b: int):
    """(handler, tkhd (w, h), mdhd (timescale, duration), stbl range) of one trak, or None."""
    handler, tk, md, stbl = None, None, None, None
    for typ, ta, tb in _children(buf, a, b):
        if typ == "tkhd":
            version, _ = _full(buf, ta)
            off = 76 if version == 0 else 88
            if ta + off + 8 <= tb:
                w, h = struct.unpack_from(">II", buf, ta + off)
                tk = (w >> 16, h >> 16)
        elif typ == "mdia":
            for mt, ma, mb in _children(buf, ta, tb):
                if mt == "mdhd":
                    version, _ = _full(buf, ma)
                    md = struct.unpack_from(">II", buf, ma + 12) if version == 0 else (struct.unpack_from(">I", buf, ma + 20)[0], struct.unpack_from(">Q", buf, ma + 24)[0])
                elif mt == "hdlr":
                    handler = buf[ma + 8:ma + 12].decode("latin-1")
                elif mt == "minf":
                    s = _find(buf, ma, mb, "stbl")
                    if s:
                        stbl = s
    return handler, tk, md, stbl


def read_info(f) -> Mp4Info:
    """The facts about the first video track of an MP4 file (`f`: a seekable binary file object, read from the position 0). Raises Mp4Error, and nothing else for what is
    in the file: an index that is damaged or crafted (counts that do not fit, more samples than MAX_SAMPLES, tables that run out of memory, a number that overflows) is
    refused with a plain sentence. (Only a file object that fails, an OSError or a ValueError of a closed file, passes through.)"""
    try:
        return _read_info(f)
    except Mp4Error:
        raise
    except (MemoryError, OverflowError):
        raise Mp4Error("The video's index is too large to be read on this PC.") from None
    except (struct.error, IndexError, ZeroDivisionError, TypeError) as e:
        raise Mp4Error(f"The video's index could not be read ({e}).") from None


def _read_info(f) -> Mp4Info:
    moov, extent, index_first = _read_moov(f)
    info = Mp4Info(index_first=index_first)
    done = sound_seen = False
    first_error: Exception | None = None
    video_layout = sound_spans = None
    for typ, a, b in _children(moov, 0, len(moov)):
        if typ == "mvex":
            info.fragmented = True
        elif typ == "trak":
            info.tracks += 1
            try:
                handler, tk, md, stbl = _parse_track(moov, a, b)
            except (Mp4Error, struct.error, IndexError) as e:   # (a track whose header cannot be read must not hide the others; if it was the video, this is what is told)
                first_error = first_error or e
                continue
            if stbl is None:
                continue
            if handler == "vide" and not done:
                done = True
                if md:
                    info.timescale, info.duration_ticks = md
                if tk and tk[0] and tk[1]:
                    info.width, info.height = tk
                video_layout = _parse_stbl(moov, stbl[0], stbl[1], info, extent)
                info.video_chunks = len(video_layout[1]) if video_layout else 0
                if tk and info.width and (info.width, info.height) != tk and tk[0] != 0:
                    info.width, info.height = tk                # (the track header holds the size that is shown; the sample entry the coded size)
                continue
            # a track that is not the video (before it or after it): only where its samples lie is wanted, for `lost_pictures`; the first sound track also when its chunks lie
            first_sound = handler == "soun" and not sound_seen
            sound_seen = sound_seen or first_sound
            why: list = []
            laid = _track_extent(moov, stbl[0], stbl[1], extent, MAX_SAMPLES if first_sound else None, md[0] if (first_sound and md) else 0, why)
            if laid is None:
                if why:
                    info.skipped.append(f"Track {info.tracks} ({'the sound' if first_sound else handler or 'unknown'}) was not read: {why[0]}, so a file that is cut short may end inside "
                                        f"one of its samples without this program knowing.")
                continue
            info.other_tracks.append((laid[0], laid[1]))
            if first_sound:
                sound_spans = laid[2]
                info.sound_samples, info.sound_chunks = len(laid[1]), len(sound_spans or ())
    if not done:
        raise first_error or Mp4Error("The file has no video track.")
    if info.fragmented and not info.picture_count:
        info.picture_count = None
        info.notes.append("The video is fragmented: the number of its pictures is not in its index.")
    if info.sps is not None and info.sps.width and (info.sps.width, info.sps.height) != (info.width, info.height):
        info.notes.append(f"The picture size in the video's index ({info.width}x{info.height}) differs from the one in its sequence parameter set ({info.sps.width}x{info.sps.height}).")
    if info.sps is not None and info.sps.width:
        info.width, info.height = info.sps.width, info.sps.height   # the coded and cropped size of the pictures: what the decoder delivers
    if video_layout is not None and sound_spans:                    # (where the chunks of the pictures lie in time is only worked out when there is sound to compare them with)
        info.sound_gap_s = _interleave_gap(_chunk_spans(*video_layout, info.stts, info.timescale), sound_spans)
    return info


def _interleave_gap(video_spans, sound_spans) -> float | None:
    """How far, at the worst place of the file, one kind (pictures or sound) is written AHEAD of the other in media time, in seconds; None when that is not known (one of
    the two has no chunk times). The chunks of both are walked in file order. After each chunk the media time that its kind has reached (the end of the chunk) is compared
    with what the other kind had reached (where it starts, before its first chunk); a kind that has no chunk left in the file is not compared, so that a sound track that
    ends early or starts late is not mistaken for a gap. A file in which the two alternate chunk by chunk has a gap of about one chunk; a file that holds all its pictures
    first and its sound after them (or the other way round) has a gap as long as the recording."""
    if not video_spans or not sound_spans:
        return None
    events = sorted([(off, 0, t1) for off, _t0, t1 in video_spans] + [(off, 1, t1) for off, _t0, t1 in sound_spans])
    left = [len(video_spans), len(sound_spans)]
    reached = [min(t0 for _o, t0, _t1 in video_spans), min(t0 for _o, t0, _t1 in sound_spans)]
    worst = 0.0
    for _off, kind, t1 in events:
        left[kind] -= 1
        reached[kind] = max(reached[kind], t1)
        if left[1 - kind] > 0:
            worst = max(worst, reached[kind] - reached[1 - kind])
    return worst


def sound_is_apart(info: Mp4Info | None) -> bool:
    """True only when the file is KNOWN to store its sound in a block apart from its pictures: the gap (`info.sound_gap_s`) is more than INTERLEAVE_MAX_S. A file whose
    chunk times are not known is not called apart (nothing is refused that cannot be read)."""
    return info is not None and info.sound_gap_s is not None and info.sound_gap_s > INTERLEAVE_MAX_S


# --------------------------------------------------------------------------------------------------------- a video that was cut short
CUT_SHORT = "the video file ends here: it was cut short"


@dataclass
class Lost:
    """Which pictures of a video that is cut short can never be shown, found from the index alone (no picture is decoded). `lost[n]` is 1 for picture n (its number in
    the shown order, which is its row in the frame table) when it cannot be decoded from the bytes that exist."""
    length: int                                         # the bytes of the video that exist
    lost: bytearray                                     # one byte per picture: 1 = cannot be shown
    count: int = 0                                      # how many pictures cannot be shown
    first: int | None = None                            # the lowest number among them
    samples_lost: int = 0                               # samples (of any track) whose bytes are not all in the file (the ones that `ignored` does not count)
    end: int | None = None                              # where the part that is complete ends: the start of the first sample of any track that is not completely in the file
                                                        # (None: the video is whole). A reader that stops here sees the end of a video, never half a sample.
    ignored: int = 0                                    # samples that claim more bytes than the file has although a whole sample lies AFTER them in the file: a cut takes away the end
                                                        # of a file and nothing else, so the index is wrong about them (a damaged sample size, offset or chunk table), they are not a cut
    whole: int = 0                                      # samples (of any track) that are completely inside the file

    @property
    def is_cut(self) -> bool:
        """True when the file really ends short: a sample straddles its end or begins right at it (`end` is not beyond `length`), or nothing of it is whole (it ends before the first
        sample begins). A missing sample that starts beyond the end of a file with whole samples is the index lying about the sizes in front of it, not a cut."""
        return self.end is not None and (self.end <= self.length or self.whole == 0)

    def is_lost(self, picture: int) -> bool:
        return 0 <= picture < len(self.lost) and self.lost[picture] == 1

    @property
    def pictures(self) -> int:
        return len(self.lost)

    @property
    def intact(self) -> int:
        return len(self.lost) - self.count

    @property
    def last_intact(self) -> int | None:
        """The highest picture number that can be shown (None when none can)."""
        for n in range(len(self.lost) - 1, -1, -1):
            if self.lost[n] == 0:
                return n
        return None


def lost_pictures(info: Mp4Info | None, length: int) -> Lost | None:
    """The pictures that cannot be shown because their bytes (or the bytes of a picture that they need) lie beyond the first `length` bytes of the video; None when the
    index does not say where the pictures lie (no sample layout: `info` is None, or its tables do not give one). A video that is whole gives a `Lost` with `count` 0 and
    `end` None. So does a fragmented file: its index holds no pictures (its sample tables are empty), so a `Lost` of no pictures at all comes back, not None; nothing can be
    said about a fragmented file that is cut.

    A CUT TAKES AWAY THE END OF THE FILE AND NOTHING ELSE. A sample that is not completely inside the first `length` bytes counts as cut only when no sample of any track that
    is completely inside them starts after it; if one does, the index is wrong about that sample (a damaged size, say, one bad sound sample size in a whole file) and the
    sample is left out of everything below and counted in `Lost.ignored`: it hides no picture. (The last sample of the file with a size that is too big cannot be told from a
    cut, and a bad size in the part that was cut away does not matter.) A bad size also moves the samples that come after it in the same chunk (their places are worked out from
    the sizes), possibly beyond the end of the file: they then count as missing, and `Lost.end` lies beyond `length`. That is no cut either (`Lost.is_cut` is False): a cut leaves a
    sample that straddles the end of the file, or one that begins right at it.

    `end` is the start of the first sample of ANY track (pictures and sound) that is cut. A picture counts as present when its sample ends at or before `end`, so the pictures
    and the reader that stops at `end` cannot disagree. The result is CONSERVATIVE: a picture is lost when its own sample is
    not present, or when any sample from the key frame that starts its group of pictures up to it, in stream order, is not present (the decoder needs them in that order,
    so B-frames are covered: a B-frame stored after the picture it follows needs only what comes before it in the stream); in a video with an open GOP (pictures shown before
    the key frame they follow) also every sample of the group before. A picture whose samples are all present is NOT promised to be shown by every decoder. The lost pictures
    are not always the last ones: with B-frames a picture that is shown before a lost one may be lost while a later one is not."""
    if info is None or info.sample_offsets is None or info.sample_sizes is None:
        return None
    n = len(info.sample_offsets)
    offsets, sizes = info.sample_offsets, info.sample_sizes
    tracks = [(offsets, sizes)] + [(t[0], t[1]) for t in info.other_tracks]
    last_whole = max((o[i] for o, s in tracks for i in range(len(o)) if o[i] + s[i] <= length), default=-1)        # where the last sample that is completely there starts
    liar = [bytearray(1 if o[i] + s[i] > length and o[i] < last_whole else 0 for i in range(len(o))) for o, s in tracks]
    ignored = sum(sum(flags) for flags in liar)
    whole = sum(1 for o, s in tracks for i in range(len(o)) if o[i] + s[i] <= length)
    starts = [o[i] for (o, s), flags in zip(tracks, liar) for i in range(len(o)) if o[i] + s[i] > length and not flags[i]]
    if not starts:
        return Lost(length=length, lost=bytearray(n), ignored=ignored, whole=whole)
    samples_lost = len(starts)
    end = min(starts)
    present = bytearray(1 if (offsets[i] + sizes[i] <= end or liar[0][i]) else 0 for i in range(n))
    keys = info.key_frame_indices()
    if not keys or keys[0] != 0:
        keys = [0] + keys                               # (a stream that does not start with a key sample: the first group starts at the first sample)
    ends = keys[1:] + [n]
    decodable = bytearray(n)
    previous_whole = True
    for k, stop in zip(keys, ends):
        run = previous_whole if info.leading_pictures else True
        for s in range(k, min(stop, n)):
            run = run and bool(present[s])
            decodable[s] = 1 if run else 0
        previous_whole = bool(all(present[k:stop]))
    if info.shown_order is not None:
        lost = bytearray(1 - decodable[s] for s in info.shown_order)
    else:
        lost = bytearray(1 - d for d in decodable)
    count = sum(lost)
    first = lost.find(1) if count else -1
    return Lost(length=length, lost=lost, count=count, first=first if first >= 0 else None, samples_lost=samples_lost, end=end, ignored=ignored, whole=whole)


# --------------------------------------------------------------------------------------------------------- what to do about it
@dataclass
class Advice:
    software: list = field(default_factory=list)        # reasons that hardware decoding must not be used for this video
    picture_risk: list = field(default_factory=list)    # the part of those reasons where hardware decoding can show a WRONG PICTURE (not only wrong colours)
    warnings: list = field(default_factory=list)        # things to show the user, the player goes on
    errors: list = field(default_factory=list)          # the video cannot be played with this frame table: plain sentences

    @property
    def needs_software(self) -> bool:
        return bool(self.software)


def decoding_advice(info: Mp4Info | None, table_rows: int | None = None, read_error: str | None = None) -> Advice:
    """The player's rules, from the facts of `info` (None if the index could not be read: then `read_error` says why) and the length of the frame table."""
    adv = Advice()
    if info is None:
        adv.software.append("the video's index could not be read, so its colour range is not known")
        adv.warnings.append(f"The video's index could not be read ({read_error or 'unknown reason'}): the number of pictures, the colour range and B-frames are not checked, "
                            f"and software decoding is used.")
        return adv
    if table_rows is not None and info.picture_count is not None and table_rows > info.picture_count:
        adv.errors.append(f"The frame table has {table_rows} rows but the video has {info.picture_count} pictures.")
    if info.bit_depth is not None and info.bit_depth > 8:
        adv.errors.append(BIT_DEPTH_REFUSED.format(bits=info.bit_depth))
    if info.color_range == "full":
        adv.software.append("the video is full range (video_full_range_flag = 1): hardware decoding gets its colours wrong")
    elif info.color_range == "unknown":
        adv.software.append("the colour range of the video is not known")
    if info.leading_pictures:
        reason = (f"{info.leading_pictures} pictures of the video are shown before the key frame they follow (an open GOP with B-frames): hardware decoding "
                  f"can show a wrong picture under the right number there")
        adv.software.append(reason)
        adv.picture_risk.append(reason)
    if info.reordered:
        adv.warnings.append("This video stores its pictures out of order (B-frames). Qt Multimedia may not deliver some pictures of such a video: a picture that "
                            "cannot be shown is reported as unavailable and the picture before it stays on the screen.")
    if info.codec not in ("h264", "hevc"):
        adv.warnings.append(f"The video codec is '{info.fourcc or info.codec}', not H.264: it has not been tested with this player.")
    for note in info.notes:
        adv.warnings.append(note)
    return adv


# --------------------------------------------------------------------------------------------------------- a probe: how is this file laid out? (numbers only)
def layout_numbers(info: Mp4Info) -> dict:
    """What a file's layout is, as NUMBERS and yes / no answers only (no names, no paths): whether the index lies in front of the pictures, how many pictures, chunks and sound
    samples the index lists, how far apart in time the sound and the pictures are written at the worst place (`sound_gap_s`, None when not known) and whether that is
    `INTERLEAVE_MAX_S` or more ("sound_apart"), the bit depth, whether the file is fragmented, how many tracks there are and how many were not laid out. It is what to look at
    before trusting the handling of a file that is cut short: `python -m gazewake_qt.mp4_info FILE.mp4` (or a zip that holds an mp4) prints it, with the standard library only."""
    return {"index_first": info.index_first, "pictures": info.picture_count, "picture_chunks": info.video_chunks, "sound_samples": info.sound_samples, "sound_chunks": info.sound_chunks,
            "sound_gap_s": None if info.sound_gap_s is None else round(info.sound_gap_s, 3), "sound_apart": sound_is_apart(info), "bit_depth": info.bit_depth, "fragmented": info.fragmented,
            "tracks": info.tracks, "tracks_not_laid_out": len(info.skipped), "key_frames": len(info.key_frames) if not info.all_key else info.picture_count, "reordered": info.reordered}


def main(argv: list | None = None) -> int:
    """Print `layout_numbers` of an mp4 file, or of the first mp4 member of a zip that stores it. Exit code 0, or 2 when the file cannot be read (a plain sentence is printed)."""
    import sys
    import zipfile
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m gazewake_qt.mp4_info FILE.mp4 | FILE.zip")
        return 2
    from gazewake import localpath
    if localpath.is_network_path(args[0]):                                  # judged from the text, before anything is asked of the disk
        print("The file is on a network, so it was not opened. Copy it to a drive in this PC and open that copy.")
        return 2
    try:
        if args[0].lower().endswith(".zip"):
            from gazewake import zipmember
            from gazewake_qt.player import open_source                      # (reads the stored member in place; no Qt, no PyAV needed)
            with zipfile.ZipFile(args[0]) as z:
                names = [i.filename for i in z.infolist() if i.filename.lower().endswith(".mp4")]
            if not names:
                print("The zip holds no mp4 file.")
                return 2
            f = open_source(zipmember.locate_stored(args[0], names[0]))
        else:
            f = open(args[0], "rb")
        try:
            info = read_info(f)
        finally:
            f.close()
    except Exception as e:                                                  # noqa: BLE001 - a probe: whatever is wrong with the file is said in one sentence
        why = str(e).strip() or type(e).__name__
        print(f"The file cannot be read: {why}" + ("" if why.endswith(".") else "."))
        return 2
    for key, value in layout_numbers(info).items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
