"""Reader for plain WAV sound files (part of the optional, experimental sound-estimate add-on; nothing here runs unless that add-on is switched on).

It reads a file that the CALLER has already opened for reading in binary mode ("rb"): there is no path, no file name and no way to open a file in this module, so
no message it produces can contain one. It never closes the handle and never relies on where the handle currently points (it always seeks to an
absolute position first). Any object with seek(), tell() and read() works, so tests can feed it a made-up file. Python standard library only (the
`wave` module cannot read float or extensible headers on 3.11 and `audioop` is gone on 3.13, so the chunks are walked here with `struct` and `array`).

THE NUMBERS (one table; the tests repeat them as literals, so changing one here makes a test fail)
  formats ........ PCM 8 bit (unsigned), 16, 24 and 32 bit (signed), IEEE float 32 and 64 bit, each also inside WAVE_FORMAT_EXTENSIBLE
  channels ....... 1 to 8 (more, or 0, is refused); several channels are mixed to one by AVERAGING them
  sampling rate .. MIN_RATE_HZ = 8000 up to MAX_RATE_HZ = 192000 (7999 and 192001 are refused; so are 3 Hz and 0 Hz)
  length ......... MAX_AUDIO_S = 19800 seconds (5.5 hours); exactly 19800 s is accepted, one frame more is refused. Decided from the HEADER, before any sound is read
  header parts ... at most MAX_HEADER_CHUNKS = 64 chunks (counting fmt and data) before the sound data; the 65th is refused
  block of sound . BLOCK_S = 5 seconds of audio, at most MAX_BLOCK_BYTES = 4 MiB of file bytes, per block that is decoded
  scale .......... every sample comes out as a float: signed integers divided by 2**(bits-1) (8 bit: (byte - 128) / 128), floats as they are, so -1.0 is the most
                   negative value and 1.0 can only be reached by a float file; a float that is NaN or infinite becomes 0.0 and one beyond +-FLOAT_LIMIT is cut to it

REFUSED, with a plain sentence (WavError.code in brackets; WavError.status is 413 for too_long and 400 for the rest): RF64 and BW64 files, i.e. files larger than 4 GB [rf64]; RIFX
(big-endian) [big_endian]; a file that is not a RIFF/WAVE file, an empty or tiny one [not_wav]; a compressed audio or video file that only has the name of a WAV file (recognised by
its first bytes) [compressed_container]; A-law [alaw], mu-law [mulaw], ADPCM, MP3 and every other coded format [unsupported_format]; a damaged header [bad_header]; more than
MAX_HEADER_CHUNKS parts in front of the sound [too_many_parts]; a rate [rate], channel count [channels] or bit depth [bits]
outside the table; a recording longer than MAX_AUDIO_S, whether the header claims it or the file holds it [too_long]; no sound data [empty]; a handle that cannot be read [unreadable];
a file that ended earlier than its header said while it was being decoded [short_read].

NOT REFUSED but noted in WavInfo.notes (plain sentences): a data chunk whose size is 0 or 0xFFFFFFFF in a file that ends there (written by programs that stream: the rest
of the file is the sound), and a data chunk that claims more than the file holds (cut off: only what exists is used, and a half sample frame at the end is dropped).

The header is read without touching one byte of the sound itself (the chunks in front of it are skipped by seeking). Decoding starts only in iter_blocks() / WavAudio.blocks().
`decode_hook`, when set, is called with the number of frames of every block that is decoded (the add-on's gate tests count it to prove that nothing is decoded early).
"""
from __future__ import annotations

import math
import struct
import sys
from array import array
from dataclasses import dataclass
from operator import add

MAX_AUDIO_S = 5.5 * 3600                                       # 19800.0 seconds
MIN_RATE_HZ = 8000
MAX_RATE_HZ = 192000
MAX_CHANNELS = 8
MAX_HEADER_CHUNKS = 64
BLOCK_S = 5.0
MAX_BLOCK_BYTES = 4 * 1024 * 1024
FLOAT_LIMIT = 1.0e6

_KS_TAIL = bytes((0x00, 0x00, 0x00, 0x00, 0x10, 0x00, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71))     # the last 14 bytes of the sub-format of WAVE_FORMAT_EXTENSIBLE (bytes, never text)
SUBFORMAT_PCM = (1).to_bytes(2, "little") + _KS_TAIL
SUBFORMAT_FLOAT = (3).to_bytes(2, "little") + _KS_TAIL

TAG_PCM, TAG_FLOAT, TAG_EXTENSIBLE = 1, 3, 0xFFFE
PCM_BITS = (8, 16, 24, 32)
FLOAT_BITS = (32, 64)

_INT32 = "i" if array("i").itemsize == 4 else "l"
_BIG = sys.byteorder == "big"

decode_hook = None                                             # None, or a function called as decode_hook(frames) for every block that iter_blocks() decodes

SENTENCES = {
    "unreadable": "The sound file could not be read.",
    "not_wav": "This is not a WAV sound file. Please save the recording as a plain WAV file and try again.",
    "compressed_container": "This file holds compressed audio (or a video) and only has the name of a WAV file. GazeWake reads plain WAV files only: please convert it to a WAV file first.",
    "rf64": "This is an RF64 file (a WAV file larger than 4 GB). GazeWake cannot read that format: please save the recording as an ordinary WAV file.",
    "big_endian": "This WAV file is of the rare big-endian kind (RIFX), which GazeWake cannot read. Please save the recording as an ordinary WAV file.",
    "bad_header": "The header of this WAV file is damaged or incomplete, so it cannot be read.",
    "too_many_parts": "The header of this WAV file has too many parts in front of the sound, so it is not read.",
    "alaw": "This WAV file uses A-law coding, which GazeWake cannot read. Please save the recording as an ordinary PCM WAV file.",
    "mulaw": "This WAV file uses mu-law coding, which GazeWake cannot read. Please save the recording as an ordinary PCM WAV file.",
    "empty": "This WAV file contains no sound.",
    "short_read": "The sound file ended earlier than its header said (it may have been changed while it was being read).",
}
NOTE_STREAMED = "The file does not state how long the sound is, so the whole rest of the file is used."
NOTE_CUT_OFF = "The file is shorter than its header says (it may have been cut off). Only the part that exists is used."


class WavError(Exception):
    """A plain refusal. str(e) is one sentence for a non-programmer, with no path, no file name and no technical text; `code` is the short name from the module docstring."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = 413 if code == "too_long" else 400          # the status a route answers it with (docs/INTERFACES.md section 9: never 403 or 404 for a refusal)


@dataclass(frozen=True)
class WavInfo:
    """What the header says, as numbers. Nothing here names the file."""
    kind: str                       # "pcm" or "float"
    bits: int                       # bits of one sample in the file (the container size)
    channels: int
    rate_hz: int
    block_align: int                # bytes of one frame (all channels)
    extensible: bool
    data_offset: int                # where the sound starts in the file
    data_bytes: int                 # bytes of sound that are used (a whole number of frames)
    frames: int                     # frames (one sample per channel each) that are used
    duration_s: float
    file_size: int
    notes: tuple[str, ...] = ()

    @property
    def sample_format(self) -> str:
        return f"{self.kind}{self.bits}"


def _refuse(code: str, message: str | None = None):
    raise WavError(code, message if message is not None else SENTENCES[code])


def too_long_sentence() -> str:
    return f"This recording is longer than {MAX_AUDIO_S / 3600:g} hours. GazeWake analyses up to {MAX_AUDIO_S / 3600:g} hours at a time: please cut the file into shorter parts."


def _unreadable():
    return WavError("unreadable", SENTENCES["unreadable"])


def _read_at(f, pos: int, n: int) -> bytes:
    """Exactly n bytes from the absolute position pos, or fewer at the end of the file. Any problem of the handle becomes a plain refusal: the original error (whose text can hold a
    path) is neither shown nor kept as the cause, because the refusal is raised after the except block has ended."""
    parts: list[bytes] = []
    failed = False
    try:
        f.seek(pos)
        have = 0
        while have < n:
            piece = f.read(n - have)
            if not piece:
                break
            piece = bytes(piece)
            parts.append(piece)
            have += len(piece)
    except Exception:                                          # noqa: BLE001 - a handle can fail in many ways, none of which may reach the sentence
        failed = True
    if failed:
        raise _unreadable()
    return b"".join(parts)


def _size_of(f) -> int:
    size = None
    try:
        f.seek(0, 2)
        size = int(f.tell())
    except Exception:                                          # noqa: BLE001
        pass
    if size is None:
        raise _unreadable()
    return size


def _parse_fmt(body: bytes, size: int):
    """(kind, bits, channels, rate, block_align, extensible) of a fmt chunk, or a refusal."""
    if size < 16 or len(body) < 16:
        _refuse("bad_header")
    tag, channels, rate, _byte_rate, block_align, bits = struct.unpack("<HHIIHH", body[:16])
    extensible = False
    if tag == TAG_EXTENSIBLE:
        if size < 40 or len(body) < 40:
            _refuse("bad_header")
        extensible = True
        cb_size, valid_bits = struct.unpack("<HH", body[16:20])
        guid = body[24:40]
        if cb_size < 22 or valid_bits == 0 or valid_bits > bits:
            _refuse("bad_header")
        if guid == SUBFORMAT_PCM:
            tag = TAG_PCM
        elif guid == SUBFORMAT_FLOAT:
            tag = TAG_FLOAT
        else:
            tag = struct.unpack("<H", guid[:2])[0] if guid[2:] == _KS_TAIL else -1
    if tag == 6:
        _refuse("alaw")
    if tag == 7:
        _refuse("mulaw")
    if tag not in (TAG_PCM, TAG_FLOAT):
        _refuse("unsupported_format", "This WAV file uses a sound format that GazeWake cannot read"
                + (f" (format code {tag})" if tag >= 0 else "")
                + ". It reads PCM files (8, 16, 24 and 32 bit) and floating-point files (32 and 64 bit).")
    kind = "pcm" if tag == TAG_PCM else "float"
    if not 1 <= channels <= MAX_CHANNELS:
        _refuse("channels", f"This file has {channels} channels. GazeWake reads files with 1 to {MAX_CHANNELS} channels.")
    if not MIN_RATE_HZ <= rate <= MAX_RATE_HZ:
        _refuse("rate", f"The sampling rate of this file ({rate} Hz) is outside the range GazeWake reads ({MIN_RATE_HZ} to {MAX_RATE_HZ} Hz).")
    if bits not in (PCM_BITS if kind == "pcm" else FLOAT_BITS):
        _refuse("bits", f"This file stores {bits} bits per sample, which GazeWake cannot read. It reads "
                + ("8, 16, 24 and 32 bit" if kind == "pcm" else "32 and 64 bit") + (" PCM" if kind == "pcm" else " floating-point") + " files.")
    if block_align != channels * (bits // 8):
        _refuse("bad_header")
    return kind, bits, channels, rate, block_align, extensible


def read_header(f) -> WavInfo:
    """Read and check the header of the WAV file behind the opened handle `f`; returns a WavInfo or raises WavError. Reads no sound."""
    size = _size_of(f)
    head = _read_at(f, 0, 12)
    if len(head) < 12:
        _refuse("not_wav")
    magic = head[:4]
    if magic in (b"RF64", b"BW64"):
        _refuse("rf64")
    if magic == b"RIFX":
        _refuse("big_endian")
    if head[4:8] == b"ftyp" or head[:3] == b"ID3" or magic in (b"OggS", b"fLaC") or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        _refuse("compressed_container")
    if magic != b"RIFF" or head[8:12] != b"WAVE":
        _refuse("not_wav")
    riff_size = struct.unpack("<I", head[4:8])[0]

    fmt = None
    data_offset = claimed = None
    pos = 12
    for _ in range(MAX_HEADER_CHUNKS):
        piece = _read_at(f, pos, 8)
        if len(piece) < 8:
            break
        cid, csize = struct.unpack("<4sI", piece)
        body = pos + 8
        if cid == b"fmt ":
            if body + csize > size:
                _refuse("bad_header")
            if fmt is None:
                fmt = _parse_fmt(_read_at(f, body, min(csize, 40)), csize)
        elif cid == b"data":
            if fmt is None:
                _refuse("bad_header")
            data_offset, claimed = body, csize
            break
        pos = body + csize + (csize & 1)                        # an odd-sized chunk is followed by one padding byte that its size does not count
    else:
        _refuse("too_many_parts")
    if data_offset is None:
        _refuse("bad_header" if fmt is None else "empty")

    kind, bits, channels, rate, block_align, extensible = fmt
    limit_frames = MAX_AUDIO_S * rate
    available = max(0, size - data_offset)
    notes = []
    streamed = claimed == 0xFFFFFFFF or (claimed == 0 and riff_size <= data_offset - 8)
    if streamed:
        used = available
        notes.append(NOTE_STREAMED)
    else:
        if claimed // block_align > limit_frames:
            _refuse("too_long", too_long_sentence())
        used = min(claimed, available)
        if claimed > available:
            notes.append(NOTE_CUT_OFF)
    frames = used // block_align
    if frames == 0:
        _refuse("empty")
    if frames > limit_frames:
        _refuse("too_long", too_long_sentence())
    return WavInfo(kind=kind, bits=bits, channels=channels, rate_hz=rate, block_align=block_align, extensible=extensible, data_offset=data_offset,
                   data_bytes=frames * block_align, frames=frames, duration_s=frames / rate, file_size=size, notes=tuple(notes))


def _sum_channels(seq, channels: int):
    """The per-frame sums over interleaved channels (a list of numbers, or seq itself for one channel)."""
    if channels == 1:
        return seq
    acc = list(map(add, seq[0::channels], seq[1::channels]))
    for k in range(2, channels):
        acc = list(map(add, acc, seq[k::channels]))
    return acc


def _fixed(v: float) -> float:
    if v != v or v in (math.inf, -math.inf):
        return 0.0
    return FLOAT_LIMIT if v > FLOAT_LIMIT else (-FLOAT_LIMIT if v < -FLOAT_LIMIT else v)


def _clean_floats(a: array) -> array:
    """A float sample that is NaN or infinite becomes 0.0; one beyond +-FLOAT_LIMIT is cut to it. The common case (nothing wrong) costs three C-speed passes."""
    if math.isfinite(sum(a)) and max(a) <= FLOAT_LIMIT and min(a) >= -FLOAT_LIMIT:
        return a
    return array("d", map(_fixed, a))


def decode_block(raw: bytes, info: WavInfo) -> array:
    """The frames in `raw` (whole frames only) as one array('d') of mono samples in -1..1: the channels averaged."""
    c = info.channels
    n = len(raw) // info.block_align
    if n == 0:
        return array("d")
    raw = raw[:n * info.block_align]
    bits = info.bits
    if info.kind == "float":
        a = array("f" if bits == 32 else "d")
        a.frombytes(raw)
        if _BIG:
            a.byteswap()
        a = _clean_floats(a)
        if c == 1:
            return array("d", a)
        return array("d", [v / c for v in _sum_channels(a, c)])
    if bits == 8:
        sums = _sum_channels(raw, c)
        offset, denom = 128 * c, 128.0 * c
        return array("d", [(v - offset) / denom for v in sums])
    if bits == 16:
        a = array("h")
        a.frombytes(raw)
    elif bits == 24:
        m = n * c
        padded = bytearray(4 * m)                                # the three bytes of a sample become the top three bytes of a 32-bit integer (the value times 256)
        padded[1::4] = raw[0::3]
        padded[2::4] = raw[1::3]
        padded[3::4] = raw[2::3]
        a = array(_INT32)
        a.frombytes(bytes(padded))
        bits = 32
    else:
        a = array(_INT32)
        a.frombytes(raw)
    if _BIG:
        a.byteswap()
    denom = float(1 << (bits - 1)) * c
    return array("d", [v / denom for v in _sum_channels(a, c)])


def iter_blocks(f, info: WavInfo, block_frames: int | None = None, guard=None):
    """Yield the sound of the file behind `f` (described by `info`, from read_header) as arrays of mono samples, `block_frames` frames at a time (default: BLOCK_S seconds,
    at most MAX_BLOCK_BYTES of the file). Seeks by itself, never closes `f`. Raises WavError('short_read') if the file ends before info.frames frames were delivered.
    `guard`, when given, is called with no arguments BEFORE every block is read (the add-on passes its confirmation check there); whatever it raises ends the iteration and reaches
    the caller unchanged, and the block is neither read nor decoded."""
    if block_frames is None:
        block_frames = min(int(BLOCK_S * info.rate_hz), MAX_BLOCK_BYTES // info.block_align)
    block_frames = max(1, int(block_frames))
    left = info.frames
    pos = info.data_offset
    while left > 0:
        want = min(block_frames, left)
        if guard is not None:
            guard()
        raw = _read_at(f, pos, want * info.block_align)
        if len(raw) < want * info.block_align:
            _refuse("short_read")
        pos += want * info.block_align
        left -= want
        hook = decode_hook
        if hook is not None:
            hook(want)
        block = None
        try:
            block = decode_block(raw, info)
        except Exception:                                      # noqa: BLE001 - nothing technical reaches the page
            pass
        if block is None:
            _refuse("bad_header")
        yield block


class WavAudio:
    """The shape the sound engine works with: rate_hz, channels, frames, duration_s and blocks(block_frames=None) -> an iterator of array('d') mono blocks.
    Building one reads and checks the header (no sound); blocks() decodes. The handle stays the caller's: nothing here closes it. `guard` is passed on to iter_blocks()."""

    def __init__(self, f, guard=None):
        self._f = f
        self._guard = guard
        self.info = read_header(f)
        self.rate_hz = self.info.rate_hz
        self.channels = self.info.channels
        self.frames = self.info.frames
        self.duration_s = self.info.duration_s

    def blocks(self, block_frames: int | None = None):
        return iter_blocks(self._f, self.info, block_frames, self._guard)


def open_audio(f, guard=None) -> WavAudio:
    """WavAudio over the opened handle `f`; raises WavError (a plain refusal) for a file that cannot be read. `guard`: see iter_blocks()."""
    return WavAudio(f, guard)
