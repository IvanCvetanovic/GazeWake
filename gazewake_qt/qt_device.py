"""A read-only QIODevice over the stored video member of an export zip, for Qt Multimedia (QMediaPlayer.setSourceDevice).

Nothing is extracted and nothing is written: the zip is opened for reading only, and the device exposes exactly the byte range of the stored member
(gazewake/zipmember.py found it), like `player.ZipMemberFile` does for PyAV (this device wraps that same class, there is no second reader). Qt's FFmpeg
backend calls it from its own media threads, so reads and seeks are serialised by a lock; a failed read answers -1, which the backend reports as an error.
If the file turns out to be SHORTER than the member (the zip was cut or replaced after it was read), the device ends where the file ends: `size()`, `atEnd()` and
`bytesAvailable()` then agree, and Qt sees a normal end of the video. (Answering 0 bytes while `atEnd()` was still False made Qt's demux thread call `readData`
about 140,000 times a second for ever, and `QMediaPlayer`'s destructor, hence `close()`, waited for that thread: tests/test_qt_player_failures.py.)
"""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QIODevice, QObject

from .player import DEFAULT_READ_BUFFER, open_source

__all__ = ["ZipMemberDevice", "available_length"]


def available_length(source) -> int | None:
    """How many bytes of the video exist right now: for a stored member of a zip its size, but never more than the zip file still holds after the member's start (a zip that
    was cut after the recording was loaded); for a plain path the size of the file; None for anything else (a callable) or when the file cannot be asked."""
    if callable(source):
        return None
    try:
        if hasattr(source, "zip_path") and hasattr(source, "offset"):
            return max(0, min(int(source.size), os.path.getsize(source.zip_path) - int(source.offset)))
        return os.path.getsize(source)
    except (OSError, TypeError, ValueError):
        return None


class ZipMemberDevice(QIODevice):
    """`ZipMemberDevice(member)` where `member` is a `zipmember.StoredMember` (or anything `player.open_source` takes: a plain video path too).
    Random access (seekable), not sequential, opened read-only and unbuffered (the reader below it has the 256 KB buffer).

    `end`: the device ends there (a video that is cut short: the part that is complete; Qt then sees a clean end of the video instead of half a picture). `clock`: what
    `last_read` is stamped with (time.monotonic; a test passes its own)."""

    def __init__(self, member, parent: QObject | None = None, *, buffer_size: int = DEFAULT_READ_BUFFER, end: int | None = None, clock=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._clock = clock or time.monotonic
        self._file = open_source(member, buffer_size)
        self._file.seek(0, 2)
        self._size = self._file.tell() if end is None else max(0, min(self._file.tell(), int(end)))
        self._file.seek(0)
        self._pos = 0
        self.bytes_read = 0
        self.reads = 0
        self.last_read = self._clock()                             # when bytes were last handed to Qt (the open timeout of the player counts progress, not time): set by Qt's thread
        self.failed = False                                        # a read failed (the zip went away): the backend sees -1
        self.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Unbuffered)

    # ---- QIODevice
    def isSequential(self) -> bool:
        return False

    def size(self) -> int:
        return self._size

    def bytesAvailable(self) -> int:
        return max(0, self._size - self._pos) + super().bytesAvailable()

    def atEnd(self) -> bool:
        return self._pos >= self._size

    def seek(self, pos: int) -> bool:
        if pos < 0 or pos > self._size:
            return False
        with self._lock:
            self._pos = int(pos)
        return super().seek(pos)

    def readData(self, maxlen: int) -> bytes:
        with self._lock:
            if self._file is None or self.failed:
                return -1
            n = max(0, min(int(maxlen), self._size - self._pos))
            if n == 0:
                return b""
            try:
                self._file.seek(self._pos)
                data = self._file.read(n)
            except (OSError, ValueError):
                self.failed = True
                return -1
            if len(data) < n:                                      # the file ends before the member does (the zip was cut after it was read): that is the end of the
                self._size = self._pos + len(data)                 # video for Qt (atEnd, size and bytesAvailable now agree), not a read of 0 bytes that is not an end
            self._pos += len(data)
            self.bytes_read += len(data)
            self.reads += 1
            if data:
                self.last_read = self._clock()
            return data

    def writeData(self, data) -> int:                               # read-only: nothing can be written into the zip
        return -1

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                finally:
                    self._file = None
        super().close()
