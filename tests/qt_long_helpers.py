"""Helpers of the Qt tests for long recordings (tests/test_qt_long.py) and for the window tests that need a scripted player. Everything here is made up.

* `long_export(path, minutes)`: a made-up export of any length from tests/synthetic.py, with the gaze, eye-state and IMU tables FULL length (200 Hz gaze: 60 minutes are
  720,000 rows). The video inside is random bytes (150 KB) unless `video="tiny"` is asked for. WHAT THE LOADER NEEDS FROM THE VIDEO: nothing but a stored member whose
  MP4 index can be probed (width, height, frame count: a mismatch with the frame table is only a warning); the frame times come from world_timestamps.csv. WHAT THE
  CONTROLLER AND THE TIMELINE NEED: a frame table of the recording's length and a player object. A real player needs a video with as many pictures as the table has rows
  (a table longer than the video wedges the Qt Multimedia player: gazewake_qt/README.txt, known failure 3), so a test that plays uses `video="tiny"` (a real 64 x 48
  clip of every frame, a few MB) or a `FakePlayer`.
* `neon_like_clip(path, n_frames)`: a small clip that looks like the public Neon sample recordings in the ways that matter to a decoder (H.264, yuv420p, limited
  range, no B-frames, a closed GOP of 60 pictures, 30 fps with about 1 ms of jitter in the frame times); the made-up clips of tests/test_qt_spike.py (B-frames, a varying
  frame rate) are the hard cases, not the typical ones.
* `FakePlayer`: a player double with the surface of both players, whose pictures come only when the test says so (to script the order in which pictures arrive).
* `Heartbeat`: a timer in the GUI thread that counts its ticks (proof that the GUI thread was not blocked).
* `wait_until(app, condition, timeout)`: runs the Qt event loop until a condition holds; no sleeping.

Generated files go to the folder the caller gives (a temporary folder in the tests). With the environment variable GAZEWAKE_QT_LONG_DIR set, `cached_long_export`
keeps them there between runs (for a session of work); without it nothing outlives the test run.
"""
from __future__ import annotations

import bisect
import os
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import synthetic  # noqa: E402

__all__ = ["long_export", "cached_long_export", "neon_like_times", "neon_like_clip", "neon_like_export", "FakePlayer", "Heartbeat", "wait_until", "drain", "rss_mb"]


def long_export(path, minutes: float, *, video: str = "random", seed: int = 1) -> dict:
    """Write a made-up export of `minutes` minutes and return what synthetic.build_export_zip returns. `video`: "random" (random bytes, 150 KB; the table is full
    length, the video is not a real one) or "tiny" (a real 64 x 48 clip with a picture for every row of the frame table; needs PyAV)."""
    seconds = minutes * 60.0
    if video == "random":
        return synthetic.build_export_zip(path, seconds=seconds, seed=seed)
    if video != "tiny":
        raise ValueError("video must be 'random' or 'tiny'")
    n = int(round(seconds * 30.0))
    times = neon_like_times(n, seed)
    clip = Path(str(path) + ".clip.mp4")
    try:
        neon_like_clip(clip, n, size=(64, 48), times=times, gop=60, bitrate=60_000)
        return synthetic.build_export_zip(path, video_bytes=clip.read_bytes(), frame_times_ms=times, seed=seed)
    finally:
        clip.unlink(missing_ok=True)


def cached_long_export(minutes: float, folder=None, *, video: str = "random") -> dict:
    """`long_export` into `folder` (default: $GAZEWAKE_QT_LONG_DIR, else a new temporary folder that the caller must remove), reusing a file of the same name that
    is already there when the folder came from the environment variable. Returns the dict of long_export, or {"path": ...} for a reused file."""
    folder = folder or os.environ.get("GAZEWAKE_QT_LONG_DIR")
    reuse = bool(os.environ.get("GAZEWAKE_QT_LONG_DIR")) and folder == os.environ.get("GAZEWAKE_QT_LONG_DIR")
    if folder is None:
        folder = tempfile.mkdtemp(prefix="gw_qt_long_")
    Path(folder).mkdir(parents=True, exist_ok=True)
    path = Path(folder) / f"made-up-{minutes:g}min-{video}.zip"
    if reuse and path.is_file():
        return {"path": str(path)}
    return long_export(path, minutes, video=video)


def neon_like_times(n: int, seed: int = 1, fps: float = 30.0, jitter_ms: float = 1.0) -> list[float]:
    """n strictly increasing frame times (ms, the first is 0) at `fps` with up to `jitter_ms` of jitter in each, like the camera of the public samples."""
    rnd = random.Random(seed)
    out = [0.0]
    for i in range(1, n):
        out.append(max(out[-1] + 1.0, i * 1000.0 / fps + rnd.uniform(-jitter_ms, jitter_ms)))
    return out


def neon_like_clip(path, n_frames: int = 150, *, size=(320, 240), times=None, gop: int = 60, bitrate: int = 2_000_000, seed: int = 1) -> dict:
    """Write the clip (PyAV is the clip maker) and return gazewake_qt.makeclip.make_clip's dict (with "pts_ms")."""
    from gazewake_qt import makeclip
    times = times if times is not None else neon_like_times(n_frames, seed)
    return makeclip.make_clip(path, times, width=size[0], height=size[1], gop=gop, b_frames=0, bitrate=bitrate, noise_rows=min(40, size[1] // 4))


def neon_like_export(path, n_frames: int = 150, *, size=(320, 240), seed: int = 1) -> dict:
    """An export zip whose video is `neon_like_clip` and whose frame table is exactly that clip's frames (never longer than the video)."""
    clip = Path(str(path) + ".clip.mp4")
    try:
        made = neon_like_clip(clip, n_frames, size=size, seed=seed)
        info = synthetic.build_export_zip(path, video_bytes=clip.read_bytes(), frame_times_ms=made["pts_ms"], deflate=False, seed=seed)
    finally:
        clip.unlink(missing_ok=True)
    info["pts"] = made["pts_ms"]
    return info


def rss_mb() -> float:
    """The working set of this process in MB (Windows only; 0.0 elsewhere or when it cannot be read)."""
    try:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        c = Counters()
        c.cb = ctypes.sizeof(c)
        if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return 0.0
        return c.WorkingSetSize / 1e6
    except Exception:                                                                    # noqa: BLE001 - a measurement only
        return 0.0


# ------------------------------------------------------------------------------------------------------------------------------ Qt helpers
def wait_until(app, condition=None, timeout: float = 5.0) -> bool:
    """Run the Qt event loop until `condition()` is true (then True) or `timeout` seconds have passed (False; the timeout only bounds a failure). The loop is
    woken by Qt's own timers, not by sleeping in Python; with no condition it waits the full time (use `drain` to only deliver what is queued)."""
    from PySide6.QtCore import QEventLoop, QTimer
    if condition is not None and condition():
        return True
    loop = QEventLoop()
    poll, limit = QTimer(), QTimer()
    poll.setInterval(2)
    limit.setSingleShot(True)
    poll.timeout.connect(lambda: condition is not None and condition() and loop.quit())
    limit.timeout.connect(loop.quit)
    poll.start()
    limit.start(int(timeout * 1000))
    loop.exec()
    poll.stop()
    limit.stop()
    return bool(condition()) if condition is not None else True


def drain(app, rounds: int = 3) -> None:
    """Deliver everything that is queued for the GUI thread (posted events, queued signals, zero-length timers) without waiting for anything: each round is one
    trip through the event loop."""
    from PySide6.QtCore import QEventLoop, QTimer
    for _ in range(rounds):
        loop = QEventLoop()
        QTimer.singleShot(0, loop.quit)
        loop.exec()
        app.processEvents()


class Heartbeat:
    """A timer in the GUI thread that counts ticks and remembers the longest gap between two (wall-clock, for the log only)."""

    def __init__(self, interval_ms: int = 10):
        from PySide6.QtCore import QTimer
        self.timer = QTimer()
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._tick)
        self.ticks = 0
        self.max_gap_s = 0.0
        self.started = 0.0
        self.last = 0.0

    def _tick(self) -> None:
        now = time.perf_counter()
        self.ticks += 1
        self.max_gap_s = max(self.max_gap_s, now - self.last)
        self.last = now

    def start(self) -> None:
        self.ticks, self.max_gap_s = 0, 0.0
        self.started = self.last = time.perf_counter()
        self.timer.start()

    def stop(self) -> float:
        """Stop; returns the seconds since start."""
        self.timer.stop()
        return time.perf_counter() - self.started


def _picture(index: int):
    from PySide6.QtGui import QColor, QImage
    img = QImage(32, 24, QImage.Format.Format_RGB32)
    img.fill(QColor((index * 37) % 256, (index * 91) % 256, (index * 53) % 256))
    return img


def _fake_player_class():
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtGui import QImage

    class FakePlayer(QObject):
        """The surface of both players (frameReady, playingChanged, finished, errorOccurred; seekToFrame, seekToTime, step, play, pause, setSpeed, refresh, close),
        with no decoder: every command is only recorded in `calls`, and a picture arrives when the test calls `deliver(index)`. With `auto=True` a seek answers at once
        (a stand-in for a player that is fast). `optional=True` adds the extra signals of the Qt Multimedia player (settled, released, pictureUnavailable)."""
        frameReady = Signal(int, QImage, float)
        playingChanged = Signal(bool)
        finished = Signal()
        errorOccurred = Signal(str)
        warning = ""                                    # a text (a subclass may make it a Signal(str), as the Qt Multimedia player does)

        def __init__(self, frame_ms, parent=None, *, auto: bool = False):
            super().__init__(parent)
            self.kind = "fake"
            self.frame_ms = list(frame_ms)
            self.auto = auto
            self.calls: list = []
            self.playing = False
            self.speed = 1.0
            self.closed = False

        @property
        def core(self):
            return self

        @property
        def frameCount(self) -> int:
            return len(self.frame_ms)

        def _index_at(self, ms: float) -> int:
            i = bisect.bisect_right(self.frame_ms, ms + 1e-6) - 1
            return max(0, min(i, len(self.frame_ms) - 1))

        def deliver(self, index: int) -> None:
            self.frameReady.emit(index, _picture(index), float(self.frame_ms[index]))

        def seekToFrame(self, index: int) -> None:
            self.calls.append(("seekToFrame", int(index)))
            if self.auto:
                self.deliver(int(index))

        def seekToTime(self, ms: float) -> None:
            self.calls.append(("seekToTime", float(ms)))
            if self.auto:
                self.deliver(self._index_at(ms))

        def step(self, n: int) -> None:
            self.calls.append(("step", int(n)))

        def play(self) -> None:
            self.calls.append(("play",))
            if not self.playing:
                self.playing = True
                self.playingChanged.emit(True)

        def pause(self) -> None:
            self.calls.append(("pause",))
            if self.playing:
                self.playing = False
                self.playingChanged.emit(False)

        def setSpeed(self, speed: float) -> None:
            self.calls.append(("setSpeed", float(speed)))
            self.speed = float(speed)

        def refresh(self) -> None:
            self.calls.append(("refresh",))

        def close(self) -> None:
            self.calls.append(("close",))
            self.closed = True

    return FakePlayer


def __getattr__(name):                                  # FakePlayer needs PySide6: made on first use, so that importing this module needs nothing
    if name == "FakePlayer":
        cls = _fake_player_class()
        globals()["FakePlayer"] = cls
        return cls
    raise AttributeError(name)
