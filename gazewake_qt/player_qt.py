"""The thin Qt wrapper of the player: a QObject that runs a `player.PlayerCore` on a worker thread and emits `frameReady(frame_index, QImage, time_ms)`.

The picture is converted to a QImage on the worker thread (a QImage may be made there; a QPixmap may not): PyAV's rgb24 plane is wrapped without numpy or
Pillow, with the plane's own line size as bytes per line, and copied once so that the QImage owns its pixels (the PyAV frame can then go). Signals cross to the
GUI thread as queued connections. While playing, at most MAX_IN_FLIGHT pictures may wait for the GUI thread: when it is slower than the video, the worker drops
pictures instead of piling up 5.8 MB images (counted in `dropped`); a picture that is the result of a seek, a step or a pause is never dropped.

    player = QtPlayer(PlayerCore(rec.video, rec.frame_ms))        # or QtPlayer.from_recording(rec)
    player.frameReady.connect(show)                                # show(index: int, image: QImage, time_ms: float), runs in the GUI thread
    player.seekToFrame(120); player.play(); ...; player.close()
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QImage

from .player import Frame, PlayerCore, PlayerThread

__all__ = ["QtPlayer", "frame_to_qimage", "MAX_IN_FLIGHT"]

MAX_IN_FLIGHT = 2


def frame_to_qimage(frame: Frame) -> QImage:
    """A QImage (RGB888) with the pixels of the picture. One copy; no numpy, no Pillow."""
    return QImage(frame.view(), frame.width, frame.height, frame.stride, QImage.Format.Format_RGB888).copy()


class QtPlayer(QObject):
    frameReady = Signal(int, QImage, float)           # frame index, picture, time in ms from the frame table (emitted in the GUI thread)
    playingChanged = Signal(bool)
    finished = Signal()                                # the video played to its end (and does not loop)
    errorOccurred = Signal(str)
    _hop = Signal(int, QImage, float)                  # worker thread -> GUI thread

    def __init__(self, core: PlayerCore, parent: QObject | None = None):
        super().__init__(parent)
        self._core = core
        self._lock = threading.Lock()
        self._in_flight = 0
        self.dropped = 0                               # pictures not delivered during playing because the GUI thread was behind
        self.emitted = 0
        self._hop.connect(self._arrived)
        self._thread = PlayerThread(core, self._from_worker, self._state_from_worker, self._end_from_worker, self._error_from_worker)

    @classmethod
    def from_recording(cls, rec, parent: QObject | None = None, **core_options) -> "QtPlayer":
        """A player for the scene video of a `data.Recording` (read straight from the zip)."""
        return cls(PlayerCore(rec.video, rec.frame_ms, **core_options), parent)

    # ---- facts (read-only, safe to read from the GUI thread)
    @property
    def core(self) -> PlayerCore:
        return self._core

    @property
    def frameCount(self) -> int:
        return self._core.n_frames

    @property
    def durationMs(self) -> float:
        return self._core.duration_ms

    # ---- commands (GUI thread; applied in order on the worker thread)
    @Slot(int)
    def seekToFrame(self, index: int) -> None:
        self._thread.seek_to_frame(index)

    @Slot(float)
    def seekToTime(self, ms: float) -> None:
        self._thread.seek_to_time(ms)

    @Slot(int)
    def step(self, n: int) -> None:
        self._thread.step(n)

    @Slot()
    def play(self) -> None:
        self._thread.play()

    @Slot()
    def pause(self) -> None:
        self._thread.pause()

    @Slot(float)
    def setSpeed(self, speed: float) -> None:
        self._thread.set_speed(speed)

    @Slot()
    def refresh(self) -> None:
        """Send the picture that is shown once more (for a view that connected after the first one came)."""
        self._thread.refresh()

    @Slot()
    def close(self) -> None:
        self._thread.close()

    # ---- the worker thread calls these
    def _from_worker(self, frame: Frame) -> None:
        with self._lock:
            if self._core.playing and self._in_flight >= MAX_IN_FLIGHT:
                self.dropped += 1
                return
            self._in_flight += 1
        self._hop.emit(frame.index, frame_to_qimage(frame), frame.time_ms)

    def _state_from_worker(self, playing: bool) -> None:
        self.playingChanged.emit(playing)

    def _end_from_worker(self) -> None:
        self.finished.emit()

    def _error_from_worker(self, error: Exception) -> None:
        self.errorOccurred.emit(str(error) or error.__class__.__name__)

    # ---- the GUI thread
    @Slot(int, QImage, float)
    def _arrived(self, index: int, image: QImage, time_ms: float) -> None:
        with self._lock:
            self._in_flight -= 1
            self.emitted += 1
        self.frameReady.emit(index, image, time_ms)
