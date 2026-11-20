"""Voice add-on, the pure core (Phase 8, planned release 0.12.0). OPTIONAL and OFF unless the owner switches it on (features.enabled("voice")). EXPERIMENTAL: built and
tested on made-up sound only (tones, buzz, noise); nothing here says that it works on a real recording.

What the add-on does: it analyses ONE audio file that the owner put in a folder called voice next to a recording's zip file and returns NUMBERS only: an estimate of the
sound level, an estimate of how far the sound is above the background, and an estimate of the pitch, one value for every 0.2 s step. It returns no text, no words, no
names and no judgement about a person. It never reads the sound track of the scene video (that is a different, built-in feature).

This file holds no file access of its own, no thread, no clock and no network: everything takes its input as an argument. The one thing it may touch is a file handle that the
caller gives it (the fingerprint). Standard library only. Importing it makes nothing and prints nothing. The reader of the audio format, the baseline engine, the routes and the
page are other files; they build on the names below, so the names, the shapes and the codes are the contract.

PUBLIC NAMES (all in __all__; the shapes are in each docstring)
  errors       VoiceError(code) a ValueError with a fixed plain sentence and a status (CODES, SENTENCES, STATUS_OF_CODE): the only exception that leaves this module
  limits       MAX_AUDIO_S, MAX_FRAMES, MIN_HOP_S / MAX_HOP_S / DEFAULT_HOP_S, MIN_RATE_HZ, MAX_RATE_HZ, MAX_CHANNELS, MAX_RATE_CHANNELS, MAX_OFFSET_S, limits(),
               check_duration(seconds), check_format(rate_hz, channels), hop_to_ms(hop_s), frame_count(duration_s, hop_s)
  tracks       TRACKS, TRACK_IDS, TRACK_BY_ID, Track(id, label, unit, lo, hi, decimals, header, description), TIME_HEADER, CSV_HEADER
  engine       Engine (the protocol), EngineRequest, EngineResult, ValidatedResult, Cancelled, Progress, make_request(), validate_result(), run_engine(),
               check_engine_shape(), ENGINE_NAME_RE
  gate         CONFIRMATION_VERSION, CONFIRMATION_TEXT, confirmation_info(), Fingerprint, block_plan(), fingerprint(), fingerprint_of(), read_block(), Gate, Permit,
               require(permit), same_place(), recordings_share_folder()
  csv          to_signals_csv(result, start_ns=, offset_s=) -> SignalsCsv, CSV_STEM, CSV_STEM_UNALIGNED
  words        STATES, STATE_TEXT, EXPERIMENTAL_TEXT, ALIGNMENT_HINT

THE ENGINE INTERFACE (closed and numeric). An engine is an object with `name` (ENGINE_NAME_RE), `label` (text) and `analyse(audio, request, progress) -> EngineResult`.
`audio` is whatever the reader hands over (this file never looks into it). `request` is an EngineRequest(duration_s, hop_s, n_frames, ids). `progress(fraction) -> bool` takes a
number from 0 to 1 and answers False when the job was stopped: the engine must then stop and may raise Cancelled. The engine returns
EngineResult(hop_s, tracks) with tracks = {id: values}: ids from TRACK_IDS only (all three), values a list, a tuple or an array of 'd' or 'f' with EXACTLY request.n_frames
numbers (a frame is the step that starts at i * hop_s of the audio; the last one may be partial), None for "no value" (a list or tuple only; an array cannot hold it), never a
text, a bool, NaN or infinity, and inside the range of its track (TRACKS: lo and hi, both ends allowed; the engine clamps, GazeWake does not). validate_result() judges all of it
in a FIXED ORDER, so that a given fault always gets the same code: (1) the result is an EngineResult, (2) the step length: a number (hop_invalid), at least 0.1 s (hop_too_small), at
most 1 s (hop_too_large), a whole number of milliseconds (hop_invalid), the one that was asked for (hop_mismatch); (3) the ids: a series that is not on the list or a key that is not
a text (ids_unknown), then a series that is missing (ids_missing); (4) the container of every series (text or bytes: text_rejected; anything but a list, a tuple or an array of 'd'
or 'f': values_not_numbers); (5) the number of values of every series against MAX_FRAMES (too_many_frames) and then against request.n_frames (length_mismatch); (6) the cells of
all series: a text or bytes cell anywhere (text_rejected), else any other cell that is not a number or None (values_not_numbers); (7) every number finite (not_finite); (8) every number
inside its range (out_of_range). A fault comes back as a VoiceError with a FIXED sentence: nothing of what the engine said (a text, an exception, a path) is ever repeated.
An exception inside an engine is caught and becomes engine_failed (no name of the exception, no traceback, and no `__cause__` or `__context__` that holds it).

THE GATE (the operator confirmation). GazeWake cannot check that anybody agreed to anything: the operator says so, GazeWake keeps the statement, in memory, for this run of the
program only (nothing is written, the program is restarted: the operator confirms again). CONFIRMATION_TEXT is the server's text; it has a version, and a test pins the text to
that version, so a change of the words needs a new version. A confirmation belongs to ONE recording (the key the caller uses) and to ONE file fingerprint (size, modification time
in nanoseconds and the bytes of ten blocks spread over the file); a second confirmation for the same recording replaces the first. The steps, each of which refuses with its own
code before any sound is read:
  confirm(key, fingerprint, statement_version, seen_mark=None)       the text version must be the current one (confirmation_version); seen_mark, when given, must be the mark of the fingerprint
                                                                      (file_changed: the file is not the one that the page showed)
  authorize(key, fingerprint, place) -> Permit                       at the request: not_confirmed when there is no confirmation of this recording; file_changed when the fingerprint differs from the
                                                                      confirmed one (a replaced file)
  start(permit, fingerprint_now, place_now)                          at the START OF THE JOB, with the fingerprint worked out again ON THE OPENED HANDLE and the real path looked at again: permit_used
                                                                      when the permit was started before; confirmation_withdrawn when the confirmation was revoked or replaced in between;
                                                                      file_changed when the file differs (a swap after the request); path_changed when the real path differs
  require(permit)                                                    the ONE check that every place that decodes sound or runs an engine calls first: not_confirmed unless the permit is live
  end(permit) / revoke(key)                                          the job is over / the operator withdraws: the permit is dead at once, also for a job that runs
An engine is never called, and a sample never decoded, without a live permit: run_engine() calls require() before it does anything, and a reader that follows the protocol calls
require() before each block (tests count the calls of both). Gate(hook=) takes a function that is called with the name of each step ("confirm", "authorize", "start", "end",
"revoke", "refused"), outside the lock, for counting in tests; Gate.counts() gives the totals. The fingerprint reads at most MAX_FINGERPRINT_BYTES of raw bytes before the confirmation
and decodes nothing.

THE FILE OF NUMBERS. to_signals_csv() writes the signals file that signals.parse_signals reads: the time column timestamp_ns and three columns with the hedge in the name
(sound_level_est [dBFS], sound_above_background_est [0-1], pitch_est [Hz]). Step 0.2 s is far below the 5 s of a regular step, so the importer makes three 'line' tracks. A frame's time is the
START of its step: recording start + offset + i * hop, in integer nanoseconds. The offset is the explicit audio-to-video offset in seconds (the time of the recording at which the
audio file starts); without one the times are the audio's own and the file is marked 'unaligned' in its name, which is what the Alignment entry shows. A column with no number at
all (no clear pitch anywhere) is dropped by the importer with a note; the file stays valid. The largest legal file (MAX_AUDIO_S at the shortest step) has at most MAX_FRAMES rows of three
numbers: far below the importer's limits, so it is never cut into parts.
"""
from __future__ import annotations

import array
import hashlib
import math
import os
import re
import struct
import threading
import types
from dataclasses import dataclass
from typing import Callable, Mapping, NamedTuple, Protocol

__all__ = [
    "VoiceError", "CODES", "SENTENCES", "STATUS_OF_CODE", "NS", "FEATURE", "MAX_AUDIO_S", "MAX_FRAMES", "MIN_HOP_MS", "MAX_HOP_MS", "DEFAULT_HOP_MS", "MIN_HOP_S", "MAX_HOP_S",
    "DEFAULT_HOP_S", "MIN_RATE_HZ", "MAX_RATE_HZ", "MAX_CHANNELS", "MAX_RATE_CHANNELS", "MAX_OFFSET_S", "TIME_LIMIT_NS", "limits", "check_duration", "check_format", "hop_to_ms",
    "frame_count", "Track", "TRACKS", "TRACK_IDS", "TRACK_BY_ID", "TIME_HEADER", "CSV_HEADER", "Engine", "EngineRequest", "EngineResult", "ValidatedResult", "Cancelled",
    "Progress", "make_request", "validate_result", "run_engine", "check_engine_shape", "ENGINE_NAME_RE", "CONFIRMATION_VERSION", "CONFIRMATION_TEXT", "confirmation_info",
    "BLOCK_BYTES", "INTERIOR_BLOCKS", "MAX_FINGERPRINT_BYTES", "MAX_RECORDS", "MAX_KEY_LENGTH", "Fingerprint", "block_plan", "fingerprint", "fingerprint_of", "read_block", "Gate", "Permit",
    "require", "same_place", "recordings_share_folder", "SignalsCsv", "to_signals_csv", "CSV_STEM", "CSV_STEM_UNALIGNED", "STATES", "STATE_TEXT", "EXPERIMENTAL_TEXT", "ALIGNMENT_HINT",
]

FEATURE = "voice"                                           # the name that features.enabled() and routes.feature() use
NS = 1_000_000_000

# ---------------------------------------------------------------------------------------------------------------------------------
# limits
# ---------------------------------------------------------------------------------------------------------------------------------
MAX_AUDIO_S = 5.5 * 3600                                   # 19,800 s: the longest file that is analysed, refused BEFORE any sound is decoded
MIN_HOP_MS, MAX_HOP_MS, DEFAULT_HOP_MS = 100, 1000, 200   # the step of the numbers, in whole milliseconds
MIN_HOP_S, MAX_HOP_S, DEFAULT_HOP_S = MIN_HOP_MS / 1000, MAX_HOP_MS / 1000, DEFAULT_HOP_MS / 1000
MAX_FRAMES = 200_000                                       # per series; MAX_AUDIO_S at the shortest step is 198,000 frames
MIN_RATE_HZ, MAX_RATE_HZ, MAX_CHANNELS = 8000, 192_000, 8   # what the reader accepts of the audio file
MAX_RATE_CHANNELS = 192_000                                # rate times channels: the cost of the pure-Python analysis grows with it (96 kHz stereo, 48 kHz with four channels)
MAX_OFFSET_S = 86_400.0                                    # the explicit audio-to-video offset: at most a day either way
TIME_LIMIT_NS = 9_000_000_000_000_000_000                  # the importer reads times below this (signals.INT64_LIMIT)
_EPS = 1e-6                                                # tolerance of whole-millisecond tests
_FRAME_EPS = 1e-9                                          # a duration that is a whole number of steps plus this much does not get one more frame
assert math.ceil(MAX_AUDIO_S * 1000 / MIN_HOP_MS) <= MAX_FRAMES

# ---------------------------------------------------------------------------------------------------------------------------------
# errors: fixed sentences, never an engine's words, a file name, a path or a key
# ---------------------------------------------------------------------------------------------------------------------------------
_HOURS = f"{MAX_AUDIO_S / 3600:g}"
SENTENCES: dict[str, str] = {
    # the gate (refusals of a request)
    "not_confirmed": "Please confirm first that the person in the recording has agreed. Until you do, GazeWake analyses none of the sound.",
    "file_changed": "The file is not the one that was confirmed (it was replaced or changed). Please look at the file again and confirm again.",
    "confirmation_withdrawn": "The confirmation was withdrawn before the analysis started. Nothing was analysed. Please confirm again.",
    "confirmation_version": "The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again.",
    "path_changed": "The place of the file changed before the analysis started. Nothing was analysed. Please confirm again.",
    "permit_used": "This analysis was started before. Please ask for a new one.",
    "request_invalid": "That request is not valid.",
    "several_recordings": "Several recordings are stored in the same folder, so GazeWake cannot tell which one the audio file belongs to. Nothing was read. "
                          "Put each recording in a folder of its own.",
    # the file and its limits (all before any sound is decoded)
    "audio_too_long": f"The audio file is longer than {_HOURS} hours, which is more than GazeWake analyses. Nothing was read.",
    "audio_empty": "The audio file holds no sound to analyse.",
    "rate_invalid": f"The sample rate of the audio file is outside what GazeWake reads ({MIN_RATE_HZ:,} to {MAX_RATE_HZ:,} per second).",
    "channels_invalid": f"The audio file has a number of channels that GazeWake does not read (1 to {MAX_CHANNELS}).",
    "work_too_big": "The audio file is too heavy to analyse on this PC (too many values per second). Save it again with a lower sample rate or with fewer channels.",
    "file_invalid": "The audio file is empty or is not a kind of file that GazeWake knows.",
    "file_unreadable": "The audio file could not be read. It may be open in another program, or it changed while it was read.",
    # the engine and its result (job outcomes: shown in the status, nothing is kept)
    "engine_invalid": "The analysis engine is not usable.",
    "engine_failed": "The analysis stopped before it was finished. Nothing was kept.",
    "cancelled": "The analysis was stopped. Nothing was kept.",
    "result_type": "The analysis returned something that GazeWake does not accept. Nothing was kept.",
    "text_rejected": "The analysis returned text. GazeWake accepts numbers only, so nothing was kept.",
    "values_not_numbers": "The analysis returned values that are not numbers. Nothing was kept.",
    "ids_unknown": "The analysis returned a series that GazeWake does not know. Nothing was kept.",
    "ids_missing": "The analysis did not return all three series. Nothing was kept.",
    "hop_invalid": "The analysis gave a step length that is not a whole number of milliseconds. Nothing was kept.",
    "hop_too_small": f"The analysis used steps shorter than {MIN_HOP_S:g} seconds, which GazeWake does not accept. Nothing was kept.",
    "hop_too_large": f"The analysis used steps longer than {MAX_HOP_S:g} second, which GazeWake does not accept. Nothing was kept.",
    "hop_mismatch": "The analysis used another step length than the one it was asked for. Nothing was kept.",
    "too_many_frames": "The analysis returned more values than GazeWake accepts. Nothing was kept.",
    "length_mismatch": "The analysis returned a different number of values than it was asked for. Nothing was kept.",
    "not_finite": "The analysis returned a value that is not a finite number. Nothing was kept.",
    "out_of_range": "The analysis returned a value outside the possible range. Nothing was kept.",
    # the file of numbers
    "offset_invalid": "The offset must be a number of seconds, at most 24 hours before or after the start of the recording.",
    "time_invalid": "The times of the numbers would fall outside the years that GazeWake can handle.",
}
CODES: tuple[str, ...] = tuple(SENTENCES)
# docs/INTERFACES.md section 9: 400 wrong as it stands, 409 a clash with the state, 412 a missing precondition, 413 too big; never 403 or 404. The job outcomes (engine_*, result codes,
# cancelled) are shown in the status of the job; a route that has to answer with one answers 409.
STATUS_OF_CODE: dict[str, int] = {
    "not_confirmed": 412, "file_changed": 409, "confirmation_withdrawn": 409, "confirmation_version": 409, "path_changed": 409, "permit_used": 409, "request_invalid": 400,
    "several_recordings": 409, "audio_too_long": 413, "audio_empty": 400, "rate_invalid": 400, "channels_invalid": 400, "work_too_big": 413, "file_invalid": 400,
    "file_unreadable": 400, "engine_invalid": 409, "engine_failed": 409, "cancelled": 409, "result_type": 409, "text_rejected": 409, "values_not_numbers": 409, "ids_unknown": 409,
    "ids_missing": 409, "hop_invalid": 409, "hop_too_small": 409, "hop_too_large": 409, "hop_mismatch": 409, "too_many_frames": 409, "length_mismatch": 409, "not_finite": 409,
    "out_of_range": 409, "offset_invalid": 400, "time_invalid": 400,
}


class VoiceError(ValueError):
    """A refusal with a fixed plain sentence (`str(e)`), a short code (`e.code`, one of CODES) and the status a route answers it with (`e.status`: 400, 409, 412 or 413). The sentence
    never repeats what the caller, the file or an engine said."""

    def __init__(self, code: str):
        super().__init__(SENTENCES[code])
        self.code = code
        self.status = STATUS_OF_CODE[code]


def _is_number(x) -> bool:
    """A real number as the validator reads it: exactly an int or a float (a bool, a text, a Decimal, a numpy value is not one)."""
    t = type(x)
    return t is int or t is float


# ---------------------------------------------------------------------------------------------------------------------------------
# what the limits mean for one file
# ---------------------------------------------------------------------------------------------------------------------------------
def limits() -> dict:
    """The limits as the status of the add-on shows them (numbers only)."""
    return {"max_audio_s": MAX_AUDIO_S, "max_frames": MAX_FRAMES, "hop_ms": {"min": MIN_HOP_MS, "max": MAX_HOP_MS, "default": DEFAULT_HOP_MS},
            "rate_hz": {"min": MIN_RATE_HZ, "max": MAX_RATE_HZ}, "max_channels": MAX_CHANNELS, "max_rate_times_channels": MAX_RATE_CHANNELS, "max_offset_s": MAX_OFFSET_S}


def check_duration(seconds) -> float:
    """`seconds` (what the header of an audio file claims) as a float: at most MAX_AUDIO_S (exactly MAX_AUDIO_S is fine). Raises VoiceError audio_empty (zero or less), audio_too_long
    (more than MAX_AUDIO_S, also infinity and absurd claims) or request_invalid (not a number, NaN). Called BEFORE any sound is decoded."""
    if not _is_number(seconds) or seconds != seconds:
        raise VoiceError("request_invalid")
    if seconds <= 0:
        raise VoiceError("audio_empty")
    if seconds > MAX_AUDIO_S:
        raise VoiceError("audio_too_long")
    return float(seconds)


def check_format(rate_hz, channels) -> None:
    """The sample rate (MIN_RATE_HZ to MAX_RATE_HZ, both allowed: rate_invalid), the number of channels (1 to MAX_CHANNELS: channels_invalid) and their product (at most
    MAX_RATE_CHANNELS: work_too_big). Whole numbers only (request_invalid). Called before any sound is decoded."""
    if type(rate_hz) is not int or type(channels) is not int:
        raise VoiceError("request_invalid")
    if rate_hz < MIN_RATE_HZ or rate_hz > MAX_RATE_HZ:
        raise VoiceError("rate_invalid")
    if channels < 1 or channels > MAX_CHANNELS:
        raise VoiceError("channels_invalid")
    if rate_hz * channels > MAX_RATE_CHANNELS:
        raise VoiceError("work_too_big")


def hop_to_ms(hop_s) -> int:
    """The step length `hop_s` (seconds) as whole milliseconds: MIN_HOP_S to MAX_HOP_S, both allowed. Raises VoiceError hop_too_small, hop_too_large or hop_invalid (not a number, NaN,
    or not a whole number of milliseconds)."""
    if not _is_number(hop_s) or hop_s != hop_s:
        raise VoiceError("hop_invalid")
    ms = hop_s * 1000
    if ms < MIN_HOP_MS - _EPS:
        raise VoiceError("hop_too_small")
    if ms > MAX_HOP_MS + _EPS:
        raise VoiceError("hop_too_large")
    whole = round(ms)
    if abs(ms - whole) > _EPS:
        raise VoiceError("hop_invalid")
    return whole


def frame_count(duration_s, hop_s) -> int:
    """How many frames of `hop_s` cover `duration_s`: the last one may be partial, at least 1. A duration that is a whole number of steps (give or take 1e-9 of a step) gets no extra
    frame. Raises what check_duration and hop_to_ms raise, and too_many_frames above MAX_FRAMES (cannot happen within the limits)."""
    seconds, ms = check_duration(duration_s), hop_to_ms(hop_s)
    n = max(1, math.ceil(seconds * 1000 / ms - _FRAME_EPS))
    if n > MAX_FRAMES:
        raise VoiceError("too_many_frames")
    return n


# ---------------------------------------------------------------------------------------------------------------------------------
# the three tracks
# ---------------------------------------------------------------------------------------------------------------------------------
class Track(NamedTuple):
    """One of the three series: `id` is also the label of the column in the file; `header` is the whole cell of the header row; [lo, hi] is the range an engine must stay in (both
    ends allowed); `decimals` the places written to the file; `description` the server's hedged sentence."""
    id: str
    label: str
    unit: str
    lo: float
    hi: float
    decimals: int
    header: str
    description: str


def _track(id_: str, label: str, unit: str, lo: float, hi: float, decimals: int, description: str) -> Track:
    return Track(id_, label, unit, lo, hi, decimals, f"{id_} [{unit}]", description)


TRACKS: tuple[Track, ...] = (
    _track("sound_level_est", "Sound level (estimate)", "dBFS", -120.0, 0.0, 2,
           "An estimate of the sound level in decibels below full scale: 0 is the loudest the file can hold, quieter sound is more negative. It counts every sound the microphone "
           "picked up, such as wind, traffic and other people."),
    _track("sound_above_background_est", "Sound above the background (estimate)", "0-1", 0.0, 1.0, 3,
           "An estimate, from 0 to 1, of how far the sound rises above the background. It may come from the participant, but also from breathing, wind, traffic or other people."),
    _track("pitch_est", "Pitch (estimate)", "Hz", 50.0, 1000.0, 1,
           "An estimate of the pitch in hertz, only where a clear pitch was found. Jumps by an octave are common, so it may be wrong."),
)
TRACK_IDS: tuple[str, ...] = tuple(t.id for t in TRACKS)
TRACK_BY_ID: Mapping[str, Track] = types.MappingProxyType({t.id: t for t in TRACKS})
TIME_HEADER = "timestamp_ns"
CSV_HEADER = ",".join((TIME_HEADER, *(t.header for t in TRACKS)))
CSV_STEM = "sound_estimates"                                # the file name without its ending: the importer shows it in the group name ("Imported: sound_estimates")
CSV_STEM_UNALIGNED = "sound_estimates_unaligned"            # the same when no offset was given: the Alignment entry then says so

# ---------------------------------------------------------------------------------------------------------------------------------
# the engine interface
# ---------------------------------------------------------------------------------------------------------------------------------
ENGINE_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")


class Cancelled(Exception):
    """An engine raises this (or simply returns) after progress() answered False."""


class EngineRequest(NamedTuple):
    """What an engine is asked for: `n_frames` frames of `hop_s` seconds over `duration_s` seconds of audio, for the series `ids` (always TRACK_IDS)."""
    duration_s: float
    hop_s: float
    n_frames: int
    ids: tuple


class EngineResult(NamedTuple):
    """What an engine returns: the step `hop_s` it used (the one in the request) and {track id: values} (see the module text for what `values` may be)."""
    hop_s: float
    tracks: dict



class ValidatedResult(NamedTuple):
    """A result that passed validate_result(): `tracks` maps every id of TRACK_IDS to a TUPLE of `n_frames` floats (None where there is no value), read-only; -0.0 is 0.0."""
    hop_s: float
    n_frames: int
    duration_s: float
    tracks: Mapping[str, tuple]


class Engine(Protocol):
    """The protocol (nothing inherits from it): `name`, `label` and analyse(audio, request, progress) -> EngineResult."""
    name: str
    label: str

    def analyse(self, audio, request: EngineRequest, progress: Callable[[float], bool]) -> EngineResult:
        ...


def make_request(duration_s, hop_s=DEFAULT_HOP_S) -> EngineRequest:
    """The request for `duration_s` seconds of audio at step `hop_s` (default 0.2 s). Raises what frame_count raises. Call it BEFORE decoding: it is where a file that is too long is refused."""
    n = frame_count(duration_s, hop_s)
    return EngineRequest(float(duration_s), float(hop_s), n, TRACK_IDS)


def check_engine_shape(engine) -> None:
    """engine_invalid unless `engine` has a name that matches ENGINE_NAME_RE and a callable analyse. Nothing of the engine is called."""
    name = getattr(engine, "name", None)
    if type(name) is not str or ENGINE_NAME_RE.fullmatch(name) is None or not callable(getattr(engine, "analyse", None)):
        raise VoiceError("engine_invalid")


_TEXT_TYPES = (str, bytes, bytearray)


def validate_result(request: EngineRequest, result) -> ValidatedResult:
    """The result of an engine, judged in the order of the module text. Returns a ValidatedResult (a clean copy) or raises VoiceError. Nothing of the result is repeated in the error."""
    if not isinstance(result, EngineResult) or type(result.tracks) is not dict:
        raise VoiceError("result_type")
    if hop_to_ms(result.hop_s) != hop_to_ms(request.hop_s):
        raise VoiceError("hop_mismatch")
    keys = list(result.tracks)
    if any(type(k) is not str or k not in TRACK_BY_ID for k in keys):
        raise VoiceError("ids_unknown")
    if len(keys) != len(TRACK_IDS):
        raise VoiceError("ids_missing")
    series = [result.tracks[i] for i in TRACK_IDS]
    if any(isinstance(values, _TEXT_TYPES) for values in series):
        raise VoiceError("text_rejected")
    if any(type(values) not in (list, tuple) and not (type(values) is array.array and values.typecode in ("d", "f")) for values in series):
        raise VoiceError("values_not_numbers")
    if any(len(values) > MAX_FRAMES for values in series):
        raise VoiceError("too_many_frames")
    if any(len(values) != request.n_frames for values in series):
        raise VoiceError("length_mismatch")
    text = other = False
    for values in series:
        for x in values:
            t = type(x)
            if t is float or t is int or x is None:
                continue
            if t in _TEXT_TYPES:
                text = True
            else:
                other = True
    if text:
        raise VoiceError("text_rejected")
    if other:
        raise VoiceError("values_not_numbers")
    for values in series:
        if any(type(x) is float and not math.isfinite(x) for x in values):
            raise VoiceError("not_finite")
    clean: dict[str, tuple] = {}
    for track, values in zip(TRACKS, series):
        if any(x is not None and (x < track.lo or x > track.hi) for x in values):
            raise VoiceError("out_of_range")
        clean[track.id] = tuple(None if x is None else float(x) + 0.0 for x in values)
    return ValidatedResult(float(request.hop_s), request.n_frames, request.duration_s, types.MappingProxyType(clean))


class Progress:
    """The `progress(fraction) -> bool` that an engine gets. `fraction` is a number from 0 to 1 (anything else is ignored; the value never goes back). It answers False, and stays
    False, once the job was stopped (is_cancelled() true): after that it counts nothing and reports nothing. `on_progress(fraction)` is called with each new highest value."""

    def __init__(self, on_progress: Callable[[float], None] | None = None, is_cancelled: Callable[[], bool] | None = None):
        self._on, self._cancelled = on_progress, is_cancelled
        self.fraction = 0.0
        self.calls = 0
        self.stopped = False

    def __call__(self, fraction) -> bool:
        if self.stopped:
            return False
        if self._cancelled is not None and self._cancelled():
            self.stopped = True
            return False
        self.calls += 1
        if _is_number(fraction) and fraction == fraction:
            value = min(max(fraction, 0.0), 1.0)
            if value > self.fraction:
                self.fraction = float(value)
                if self._on is not None:
                    self._on(self.fraction)
        return True


def run_engine(engine, audio, request: EngineRequest, permit: "Permit", *, progress: Callable[[float], None] | None = None,
               is_cancelled: Callable[[], bool] | None = None, hook: Callable[[str], None] | None = None) -> ValidatedResult:
    """Run `engine` on `audio` and return the validated result. The order is fixed: require(permit) (engine never called without a live permit: not_confirmed), check_engine_shape,
    a job that was stopped already (cancelled), hook("engine"), the call. After the call: a stop (cancelled), an exception (engine_failed), a permit that is no longer live
    (confirmation_withdrawn: a late result of a withdrawn or ended job is thrown away), then validate_result. No exception of the engine is kept: the error is raised outside the handler."""
    require(permit)
    check_engine_shape(engine)
    if is_cancelled is not None and is_cancelled():
        raise VoiceError("cancelled")
    tracker = Progress(progress, is_cancelled)
    if hook is not None:
        hook("engine")
    outcome, cancelled_by_engine, failed = None, False, False
    try:
        outcome = engine.analyse(audio, request, tracker)
    except Cancelled:
        cancelled_by_engine = True
    except Exception:                                       # noqa: BLE001 - whatever an engine does must not stop the viewer, and its words are never repeated
        failed = True
    stopped = tracker.stopped or (is_cancelled is not None and is_cancelled())
    if stopped:
        tracker.stopped = True                              # a job that was stopped counts nothing from now on
        raise VoiceError("cancelled")
    if failed or cancelled_by_engine:
        raise VoiceError("engine_failed")
    if not permit.live():
        raise VoiceError("confirmation_withdrawn")
    return validate_result(request, outcome)


# ---------------------------------------------------------------------------------------------------------------------------------
# the operator confirmation
# ---------------------------------------------------------------------------------------------------------------------------------
CONFIRMATION_VERSION = 1
CONFIRMATION_TEXT = (
    "I confirm that the person who made this recording has agreed that GazeWake may analyse it on this PC, and that this agreement is written down somewhere (for example a form or "
    "a file number, never a name). GazeWake cannot check this; it only keeps my confirmation until I close the program. The analysis gives estimates of the sound level, of how "
    "far the sound is above the background, and of pitch, one number for every 0.2 seconds. It does not write down what is said and it does not tell people apart. The recording "
    "may also contain other people's voices. The results are estimates, not feelings.")
EXPERIMENTAL_TEXT = "Experimental: not validated on real recordings."
ALIGNMENT_HINT = ("The audio file has its own clock. Enter how many seconds after the start of the video the audio file starts. Without an offset the numbers are marked "
                  "unaligned and are placed at the start of the recording.")
STATES: tuple[str, ...] = ("no_file", "several_files", "several_recordings", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled")
STATE_TEXT: dict[str, str] = {
    "no_file": "No audio file was found. Put the participant's WAV file in a folder called voice, next to the recording's zip file.",
    "several_files": "More than one audio file was found in the folder called voice. Keep only one.",
    "several_recordings": SENTENCES["several_recordings"],
    "unreadable": "The audio file could not be read.",
    "needs_confirmation": "Please read the confirmation and confirm before anything is analysed.",
    "ready": "The file is confirmed. You can start the analysis.",
    "running": "The analysis is running.",
    "done": "The analysis is finished. The numbers are estimates.",
    "failed": SENTENCES["engine_failed"],
    "cancelled": SENTENCES["cancelled"],
}


def confirmation_info() -> dict:
    """What the page shows of the confirmation: {"version": CONFIRMATION_VERSION, "text": CONFIRMATION_TEXT}."""
    return {"version": CONFIRMATION_VERSION, "text": CONFIRMATION_TEXT}


BLOCK_BYTES = 4096
INTERIOR_BLOCKS = 8
MAX_FINGERPRINT_BYTES = (INTERIOR_BLOCKS + 2) * BLOCK_BYTES        # all that is read of the file before a confirmation (raw bytes for the fingerprint; nothing is decoded)
MAX_RECORDS = 256                                                  # confirmations kept at once (the oldest is dropped: that recording must be confirmed again)
MAX_KEY_LENGTH = 100


@dataclass(frozen=True)
class Fingerprint:
    """Stands for a file without its name: its size, its modification time (nanoseconds) and a SHA-256 of ten blocks of its bytes (the first, the last and eight spread over the
    inside; the whole file when it is small). Two files that differ outside those blocks and have the same size and time cannot be told apart: that is the limit."""
    size: int
    mtime_ns: int
    digest: str

    def mark(self) -> str:
        """Twelve hex characters worked out from the three fields: what a page may hold to say 'the file I showed' (no name, no path)."""
        return hashlib.sha256(f"{self.size}:{self.mtime_ns}:{self.digest}".encode("ascii")).hexdigest()[:12]


def block_plan(size) -> tuple[tuple[int, int], ...]:
    """The (offset, length) blocks that the fingerprint of a file of `size` bytes reads, in file order, never overlapping. A file of at most MAX_FINGERPRINT_BYTES is read whole (in
    blocks of BLOCK_BYTES); a bigger one gets the first block, INTERIOR_BLOCKS at offsets (size - BLOCK_BYTES) * i // (INTERIOR_BLOCKS + 1) for i = 1 to INTERIOR_BLOCKS, and the last block.
    Raises file_invalid for a size that is not a whole number above zero."""
    if type(size) is not int or size <= 0:
        raise VoiceError("file_invalid")
    if size <= MAX_FINGERPRINT_BYTES:
        return tuple((offset, min(BLOCK_BYTES, size - offset)) for offset in range(0, size, BLOCK_BYTES))
    spread = [(size - BLOCK_BYTES) * i // (INTERIOR_BLOCKS + 1) for i in range(1, INTERIOR_BLOCKS + 1)]
    return tuple((offset, BLOCK_BYTES) for offset in [0, *spread, size - BLOCK_BYTES])


def read_block(handle, offset: int, length: int) -> bytes:
    """The default block reader: seek and read on the caller's handle. A test gives fingerprint() its own reader with the same shape to count or to fail."""
    handle.seek(offset)
    return handle.read(length)


def fingerprint(handle, size, mtime_ns, *, block_reader: Callable = None) -> Fingerprint:
    """The fingerprint of the file behind `handle` (a binary file object or anything that `block_reader(handle, offset, length) -> bytes` can read), for the given size and
    modification time. Reads exactly the blocks of block_plan(size): at most MAX_FINGERPRINT_BYTES, decodes nothing. Raises file_invalid (size) or file_unreadable (a read failed or
    came back short: the file is gone, locked or was cut)."""
    plan = block_plan(size)
    if type(mtime_ns) is not int:
        raise VoiceError("request_invalid")
    reader = read_block if block_reader is None else block_reader
    digest = hashlib.sha256(b"gazewake-sound-fingerprint-1")
    unreadable = False
    for offset, length in plan:
        try:
            data = reader(handle, offset, length)
        except (OSError, ValueError, AttributeError, TypeError):
            unreadable = True
            break
        if not isinstance(data, (bytes, bytearray)) or len(data) != length:
            unreadable = True
            break
        digest.update(struct.pack("<QI", offset, length))
        digest.update(data)
    if unreadable:
        raise VoiceError("file_unreadable")
    return Fingerprint(size, mtime_ns, digest.hexdigest())


def fingerprint_of(handle, *, block_reader: Callable = None, stat: Callable = None) -> Fingerprint:
    """fingerprint() with the size and the modification time taken from the OPENED HANDLE itself (os.fstat of its descriptor), so that a caller cannot pass the numbers of a path that
    has been swapped since. `stat(fileno)` may be given for tests. Raises file_unreadable when the handle cannot be asked."""
    try:
        info = (os.fstat if stat is None else stat)(handle.fileno())
        size, mtime_ns = info.st_size, info.st_mtime_ns
    except (OSError, ValueError, AttributeError):
        raise VoiceError("file_unreadable") from None
    return fingerprint(handle, size, mtime_ns, block_reader=block_reader)


def same_place(a, b) -> bool:
    """True when two real paths name the same place as far as text can tell: letter case, slash direction, a trailing slash and the \\\\?\\ prefix of Windows do not matter."""
    return type(a) is str and type(b) is str and _fold(a) == _fold(b)


def _fold(place: str) -> str:
    text = place.replace("\\", "/").lower()
    if text.startswith("//?/"):
        text = text[4:]
    return text.rstrip("/")


def recordings_share_folder(rid, folder_of: Mapping[str, str]) -> bool:
    """True when another recording than `rid` is stored in the same folder as `rid` (the folder called voice would then belong to both): `folder_of` maps every recording's key to
    the folder of its zip file. The caller answers several_recordings and reads nothing. Folders are compared as same_place() does."""
    mine = folder_of.get(rid)
    return mine is not None and any(other != rid and same_place(mine, folder) for other, folder in folder_of.items())


class _Record(NamedTuple):
    fp: Fingerprint
    version: int
    serial: int


class Permit:
    """The permission to analyse ONE file once. Only Gate.authorize() makes one. It carries the fingerprint and the place it was given for; `live()` is true from Gate.start() until
    Gate.end(), a revoke or a new confirmation. Its text form says nothing."""
    __slots__ = ("_gate", "_key", "_serial", "_fp", "_place", "_started", "_ended")

    def __init__(self, gate: "Gate", key: str, serial: int, fp: Fingerprint, place: str):
        self._gate, self._key, self._serial, self._fp, self._place = gate, key, serial, fp, place
        self._started = self._ended = False

    def live(self) -> bool:
        return self._gate._live(self)

    def __repr__(self) -> str:
        return "<Permit>"


def require(permit) -> None:
    """The one check that every place that decodes sound or runs an engine makes first: raises VoiceError not_confirmed unless `permit` is a Permit that is live (started, not
    ended, its confirmation still in force)."""
    if not isinstance(permit, Permit) or not permit.live():
        raise VoiceError("not_confirmed")


def _valid_key(key) -> None:
    if type(key) is not str or not 1 <= len(key) <= MAX_KEY_LENGTH:
        raise VoiceError("request_invalid")


class Gate:
    """The confirmations of this run of the program, in memory only. Thread-safe: every step takes a lock for a few comparisons and never reads a file or calls out while it holds
    it. `hook(name)` (for counting in tests; it must not raise) is called after each step outside the lock; counts() gives the totals. At most `max_records` recordings are
    remembered; the oldest confirmation is dropped when one more comes, and that recording must be confirmed again."""

    def __init__(self, hook: Callable[[str], None] | None = None, max_records: int = MAX_RECORDS):
        self._lock = threading.Lock()
        self._records: dict[str, _Record] = {}
        self._serial = 0
        self._max = max(1, int(max_records))
        self._hook = hook
        self._counts = {"confirm": 0, "authorize": 0, "start": 0, "end": 0, "revoke": 0, "refused": 0}

    # -- bookkeeping
    def _note(self, name: str) -> None:
        with self._lock:
            self._counts[name] += 1
        if self._hook is not None:
            self._hook(name)

    def _refuse(self, code: str) -> VoiceError:
        self._note("refused")
        return VoiceError(code)

    def counts(self) -> dict:
        with self._lock:
            return dict(self._counts)

    # -- the steps
    def confirm(self, key, fp, statement_version, seen_mark=None) -> None:
        """Keep the operator's confirmation for recording `key` and file `fp`. `statement_version` must be CONFIRMATION_VERSION (confirmation_version); `seen_mark`, when given, must be
        fp.mark() (file_changed). Confirming the same file again changes nothing; another file replaces the confirmation (and ends every permit of the old one)."""
        _valid_key(key)
        if not isinstance(fp, Fingerprint):
            raise VoiceError("request_invalid")
        if type(statement_version) is not int or statement_version != CONFIRMATION_VERSION:
            raise self._refuse("confirmation_version")
        if seen_mark is not None and seen_mark != fp.mark():
            raise self._refuse("file_changed")
        with self._lock:
            record = self._records.get(key)
            if record is None or record.fp != fp or record.version != CONFIRMATION_VERSION:
                self._serial += 1
                self._records.pop(key, None)
                if len(self._records) >= self._max:
                    self._records.pop(next(iter(self._records)))
                self._records[key] = _Record(fp, CONFIRMATION_VERSION, self._serial)
        self._note("confirm")

    def revoke(self, key) -> bool:
        """Withdraw the confirmation of `key`: True when there was one. Every permit made from it is dead at once, also one that runs."""
        _valid_key(key)
        with self._lock:
            gone = self._records.pop(key, None) is not None
        self._note("revoke")
        return gone

    def clear(self) -> None:
        """Withdraw every confirmation."""
        with self._lock:
            self._records.clear()
        self._note("revoke")

    def state(self, key, fp) -> str:
        """'none' (nothing confirmed for this recording), 'given' (confirmed for exactly this fingerprint) or 'changed' (confirmed for another file, or `fp` is None). Changes nothing."""
        _valid_key(key)
        with self._lock:
            record = self._records.get(key)
        if record is None:
            return "none"
        return "given" if fp is not None and record.fp == fp and record.version == CONFIRMATION_VERSION else "changed"

    def authorize(self, key, fp, place) -> Permit:
        """At the request: a Permit for `key`, `fp` and `place` (the real path as text; it stays in memory and is never shown). not_confirmed when nothing is confirmed for `key`,
        confirmation_version when the confirmation is of another text, file_changed when `fp` is not the confirmed fingerprint. Decodes and reads nothing."""
        _valid_key(key)
        if not isinstance(fp, Fingerprint) or type(place) is not str or not place:
            raise VoiceError("request_invalid")
        with self._lock:
            record = self._records.get(key)
        if record is None:
            raise self._refuse("not_confirmed")
        if record.version != CONFIRMATION_VERSION:
            raise self._refuse("confirmation_version")
        if record.fp != fp:
            raise self._refuse("file_changed")
        permit = Permit(self, key, record.serial, fp, place)
        self._note("authorize")
        return permit

    def start(self, permit, fp_now, place_now) -> None:
        """At the start of the job, with `fp_now` worked out again on the handle that the job opened and `place_now` its real path looked at again. Raises permit_used,
        confirmation_withdrawn, file_changed or path_changed (checked in that order); on success the permit is live."""
        if not isinstance(permit, Permit) or permit._gate is not self or not isinstance(fp_now, Fingerprint):
            raise VoiceError("request_invalid")
        code = None
        with self._lock:
            record = self._records.get(permit._key)
            if permit._started or permit._ended:
                code = "permit_used"
            elif record is None or record.serial != permit._serial:
                code = "confirmation_withdrawn"
            elif fp_now != permit._fp:
                code = "file_changed"
            elif not same_place(place_now, permit._place):
                code = "path_changed"
            else:
                permit._started = True
        if code is not None:
            raise self._refuse(code)
        self._note("start")

    def end(self, permit) -> None:
        """The job is over (finished, failed or stopped): the permit is dead. Calling it twice does no harm."""
        if isinstance(permit, Permit) and permit._gate is self:
            with self._lock:
                permit._ended = True
            self._note("end")

    def _live(self, permit: Permit) -> bool:
        with self._lock:
            record = self._records.get(permit._key)
            return permit._started and not permit._ended and record is not None and record.serial == permit._serial


# ---------------------------------------------------------------------------------------------------------------------------------
# the file of numbers
# ---------------------------------------------------------------------------------------------------------------------------------
class SignalsCsv(NamedTuple):
    """`text` (ASCII, CRLF), the `filename` to offer, whether it is `unaligned`, the number of `rows`, the times of the first and last row and the offset that was applied."""
    text: str
    filename: str
    unaligned: bool
    rows: int
    first_ns: int
    last_ns: int
    offset_ns: int


def _cell(x, decimals: int) -> str:
    return "" if x is None else repr(round(x, decimals) + 0.0)


def to_signals_csv(result: ValidatedResult, *, start_ns, offset_s) -> SignalsCsv:
    """The signals file of a validated result. `start_ns` is the start of the recording (whole nanoseconds since 1970); `offset_s` the explicit audio-to-video offset in seconds (a number
    from -MAX_OFFSET_S to MAX_OFFSET_S: the time of the recording at which the audio starts) or None for 'unaligned'. Row i has the time start_ns + offset + i * hop (integer
    nanoseconds, the START of its step) and the three values rounded to the track's decimals, an empty cell for None. Raises offset_invalid or time_invalid (a time below 0 or at or
    above TIME_LIMIT_NS)."""
    if type(start_ns) is not int or not 0 <= start_ns < TIME_LIMIT_NS:
        raise VoiceError("time_invalid")
    unaligned = offset_s is None
    if unaligned:
        offset_ns = 0
    else:
        if not _is_number(offset_s) or offset_s != offset_s or abs(offset_s) > MAX_OFFSET_S:
            raise VoiceError("offset_invalid")
        offset_ns = round(offset_s * NS)
    hop_ns = hop_to_ms(result.hop_s) * 1_000_000
    first = start_ns + offset_ns
    last = first + (result.n_frames - 1) * hop_ns
    if first < 0 or last >= TIME_LIMIT_NS:
        raise VoiceError("time_invalid")
    columns = [(result.tracks[t.id], t.decimals) for t in TRACKS]
    lines = [CSV_HEADER]
    for i in range(result.n_frames):
        lines.append(",".join([str(first + i * hop_ns), *(_cell(values[i], decimals) for values, decimals in columns)]))
    return SignalsCsv("\r\n".join(lines) + "\r\n", (CSV_STEM_UNALIGNED if unaligned else CSV_STEM) + ".csv", unaligned, result.n_frames, first, last, offset_ns)
