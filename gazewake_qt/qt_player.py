"""A frame-accurate player on Qt Multimedia alone (QMediaPlayer + QVideoSink), with the same surface as `player_qt.QtPlayer`. No PyAV at run time.

    player = QtMultimediaPlayer.from_recording(rec)                # or QtMultimediaPlayer(rec.video, rec.frame_ms)
    player.frameReady.connect(show)                                # show(index: int, image: QImage, time_ms: float), runs in the GUI thread
    player.seekToFrame(120); player.step(1); player.play(); ...; player.close()
    player.settled.connect(...)                                    # the player is idle: the last request is answered (the shown index is the argument)
    player.unavailable.connect(...)                                # (index) a picture that was asked for cannot be shown; the picture before it stays on the screen
    player.warning.connect(...)                                    # (text) something about this video the user should be told (B-frames, colours, a video index that cannot be read)

What it does, and why (measured with gazewake_qt/qt_bench.py, see gazewake_qt/README.txt):

* The video is read in place from the stored member of the zip through `qt_device.ZipMemberDevice` (read-only). Nothing is extracted or written.
* Before Qt starts, the video's own index (the `moov` box, read by `mp4_info.py` from the standard library) is read: the number of pictures, whether pictures are stored
  out of order (B-frames), whether a key frame has pictures that are shown before it (open GOP), and the colour range. What follows from it (`mp4_info.decoding_advice`):
  a frame table with MORE rows than the video has pictures is refused at once ("the frame table has N rows but the video has M pictures", `failed`, every request answered
  with `unavailable`); a video that is full range, or whose range is unknown, is decoded by software (hardware decoding is about 11 of 255 off there); B-frames give a
  warning. Qt reads the choice between hardware and software decoding ONCE per process, when the first player starts: the choice is made only if no player has started
  yet; otherwise a video that needs software decoding is shown with a warning (colours), or, where hardware decoding can show a WRONG picture (leading pictures of an
  open GOP), refused. A picture is never shown wrongly without a message.
* A video that Qt cannot open makes the player `failed` (`failure` says why in plain words, `errorOccurred` carries it once): Qt's own error or the status InvalidMedia
  before the first picture (junk, an empty member, no index, a codec its FFmpeg refuses), a source that cannot be read (the zip is gone: the constructor does not raise),
  or the open timeout: nothing has been READ from the video for OPEN_TIMEOUT_MS (every read resets it, so a slow but steady disk is not refused), or no picture within
  OPEN_CAP_MS whatever is read (the sentence says which of the two). Every request that is waiting and every later one is answered `unavailable` and then `settled`; a playing
  player gets `playingChanged(False)`.
* A video that is CUT SHORT (the index comes first, the pictures stop: a file that was cut, a zip that was cut after it was loaded) is not `failed`. From the index
  (`mp4_info.lost_pictures`: where every sample lies, compared with the bytes that exist) the player knows which pictures cannot be shown: a request for one is answered at
  once, `unavailable` after a plain error ("the video file ends here: it was cut short", also `unavailable_reason(index)`), without a seek and without a timeout; the pictures
  before the cut keep working exactly. The device given to Qt ends where the part that is complete ends (the first sample of any track that is not completely there), so that
  Qt sees the end of a video and not half a picture: its demuxer otherwise reports "Demuxing failed" (before the first picture, which would refuse the whole video, or
  later) and keeps the last pictures of a video with B-frames in its decoder. The rule is conservative: a picture is lost when its own sample or any sample it needs (from
  the key frame that starts its group of pictures; in a video with an open GOP also the group before) is not there. A cut that leaves no picture refuses the video at once.
  A cut takes away the END of the file and nothing else: a sample that claims more bytes than the file has although a whole sample lies after it is the index lying (a
  damaged size), not a cut, and hides no picture (`Lost.ignored`; a missing sample that starts beyond the end of the file is no cut either, `Lost.is_cut`). The cut handling
  assumes that the sound and the pictures are INTERLEAVED in time (the study's recordings alternate chunk by chunk): a file that is cut short and keeps its sound in a block
  apart from its pictures (`mp4_info.sound_is_apart`: one kind written more than INTERLEAVE_MAX_S ahead of the other) is `failed` at open with one plain sentence
  (`mp4_info.CUT_AND_APART`) before Qt is started; a WHOLE file with that layout plays as any other.
* A video whose index says more than 8 bits per colour (H.264 High 10, H.265 Main 10) is `failed` at open with one plain sentence (`mp4_info.BIT_DEPTH_REFUSED`): Qt delivers
  such pictures as YUV420P10 and `QVideoFrame.toImage()` cannot convert them, so no picture could ever be shown (each request took 4 seeks of 8 s). The reader of the index never
  raises (`read_video_info` returns (None, why) whatever the index does: a crafted count, memory that runs out), and every count in the index is checked before anything is made.
* Time and number come from the export's frame table (`player.FrameTable`, reused). A decoded picture (QVideoFrame) is given its number by its start time: the
  frame of the table that is nearest, if that is within a quarter of the smallest spacing (`match_start`). A picture that matches no frame is counted
  (`stats.unmatched`), reported through `errorOccurred` and is NEVER shown or kept. The first picture after open is frame 0: if the video track starts at another
  time than the table, that difference becomes an offset.
* `QMediaPlayer.setPosition` is NOT frame exact (it takes whole milliseconds, and Qt chooses the picture by the picture's own duration, which is the spacing of the
  DECODE time stamps: in a stream with B-frames and a varying frame rate it lands one picture early or late in 10 to 50 % of the seeks). So every request is
  closed loop: the picture that arrives is identified by its start time, and the player never shows it as another frame. A seek is aimed a few frames BEFORE the
  wanted picture; then the decoder is run forward ("nudge": playing at 16x, paused again when the wanted picture has arrived), which costs a few milliseconds.
  Every picture that arrives is identified and kept (a short run may overshoot by a picture or two). Qt drops pictures that are late, which at 16x on a busy PC
  can be the wanted one: then the run forward is repeated slower (4x, then 1x; `stats.nudge_skips`), and a landing after the wanted picture is repaired by a new
  seek aimed earlier (`stats.retries`). A goal gets at most MAX_SEEKS_PER_GOAL seeks: after that the request ends with a plain error and `unavailable(index)` and nothing
  is shown in its place (the picture that was on the screen stays). There is no other retry logic on top of Qt.
* Playing on after a pause or a seek is a positioning goal that is never shown: Qt must be at most POS_BACK pictures before the shown picture (then the pictures
  that Qt delivers up to the shown one are passed over) or at most CATCHUP_MAX pictures after it with all of them in the cache (then those are shown first). Qt that is
  ahead of that is seeked back; if even that fails MAX_SEEKS_PER_GOAL times, the player says so and plays from where Qt is.
* A small cache of converted pictures (QImage, byte budget, nearest to the playhead kept longest) makes stepping back fast; it is a SPEED cache, exactness does
  not depend on it (the tests run with and without). A backward step that is not cached seeks BACKFILL pictures earlier and nudges forward, so the next
  BACKFILL-1 steps back are cache hits. It costs `frame_bytes` per picture (RGB32: 4 bytes a pixel, 7.7 MB at 1600 x 1200) and holds `cache_bytes // frame_bytes`.
* Threads: Qt's own threads run no Python of ours except the zip reader (`ZipMemberDevice.readData`, called by Qt's demuxer). The QVideoFrame -> QImage
  conversion runs on ONE QThread of Qt's (a `_Converter` object moved to it; Qt releases the GIL in toImage); everything else runs in the GUI thread. It MUST be a
  Qt-owned thread, never a `threading.Thread`: on the real Windows platform plugin `QVideoFrame.toImage()` makes Qt Multimedia create a thread-local D3D11 `QRhi` for
  the calling thread, and when a thread that Qt does not own ends, Qt destroys that object from the thread-detach callback, inside the Windows loader lock; the
  graphics driver on the measured PC (AMD) then waits there for one of its own threads, which needs the same lock to end: a deadlock that hung `close()` and the
  exit of the process in every run (offscreen has no such object, so it never showed there). A QThread ends through Qt's own finish path, which destroys the
  thread-local objects before the thread leaves, outside the lock. See gazewake_qt/README.txt, "close() on the real Windows platform".
  `close()` never calls a blocking Qt function with the GIL held (that hung the program in 1 of 3 test runs of an earlier design): it asks the converter thread to
  quit, deletes Qt's objects with deleteLater inside a nested event loop once that thread has ended, and returns when they are gone (`released`). The player also
  closes itself on `aboutToQuit`; a player that is dropped without `close()` has its thread asked to quit, and `atexit` waits for any that is left.
* Only requests that the user made are reported: nudges and repairs do not emit `playingChanged`; the last request wins (a seek in flight is waited for, then the
  newest request is served); one picture is emitted per answered request. `settled` is emitted when the player is idle: after the answer to the last request
  (a step during play pauses first, and the old picture's `settled` is not emitted before the answer).
* Qt owns the clock while playing (video with an audio output follows the audio). The speed is 0.25 to 2.

This module needs PySide6 (QtMultimedia); `player.py` (FrameTable, ZipMemberFile) needs nothing (it imports PyAV only if it is installed, and does not need it).
"""
from __future__ import annotations

import atexit
import bisect
import os
import struct
import time
import weakref
from dataclasses import dataclass, field

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink

from . import mp4_info
from .player import SPEED_MAX, SPEED_MIN, FrameTable, open_source
from .qt_device import ZipMemberDevice, available_length

__all__ = ["QtMultimediaPlayer", "match_start", "configure_decoding", "process_decoding", "Stats", "ImageCache", "DEFAULT_CACHE_BYTES"]

DEFAULT_CACHE_BYTES = 192 * 1024 * 1024
NUDGE_RATES = (16.0, 4.0, 1.0)       # playing speeds while the decoder is run forward to a picture: fast first; a slower one after Qt skipped the wanted picture
NUDGE_RECOVER = 20                   # successful runs forward before the next faster speed is tried again
NUDGE_MAX = 24                       # a picture up to this many pictures ahead of the decoder is reached by running forward, not by a seek
BACKFILL = 12                        # pictures behind a backward step that are converted and kept (the next steps back are cache hits)
KEEP_BEHIND = 2                      # pictures before a forward target that are kept too
KEEP_AHEAD = 2                       # pictures after a target that are kept when they arrive (a run forward may overshoot by one or two: the next step is then a hit)
MARGIN = 2                           # a seek is aimed this many pictures before the first picture that is wanted
POS_BACK = 2                         # playing on: Qt may be this many pictures before the shown one (the pictures up to the shown one are passed over)
CATCHUP_MAX = 4                      # playing on: Qt may be this many pictures after the shown one if all of them are in the cache (they are shown first)
LAND_WINDOW = 8                      # a picture that arrives after a seek counts as its landing when it is this near the aim (else it is stale)
MAX_RETRIES = 6
MAX_SEEKS_PER_GOAL = 4               # seeks (planned or repeated) for one request; then it is given up with an error
WATCHDOG_MS = 8000                   # no picture within this time after a seek or a nudge: ask again (an operation on a long group may need seconds)
OPEN_TIMEOUT_MS = 15000              # the open is declared failed when NOTHING has been read from the video for this long and no picture has arrived (progress counts: every read resets it)
OPEN_CAP_MS = 300000                 # ... and in any case when no picture has arrived after this long (5 minutes), however much is still being read: a decoder that reads for ever
CLOCK = time.monotonic               # what the open timeout measures with (a test replaces it by a clock that it advances by hand)
GATE_TIMEOUT_MS = 2000               # planning waits for the pictures on their way; if they do not come back within this time (a hung converter) it goes on without them
MAX_IN_FLIGHT = 2                    # while playing, pictures that may wait for the GUI thread; more are dropped (counted) instead of piling up
EPS_MS = 1e-6
ERROR_INTERVAL_S = 1.0               # at most one message per second about pictures that match no frame (all are counted)
HARDWARE_PIXEL_FORMATS = ("NV12", "NV21", "P010", "P016")        # what Qt's FFmpeg backend hands out from the graphics card (software decoding hands out YUV420P and the like)

_PROCESS: dict = {"mode": None}      # "software" / "hardware": what the first player of the process started with (Qt reads the choice once, then it is fixed)


def configure_decoding(hardware: bool | None) -> str:
    """Choose hardware (GPU) or software decoding for Qt's FFmpeg backend. Qt reads this ONCE, when the first QMediaPlayer of the process starts decoding, so call
    it before the first player is made. None leaves Qt's default (hardware where the PC offers it). Returns what is in force as a plain word."""
    if hardware is False:
        os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = "none"
    elif hardware is True:
        os.environ.pop("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", None)
    value = os.environ.get("QT_FFMPEG_DECODING_HW_DEVICE_TYPES")
    return "default" if value is None else ("software" if value.lower() in ("none", "") else f"hardware types: {value}")


def _env_mode() -> str:
    value = os.environ.get("QT_FFMPEG_DECODING_HW_DEVICE_TYPES")
    return "software" if value is not None and value.lower() in ("none", "") else "hardware"


def process_decoding() -> str | None:
    """"software" or "hardware" once a player of this process has started (Qt's choice is then fixed for the process), else None."""
    return _PROCESS["mode"]


def _span(ms: float) -> str:
    """A time limit in plain words: '5 minutes', '15 seconds', '0.3 seconds'."""
    seconds = ms / 1000.0
    if seconds >= 60 and abs(seconds / 60.0 - round(seconds / 60.0)) < 1e-9:
        minutes = round(seconds / 60.0)
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{seconds:g} second{'s' if seconds != 1 else ''}"


def match_start(times_ms, start_ms: float, tol_ms: float) -> int | None:
    """The number of the frame whose table time is nearest to `start_ms`, if that is within `tol_ms`; else None. (`times_ms` increases.)"""
    i = bisect.bisect_left(times_ms, start_ms)
    best, best_err = None, None
    for j in (i - 1, i):
        if 0 <= j < len(times_ms):
            err = abs(times_ms[j] - start_ms)
            if best_err is None or err < best_err:
                best, best_err = j, err
    return best if best is not None and best_err <= tol_ms else None


@dataclass
class Stats:
    seeks: int = 0                  # setPosition calls
    retries: int = 0                # seeks repeated for one request (a landing after the picture, or a seek that got no picture)
    nudges: int = 0                 # runs forward at one of NUDGE_RATES
    nudge_skips: int = 0            # a run forward passed the wanted picture without delivering it (Qt drops pictures that are late: a busy PC at 16x)
    landed: dict = field(default_factory=dict)       # landing picture number minus aim number -> how often
    late_landings: int = 0          # the landing was after the wanted picture
    delivered: int = 0              # pictures that arrived from Qt (converted or not)
    converted: int = 0              # pictures converted to QImage and kept
    cache_hits: int = 0
    cache_misses: int = 0
    unmatched: int = 0              # pictures whose start time belongs to no frame of the table
    stale: int = 0                  # pictures that arrived after a seek but far from where it was aimed
    cleared: int = 0                # empty pictures (Qt clears the sink at the end of the video)
    emitted: int = 0                # pictures given to the consumer
    dropped: int = 0                # not converted while playing because the GUI thread was behind
    skipped: int = 0                # frames of the table that playing passed without showing them
    timeouts: int = 0
    gate_timeouts: int = 0          # planning stopped waiting for pictures that did not come back from the converter thread
    convert_failed: int = 0
    goals: int = 0                  # requests by the user (seek, step)
    unavailable: int = 0            # requests that were given up: the picture could not be shown
    position_failed: int = 0        # playing on could not be positioned exactly and went on from where Qt was
    seek_ms: list = field(default_factory=list)      # time from setPosition to the landing picture (last 4000)


class ImageCache:
    """Converted pictures by frame number under a byte budget; when over, the picture farthest from the anchor (the playhead) goes first."""

    def __init__(self, budget_bytes: int = DEFAULT_CACHE_BYTES):
        self.budget = int(budget_bytes)
        self._d: dict[int, tuple[QImage, int]] = {}
        self.bytes = 0

    def __len__(self) -> int:
        return len(self._d)

    def __contains__(self, index: int) -> bool:
        return index in self._d

    def get(self, index: int):
        item = self._d.get(index)
        return None if item is None else item[0]

    def put(self, index: int, image: QImage, anchor: int) -> None:
        old = self._d.pop(index, None)
        if old is not None:
            self.bytes -= old[1]
        size = int(image.sizeInBytes())
        self._d[index] = (image, size)
        self.bytes += size
        while self.bytes > self.budget and len(self._d) > 1:
            victim = max((k for k in self._d if k != index and k != anchor), key=lambda k: abs(k - anchor), default=None)
            if victim is None:
                break
            self.bytes -= self._d.pop(victim)[1]

    def clear(self) -> None:
        self._d.clear()
        self.bytes = 0

    def indexes(self) -> list[int]:
        return sorted(self._d)


def read_video_info(source) -> tuple["mp4_info.Mp4Info | None", str | None]:
    """(the video's index facts, None) or (None, why it could not be read). `source` is what the player takes (a stored member of a zip, a path, a callable)."""
    try:
        f = open_source(source)
    except (OSError, ValueError) as e:
        return None, str(e) or "the video cannot be opened"
    try:
        return mp4_info.read_info(f), None
    except mp4_info.Mp4Error as e:
        return None, str(e)
    except (OSError, ValueError, struct.error) as e:
        return None, f"the video's index could not be read ({e})"
    except Exception as e:                                                        # noqa: BLE001 - whatever else an index does to the reader (the reader refuses with Mp4Error, but a player must be made anyway)
        return None, f"the video's index could not be read ({type(e).__name__})"
    finally:
        try:
            f.close()
        except (OSError, ValueError):
            pass


_LIVE_THREADS: list = []             # converter QThreads that have been started and not ended: a QThread that is destroyed while it runs makes Qt abort the process, so
                                     # they are kept here whatever happens to their player, and `atexit` ends them


class _Converter(QObject):
    """QVideoFrame -> QImage on a thread of Qt's (see the module text for why it must be one): `convert` is a slot that runs there, `done` goes back to the player."""
    done = Signal(int, QImage, float, float, bool)     # index (-1 cleared, -2 matches no frame), picture (null if not converted), start ms, end ms, counted

    def __init__(self, image_format: QImage.Format):
        super().__init__()
        self._fmt = image_format
        self.stopped = False                             # set by close(): what is still queued is dropped

    @Slot(int, QVideoFrame, float, float, bool)
    def convert(self, idx: int, frame: QVideoFrame, start_ms: float, end_ms: float, counted: bool) -> None:
        if self.stopped:
            return
        image = QImage()
        if counted:
            try:
                image = frame.toImage()
                if not image.isNull() and image.format() != self._fmt:
                    image = image.convertToFormat(self._fmt)
            except Exception:                                              # noqa: BLE001 - this thread must not die: the picture counts as not converted
                image = QImage()
        del frame
        if not self.stopped:
            try:
                self.done.emit(idx, image, start_ms, end_ms, counted)
            except RuntimeError:                                            # the player is being deleted
                pass


class _Jobs:
    """`put((index, frame or None, start_ms, end_ms))` hands a picture to the converter thread, in order. (This was a queue.SimpleQueue in front of a Python thread; the
    name and the call are kept because the tests put jobs in by hand.) It holds the player weakly, so that a dropped player is not kept alive by it."""

    def __init__(self, player):
        self._player = weakref.ref(player)

    def put(self, job) -> None:
        player = self._player()
        if job is None or player is None:
            return
        idx, frame, start_ms, end_ms = job
        player._to_converter.emit(idx, frame if frame is not None else QVideoFrame(), float(start_ms), float(end_ms), frame is not None)


def _abandon(thread: QThread, converter: _Converter) -> None:
    """A player that was dropped without close(): drop what is queued and ask its thread to end (the thread stays in `_LIVE_THREADS` until `atexit` or a later prune)."""
    converter.stopped = True
    try:
        thread.quit()
    except RuntimeError:
        pass


def _prune_threads() -> None:
    _LIVE_THREADS[:] = [t for t in _LIVE_THREADS if not t.isFinished()]


@atexit.register
def _end_threads() -> None:
    """Python is shutting down: every converter thread that is still running is asked to quit and waited for (bounded), so that no QThread is destroyed running."""
    for thread in list(_LIVE_THREADS):
        try:
            thread.quit()
            thread.wait(3000)
        except RuntimeError:
            pass
    _prune_threads()


class QtMultimediaPlayer(QObject):
    frameReady = Signal(int, QImage, float)           # frame index, picture, time in ms from the frame table (GUI thread)
    playingChanged = Signal(bool)                      # the user's intent changed (play / pause / the end of the video); internal runs forward do not count
    finished = Signal()                                # the video played to its end (and does not loop)
    errorOccurred = Signal(str)
    settled = Signal(int)                              # idle while not playing: every request is answered; the argument is the index shown
    released = Signal()                                # close() is complete: Qt's player, sink and audio output are deleted and the zip is closed
    unavailable = Signal(int)                          # a picture that was asked for cannot be shown (it never arrives, or the player cannot open this video with this table)
    warning = Signal(str)                              # something about this video that the user should see (see `warnings`)
    _hop = Signal(int, QImage, float, float, bool)     # converter thread -> GUI thread: index (-1 cleared, -2 matches no frame), picture, start ms, end ms, counted
    _to_converter = Signal(int, QVideoFrame, float, float, bool)   # GUI thread -> converter thread (queued): index, picture (invalid if it is not to be converted), start ms, end ms, counted

    def __init__(self, source, frame_ms, parent: QObject | None = None, *, loop: bool = False, audio: str = "off", cache_bytes: int = DEFAULT_CACHE_BYTES,
                 exact: bool = True, hardware_decoding: bool | None = None, image_format: QImage.Format = QImage.Format.Format_RGB32):
        """`source`: a zipmember.StoredMember (video inside the zip, read in place) or a path. `frame_ms`: the frame table. `audio`: "off" (no audio output),
        "muted" (an output that is muted) or "on". `hardware_decoding`: None lets the video's index decide (software for full-range video, if no player has started yet),
        False / True insist. `exact=False` is a DIAGNOSTIC: the picture that a plain setPosition lands on is shown as the answer (still
        labelled by its own start time) and never corrected; the tests use it to show that the correction is what makes seeks exact."""
        super().__init__(parent)
        if audio not in ("off", "muted", "on"):
            raise ValueError("audio must be 'off', 'muted' or 'on'")
        self._table = FrameTable(frame_ms)
        self._n = len(self._table)
        self._failed: str | None = None
        self._messages: list[tuple[str, str]] = []     # ("warning" | "error", text) found at open; sent when the caller has had the chance to connect
        self._warnings: list[str] = []
        self.info, read_error = read_video_info(source)
        self._advice = mp4_info.decoding_advice(self.info, self._n, read_error)
        self.hardware_wanted = hardware_decoding
        if hardware_decoding is not None:
            configure_decoding(hardware_decoding)
        elif self._advice.needs_software and _PROCESS["mode"] is None:
            configure_decoding(False)
        if self._advice.errors:
            self._failed = self._advice.errors[0]
            self._messages.append(("error", self._failed))
        for text in self._advice.warnings:
            self._messages.append(("warning", text))
        self._lost: mp4_info.Lost | None = None        # a video that is cut short: which of its pictures cannot be shown (None: the video is whole, or its index does not say)
        self._device_end: int | None = None            # ... and where the part of it that is complete ends (the device given to Qt stops there: Qt sees a clean end of the video)
        self._last_playable = self._n - 1              # the last picture that can be shown (a video that is cut short ends on it)
        self._plan_for_a_cut_video(source)
        gaps = [b - a for a, b in zip(self._table.t, self._table.t[1:])]
        self._tol_ms = max(0.002, min(gaps) / 4.0) if gaps else 1.0
        self._off_ms = 0.0
        self._loop, self._exact, self._fmt = bool(loop), bool(exact), image_format
        self.stats = Stats()
        self._cache = ImageCache(cache_bytes)
        self._cursor = -1                              # the number of the picture that arrived last (Qt's place)
        self._shown = -1                               # the number of the picture emitted last
        self._last: tuple[int, QImage] | None = None
        self._goal: int | None = None                  # the picture the decoder must reach
        self._goal_emit = True                         # emit it (a request) or only get there (positioning before playing on)
        self._goal_fill = 0
        self._goal_seeks = 0                           # seeks made for the current goal (planned and repeated): at most MAX_SEEKS_PER_GOAL
        self._next_goal: int | None = None             # the newest request that arrived while Qt was busy with another one (that one is finished first: live scrubbing)
        self._goal_started = False                     # Qt has been sent towards the current goal (a seek or a run forward was started for it)
        self._retries = 0
        self._op: str | None = None                    # None, "seek" (waiting for the landing picture) or "nudge" (running forward)
        self._aim = 0
        self._nudge_hi = 0
        self._at_end = False                           # Qt is stopped at the end of the video: playing again restarts by a seek to the first picture
        self._nudge_level = 0                          # index into NUDGE_RATES
        self._nudge_ok = 0
        self._seek_t0 = 0.0
        self._want = (0, 0)                            # pictures in this range of numbers are converted when they arrive (the others only move the cursor)
        self._intent_play = False
        self._steady = False                           # Qt is playing and every picture that arrives is shown
        self._discard_upto = -1                        # playing on: pictures up to this number that Qt still delivers were shown before and are passed over
        self._skip_positioning = False                 # playing on could not be positioned: go on from where Qt is
        self._speed = 1.0
        self._ready = False
        self._open_t0 = 0.0                            # when the video was handed to Qt (CLOCK): the open timeout counts from here
        self._closed = False
        self._finish_pending = False
        self._settled = False
        self._first_frame = True
        self.pixel_format: str | None = None            # Qt's pixel format of the first picture (NV12 = hardware decoding, YUV420P = software), for the measurements
        self._hardware_in_use: bool | None = None       # known after the first picture
        self._last_error = 0.0
        self._pending = 0                              # pictures handed to the converter thread FOR CONVERSION and not yet back in the GUI thread (GUI thread only)
        self._jobs_pending = 0                         # every picture handed to the converter thread (converted or not) and not yet back: planning waits until it is 0
        self._released = False
        self._objects_gone = False                    # close(): Qt's player, sink and audio output are deleted and the zip is closed
        self._thread_gone = False                     # close(): the converter thread has ended
        self._deleting = False
        self._jobs = _Jobs(self)
        self._backfill = BACKFILL
        self.frame_bytes = 0
        self._hop.connect(self._arrived)

        name = os.path.basename(str(getattr(source, "name", None) or source)) if not callable(source) else "video.mp4"
        self._device: ZipMemberDevice | None = None
        try:
            self._device = ZipMemberDevice(source, end=self._device_end, clock=CLOCK)
        except Exception as e:                                                    # noqa: BLE001 - the zip or file is gone, unreadable, or the source is not one: say so, never raise into the GUI
            if self._failed is None:
                self._failed = f"The video cannot be read: {str(e) or type(e).__name__}"
                self._messages.append(("error", self._failed))
        self._mp = QMediaPlayer(self)
        self._sink = QVideoSink(self)
        self._mp.setVideoSink(self._sink)
        self._audio = None
        if audio != "off":
            self._audio = QAudioOutput(self)
            self._audio.setMuted(audio == "muted")
            self._mp.setAudioOutput(self._audio)
        if loop:
            self._mp.setLoops(QMediaPlayer.Loops.Infinite)
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._on_watchdog)
        self._gate_timer = QTimer(self)
        self._gate_timer.setSingleShot(True)
        self._gate_timer.timeout.connect(self._on_gate_timeout)
        self._sink.videoFrameChanged.connect(self._on_video_frame)                # Qt's video thread only queues the picture to the GUI thread (no Python in Qt's threads)
        self._converter = _Converter(self._fmt)                                    # the converter lives on a QThread of Qt's (see the module text): never a Python thread
        self._thread = QThread()
        self._thread.setObjectName("gazewake-convert")
        self._converter.moveToThread(self._thread)
        self._converter.done.connect(self._arrived)
        self._to_converter.connect(self._converter.convert)
        self._thread.finished.connect(self._on_converter_finished)
        _prune_threads()
        _LIVE_THREADS.append(self._thread)
        self._finalizer = weakref.finalize(self, _abandon, self._thread, self._converter)
        self._thread.start()
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)                                    # an application that quits without closing the player still shuts it down in order
        self._mp.mediaStatusChanged.connect(self._on_status)
        self._mp.errorOccurred.connect(self._on_qt_error)
        if self._messages:
            QTimer.singleShot(0, self._flush_messages)                             # nobody is connected yet: the messages go out on the next turn of the event loop
        if self._failed is None:
            self._open_t0 = CLOCK()
            self._watchdog.start(OPEN_TIMEOUT_MS)
            if _PROCESS["mode"] is None:
                _PROCESS["mode"] = _env_mode()                                     # Qt reads the choice now, when the first player starts decoding: it is fixed from here
            self._mp.setSourceDevice(self._device, QUrl.fromLocalFile("/" + (name or "video.mp4")))

    def _plan_for_a_cut_video(self, source) -> None:
        """A video file that ends before its pictures do (it was cut short: the index comes first, the pictures stop): from the index, which pictures are lost, and where the
        device that Qt reads from must end. Nothing is decoded and Qt is not asked. See `mp4_info.lost_pictures`."""
        length = available_length(source)
        if self.info is None or length is None:
            return
        lost = mp4_info.lost_pictures(self.info, length)
        if lost is None or not lost.is_cut:                                     # (whole, or only a lie of the index: a missing sample that starts beyond the end of the file is no cut)
            return
        if mp4_info.sound_is_apart(self.info):                                  # cut short AND the sound lies in a block apart from the pictures: Qt's demuxer reads the two in time order,
            if self._failed is None:                                            # so a cut anywhere makes it stop in front of pictures that exist (or refuse the whole video): said plainly at
                self._failed = mp4_info.CUT_AND_APART                           # open, before Qt is started, instead of answering by timeouts
                self._messages.append(("error", self._failed))
            return
        self._device_end = lost.end
        if not lost.count or lost.first is None or lost.first >= self._n:
            return                                                              # (only the end of the sound is missing, or only rows of the table that the video does not hold)
        self._lost = lost
        playable = [j for j in range(min(self._n, lost.pictures)) if not lost.lost[j]]
        if not playable:
            if self._failed is None:
                self._failed = "The video file ends before its first picture: it was cut short."
                self._messages.append(("error", self._failed))
            return
        self._last_playable = playable[-1]
        seconds = self._table[lost.first] / 1000.0
        if lost.count == lost.pictures - lost.first:                            # the lost pictures are the last ones
            text = (f"This video file is cut short: it holds {lost.intact} of its {lost.pictures} pictures, and the pictures from number {lost.first} on "
                    f"(about {seconds:.1f} s into the recording) cannot be shown.")
        else:                                                                   # (a video that stores its pictures out of order: a picture after the first lost one may be whole)
            text = (f"This video file is cut short: it holds {lost.intact} of its {lost.pictures} pictures. The first picture that cannot be shown is number {lost.first} "
                    f"(about {seconds:.1f} s into the recording), and {lost.count - 1} more cannot be shown either; some pictures after it can still be shown.")
        if self.info is not None and self.info.skipped:                         # (a track whose layout was not read cannot say where the complete part of the file ends)
            text += " " + " ".join(self.info.skipped)
        self._messages.append(("warning", text))

    def _is_lost(self, index: int) -> bool:
        return self._lost is not None and self._lost.is_lost(index)

    def unavailable_reason(self, index: int) -> str | None:
        """Why picture `index` can never be shown by this player, in plain words, or None when nothing is known against it (a number that is no picture has none)."""
        if not 0 <= index < self._n:
            return None
        if self._failed is not None:
            return self._failed
        return mp4_info.CUT_SHORT if self._is_lost(index) else None

    @classmethod
    def from_recording(cls, rec, parent: QObject | None = None, **options) -> "QtMultimediaPlayer":
        """A player for the scene video of a `data.Recording` (read straight from the zip)."""
        return cls(rec.video, rec.frame_ms, parent, **options)

    # ---- facts
    @property
    def core(self) -> "QtMultimediaPlayer":
        """The prototype's player had a core with `.stats`; this one is its own core (the selftest reads `player.core.stats.converted`)."""
        return self

    @property
    def frameCount(self) -> int:
        return self._n

    @property
    def durationMs(self) -> float:
        return self._table.duration_ms

    @property
    def dropped(self) -> int:
        return self.stats.dropped

    @property
    def emitted(self) -> int:
        return self.stats.emitted

    @property
    def shown(self) -> int:
        return self._shown

    @property
    def cursor(self) -> int:
        return self._cursor

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def failed(self) -> bool:
        """True when this video cannot be played with this frame table (or cannot be shown correctly in this process): `failure` says why; every request is answered
        with `unavailable`."""
        return self._failed is not None

    @property
    def failure(self) -> str | None:
        return self._failed

    @property
    def warnings(self) -> list[str]:
        """Every warning so far (the signal `warning` sends each one once, on the turn of the event loop after the player was made, or when it is found)."""
        return list(self._warnings)

    @property
    def decoding(self) -> str:
        """"software" or "hardware" once the first picture has arrived, else "unknown"."""
        return "unknown" if self._hardware_in_use is None else ("hardware" if self._hardware_in_use else "software")

    @property
    def isReleased(self) -> bool:
        """True once everything that close() deleted is gone: the Qt player, the sink, the audio output and the open zip (close() returns only then, or after its timeout)."""
        return self._released

    @property
    def isSettled(self) -> bool:
        return self._settled

    @property
    def playing(self) -> bool:
        return self._intent_play

    @property
    def speed(self) -> float:
        return self._speed

    @property
    def cache(self) -> ImageCache:
        return self._cache

    @property
    def media_player(self) -> QMediaPlayer:
        return self._mp

    @property
    def audio_output(self) -> QAudioOutput | None:
        return self._audio

    # ---- commands (GUI thread)
    @Slot(int)
    def seekToFrame(self, index: int) -> None:
        self._request(max(0, min(int(index), self._n - 1)))

    @Slot(float)
    def seekToTime(self, ms: float) -> None:
        self._request(self._table.index_at(float(ms)))

    @Slot(int)
    def step(self, n: int) -> None:
        """Pause and move `n` pictures (negative: backwards) from the picture that was asked for last (repeated steps add up before the pictures are there)."""
        base = self._next_goal if self._next_goal is not None else (self._goal if (self._goal is not None and self._goal_emit) else self._shown)
        base = max(0, self._cursor) if base < 0 else base
        self._set_paused(pump=False)                                           # the goal comes first: nothing may report "settled" for the old picture in between
        self._request(max(0, min(base + int(n), self._n - 1)))

    @Slot()
    def play(self) -> None:
        if self._closed or self._intent_play:
            return
        if self._failed is not None:
            self._error(f"The video cannot be played: {self._failed}")
            return
        self._intent_play = True
        self._settled = False
        self.playingChanged.emit(True)
        self._pump()

    @Slot()
    def pause(self) -> None:
        self._set_paused(pump=True)

    def _set_paused(self, pump: bool) -> None:
        if self._closed or not self._intent_play:
            return
        self._intent_play = False
        if self._goal is not None and not self._goal_emit and self._op is None:
            self._goal = None                                                   # playing on was still being positioned: that is not wanted any more
        if self._steady:
            self._leave_steady()
        self.playingChanged.emit(False)
        if pump:
            self._pump()

    @Slot(float)
    def setSpeed(self, speed: float) -> None:
        if not SPEED_MIN <= speed <= SPEED_MAX:
            self._error(f"The speed must be between {SPEED_MIN} and {SPEED_MAX}.")
            return
        self._speed = float(speed)
        if self._steady and not self._closed:
            self._mp.setPlaybackRate(self._speed)

    @Slot()
    def refresh(self) -> None:
        """Send the picture that is shown once more (for a view that connected after the first one came)."""
        if self._last is not None and not self._closed:
            idx, image = self._last
            self.frameReady.emit(idx, image, self._table[idx])

    @Slot()
    def close(self, timeout_ms: int = 10000) -> None:
        """Stop and release everything, and return when it is done (a nested event loop runs until the converter thread has ended and Qt's objects are deleted;
        `released` is emitted). If something does not end within `timeout_ms` the call returns anyway and `isReleased` stays False.

        Order: the converter thread is asked to quit (it holds copies of pictures: it is gone before the player's objects), then Qt's player, sink and audio output are
        deleted by deleteLater inside the nested loop, and the zip is closed last. Nothing here is a blocking Qt call made with the GIL held (an earlier design that stopped
        Qt's player by a blocking call from Python hung 1 of 3 runs of 40 open-play-close cycles: Qt's demux thread calls back into Python to read the zip). The converter
        thread must end through Qt's own thread-finish path (it is a QThread: see the module text), never as a Python thread that called toImage (the real hang of
        `close()` and of the process exit on the real Windows platform plugin). Never leave the process right after closing without this wait: Qt's threads would still
        be alive while Python shuts down (measured: a crash at exit in 1 of 3 runs). An application that quits without closing is covered by `aboutToQuit`, which
        closes the player the same way."""
        if self._closed:
            self._wait_released(timeout_ms)
            return
        self._closed = True
        self._watchdog.stop()
        self._gate_timer.stop()
        try:
            self._sink.videoFrameChanged.disconnect(self._on_video_frame)
        except (RuntimeError, TypeError):
            pass
        self._converter.stopped = True                                     # what is still queued for the converter is dropped
        self._cache.clear()
        self._last = None
        if QCoreApplication.instance() is None:                            # no event loop can run: end the thread by hand
            self._thread.quit()
            self._thread_gone = self._thread.wait(3000)
            self._finalizer.detach()
            _prune_threads()
            self._objects_deleted()
            return
        try:
            self._mp.destroyed.connect(self._objects_deleted)
        except RuntimeError:
            self._objects_deleted()
            return
        QTimer.singleShot(int(timeout_ms * 0.4), self._start_deleting)     # the converter did not end in time (a hung toImage): go on without it, as the first designs did
        self._thread.quit()                                                # `finished` arrives in the nested loop below, and starts the deletion
        self._wait_released(timeout_ms)

    @Slot()
    def _on_converter_finished(self) -> None:
        """GUI thread: the converter thread has left its event loop (what remains for it is the end of the thread itself, which `wait` covers)."""
        try:
            self._thread_gone = self._thread.wait(3000)
        except RuntimeError:
            self._thread_gone = True
        if self._thread_gone:
            self._finalizer.detach()
            _prune_threads()
        if self._closed:
            self._start_deleting()
            self._maybe_released()

    def _start_deleting(self) -> None:
        """Delete Qt's player, sink and audio output (once). Called from the nested loop of close(), so that the deletion is delivered to that loop."""
        if self._deleting:
            return
        self._deleting = True
        for obj in (self._mp, self._sink, self._audio):
            if obj is not None:
                try:
                    obj.deleteLater()
                except RuntimeError:
                    pass

    def _objects_deleted(self, *_args) -> None:
        if self._device is not None:
            self._device.close()
        self._objects_gone = True
        self._maybe_released()

    def _maybe_released(self) -> None:
        if self._released or not (self._objects_gone and self._thread_gone):
            return
        self._released = True
        try:
            self.released.emit()
        except RuntimeError:                                                # the process is exiting and this object is gone too
            pass

    def _wait_released(self, timeout_ms: int) -> None:
        if self._released or QCoreApplication.instance() is None:
            return
        loop = QEventLoop()
        self.released.connect(loop.quit)
        QTimer.singleShot(int(timeout_ms), loop.quit)                      # a bound on a failure, not a pause
        if not self._released:
            loop.exec()
        try:
            self.released.disconnect(loop.quit)
        except (RuntimeError, TypeError):
            pass

    # ---- messages
    def _flush_messages(self) -> None:
        pending, self._messages = self._messages, []
        for kind, text in pending:
            if self._closed:
                return
            if kind == "error":
                self._error(text)
            else:
                self._warn(text)

    def _warn(self, text: str) -> None:
        if text not in self._warnings:
            self._warnings.append(text)
        if not self._closed:
            self.warning.emit(text)

    def _fail(self, text: str) -> None:
        """This video cannot be shown (correctly) here: stop, say so ONCE, answer every request that is waiting (the one in progress and the newest one behind it) and every
        later one with `unavailable`, and `settled` after each; a playing player is told that it stopped (`playingChanged(False)`). Never raises."""
        if self._failed is not None:
            return
        self._failed = text
        waiting = [i for i in (self._goal if self._goal_emit else None, self._next_goal) if i is not None]
        was_playing = self._intent_play
        self._goal = self._next_goal = None
        self._op = None
        self._steady = False
        self._intent_play = False
        self._watchdog.stop()
        self._gate_timer.stop()
        try:
            self._mp.pause()
        except RuntimeError:
            pass
        self._error(text)
        if was_playing and not self._closed:
            self.playingChanged.emit(False)
        for index in dict.fromkeys(waiting):                                       # (once for each picture that was asked for)
            self._answer_unavailable(index)
        if was_playing and not waiting and not self._closed:                         # (a player that was playing is idle now: that is what `settled` says)
            self._settled = True
            self.settled.emit(self._shown)

    def _answer_unavailable(self, index: int) -> None:
        self.stats.unavailable += 1
        self._error(f"Picture {index} cannot be shown: {self._failed}")
        self.unavailable.emit(index)
        self._settled = True
        self.settled.emit(self._shown)

    # ---- the planner: called after every command and every event
    def _request(self, index: int) -> None:
        if self._closed:
            return
        self.stats.goals += 1
        if self._failed is not None:
            self._answer_unavailable(index)
            return
        self._settled = False
        if index in self._cache:
            self.stats.cache_hits += 1
        else:
            self.stats.cache_misses += 1
        self._at_end = False                                                   # whatever happened at the end, the user has chosen a place: playing goes on from there
        if self._goal is not None and self._goal_emit and self._goal_started:
            self._next_goal = index                                            # Qt is on its way to a picture that was asked for: finish that one (it is shown), then serve this
            return
        self._next_goal = None
        self._set_goal(index)
        self._pump()

    def _assign_goal(self, index: int, emit: bool, fill: int = 0) -> None:
        """The one place where a goal is set: a new goal starts with no retries, no seeks and nothing started."""
        self._goal, self._goal_emit, self._goal_fill = index, emit, fill
        self._retries, self._goal_seeks, self._goal_started = 0, 0, False

    def _set_goal(self, index: int) -> None:
        self._assign_goal(index, True, self._backfill if (self._shown >= 0 and 0 < self._shown - index <= self._backfill) else 0)

    def _promote_next(self) -> bool:
        """The request in progress is finished: the newest request that arrived meanwhile (if any) becomes the goal."""
        if self._next_goal is None:
            return False
        index, self._next_goal = self._next_goal, None
        self._set_goal(index)
        return True

    def _target(self, g: int) -> int:
        """The picture the decoder is run (or seeked) to for goal `g`: the picture itself, or for positioning before playing on the first one of the window."""
        return g if self._goal_emit else max(0, g - POS_BACK)

    def _in_window(self, shown: int) -> bool:
        return shown - POS_BACK <= self._cursor <= shown

    def _passed_over(self, idx: int) -> bool:
        """Playing on: is picture `idx` one that Qt delivers again although it was shown before? Only the pictures just below the shown one are (Qt was put at most POS_BACK
        pictures before it, and a late picture of the old run is the same: so the window is small). Pictures far below are not: after the wrap of a loop the numbers are low."""
        u = self._discard_upto
        return u >= 0 and u - POS_BACK - 1 <= idx <= u

    def _positioned(self, g: int) -> bool:
        """Is Qt in a place from which playing on starts right after picture `g`? Qt may be up to POS_BACK pictures before it, or up to CATCHUP_MAX after it when
        those pictures are in the cache (they are shown now, in order)."""
        if self._in_window(g):
            return True
        c = self._cursor
        if g < c <= g + CATCHUP_MAX and all(i in self._cache for i in range(g + 1, c + 1)):
            for i in range(g + 1, c + 1):
                self._emit(i, self._cache.get(i))
            return True
        return False

    def _answer_lost_goals(self) -> None:
        """A goal that is a request for a picture that the file does not hold (it is cut short) is answered at once: a plain error and `unavailable`, no seek, no waiting
        for a timeout. It is done here, where a goal becomes the one in progress, and not when the request is made: a request that comes while another one is still being
        served waits behind it (and is replaced by a newer one), as every request does, so the answers keep their order. Then the newest request that was waiting is served."""
        while self._goal is not None and self._goal_emit and not self._goal_started and self._is_lost(self._goal):
            g, self._goal = self._goal, None
            self.stats.unavailable += 1
            self._error(f"Picture {g} cannot be shown: {mp4_info.CUT_SHORT}.")
            self.unavailable.emit(g)
            self._promote_next()

    def _pump(self) -> None:
        if self._closed or self._failed is not None:
            return
        if self._lost is not None:
            self._answer_lost_goals()
            if self._goal is None and not self._ready and not self._intent_play:
                self._idle()                                                      # (nothing has opened yet and the only request was answered: it is settled)
        if not self._ready or self._op == "seek":
            return
        if self._jobs_pending > 0 and not self._steady and self._op != "nudge":
            if not self._gate_timer.isActive():
                self._gate_timer.start(GATE_TIMEOUT_MS)
            return                                                            # pictures are still on their way: plan when they are all here (_arrived calls _pump again)
        g = self._goal
        if g is not None:
            if self._goal_emit:
                hit = self._cache.get(g)
                if hit is not None:
                    self._emit(g, hit)
                    self._goal = g = None
                    if self._steady:
                        self._leave_steady()                                  # Qt went on playing from its old place: stop it, and play on from the picture just shown
                    if self._promote_next():
                        self._pump()
                        return
            elif self._positioned(g):
                self._goal = g = None
        if self._op == "nudge":
            if g is not None:
                t = self._target(g)
                if self._cursor < t <= self._cursor + NUDGE_MAX:
                    self._nudge_hi = max(self._nudge_hi, t)
                    self._want = (self._want[0], max(self._want[1], g + KEEP_AHEAD))
                else:
                    self._end_nudge()
                    self._pump()
            return
        if g is None:
            if self._intent_play:
                self._begin_steady()
            else:
                self._idle()
            return
        if self._steady:
            self._leave_steady()
        c, t = self._cursor, self._target(g)
        if 0 <= c < t <= c + NUDGE_MAX and self._mp.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self._start_nudge(g)
        else:
            self._start_seek(g)

    def _idle(self) -> None:
        if self._op is not None or self._goal is not None:
            return
        if self._finish_pending:
            self._finish_pending = False
            self.finished.emit()
        if not self._settled and not self._intent_play:
            self._settled = True
            self.settled.emit(self._shown)

    def _give_up(self, g: int) -> None:
        """The goal cannot be reached (Qt may not deliver the picture, or does not stay where it was put). A request: a plain error and `unavailable`, nothing is shown in
        its place and the picture that is on the screen stays. Positioning for playing on: a plain error, and playing goes on from where Qt is."""
        was_request = self._goal_emit
        self._goal = None
        self._op = None
        self._watchdog.stop()
        if was_request:
            self.stats.unavailable += 1
            self._error(f"Picture {g} of the video could not be shown (the video and the frame table may not belong together, or Qt may not deliver this picture).")
            self.unavailable.emit(g)
        else:
            self.stats.position_failed += 1
            self._skip_positioning = True
            self._error(f"Playing could not be started exactly after picture {g}; it goes on from the picture after the one Qt is at ({self._cursor}).")
        if self._promote_next():
            self._pump()
        elif self._intent_play and not self._steady:
            self._begin_steady()
        else:
            self._idle()

    # ---- moving Qt to a picture
    def _position_for(self, aim: int) -> int:
        """The millisecond that setPosition is given for aiming at picture `aim`: the middle of its time span, a little earlier on each retry."""
        t = self._table.t
        here = t[aim] + self._off_ms
        if aim + 1 < self._n:
            nxt = t[aim + 1] + self._off_ms
        else:
            nxt = here + (t[aim] - t[aim - 1] if aim > 0 else 1000.0 / 30.0)
        return int(here + (nxt - here) * 0.5 / (1 + self._retries))

    def _start_seek(self, g: int) -> None:
        if self._retries > MAX_RETRIES or self._goal_seeks >= MAX_SEEKS_PER_GOAL:
            self._give_up(g)
            return
        self._goal_seeks += 1
        fill = self._goal_fill if self._goal_emit else 0
        lo = max(0, g - fill)
        aim = g if not self._exact else max(0, lo - (MARGIN + 2 * self._retries))
        position = self._position_for(aim) if self._exact else int(self._table.t[g] + self._off_ms + 0.999999)
        self._goal_started = True
        self._want = (lo, g) if self._exact else (max(0, g - 3), g + 3)
        if self._exact and not self._goal_emit:
            self._want = (max(0, lo - POS_BACK), g + CATCHUP_MAX)             # a landing a little late is then shown from the cache (catch-up)
        self._op, self._aim = "seek", aim
        self._seek_t0 = time.perf_counter()
        self._watchdog.start(WATCHDOG_MS)
        was_stopped = self._mp.playbackState() == QMediaPlayer.PlaybackState.StoppedState
        self.stats.seeks += 1
        if self._goal_seeks > 1:
            self.stats.retries += 1
        self._mp.setPosition(position)
        if was_stopped:                                                    # in the stopped state (after the end) only setPosition + pause shows a picture
            self._mp.pause()

    def _start_nudge(self, g: int) -> None:
        t = self._target(g)
        keep = max(self._goal_fill if self._goal_emit else 0, KEEP_BEHIND)
        self._want = (max(self._cursor + 1, t - keep), g + (KEEP_AHEAD if self._goal_emit else CATCHUP_MAX))
        self._goal_started = True
        self._op, self._nudge_hi = "nudge", t
        self.stats.nudges += 1
        self._watchdog.start(WATCHDOG_MS)
        self._mp.setPlaybackRate(NUDGE_RATES[self._nudge_level])
        self._mp.play()

    def _end_nudge(self) -> None:
        self._mp.pause()
        self._mp.setPlaybackRate(self._speed)
        self._op = None
        self._watchdog.stop()

    def _begin_steady(self) -> None:
        if self._steady or self._op is not None or self._failed is not None:
            return
        if self._at_end and self._goal is None:
            self._at_end = False                                                # play at the end plays from the start (an explicit seek: no picture of the
            self._assign_goal(0, True, 0)                                       # old run that is still on its way can be taken for the new one)
            self._pump()
            return
        if self._shown >= 0 and self._goal is None and not self._skip_positioning and not self._in_window(self._shown):
            self._assign_goal(self._shown, False, 0)                            # play on from the picture that is shown: Qt must be a picture or two before it
            self._pump()
            return
        self._skip_positioning = False
        self._discard_upto = self._shown                                        # (Qt delivers the pictures up to the shown one again: they are passed over)
        self._want = (0, self._n)
        self._steady = True
        self._mp.setPlaybackRate(self._speed)
        self._mp.play()

    def _leave_steady(self) -> None:
        self._steady = False
        self._mp.pause()

    def _check_open(self) -> None:
        """No picture has arrived yet. The open is declared failed when nothing has been READ from the video for OPEN_TIMEOUT_MS (a video on a slow disk, a USB stick or a
        mapped network drive that is slow but steady keeps being read and is not refused), or, whatever is read, when OPEN_CAP_MS have passed since the start (a decoder that
        reads for ever and shows nothing). Else the check is made again when the earlier of the two limits can be reached. The sentence says which of the two happened."""
        now = CLOCK()
        read_at = self._device.last_read if self._device is not None else self._open_t0
        idle_ms = (now - max(self._open_t0, read_at)) * 1000.0
        elapsed_ms = (now - self._open_t0) * 1000.0
        if idle_ms >= OPEN_TIMEOUT_MS:
            self._fail(f"The video did not start: nothing was read from it for {_span(OPEN_TIMEOUT_MS)} and no picture arrived. It may be damaged, cut short, on a disk that "
                       f"has stopped answering, or in a format that Qt Multimedia cannot play.")
        elif elapsed_ms >= OPEN_CAP_MS:
            self._fail(f"The video did not start: no picture arrived within {_span(OPEN_CAP_MS)}, although it was still being read. It may be damaged or in a format that "
                       f"Qt Multimedia cannot play.")
        else:
            self._watchdog.start(max(1, int(min(OPEN_TIMEOUT_MS - idle_ms, OPEN_CAP_MS - elapsed_ms))))

    def _on_watchdog(self) -> None:
        if self._closed or self._failed is not None:
            return
        if not self._ready:
            self._check_open()
            return
        self.stats.timeouts += 1
        g = self._goal
        if self._op == "nudge":
            self._end_nudge()
        self._op = None
        if g is None:
            self._pump()
            return
        self._retries += 1
        if self._retries > MAX_RETRIES:
            self._give_up(g)
        else:
            self._pump()

    # ---- pictures from Qt
    def _on_video_frame(self, frame: QVideoFrame) -> None:
        """GUI thread (Qt's video thread only queued the picture): identify it by its start time, decide whether it is wanted, hand it to the converter thread.
        Every picture goes through the one converter thread, so the order in which they arrive is kept."""
        if self._closed or self._failed is not None:
            return
        if not frame.isValid():
            self._enqueue((-1, None, 0.0, 0.0))
            return
        start_ms, end_ms = frame.startTime() / 1000.0, frame.endTime() / 1000.0
        if self._first_frame and frame.startTime() >= 0:                      # the first picture after open IS frame 0: a video track that does not start at the
            self._first_frame = False                                         # table's first time gets an offset (a few microseconds of jitter do not)
            off = start_ms - self._table.t[0]
            self._off_ms = 0.0 if abs(off) <= self._tol_ms else off
            self.pixel_format = frame.pixelFormat().name
            self._check_decoding()
            if self._failed is not None:
                return
        idx = match_start(self._table.t, start_ms - self._off_ms, self._tol_ms) if frame.startTime() >= 0 else None
        if idx is None:
            self._enqueue((-2, None, start_ms, end_ms))
            return
        if self._op == "nudge" and idx >= self._nudge_hi:                        # the run forward is over: stop Qt NOW (not when the converted picture is back)
            self._nudge_over(idx)
        lo, hi = self._want
        convert = lo <= idx <= hi and not self._is_lost(idx)                       # (a picture of a cut video that lies beyond what exists is never shown or kept, whatever Qt makes of it)
        if convert and self._steady and self._passed_over(idx):
            convert = False                                                  # playing on: Qt delivers pictures that were shown before, they are passed over (not worth a conversion)
        if convert and self._steady and self._pending >= MAX_IN_FLIGHT:      # playing, and the converter or the GUI thread is behind: drop this one
            convert = False
            self.stats.dropped += 1
        if convert:
            self._pending += 1
        self._enqueue((idx, frame if convert else None, start_ms, end_ms))

    def _check_decoding(self) -> None:
        """The first picture says how Qt really decodes (the choice is made once per process): a video that needs software decoding but gets hardware decoding is
        told to the user; where hardware decoding can show a wrong PICTURE, it is not shown at all."""
        name = self.pixel_format or ""
        self._hardware_in_use = any(name.endswith(f) for f in HARDWARE_PIXEL_FORMATS)
        if self.hardware_wanted is False and self._hardware_in_use:
            self._warn("Software decoding was asked for, but this program already decodes on the graphics card: Qt makes that choice once per program run.")
        adv = self._advice
        if not (adv.needs_software and self._hardware_in_use):
            return
        why = "; ".join(adv.software)
        if adv.picture_risk:
            self._fail(f"This video cannot be shown correctly by decoding on the graphics card ({'; '.join(adv.picture_risk)}), and this program has already started decoding on "
                       f"the graphics card, so Qt cannot be switched to software decoding any more. Open this video first after starting the program, or start it with software "
                       f"decoding (gazewake_qt.qt_player.configure_decoding(False) before the first video).")
        else:
            self._warn(f"The colours of this video are not exact: it needs software decoding ({why}), but this program has already started decoding on the graphics card, "
                       f"which cannot be switched any more. Open this video first after starting the program, or start it with software decoding.")

    def _enqueue(self, job) -> None:
        self._jobs_pending += 1
        self._jobs.put(job)

    def _on_gate_timeout(self) -> None:
        if self._closed or self._jobs_pending <= 0:
            return
        self.stats.gate_timeouts += 1
        self._jobs_pending = 0                                                # (a late picture that does come back is handled like any other)
        self._pump()

    def _nudge_over(self, idx: int) -> None:
        """The first picture at or after the nudge's target has come out of Qt (`idx`): pause at once, and learn whether the target itself was delivered."""
        hi = self._nudge_hi
        self._end_nudge()
        g = self._goal
        if g is None:
            return
        reached = (idx == hi) if self._goal_emit else (idx <= g)               # (positioning: anywhere from the target to the shown picture is right)
        if reached:
            self._nudge_ok += 1
            if self._nudge_ok >= NUDGE_RECOVER and self._nudge_level:
                self._nudge_level, self._nudge_ok = self._nudge_level - 1, 0
        else:                                                                 # Qt passed the wanted picture without delivering it (Qt drops late pictures): slower next time
            self.stats.nudge_skips += 1
            self._nudge_level, self._nudge_ok = min(self._nudge_level + 1, len(NUDGE_RATES) - 1), 0
            self._retries += 1

    @Slot(int, QImage, float, float, bool)
    def _arrived(self, idx: int, image: QImage, start_ms: float, end_ms: float, counted: bool) -> None:
        if self._closed:
            return
        self._jobs_pending = max(0, self._jobs_pending - 1)
        if self._jobs_pending == 0:
            self._gate_timer.stop()
        has_image = not image.isNull()
        if counted:
            self._pending = max(0, self._pending - 1)
            if not has_image:
                self.stats.convert_failed += 1
        if self._failed is not None:
            return
        if idx == -1:
            self.stats.cleared += 1
            self._pump()
            return
        if idx == -2:
            self.stats.unmatched += 1
            now = time.monotonic()
            if now - self._last_error >= ERROR_INTERVAL_S:
                self._last_error = now
                self._error(f"A picture of the video (at {start_ms / 1000.0:.3f} s) belongs to no frame of the frame table, so it is not shown "
                            f"(the video and the frame table may not belong together).")
            self._pump()
            return
        self.stats.delivered += 1
        if self._op == "seek" and self._exact:
            if abs(idx - self._aim) > LAND_WINDOW + 4 * self._retries:
                self.stats.stale += 1                                         # a picture of an earlier run forward, not the landing of this seek
                if has_image:
                    self._keep(idx, image)
                return
            self._landed(idx)
        self._cursor = idx
        if has_image:
            self._keep(idx, image)
        if not self._ready:
            self._ready = True
            self._watchdog.stop()
            self.frame_bytes = int(image.sizeInBytes()) if has_image else 0
            if self.frame_bytes:
                self._backfill = max(1, min(BACKFILL, int(self._cache.budget // 2 // self.frame_bytes)))
            self._pump()
            return
        if self._op == "seek":
            if not self._exact:
                self._op = None
                self._watchdog.stop()
                if has_image:
                    self._emit(idx, image)
                self._goal = None
                self._pump()
                return
            self._op = None
            self._watchdog.stop()
            if self._goal is not None and idx > self._goal and not (self._goal_emit is False and idx == self._goal):
                self.stats.late_landings += 1
                self._retries += 1
            self._pump()
            return
        if self._op == "nudge":
            self._pump()                                                      # (the run forward is ended in _on_video_frame, when Qt delivers the goal)
            return
        if self._steady:
            if self._passed_over(idx):
                return                                                        # playing on: Qt delivers the pictures up to the shown one again, they were shown before
            self._discard_upto = -1
            if has_image:
                if self._shown >= 0 and idx > self._shown + 1:
                    self.stats.skipped += idx - self._shown - 1
                self._emit(idx, image)
            return
        self._pump()

    def _landed(self, idx: int) -> None:
        self._at_end = False
        rel = idx - self._aim
        self.stats.landed[rel] = self.stats.landed.get(rel, 0) + 1
        ms = (time.perf_counter() - self._seek_t0) * 1000.0
        self.stats.seek_ms.append(ms)
        if len(self.stats.seek_ms) > 4000:
            del self.stats.seek_ms[:1000]

    def _keep(self, idx: int, image: QImage) -> None:
        anchor = self._goal if self._goal is not None else max(self._shown, 0)
        self._cache.put(idx, image, anchor)
        self.stats.converted += 1

    def _emit(self, idx: int, image: QImage) -> None:
        self._shown, self._last = idx, (idx, image)
        self.stats.emitted += 1
        self.frameReady.emit(idx, image, self._table[idx])

    # ---- Qt's player
    def _on_status(self, status) -> None:
        if self._closed:
            return
        S = QMediaPlayer.MediaStatus
        if status == S.LoadedMedia and not self._ready and self._cursor < 0:
            self._mp.pause()                                                   # a picture is only delivered once the player is paused or playing
        elif status == S.EndOfMedia and not self._loop:
            self._on_end()
        elif status == S.InvalidMedia:
            self._cannot_open(None)

    def _on_end(self) -> None:
        if self._failed is not None:
            return
        if self._op == "nudge":                                                # the nudge ran to the end of the video: the last picture is the goal's best
            self._op = None
            self._watchdog.stop()
        was_playing = self._intent_play
        self._steady = False
        self._at_end = True
        last = self._last_playable                                              # (the end of a video that is cut short is the last picture that exists)
        if was_playing:
            self._intent_play = False
            self.playingChanged.emit(False)
            self._finish_pending = True
            if self._shown != last:
                item = self._cache.get(last)
                if item is not None:
                    self._emit(last, item)
                else:
                    self._assign_goal(last, True, 0)
        self._pump()
        if was_playing and self._goal is None:
            self._idle()

    def _on_qt_error(self, error, message: str) -> None:
        if self._closed:
            return
        if self._ready:
            self._error(message or "The video cannot be played by Qt Multimedia.")      # a picture came before: an error now is about one place in the video (the watchdog and the
            return                                                                      # seek limit decide whether its picture can be shown)
        self._cannot_open(message)

    def _cannot_open(self, why: str | None) -> None:
        """Qt says (an error, or the status InvalidMedia) that it cannot open the video and no picture has come: the player fails, one message however many reports come."""
        if self._failed is not None:
            return
        if self._ready:
            self._error("The video cannot be played by Qt Multimedia (it may use a format that is not supported).")
            return
        self._fail(f"The video cannot be opened by Qt Multimedia{f' ({why})' if why else ''}. It may be damaged, cut short, or in a format that is not supported.")

    def _error(self, text: str) -> None:
        if not self._closed:
            self.errorOccurred.emit(text)
