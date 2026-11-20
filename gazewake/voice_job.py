"""The job of the optional sound-estimate add-on (Phase 8): finding the one audio file next to a recording, looking at it, starting an analysis only through the gate, running it
on ONE thread, keeping its numbers in memory, and forgetting them. EXPERIMENTAL and OFF unless the owner switches the add-on on (features.enabled("voice")): gazewake/api_voice.py is the
only module that imports this one, so with the switch off nothing here is even loaded. Importing it starts nothing, opens nothing and prints nothing. Standard library only.

WHAT IS READ. Only the files of ONE folder called voice, next to the recording's zip file: locate() lists that folder (and nothing else) and picks the file whose name ends in .wav. A
folder that is a link to a place outside the recording's own folder, a file that is a link to a place outside the voice folder, and a folder or file on a network are not used. The name and
the path of the file stay inside this module and the routes: nothing in an answer holds them.

THE ORDER OF EVERYTHING (the gate, gazewake/voice.py). examine() reads the size, the modification time, at most 40,960 bytes of the file for its fingerprint and the header (no sound).
Jobs.start() is the only way to an analysis and it does, in this order: reserve the one place for a job (BusyError), open the file, work out the fingerprint again ON THE OPENED HANDLE,
look at the real path again, Gate.start() (permit_used, confirmation_withdrawn, file_changed, path_changed), read the header of the opened handle, check the limits (length, rate,
channels, rate times channels) BEFORE any sound is decoded, ask for a fresh engine, and only then start the thread. Every block of sound is read through voice_wav's guard, which calls
voice.require(permit) first and then asks the OPENED handle for its size and modification time (os.fstat): a file that is written to while the job runs (another program overwrites it in
place, which Windows allows) stops the job at the next block with file_changed and nothing is kept, and the fingerprint is worked out once more on the handle before the numbers are
stored. This is BEST EFFORT: a writer that changes neither the size nor the time, or that changes the file between two of those looks, is not noticed; at most one block of the changed
file is decoded then, and its numbers are not kept. The engine is run by voice.run_engine(), which calls require() before the engine's first line. The thread decodes, reports its progress,
keeps the numbers when the result passed voice.validate_result(), and always ends the permit and closes the file.

THE RULES OF THE JOB. One job at a time for the whole program. The one-job check and the publishing of the thread happen under one lock; the file is never touched while a lock is held.
A job that was stopped, or whose confirmation was withdrawn, reports nothing more and keeps nothing: a withdrawn job leaves no trace at all (also one whose confirmation went in the very
moment it was being started: its outcome would say "please confirm" for ever, also after the confirmation was given again). Starting a new analysis of a recording
drops the numbers and the outcome of its earlier one. At most MAX_RESULTS recordings keep numbers (the oldest are dropped first). A failure inside a job is a plain sentence of
gazewake/voice.py (voice.SENTENCES): nothing an engine or the file said is ever repeated, and nothing escapes from the thread.
"""
from __future__ import annotations

import math
import os
import threading
from collections import OrderedDict
from typing import NamedTuple

from . import localpath, voice, voice_engine, voice_wav
from .voice import VoiceError

FOLDER_NAME = "voice"                                       # the folder next to the zip file
WAV_ENDING = ".wav"
MAX_SCAN = 2000                                             # entries of the folder that are looked at; a folder with more is "unreadable"
MAX_RESULTS = 4                                             # recordings that keep their numbers (about 20 MB each at the most)
MAX_OUTCOMES = 256
PREVIEW_MAX = 600                                           # points of a preview of one series
THREAD_NAME = "gazewake-voice-job"
JOIN_S = 10.0                                               # how long close() waits for a job that is stopping

GONE_CODES = ("not_confirmed", "confirmation_withdrawn")        # a job that ended because its confirmation was withdrawn (or never was live) leaves no outcome, as a withdrawn job leaves none

NOWHERE = "?"                                               # the place of a file that is no longer inside the voice folder (it equals no real path)
BUSY_TEXT = "An analysis is already running. Stop it, or wait until it has finished."
FILE_STATES = ("found", "no_file", "several_files", "unreadable")


class BusyError(Exception):
    """Another analysis runs (or is being started): the route answers 409."""


# ---------------------------------------------------------------------------------------------------------------------------------
# finding the file
# ---------------------------------------------------------------------------------------------------------------------------------
class Located(NamedTuple):
    """`state` 'found' (one file: `path` is its path, `folder` the voice folder as it was listed), 'no_file', 'several_files' or 'unreadable' (the folder or the file cannot be used)."""
    state: str
    path: str | None
    folder: str | None


def _inside(child: str, parent: str) -> bool:
    """True when the real path `child` lies below the real path `parent` (letter case ignored, as on Windows)."""
    a, b = os.path.normcase(child), os.path.normcase(parent)
    try:
        return a != b and os.path.commonpath([a, b]) == b
    except ValueError:                                      # another drive
        return False


def locate(zip_folder: str, *, scan=None) -> Located:
    """The file inside <zip_folder>/voice: lists that one folder (up to MAX_SCAN entries) and counts the files whose name ends in .wav, in any letter case. No such folder, or none
    of those: 'no_file'. More than one: 'several_files'. One that is a link to a place outside the folder, a folder that is a link to a place outside `zip_folder`, anything on a network, a
    folder that cannot be read or holds too many entries: 'unreadable'. Reads no file, only the names."""
    folder = os.path.join(zip_folder, FOLDER_NAME)
    try:
        if localpath.is_network_path(folder) or localpath.link_points_to_network(folder):
            return Located("unreadable", None, None)
        if not os.path.isdir(folder):
            return Located("no_file", None, None)
        real_folder = os.path.realpath(folder)
        if not _inside(real_folder, os.path.realpath(zip_folder)):
            return Located("unreadable", None, None)
        found: list[str] = []
        outside = 0
        seen = 0
        with (scan or os.scandir)(folder) as entries:
            for entry in entries:
                seen += 1
                if seen > MAX_SCAN:
                    return Located("unreadable", None, None)
                if not entry.name.lower().endswith(WAV_ENDING):
                    continue
                if localpath.link_points_to_network(entry.path, entry):
                    outside += 1
                elif entry.is_file():
                    if _inside(os.path.realpath(entry.path), real_folder):
                        found.append(entry.path)
                    else:
                        outside += 1
    except OSError:
        return Located("unreadable", None, None)
    if len(found) + outside > 1:
        return Located("several_files", None, None)
    if outside:
        return Located("unreadable", None, None)
    if not found:
        return Located("no_file", None, None)
    return Located("found", found[0], folder)


# ---------------------------------------------------------------------------------------------------------------------------------
# looking at it (a header and a fingerprint; no sound)
# ---------------------------------------------------------------------------------------------------------------------------------
class Problem(NamedTuple):
    """Why a file cannot be analysed: a short `code`, a fixed plain `text` and the `status` a route answers with."""
    code: str
    text: str
    status: int


class Examined(NamedTuple):
    """What examine() found: `info` (voice_wav.WavInfo), `fp` (voice.Fingerprint) and `place` (the real path) for a file that can be analysed, else `problem`."""
    info: object
    fp: object
    place: str | None
    problem: Problem | None


WAV_CODES = {"too_long": "audio_too_long", "rate": "rate_invalid", "channels": "channels_invalid", "empty": "audio_empty", "unreadable": "file_unreadable", "short_read": "file_unreadable"}


def wav_code(code: str) -> str:
    """The code a route shows for a refusal of the reader (the names of voice.SENTENCES where there is one)."""
    return WAV_CODES.get(code, code)


def examine(path: str, *, opener=open) -> Examined:
    """Open `path` for reading, work out its fingerprint and read its header (the sound is not touched), check the limits and close it. Never raises: a file that cannot be used
    comes back as `problem` with a fixed sentence (the sentence of the reader or of gazewake/voice.py, never the words of the system)."""
    info = fp = place = None
    problem = None
    try:
        with opener(path, "rb") as handle:
            fp = voice.fingerprint_of(handle)
            info = voice_wav.read_header(handle)
            voice.check_duration(info.duration_s)
            voice.check_format(info.rate_hz, info.channels)
        place = os.path.realpath(path)
    except VoiceError as e:
        problem = Problem(e.code, str(e), e.status)
    except voice_wav.WavError as e:
        problem = Problem(wav_code(e.code), str(e), e.status)
    except OSError:
        problem = Problem("file_unreadable", voice.SENTENCES["file_unreadable"], voice.STATUS_OF_CODE["file_unreadable"])
    if problem is not None:
        return Examined(None, None, None, problem)
    return Examined(info, fp, place, None)


def facts_of(info, fp) -> dict:
    """What the page may say about the file: numbers and fixed words, no name and no path. `mark` stands for the file as the page saw it (12 characters worked out from its size, its
    time and its content; it is sent back with the confirmation)."""
    return {"seconds": round(info.duration_s, 3), "frames": info.frames, "rate_hz": info.rate_hz, "channels": info.channels, "bits": info.bits, "format": info.sample_format,
            "size_bytes": info.file_size, "notes": list(info.notes), "mark": fp.mark()}


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers that come out
# ---------------------------------------------------------------------------------------------------------------------------------
def _round(x: float, decimals: int) -> float:
    return round(x, decimals) + 0.0


def summarise(validated) -> list[dict]:
    """One entry per series, in the order of voice.TRACKS: its id, label and unit, the number of steps, how many of them have a number, and the smallest, the largest and the mean of
    the numbers (None when there is none), rounded to the places the file of numbers uses."""
    out = []
    for track in voice.TRACKS:
        numbers = [x for x in validated.tracks[track.id] if x is not None]
        out.append({"id": track.id, "label": track.label, "unit": track.unit, "n": validated.n_frames, "n_numbers": len(numbers),
                    "min": _round(min(numbers), track.decimals) if numbers else None, "max": _round(max(numbers), track.decimals) if numbers else None,
                    "mean": _round(math.fsum(numbers) / len(numbers), track.decimals) if numbers else None})
    return out


def preview(validated, points: int = PREVIEW_MAX) -> dict:
    """A small picture of the numbers: at most `points` stretches of whole steps (the step i belongs to stretch i * points // n, so the stretches differ by at most one step), each
    with its start in seconds and, for every series, the mean of the numbers in it (None when it has none), rounded to the places of the file of numbers."""
    n = validated.n_frames
    p = max(1, min(points, n))
    starts = [-(-i * n // p) for i in range(p + 1)]                     # ceil(i * n / p): the first step of stretch i; stretch p starts at n
    out = {"points": p, "t_s": [round(starts[i] * validated.hop_s, 3) for i in range(p)], "series": {}}
    for track in voice.TRACKS:
        values = validated.tracks[track.id]
        column = []
        for i in range(p):
            part = [x for x in values[starts[i]:starts[i + 1]] if x is not None]
            column.append(_round(math.fsum(part) / len(part), track.decimals) if part else None)
        out["series"][track.id] = column
    return out


class Result:
    """The numbers of one finished analysis of one file (`fp`), with the summary worked out once."""

    def __init__(self, fp, validated, engine_name: str):
        self.fp, self.validated, self.engine = fp, validated, engine_name
        self.summary = {"rows": validated.n_frames, "hop_s": validated.hop_s, "duration_s": round(validated.duration_s, 3), "engine": engine_name, "series": summarise(validated)}


class Outcome(NamedTuple):
    """How the last analysis of a recording ended: `state` 'done', 'failed' or 'cancelled', its `code` (a name of voice.SENTENCES; None when done) and the fingerprint `fp` it was for."""
    state: str
    code: str | None
    fp: object


# ---------------------------------------------------------------------------------------------------------------------------------
# one job
# ---------------------------------------------------------------------------------------------------------------------------------
class FileWatch:
    """Looks at the OPENED handle of a job before every block of sound: its size and modification time (os.fstat of the descriptor) must still be those of the fingerprint the job
    started with. `changed` says that they were not, `unreadable` that the handle could not be asked; check() raises VoiceError (file_changed, file_unreadable) either way, which the
    engine's runner turns into the general failure, so the job reads the two flags to name the real reason. Best effort: see the module text."""

    def __init__(self, handle, fp, *, stat=os.fstat):
        self._handle, self._fp, self._stat = handle, fp, stat
        self.changed = False
        self.unreadable = False

    def same(self) -> bool:
        """True when the handle still has the size and the modification time of the fingerprint; False when it has others or cannot be asked (`unreadable` is then set)."""
        info = None
        try:
            info = self._stat(self._handle.fileno())
        except (OSError, ValueError, AttributeError):
            pass
        if info is None:
            self.unreadable = True
            return False
        return info.st_size == self._fp.size and info.st_mtime_ns == self._fp.mtime_ns

    def check(self) -> None:
        if not self.same():
            if self.unreadable:
                raise VoiceError("file_unreadable")
            self.changed = True
            raise VoiceError("file_changed")


class _Watched:
    """What the engine is handed: the reader's audio, with a note of the fact that reading failed or that the file changed (the reason is never shown: the page says only that the file
    could not be read, or that it is not the one that was confirmed)."""

    def __init__(self, audio, watch: FileWatch | None = None):
        self._audio = audio
        self._watch = watch
        self._failed = False
        self.rate_hz, self.channels, self.frames, self.duration_s = audio.rate_hz, audio.channels, audio.frames, audio.duration_s

    @property
    def read_failed(self) -> bool:
        return self._failed or (self._watch is not None and self._watch.unreadable)

    @property
    def changed(self) -> bool:
        return self._watch is not None and self._watch.changed

    def blocks(self, block_frames=None):
        try:
            yield from self._audio.blocks(block_frames)
        except voice_wav.WavError:
            self._failed = True
            raise


def _clean_eta(x):
    if type(x) in (int, float) and math.isfinite(x) and x >= 0:
        return round(float(x), 1)
    return None


class Job:
    """One analysis. Fields are changed by its own thread and read by request threads: `lock` keeps `fraction`, `state` and `code` together."""

    def __init__(self, rid, permit, engine, audio, request, fp, facts, handle):
        self.rid, self.permit, self.engine, self.audio, self.request, self.fp, self.facts, self.handle = rid, permit, engine, audio, request, fp, facts, handle
        self.cancel_event = threading.Event()
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.fraction = 0.0
        self.state = "running"                              # running | done | failed | cancelled
        self.code: str | None = None
        self.withdrawn = False                              # the confirmation was withdrawn: nothing of this job is kept
        self.thread: threading.Thread | None = None

    def on_progress(self, fraction: float) -> None:
        with self.lock:
            if self.state == "running" and not self.cancel_event.is_set() and fraction > self.fraction:
                self.fraction = fraction

    def stopping(self) -> bool:
        return self.state == "running" and self.cancel_event.is_set()

    def progress_doc(self) -> dict:
        """{"version", "state", "fraction" (0 to 1), "eta_s" (seconds left, or None: not yet known, stopping, or over), "stopping", "code", "text"}."""
        with self.lock:
            state, fraction, code, stopping = self.state, self.fraction, self.code, self.stopping()
        eta = _clean_eta(getattr(self.engine, "eta_s", None)) if state == "running" and not stopping else None
        return {"version": 1, "state": state, "fraction": round(fraction, 4), "eta_s": eta, "stopping": stopping, "code": code, "text": voice.SENTENCES[code] if code else None}


class Jobs:
    """The analyses of this run of the program: at most one at a time, and the numbers and outcomes of the finished ones. Thread-safe. `gate` is the voice.Gate; `engine_factory()` makes a
    FRESH engine for every job; `opener(path, "rb")` opens the file (tests give their own); `threaded=False` runs a job inside start() (for tests that must not wait)."""

    def __init__(self, gate, *, engine_factory, opener=open, threaded: bool = True, max_results: int = MAX_RESULTS):
        self.gate, self._factory, self._opener, self._threaded = gate, engine_factory, opener, threaded
        self._max_results = max(1, int(max_results))
        self._lock = threading.Lock()
        self._current: Job | None = None
        self._reserved = False
        self._results: OrderedDict = OrderedDict()
        self._outcomes: OrderedDict = OrderedDict()

    # ---- starting
    def start(self, rid: str, permit, path: str, folder: str) -> Job:
        """Start the analysis of the file at `path` (inside `folder`, the voice folder) with `permit` (from Gate.authorize). Raises BusyError, or a VoiceError of the gate or of the limits
        (the permit is ended and the file closed in every case). The numbers and the outcome of an earlier analysis of `rid` are dropped when the new job is published."""
        with self._lock:
            if self._current is not None or self._reserved:
                raise BusyError()
            self._reserved = True
        handle = None
        published = False
        try:
            handle = self._opener(path, "rb")
            fp_now = voice.fingerprint_of(handle)
            place_now = os.path.realpath(path)
            if not _inside(place_now, os.path.realpath(folder)):
                place_now = NOWHERE                         # outside the voice folder now: the gate answers path_changed
            self.gate.start(permit, fp_now, place_now)
            watch = FileWatch(handle, fp_now)
            audio = voice_wav.open_audio(handle, guard=lambda: (voice.require(permit), watch.check()))       # the header only; before every block: the permit, then the file itself
            voice_engine.check_audio(audio)                 # the limits, BEFORE any sound is decoded: the plain sentence of the limit, not the general one of a stopped engine
            request = voice.make_request(audio.duration_s, voice.DEFAULT_HOP_S)
            engine = self._factory()
            voice.check_engine_shape(engine)
            job = Job(rid, permit, engine, _Watched(audio, watch), request, fp_now, facts_of(audio.info, fp_now), handle)
            with self._lock:
                if self._threaded:
                    thread = threading.Thread(target=self._run, args=(job,), name=THREAD_NAME, daemon=True)
                    thread.start()                          # a thread that cannot start leaves `_reserved` set: the clean-up below frees it
                    job.thread = thread                     # published only after it runs, and under the lock that start() and _finish() share
                self._current, self._reserved, published = job, False, True
                self._results.pop(rid, None)
                self._outcomes.pop(rid, None)
        except voice_wav.WavError as e:
            raise _wav_refusal(e) from None
        except OSError:
            raise VoiceError("file_unreadable") from None
        finally:
            if not published:
                self._abandon(permit, handle)
        if not self._threaded:
            self._run(job)
        return job

    def _abandon(self, permit, handle) -> None:
        try:
            if handle is not None:
                handle.close()
        except Exception:                                   # noqa: BLE001
            pass
        self.gate.end(permit)
        with self._lock:
            self._reserved = False

    # ---- running (the thread)
    def _run(self, job: Job) -> None:
        state, code, validated = "failed", "engine_failed", None
        try:
            try:
                validated = voice.run_engine(job.engine, job.audio, job.request, job.permit, progress=job.on_progress, is_cancelled=job.cancel_event.is_set)
                state, code = "done", None
            except VoiceError as e:
                code = e.code
                state = "cancelled" if code == "cancelled" else "failed"
                if code == "engine_failed":
                    if job.audio.read_failed:
                        code = "file_unreadable"
                    elif job.audio.changed:
                        code = "file_changed"
                    elif not job.permit.live():
                        code = "confirmation_withdrawn"
            except Exception:                               # noqa: BLE001 - nothing escapes from the thread
                state, code = "failed", "engine_failed"
        finally:
            self._finish(job, state, code, validated)

    def _finish(self, job: Job, state: str, code, validated) -> None:
        """Always ends the permit and closes the file, then (under the lock, in one step) clears the place of the job and records its outcome. Never raises. Before the file is closed
        the numbers of a job that finished are checked against the file once more: the fingerprint on the handle must still be the one the job started with (else file_changed, and nothing is kept)."""
        if state == "done":
            try:
                if not job.audio.changed and voice.fingerprint_of(job.handle) != job.fp:
                    state, code, validated = "failed", "file_changed", None
                elif job.audio.changed:
                    state, code, validated = "failed", "file_changed", None
            except Exception:                               # noqa: BLE001 - a handle that cannot be asked now was not the same file all along
                state, code, validated = "failed", "file_unreadable", None
        try:
            job.handle.close()
        except Exception:                                   # noqa: BLE001
            pass
        try:
            self.gate.end(job.permit)
        except Exception:                                   # noqa: BLE001
            pass
        result = None
        try:
            if state == "done" and validated is not None:
                result = Result(job.fp, validated, getattr(job.engine, "name", ""))
        except Exception:                                   # noqa: BLE001
            state, code = "failed", "engine_failed"
        try:
            with self._lock:
                if self._current is job:
                    self._current = None
                if not job.withdrawn:
                    if result is not None:
                        self._results[job.rid] = result
                        self._results.move_to_end(job.rid)
                        while len(self._results) > self._max_results:
                            self._results.popitem(last=False)
                    if code not in GONE_CODES:
                        self._outcomes[job.rid] = Outcome(state, code, job.fp)
                        self._outcomes.move_to_end(job.rid)
                        while len(self._outcomes) > MAX_OUTCOMES:
                            self._outcomes.popitem(last=False)
        finally:
            with job.lock:
                job.state, job.code = state, code
                if state == "done":
                    job.fraction = 1.0
            job.done.set()

    # ---- asking
    def current(self) -> Job | None:
        with self._lock:
            return self._current

    def job_of(self, rid: str) -> Job | None:
        job = self.current()
        return job if job is not None and job.rid == rid else None

    def result_of(self, rid: str, fp) -> Result | None:
        """The numbers of `rid`, only when they are for the file `fp` (a replaced file shows none)."""
        with self._lock:
            result = self._results.get(rid)
        return result if result is not None and result.fp == fp else None

    def outcome_of(self, rid: str, fp=None) -> Outcome | None:
        """How the last analysis of `rid` ended (for the file `fp` when it is given; None otherwise or when it is not known)."""
        with self._lock:
            outcome = self._outcomes.get(rid)
        return outcome if outcome is not None and (fp is None or outcome.fp == fp) else None

    def progress_of(self, rid: str) -> dict | None:
        """The progress document of the running job of `rid`, else of its last outcome, else None."""
        job = self.job_of(rid)
        if job is not None:
            return job.progress_doc()
        outcome = self.outcome_of(rid)
        if outcome is None:
            return None
        return {"version": 1, "state": outcome.state, "fraction": 1.0 if outcome.state == "done" else 0.0, "eta_s": None, "stopping": False, "code": outcome.code,
                "text": voice.SENTENCES[outcome.code] if outcome.code else None}

    # ---- stopping and forgetting
    def cancel(self, rid: str) -> bool:
        """Ask the job of `rid` to stop: True when there is one. The progress of a job that was asked to stop does not move any more."""
        job = self.job_of(rid)
        if job is None:
            return False
        job.cancel_event.set()
        return True

    def withdraw(self, rid: str) -> bool:
        """The confirmation of `rid` is withdrawn: its job (if any) stops and keeps nothing, not even an outcome."""
        with self._lock:
            job = self._current if self._current is not None and self._current.rid == rid else None
            if job is not None:
                job.withdrawn = True
        if job is None:
            return False
        job.cancel_event.set()
        return True

    def forget(self, rid: str) -> None:
        """Drop the numbers and the outcome of `rid` (a running job is not touched: the route refuses first)."""
        with self._lock:
            self._results.pop(rid, None)
            self._outcomes.pop(rid, None)

    def forget_all(self) -> None:
        with self._lock:
            self._results.clear()
            self._outcomes.clear()

    def join(self, timeout: float | None = None) -> bool:
        """Wait until the running job (if any) has finished: True when none runs. For tests and for close(); a request never calls it."""
        job = self.current()
        if job is None:
            return True
        return job.done.wait(timeout)

    def close(self) -> None:
        """The end of the program or of a test: stop the job, wait a little for its thread, drop everything."""
        job = self.current()
        if job is not None:
            job.withdrawn = True
            job.cancel_event.set()
            job.done.wait(JOIN_S)
            thread = job.thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(JOIN_S)
        self.forget_all()


def _wav_refusal(e: voice_wav.WavError) -> VoiceError:
    """The VoiceError a route shows for a refusal of the reader at the start of a job: the codes that have a sentence in gazewake/voice.py use it; every other one is `file_invalid`
    (the file is not a kind of file GazeWake knows)."""
    code = wav_code(e.code)
    return VoiceError(code if code in voice.SENTENCES else "file_invalid")
