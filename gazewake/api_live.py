"""The routes of the Live feature (live sensor input and recording). Importing this module registers them (see routes.py) and tells the page that the "live" feature
exists. "live" is an OPTIONAL feature (features.OPTIONAL_FEATURE_MODULES): this module is imported only when GAZEWAKE_FEATURES or features.txt names it, so with the switch off
there is no route, no feature name, no console line, no thread, no socket and no file or folder, and the files of the tab (features.OPTIONAL_FEATURE_STATIC) answer 404.
Switched on, importing it still starts nothing: the sources are read from live.json, and the hub is made, on the FIRST REQUEST (never at import), so a developer's own profile
never reaches an unrelated test. GazeWake never writes live.json; the browser never sends a host, a port, a path or a device name, only the ids of sources that live.json lists.

THE PARTS. gazewake/live.py (the pure core: rows, gaps, rings, live.json, the private-network guard, the table of what is verified), live_hub.py (one thread per started source),
live_sources.py (made-up data, lines over TCP), live_recorder.py (the folder of a session, the raw record, the files for the viewer), and this module: only the glue and the routes.
Nothing here opens a socket or a file of its own except through those modules.

WHAT IS HONEST HERE. Only the made-up kind ("simulated") is ever called verified, and only as "synthetic". Every other kind reports status "unverified" in every answer that holds a
source (live.verification: there is no "checked"), and `banner` is a sentence while any source exists. Nothing is sent to a device. No answer holds a path, an address, a port, a
port name or a name of a device: labels come from live.json (the owner typed them), and every other sentence is fixed.

THE ROUTES  (JSON; every POST reads its body FIRST with req.json(): the Origin, the content type and the size are checked before anything is done. A refusal is 400, 409, 412 or 500
with {"error": sentence, "code": word}, never 403 or 404 for a gate (docs/INTERFACES.md section 9); an unknown source or session is a 400. A wrong method is the server's 405 with Allow.)

    GET  api/live/status
         -> {"version": 1, "config": {"state": "missing"|"empty"|"invalid"|"ok", "text": sentence, "problems": [sentence]}, "banner": sentence|null, "t0_ns": "<decimal text>",
             "now_ms": number, "sources": [source], "recording": null | recording, "last_session": null | id, "limits": {...}}
         It makes no folder and no file. "ok" means live.json lists at least one usable source; the other states are calm sentences for the tab ("missing" and "empty" are normal).
    POST api/live/reload  {}
         -> the same answer as status, after GazeWake read live.json again. 409 "busy" while a source or a recording is running.
    POST api/live/sources/<id>/start  {}   and   POST api/live/sources/<id>/stop  {}
         -> {"version": 1, "source": source}. Start of a source that runs: 409 "source_running". A source that cannot be made (a kind that is not set up on this PC, public address) is a 200
         with state "failed" and a fixed sentence in last_error. Stop of a source that does not run is a 200 (nothing to do); a source that does not let go in time is a 409 "source_busy".
    POST api/live/poll  {"streams": {"<id>": {"run": n|null, "cursor": n, "gaps": n}, ...}, "max": 1..2000}
         -> {"version": 1, "now_ms": number, "streams": {"<id>": answer}, "recording": null | recording}   (at most 8 streams; `max` defaults to 1000, and a stream of many channels
            gets fewer rows: at most 100,000 numbers per stream and answer). answer = {"run": n, "seq0": n, "next": n, "n": rows, "dropped_before": n, "reset": bool, "t_ms": [rows],
            "flags": [rows], "v": [[rows] per channel], "gaps": {"seq0", "next", "dropped_before", "reset", "items": [{"kind", "t0_ms", "t1_ms", "missing": n|null, "text"}]},
            "source": source, "verification": "synthetic"|"unverified"}.
         CURSORS. Ask with the `next` of the last answer (0 the first time) and the `run` of the last answer (null the first time). `dropped_before` is exactly how many rows
         the page asked for that were already overwritten (the ring holds 120 s of the source's rate, at least 2,000 rows); `reset` is true when the cursor was ahead of everything
         written, or the page named another run than the current one: the answer then starts at the oldest row of the current run and dropped_before is 0. A source that was never
         started answers run 0, next 0. t_ms is milliseconds since t0_ns of the status answer (decimal text of nanoseconds since 1970; the same clock as now_ms); flags are the bits
         of limits.flag_bits (a row with duplicate or late is in the answer, but never in the file for the viewer).
    POST api/live/record/start  {"label": text of at most 60 characters (optional), "sources": [id, ...] (optional: every running source)}
         -> {"version": 1, "recording": recording}. Every listed source must be running (409 "source_not_running"); with none running 409 "no_running_source"; a recording that runs:
            409 "recording_running"; 412 "disk_low" (below 500 MB free), "folder_invalid", "disk_unknown"; 500 "not_saved". The label is a label only (a participant code is fine); it is
            never part of a file name.
    POST api/live/record/stop  {}
         -> {"version": 1, "session": summary, "replay": replay}. 409 "not_recording" when none runs. The sources go on running; the files for the viewer are made before it answers
            (about a second for an hour of 200 values per second and 10 channels).
    GET  api/live/sessions
         -> {"version": 1, "sessions": [summary], "total": n, "notes": [sentence]}   the newest 200; a session of this program that still records is "recording"; one that
            a closed window or a power cut left behind is "interrupted" (live_recorder.list_sessions). Makes no folder.
    GET  api/live/sessions/<id>
         -> {"version": 1, "session": summary, "replay": replay}   (an id that is not a session of this PC: 400 "bad_session_id" or "unknown_session"; 412 "home_invalid" when GazeWake
            cannot name its own folder, for example because it would be on a network: nothing is then looked for, listed or made, and the list of sessions is empty with a note)
    POST api/live/sessions/<id>/rebuild  {}
         -> {"version": 1, "session": summary, "replay": replay, "warnings": [sentence]}   makes the files for the viewer again from the raw record (an interrupted session, or one whose
            files were lost). 409 "session_active" while it records, "session_damaged", "rebuild_running".

  source   = the status dict of live_hub (id, kind, label, kind_info {kind, title, simulated, verification {status, verified, text}, network}, channels [{id, label, unit}], rate_hz, stall_s,
             state, state_text, running, run, attempt, problem, last_error, retry_in_s, silence_s, measured_hz, time_basis, counters {rows, repaired, duplicate, late, nonfinite,
             rejected, gaps, missing}, source_counters, next_seq, gaps_next_seq, capacity) plus "in_recording": bool.
  recording = live_recorder.Recorder.status (id, state "recording"|"halted", label, problem, started_ms, elapsed_s, bytes_saved, bytes_waiting, free_mb, rows_not_saved, streams
              {id: {rows, gaps, rows_not_saved, last_ms}}) plus "sources": [id].
  summary  = live_recorder's session summary (see its module text; no path, no time in nanoseconds).
  replay   = {"ready": bool, "sources": [{"source", "label", "simulated", "verification", "parts", "rows", "channels", "files": [{"name", "group"}]}], "shift_limit_s": 3600,
              "how": sentence, "notes": [sentence]}: the files of a session for the viewer, by name only (the folder is GazeWake's own folder, then live, then sessions, then the id,
              then signals; nothing here is a path).

THE GLUE. One service per home folder (made on the first request): the config (live_read), the hub (live_hub.Hub, atexit hook off), and at most one recording. A hub listener sends
every "batch" event of a recorded source to the recorder (gaps first, then rows) and every "start" event to Recorder.new_run (a source stopped and started again inside a recording
leaves a gap). While a recording runs, one small thread ("gazewake-live-tick", every half second) ticks the hub's watchdog and the recorder (flush, fsync, heartbeat, disk check);
it exists only then. ONE exit hook, registered by the first start of a source or of a recording, closes the hub (sources first) and then stops the recording ("exit"). A recording is
never started from the page without a source that runs, and it is never refused for lack of a video: it belongs to no recording of the viewer.

TESTS AND HARNESSES: configure(hub=..., threads=..., ...) replaces how the service is made (a manual clock, a ring of a few rows, a fake factory, sources driven by hand), and
close_all() shuts everything down. They are the only way into the module besides the routes; nothing in them is used by the program itself.
"""
from __future__ import annotations

import atexit
import contextlib
import os
import threading
import time
from typing import NamedTuple

from . import live, live_hub, live_recorder
from .annotations import StoreError, home_folder
from .routes import HttpError, Request, Response, feature, route

feature("live")

SID = r"(?P<sid>[^/]{1,100})"
XID = r"(?P<xid>[^/]{1,100})"
MAX_WHOLE = 2 ** 53                                    # the biggest number of a body that is read as a cursor, a run or a count
POLL_DEFAULT = 1000                                    # rows per stream in a poll answer when the page does not say
POLL_VALUES_MAX = 100_000                              # numbers (rows x channels) per stream in one poll answer
GAPS_PER_POLL = 200
POLL_INTERVAL_MS = 250                                 # what the page is told to use (4 Hz)
TICK_S = 0.5                                           # the ticker's period: well under the recorder's FLUSH_S (1 s)
SHIFT_LIMIT_S = 3600                                   # alignment.MAX_SHIFT_S (a test compares them)
TICKER_NAME = "gazewake-live-tick"
FLAG_BITS = {name: 1 << i for i, name in enumerate(live.FLAG_NAMES)}
LIMITS = {
    "max_sources": live.MAX_SOURCES, "max_channels": live.MAX_CHANNELS, "poll_default": POLL_DEFAULT, "poll_max": live.POLL_MAX, "poll_values_max": POLL_VALUES_MAX,
    "poll_streams_max": live.MAX_SOURCES, "gaps_per_poll": GAPS_PER_POLL, "poll_interval_ms": POLL_INTERVAL_MS, "label_max": live.LABEL_MAX, "disk_start_mb": live.DISK_MIN_START_MB,
    "disk_stop_mb": live.DISK_STOP_MB, "shift_limit_s": SHIFT_LIMIT_S, "sessions_listed": live_recorder.MAX_LISTED, "flag_bits": FLAG_BITS, "gap_kinds": list(live.GAP_KINDS),
}

BAD_BODY_TEXT = "The request does not have the shape GazeWake expects. Reload the page and try again."
BAD_POLL_TEXT = "The request for new values does not have the shape GazeWake expects. Reload the page and try again."
BAD_CURSOR_TEXT = "A place to read from, and the number of a run, must be whole numbers of zero or more."
BAD_MAX_TEXT = f"The number of rows asked for must be a whole number from 1 to {live.POLL_MAX:,}."
TOO_MANY_STREAMS_TEXT = f"One request can ask for at most {live.MAX_SOURCES} sources."
BAD_SOURCES_TEXT = "The sources of a recording must be a list of the ids written in live.json."
NO_HOME_TEXT = "GazeWake could not find its own folder, so live input has nothing to read and nowhere to save."
NO_HOME_HEADLINE = "Live input is switched on, but GazeWake could not find its own folder, so no sources are listed."
BUSY_RELOAD_TEXT = "A source or a recording is still running. Stop it first, then ask GazeWake to read live.json again."
NONE_RUNNING_TEXT = "Start at least one source before you record."
NOT_RUNNING_TEXT = "A recording can only include sources that are running. Start the source first."
RECORDING_RUNNING_TEXT = "A recording is already running. Stop it first."
SOURCE_BUSY_TEXT = "The source has not stopped yet. It stops as soon as the device lets go."
REBUILD_BUSY_TEXT = "This session is being rebuilt right now. Try again in a moment."
NOT_READABLE_TEXT = "The saved live sessions cannot be read (no permission, or the drive is not there)."
MAYBE_RUNNING_TEXT = "This session may still be recording in another GazeWake window, so the rebuilt files may not be complete."
NO_FILES_TEXT = "This session has no files for the viewer yet. If it was interrupted, use Rebuild."
REPLAY_HOW_TEXT = ("To look at a session in the viewer, close GazeWake and start it again with the option --signals pointing at one of these files "
                   "(the person who set up GazeWake knows how). Then move the track into place in the Alignment tab, by up to 3,600 seconds.")
HOME_NOTE_TEXT = "GazeWake could not find its own folder, so no live sessions are listed."

# one table for every code that can come out of the three modules; a code that is not here is a 400
STATUS_OF_CODE = {
    "source_running": 409, "hub_closed": 409, "source_busy": 409, "busy": 409, "recording_running": 409, "source_not_running": 409, "no_running_source": 409, "rebuild_running": 409,
    "not_recording": 409, "session_active": 409, "session_damaged": 409,
    "disk_low": 412, "folder_invalid": 412, "disk_unknown": 412, "home_invalid": 412,
    "not_saved": 500, "not_readable": 500,
}


# ---------------------------------------------------------------------------------------------------------------------------------
# the one way to refuse
# ---------------------------------------------------------------------------------------------------------------------------------
def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    """A plain sentence and a short code (and `more` fields)."""
    return HttpError(status, text, fields={"code": code, **more})


def _from_live(e: live.LiveError) -> HttpError:
    code = e.code if isinstance(getattr(e, "code", None), str) else "bad_request"
    return _refuse(STATUS_OF_CODE.get(code, 400), str(e), code)


def _from_recorder(e: live_recorder.RecorderError) -> HttpError:
    return _refuse(e.status, str(e), e.code)


@contextlib.contextmanager
def _mapped():
    """Turns the refusals of the three modules into HttpError. Both error classes are ValueErrors (neither is the other's subclass): they are named, in turn, so that a bare
    ValueError of some bug is NOT taken for a refusal. A StoreError (a folder problem) is never forwarded: its text may quote a path."""
    try:
        yield
    except HttpError:
        raise
    except live_recorder.RecorderError as e:
        raise _from_recorder(e) from None
    except live.LiveError as e:
        raise _from_live(e) from None
    except StoreError:
        raise _refuse(500, NOT_READABLE_TEXT, "not_readable") from None


def _body(req: Request, allowed: set[str] | None = None) -> dict:
    """The JSON body of a POST (read FIRST: this call checks the Origin, the content type and the size), as an object with only the known fields."""
    body = req.json()
    if type(body) is not dict or (allowed is not None and set(body) - allowed):
        raise _refuse(400, BAD_BODY_TEXT, "bad_request")
    return body


def _whole(x, lo: int = 0, hi: int = MAX_WHOLE) -> bool:
    return type(x) is int and lo <= x <= hi


class Ask(NamedTuple):
    run: int | None
    cursor: int
    gaps: int


def parse_poll(body: dict) -> tuple[dict, int]:
    """({id: Ask}, max rows) from the body of a poll. Exact types (a float, a bool or a text is refused), no unknown field, at most live.MAX_SOURCES streams."""
    if set(body) - {"streams", "max"} or type(body.get("streams")) is not dict:
        raise _refuse(400, BAD_POLL_TEXT, "bad_poll")
    streams = body["streams"]
    if len(streams) > live.MAX_SOURCES:
        raise _refuse(400, TOO_MANY_STREAMS_TEXT, "too_many_streams")
    mx = body.get("max", POLL_DEFAULT)
    if not _whole(mx, 1, live.POLL_MAX):
        raise _refuse(400, BAD_MAX_TEXT, "bad_max")
    asks = {}
    for sid, raw in streams.items():
        if type(raw) is not dict or set(raw) - {"run", "cursor", "gaps"}:
            raise _refuse(400, BAD_POLL_TEXT, "bad_poll")
        run, cursor, gaps = raw.get("run"), raw.get("cursor", 0), raw.get("gaps", 0)
        if (run is not None and not _whole(run)) or not _whole(cursor) or not _whole(gaps):
            raise _refuse(400, BAD_CURSOR_TEXT, "cursor_invalid")
        asks[sid] = Ask(run, cursor, gaps)
    return asks, mx


# ---------------------------------------------------------------------------------------------------------------------------------
# the replay information (pure)
# ---------------------------------------------------------------------------------------------------------------------------------
def replay_info(summary: dict) -> dict:
    """What the page may say about the files of a session for the viewer: names and counts, no path. `ready` when at least one source has a file."""
    sources, notes = [], []
    for s in summary.get("streams", []):
        parts = s.get("parts") or 0
        files = []
        if parts:
            try:
                for n in range(1, parts + 1):
                    stem = live.part_stem(s["stem"], n, parts)
                    files.append({"name": stem + ".csv", "group": "Imported: " + stem})
            except live.LiveError:
                files = []
        sources.append({"source": s["id"], "label": s["label"], "simulated": s["simulated"], "verification": s["verification"]["status"], "parts": parts, "rows": s.get("exported_rows"),
                        "channels": s["channels"], "files": files})
    ready = any(s["files"] for s in sources)
    if not ready:
        notes.append(NO_FILES_TEXT)
    return {"ready": ready, "sources": sources, "shift_limit_s": SHIFT_LIMIT_S, "how": REPLAY_HOW_TEXT, "notes": notes}


# ---------------------------------------------------------------------------------------------------------------------------------
# how the service is made (the seam of the tests)
# ---------------------------------------------------------------------------------------------------------------------------------
class Settings(NamedTuple):
    hub: dict                       # options of live_hub.Hub (clock, wall_ns, perf_ns, wait, factory, resolver, backoff, poll_s, join_s, ring_capacity, log ...); atexit_hook is off unless set
    threads: bool                   # True: a thread per started source (and the ticker); False: the sources are driven by hand (hub.runner(id).step()), nothing is started
    ticker: bool                    # False: no ticker thread even with threads
    files: object                   # the disk object of the recorder (None: the real one)
    pump_on_append: bool            # the recorder writes from the thread that appends (True) or only from tick() (False)


def make_settings(hub: dict | None = None, *, threads: bool = True, ticker: bool = True, files=None, pump_on_append: bool | None = None) -> Settings:
    return Settings(dict(hub or {}), bool(threads), bool(ticker), files, (not (threads and ticker)) if pump_on_append is None else bool(pump_on_append))


_SETTINGS = make_settings()
_LOCK = threading.Lock()
_SERVICES: dict = {}                                   # (GAZEWAKE_HOME, LOCALAPPDATA) -> _Service
_EXIT = {"registered": False}


def configure(hub: dict | None = None, *, threads: bool = True, ticker: bool = True, files=None, pump_on_append: bool | None = None) -> None:
    """Replaces how the service is made, after closing every service made so far. For tests and harnesses; the program never calls it."""
    global _SETTINGS
    close_all()
    _SETTINGS = make_settings(hub, threads=threads, ticker=ticker, files=files, pump_on_append=pump_on_append)


def _exit_hook() -> None:
    for svc in list(_SERVICES.values()):
        svc.close("exit")


def _ensure_exit_hook() -> None:
    with _LOCK:
        if _EXIT["registered"]:
            return
        _EXIT["registered"] = True
    atexit.register(_exit_hook)


def current() -> "_Service":
    """The service of the home folder named by the environment now (made on the first call; the config is read then)."""
    key = (os.environ.get("GAZEWAKE_HOME"), os.environ.get("LOCALAPPDATA"))
    with _LOCK:
        svc = _SERVICES.get(key)
    if svc is not None:
        return svc
    made = _Service(key, _SETTINGS)                    # reads live.json (a few KB at most): not under the lock
    with _LOCK:
        svc = _SERVICES.setdefault(key, made)
    if svc is not made:
        made.close("exit")
    return svc


def close_all() -> None:
    """Stops every source and every recording of every service and forgets them (tests; the exit hook does the same at the end of the program)."""
    with _LOCK:
        services = list(_SERVICES.values())
        _SERVICES.clear()
    for svc in services:
        svc.close("exit")


def tick() -> None:
    """One tick of the current service (what the ticker thread does every TICK_S): for a harness that drives time by hand."""
    current().tick()


class _Clock:
    """The clock the recorder is given: the hub's current session clock, and the PC's own clock before the first source has started."""

    def __init__(self, svc: "_Service"):
        self._svc = svc

    def now_ns(self) -> int:
        return self._svc.now_ns()

    def drift_ns(self) -> int:
        d = self._svc.hub.drift_ns()
        return 0 if d is None else d


class _Ticker:
    """One thread that calls `tick` every `interval` seconds until stop(). `wait(stop_event, seconds) -> True when stopping` is injected by tests."""

    def __init__(self, tick, *, interval: float = TICK_S, wait=None):
        self._tick, self._interval = tick, interval
        self._wait = wait or (lambda stop, seconds: stop.wait(seconds))
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self._start_lock = threading.Lock()

    def start(self) -> None:
        with self._start_lock:
            if self.thread is not None:                                   # one thread only, however often this is asked
                return
            t = threading.Thread(target=self._run, name=TICKER_NAME, daemon=True)
            t.start()
            self.thread = t                                               # published after it has started: stop() never joins a thread that has not started

    def _run(self) -> None:
        while not self._wait(self._stop, self._interval):
            try:
                self._tick()
            except Exception:                                             # noqa: BLE001 - a failing tick must not end the ticker
                pass

    def stop(self, join_s: float = 5.0) -> None:
        self._stop.set()
        t = self.thread
        if t is not None and t is not threading.current_thread():
            t.join(join_s)


class _Service:
    """Everything of one home folder: the config, the hub, the recording. Made on the first request. Methods raise live.LiveError / live_recorder.RecorderError (the routes
    map them); the lock `lock` is held only for a few lines, `rec_lock` serialises the start and the stop of a recording and is never needed by a poll or a status."""

    def __init__(self, key: tuple, settings: Settings):
        self.key, self.settings = key, settings
        self.lock = threading.Lock()
        self.rec_lock = threading.Lock()
        self.rec: live_recorder.Recorder | None = None
        self.rec_ids: tuple = ()
        self.last_session: str | None = None
        self.rebuilding: set = set()
        self._feed = None                                                  # (recorder, frozenset of ids) while a recording runs
        self._ticker: _Ticker | None = None
        self.home = None
        try:
            self.home = home_folder()
            self.config = live.read_config(self.home)
        except StoreError:                                                 # the folder cannot be named (no LOCALAPPDATA, a network folder): never forward the text, it may hold a path
            self.config = live.ConfigResult("invalid", (), (NO_HOME_TEXT,), NO_HOME_HEADLINE)
        options = {"atexit_hook": False, **settings.hub}
        clock = options.get("clock")
        self.t0_ns = clock.now_ns() if clock is not None else time.time_ns()
        self.hub = live_hub.Hub(self.config.sources, **options)
        self.hub.add_listener(self._on_event)

    # ---- time
    def now_ns(self) -> int:
        clock = self.hub.clock
        return clock.now_ns() if clock is not None else time.time_ns()

    def _ms(self, t_ns: int) -> float:
        return (t_ns - self.t0_ns) / 1e6

    # ---- the hub -> the recorder
    def _on_event(self, ev) -> None:
        """Called by the run's own thread with no lock held (live_hub.Hub.add_listener): hands what a recorded source made to the recorder. Never raises."""
        feed = self._feed
        if feed is None or ev.source_id not in feed[1]:
            return
        rec = feed[0]
        try:
            if ev.kind == "start":
                rec.new_run(ev.source_id)
            elif ev.kind == "batch":
                if ev.gaps:
                    rec.append_gaps(ev.source_id, ev.gaps, ev.at_ns)
                if ev.samples:
                    rec.append_samples(ev.source_id, ev.samples, ev.at_ns)
        except Exception:                                                  # noqa: BLE001 - a recorder that refuses (stopped, full disk: it says so in its status) never stops a source
            pass

    def tick(self) -> None:
        """The watchdog of the hub and what the recorder does when it is due. Never raises."""
        try:
            self.hub.watchdog()
        except Exception:                                                  # noqa: BLE001
            pass
        rec = self.rec
        if rec is not None:
            try:
                rec.tick()
            except Exception:                                              # noqa: BLE001
                pass

    # ---- what the page reads
    def owned_ids(self) -> tuple:
        rec = self.rec
        return tuple(rec.owned_ids) if rec is not None else ()

    def busy(self) -> bool:
        if self.rec is not None:
            return True
        for sid in self.hub.ids():
            r = self.hub.runner(sid)
            if r is not None and not r.done:
                return True
        return False

    def source_doc(self, sid: str) -> dict:
        st = self.hub.status(sid)
        feed = self._feed                                                   # (read once: the recording may stop between two reads)
        st["in_recording"] = feed is not None and sid in feed[1]
        return st

    def recording_doc(self) -> dict | None:
        with self.lock:
            rec, ids = self.rec, self.rec_ids
        if rec is None:
            return None
        st = rec.status(self.now_ns())
        if st["state"] == "closed":                                         # stopped a moment ago and not yet taken out: the page is told by `last_session` instead
            return None
        return {**st, "sources": list(ids)}

    def status_doc(self) -> dict:
        self.hub.watchdog()                                                 # a source whose thread is stuck in a read cannot say that it is silent: the hub can
        cfg = self.config
        with self.lock:
            last = self.last_session
        return {"version": 1, "config": {"state": cfg.state, "text": cfg.text, "problems": list(cfg.problems)}, "banner": self.hub.banner(), "t0_ns": str(self.t0_ns),
                "now_ms": self._ms(self.now_ns()), "sources": [self.source_doc(sid) for sid in self.hub.ids()], "recording": self.recording_doc(), "last_session": last,
                "limits": LIMITS}

    def poll_doc(self, asks: dict, max_rows: int) -> dict:
        hub = self.hub
        hub.watchdog()
        for sid in asks:                                                    # every id is checked before anything is read: one unknown id refuses the whole request
            hub.config(sid)
        streams = {}
        for sid, ask in asks.items():
            cfg = hub.config(sid)
            nch = len(cfg.channels)
            rows = max(1, min(max_rows, POLL_VALUES_MAX // max(1, nch)))
            got = hub.read(sid, ask.cursor, rows, run=ask.run)
            r = got.read
            items = r.items
            gaps = hub.read_gaps(sid, ask.gaps, GAPS_PER_POLL, run=ask.run).read
            streams[sid] = {
                "run": got.run, "seq0": r.seq0, "next": r.next, "n": len(items), "dropped_before": r.dropped_before, "reset": r.reset,
                "t_ms": [self._ms(s.t_ns) for s in items], "flags": [s.flags for s in items], "v": [[s.values[c] for s in items] for c in range(nch)],
                "gaps": {"seq0": gaps.seq0, "next": gaps.next, "dropped_before": gaps.dropped_before, "reset": gaps.reset,
                         "items": [{"kind": g.kind, "t0_ms": self._ms(g.t_start_ns), "t1_ms": self._ms(g.t_end_ns), "missing": g.missing, "text": g.note} for g in gaps.items]},
                "source": self.source_doc(sid), "verification": live.verification(cfg.kind)["status"],
            }
        return {"version": 1, "now_ms": self._ms(self.now_ns()), "streams": streams, "recording": self.recording_doc()}

    # ---- the sources
    def start_source(self, sid: str) -> dict:
        self.hub.config(sid)
        _ensure_exit_hook()
        self.hub.start(sid, thread=self.settings.threads)
        return self.source_doc(sid)

    def stop_source(self, sid: str) -> dict:
        if not self.hub.stop(sid):
            raise _refuse(409, SOURCE_BUSY_TEXT, "source_busy")
        return self.source_doc(sid)

    def _running(self, sid: str) -> bool:
        r = self.hub.runner(sid)
        return r is not None and not r.done and r.state != "stopping"

    # ---- the recording
    def record_start(self, label, ids) -> dict | None:
        hub = self.hub
        with self.rec_lock:
            with self.lock:
                if self.rec is not None:
                    raise _refuse(409, RECORDING_RUNNING_TEXT, "recording_running")
            if ids is None:
                ids = [sid for sid in hub.ids() if self._running(sid)]
                if not ids:
                    raise _refuse(409, NONE_RUNNING_TEXT, "no_running_source")
            else:
                for sid in ids:
                    hub.config(sid)                                         # unknown: a 400 with the hub's own sentence
                if len(set(ids)) != len(ids):
                    raise _refuse(400, BAD_SOURCES_TEXT, "bad_sources")
                if not ids:
                    raise _refuse(409, NONE_RUNNING_TEXT, "no_running_source")
                if not all(self._running(sid) for sid in ids):
                    raise _refuse(409, NOT_RUNNING_TEXT, "source_not_running")
            _ensure_exit_hook()                                             # (a source can only be listed when the home folder was found: self.home is not None here)
            rec = live_recorder.Recorder.start(self.home, [hub.config(sid) for sid in ids], label=label, clock=_Clock(self), files=self.settings.files,
                                               time_bases={sid: hub.status(sid)["time_basis"] for sid in ids}, pump_on_append=self.settings.pump_on_append)
            self._feed = (rec, frozenset(ids))
            with self.lock:
                self.rec, self.rec_ids = rec, tuple(ids)
            if self.settings.threads and self.settings.ticker:
                self._ticker = _Ticker(self.tick)
                self._ticker.start()
            return self.recording_doc()

    def record_stop(self, reason: str = "user") -> dict:
        with self.rec_lock:
            with self.lock:
                rec, ids = self.rec, self.rec_ids
            if rec is None:
                raise live_recorder.not_recording()
            summary = rec.stop(reason, streams={sid: self.hub.finisher(sid) for sid in ids})
            with self.lock:
                self.rec, self.rec_ids, self.last_session = None, (), summary["id"]
            self._feed = None
            ticker, self._ticker = self._ticker, None
            if ticker is not None:
                ticker.stop()
            return summary

    # ---- the sessions
    def _need_home(self):
        if self.home is None:
            raise _refuse(412, NO_HOME_TEXT, "home_invalid")
        return self.home

    def sessions(self) -> dict:
        if self.home is None:
            return {"version": 1, "sessions": [], "total": 0, "notes": [HOME_NOTE_TEXT]}
        listing = live_recorder.list_sessions(self.home, owned=self.owned_ids(), now_ns=self.now_ns(), files=self.settings.files)
        return {"version": 1, "sessions": listing, "total": len(listing), "notes": []}

    def session(self, xid: str) -> dict:
        s = live_recorder.session_summary(self._need_home(), xid, owned=self.owned_ids(), now_ns=self.now_ns(), files=self.settings.files)
        return {"version": 1, "session": s, "replay": replay_info(s)}

    def rebuild(self, xid: str) -> dict:
        home = self._need_home()
        xid = live_recorder.check_session_id(xid)
        with self.lock:
            if xid in self.rebuilding:
                raise _refuse(409, REBUILD_BUSY_TEXT, "rebuild_running")
            self.rebuilding.add(xid)
        try:
            owned, now = self.owned_ids(), self.now_ns()
            before = live_recorder.session_summary(home, xid, owned=owned, now_ns=now, files=self.settings.files)
            s = live_recorder.rebuild(home, xid, owned=owned, now_ns=now, files=self.settings.files)
        finally:
            with self.lock:
                self.rebuilding.discard(xid)
        return {"version": 1, "session": s, "replay": replay_info(s), "warnings": [MAYBE_RUNNING_TEXT] if before.get("maybe_running") else []}

    # ---- the end
    def close(self, reason: str = "exit") -> None:
        """Sources first (their last gaps reach the recorder), then the recording, then the ticker. Never raises."""
        try:
            self.hub.close()
        except Exception:                                                  # noqa: BLE001
            pass
        try:
            self.record_stop(reason)
        except Exception:                                                  # noqa: BLE001 - nothing running, or a recorder that cannot say more: the raw record is safe either way
            pass
        ticker, self._ticker = self._ticker, None
        if ticker is not None:
            ticker.stop()


# ---------------------------------------------------------------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/live/status")
def get_status(req: Request) -> Response:
    with _mapped():
        return Response.json(current().status_doc())


@route("POST", r"api/live/reload")
def post_reload(req: Request) -> Response:
    _body(req, set())                                                      # FIRST
    with _mapped():
        svc = current()
        if svc.busy():
            raise _refuse(409, BUSY_RELOAD_TEXT, "busy")
        with _LOCK:
            if _SERVICES.get(svc.key) is svc:
                del _SERVICES[svc.key]
        svc.close("exit")
        return Response.json(current().status_doc())


@route("POST", r"api/live/sources/" + SID + r"/start")
def start_source(req: Request) -> Response:
    _body(req, set())
    with _mapped():
        return Response.json({"version": 1, "source": current().start_source(req.params["sid"])})


@route("POST", r"api/live/sources/" + SID + r"/stop")
def stop_source(req: Request) -> Response:
    _body(req, set())
    with _mapped():
        return Response.json({"version": 1, "source": current().stop_source(req.params["sid"])})


@route("POST", r"api/live/poll")
def post_poll(req: Request) -> Response:
    asks, mx = parse_poll(_body(req))
    with _mapped():
        return Response.json(current().poll_doc(asks, mx))


@route("POST", r"api/live/record/start")
def record_start(req: Request) -> Response:
    body = _body(req, {"label", "sources"})
    ids = body.get("sources")
    if ids is not None and (type(ids) is not list or len(ids) > live.MAX_SOURCES or not all(type(i) is str for i in ids)):
        raise _refuse(400, BAD_SOURCES_TEXT, "bad_sources")
    with _mapped():
        return Response.json({"version": 1, "recording": current().record_start(body.get("label", ""), ids)})


@route("POST", r"api/live/record/stop")
def record_stop(req: Request) -> Response:
    _body(req, set())
    with _mapped():
        summary = current().record_stop("user")
        return Response.json({"version": 1, "session": summary, "replay": replay_info(summary)})


@route("GET", r"api/live/sessions")
def list_sessions(req: Request) -> Response:
    with _mapped():
        return Response.json(current().sessions())


@route("GET", r"api/live/sessions/" + XID)
def get_session(req: Request) -> Response:
    with _mapped():
        return Response.json(current().session(req.params["xid"]))


@route("POST", r"api/live/sessions/" + XID + r"/rebuild")
def rebuild_session(req: Request) -> Response:
    _body(req, set())
    with _mapped():
        return Response.json(current().rebuild(req.params["xid"]))
