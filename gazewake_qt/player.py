"""A frame-accurate video player core on PyAV, free of Qt (the thin QObject wrapper is gazewake_qt/player_qt.py).

What it does, and the rules it keeps:

* The video is read straight from the scene video inside the export zip, without unpacking it: the member is STORED, so its bytes are a plain range of the
  zip file (gazewake/zipmember.py finds the range). `ZipMemberFile` is a read-only, seekable file object over that range; PyAV reads from it. The zip is
  only ever opened for reading, nothing is written, extracted or cached on disk.
* The frame table (the presentation time of every video frame, in milliseconds: `world_timestamps.csv` of the export, or the sidecar of a test clip) is the
  truth about time. A decoded picture is given its number by its presentation time stamp (a dictionary of ticks of the video track), never by counting
  decoded pictures; the picture that belongs to a time is `FrameTable.index_at(ms)`, the latest frame that is not later than that time.
* Seeking is exact: seek to the key frame at or before the target, decode forward until the picture with the wanted number comes out. The key frames are
  read from the index of the MP4 (no picture data are read) when it has one entry per frame, else learned while decoding. Where a seek LANDS is measured, not
  assumed (PyAV 19.0.2, libavformat 63.1): in a stream with B-frames FFmpeg lands on a key frame only when the seek time is a little later than the key frame's presentation
  time (a seek to its decode time stamp, or even to its presentation time, can land one whole group too early, which decodes a whole extra group; a seek to the
  middle of the group lands on it). So the seek is aimed at the middle of the group of the key frame; if the first picture that comes out is already later
  than the target (the seek landed on the next key frame), it is repeated at the key frame's own time and then from earlier key frames.
* A cache of decoded pictures (YUV, as they come out of the decoder; limited by BYTES, not by a number of frames) makes stepping backwards fast: a cold seek keeps
  every picture of the group it had to decode, converting only the target to RGB. Pictures nearest to the target are kept longest.
* Playing is driven by a master clock on the wall clock (`MasterClock`, injectable for tests): at every poll the picture shown is the one the clock says,
  however many were skipped. The clock is re-anchored at every play, pause, seek and change of speed. The speed is 0.25 to 2.
* `PlayerThread` runs one `PlayerCore` on a worker thread (commands from any thread, pictures delivered by a callback on the worker thread). Waiting uses
  `time.sleep` (high resolution on Windows) for the last milliseconds, because `Event.wait(timeout)` has a granularity of about 16 ms there.

A `PlayerCore` is used by ONE thread at a time (it holds a demuxer and a decoder).
"""
from __future__ import annotations

import bisect
import collections
import hashlib
import io
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from typing import Callable

try:
    import av
except ImportError:                                  # the clock, the table and the cache still work; opening a video does not
    av = None

__all__ = ["ZipMemberFile", "open_source", "FrameTable", "MasterClock", "FrameCache", "Frame", "PlayerCore", "PlayerThread", "FrameError",
           "SPEED_MIN", "SPEED_MAX", "DEFAULT_CACHE_BYTES"]

SPEED_MIN, SPEED_MAX = 0.25, 2.0
DEFAULT_CACHE_BYTES = 256 * 1024 * 1024
DEFAULT_READ_BUFFER = 256 * 1024                     # bytes read from the zip at a time (the demuxer asks for 32 KB pieces)
SEEK_PENALTY_FRAMES = 6                              # what one container seek costs, counted in decoded pictures, when choosing between "go on" and "seek"
DEFAULT_GOP_GUESS = 30                               # pictures per key frame until the first ones have been met
EPS_MS = 1e-6                                        # one nanosecond: float noise in a table that was computed from integer nanoseconds


class FrameError(Exception):
    """A picture could not be produced (it is not in the video, or the video cannot be read). The message is a plain sentence."""


# --------------------------------------------------------------------------------------------------------- reading the video from the zip
class ZipMemberFile(io.RawIOBase):
    """Read-only, seekable file object over the bytes of one STORED member of a zip file (a `gazewake.zipmember.StoredMember`)."""

    def __init__(self, member):
        super().__init__()
        self._fh = open(member.zip_path, "rb", buffering=0)
        self._base, self._size, self._pos = int(member.offset), int(member.size), 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            pos = offset
        elif whence == io.SEEK_CUR:
            pos = self._pos + offset
        elif whence == io.SEEK_END:
            pos = self._size + offset
        else:
            raise ValueError(f"unknown whence {whence}")
        if pos < 0:
            raise ValueError("negative seek position")
        self._pos = pos
        return pos

    def readinto(self, buffer) -> int:
        view = memoryview(buffer).cast("B")
        n = max(0, min(len(view), self._size - self._pos))
        if n == 0:
            return 0
        self._fh.seek(self._base + self._pos)
        got = self._fh.readinto(view[:n]) or 0
        self._pos += got
        return got

    def close(self) -> None:
        if not self.closed:
            self._fh.close()
        super().close()


def open_source(source, buffer_size: int = DEFAULT_READ_BUFFER):
    """A buffered, seekable binary file object for `source`: a StoredMember (a video inside a zip), a path to a plain video file, or a callable that
    returns such an object (it is used as it is)."""
    if callable(source):
        return source()
    if hasattr(source, "zip_path") and hasattr(source, "offset"):
        return io.BufferedReader(ZipMemberFile(source), buffer_size)
    return open(source, "rb", buffering=buffer_size)


# --------------------------------------------------------------------------------------------------------- time
class FrameTable:
    """The presentation time of every frame in milliseconds, strictly increasing. Frame numbers are positions in this list."""

    def __init__(self, times_ms):
        self.t = [float(x) for x in times_ms]
        if not self.t:
            raise ValueError("the frame table is empty")
        if any(b <= a for a, b in zip(self.t, self.t[1:])):
            raise ValueError("the frame times must increase")

    def __len__(self) -> int:
        return len(self.t)

    def __getitem__(self, i: int) -> float:
        return self.t[i]

    def index_at(self, ms: float) -> int:
        """The frame shown at time `ms`: the latest frame whose time is not after `ms` (the first frame before the start, the last after the end)."""
        i = bisect.bisect_right(self.t, ms + EPS_MS) - 1
        return 0 if i < 0 else min(i, len(self.t) - 1)

    @property
    def duration_ms(self) -> float:
        """The end of the last frame: its time plus the length of the frame before it (33.3 ms for a single frame)."""
        return self.t[-1] + (self.t[-1] - self.t[-2] if len(self.t) > 1 else 1000.0 / 30.0)


class MasterClock:
    """The playing position on the wall clock: position = anchor + (now - wall anchor) * speed. Every change re-anchors, so nothing ever drifts or accumulates."""

    def __init__(self, now: Callable[[], float] = time.perf_counter):
        self._now = now
        self._speed, self._playing = 1.0, False
        self._media_ms, self._wall = 0.0, now()

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def speed(self) -> float:
        return self._speed

    def now(self) -> float:
        return self._now()

    def position_ms(self, now: float | None = None) -> float:
        if not self._playing:
            return self._media_ms
        return self._media_ms + ((self._now() if now is None else now) - self._wall) * 1000.0 * self._speed

    def set_position(self, ms: float) -> None:
        self._media_ms, self._wall = float(ms), self._now()

    def play(self) -> None:
        if not self._playing:
            self._wall, self._playing = self._now(), True

    def pause(self) -> None:
        self._media_ms, self._playing = self.position_ms(), False

    def set_speed(self, speed: float) -> None:
        if not SPEED_MIN <= speed <= SPEED_MAX:
            raise ValueError(f"the speed must be between {SPEED_MIN} and {SPEED_MAX}")
        self._media_ms, self._wall, self._speed = self.position_ms(), self._now(), float(speed)

    def wall_time_of(self, media_ms: float) -> float:
        """The wall clock time at which the playing position reaches `media_ms` (only meaningful while playing)."""
        return self._wall + (media_ms - self._media_ms) / (1000.0 * self._speed)


# --------------------------------------------------------------------------------------------------------- cache and pictures
def _frame_bytes(frame) -> int:
    return sum(p.buffer_size for p in frame.planes)


class FrameCache:
    """Decoded pictures by frame number, limited by a byte budget. Least recently used goes first; a cold seek inserts its pictures in decoding order, so the
    ones nearest to the target survive."""

    def __init__(self, budget_bytes: int = DEFAULT_CACHE_BYTES):
        self.budget = int(budget_bytes)
        self._d: collections.OrderedDict[int, tuple] = collections.OrderedDict()
        self.bytes = 0

    def __len__(self) -> int:
        return len(self._d)

    def __contains__(self, index: int) -> bool:
        return index in self._d

    def get(self, index: int):
        item = self._d.get(index)
        if item is None:
            return None
        self._d.move_to_end(index)
        return item[0]

    def put(self, index: int, frame) -> None:
        old = self._d.pop(index, None)
        if old is not None:
            self.bytes -= old[1]
        size = _frame_bytes(frame)
        self._d[index] = (frame, size)
        self.bytes += size
        while self.bytes > self.budget and len(self._d) > 1:
            _, (_, freed) = self._d.popitem(last=False)
            self.bytes -= freed

    def clear(self) -> None:
        self._d.clear()
        self.bytes = 0

    def indexes(self) -> list[int]:
        return sorted(self._d)


class Frame:
    """One picture handed to the consumer: its number, its time from the frame table and the RGB pixels (a PyAV rgb24 frame; rows may be padded to `stride`)."""
    __slots__ = ("index", "time_ms", "width", "height", "stride", "_rgb")

    def __init__(self, index: int, time_ms: float, rgb):
        plane = rgb.planes[0]
        self.index, self.time_ms, self.width, self.height, self.stride, self._rgb = index, time_ms, rgb.width, rgb.height, plane.line_size, rgb

    def view(self) -> memoryview:
        """The plane's memory, `stride * height` bytes, without a copy. Valid while this Frame is alive."""
        return memoryview(self._rgb.planes[0])

    def packed(self) -> bytes:
        """The pixels as `width * 3` bytes per row (no padding): the bytes that count when two pictures are compared."""
        view, row = self.view(), self.width * 3
        if self.stride == row:
            return bytes(view[:row * self.height])
        return b"".join(view[y * self.stride:y * self.stride + row] for y in range(self.height))

    def digest(self) -> str:
        """A hash of the exact pixels (to compare pictures without keeping them)."""
        h = hashlib.sha1(usedforsecurity=False)
        row = self.width * 3
        if self.stride == row:
            h.update(self.view()[:row * self.height])
        else:
            view = self.view()
            for y in range(self.height):
                h.update(view[y * self.stride:y * self.stride + row])
        return h.hexdigest()


@dataclass
class Stats:
    seeks: int = 0                # container seeks
    retries: int = 0              # seeks repeated from an earlier key frame (B-frame reordering)
    decoded: int = 0              # pictures that came out of the decoder
    converted: int = 0            # pictures converted to RGB
    cache_hits: int = 0
    cache_misses: int = 0
    unmatched: int = 0            # decoded pictures whose time stamp is not in the frame table
    delivered: int = 0            # pictures handed out by poll() while playing
    skipped: int = 0              # frames of the table that playing passed without showing them


# --------------------------------------------------------------------------------------------------------- the core
class PlayerCore:
    """Frame-accurate player on PyAV. `source`: a StoredMember (video inside a zip), a path or a callable (see open_source). `frame_ms`: the frame table.
    Methods that show a picture return a `Frame`. Not thread safe: use one thread (see PlayerThread)."""

    def __init__(self, source, frame_ms, *, cache_bytes: int = DEFAULT_CACHE_BYTES, clock: Callable[[], float] = time.perf_counter,
                 thread_type: str = "AUTO", thread_count: int = 0, loop: bool = False, read_buffer: int = DEFAULT_READ_BUFFER):
        if av is None:
            raise FrameError("PyAV (the 'av' package) is not installed.")
        self.table = FrameTable(frame_ms)
        self.clock = MasterClock(clock)
        self.cache = FrameCache(cache_bytes)
        self.stats = Stats()
        self.loop = loop
        self.ended = False
        self._file = open_source(source, read_buffer)
        try:
            self._container = av.open(self._file, mode="r")
            self._stream = self._container.streams.video[0]
        except (av.error.FFmpegError, IndexError) as e:
            self._file.close()
            raise FrameError(f"The video cannot be opened ({e.__class__.__name__}).") from None
        self._stream.thread_type, self._stream.thread_count = thread_type, thread_count
        tb = Fraction(self._stream.time_base)
        self._tick_ms = float(tb) * 1000.0
        self._ticks = [round(t / self._tick_ms) for t in self.table.t]
        self._tick_index = {tick: i for i, tick in enumerate(self._ticks)}
        self._unique_ticks = len(self._tick_index) == len(self._ticks)
        gaps = [b - a for a, b in zip(self._ticks, self._ticks[1:])]
        # A table made from nanosecond stamps agrees with the video's time stamps only to within a few microseconds (docs/ARCHITECTURE.md: 0.005 ms), which is
        # several ticks on a fine time base. A picture belongs to the frame whose table time is nearest, if that is within a quarter of the smallest spacing.
        self._match_tol = max(1, min(gaps) // 4) if gaps else 1
        self._pts_offset = 0
        self.width, self.height = self._stream.codec_context.width, self._stream.codec_context.height
        self._gen = None
        self._last_idx = -1
        self._first_idx = -1                          # the number of the first picture that came out after the last seek
        self._key_idx: list[int] = self._keys_from_index()          # frame numbers of key frames (sorted): from the MP4 index, then also those met while decoding
        self._index = 0                               # the picture last shown
        self._current: Frame | None = None
        self._rgb_cache: tuple[int, Frame] | None = None
        self._calibrate()
        self.seek_to_frame(0)
        self.stats = Stats()

    def _keys_from_index(self) -> list[int]:
        """Frame numbers of the key frames from the MP4's own index (sample table: no picture data are read). In a stream whose groups are closed, the key
        packet's place in decoding order is its frame number. Only trusted when the index has one entry per frame of the table; a first seek that contradicts it
        is handled by the retry in _seek_decode."""
        try:
            entries = list(self._stream.index_entries)
        except (AttributeError, av.error.FFmpegError):
            return []
        if len(entries) != len(self.table):
            return []
        return [i for i, e in enumerate(entries) if e.is_keyframe]

    # ---- facts
    @property
    def n_frames(self) -> int:
        return len(self.table)

    @property
    def index(self) -> int:
        return self._index

    @property
    def time_ms(self) -> float:
        return self.table[self._index]

    @property
    def duration_ms(self) -> float:
        return self.table.duration_ms

    @property
    def playing(self) -> bool:
        return self.clock.playing

    @property
    def speed(self) -> float:
        return self.clock.speed

    @property
    def key_frames(self) -> list[int]:
        return list(self._key_idx)

    @property
    def pts_offset_ticks(self) -> int:
        return self._pts_offset

    @property
    def threads(self) -> tuple[str, int]:
        return str(self._stream.thread_type).split(".")[-1], self._stream.codec_context.thread_count

    # ---- identifying and decoding pictures
    def _identify(self, frame) -> int | None:
        """The frame number of a decoded picture, from its presentation time stamp and the frame table."""
        if frame.pts is None:
            return None
        tick = frame.pts - self._pts_offset
        if self._unique_ticks:
            idx = self._tick_index.get(tick)
            if idx is not None:
                return idx
        i = bisect.bisect_left(self._ticks, tick)
        best = min((j for j in (i - 1, i) if 0 <= j < len(self._ticks)), key=lambda j: abs(self._ticks[j] - tick), default=None)
        return best if best is not None and abs(self._ticks[best] - tick) <= self._match_tol else None

    def _decode_gen(self):
        for packet in self._container.demux(self._stream):
            yield from packet.decode()

    def _restart(self, seek_tick: int) -> None:
        if self._gen is not None:
            self._gen.close()
        self._container.seek(int(seek_tick), stream=self._stream, backward=True, any_frame=False)
        self._first_idx = -1
        self._gen, self._last_idx = self._decode_gen(), -1
        self.stats.seeks += 1

    def _learn_key(self, idx: int, frame) -> None:
        """A key frame came out: remember its number."""
        if not frame.key_frame:
            return
        pos = bisect.bisect_left(self._key_idx, idx)
        if pos == len(self._key_idx) or self._key_idx[pos] != idx:
            self._key_idx.insert(pos, idx)

    def _pump(self, target: int, fresh: bool = False):
        """Decode forward, keeping every picture, until picture `target` comes out. Returns it, or None when the stream ends or has gone past it.
        `fresh`: this follows a seek, so the first picture shows whether the seek landed late (see _seek_decode)."""
        first = fresh
        for frame in self._gen:
            self.stats.decoded += 1
            idx = self._identify(frame)
            if idx is None:
                self.stats.unmatched += 1
                continue
            self._last_idx = idx
            self.cache.put(idx, frame)
            self._learn_key(idx, frame)
            if first:
                first, self._first_idx = False, idx
            if idx == target:
                return frame
            if idx > target:
                return None
        self._gen = None                                   # the stream ended
        return None

    def _key_at_or_before(self, target: int) -> int | None:
        pos = bisect.bisect_right(self._key_idx, target) - 1
        return self._key_idx[pos] if pos >= 0 else None

    def _gop_guess(self) -> int:
        gaps = [b - a for a, b in zip(self._key_idx, self._key_idx[1:])]
        return sorted(gaps)[len(gaps) // 2] if gaps else DEFAULT_GOP_GUESS

    def _should_continue(self, target: int) -> bool:
        """Go on decoding from where the decoder is, or seek? Whichever decodes fewer pictures."""
        if self._gen is None or self._last_idx < 0 or target <= self._last_idx:
            return False
        key = self._key_at_or_before(target)
        seek_cost = (target - key if key is not None else self._gop_guess() // 2) + SEEK_PENALTY_FRAMES
        return target - self._last_idx <= seek_cost

    def _aim_index(self, key: int) -> int:
        """The picture whose time a seek to the group of `key` is aimed at: the middle of the group (see the module text)."""
        pos = bisect.bisect_right(self._key_idx, key)
        end = self._key_idx[pos] if pos < len(self._key_idx) else self.n_frames
        return key + (end - key) // 2

    def _seek_decode(self, target: int):
        key = self._key_at_or_before(target)
        if key is None:                                         # key frames unknown: aim at the picture itself, then a little earlier each time
            aims = [target] + [max(0, target - 3 * i) for i in range(1, 5)] + [0]
        else:                                                   # middle of the group, the key frame itself, then earlier and earlier key frames
            aims, k = [self._aim_index(key), key], key
            for _ in range(4):
                k = self._key_at_or_before(k - 1) if k > 0 else None
                if k is None:
                    aims.append(0)
                    break
                aims.append(k)
        for index in aims:
            self._restart(self._ticks[index] + self._pts_offset)
            found = self._pump(target, fresh=True)
            if found is not None:
                return found
            if self._gen is None:
                break                                           # the stream ended without the picture
            self.stats.retries += 1                             # the first picture after the seek is already later than the target: the seek landed on the next key frame
        raise FrameError(f"Picture {target} of the video could not be found (the video and the frame table may not belong together).")

    def _decoded(self, target: int):
        frame = self.cache.get(target)
        if frame is not None:
            self.stats.cache_hits += 1
            return frame
        self.stats.cache_misses += 1
        if self._should_continue(target):
            frame = self._pump(target)
            if frame is not None:
                return frame
        return self._seek_decode(target)

    def _calibrate(self) -> None:
        """Decode the first picture and compare its time stamp with the table: a video track that does not start at the table's first time gets an offset."""
        self._restart(self._ticks[0])
        for frame in self._gen:
            if frame.pts is not None:
                diff = frame.pts - self._ticks[0]
                self._pts_offset = diff if abs(diff) > self._match_tol else 0          # a few ticks of difference are jitter of the table, not an offset
                break
        self._gen.close()
        self._gen = None

    def _show(self, index: int) -> Frame:
        if self._rgb_cache is not None and self._rgb_cache[0] == index:
            frame = self._rgb_cache[1]
        else:
            decoded = self._decoded(index)
            frame = Frame(index, self.table[index], decoded.reformat(format="rgb24"))
            self.stats.converted += 1
            self._rgb_cache = (index, frame)
        self._index, self._current = index, frame
        return frame

    # ---- seeking and stepping
    def seek_to_frame(self, i: int) -> Frame:
        """Show picture `i` (clamped to the video). The playing position becomes that picture's time."""
        i = max(0, min(int(i), self.n_frames - 1))
        self.ended = False
        self.clock.set_position(self.table[i])
        return self._show(i)

    def seek_to_time(self, ms: float) -> Frame:
        """Show the picture that belongs to time `ms` (the latest frame not after it). The playing position becomes `ms` (clamped to the video)."""
        self.ended = False
        i = self.table.index_at(ms)
        self.clock.set_position(max(0.0, min(float(ms), self.duration_ms)))
        return self._show(i)

    def step(self, n: int = 1) -> Frame:
        """Pause and move `n` pictures (negative: backwards) from the one that is shown."""
        self.clock.pause()
        return self.seek_to_frame(self._index + int(n))

    # ---- playing
    def play(self) -> None:
        if self._index >= self.n_frames - 1 and not self.loop and self.clock.position_ms() >= self.duration_ms - EPS_MS:
            self.clock.set_position(0.0)                    # play again from the start when it had ended
        self.ended = False
        self.clock.play()

    def pause(self) -> None:
        self.clock.pause()

    def set_speed(self, speed: float) -> None:
        self.clock.set_speed(speed)

    def poll(self) -> Frame | None:
        """While playing: the picture the clock says, if it is not the one that is shown (else None). Pictures passed in between are skipped and counted."""
        if not self.clock.playing:
            return None
        pos = self.clock.position_ms()
        if pos >= self.duration_ms:
            if self._index < self.n_frames - 1:                  # the last picture was never shown (the player was late): show it before the end
                return self._advance(self.n_frames - 1)
            if self.loop:
                self.clock.set_position(0.0)
                return self._advance(0)
            self.clock.set_position(self.duration_ms)
            self.clock.pause()
            self.ended = True
            return None
        target = self.table.index_at(pos)
        return None if target == self._index else self._advance(target)

    def _advance(self, target: int) -> Frame:
        previous = self._index
        frame = self._show(target)
        self.stats.delivered += 1
        if target > previous:
            self.stats.skipped += target - previous - 1
        return frame

    def next_due_in(self) -> float | None:
        """Seconds of wall time until the next picture is due (0 when it is overdue); None when not playing."""
        if not self.clock.playing:
            return None
        nxt = self._index + 1
        media = self.table[nxt] if nxt < self.n_frames else self.duration_ms
        return max(0.0, self.clock.wall_time_of(media) - self.clock.now())

    def close(self) -> None:
        if self._gen is not None:
            self._gen.close()
            self._gen = None
        self.cache.clear()
        self._rgb_cache = self._current = None
        try:
            self._container.close()
        finally:
            self._file.close()


# --------------------------------------------------------------------------------------------------------- a worker thread around the core
class PlayerThread:
    """Runs a PlayerCore on its own thread. Commands may come from any thread and are applied in order (a seek that a later seek makes useless is
    dropped, so dragging a slider cannot build a queue). Pictures arrive by `on_frame(Frame)` on the worker thread, `on_state(playing: bool)` when playing
    starts or stops, `on_end()` when the video ended, `on_error(Exception)` for a picture that could not be produced."""

    def __init__(self, core: PlayerCore, on_frame: Callable[[Frame], None], on_state: Callable[[bool], None] | None = None,
                 on_end: Callable[[], None] | None = None, on_error: Callable[[Exception], None] | None = None, name: str = "gazewake-player"):
        self.core = core
        self._on_frame, self._on_state, self._on_end, self._on_error = on_frame, on_state, on_end, on_error
        self._cmds: collections.deque = collections.deque()
        self._wake = threading.Event()
        self._closing = False
        self._playing_reported = False
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    # ---- commands (any thread)
    def _send(self, *cmd) -> None:
        self._cmds.append(cmd)
        self._wake.set()

    def seek_to_frame(self, i: int) -> None:
        self._send("seek_frame", int(i))

    def seek_to_time(self, ms: float) -> None:
        self._send("seek_time", float(ms))

    def step(self, n: int) -> None:
        self._send("step", int(n))

    def play(self) -> None:
        self._send("play")

    def pause(self) -> None:
        self._send("pause")

    def set_speed(self, speed: float) -> None:
        self._send("speed", float(speed))

    def refresh(self) -> None:
        """Deliver the picture that is shown once more (a consumer that was not listening yet)."""
        self._send("refresh")

    def close(self, timeout: float = 10.0) -> None:
        self._closing = True
        self._send("close")
        self._thread.join(timeout)

    # ---- the worker
    def _take(self) -> list:
        cmds = []
        while self._cmds:
            cmds.append(self._cmds.popleft())
        out = []
        for i, cmd in enumerate(cmds):
            if cmd[0] in ("seek_frame", "seek_time") and any(c[0] in ("seek_frame", "seek_time") for c in cmds[i + 1:]):
                continue                                         # a later seek replaces this one
            out.append(cmd)
        return out

    def _report_state(self) -> None:
        playing = self.core.playing
        if playing != self._playing_reported:
            self._playing_reported = playing
            if self._on_state:
                self._on_state(playing)

    def _fail(self, error: Exception) -> None:
        if self._on_error:
            try:
                self._on_error(error)
            except Exception:                                    # noqa: BLE001 - the error callback must not kill the thread either
                pass

    def _guard(self, fn, *args):
        try:
            return fn(*args)
        except Exception as e:                                   # noqa: BLE001 - a decoder fault must not kill the thread silently
            self._fail(e)
        return None

    def _deliver(self, frame: Frame) -> None:
        try:
            self._on_frame(frame)
        except Exception as e:                                   # noqa: BLE001 - a fault of the consumer is reported, the player goes on
            self._fail(e)

    def _apply(self, cmd) -> None:
        core, name = self.core, cmd[0]
        frame = None
        if name == "seek_frame":
            frame = self._guard(core.seek_to_frame, cmd[1])
        elif name == "seek_time":
            frame = self._guard(core.seek_to_time, cmd[1])
        elif name == "step":
            frame = self._guard(core.step, cmd[1])
        elif name == "play":
            core.play()
        elif name == "pause":
            core.pause()
            frame = core._current
        elif name == "speed":
            self._guard(core.set_speed, cmd[1])
        elif name == "refresh":
            frame = core._current
        if frame is not None:
            self._deliver(frame)
        self._report_state()

    def _run(self) -> None:
        core = self.core
        try:
            while not self._closing:
                for cmd in self._take():
                    if cmd[0] == "close":
                        return
                    self._apply(cmd)
                if core.playing:
                    try:
                        frame = core.poll()
                    except Exception as e:                       # noqa: BLE001 - a picture that cannot be made while playing: stop (the same error would come again at once)
                        core.pause()
                        self._fail(e)
                        self._report_state()
                        continue
                    if frame is not None:
                        self._deliver(frame)
                    if core.ended:
                        self._report_state()
                        if self._on_end:
                            self._on_end()
                        continue
                    self._wait_until_due(core.next_due_in())
                else:
                    self._report_state()
                    self._wake.wait()
                    self._wake.clear()
        finally:
            try:
                core.close()
            except Exception:                                    # noqa: BLE001
                pass

    def _wait_until_due(self, seconds: float | None) -> None:
        """Sleep until the next picture is due, looking at the command queue every few milliseconds. Long sleeps in slices of at most 4 ms, the last
        ~1 ms is spent yielding: time.sleep has a resolution of about 0.5 ms here, Event.wait of about 16 ms."""
        if seconds is None:
            return
        end = time.perf_counter() + seconds
        while not self._cmds:
            remaining = end - time.perf_counter()
            if remaining <= 0:
                return
            if remaining > 0.0012:
                time.sleep(min(remaining - 0.0007, 0.004))
            else:
                time.sleep(0)
