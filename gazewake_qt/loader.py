"""Opening a recording without freezing the window: `Loader` reads the export, builds the signal tracks and their pyramids on a worker thread and reports to the GUI
thread through queued signals.

    loader = Loader("walk.zip")
    loader.progress.connect(bar.update_from)       # (fraction 0..1, text, rows read, bytes read) in the GUI thread
    loader.loaded.connect(open_window)             # (data.LoadedRecording)
    loader.failed.connect(show_message)            # (plain sentence)
    loader.start()
    ...
    loader.cancel()                                # at any time, from the GUI thread; returns at once

What can and cannot be stopped. The parsers of `gazewake` (the gaze, eye-state and interval tables) have no hook inside a table, so progress is reported per table and
per signal (rows and bytes of what is read so far), and `cancel()` is looked at between the tables, between the pieces of the IMU table and every few thousand rows of
the work after them; a table that is being read is read to its end first (seconds at 60 minutes). Therefore:

* `cancel()` never waits. It sets a flag under a lock; after it returns the worker emits NOTHING any more (no result, no progress, no error), so a window that is being
  closed need not care what the worker does next.
* The worker is a daemon `threading.Thread`, not a QThread: a QThread that is still running when its object or the process goes away aborts the program ("QThread:
  Destroyed while thread is still running"), and a close during a load must not do that. A daemon thread that is mid-table is simply left behind when the process
  exits, and ends by itself at the next check when the program goes on.
* The loader keeps itself alive (module-level set) until its worker has ended, so a window that drops its reference during a load does not free anything the worker uses.

`wait(timeout)` is for tests and for scripts: it waits until the worker has ended (True) or the time is up (False).

THE BAR. Every report of the bar comes from `data.load_all` and is REAL: a table is counted when it is read, a signal when it is prepared, and the movement (IMU) table
is counted by the share of its bytes that is parsed, after every piece of it (`data.IMU_PIECE_CELLS` numbers each: a table of 30 minutes is about 6 pieces, one of 60 minutes
about 12; text "Reading the movement (IMU) table - 37 %"). A cancel is answered at the next check, which is before each piece of the IMU table, so within one piece (a fraction of
a second). The ONE stage that has no hook is the reading of the gaze and eye-state tables inside `Session.open` (the shipped reader; the longest stall: seconds at 60 minutes):
the bar stands at its start with the text "Reading the gaze and eye-state tables" until that read is done, and a cancel is answered only after it. Nothing is estimated from
time any more (an earlier version paced the IMU phase by the clock and its guess could be far off on a real export). The bar never goes back (`_emit_progress`).
"""
from __future__ import annotations

import threading
import time
import traceback

from PySide6.QtCore import QObject, Signal

from . import data

__all__ = ["Loader", "load_blocking"]

_RUNNING: set = set()                                       # loaders whose worker has not ended yet (kept alive on purpose)


class Loader(QObject):
    progress = Signal(float, str, int, int)                   # fraction done (0..1), a sentence about the step that is running, rows read, bytes read
    loaded = Signal(object)                                   # data.LoadedRecording
    failed = Signal(str)                                      # a plain sentence

    def __init__(self, zip_path, *, signals=(), imu: bool = True, label: str | None = None, parent: QObject | None = None, annotations_dir=None, tz: str | None = None,
                 tz_note: str = "", db_path=None):
        super().__init__(parent)
        self.zip_path, self.signals, self.imu, self.label = str(zip_path), tuple(signals), bool(imu), label
        self.db_path = db_path                                  # the Urban Heat database (wristband, air sensor, weather columns), handed to data.load_all
        self.annotations_dir, self.tz, self.tz_note = annotations_dir, tz, tz_note      # handed to data.load_all: the folder of the saved time shifts (the marks' folder), the clock zone
        self._lock = threading.RLock()                        # re-entrant: a slot that runs in the emitting thread may call cancel()
        self._cancel = False
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self.worker_thread_id: int | None = None              # the id of the thread that did the work (a test compares it with the GUI thread's)
        self.result: data.LoadedRecording | None = None
        self.error: str | None = None
        self.error_detail: str = ""                           # the traceback of an unexpected error, for a log; never shown to the person
        self.seconds = 0.0
        self.progress_calls = 0
        self.last_progress: tuple = (0.0, "", 0, 0)
        self._sent = 0.0                                      # the highest fraction reported so far: the bar never goes back

    # ---- the GUI thread's side
    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("a Loader runs once")
        _RUNNING.add(self)
        self._thread = threading.Thread(target=self._run, name="gazewake-load", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """Stop reporting at once and stop working at the next check. Safe to call twice, from any state, and after the end."""
        with self._lock:
            self._cancel = True

    @property
    def is_cancelled(self) -> bool:
        return self._cancel

    @property
    def is_running(self) -> bool:
        return self._thread is not None and not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """True when the worker has ended (it finished, failed or noticed the cancel); False when `timeout` seconds passed first."""
        return self._done.wait(timeout)

    # ---- the worker's side
    def _emit(self, signal, *args) -> None:
        with self._lock:                                      # after cancel() returned nothing is emitted: the receivers may be gone
            if self._cancel:
                return
            try:
                signal.emit(*args)
            except RuntimeError:                              # the C++ object is already deleted (the window went away without cancelling)
                self._cancel = True

    def _emit_progress(self, fraction: float, text: str, rows: int, nbytes: int) -> None:
        """Every progress report goes through here: the fraction never goes down, whatever order the reports arrive in (the bar of the window would step back)."""
        with self._lock:
            self._sent = max(self._sent, float(fraction))
            self._emit(self.progress, self._sent, str(text), int(rows), int(nbytes))

    def _on_progress(self, fraction: float, text: str, rows: int, nbytes: int) -> None:
        self.progress_calls += 1
        self.last_progress = (fraction, text, rows, nbytes)
        self._emit_progress(fraction, text, rows, nbytes)

    def _check(self) -> bool:
        """What data.load asks (as `cancelled`) before every step and before every piece of the IMU table: whether to stop."""
        return self._cancel

    def _run(self) -> None:
        started = time.perf_counter()
        self.worker_thread_id = threading.get_ident()
        try:
            result = data.load_all(self.zip_path, label=self.label, signals=self.signals, imu=self.imu, progress=self._on_progress, cancelled=self._check,
                                   annotations_dir=self.annotations_dir, tz=self.tz, tz_note=self.tz_note, db_path=self.db_path)
            self.result = result
            self.seconds = time.perf_counter() - started
            self._emit(self.loaded, result)
        except data.LoadCancelled:
            pass
        except data.LoadError as e:
            self.error = str(e)
            self._emit(self.failed, self.error)
        except MemoryError:
            self.error = "There is not enough free memory on this PC to open this recording. Close other programs and try again."
            self._emit(self.failed, self.error)
        except Exception:                                      # noqa: BLE001 - whatever else goes wrong must not end as a silent window
            self.error_detail = traceback.format_exc()
            self.error = "This recording could not be read. The file may be damaged."
            self._emit(self.failed, self.error)
        finally:
            self.seconds = self.seconds or time.perf_counter() - started
            self._done.set()
            _RUNNING.discard(self)


def load_blocking(zip_path, **options) -> "data.LoadedRecording":
    """The same work on the calling thread (for the self test, the command line and scripts that have no event loop). Raises data.LoadError."""
    return data.load_all(zip_path, **options)
