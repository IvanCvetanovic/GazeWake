"""A made-up WAV file builder, signal generators and independent oracles for the tests of the sound-estimate add-on (reader and baseline engine).
Imports NOTHING from `gazewake`: whatever the program reads is built here, byte by byte, from the file format, and every expected value is worked out from what the builder wrote.
No recording, no person, no sound that ever existed: tones, buzz and seeded noise only. (This module is a test helper: it is not part of a release.)

Reusable by other tests (the module is import-safe and starts nothing):
  build_wav(samples, *, kind="pcm", bits=16, rate=16000, channels=1, extensible=False, valid_bits=None, before_fmt=(), between=(), after_data=(), data_size=None,
            riff_size=None, drop_bytes=0, tag=None, guid=None, block_align=None, cb_size=None, pad_data=False) -> bytes
        `samples` is ONE flat list of floats in -1..1, the channels interleaved (frame 0 channel 0, frame 0 channel 1, ...). kind is "pcm" or "float"; bits 8/16/24/32 (pcm), 32/64 (float).
        before_fmt / between / after_data: lists of (4-byte id, payload) chunks put before the fmt chunk, between fmt and data, after the data (odd payloads get their padding byte).
        data_size / riff_size override the sizes written in the header (a streaming writer's 0 or 0xFFFFFFFF, or a claim that is too long); drop_bytes cuts that many bytes off the end.
        tag / guid / block_align / cb_size override single fields of the fmt chunk (for look-alikes and damaged headers).
  quantize(samples, kind, bits) -> list      the exact values a file of that format holds for `samples` (what the reader must give back, for any channel count that divides evenly)
  interleave(*channels) -> list              ONE signal per channel, joined frame by frame
  sine(freq, amp, seconds, rate, phase=0.0), buzz(f0, amp, seconds, rate, harmonics=8), noise(seed, rms, seconds, rate), silence(seconds, rate), dc(level, seconds, rate),
  concat(*parts), scale(sig, k), add_signals(a, b), ramp()                       signal generators (plain lists of floats)
  rms_dbfs(samples) / sine_dbfs(amp)         the level of a signal in dB below full scale, computed here (not by the program)
  oracle_pitch(samples, rate, fmin, fmax)    an INDEPENDENT pitch estimate (the YIN difference function at the full sampling rate, no decimation), None when no clear period is found
  rf64_bytes() rifx_bytes() alaw_wav() mulaw_wav() adpcm_wav() mp3_in_wav() container_bytes(brand) id3_bytes() ogg_bytes() ...  files that are not what they look like
  handles: RecordingHandle (logs every read), TrickleHandle (at most k bytes per read), VirtualHandle (a huge file that is mostly zeros, made up on demand), FailingHandle, UnseekableHandle
"""
import io
import math
import random
import struct

# the 14 bytes after the first two of the sub-format code in WAVE_FORMAT_EXTENSIBLE, as hex without dashes (never the text form of a GUID)
KS_TAIL = bytes.fromhex("000000001000800000aa00389b71")
GUID_PCM = struct.pack("<H", 1) + KS_TAIL
GUID_FLOAT = struct.pack("<H", 3) + KS_TAIL
FORMATS = (("pcm", 8), ("pcm", 16), ("pcm", 24), ("pcm", 32), ("float", 32), ("float", 64))


# ---------------------------------------------------------------------------------------------- bytes of a file
def chunk(cid: bytes, payload: bytes) -> bytes:
    assert len(cid) == 4
    return cid + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) % 2 else b"")


def quantize_one(v: float, kind: str, bits: int) -> float:
    if kind == "float":
        return struct.unpack("<f", struct.pack("<f", v))[0] if bits == 32 else float(v)
    top = 1 << (bits - 1)
    i = math.floor(v * top + 0.5)
    i = max(-top, min(top - 1, i))
    return i / top


def quantize(samples, kind: str, bits: int) -> list:
    return [quantize_one(v, kind, bits) for v in samples]


def encode_samples(samples, kind: str, bits: int) -> bytes:
    n = len(samples)
    if kind == "float":
        return struct.pack(f"<{n}{'f' if bits == 32 else 'd'}", *samples)
    top = 1 << (bits - 1)
    ints = [max(-top, min(top - 1, math.floor(v * top + 0.5))) for v in samples]
    if bits == 8:
        return bytes(i + 128 for i in ints)
    if bits == 16:
        return struct.pack(f"<{n}h", *ints)
    if bits == 24:
        return b"".join(i.to_bytes(3, "little", signed=True) for i in ints)
    return struct.pack(f"<{n}i", *ints)


def fmt_payload(kind: str, bits: int, rate: int, channels: int, *, extensible=False, valid_bits=None, tag=None, guid=None, block_align=None, cb_size=None) -> bytes:
    ba = channels * (bits // 8) if block_align is None else block_align
    base_tag = (3 if kind == "float" else 1) if tag is None else tag
    if extensible:
        sub = guid if guid is not None else (GUID_FLOAT if kind == "float" else GUID_PCM)
        return (struct.pack("<HHIIHH", 0xFFFE if tag is None else tag, channels, rate, (rate * ba) & 0xFFFFFFFF, ba, bits)
                + struct.pack("<HHI", 22 if cb_size is None else cb_size, bits if valid_bits is None else valid_bits, 3 if channels == 2 else 0) + sub)
    body = struct.pack("<HHIIHH", base_tag, channels, rate, (rate * ba) & 0xFFFFFFFF, ba, bits)
    return body if cb_size is None else body + struct.pack("<H", cb_size)


def build_wav(samples, *, kind="pcm", bits=16, rate=16000, channels=1, extensible=False, valid_bits=None, before_fmt=(), between=(), after_data=(), data_size=None,
              riff_size=None, drop_bytes=0, tag=None, guid=None, block_align=None, cb_size=None, pad_data=False) -> bytes:
    data = encode_samples(list(samples), kind, bits)
    body = b"WAVE"
    for cid, payload in before_fmt:
        body += chunk(cid, payload)
    body += chunk(b"fmt ", fmt_payload(kind, bits, rate, channels, extensible=extensible, valid_bits=valid_bits, tag=tag, guid=guid, block_align=block_align, cb_size=cb_size))
    for cid, payload in between:
        body += chunk(cid, payload)
    body += b"data" + struct.pack("<I", len(data) if data_size is None else data_size) + data + (b"\0" if pad_data and len(data) % 2 else b"")
    for cid, payload in after_data:
        body += chunk(cid, payload)
    whole = b"RIFF" + struct.pack("<I", len(body) if riff_size is None else riff_size) + body
    return whole[:len(whole) - drop_bytes] if drop_bytes else whole


def interleave(*channels) -> list:
    out = []
    for frame in zip(*channels):
        out.extend(frame)
    return out


# ---------------------------------------------------------------------------------------------- files that are not what they look like
def rf64_bytes(kind="pcm", bits=16, rate=16000, channels=1, frames=8) -> bytes:
    """The shape of an RF64 file: a ds64 chunk, then fmt and data with 0xFFFFFFFF sizes."""
    fmt = chunk(b"fmt ", fmt_payload(kind, bits, rate, channels))
    ds64 = chunk(b"ds64", struct.pack("<QQQI", 0, frames * channels * (bits // 8), frames, 0))
    return b"RF64" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE" + ds64 + fmt + b"data" + struct.pack("<I", 0xFFFFFFFF) + bytes(frames * channels * (bits // 8))


def bw64_bytes() -> bytes:
    return b"BW64" + rf64_bytes()[4:]


def rifx_bytes() -> bytes:
    return b"RIFX" + struct.pack(">I", 36) + b"WAVE" + chunk(b"fmt ", struct.pack(">HHIIHH", 1, 1, 16000, 32000, 2, 16)) + b"data" + struct.pack(">I", 0)


def coded_wav(tag: int, bits: int = 8, rate: int = 8000, channels: int = 1, frames: int = 16) -> bytes:
    """A WAV file whose fmt chunk names a coding that is not PCM or float (6 A-law, 7 mu-law, 2 ADPCM, 0x55 MP3 ...)."""
    return build_wav([0.0] * (frames * channels), kind="pcm", bits=8 if bits == 8 else 16, rate=rate, channels=channels, tag=tag)


def alaw_wav() -> bytes:
    return coded_wav(6)


def mulaw_wav() -> bytes:
    return coded_wav(7)


def adpcm_wav() -> bytes:
    return coded_wav(2, bits=16)


def mp3_in_wav() -> bytes:
    return coded_wav(0x55, bits=16, rate=44100)


def container_bytes(brand: bytes = b"M4A ") -> bytes:
    """The first bytes of an MPEG-4 style file (a size, 'ftyp', a brand): what a recording renamed to .wav starts with. brand b'M4A ' is audio, b'isom' is what a video starts with."""
    head = struct.pack(">I", 28) + b"ftyp" + brand + struct.pack(">I", 0) + b"M4A mp42isom"
    return head + struct.pack(">I", 8) + b"free" + bytes(64)


def id3_bytes() -> bytes:
    return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + bytes(64)


def ogg_bytes() -> bytes:
    return b"OggS\x00\x02" + bytes(64)


def flac_bytes() -> bytes:
    return b"fLaC\x00\x00\x00\x22" + bytes(64)


def random_bytes(seed: int, n: int = 200) -> bytes:
    rng = random.Random(seed)
    data = bytes(rng.randrange(256) for _ in range(n))
    return b"\x00" + data[1:]                                   # never starts with a sync byte or a magic by accident


# ---------------------------------------------------------------------------------------------- handles
class RecordingHandle(io.BytesIO):
    """An in-memory file that logs every read as (offset, requested length)."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.reads: list[tuple[int, int]] = []

    def read(self, n=-1):
        self.reads.append((self.tell(), n))
        return super().read(n)

    def bytes_read_in(self, start: int, stop: int) -> int:
        """How many bytes of [start, stop) were requested by reads (counted by the requested lengths, so it can only be too high, never too low)."""
        total = 0
        for off, n in self.reads:
            end = len(self.getvalue()) if n is None or n < 0 else off + n
            total += max(0, min(end, stop) - max(off, start))
        return total


class TrickleHandle(io.BytesIO):
    """Gives back at most `k` bytes per read, as a pipe or a slow network drive may."""

    def __init__(self, data: bytes, k: int = 3):
        super().__init__(data)
        self.k = k

    def read(self, n=-1):
        return super().read(self.k if n is None or n < 0 else min(n, self.k))


class VirtualHandle:
    """A file of any size that is never built: `head` bytes, then `data_len` zero bytes, then `tail` bytes, made up when read. For limits that are hours long."""

    def __init__(self, head: bytes, data_len: int, tail: bytes = b""):
        self.head, self.data_len, self.tail = head, data_len, tail
        self.size = len(head) + data_len + len(tail)
        self.pos = 0

    def seek(self, pos, whence=0):
        self.pos = {0: pos, 1: self.pos + pos, 2: self.size + pos}[whence]
        return self.pos

    def tell(self):
        return self.pos

    def read(self, n=-1):
        n = self.size - self.pos if n is None or n < 0 else min(n, max(0, self.size - self.pos))
        out = bytearray()
        a, b = self.pos, self.pos + n
        h = len(self.head)
        if a < h:
            out += self.head[a:min(b, h)]
        lo, hi = max(a, h), min(b, h + self.data_len)
        if hi > lo:
            out += bytes(hi - lo)
        t0 = h + self.data_len
        if b > t0:
            out += self.tail[max(a, t0) - t0:b - t0]
        self.pos = b
        return bytes(out)


def virtual_wav(frames: int, *, rate=16000, channels=1, bits=16, kind="pcm", claim_frames=None, data_size=None, extensible=False, tail=b"") -> VirtualHandle:
    """A WAV file of `frames` frames of silence that is never built in memory. claim_frames sets the data size the header states (default: frames); data_size sets the bytes
    written there directly (for the streaming writer's 0xFFFFFFFF)."""
    ba = channels * (bits // 8)
    claim = frames if claim_frames is None else claim_frames
    stated = claim * ba if data_size is None else data_size
    head = build_wav([], kind=kind, bits=bits, rate=rate, channels=channels, extensible=extensible, data_size=stated, riff_size=min(0xFFFFFFFF, 36 + stated))
    return VirtualHandle(head, frames * ba, tail)


class FailingHandle:
    """A handle whose every call fails with an error that carries a path (a canary): none of it may reach a message."""

    def __init__(self, canary: str):
        self.canary = canary

    def _fail(self, *a):
        raise OSError(5, "Access is denied", self.canary)

    seek = tell = read = _fail


class UnseekableHandle:
    def __init__(self, data: bytes):
        self._b = io.BytesIO(data)

    def read(self, n=-1):
        return self._b.read(n)

    def seek(self, *a):
        raise io.UnsupportedOperation("seek")

    def tell(self):
        raise io.UnsupportedOperation("tell")


# ---------------------------------------------------------------------------------------------- signals
def sine(freq: float, amp: float, seconds: float, rate: int, phase: float = 0.0) -> list:
    n = round(seconds * rate)
    w = 2.0 * math.pi * freq / rate
    return [amp * math.sin(w * i + phase) for i in range(n)]


def buzz(f0: float, amp: float, seconds: float, rate: int, harmonics: int = 8) -> list:
    """A harmonic series (1/k amplitudes) with the fundamental f0, scaled so that its largest value is `amp`."""
    n = round(seconds * rate)
    w = 2.0 * math.pi * f0 / rate
    raw = [sum(math.sin(w * k * i) / k for k in range(1, harmonics + 1)) for i in range(n)]
    peak = max(abs(v) for v in raw) or 1.0
    return [amp * v / peak for v in raw]


def noise(seed: int, rms: float, seconds: float, rate: int) -> list:
    rng = random.Random(seed)
    return [rng.gauss(0.0, rms) for _ in range(round(seconds * rate))]


def silence(seconds: float, rate: int) -> list:
    return [0.0] * round(seconds * rate)


def dc(level: float, seconds: float, rate: int) -> list:
    return [level] * round(seconds * rate)


def concat(*parts) -> list:
    out = []
    for p in parts:
        out.extend(p)
    return out


def scale(sig, k: float) -> list:
    return [v * k for v in sig]


def add_signals(a, b) -> list:
    return [x + y for x, y in zip(a, b)]


def ramp() -> list:
    """256 values k/128 for k = -128 .. 127: exactly representable in every format, so every format must decode them back unchanged."""
    return [k / 128 for k in range(-128, 128)]


# ---------------------------------------------------------------------------------------------- oracles
def rms_dbfs(samples, subtract_mean: bool = False) -> float:
    """20*log10 of the root-mean-square of `samples` (full scale = 1.0); -inf for silence. With subtract_mean the constant part (DC) is taken out first."""
    n = len(samples)
    m = sum(samples) / n if subtract_mean else 0.0
    ms = sum((v - m) ** 2 for v in samples) / n
    return -math.inf if ms <= 0 else 10.0 * math.log10(ms)


def sine_dbfs(amp: float) -> float:
    """The level of a sine of amplitude amp: 20*log10(amp / sqrt(2))."""
    return 20.0 * math.log10(amp / math.sqrt(2.0))


def oracle_pitch(samples, rate: int, fmin: float, fmax: float, threshold: float = 0.15):
    """YIN (difference function, cumulative mean normalisation, absolute threshold, parabolic refinement) at the full rate: the frequency in Hz, or None when no clear period is found.
    Deliberately a different method from the program's (normalised autocorrelation on a decimated signal), so that the two can check each other."""
    tmin, tmax = int(rate / fmax), int(math.ceil(rate / fmin))
    w = len(samples) - tmax - 1
    if w < tmax:
        return None
    d = [0.0] * (tmax + 2)
    for tau in range(1, tmax + 2):
        d[tau] = sum((samples[j] - samples[j + tau]) ** 2 for j in range(w))
    dn = [1.0] * (tmax + 2)
    run = 0.0
    for tau in range(1, tmax + 2):
        run += d[tau]
        dn[tau] = d[tau] * tau / run if run > 0 else 1.0
    tau = tmin
    while tau <= tmax:
        if dn[tau] < threshold:
            while tau + 1 <= tmax and dn[tau + 1] < dn[tau]:
                tau += 1
            a, b, c = dn[tau - 1], dn[tau], dn[tau + 1]
            den = a - 2 * b + c
            shift = 0.5 * (a - c) / den if den else 0.0
            return rate / (tau + shift)
        tau += 1
    return None
