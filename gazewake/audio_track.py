"""Read the SOUND TRACK of the scene video straight from the export zip, without unpacking it, and hand it out in short pieces for the browser to decode.

The clap search (part 1) needs the sound of the scene video in the browser, but only a few minutes at a time and never as a copy on disk. The video is
an MP4 that is stored uncompressed in the zip (gazewake/zipmember.py), so its bytes can be read with plain byte ranges. This module does what a player
does with the sound track and nothing more:
  * it reads the index of the MP4 (the `moov` box) once and builds a small table: where every AAC "access unit" (one frame, 1024 samples) lies in the
    file, how big it is and when it starts (`open_index`, cached, at most MAX_CACHED recordings, about 12 bytes per frame);
  * `AudioIndex.plan(from_ms, to_ms)` says which frames cover a stretch of the recording clock (plus PREROLL_AU frames before it, so that a decoder that
    starts in the middle has the overlap it needs) and how many bytes that is;
  * `AudioIndex.adts(first_au, n_au)` returns those frames as an ADTS stream (a 7-byte header in front of every frame): the form in which a browser's
    `decodeAudioData` accepts raw AAC. The payload bytes are copied unchanged. Nothing is decoded, played, converted or stored here.
No sound sample is ever looked at: only sizes, offsets and times. Standard library only.

WHAT IS SUPPORTED (anything else is a plain refusal, `AudioUnavailable` with a `code`): one sound track of AAC-LC ("mp4a" with an esds box), 1 or 2
channels, a table sample rate, 1024 samples per frame, a classic MP4 (not fragmented) with stsz, stsc, stco/co64 and stts, and an edit list that is absent
or that has at most ONE non-empty edit at speed 1 (any number of empty edits in front of it).

HOSTILE FILES. The recording is opened from an export that the person was given, so a file may be built to cost memory: a table of millions of entries in a few tens of MB.
The counts are therefore checked BEFORE a table is decoded: more time-table entries than frames, more chunks than frames, more chunk-table entries than chunks, an
edit list of more than MAX_EDIT_ENTRIES, more than MAX_TRAKS tracks are all a plain refusal 'damaged'; of the sample descriptions only the first two are looked at, and of
the boxes of the sample table only those that are read are kept. A refusal that is a fact about the file is cached as its sentence and code only (never as an exception
object: its traceback would keep the whole index box alive until the entry is evicted).

THE TIMELINE (the part that is easy to get wrong; `Timeline` below is the one place that does the arithmetic, with exact fractions):
  recording clock (ms since the first picture)  =  1000 * ( (E - V) / movie_timescale  +  (media_time_of_the_sound - P) / audio_timescale )
where  E = the empty edits in front of the sound's edit (movie timescale; 0 without an edit list),  P = the media time at which that edit starts (audio
timescale; 0 without an edit list),  V = the empty edits in front of the PICTURE track (movie timescale; 0 if none: the first picture is then at 0).
This is the model a player uses (ISO 14496-12, edit lists): the empty edit delays the sound, the media time P cuts away what comes before it (typically
the encoder's priming). The mapping of the PICTURE is assumed to be "the first picture is at recording time 0", as docs/NEON_FORMAT.md says.
`start_ms` of a plan is the recording-clock time of the FIRST DECODED SAMPLE of its first frame, with no codec delay assumed, and `end_ms` the time at which
its last frame ends. A decoder that returns 1024 samples per frame in order puts sample n of the decoded piece at `start_ms + n * ms_per_sample`, where
ms_per_sample = (end_ms - start_ms) / (n_au * 1024): for a file whose frames are exactly 1024 samples long this is 1000 / sample_rate, and for a file whose
time stamps run a little faster or slower than its sample count (a clip of a browser's recorder: 0.08 %, i.e. 90 ms in 2 minutes) the mapping is stretched
to fit both ends of the piece. `stretch` = ms_per_sample * sample_rate / 1000 is the same thing without a unit (1.0 for even frames): any time that a caller
works out as 1000 * n / sample_rate (the time of block i of an envelope, say) is multiplied by it. `drift_ms` is how far a frame start of the piece can then be from that straight line (a dropped frame shows here).
Whether the browser's decoder returns exactly those samples for a bare ADTS stream is checked by the browser self-test (the whole-file decode of the same
bytes must agree within 10 ms); how the recording app time-stamped the sound against the picture is NOT known and not measured here
(tools/inspect_neon_zip.py --audio prints the numbers).
"""
from __future__ import annotations

import bisect
import itertools
import math
import os
import struct
import threading
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction

from . import mp4probe, zipmember

SAMPLES_PER_AU = 1024                       # one AAC-LC frame
PREROLL_AU = 2                              # frames sent in front of a window so that the decoder is primed (its output is ignored by the caller)
MAX_REQUEST_S = 300                         # a request asks for at most this many seconds (inclusive) ...
MAX_REQUEST_BYTES = 8_000_000               # ... and the ADTS bytes actually served, headers included, are at most this many (8 MB; the repo counts MB as 10**6)
MAX_CACHED = 6                              # recordings whose index is kept in memory at the same time
MAX_AUDIO_UNITS = 3_000_000                 # frames in one recording that are indexed (about 17 hours at 48 kHz)
MAX_AU_BYTES = 8184                         # the ADTS frame length has 13 bits (8191) and the header takes 7
ADTS_HEADER_BYTES = 7
SAMPLE_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)    # MPEG-4 sampling_frequency_index 0..12
MAX_EDIT_ENTRIES = 64                       # an edit list of an ordinary recording has one to three entries; a longer one is refused before it is read
MAX_TRAKS = 64                              # so is a movie box with more tracks than this
TIMING_TOLERANCE = 0.02                     # the mean frame length may differ this much (relative) from 1024 samples
DRIFT_LIMIT_MS = 2.0                        # a stretch whose frame starts are more than this far from the straight line start..end is flagged (Plan.timing_gap)
_OBJECT_NAMES = {1: "AAC Main", 2: "AAC-LC", 3: "AAC SSR", 4: "AAC LTP", 5: "HE-AAC (SBR)", 6: "AAC scalable", 17: "ER AAC LC", 22: "ER BSAC", 23: "ER AAC LD",
                 29: "HE-AAC v2 (PS)"}

_TC32 = "I" if array("I").itemsize == 4 else "L"                # an array type code whose items are 4 bytes
_LITTLE = struct.pack("=H", 1) == b"\x01\x00"


# ====================================================================================================================================
# refusals: one plain sentence and a short code; the sentences hold no path, recording id or other identifier
# ====================================================================================================================================
class AudioError(Exception):
    """Base of both refusals. `str(e)` is one plain sentence (at most 400 characters); `e.code` is a short snake_case word."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message = message
        self.code = code


class AudioUnavailable(AudioError):
    """The sound of this recording cannot be used (no sound track, a kind of coding or layout that is not read, a damaged index, the file cannot be read).
    Codes: no_audio, several_audio, unsupported_codec, he_aac, unsupported_aac, unsupported_timing, several_edits, edit_rate, fragmented, damaged, too_large, unreadable."""

    def __init__(self, message: str, code: str, cacheable: bool = True):
        super().__init__(message, code)
        self.cacheable = cacheable             # False: a failure of the moment (the file could not be read) that must not be remembered


class AudioRequestError(AudioError):
    """The request is wrong as it stands (a window that is not a window, too long, too many bytes, frames that do not exist). The recording itself is fine.
    Codes: bad_window, window_too_long, too_many_bytes, bad_range."""


_MESSAGES = {
    "no_audio": "This recording has no sound track that GazeWake can use.",
    "several_audio": "This recording has more than one sound track, and GazeWake cannot tell which one belongs to the picture.",
    "he_aac": "The sound of this recording uses a kind of AAC (HE-AAC) that GazeWake cannot read. Only the ordinary kind (AAC-LC) can be read.",
    "unsupported_aac": "The sound of this recording is AAC of a kind that GazeWake cannot read. Only the ordinary kind (AAC-LC, one or two channels) can be read.",
    "unsupported_timing": "The time table of the sound track does not look like ordinary AAC (1024 samples per frame), so GazeWake cannot place the sound on the video's timeline.",
    "several_edits": "The sound track of this recording is cut into several parts in its time table, so GazeWake cannot tell where the sound belongs on the video's timeline.",
    "edit_rate": "The time table of the sound track plays it at a changed speed, so GazeWake cannot tell where the sound belongs on the video's timeline.",
    "fragmented": "The video file of this recording is stored in many small fragments, a layout whose sound GazeWake cannot read.",
    "damaged": "The index of the sound track in this recording is damaged or incomplete, so its sound cannot be read.",
    "too_large": "The sound track of this recording is longer than GazeWake can index.",
    "unreadable": "The sound track could not be read from the recording file.",
}


def _refusal(code: str, message: str | None = None, cacheable: bool = True) -> AudioUnavailable:
    return AudioUnavailable(message or _MESSAGES[code], code, cacheable)


def _fourcc_text(raw: bytes) -> str:
    """The four characters of a sample entry type for a sentence: letters, digits and a few signs only (it is text from the file)."""
    return "".join(chr(b) if (48 <= b <= 57 or 65 <= b <= 90 or 97 <= b <= 122 or b in b"-_ .") else "?" for b in raw[:4])


# ====================================================================================================================================
# the timeline: audio media time <-> recording clock
# ====================================================================================================================================
@dataclass(frozen=True)
class Timeline:
    """recording ms = 1000 * ((lead_in_units - video_lead_in_units) / movie_timescale + (media - media_time) / media_timescale), exactly (fractions).

    media_timescale: ticks per second of the sound track (mdhd); movie_timescale: of the movie (mvhd), the unit of edit-list durations;
    media_time: P, the media time at which the single non-empty edit starts (0 without an edit list); lead_in_units: E, the empty edits in front of it;
    video_lead_in_units: V, the empty edits in front of the picture track (the first picture appears V after movie time 0)."""
    media_timescale: int
    movie_timescale: int = 1000
    media_time: int = 0
    lead_in_units: int = 0
    video_lead_in_units: int = 0

    @property
    def lead_s(self) -> Fraction:
        """Seconds by which media time P is later than the first picture (E - V, in seconds)."""
        if self.movie_timescale <= 0:
            return Fraction(0)
        return Fraction(self.lead_in_units - self.video_lead_in_units, self.movie_timescale)

    def exact_ms_at_media(self, media: int | Fraction) -> Fraction:
        return 1000 * (self.lead_s + Fraction(media - self.media_time, self.media_timescale))

    def ms_at_media(self, media: int | Fraction) -> float:
        """Recording-clock milliseconds at a media time (in audio timescale units). Negative before the first picture."""
        return float(self.exact_ms_at_media(media))

    def media_at_ms(self, ms: float | int | Fraction) -> Fraction:
        """The media time (audio timescale units, a fraction) that plays at a recording-clock time."""
        return self.media_time + (Fraction(ms) / 1000 - self.lead_s) * self.media_timescale

    @staticmethod
    def from_edits(media_timescale: int, movie_timescale: int, edits, video_edits=None) -> "Timeline":
        """`edits` and `video_edits`: lists of (segment_duration in movie units, media_time in media units or -1 for an empty edit, media_rate as a number), or None.
        Several empty edits in front are added up. More than one non-empty edit -> AudioUnavailable('several_edits'); a speed other than 1 -> 'edit_rate'."""
        lead, media_time, seen = 0, 0, False
        for seg, mt, rate in (edits or []):
            if mt == -1:
                if not seen:
                    lead += seg                                    # an empty edit after the content only pads the end
                continue
            if mt < 0 or seg < 0:
                raise _refusal("damaged")
            if seen:
                raise _refusal("several_edits")
            if rate != 1:
                raise _refusal("edit_rate")
            seen, media_time = True, mt
        if edits and not seen:
            raise _refusal("damaged")                              # an edit list that shows nothing
        video_lead = leading_empty_units(video_edits)
        if (lead or video_lead) and movie_timescale <= 0:
            raise _refusal("damaged")
        return Timeline(media_timescale, movie_timescale, media_time, lead, video_lead)


def leading_empty_units(edits) -> int:
    """The empty edits at the start of an edit list added up (movie timescale units): how long the track's first content is delayed. 0 without an edit list."""
    total = 0
    for seg, mt, _rate in (edits or []):
        if mt != -1:
            break
        total += seg
    return total


# ====================================================================================================================================
# ADTS
# ====================================================================================================================================
def adts_header(object_type: int, freq_index: int, channel_config: int, payload_len: int) -> bytes:
    """The 7-byte ADTS header (MPEG-4, no CRC) of one raw AAC frame of `payload_len` bytes (ISO 14496-3, 1.A.2.2):
    syncword 0xFFF (12 bits), ID 0 (1), layer 0 (2), protection_absent 1 (1), profile = object type - 1 (2), sampling_frequency_index (4), private 0 (1),
    channel_configuration (3), original/copy 0, home 0, copyright id bit 0, copyright id start 0 (1 each), frame length = 7 + payload (13), buffer
    fullness 0x7FF (11, "variable bit rate"), number of raw data blocks minus one = 0 (2)."""
    return _adts_maker(object_type, freq_index, channel_config)(payload_len)


def _adts_maker(object_type: int, freq_index: int, channel_config: int):
    """A function payload_len -> the 7-byte header, with everything but the frame length worked out once."""
    v = 0xFFF
    for value, width in ((0, 1), (0, 2), (1, 1), (object_type - 1, 2), (freq_index, 4), (0, 1), (channel_config, 3), (0, 4)):
        v = (v << width) | value
    base = v << 26                                                   # room for frame length (13), fullness (11) and blocks (2)
    tail = (0x7FF << 2)

    def make(payload_len: int) -> bytes:
        frame = ADTS_HEADER_BYTES + payload_len
        if not 0 <= payload_len <= MAX_AU_BYTES:
            raise ValueError("an AAC frame this long does not fit an ADTS header")
        return (base | (frame << 13) | tail).to_bytes(ADTS_HEADER_BYTES, "big")
    return make


def parse_adts(data: bytes) -> list[dict]:
    """Split an ADTS stream frame by frame. Each item: offset, profile (object type - 1), freq_index, channel_config, frame_length, payload_offset, payload_len.
    ValueError if a header is wrong or bytes are left over (so a caller can assert 'no leftover bytes')."""
    out, pos, n = [], 0, len(data)
    while pos < n:
        if n - pos < ADTS_HEADER_BYTES:
            raise ValueError("bytes left over after the last frame")
        v = int.from_bytes(data[pos:pos + ADTS_HEADER_BYTES], "big")
        if (v >> 44) != 0xFFF or ((v >> 41) & 0x3) != 0:
            raise ValueError("not an ADTS header")
        frame = (v >> 13) & 0x1FFF
        if frame < ADTS_HEADER_BYTES or pos + frame > n:
            raise ValueError("a frame runs past the end")
        out.append({"offset": pos, "profile": (v >> 38) & 0x3, "freq_index": (v >> 34) & 0xF, "channel_config": (v >> 30) & 0x7, "frame_length": frame,
                    "payload_offset": pos + ADTS_HEADER_BYTES, "payload_len": frame - ADTS_HEADER_BYTES, "protection_absent": (v >> 40) & 1})
        pos += frame
    return out


# ====================================================================================================================================
# AudioSpecificConfig and esds
# ====================================================================================================================================
class _Bits:
    def __init__(self, data: bytes):
        self.value = int.from_bytes(data, "big")
        self.n = len(data) * 8
        self.pos = 0

    def left(self) -> int:
        return self.n - self.pos

    def read(self, k: int) -> int:
        if k > self.left():
            raise ValueError("the AudioSpecificConfig ends too soon")
        v = (self.value >> (self.n - self.pos - k)) & ((1 << k) - 1)
        self.pos += k
        return v


def parse_audio_specific_config(data: bytes) -> dict:
    """ISO 14496-3, 1.6.2.1. Returns object_type (the first one: 5 or 29 mean explicit HE-AAC), core_object_type, freq_index, sample_rate (None if explicit
    or reserved), channel_config, frame_length_flag, depends_on_core_coder, he_aac (explicit SBR/PS signalling, in front or as a sync extension after the
    core config). ValueError if the bytes are too short for the core fields."""
    r = _Bits(data)

    def audio_object_type() -> int:
        v = r.read(5)
        return 32 + r.read(6) if v == 31 else v
    first = audio_object_type()
    freq_index = r.read(4)
    explicit_rate = r.read(24) if freq_index == 15 else None
    channel_config = r.read(4)
    he, core = first in (5, 29), first
    if he:
        if r.read(4) == 15:
            r.read(24)
        core = audio_object_type()
        if core == 22:
            r.read(4)
    out = {"object_type": first, "core_object_type": core, "freq_index": freq_index, "channel_config": channel_config, "frame_length_flag": None,
           "depends_on_core_coder": None, "he_aac": he, "sample_rate": explicit_rate if freq_index == 15 else (SAMPLE_RATES[freq_index] if freq_index < len(SAMPLE_RATES) else None)}
    if core in (1, 2, 3, 4, 6, 7, 17, 19, 20, 21, 22, 23):
        out["frame_length_flag"] = r.read(1)
        out["depends_on_core_coder"] = r.read(1)
        if out["depends_on_core_coder"]:
            r.read(14)
        r.read(1)                                                    # extensionFlag
    if not he and r.left() >= 16:                                    # backward compatible explicit signalling: sync extension 0x2b7 after the core config
        try:
            if r.read(11) == 0x2B7:
                ext = audio_object_type()
                if ext == 5:
                    if r.read(1):
                        out["he_aac"] = True
                    if r.left() >= 12 and r.read(11) == 0x548 and r.read(1):
                        out["he_aac"] = True                         # parametric stereo
        except ValueError:
            pass
    return out


def _descriptor(buf: bytes, p: int, end: int) -> tuple[int, int, int]:
    """(tag, payload start, payload end) of an MPEG-4 systems descriptor: a tag byte, then a length of 1 to 4 bytes of 7 bits with a continuation bit."""
    tag = buf[p]
    p += 1
    size = 0
    for _ in range(4):
        b = buf[p]
        p += 1
        size = (size << 7) | (b & 0x7F)
        if not b & 0x80:
            break
    return tag, p, min(p + size, end)


def _parse_esds(buf: bytes, p: int, e: int) -> tuple[int | None, bytes | None]:
    """(objectTypeIndication, AudioSpecificConfig bytes) of an esds box whose payload is buf[p:e]."""
    q = p + 4                                                        # version and flags
    tag, q, end = _descriptor(buf, q, e)
    if tag != 0x03:
        raise ValueError("no ES descriptor")
    q += 2                                                           # ES_ID
    flags = buf[q]
    q += 1
    if flags & 0x80:
        q += 2                                                       # dependsOn_ES_ID
    if flags & 0x40:
        q += 1 + buf[q]                                              # URL
    if flags & 0x20:
        q += 2                                                       # OCR_ES_ID
    oti = asc = None
    while q < end:
        t, ps, pe = _descriptor(buf, q, end)
        if t == 0x04:                                                # DecoderConfigDescriptor: oti, stream type, buffer size (3), max and average bit rate (4 + 4)
            oti = buf[ps]
            qq = ps + 13
            while qq < pe:
                t2, ps2, pe2 = _descriptor(buf, qq, pe)
                if t2 == 0x05:
                    asc = bytes(buf[ps2:pe2])
                qq = pe2
        q = pe
    return oti, asc


# ====================================================================================================================================
# reading the moov box
# ====================================================================================================================================
@dataclass
class _Trak:
    handler: str | None = None
    track_id: int | None = None
    media_ts: int | None = None
    media_dur: int | None = None
    edits: list | None = None                                        # [(segment_duration, media_time, media_rate)] or None without an edit list
    stbl: dict | None = None                                         # box type (bytes) -> (payload start, box end) of the sample table's children


@dataclass
class _Layout:
    buf: bytes
    movie_ts: int | None
    movie_dur: int | None
    fragmented: bool                                                 # the moov holds an mvex box (the file continues in movie fragments)
    traks: list
    moof_follows: object = None                                      # a function () -> bool: is there a movie fragment (moof) after the moov? (only asked when a table is missing)

    def looks_fragmented(self) -> bool:
        return self.fragmented or bool(self.moof_follows and self.moof_follows())


def _parse_elst(buf: bytes, p: int, e: int) -> list:
    ver = buf[p]
    q = p + 4
    n = struct.unpack_from(">I", buf, q)[0]
    q += 4
    step = 20 if ver == 1 else 12
    if n * step > e - q or n > MAX_EDIT_ENTRIES:
        raise ValueError("edit list longer than its box or than an ordinary one")        # (before anything is decoded: a hostile list must not cost memory)
    out = []
    for _ in range(n):
        if ver == 1:
            seg, media = struct.unpack_from(">Qq", buf, q)
            q += 16
        else:
            seg, media = struct.unpack_from(">Ii", buf, q)
            q += 8
        rate_int, rate_frac = struct.unpack_from(">hH", buf, q)      # media_rate_integer, media_rate_fraction
        q += 4
        out.append((seg, media, rate_int + rate_frac / 65536))
    return out


_STBL_USED = frozenset((b"stsd", b"stsz", b"stz2", b"stts", b"stsc", b"stco", b"co64"))


def _parse_trak(buf: bytes, start: int, end: int) -> _Trak:
    t = _Trak()
    for typ, p, e in mp4probe._boxes(buf, start, end):
        if typ == b"tkhd":
            ver = buf[p]
            t.track_id = struct.unpack_from(">I", buf, p + 4 + (16 if ver == 1 else 8))[0]
        elif typ == b"edts":
            for t2, p2, e2 in mp4probe._boxes(buf, p, e):
                if t2 == b"elst":
                    t.edits = _parse_elst(buf, p2, e2)
        elif typ == b"mdia":
            for t2, p2, e2 in mp4probe._boxes(buf, p, e):
                if t2 == b"mdhd":
                    t.media_ts, t.media_dur = mp4probe._mvhd_or_mdhd(buf, p2)
                elif t2 == b"hdlr":
                    t.handler = buf[p2 + 8:p2 + 12].decode("latin-1")
                elif t2 == b"minf":
                    for t3, p3, e3 in mp4probe._boxes(buf, p2, e2):
                        if t3 == b"stbl":
                            t.stbl = {t4: (p4, e4) for t4, p4, e4 in mp4probe._boxes(buf, p3, e3) if t4 in _STBL_USED}      # (only the boxes that are read: a hostile list of thousands of others costs nothing)
    return t


def _find_moov(read, size: int, start: int = 0, want: bytes = b"moov") -> tuple[int, int, int]:
    """(offset, size, header length) of the first top-level box of type `want` (moov) from `start` on: only the headers are read (16 bytes each).
    A moof met before the moov means a fragmented file; a missing box is a damaged file."""
    pos, count = start, 0
    while pos + 8 <= size:
        count += 1
        if count > mp4probe.MAX_TOP_LEVEL_BOXES:
            raise _refusal("damaged")
        head = read(pos, 16)
        if len(head) < 8:
            break
        box_size, typ = struct.unpack(">I4s", head[:8])
        header = 8
        if box_size == 1:
            if len(head) < 16:
                raise _refusal("damaged")
            box_size = struct.unpack(">Q", head[8:16])[0]
            header = 16
        elif box_size == 0:
            box_size = size - pos
        if box_size < header or pos + box_size > size:
            raise _refusal("damaged")
        if typ == want:
            return pos, box_size, header
        if typ == b"moof" and want == b"moov":
            raise _refusal("fragmented")
        pos += box_size
    raise _refusal("damaged")


def _load_layout(read, size: int) -> _Layout:
    off, box_size, header = _find_moov(read, size)
    if box_size > mp4probe.MAX_BOX_READ:
        raise _refusal("damaged")
    buf = read(off, box_size)
    if len(buf) != box_size:
        raise _refusal("damaged")
    movie_ts = movie_dur = None
    fragmented = False
    traks = []
    for typ, p, e in mp4probe._boxes(buf, header, len(buf)):
        if typ == b"mvhd":
            movie_ts, movie_dur = mp4probe._mvhd_or_mdhd(buf, p)
        elif typ == b"mvex":
            fragmented = True
        elif typ == b"trak":
            if len(traks) >= MAX_TRAKS:
                raise _refusal("damaged")
            traks.append(_parse_trak(buf, p, e))
    after = off + box_size

    def moof_follows() -> bool:
        try:
            _find_moov(read, size, after, b"moof")
        except AudioUnavailable:
            return False
        return True
    return _Layout(buf, movie_ts, movie_dur, fragmented, traks, moof_follows)


# ====================================================================================================================================
# one sound track: facts first (tolerant, for the inspection tool), then the verdict, then the tables
# ====================================================================================================================================
def _codec_facts(layout: _Layout, trak: _Trak) -> tuple[dict, AudioUnavailable | None]:
    buf, stbl = layout.buf, trak.stbl or {}
    f = {"fourcc": None, "entry_version": None, "entry_channels": None, "entry_rate": None, "oti": None, "object_type": None, "core_object_type": None, "he_aac": False,
         "sample_rate": None, "freq_index": None, "channel_config": None, "frame_length_flag": None, "depends_on_core_coder": None}
    if b"stsd" not in stbl:
        return f, _refusal("damaged")
    p, e = stbl[b"stsd"]
    count = struct.unpack_from(">I", buf, p + 4)[0]
    entries = list(itertools.islice(mp4probe._boxes(buf, p + 8, e), 2)) if count else []          # (only the first entry is used: never a list of all of them)
    if not entries:
        return f, _refusal("damaged")
    etype, ep, ee = entries[0]
    f["fourcc"] = _fourcc_text(etype)
    if count > 1:
        return f, _refusal("unsupported_codec", "The sound track of this recording mixes several kinds of sound coding, which GazeWake cannot read.")
    if etype != b"mp4a":
        return f, _refusal("unsupported_codec", f"The sound of this recording is stored in a format that GazeWake cannot read ({f['fourcc']}).")
    version, channels = struct.unpack_from(">H", buf, ep + 8)[0], struct.unpack_from(">H", buf, ep + 16)[0]
    f["entry_version"], f["entry_channels"], f["entry_rate"] = version, channels, struct.unpack_from(">H", buf, ep + 24)[0]
    if version > 1:
        return f, _refusal("unsupported_aac")
    esds = None
    for t, cp, ce in mp4probe._boxes(buf, ep + 28 + (16 if version == 1 else 0), ee):
        if t == b"esds":
            esds = (cp, ce)
    if esds is None:
        return f, _refusal("damaged")
    oti, asc = _parse_esds(buf, esds[0], esds[1])
    f["oti"] = oti
    if asc is None:
        return f, _refusal("damaged")
    cfg = parse_audio_specific_config(asc)
    f.update(object_type=cfg["object_type"], core_object_type=cfg["core_object_type"], he_aac=cfg["he_aac"], sample_rate=cfg["sample_rate"], freq_index=cfg["freq_index"],
             channel_config=cfg["channel_config"], frame_length_flag=cfg["frame_length_flag"], depends_on_core_coder=cfg["depends_on_core_coder"])
    if oti != 0x40:
        return f, _refusal("unsupported_codec", "The sound of this recording is stored in a format that GazeWake cannot read (it is not MPEG-4 AAC).")
    if cfg["he_aac"] or cfg["object_type"] in (5, 29):
        return f, _refusal("he_aac")
    if cfg["object_type"] != 2 or cfg["frame_length_flag"] != 0 or cfg["depends_on_core_coder"] or cfg["channel_config"] not in (1, 2) or cfg["freq_index"] >= len(SAMPLE_RATES):
        return f, _refusal("unsupported_aac")
    sr = cfg["sample_rate"]
    if (trak.media_ts and trak.media_ts == 2 * sr) or (f["entry_rate"] and f["entry_rate"] == 2 * sr):
        return f, _refusal("he_aac")                                  # implicit SBR: the file's rate is the doubled output rate of a core coder at half of it
    return f, None


def _timing_facts(layout: _Layout, trak: _Trak, sample_rate: int | None) -> tuple[dict, AudioUnavailable | None]:
    """Counts and times of the sample table (no arrays yet): sample_count, constant_size, stts_runs [(count, delta)], total_media, regular, delta_min/max, chunk_count,
    stsc_runs [(first_chunk, per_chunk)], co64, mean_frame_samples."""
    buf, stbl = layout.buf, trak.stbl or {}
    f = {"sample_count": None, "constant_size": 0, "stts_runs": None, "total_media": None, "regular": None, "delta_min": None, "delta_max": None, "chunk_count": None,
         "stsc_runs": None, "co64": False, "mean_frame_samples": None}
    if b"stsz" not in stbl:
        return f, _refusal("fragmented" if layout.looks_fragmented() else "damaged")
    p, e = stbl[b"stsz"]
    const, n = struct.unpack_from(">II", buf, p + 4)
    f["sample_count"], f["constant_size"] = n, const
    if n == 0 and layout.looks_fragmented():
        return f, _refusal("fragmented")
    if n == 0:
        return f, _refusal("no_audio", "The sound track of this recording is empty.")
    if n > MAX_AUDIO_UNITS:
        return f, _refusal("too_large")
    if const == 0 and 4 * n > e - (p + 12):
        return f, _refusal("damaged")
    if b"stts" not in stbl or b"stsc" not in stbl or (b"stco" not in stbl and b"co64" not in stbl) or b"stz2" in stbl:
        return f, _refusal("damaged")
    p, e = stbl[b"stts"]
    runs_n = struct.unpack_from(">I", buf, p + 4)[0]
    if 8 * runs_n > e - (p + 8) or runs_n > n:                        # (every entry counts at least one frame: more entries than frames is not ordinary, and is not decoded)
        return f, _refusal("damaged")
    runs, total_n, total = [], 0, 0
    for i in range(runs_n):
        count, delta = struct.unpack_from(">II", buf, p + 8 + 8 * i)
        if count == 0:
            continue
        if delta == 0:
            return f, _refusal("damaged")
        if runs and runs[-1][1] == delta:
            runs[-1] = (runs[-1][0] + count, delta)
        else:
            runs.append((count, delta))
        total_n += count
        total += count * delta
    f["stts_runs"], f["total_media"], f["regular"] = runs, total, len(runs) == 1
    if runs:
        f["delta_min"], f["delta_max"] = min(d for _, d in runs), max(d for _, d in runs)
    if total_n != n:
        return f, _refusal("damaged")
    if sample_rate and trak.media_ts:
        f["mean_frame_samples"] = total / n * sample_rate / trak.media_ts
        if abs(f["mean_frame_samples"] - SAMPLES_PER_AU) > TIMING_TOLERANCE * SAMPLES_PER_AU:
            return f, _refusal("unsupported_timing")
    co64 = b"co64" in stbl
    cp, ce = stbl[b"co64" if co64 else b"stco"]
    chunks = struct.unpack_from(">I", buf, cp + 4)[0]
    if (8 if co64 else 4) * chunks > ce - (cp + 8) or chunks > n:       # (a chunk holds at least one frame, so there are never more chunks than frames)
        return f, _refusal("damaged")
    p, e = stbl[b"stsc"]
    runs_n = struct.unpack_from(">I", buf, p + 4)[0]
    if 12 * runs_n > e - (p + 8) or runs_n > chunks:                  # (the first chunk of every entry is a different chunk)
        return f, _refusal("damaged")
    f["stsc_runs"] = [struct.unpack_from(">II", buf, p + 8 + 12 * i) for i in range(runs_n)]
    f["chunk_count"], f["co64"] = chunks, co64
    return f, None


def _edit_problem(layout: _Layout, trak: _Trak, video_edits) -> AudioUnavailable | None:
    try:
        Timeline.from_edits(trak.media_ts or 1, layout.movie_ts or 0, trak.edits, video_edits)
    except AudioUnavailable as e:
        return e
    return None


def _video_edits(layout: _Layout):
    v = next((t for t in layout.traks if t.handler == "vide"), None)
    return v.edits if v else None


def _be_array(code: str, raw: bytes) -> array:
    a = array(code)
    a.frombytes(raw)
    if _LITTLE:
        a.byteswap()
    return a


def _build_arrays(layout: _Layout, trak: _Trak, tf: dict, member_size: int):
    """(sizes, offsets (relative to the start of the mp4), delta or None, dts or None) from stsz, stsc, stco/co64 and stts. AudioUnavailable('damaged') if they do not agree."""
    buf, stbl = layout.buf, trak.stbl
    n = tf["sample_count"]
    p, e = stbl[b"stsz"]
    if tf["constant_size"]:
        sizes = array(_TC32, [tf["constant_size"]]) * n
    else:
        sizes = _be_array(_TC32, buf[p + 12:p + 12 + 4 * n])
    if len(sizes) != n or min(sizes) < 1 or max(sizes) > MAX_AU_BYTES:
        raise _refusal("damaged", "A frame of the sound track has a size that ordinary AAC does not have, so its index cannot be trusted.")
    p, e = stbl[b"co64" if tf["co64"] else b"stco"]
    chunk_offsets = _be_array("Q" if tf["co64"] else _TC32, buf[p + 8:p + 8 + (8 if tf["co64"] else 4) * tf["chunk_count"]])
    runs = tf["stsc_runs"]
    if not runs or runs[0][0] != 1 or any(b[0] <= a[0] for a, b in zip(runs, runs[1:])) or runs[-1][0] > len(chunk_offsets):
        raise _refusal("damaged")
    offsets = array("Q", bytes(8 * n))
    i = 0
    for k, (first_chunk, per_chunk) in enumerate(runs):
        last_chunk = (runs[k + 1][0] - 1) if k + 1 < len(runs) else len(chunk_offsets)          # chunks are numbered from 1; a run lasts until the next one starts
        for c in range(first_chunk - 1, last_chunk):
            if i + per_chunk > n:
                raise _refusal("damaged")
            o = chunk_offsets[c]
            for _ in range(per_chunk):
                offsets[i] = o
                o += sizes[i]
                i += 1
            if o > member_size:
                raise _refusal("damaged", "The sound track claims to reach beyond the end of the recording file (the file may be incomplete).")
    if i != n:
        raise _refusal("damaged")
    runs_dts = tf["stts_runs"]
    if len(runs_dts) == 1:
        return sizes, offsets, runs_dts[0][1], None
    dts, t = array("q"), 0
    for count, delta in runs_dts:
        dts.extend(range(t, t + count * delta, delta))
        t += count * delta
    return sizes, offsets, None, dts


def _soun_traks(layout: _Layout) -> list:
    return [t for t in layout.traks if t.handler == "soun"]


class AudioIndex:
    """Where the sound of one recording is and when it plays. Built once by `open_index`; never changed afterwards (safe to share between threads).

    Attributes: member (the video as a StoredMember), object_type (2), freq_index, channel_config, sample_rate (Hz), channels, media_timescale, n_au (frames),
    sizes (array of payload bytes per frame), offsets (array: byte position of the frame's first byte inside the MP4, relative to the start of the member),
    delta (the one frame length in media units when every frame is equally long, else None), dts (array of start times in media units, only when the frame
    lengths differ; None otherwise), total_media (end of the last frame, media units), timeline (Timeline), nbytes (memory the tables take)."""

    def __init__(self, member, facts: dict, timeline: Timeline, sizes: array, offsets: array, delta, dts, total_media: int):
        self.member = member
        self.object_type = 2
        self.freq_index = facts["freq_index"]
        self.channel_config = facts["channel_config"]
        self.sample_rate = facts["sample_rate"]
        self.channels = facts["channel_config"]
        self.media_timescale = facts["media_timescale"]
        self.n_au = len(sizes)
        self.sizes, self.offsets, self.delta, self.dts = sizes, offsets, delta, dts
        self.total_media = total_media
        self.timeline = timeline
        self._header = _adts_maker(2, self.freq_index, self.channel_config)
        self.max_au = math.ceil(MAX_REQUEST_S * self.sample_rate / SAMPLES_PER_AU) + PREROLL_AU + 1

    # ---------------------------------------------------------------- small accessors
    @property
    def nbytes(self) -> int:
        return self.sizes.itemsize * len(self.sizes) + self.offsets.itemsize * len(self.offsets) + (self.dts.itemsize * len(self.dts) if self.dts is not None else 0)

    def dts_at(self, i: int) -> int:
        """Start of frame i in media units (i = n_au gives the end of the last frame)."""
        if i >= self.n_au:
            return self.total_media
        return i * self.delta if self.dts is None else self.dts[i]

    def au(self, i: int) -> tuple[int, int]:
        """(offset inside the member, payload size) of frame i."""
        return self.offsets[i], self.sizes[i]

    def start_ms_of(self, i: int) -> float:
        return self.timeline.ms_at_media(self.dts_at(i))

    @property
    def start_ms(self) -> float:
        return self.start_ms_of(0)

    @property
    def end_ms(self) -> float:
        return self.timeline.ms_at_media(self.total_media)

    def info(self) -> dict:
        """What the setup answer of the route needs; JSON-ready, all numbers finite."""
        return {"codec": "aac-lc", "sample_rate": self.sample_rate, "channels": self.channels, "frame_samples": SAMPLES_PER_AU, "frame_count": self.n_au,
                "start_ms": self.start_ms, "end_ms": self.end_ms, "regular_timing": self.dts is None, "max_window_s": MAX_REQUEST_S, "max_bytes": MAX_REQUEST_BYTES,
                "preroll_frames": PREROLL_AU}

    # ---------------------------------------------------------------- plan
    def plan(self, from_ms, to_ms) -> "Plan":
        """The frames that cover the recording-clock window [from_ms, to_ms), plus PREROLL_AU frames in front (fewer at the start of the file).

        A frame is in the window when it plays any part of it (a frame covers [start, start + 1024 samples)). A window that reaches before the first frame or
        past the last is cut to the file (`clamped`); a window wholly outside gives an EMPTY plan (n_au 0, `outside` 'before' or 'after'), not an error.
        AudioRequestError: not a number / not finite / to_ms <= from_ms ('bad_window'), to_ms - from_ms over MAX_REQUEST_S seconds or more frames than that
        can need ('window_too_long'), more than MAX_REQUEST_BYTES to serve ('too_many_bytes')."""
        f, t = _window(from_ms, to_ms)
        m0, m1 = self.timeline.media_at_ms(f), self.timeline.media_at_ms(t)
        if m1 <= 0:
            return Plan.empty(f, t, "before", self)
        if m0 >= self.total_media:
            return Plan.empty(f, t, "after", self)
        if self.dts is None:
            first = max(0, m0 // self.delta)
            last = min(self.n_au, -((-m1) // self.delta)) - 1
        else:
            first = max(0, bisect.bisect_right(self.dts, m0) - 1)
            last = min(self.n_au, bisect.bisect_left(self.dts, m1)) - 1
        pre = min(PREROLL_AU, first)
        start_au = first - pre
        n_au = last - start_au + 1
        served = self._check_size(start_au, n_au)
        d0, d1 = self.dts_at(start_au), self.dts_at(last + 1)
        per_sample = float((self.timeline.exact_ms_at_media(d1) - self.timeline.exact_ms_at_media(d0)) / (n_au * SAMPLES_PER_AU))
        return Plan(from_ms=f, to_ms=t, first_au=start_au, n_au=n_au, preroll_au=pre, n_bytes=served,
                    start_ms=self.start_ms_of(start_au), window_start_ms=self.start_ms_of(first), end_ms=self.timeline.ms_at_media(d1), ms_per_sample=per_sample,
                    stretch=per_sample * self.sample_rate / 1000.0,
                    sample_rate=self.sample_rate, channels=self.channels, clamped=m0 < 0 or m1 > self.total_media, outside=None,
                    drift_ms=self._drift_ms(start_au, n_au))

    def _served_bytes(self, first: int, n: int) -> int:
        return sum(self.sizes[first:first + n]) + ADTS_HEADER_BYTES * n

    def _check_size(self, first: int, n: int) -> int:
        """The number of bytes `adts(first, n)` serves, or AudioRequestError if that is more frames or bytes than one request may have."""
        if n > self.max_au:
            raise AudioRequestError("That stretch of sound is too long to be read in one piece. Please ask for a shorter stretch.", "window_too_long")
        served = self._served_bytes(first, n)
        if served > MAX_REQUEST_BYTES:
            raise AudioRequestError("That stretch of sound is too large to be sent in one piece. Please ask for a shorter stretch.", "too_many_bytes")
        return served

    def _drift_ms(self, first: int, n: int) -> float:
        """How far (ms) the frame starts of this stretch are from the straight line between its start and its end, at worst. 0.0 when every frame is equally long.
        Where it is large (a dropped frame, a jump) the decoded samples are NOT at start_ms + n * ms_per_sample."""
        if self.dts is None:
            return 0.0
        base = self.dts[first]
        slope = (self.dts_at(first + n) - base) / n
        worst = max(abs(self.dts[first + k] - (base + k * slope)) for k in range(n))
        return worst * 1000.0 / self.media_timescale

    # ---------------------------------------------------------------- adts
    def ranges(self, first_au: int, n_au: int) -> list[tuple[int, int, int, int]]:
        """Where the frames first_au ... first_au + n_au - 1 lie in the file: [(first frame, number of frames, byte offset inside the MP4 (the member), length in
        bytes)], one entry for each run of frames that lie side by side (at most one per chunk of the file). The same argument checks and limits as adts()."""
        if isinstance(first_au, bool) or isinstance(n_au, bool) or not isinstance(first_au, int) or not isinstance(n_au, int):
            raise AudioRequestError("The frames asked for are not whole numbers.", "bad_range")
        if first_au < 0 or n_au < 0 or first_au + n_au > self.n_au:
            raise AudioRequestError("The frames asked for are not in the sound track.", "bad_range")
        if n_au == 0:
            return []
        self._check_size(first_au, n_au)
        out, end, i = [], first_au + n_au, first_au
        while i < end:
            j, length = i, self.sizes[i]
            while j + 1 < end and self.offsets[j + 1] == self.offsets[j] + self.sizes[j]:
                j += 1
                length += self.sizes[j]
            out.append((i, j - i + 1, self.offsets[i], length))
            i = j + 1
        return out

    def adts(self, first_au: int, n_au: int) -> bytes:
        """The frames first_au ... first_au + n_au - 1 as an ADTS stream: for each frame the 7-byte header and then its payload bytes exactly as stored.

        The same limits as plan(): n_au at most what MAX_REQUEST_S can need, the stream at most MAX_REQUEST_BYTES (headers included): AudioRequestError
        'window_too_long' / 'too_many_bytes'; frames that do not exist, or not whole numbers: 'bad_range'. Frames that are side by side in the file are
        read with one read, the file is opened once. AudioUnavailable('damaged' / 'unreadable') if the file is shorter than its index says or cannot be read."""
        runs = self.ranges(first_au, n_au)
        failure = None
        out = bytearray()
        try:
            with open(self.member.zip_path, "rb") as fh:
                for start, count, offset, length in runs:
                    fh.seek(self.member.offset + offset)
                    data = fh.read(length)
                    if len(data) != length:
                        failure = _refusal("damaged", "The recording file is shorter than its index says (the file may be incomplete), so its sound cannot be read.")
                        break
                    pos = 0
                    for k in range(start, start + count):
                        size = self.sizes[k]
                        out += self._header(size)
                        out += data[pos:pos + size]
                        pos += size
        except OSError:
            failure = _refusal("unreadable", cacheable=False)
        if failure is not None:
            raise failure
        return bytes(out)


def _window(from_ms, to_ms) -> tuple[float, float]:
    try:
        ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (from_ms, to_ms))
    except OverflowError:                                            # an integer too large for a float
        ok = False
    if not ok or to_ms <= from_ms:
        raise AudioRequestError("The stretch of time asked for is not a stretch: it needs a start and a later end.", "bad_window")
    if to_ms - from_ms > MAX_REQUEST_S * 1000:
        raise AudioRequestError(f"Sound is read in pieces of at most {MAX_REQUEST_S // 60} minutes. Please ask for a shorter stretch.", "window_too_long")
    return float(from_ms), float(to_ms)


@dataclass(frozen=True)
class Plan:
    """The answer of AudioIndex.plan. All times are on the recording clock (ms since the first picture).

    first_au, n_au: the frames to fetch, INCLUDING the pre-roll; preroll_au: how many of them are pre-roll (0 to PREROLL_AU: fewer at the start of the file);
    n_bytes: the exact length of the ADTS stream for them (headers included); start_ms: when the first decoded sample of first_au plays (no codec delay assumed);
    end_ms: when the last frame ends; ms_per_sample: (end_ms - start_ms) / (n_au * 1024), so sample n of the decoded piece (counted at sample_rate) is at
    start_ms + n * ms_per_sample (= 1000 / sample_rate for a file with exactly 1024 samples a frame); stretch: ms_per_sample * sample_rate / 1000 (1.0 for even
    frames), the factor for any time worked out as 1000 * n / sample_rate; window_start_ms: when the first frame AFTER the pre-roll
    starts (the decoder's output before that is to be ignored); from_ms / to_ms: the window as asked; clamped: the window reached beyond the file and was cut;
    outside: None, or 'before' / 'after' when the window lies wholly before the first or after the last frame (then n_au is 0 and the times are None);
    drift_ms: 0.0 when every frame is equally long, else the largest distance of a frame start in this stretch from the straight line start_ms .. end_ms."""
    from_ms: float
    to_ms: float
    first_au: int
    n_au: int
    preroll_au: int
    n_bytes: int
    start_ms: float | None
    window_start_ms: float | None
    end_ms: float | None
    ms_per_sample: float | None
    stretch: float | None
    sample_rate: int
    channels: int
    clamped: bool
    outside: str | None
    drift_ms: float

    @property
    def timing_gap(self) -> bool:
        return self.drift_ms > DRIFT_LIMIT_MS

    @staticmethod
    def empty(f: float, t: float, where: str, index: AudioIndex) -> "Plan":
        return Plan(f, t, 0, 0, 0, 0, None, None, None, None, None, index.sample_rate, index.channels, True, where, 0.0)

    def as_dict(self) -> dict:
        """JSON-ready (the byte count is called "bytes"); `timing_gap` is added."""
        return {"from_ms": self.from_ms, "to_ms": self.to_ms, "first_au": self.first_au, "n_au": self.n_au, "preroll_au": self.preroll_au, "bytes": self.n_bytes,
                "start_ms": self.start_ms, "window_start_ms": self.window_start_ms, "end_ms": self.end_ms, "ms_per_sample": self.ms_per_sample, "stretch": self.stretch,
                "sample_rate": self.sample_rate, "channels": self.channels,
                "clamped": self.clamped, "outside": self.outside, "drift_ms": self.drift_ms, "timing_gap": self.timing_gap}


# ====================================================================================================================================
# building and caching the index
# ====================================================================================================================================
def _reader(member):
    return lambda off, n: zipmember.read_range(member, off, n)


def _pick_track(layout: _Layout) -> _Trak:
    souns = _soun_traks(layout)
    if not souns:
        raise _refusal("no_audio")
    if len(souns) > 1:
        raise _refusal("several_audio")
    return souns[0]


def _build(member) -> AudioIndex:
    layout = _load_layout(_reader(member), member.size)
    if layout.fragmented:
        raise _refusal("fragmented")
    trak = _pick_track(layout)
    facts, problem = _codec_facts(layout, trak)
    if problem is not None:
        raise problem
    facts["media_timescale"] = trak.media_ts
    if not trak.media_ts:
        raise _refusal("damaged")
    timeline = Timeline.from_edits(trak.media_ts, layout.movie_ts or 0, trak.edits, _video_edits(layout))
    tf, problem = _timing_facts(layout, trak, facts["sample_rate"])
    if problem is not None:
        raise problem
    sizes, offsets, delta, dts = _build_arrays(layout, trak, tf, member.size)
    return AudioIndex(member, facts, timeline, sizes, offsets, delta, dts, tf["total_media"])


def _build_index(member) -> AudioIndex:
    """Build the index of the sound track of the MP4 in `member` (a zipmember.StoredMember). Raises AudioUnavailable with a plain sentence; no path is in it."""
    failure = None
    try:
        return _build(member)
    except AudioUnavailable:
        raise
    except OSError:
        failure = _refusal("unreadable", cacheable=False)
    except (mp4probe.Mp4Error, struct.error, IndexError, ValueError, OverflowError, KeyError, MemoryError, TypeError):
        failure = _refusal("damaged")
    raise failure                                                    # raised outside the except block: no chained original (it could carry a path)


class _Remembered:
    """A refusal that is a fact about the file, as it is kept in the cache: just the sentence and the code."""
    __slots__ = ("message", "code")

    def __init__(self, message: str, code: str):
        self.message, self.code = message, code


class _Slot:
    """Builds its value once however many threads ask at the same time. A failure that is a fact about the file is remembered; a failure of the moment is not."""
    __slots__ = ("lock", "done", "value")

    def __init__(self):
        self.lock = threading.Lock()
        self.done = False
        self.value = None

    def get(self, build, member):
        with self.lock:
            if not self.done:
                try:
                    self.value = build(member)
                    self.done = True
                except AudioUnavailable as e:
                    if not e.cacheable:
                        raise
                    self.value, self.done = _Remembered(e.message, e.code), True      # the sentence and the code only: an exception object would keep its traceback, and with it the whole index box
        if isinstance(self.value, _Remembered):
            raise AudioUnavailable(self.value.message, self.value.code)    # a fresh exception for every caller (no shared traceback)
        return self.value


_CACHE: "OrderedDict[tuple, _Slot]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _key(member) -> tuple:
    st = os.stat(member.zip_path)
    return (os.path.normcase(os.path.abspath(member.zip_path)), member.name, member.offset, member.size, st.st_size, st.st_mtime_ns)


def open_index(member) -> AudioIndex:
    """The index of the sound track of the scene video `member` (session.video). Cached per file identity (path, member, size, modification time), at most
    MAX_CACHED at a time (the least recently used goes first), built once even when several threads ask at once. Raises AudioUnavailable (plain sentence,
    `.code`); a refusal that is a fact about the file is cached as well, one caused by a failed read is not."""
    failure = None
    try:
        key = _key(member)
    except OSError:
        failure = _refusal("unreadable", cacheable=False)
    if failure is not None:
        raise failure
    with _CACHE_LOCK:
        slot = _CACHE.get(key)
        if slot is None:
            slot = _CACHE[key] = _Slot()
            while len(_CACHE) > MAX_CACHED:
                _CACHE.popitem(last=False)
        else:
            _CACHE.move_to_end(key)
    try:
        return slot.get(_build_index, member)
    except AudioUnavailable as e:
        if not e.cacheable:
            _forget(key, slot)
        raise
    except BaseException:
        _forget(key, slot)
        raise


def _forget(key, slot) -> None:
    with _CACHE_LOCK:
        if _CACHE.get(key) is slot and not slot.done:
            del _CACHE[key]


def setup_info(member) -> dict:
    """For the setup answer of a route: {"has_audio": True, "reason": None, "code": None, **AudioIndex.info()} or, when the sound cannot be used,
    {"has_audio": False, "reason": <the plain sentence>, "code": <the refusal's code>}. Never raises for a recording without usable sound ('no sound' is a result)."""
    try:
        index = open_index(member)
    except AudioUnavailable as e:
        return {"has_audio": False, "reason": e.message, "code": e.code}
    return {"has_audio": True, "reason": None, "code": None, **index.info()}


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def cache_size() -> int:
    with _CACHE_LOCK:
        return len(_CACHE)


# ====================================================================================================================================
# structure only, for tools/inspect_neon_zip.py --audio: the numbers behind a refusal as well
# ====================================================================================================================================
def _edit_rows(edits, movie_ts, media_ts) -> list[dict]:
    rows = []
    for seg, mt, rate in (edits or []):
        rows.append({"empty": mt == -1, "segment_s": seg / movie_ts if movie_ts else None, "media_time": mt, "media_time_s": (mt / media_ts if media_ts and mt != -1 else None),
                     "rate": rate})
    return rows


def describe(member) -> dict:
    """The STRUCTURE of the sound track(s) of the MP4 in `member`: codec, AAC object type, rate, channels, frame count, first decode time, timing, chunks, edit
    lists (sound and picture), the start of the first sound frame on the recording clock, and the verdict (what `open_index` would do). Never any sound value: of
    the frame sizes only the smallest, median and largest and the mean bit rate. Does not use the cache and does not raise for a file that is merely unsupported
    (AudioUnavailable is reported under "verdict"); a file that is not an MP4 at all has verdict code 'damaged'."""
    out: dict = {"fragmented": None, "movie_timescale": None, "movie_duration_s": None, "audio_track_count": 0, "tracks": [], "video": {"track_count": 0, "edits": [], "lead_in_s": None},
                 "first_frame_ms": None, "end_ms": None, "verdict": {"readable": False, "code": None, "message": None}}
    failure = None
    try:
        layout = _load_layout(_reader(member), member.size)
        souns = _soun_traks(layout)
        out.update(fragmented=layout.fragmented, movie_timescale=layout.movie_ts, movie_duration_s=(layout.movie_dur / layout.movie_ts if layout.movie_ts else None),
                   audio_track_count=len(souns))
        vedits = _video_edits(layout)
        out["video"] = {"track_count": sum(1 for t in layout.traks if t.handler == "vide"), "edits": _edit_rows(vedits, layout.movie_ts, None),
                        "lead_in_s": (leading_empty_units(vedits) / layout.movie_ts if layout.movie_ts else None)}
        for trak in souns[:4]:
            out["tracks"].append(_describe_track(layout, trak, member))
        index = None
        try:
            index = _build(member)
        except AudioUnavailable as e:
            out["verdict"] = {"readable": False, "code": e.code, "message": e.message}
        if index is not None:
            out["verdict"] = {"readable": True, "code": None, "message": None}
            out["first_frame_ms"], out["end_ms"] = index.start_ms, index.end_ms
    except AudioUnavailable as e:
        out["verdict"] = {"readable": False, "code": e.code, "message": e.message}
    except OSError:
        failure = _refusal("unreadable", cacheable=False)
    except (mp4probe.Mp4Error, struct.error, IndexError, ValueError, OverflowError, KeyError, MemoryError, TypeError):
        failure = _refusal("damaged")
    if failure is not None:
        out["verdict"] = {"readable": False, "code": failure.code, "message": failure.message}
    return out


def _describe_track(layout: _Layout, trak: _Trak, member) -> dict:
    cf, cp = _codec_facts_safe(layout, trak)
    tf, tp = _timing_facts_safe(layout, trak, cf.get("sample_rate"))
    row = {"codec": cf.get("fourcc"), "object_type": cf.get("object_type"), "object_type_name": _OBJECT_NAMES.get(cf.get("object_type")), "he_aac": cf.get("he_aac"),
           "sample_rate": cf.get("sample_rate"), "channels": cf.get("channel_config"), "media_timescale": trak.media_ts,
           "media_duration_s": (trak.media_dur / trak.media_ts if trak.media_ts else None), "sample_count": tf.get("sample_count"), "first_dts": 0,
           "regular_timing": tf.get("regular"), "delta_min": tf.get("delta_min"), "delta_max": tf.get("delta_max"), "mean_frame_samples": tf.get("mean_frame_samples"),
           "chunks": tf.get("chunk_count"), "co64": tf.get("co64"), "edits": _edit_rows(trak.edits, layout.movie_ts, trak.media_ts), "au_bytes": None, "mean_kbps": None,
           "problems": [p.code for p in (cp, _edit_problem(layout, trak, _video_edits(layout)), tp) if p is not None]}
    if cp is None and tp is None and trak.media_ts:
        try:
            sizes, _o, _d, _t = _build_arrays(layout, trak, tf, member.size)
            ordered = sorted(sizes)
            row["au_bytes"] = {"min": ordered[0], "median": ordered[len(ordered) // 2], "max": ordered[-1]}   # three numbers of the frame sizes, never the sequence
            seconds = tf["total_media"] / trak.media_ts
            row["mean_kbps"] = sum(sizes) * 8 / seconds / 1000 if seconds else None
        except AudioUnavailable as e:
            row["problems"].append(e.code)
        except (struct.error, IndexError, ValueError, OverflowError):
            row["problems"].append("damaged")
    return row


def _codec_facts_safe(layout, trak):
    try:
        return _codec_facts(layout, trak)
    except (mp4probe.Mp4Error, struct.error, IndexError, ValueError, OverflowError, KeyError):
        return {}, _refusal("damaged")


def _timing_facts_safe(layout, trak, rate):
    try:
        return _timing_facts(layout, trak, rate)
    except (mp4probe.Mp4Error, struct.error, IndexError, ValueError, OverflowError, KeyError):
        return {}, _refusal("damaged")
