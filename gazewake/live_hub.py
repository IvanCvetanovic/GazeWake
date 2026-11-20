"""Live input: the hub. One thread per STARTED source reads the source, stamps what arrives with the anchored arrival time, lets live.Stream make rows and gaps, keeps the
newest rows in a ring (live.Ring) that the page polls, and tells the listeners (the recorder) about every batch. Standard library only. Importing this module starts nothing
(no thread, no socket, no file, no console line, no clock is read), and nothing in it opens a socket or a file: the sources do (live_sources.py), and only when started.

THE PARTS
  Hub(sources, ...)      the sources of a live.json that read_config has checked (live.read_config(home).sources), started and stopped by id.
  Runner                 one run of one source: the state machine, its Stream, its two rings. step() does ONE unit of work and says how long to wait before the next; the thread
                         just calls step() and waits. Every test (and every accelerated "soak") drives step() by hand with a manual clock: hub.start(id, thread=False).
  Event                  what a listener hears: ("start" | "batch" | "end", source id, run, time, samples, gaps, state).

THREADS. A Stream is not safe for two threads at once, so every call into it (feed, take_gaps, lost, resumed, check_stall, finish, counters) is made UNDER THE RUNNER'S LOCK: the
runner's own thread does most of them, and hub.watchdog(now), the status calls and closing_gaps() make theirs from other threads under the same lock (a few lines of arithmetic).
The lock is never held while a source is read, opened or closed, a listener is called, a thread is joined or a ring is read. A source that blocks without coming back cannot be
stopped (a thread cannot be killed): stop() says so (returns False) and the thread is a daemon, so the program still ends.

RULES IN ONE PLACE
  RUNS. Every start() makes a NEW Runner: a new Stream and new rings, run number n+1. A browser that polls with the run it knows is told (reset=True) when it is a run behind;
  a cursor of an old run is never stitched onto a new one.
  BACK-OFF. After a lost connection or a failed connect the hub waits backoff_seconds(attempt): 1, 2, 4, 8, then 10 seconds, every time. The attempt count starts again from 0 only
  when ROWS have arrived (a connection that opens and drops at once keeps the waits growing). A failure that cannot be cured by waiting (retry=False: a public address, a kind that
  is not set up, settings that are not usable) ends the run in the state "failed".
  STATES. idle (never started) -> connecting -> connected (open, nothing yet) -> receiving -> stalled (connected, silent for stall_s) ; reconnecting (down, waiting) ; stopping ;
  stopped ; failed. A connection that was never made is "connecting" or "reconnecting", never "stalled", and its failed attempts are no gap (a gap needs a row before it).
  STOP. Signal -> the thread leaves its loop -> finish(): the Stream closes a hole that is still open (a lost connection, or a silence of stall_s or more, becomes a gap that ends at
  the stop time), the gaps are published, the source is closed, the state is "stopped" -> the "end" event -> only then is the run "done": start() refuses a new run (source_running)
  until the end event has been told, so the events of one source never interleave runs; stop() returns after that too. join() has one shared deadline for all runs.
  A RECORDER THAT STOPS WHILE THE SOURCE GOES ON asks hub.finisher(id).finish(end_ns) for the gaps that a stop at that time would close (closing_gaps): the run is not changed.
  CLOCK. One live.AnchoredClock per session (the time during which at least one run is not finished), made when the first run starts; the wall clock may step later, the rows do not move.
  TEXT. Everything the hub says is a fixed sentence (STATE_TEXT, live_sources.PROBLEM_TEXT): never the text of an exception, an address, a port, a path or a device name.

LISTENERS (add_listener(fn)): fn(event) is called in the runner's thread, after the rings are updated, with no lock held. It must return quickly (a recorder puts the event on its own
queue); an exception it raises is counted (hub.listener_errors) and swallowed. A "batch" event carries the samples and the gaps of ONE step together (gaps first in every ring), so a
file written from it stays in step. "start" comes from the thread that called start(); "end" comes last, after the closing gaps.

ERRORS. LiveError with a code of HUB_CODES (not live.CODES): source_unknown, source_running, hub_closed, sources_invalid, run_invalid. A route should answer them with 400/409/412 and
{error, code} (docs/INTERFACES.md section 9), never 404.
"""
from __future__ import annotations

import atexit
import copy
import threading
import time
from typing import Callable, Iterable, NamedTuple

from . import live, live_sources

__all__ = [
    "Hub", "Runner", "Event", "HubRead", "GapPreview", "build_status", "backoff_seconds", "BACKOFF_S", "POLL_S", "JOIN_S", "GAP_RING", "EVENT_KINDS", "STATES", "STATE_TEXT", "HUB_CODES", "THREAD_PREFIX",
]

NS = live.NS
BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 10.0)           # seconds to wait before the 1st, 2nd, 3rd ... attempt to connect again; the last value is used for every later attempt
POLL_S = 0.25                                    # the longest a read waits: also how soon a stop or a stall is noticed
JOIN_S = 10.0                                    # the default time stop() and stop_all() wait for threads to end
GAP_RING = 1000                                  # gaps kept per run for the page
THREAD_PREFIX = "gazewake-live-"
EVENT_KINDS = ("start", "batch", "end")
STATES = ("idle", "connecting", "connected", "receiving", "stalled", "reconnecting", "stopping", "stopped", "failed")
STATE_TEXT = {
    "idle": "Not started.",
    "connecting": "Connecting to the source.",
    "connected": "Connected. No values have arrived yet.",
    "receiving": "Receiving values.",
    "stalled": "Connected, but no values have arrived for a while.",
    "reconnecting": "The connection is down. GazeWake tries again after a short wait.",
    "stopping": "Stopping.",
    "stopped": "Stopped.",
    "failed": "This source could not be started, or it can no longer go on.",
}
HUB_CODES = ("source_unknown", "source_running", "hub_closed", "sources_invalid", "run_invalid")
_ACTIVE = ("connecting", "connected", "receiving", "stalled", "reconnecting", "stopping")
_UNKNOWN = "That source is not in live.json."


def backoff_seconds(attempt: int, table: tuple = BACKOFF_S) -> float:
    """The wait before connection attempt number `attempt` (0, 1, 2 ...): table[attempt], and the last entry for every later one."""
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 0:
        raise live.LiveError("The number of the attempt is not usable.", "run_invalid")
    return float(table[min(attempt, len(table) - 1)])


class Event(NamedTuple):
    """kind: "start" | "batch" | "end". at_ns: the anchored time of the step. samples, gaps: tuples of live.Sample / live.Gap made by this step (empty for start and end; "end" may carry
    the gaps that the stop closed). state: the state of the run after the step."""
    kind: str
    source_id: str
    run: int
    at_ns: int
    samples: tuple
    gaps: tuple
    state: str


class HubRead(NamedTuple):
    """The answer of Hub.read / read_gaps: the run the data are of, and the live.RingRead of that run's ring. run is 0 and the read empty for a source that was never started."""
    run: int
    read: live.RingRead


def _wait_default(stop: threading.Event, seconds: float) -> bool:
    return stop.wait(seconds)


class Runner:
    """One run of one source. Use it through Hub; the methods that are safe from other threads are status(), read(), read_gaps(), check_stall(), request_stop() and join()."""

    def __init__(self, cfg, run: int, clock, *, factory: Callable, wait: Callable, resolver, backoff: tuple, poll_s: float, emit: Callable, ring_capacity: int, log: Callable | None):
        self.cfg = cfg
        self.run = run
        self._thread: threading.Thread | None = None
        self._tlock = threading.RLock()                          # start_thread() holds it from making the thread until the thread is published: nobody sees a thread that has not started
        self._clock, self._wait, self._backoff, self._poll_s, self._emit, self._log = clock, wait, backoff, poll_s, emit, log
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._ring = live.Ring(ring_capacity)
        self._gap_ring = live.Ring(GAP_RING)
        self._state = "connecting"
        self._phase = "open"                                     # "open": the next step connects; "read": the next step reads
        self._finishing = False                                  # finish() has begun (it may still be telling the listeners) ...
        self._done = False                                       # ... and has told them everything: the run is over
        self._failed = False
        self._problem: live_sources.SourceProblem | None = None
        self._attempt = 0
        self._retry_at: int | None = None
        self._life_ns: int | None = None                         # the last sign of life: the start, a connect, a batch
        self._ever_connected = False
        self._mark: tuple[int, int] | None = None                # (time, rows) a second ago, for the measured rate
        self._measured_hz: float | None = None
        self._stream: live.Stream | None = None
        self._source: live_sources.Source | None = None
        now = clock.now_ns()
        self._life_ns = now
        ctx = live_sources.Context(clock.now_ns, self._ctx_wait, resolver)
        problem = self._build(factory, ctx, now)
        if problem is not None:
            self._problem, self._failed, self._phase, self._state = problem, True, "done", "failed"
            self._say(problem)

    def _build(self, factory, ctx, now: int):
        try:
            source = factory(self.cfg, ctx)
            self._stream = live.Stream.from_config(self.cfg, time_basis=source.time_basis, device_clock=source.device_clock, offset_ns=source.offset_ns, start_ns=now)
            self._source = source
        except live_sources.SourceProblem as p:
            return p
        except live.LiveError:
            return live_sources.SourceProblem("bad_settings")
        except Exception:                                        # noqa: BLE001 - a factory that fails is a refusal in our own words
            return live_sources.SourceProblem("unexpected")
        return None

    def _ctx_wait(self, seconds: float) -> bool:
        if self._stop.is_set():
            return True
        return bool(self._wait(self._stop, seconds if seconds > 0 else 0.0))

    def _say(self, problem) -> None:
        if self._log is not None:
            try:
                self._log(f"Live source {self.cfg.id}: {problem.text}")
            except Exception:                                    # noqa: BLE001 - a log hook never stops a run
                pass

    # ---- state
    @property
    def done(self) -> bool:
        """The run is over: finish() has run to its end, and the "end" event has been told."""
        return self._done

    @property
    def thread(self) -> threading.Thread | None:
        """The thread of the run once it has been started (None before: join() of a thread that has not started raises RuntimeError, so no such thread is ever visible)."""
        with self._tlock:
            return self._thread

    @property
    def state(self) -> str:
        return self._state

    @property
    def running(self) -> bool:
        """A thread is alive, or (a run driven by hand) the run is not finished."""
        t = self.thread
        return t.is_alive() if t is not None else not self.done

    # ---- one unit of work
    def step(self) -> float | None:
        """Does one thing and returns the seconds to wait before the next call, or None when the run is over (stopped or failed). While a connection is up the wait is 0: read()
        itself waits (at most POLL_S). After a lost connection it is the back-off. The caller (the thread, or a test) does the waiting."""
        if self._finishing or self._done:
            return None
        if self._stop.is_set() or self._phase == "done":
            self.finish()
            return None
        try:
            return self._open_once() if self._phase == "open" else self._read_once()
        except Exception:                                        # noqa: BLE001 - a mistake in the hub or a source is a state of the run, not the end of the thread
            return self._trouble(live_sources.SourceProblem("unexpected"))

    def _open_once(self) -> float | None:
        try:
            self._source.open()
        except live_sources.SourceProblem as p:
            return self._trouble(p)
        except Exception:                                        # noqa: BLE001
            return self._trouble(live_sources.SourceProblem("unexpected"))
        now = self._clock.now_ns()
        if self._source.device_clock is not None:
            self._source.device_clock.reset()                    # the device's clock may have restarted with the device
        with self._lock:
            self._stream.resumed(now)
            self._life_ns = now
            self._ever_connected = True
            self._problem, self._retry_at = None, None
            self._phase, self._state = "read", "connected"
        return 0.0

    def _read_once(self) -> float | None:
        try:
            readings = self._source.read(self._poll_s)
        except live_sources.SourceProblem as p:
            return self._trouble(p)
        except Exception:                                        # noqa: BLE001
            return self._trouble(live_sources.SourceProblem("unexpected"))
        now = self._clock.now_ns()                               # the arrival time of the batch
        if readings:
            with self._lock:
                samples = self._stream.feed(readings, now)
                gaps = self._stream.take_gaps()
                self._life_ns = now
                if samples:
                    self._attempt = 0                            # rows arrived: the next loss starts the waits again from the shortest
                    self._state = "receiving"
                self._measure(now)
            self._publish(now, samples, gaps)
        else:
            with self._lock:
                if self._stream.check_stall(now):
                    self._state = "stalled"
                self._measure(now)
        return 0.0

    def _trouble(self, problem) -> float | None:
        """A connect or a read failed. A problem that waiting cannot cure ends the run; otherwise: the stream notes the loss and the back-off is returned."""
        now = self._clock.now_ns()
        self._close_source()
        self._say(problem)
        if not problem.retry:
            with self._lock:
                self._failed, self._problem = True, problem
            self.finish()
            return None
        delay = backoff_seconds(self._attempt, self._backoff)
        with self._lock:
            self._stream.lost(now)
            self._problem = problem
            self._attempt += 1
            self._retry_at = now + round(delay * NS)
            self._phase, self._state = "open", "reconnecting"
        return delay

    def _close_source(self) -> None:
        try:
            self._source.close()
        except Exception:                                        # noqa: BLE001 - closing never stops a run
            pass

    def _measure(self, now: int) -> None:
        """The rows per second of the last second or longer (called with the lock held)."""
        if self._mark is None:
            self._mark = (now, self._stream.counters()["rows"])
        elif now - self._mark[0] >= NS:
            rows = self._stream.counters()["rows"]
            self._measured_hz = (rows - self._mark[1]) * NS / (now - self._mark[0])
            self._mark = (now, rows)

    def _publish(self, now: int, samples: list, gaps: list) -> None:
        if not samples and not gaps:
            return
        if gaps:
            self._gap_ring.extend(gaps)                          # gaps first: a page never sees the row after a hole before it knows about the hole
        if samples:
            self._ring.extend(samples)
        self._emit(Event("batch", self.cfg.id, self.run, now, tuple(samples), tuple(gaps), self._state))

    # ---- the end
    def finish(self) -> None:
        """The stop sequence (see the module text). Idempotent; called by the thread, or by hand for a run driven by hand. Never raises."""
        with self._lock:
            if self._finishing or self._done:
                return
            self._finishing = True
        try:
            try:
                now = self._clock.now_ns()
            except Exception:                                    # noqa: BLE001
                now = self._life_ns or 0
            gaps: list = []
            if self._stream is not None:
                try:
                    with self._lock:
                        self._stream.finish(now)
                        gaps = self._stream.take_gaps()
                except Exception:                                # noqa: BLE001
                    gaps = []
            if self._source is not None:
                self._close_source()
            with self._lock:
                self._state = "failed" if self._failed else "stopped"
                self._retry_at = None
                state = self._state
            try:
                if gaps:
                    self._gap_ring.extend(gaps)
                    self._emit(Event("batch", self.cfg.id, self.run, now, (), tuple(gaps), state))
                self._emit(Event("end", self.cfg.id, self.run, now, (), (), state))
            except Exception:                                    # noqa: BLE001
                pass
        finally:
            with self._lock:
                self._done = True

    def request_stop(self) -> None:
        with self._lock:
            if not self._finishing and not self._done and self._state != "failed":
                self._state = "stopping"
        self._stop.set()

    def start_thread(self) -> None:
        """Starts the thread that calls step() until the run is over. Once only."""
        with self._tlock:
            if self._thread is not None:
                raise live.LiveError("This source is already running.", "source_running")
            t = threading.Thread(target=self._thread_main, name=f"{THREAD_PREFIX}{self.run}", daemon=True)
            t.start()
            self._thread = t                                     # published only after it has started: a stop that comes in between finds no thread and ends the run itself

    def _thread_main(self) -> None:
        try:
            while True:
                delay = self.step()
                if delay is None:
                    return
                if delay > 0 and self._wait(self._stop, delay):
                    return                                       # stopping: the finally clause finishes the run
        except Exception:                                        # noqa: BLE001 - nothing ends a thread without a trace
            with self._lock:
                self._failed, self._problem = True, live_sources.SourceProblem("unexpected")
        finally:
            try:
                self.finish()
            except Exception:                                    # noqa: BLE001
                with self._lock:
                    self._done, self._state = True, "failed"

    def join(self, timeout: float | None = None) -> bool:
        """Waits for the thread; True when it has ended (also when there is none). Called from the run's own thread (a listener that stops its source) it cannot wait for itself: it
        returns False at once, and the run ends when the listener returns."""
        t = self.thread
        if t is None:
            return True
        if t is threading.current_thread():
            return False
        t.join(timeout)
        return not t.is_alive()

    # ---- the watchdog
    def check_stall(self, now_ns: int | None = None) -> bool:
        """True while the run is connected and silent for stall_s or more (live.Stream.check_stall, under the lock). Sets the state "stalled". The gap itself is made by the next
        row (or by the end of the run)."""
        now = self._clock.now_ns() if now_ns is None else now_ns
        with self._lock:
            if self._finishing or self._done or self._stream is None or self._phase != "read":
                return False
            stalled = self._stream.check_stall(now)
            if stalled and self._state in ("connected", "receiving"):
                self._state = "stalled"
            return stalled

    def closing_gaps(self, end_ns: int) -> list:
        """The gaps that finish() would make if the run ended at `end_ns` now, worked out on a COPY of the stream: the run itself is not changed (a recorder that stops while the
        source goes on asks for these, so that the hole that is open at the end of the recording is in its gaps file). [] for a run that is over."""
        with self._lock:
            if self._finishing or self._done or self._stream is None:
                return []
            twin = copy.deepcopy(self._stream)                   # the run takes the gaps of a batch in the same step as the batch: none are waiting in the copy
        twin.finish(end_ns)
        return twin.take_gaps()

    # ---- what the page and the tests read
    def read(self, cursor: int, max_items: int) -> live.RingRead:
        return self._ring.read(cursor, max_items)

    def read_gaps(self, cursor: int, max_items: int) -> live.RingRead:
        return self._gap_ring.read(cursor, max_items)

    def status(self) -> dict:
        """A plain dict that is safe to send to the page: numbers, fixed sentences, and the id, kind and label the owner wrote. Nothing from the settings (no host, port, port name, address)."""
        now = self._clock.now_ns()
        with self._lock:
            counters = self._stream.counters() if self._stream is not None else dict.fromkeys(("rows", "repaired", "duplicate", "late", "nonfinite", "rejected", "gaps", "missing"), 0)
            state, problem, attempt = self._state, self._problem, self._attempt
            life, retry_at, measured = self._life_ns, self._retry_at, self._measured_hz
            basis = self._stream.time_basis if self._stream is not None else None
        try:
            source_counters = dict(self._source.counters()) if self._source is not None else {}
        except Exception:                                        # noqa: BLE001
            source_counters = {}
        silent = state in ("connected", "receiving", "stalled") and life is not None
        return build_status(self.cfg, state=state, run=self.run, running=self.running, problem=problem, attempt=attempt, retry_in_s=(max(0.0, (retry_at - now) / NS) if retry_at is not None
                            and state == "reconnecting" else None), silence_s=((max(0, now - life) / NS) if silent else None), measured_hz=measured, counters=counters,
                            source_counters=source_counters, time_basis=basis, next_seq=self._ring.next_seq, gaps_next_seq=self._gap_ring.next_seq, capacity=self._ring.capacity)


def build_status(cfg, *, state: str = "idle", run: int = 0, running: bool = False, problem=None, attempt: int = 0, retry_in_s=None, silence_s=None, measured_hz=None,
                 counters: dict | None = None, source_counters: dict | None = None, time_basis: str | None = None, next_seq: int = 0, gaps_next_seq: int = 0, capacity: int = 0) -> dict:
    """The status dict of one source (see Hub.status)."""
    return {
        "id": cfg.id, "kind": cfg.kind, "label": cfg.label, "kind_info": live.describe_kind(cfg.kind),
        "channels": [{"id": c.id, "label": c.label, "unit": c.unit} for c in cfg.channels], "rate_hz": cfg.rate_hz, "stall_s": cfg.stall_s,
        "state": state, "state_text": STATE_TEXT[state], "running": running, "run": run, "attempt": attempt,
        "problem": problem.code if problem is not None else None, "last_error": problem.text if problem is not None else None, "retry_in_s": retry_in_s, "silence_s": silence_s,
        "measured_hz": measured_hz, "time_basis": time_basis or live.KIND_TIME_BASIS[cfg.kind], "counters": dict(counters or dict.fromkeys(("rows", "repaired", "duplicate", "late", "nonfinite", "rejected", "gaps", "missing"), 0)),
        "source_counters": dict(source_counters or {}), "next_seq": next_seq, "gaps_next_seq": gaps_next_seq, "capacity": capacity,
    }


class GapPreview:
    """Stands in for a live.Stream where a recorder wants `stream.finish(end_ns)` (live_recorder.Recorder.stop(streams={id: hub.finisher(id)})): finish() returns the gaps that a stop at
    that time would close, and changes nothing. [] when the source was never started or its run is over (the closing gaps of a run that ended were told in its events)."""

    def __init__(self, runner: Runner | None):
        self._runner = runner

    def finish(self, end_ns: int) -> list:
        return self._runner.closing_gaps(end_ns) if self._runner is not None else []


class Hub:
    """The sources of one live.json and their runs.

        hub = Hub(live.read_config(home).sources)
        hub.add_listener(fn)                          # fn(Event): the recorder
        hub.start("wrist")                            # a thread; hub.start("wrist", thread=False) returns the Runner to be driven by hand (r.step(), hub.stop)
        hub.status("wrist"), hub.statuses()           # dicts for the page
        hub.read("wrist", cursor, 500)                # HubRead(run, RingRead of Samples) ; hub.read_gaps(...) the same for Gaps
        hub.watchdog()                                # the ids that are stalled now (also done by every run itself each time its read times out)
        hub.stop("wrist") ; hub.stop_all() ; hub.close()

    Injection (for tests and the selftest mock): clock (an object with now_ns() and drift_ns(); default: a live.AnchoredClock made when the first run starts from wall_ns and
    perf_ns, which default to time.time_ns and time.perf_counter_ns), wait(stop_event, seconds) -> bool (True: stopping; default Event.wait), factory(cfg, ctx) -> Source (default
    live_sources.create_source; it runs in the thread that calls start() and must only MAKE the object: connecting happens in open(), in the run's own thread), resolver (names for the guard), backoff (a tuple of seconds), poll_s, join_s, ring_capacity (samples per ring; default 120 s of the rate), log(text)
    (default: nothing is logged), atexit_hook (True: close() runs at a normal exit; registered when the first run starts)."""

    def __init__(self, sources: Iterable, *, clock=None, wall_ns: Callable[[], int] | None = None, perf_ns: Callable[[], int] | None = None, wait: Callable | None = None,
                 factory: Callable | None = None, resolver: Callable | None = None, backoff: tuple = BACKOFF_S, poll_s: float = POLL_S, join_s: float = JOIN_S,
                 ring_capacity: int | None = None, log: Callable | None = None, atexit_hook: bool = True):
        bad = live.LiveError("The list of sources is not usable.", "sources_invalid")
        try:
            cfgs = tuple(sources)
        except TypeError:
            raise bad from None
        ids = [getattr(c, "id", None) for c in cfgs]
        if not all(isinstance(c, live.SourceConfig) for c in cfgs) or len(set(ids)) != len(ids) or len(cfgs) > live.MAX_SOURCES:
            raise bad
        if not isinstance(backoff, tuple) or not backoff or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 3600 for x in backoff) \
                or not isinstance(poll_s, (int, float)) or isinstance(poll_s, bool) or not 0 < poll_s <= 60 or not isinstance(join_s, (int, float)) or isinstance(join_s, bool) \
                or not 0 <= join_s <= 600 or (ring_capacity is not None and not (isinstance(ring_capacity, int) and not isinstance(ring_capacity, bool) and 1 <= ring_capacity <= live.MAX_RING_CAPACITY)):
            raise bad
        self._cfgs = {c.id: c for c in cfgs}
        self._order = tuple(ids)
        self._fixed_clock = clock
        self._clock = clock
        self._wall, self._perf = wall_ns, perf_ns
        self._wait = wait or _wait_default
        self._factory = factory or live_sources.create_source
        self._resolver = resolver
        self._backoff, self._poll_s, self._join_s, self._ring_capacity, self._log = backoff, float(poll_s), float(join_s), ring_capacity, log
        self._use_atexit = bool(atexit_hook)
        self._lock = threading.Lock()                            # the dicts and the flags below, never held for more than a few lines
        self._start_lock = threading.Lock()                      # one start at a time (the anchor may wait up to 50 ms for the wall clock to tick)
        self._current: dict[str, Runner] = {}
        self._runs: dict[str, int] = {}
        self._listeners: tuple = ()
        self._listener_errors = 0
        self._closed = False
        self._atexit_set = False

    # ---- the configured sources
    def ids(self) -> tuple[str, ...]:
        return self._order

    def config(self, source_id: str):
        """The live.SourceConfig of an id (LiveError source_unknown)."""
        cfg = self._cfgs.get(source_id) if isinstance(source_id, str) else None
        if cfg is None:
            raise live.LiveError(_UNKNOWN, "source_unknown")
        return cfg

    def banner(self) -> str | None:
        """live.banner_text of the kinds of all sources (the page shows it while any source is made-up or not tested with a real device)."""
        return live.banner_text(c.kind for c in self._cfgs.values())

    @property
    def clock(self):
        """The clock of the current session (None before the first start)."""
        return self._clock

    @property
    def listener_errors(self) -> int:
        return self._listener_errors

    # ---- listeners
    def add_listener(self, fn: Callable) -> None:
        if not callable(fn):
            raise live.LiveError("A listener must be a function.", "sources_invalid")
        with self._lock:
            if fn not in self._listeners:
                self._listeners = self._listeners + (fn,)

    def remove_listener(self, fn: Callable) -> None:
        with self._lock:
            self._listeners = tuple(f for f in self._listeners if f != fn)

    def _emit(self, event: Event) -> None:
        for fn in self._listeners:                               # a tuple that is replaced, never changed: no lock is held while a listener runs
            try:
                fn(event)
            except Exception:                                    # noqa: BLE001 - a listener that fails must not stop the run
                with self._lock:
                    self._listener_errors += 1

    # ---- start and stop
    def start(self, source_id: str, *, thread: bool = True) -> Runner:
        """Starts a new run of the source (thread=False: the Runner is returned for the caller to drive with step()). LiveError source_unknown, source_running (the last run is not
        finished), hub_closed. A source that cannot be made (not set up, bad settings) gives a Runner in the state "failed" (see its status), not an exception."""
        cfg = self.config(source_id)
        with self._start_lock:
            with self._lock:
                if self._closed:
                    raise live.LiveError("Live input has been shut down.", "hub_closed")
                last = self._current.get(source_id)
                if last is not None and not last.done:
                    raise live.LiveError("This source is already running.", "source_running")
                run = self._runs.get(source_id, 0) + 1
                active = any(not r.done for r in self._current.values())
                clock = self._clock
            if self._fixed_clock is None and (clock is None or not active):
                wall = self._wall or time.time_ns
                perf = self._perf or time.perf_counter_ns
                clock = live.AnchoredClock(wall, perf)           # waits up to 50 ms for the wall clock to tick: outside self._lock
            capacity = self._ring_capacity or live.ring_capacity(cfg.rate_hz)
            runner = Runner(cfg, run, clock, factory=self._factory, wait=self._wait, resolver=self._resolver, backoff=self._backoff, poll_s=self._poll_s, emit=self._emit,
                            ring_capacity=capacity, log=self._log)
            with self._lock:
                self._clock = clock
                self._current[source_id] = runner
                self._runs[source_id] = run
                register = self._use_atexit and not self._atexit_set
                self._atexit_set = self._atexit_set or register
        if register:
            atexit.register(self.close)
        self._emit(Event("start", cfg.id, run, clock.now_ns(), (), (), runner.state))
        if runner.state == "failed":
            runner.finish()                                      # a run that could not be made ends at once (the end event follows)
        elif thread:
            runner.start_thread()
        return runner

    def stop(self, source_id: str, join_s: float | None = None) -> bool:
        """Stops the source's run and waits for its thread: True when it has ended (also when it was not running). False when the thread did not come back within join_s
        (default: the hub's): its state is then "stopping"."""
        self.config(source_id)
        with self._lock:
            runner = self._current.get(source_id)
        if runner is None or runner.done:
            return True
        runner.request_stop()
        if runner.thread is None:
            runner.finish()
            return True
        return runner.join(self._join_s if join_s is None else join_s)

    def stop_all(self, join_s: float | None = None) -> list[str]:
        """Stops every run; the ids whose thread did not end within the shared deadline."""
        with self._lock:
            runners = list(self._current.values())
        for r in runners:
            if not r.done:
                r.request_stop()
        deadline = time.monotonic() + (self._join_s if join_s is None else join_s)
        left: list[str] = []
        for r in runners:
            if r.thread is None:
                r.finish()
            elif not r.join(max(0.0, deadline - time.monotonic())):
                left.append(r.cfg.id)
        return left

    def close(self) -> list[str]:
        """Stops everything and refuses further starts (the atexit hook). Returns the ids that did not stop in time."""
        with self._lock:
            self._closed = True
            registered, self._atexit_set = self._atexit_set, False
        left = self.stop_all()
        if registered:
            atexit.unregister(self.close)
        return left

    # ---- what the page asks
    def runner(self, source_id: str) -> Runner | None:
        """The current (or last) run of a source, or None when it was never started."""
        self.config(source_id)
        with self._lock:
            return self._current.get(source_id)

    def finisher(self, source_id: str) -> GapPreview:
        """A GapPreview of the source's current run (see GapPreview)."""
        return GapPreview(self.runner(source_id))

    def status(self, source_id: str) -> dict:
        """The status dict of one source (see build_status for the keys): id, kind, label, kind_info (title, simulated, verification, network), channels, rate_hz, stall_s, state, state_text,
        running, run, attempt, problem (a short code or None), last_error (a fixed sentence or None), retry_in_s, silence_s, measured_hz, time_basis, counters, source_counters, next_seq,
        gaps_next_seq, capacity. No host, port, path or device name is in it."""
        runner = self.runner(source_id)
        return runner.status() if runner is not None else build_status(self.config(source_id))

    def statuses(self) -> list[dict]:
        return [self.status(i) for i in self._order]

    def read(self, source_id: str, cursor: int = 0, max_items: int | None = None, *, run: int | None = None) -> HubRead:
        """The samples of the source's current run from `cursor` on (at most max_items, never more than live.POLL_MAX). `run`: the run the caller thinks it is polling; when it is
        another one the read starts at the oldest sample of the current run and carries reset=True (dropped_before 0)."""
        return self._read(source_id, cursor, max_items, run, False)

    def read_gaps(self, source_id: str, cursor: int = 0, max_items: int | None = None, *, run: int | None = None) -> HubRead:
        return self._read(source_id, cursor, max_items, run, True)

    def _read(self, source_id: str, cursor: int, max_items, run, gaps: bool) -> HubRead:
        runner = self.runner(source_id)
        if max_items is not None and (not isinstance(max_items, int) or isinstance(max_items, bool)):
            raise live.LiveError("The place to read from is not a whole number of zero or more.", "cursor_invalid")
        if run is not None and (not isinstance(run, int) or isinstance(run, bool)):
            raise live.LiveError("The number of the run is not usable.", "run_invalid")
        limit = live.POLL_MAX if max_items is None else min(max_items, live.POLL_MAX)
        if runner is None:
            live.Ring(1).read(cursor, limit)                    # the same refusals as a run's ring gives
            return HubRead(0, live.RingRead(0, [], 0, 0, False))
        get = runner.read_gaps if gaps else runner.read
        if run is not None and run != runner.run:
            r = get(0, limit)
            return HubRead(runner.run, r._replace(dropped_before=0, reset=True))
        return HubRead(runner.run, get(cursor, limit))

    def watchdog(self, now_ns: int | None = None) -> list[str]:
        """The ids of the runs that are stalled (connected and silent for stall_s or more) at `now_ns` (default: now by the clock). A cheap call for a status route to make when
        the source's thread may be stuck in a read that does not come back."""
        with self._lock:
            runners = list(self._current.values())
        return [r.cfg.id for r in runners if not r.done and r.check_stall(now_ns)]

    def drift_ns(self) -> int | None:
        """How far the PC's wall clock has moved against the session's anchor (live.AnchoredClock.drift_ns), None before the first start or for an injected clock without it."""
        fn = getattr(self._clock, "drift_ns", None)
        return fn() if callable(fn) else None
