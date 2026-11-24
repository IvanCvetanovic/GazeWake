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

THE IMU TABLE. `data.load` has no hook inside a table, so while the movement (IMU) table is read (one `parse_signals` call per piece of at most 40 MB / 4,000,000
numbers: a table of 30 minutes is ONE piece, one of 60 minutes two) the bar of a plain reader stands still for as long as the piece takes (measured on this PC on made-up
exports, noisy: 1.8 s at 30 minutes, 3.7 s at 60, about as long as the gaze and eye-state tables before it). The loader therefore ESTIMATES that phase from what it knows,
without touching data.py: the size of the IMU member of the zip (its directory), the speed at which the gaze tables before it were read in this very load, and the
checks that `load` makes before each piece (`cancelled()` is called once per piece, so its count says how many pieces are done). A small thread reports the estimate every
PACE_TICK_S seconds, as an increasing fraction that stays below the end of the phase (`paced_fraction`), with the text "... - about N %" so that nobody takes it for a
count of bytes; the real report that follows the table (text "Preparing the signals") ends the phase and the bar never goes back (`_emit_progress`). If the estimate
cannot be made (no IMU table, a zip that cannot be listed) nothing is paced and the bar behaves as before. Cancelling during the table is answered at the next piece
boundary (`cancel()` itself returns at once and nothing is emitted afterwards); a piece that is being parsed cannot be interrupted, so the worker ends within one piece.
What would give REAL progress inside the table (and an answer to a cancel within a fraction of a second at 60 minutes) is one small change in data.py, which this module
already allows for: a constant `IMU_PIECE_CELLS = 500_000` next to IMU_CHUNK_BYTES, and `_imu_pieces` using `min(signal_files.MAX_CELLS, IMU_PIECE_CELLS)` instead of
`signal_files.MAX_CELLS` in its `rows_per_piece` line. A 60 minute table is then about 13 pieces instead of 2 (tried on a made-up one by lowering `signals.MAX_CELLS`: 12 more pieces, the 13 IMU tracks identical), every piece start is a report point and a cancel point, and
`estimate_imu` counts the pieces with the new cap (it reads `data.IMU_PIECE_CELLS` when it exists).
"""
from __future__ import annotations

import threading
import time
import traceback
import zipfile

from PySide6.QtCore import QObject, Signal

from gazewake import signals as signal_files

from . import data

__all__ = ["Loader", "load_blocking", "paced_fraction", "estimate_imu", "IMU_STAGE_PREFIX", "TABLES_SHARE"]

IMU_STAGE_PREFIX = "Reading the movement (IMU)"      # what data.load says while the IMU table is read; tests/test_qt_display.py pins it: if data.py words it differently nothing is paced
TABLES_SHARE = 0.65                                   # the part of the whole bar that data.load_all gives to the tables (its `first_part`): the IMU phase ends there
PACE_TICK_S = 0.25                                    # how often the estimate is reported
PACE_CAP = 0.97                                       # the estimate never reaches the end of the phase: only the real report does
IMU_SLOWDOWN = 5.0                                    # the IMU table takes this many times longer per byte than the gaze tables (made-up 60 minute export: 14.6 MB/s against 80 MB/s)
DEFAULT_IMU_BYTES_PER_S = 12_000_000.0                # the speed to assume when the gaze tables were read too fast to measure
GAZE_TABLES = ("gaze.csv", "3d_eye_states.csv", "world_timestamps.csv")

_RUNNING: set = set()                                         # loaders whose worker has not ended yet (kept alive on purpose)


def paced_fraction(elapsed: float, expected: float, pieces_done: int = 0, pieces_expected: int = 1) -> float:
    """How far into the IMU phase the bar should be (0 .. PACE_CAP) after `elapsed` seconds when the phase is expected to take about `expected` seconds, and
    `pieces_done` of `pieces_expected` pieces of the table are known to be parsed. The curve is hyperbolic, elapsed / (elapsed + expected / 2): it always moves, it is
    about 65 % when the expected time has passed, and it never reaches the end however long the table takes (a wrong estimate slows the bar down instead of freezing it).
    A piece that is really done is a floor: with 1 of 2 done the bar is not below half of the cap."""
    expected = max(0.2, float(expected))
    elapsed = max(0.0, float(elapsed))
    p = PACE_CAP * elapsed / (elapsed + 0.5 * expected)
    if pieces_expected > 0 and pieces_done > 0:
        p = max(p, PACE_CAP * min(1.0, pieces_done / pieces_expected))
    return max(0.0, min(PACE_CAP, p))


def _member_sizes(zip_path: str) -> dict:
    """Uncompressed size by lower-case file name of the files of a zip ({} when it cannot be listed). A name that appears twice keeps the biggest."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            out: dict = {}
            for i in zf.infolist():
                if i.is_dir():
                    continue
                name = i.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
                out[name] = max(out.get(name, 0), i.file_size)
            return out
    except (zipfile.BadZipFile, OSError):
        return {}


def estimate_imu(zip_path: str) -> tuple:
    """(bytes of the IMU table, number of pieces `data` will parse it in), from the zip's directory and the first lines of the table; (0, 0) when there is no single IMU
    table or the zip cannot be read. The pieces follow the rule of `data._imu_pieces`: at most `data.IMU_CHUNK_BYTES` bytes and at most `MAX_CELLS` numbers (rows x
    columns) each; this is an estimate (rows are as long as the first ones), so the count can be off by one."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [i for i in zf.infolist() if not i.is_dir() and i.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "imu.csv"
                     and not i.filename.replace("\\", "/").startswith("__MACOSX/")]
            if len(names) != 1:
                return 0, 0
            info = names[0]
            with zf.open(info) as f:
                head = f.read(256 * 1024)
        lines = [ln for ln in head.split(b"\n") if ln.strip()]
        if len(lines) < 3:
            return int(info.file_size), 1
        cols = lines[0].count(b",") + 1
        body = lines[1:-1] if len(head) >= 256 * 1024 else lines[1:]
        row_bytes = max(1.0, sum(len(ln) + 1 for ln in body) / max(1, len(body)))
        rows = info.file_size / row_bytes
        cells = min(signal_files.MAX_CELLS, int(getattr(data, "IMU_PIECE_CELLS", signal_files.MAX_CELLS)))      # (data.IMU_PIECE_CELLS: a smaller cap per piece, see the top of this file; data.py has none yet)
        rows_per_piece = max(1000, cells // max(1, cols) - 1000)
        pieces = max(1, int(-(-max(rows / rows_per_piece, info.file_size / float(getattr(data, "IMU_CHUNK_BYTES", 40 * 1024 * 1024))) // 1)))
        return int(info.file_size), pieces
    except (zipfile.BadZipFile, OSError, ValueError):
        return 0, 0


class Loader(QObject):
    progress = Signal(float, str, int, int)                   # fraction done (0..1), a sentence about the step that is running, rows read, bytes read
    loaded = Signal(object)                                   # data.LoadedRecording
    failed = Signal(str)                                      # a plain sentence

    def __init__(self, zip_path, *, signals=(), imu: bool = True, label: str | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.zip_path, self.signals, self.imu, self.label = str(zip_path), tuple(signals), bool(imu), label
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
        self.paced_calls = 0                                  # how many reports the IMU estimate made (the ones that are not data.load's own)
        self._sent = 0.0                                      # the highest fraction reported so far: the bar never goes back
        self._imu: dict | None = None                         # the IMU phase while it runs: start fraction, expected seconds, expected pieces ...
        self._imu_checks = 0                                  # calls of cancelled() during the IMU phase: one before each piece, and one before the next step
        self._pace_stop = threading.Event()
        self._started_at = 0.0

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
            self._pace_stop.set()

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
        """Every progress report goes through here: the fraction never goes down (the estimate of the IMU phase and the real reports may cross in time)."""
        with self._lock:
            self._sent = max(self._sent, float(fraction))
            self._emit(self.progress, self._sent, str(text), int(rows), int(nbytes))

    def _on_progress(self, fraction: float, text: str, rows: int, nbytes: int) -> None:
        self.progress_calls += 1
        self.last_progress = (fraction, text, rows, nbytes)
        if text.startswith(IMU_STAGE_PREFIX):
            self._imu_begin(float(fraction), str(text), int(rows), int(nbytes))
        else:
            self._imu_end()                                   # any other report: the IMU phase (if there was one) is over
        self._emit_progress(fraction, text, rows, nbytes)

    def _check(self) -> bool:
        """What data.load asks (as `cancelled`) before every step and before every piece of the IMU table: whether to stop. In the IMU phase it also counts the asks,
        which is how the estimate learns that a piece is done."""
        if self._imu is not None:
            self._imu_checks += 1
        return self._cancel

    # ---- the IMU phase (see the top of this file)
    def _imu_begin(self, fraction: float, text: str, rows: int, nbytes: int) -> None:
        if self._imu is not None or self._cancel or not self.imu:
            return
        imu_bytes, pieces = estimate_imu(self.zip_path)
        if imu_bytes <= 0:
            return
        sizes = _member_sizes(self.zip_path)
        gaze_bytes = sum(sizes.get(n, 0) for n in GAZE_TABLES)
        read_s = time.perf_counter() - self._started_at           # the time the tables before the IMU table took (the first step of data.load: the biggest)
        if gaze_bytes > 0 and read_s >= 0.2:
            expected = imu_bytes / (gaze_bytes / read_s) * IMU_SLOWDOWN
        else:
            expected = imu_bytes / DEFAULT_IMU_BYTES_PER_S
        with self._lock:
            if self._cancel:
                return
            self._imu_checks = 0
            self._imu = {"f0": fraction, "text": text, "rows": rows, "nbytes": nbytes, "t0": time.perf_counter(), "expected": max(0.2, expected), "pieces": max(1, pieces)}
            self._pace_stop = threading.Event()
            threading.Thread(target=self._pace_loop, args=(self._imu, self._pace_stop), name="gazewake-load-pace", daemon=True).start()

    def _imu_end(self) -> None:
        with self._lock:
            if self._imu is not None:
                self._imu = None
                self._pace_stop.set()

    def _pace_loop(self, state: dict, stop: threading.Event) -> None:
        while not stop.wait(PACE_TICK_S):
            with self._lock:
                if self._imu is not state or self._cancel:
                    return
                p = paced_fraction(time.perf_counter() - state["t0"], state["expected"], max(0, self._imu_checks - 1), state["pieces"])
                self.paced_calls += 1
                self._emit_progress(state["f0"] + (TABLES_SHARE - state["f0"]) * p, f"{state['text']} - about {int(round(p * 100))} %", state["rows"], state["nbytes"])

    def _run(self) -> None:
        started = self._started_at = time.perf_counter()
        self.worker_thread_id = threading.get_ident()
        try:
            result = data.load_all(self.zip_path, label=self.label, signals=self.signals, imu=self.imu, progress=self._on_progress, cancelled=self._check)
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
            self._imu_end()
            self.seconds = self.seconds or time.perf_counter() - started
            self._done.set()
            _RUNNING.discard(self)


def load_blocking(zip_path, **options) -> "data.LoadedRecording":
    """The same work on the calling thread (for the self test, the command line and scripts that have no event loop). Raises data.LoadError."""
    return data.load_all(zip_path, **options)
