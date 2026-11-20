"""Stimulus presentation: the pure part. Checking a study (a list of timed stimuli) and a run log (what the presenter page logged), the clock arithmetic that puts
a run onto a recording, the notes for the timeline, and the two CSV files of a run. No file, no network, no clock, no random numbers: everything here takes its input
as an argument and returns plain Python values (dicts, lists, text, numbers, bytes) that JSON can carry. Standard library only.

What the log says, and what it does not. The presenter page (gazewake/web/stimulus/) logs the time stamps of the browser's animation-frame callbacks ("callbacks
logged, gaps flagged"). It does not know when light left the screen, and nothing here claims it. A time in the log that was read from the browser's clock has a name
that ends in `_perf_ms` (milliseconds of `performance.now()`); an absolute instant of the PC's wall clock is a decimal string of nanoseconds that ends in `_wall_ns`
(about 1.7e18 does not fit a JSON number exactly; the PC clock is read in whole milliseconds, so the last six digits are zero). A time called `t_ms`, `t0_ms` or
`t1_ms` is milliseconds since the START OF A RECORDING and exists only after a run has been mapped onto one. Uncertainty is never one number: it is a list of the
parts that are known and a list of the parts that were not measured (`check_uncertainty` rejects every summed form).

THE WIRE FORMAT IS THE PRESENTER'S. Everything below that reads a study or a log reads what stimulus_core.js and present.js write. Every field name of that format is
in ONE place, the tables RECORD_SPEC, VIDEO_SPEC, DISPLAY_SPEC and PLAN_SPEC, so that a rename on the presenter's side is a one-line change here. Unknown fields are
dropped from the clean copy, an unknown kind of record is left out; what the mapping uses is checked strictly. Checked against the presenter's files when this was
written; the tests that run the presenter's own code under node (tests/test_stimulus.py, class RealPresenter; skipped when node is not installed) and the records pinned
from it (PinnedRecordsOfThePresenter, StudyAgainstThePresenter) show at once if they drift apart.

PUBLIC FUNCTIONS (shapes are written out in each docstring)
    StimulusError(message, code)                  a ValueError with a plain sentence and a short code (CODES): what the functions raise for bad input
    validate_study(study)                         -> clean study           the same rules as the presenter's validateStudy (what it accepts, this accepts)
    planned_order(study) / shuffle_indices(n, seed)                        the order the stimuli are shown in: the seeded shuffle, written out below
    validate_header(header) / validate_part(part) / validate_events(events, study=None, whole=False) / validate_run(run)    checked, clean copies; code "run_invalid"
    run_meta(run)                                 -> dict                  what the list of runs shows (label, counts, started, flags) plus plain notes
    run_clock_pairs(run)                          -> [pair, ...]           the readings of the browser clock and the PC clock taken together
    clock_offset(pairs)                           -> dict                  the wall clock offset in INTEGER nanoseconds, and its observed spread
    flash_anchor(frame_stamps, marked_frame)      -> dict                  the midpoint of the frame before and the marked frame
    combine_anchor_offsets(offsets_ms)            -> dict                  median and spread
    validate_anchors(anchors)                     -> [anchor, ...]         {"flash": "start" | "end", "t_ms", "interval_ms", "frame"}
    map_run(run, basis, ...)                      -> dict                  the stimuli of a run in recording time, those outside counted, the uncertainty list
    annotation_items(mapping, run_id, confirmed=) -> [item, ...]           the notes for the timeline (ids stim-<run8>-NNN), caps 300 / 1,000
    preview(run, basis, ...)                      -> dict                  map_run and annotation_items in one answer, with the refusals as sentences
    cap_problem(...) / check_write_allowed(...)                            the plain refusals (codes) of the caps and of the confirmation
    check_uncertainty(block, basis=None)          -> [problem, ...]        the validator that rejects any summed uncertainty
    log_csv(run) -> bytes / signal_csv(run) -> bytes                       the flat table of a run, and the stimulus code as a track for the signals importer
    iso_utc(ns) / group_prefix(run_id)

STUDY (what the researcher writes; JSON) - exactly the presenter's
    {"version": 1, "title": text<=80, "order": "fixed" | "shuffle" | "blocks", "seed": 0..4294967295 (default 1), "blank_ms": 0..60000 (default 500),
     "fixation_ms": 0..5000 (default 0), "flash": true | false (default true: a flash at the start and at the end of the run), "items": [item, ...] (1 to 1000)}
    item: {"id": 1 to 40 of A-Z a-z 0-9 . - _, "kind": "text" | "colour" | "image" | "video", and one of "text": text<=500 (not empty), "colour": "#rrggbb",
           "file": a file name without folder or drive letter, <=120 (kinds image, video); and one of "duration_ms": whole number 16 .. 600000, or
           "until": "key" (until a key is pressed) | "end" (a video plays to its end; the default for a video); "group": text<=40 (optional), "interval_ms": 0 .. 60000
           (the blank time after this item; optional, the study's blank_ms otherwise)}
    "fixed" keeps the list. "shuffle" shuffles all items. "blocks" keeps the groups together, in the order in which each group first appears in the list (items without
    a group form one block at the place of the first of them) and shuffles the items inside each group, with ONE stream of the generator. The files never reach GazeWake.

THE SEEDED SHUFFLE (the JavaScript of the presenter gives the same order; only 32-bit integer operations)
    state = seed;   next():  state = (state + 0x6D2B79F5) mod 2^32;  t = state;  t = imul(t xor (t >> 15), t or 1);
                             t = t xor ((t + imul(t xor (t >> 7), t or 61)) mod 2^32);  return (t xor (t >> 14)) mod 2^32       (this is "mulberry32")
    shuffle a list of n:  for i from n-1 down to 1:  j = (next() * (i + 1)) >> 32  (integer: floor of next()/2^32 * (i+1));  swap list[i] and list[j]

RUN LOG (what the presenter page sends; the assembled form is {"header": HEADER, "events": [RECORD, ...]}, which is also the file "Save a copy" writes)
    HEADER = {"format": 1, "wording": text, "study": <the study above>, "plan": {"order_ids": [id, ...], "stimuli": n, "steps": n}, "label": text<=60 (may hold a
              participant code: only ever a label), "display": {"refresh_interval_ms", "refresh_estimate_callbacks", "window_width_px", "window_height_px",
              "screen_width_px", "screen_height_px", "device_pixel_ratio", "fullscreen", "browser", "os"}, "time_origin_wall_ns": text, "started_perf_ms": number}
    A numbered part is {"n": int, "events": [RECORD, ...]}; the records of all parts, in the order of n, are the events.
    RECORD = {"type": ...} with, per type (the table RECORD_SPEC has every field):
      "clock"  a reading of the browser clock and the PC clock together:  read_perf_ms, read_wall_ns, step_ms
      "refresh" the refresh interval estimate: raf_perf_ms, interval_ms, gaps_used, min_gap_ms, max_gap_ms, reason
      "on"     a stimulus (or a flash: id FLASH_START / FLASH_END, kind "flash") went on screen, written in the callback that changed the screen:
               step, id, kind, frame_no, raf_perf_ms (the callback's time stamp), dom_perf_ms, dom_wall_ns (read right after the change), planned_frames, until
      "off"    it was taken away (written one callback later than the change; it can come after the next step's "on" and in the next part): step, id, frame_no,
               raf_perf_ms (null when the run was stopped), dom_perf_ms, dom_wall_ns, next_raf_perf_ms, planned_frames, actual_frames, actual_duration_ms, action
               (timeout | advance | ended | stopped), action_perf_ms, max_gap_ms, hidden_ms, flags, video
      "blank", "gap", "video_gap", "pause", "part", "end": exceptions and the end of the run (outcome complete | stopped)
    FLAG = frame_gap_gt_1p5x | page_hidden | clock_step | video_frames_missed | decode_late | refresh_changed | short_one_frame | frame_count_differs
    An "off" belongs to its "on" by `step`, never by its place in the list. The time of a stimulus on a recording is that of the onset and offset CALLBACK time
    stamps (`raf_perf_ms`; a stimulus whose run was stopped while it was on has no callback at its end, so the reading right after the change, `dom_perf_ms`, is used).

BASES (how a run is put onto a recording)
    "wall_clock": the PC clock is assumed equal to the eye-tracker clock (not measured). recording ms = perf ns + offset ns - recording start ns, all integers; the
        offset is the median of the readings of the run. The PC clock is read in whole milliseconds, so nothing on this basis is finer than that.
    "flash_anchors": the person marks the scene-video frame in which the start (and the end) flash is first bright; the anchor is the midpoint of the time stamps of the
        frame before and that frame. The offset is the median of the anchors' offsets, the spread (largest minus smallest) is reported. With anchor_rule="nearest" an
        event uses the offset of the anchor that is nearest to it in time instead.
    A stimulus whose start or end falls outside the recording is left out and counted; a stimulus with no logged end is left out and counted too (the Annotations row
    widens a note without an end to five seconds, which would claim a duration the run never had).
    The error of a mapped time against the true one is the error of the anchors (half a video frame interval at most) plus the drift of the PC clock times the distance in
    time to the anchor that supplies the offset: the nearest one with anchor_rule="nearest", the anchors that make the median with "median" (with two anchors, the
    distance to their middle). The spread of the anchors shows that drift. The wall_clock basis cannot show it: the PC clock against the eye-tracker clock is not
    measured, and its uncertainty block says so in words and carries no number.

LIMITS: the study's are those of the presenter (1,000 stimuli, 16 ms .. 600,000 ms, ...); MAX_EVENTS records and MAX_LOG_BYTES (1,000,000, the server's body limit) for
a log; the notes for the timeline: MAX_GENERATED 300 at once, MAX_TOTAL_NOTES 1,000 on a recording. The presenter works out the largest log of a study itself (its
BUDGET); the size check here is on the assembled log only.
"""
from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import math
import re
from fractions import Fraction

__all__ = ["StimulusError", "validate_study", "planned_order", "shuffle_indices", "validate_header", "validate_part", "validate_events", "validate_run", "run_meta",
           "run_clock_pairs", "clock_offset", "flash_anchor", "combine_anchor_offsets", "validate_anchors", "map_run", "annotation_items", "preview", "cap_problem",
           "check_write_allowed", "check_uncertainty", "log_csv", "signal_csv", "iso_utc", "group_prefix", "EXAMPLE_STUDY"]

# ---------------------------------------------------------------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------------------------------------------------------------
STUDY_VERSION = 1
FORMAT_VERSION = 1
KINDS = ("text", "colour", "image", "video")
ORDERS = ("fixed", "shuffle", "blocks")
UNTIL = ("key", "end")                              # until a key is pressed ("until Space") | a video plays to its end
ACTIONS = ("timeout", "advance", "ended", "stopped")
OUTCOMES = ("complete", "stopped")
STATUSES = ("running", "complete", "aborted")       # derived from the "end" record: none | complete | stopped
FLAG_CODES = ("frame_gap_gt_1p5x", "page_hidden", "clock_step", "video_frames_missed", "decode_late", "refresh_changed", "short_one_frame", "frame_count_differs")
FLASH_IDS = {"FLASH_START": "start", "FLASH_END": "end"}
FLASH_NAMES = ("start", "end")
BASES = ("wall_clock", "flash_anchors")
BASIS_WALL, BASIS_FLASH = BASES
ANCHOR_RULES = ("median", "nearest")

MAX_ITEMS = 1000                                    # stimuli in one study (the presenter's LIMITS)
MIN_DURATION_MS = 16                                # one refresh at 60 Hz, rounded; the scheduler tests use the same number
MAX_DURATION_MS = 600_000                           # ten minutes
MAX_INTERVAL_MS = 60_000
MAX_FIXATION_MS = 5000
MAX_SEED = 2 ** 32 - 1
MAX_ID_CHARS = 40
MAX_TITLE_CHARS = 80
MAX_TEXT_CHARS = 500
MAX_GROUP_CHARS = 40
MAX_FILE_NAME_CHARS = 120
MAX_RUN_LABEL_CHARS = 60
MAX_WORDING_CHARS = 100
MAX_EVENTS = 10_000                                 # records in one log (the presenter writes about two per stimulus and caps every kind of exception)
MAX_FLASHES = 2                                     # one flash at the start, one at the end
MAX_COUNT = 999_999_999                             # a frame number or a count
MAX_PERF_MS = 1e10                                  # about 115 days of browser clock
MAX_T_MS = 1e10                                     # the same bound as annotations
CLOCK_STEP_MS = 5.0                                 # the PC clock and the browser clock moving apart by more than this during a run is a clock step
CLOCK_STEP_NS = round(CLOCK_STEP_MS * 1_000_000)
NS = 1_000_000_000

MAX_LOG_BYTES = 1_000_000                           # the largest body the server accepts (compact JSON, UTF-8); the assembled log must stay below it
LOG_BUDGET_BYTES = 700_000                          # above this the presenter warns at Start (its own BUDGET.warnBytes)
MAX_GENERATED = 300                                 # notes one run adds to the timeline
MAX_TOTAL_NOTES = 1000                              # notes on one recording after a run was added (the user's own included)
LANE = "Stimulus"
ID_PREFIX = "stim-"
SIGNAL_STEP_NS = 1000                               # signal.csv: the old value is written this long before the new one (the importer keeps one row per time)

ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")                         # fullmatch only (the presenter's ID_RE)
COLOUR_RE = re.compile(r"#[0-9a-fA-F]{6}")
RUN_ID_RE = re.compile(r"[0-9a-f]{16}")
WALL_RE = re.compile(r"[0-9]{1,19}")                                # decimal nanoseconds
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")  # the presenter's CONTROL_RE: a tab and a line feed are allowed in a text
_JS_SPACE = "\t\n\x0b\x0c\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"       # what JavaScript's trim() cuts
_EPOCH = _dt.datetime(1970, 1, 1)

# error codes (short snake_case words; the routes put them next to the sentence)
CODES = ("study_invalid", "study_too_big", "run_invalid", "basis_invalid", "no_clock_pairs", "no_anchors", "anchor_invalid", "recording_invalid", "run_id_invalid",
         "too_many_notes", "timeline_full", "not_confirmed", "nothing_inside")          # nothing_inside is only ever the "problem" of a preview, never raised

# the words of the basis in every generated note
BASIS_WALL_TEXT = "PC clock assumed equal to the eye-tracker clock, not measured"
WALL_CLOCK_CONFIRMATION = ("I understand that GazeWake assumes the PC clock equals the eye-tracker clock. This was not measured, and the two clocks may differ "
                           "(the difference can be large).")
SCREEN_DELAY_UNMEASURED = "the delay between the page changing the screen and light leaving it (not measured)"
TRACKER_CLOCK_UNMEASURED = "the difference between the PC clock and the eye-tracker clock (any size; not measured)"
CAMERA_UNMEASURED = "the scene camera's exposure and the phase of its time stamps (not measured)"
DRIFT_UNMEASURED = "how the PC clock moved between the anchors, beyond what the spread shows (not measured)"
SECOND_ANCHOR_UNMEASURED = "whether a second flash would give the same offset (not measured)"
TIMING_SENTENCE = "Logged from the page's frame callbacks; this is not the moment light left the screen."

FLAG_TEXT = {"frame_gap_gt_1p5x": "a gap between callbacks of more than one and a half refreshes", "page_hidden": "the page was hidden",
             "clock_step": "the PC clock stepped against the browser clock", "video_frames_missed": "video frames were missed", "decode_late": "a late or failed decode of a picture or video",
             "refresh_changed": "the refresh interval changed", "short_one_frame": "shorter than one refresh",
             "frame_count_differs": "the number of callbacks differs from the number planned"}

EXAMPLE_STUDY = {"version": 1, "title": "Example study (made-up)", "order": "blocks", "seed": 12345, "blank_ms": 500, "fixation_ms": 0, "flash": True,
                 "items": [{"id": "S01", "kind": "text", "group": "warm-up", "text": "Get ready", "duration_ms": 1000},
                           {"id": "S02", "kind": "colour", "group": "warm-up", "colour": "#808080", "duration_ms": 500, "interval_ms": 0},
                           {"id": "S03", "kind": "image", "group": "main", "file": "picture_one.png", "until": "key"},
                           {"id": "S04", "kind": "video", "group": "main", "file": "clip_one.mp4", "until": "end"}]}


class StimulusError(ValueError):
    """A refusal with a plain sentence (`str(e)`) and a short code (`e.code`, one of CODES). `e.errors` lists every sentence when a study had several problems.
    A sentence names a stimulus by its number, never by what was typed."""

    def __init__(self, message: str, code: str, errors=None):
        super().__init__(message)
        self.code = code
        self.errors = list(errors) if errors else [message]


# ---------------------------------------------------------------------------------------------------------------------------------
# small exact helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _finite(x) -> bool:
    if not _is_num(x):
        return False
    try:
        return math.isfinite(float(x))
    except OverflowError:
        return False


def _is_int(x, lo=0, hi=MAX_COUNT) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and lo <= x <= hi


def _whole(x, lo, hi):
    """The presenter's isInt: a number with no fraction inside [lo, hi] (JSON does not tell 5 from 5.0, so a float with a whole value counts); the int, or None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x if lo <= x <= hi else None
    if isinstance(x, float) and math.isfinite(x) and x == int(x):
        return int(x) if lo <= int(x) <= hi else None
    return None


def _exact(x) -> Fraction:
    """The number as the decimal that was written (repr is the shortest text that gives the same double), so that 33.3 + 66.7 is 100, not 99.99999999999999."""
    return Fraction(x) if isinstance(x, int) else Fraction(repr(x))


def _perf_ns(perf_ms) -> int:
    """performance.now() milliseconds as whole nanoseconds, rounded half to even, exact."""
    return round(_exact(perf_ms) * 1_000_000)


def _ms_float(value: Fraction, ndigits: int = 3) -> float:
    return float(round(value, ndigits))


def _js_trim(text: str) -> str:
    return text.strip(_JS_SPACE)


def _js_len(text: str) -> int:
    """The length JavaScript gives a string: in UTF-16 code units (a character outside the basic plane counts twice), so that a limit means the same here and in the page."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def _encodable(text: str) -> bool:
    """False for a text with a lone UTF-16 surrogate (the JSON escape for U+D800 to U+DFFF): it cannot be written down as UTF-8, so it is refused when it comes in, not when it is saved."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _bad_text(value, max_chars: int, *, allow_empty: bool = False) -> bool:
    """True when `value` is not a text of at most max_chars without control characters (a tab and a line feed are allowed, as in the presenter)."""
    if not isinstance(value, str) or (not value and not allow_empty) or _js_len(value) > max_chars or _CONTROL.search(value):
        return True
    return not _encodable(value)


def iso_utc(ns: int, digits: int = 9) -> str:
    """Nanoseconds since 1970 (UTC) as '2026-08-11T09:45:01.250000000Z' (digits = 0 .. 9 decimals, cut off not rounded; 0 leaves out the point)."""
    if not isinstance(ns, int) or isinstance(ns, bool) or not -2 ** 63 <= ns < 2 ** 63 or not _is_int(digits, 0, 9):
        raise StimulusError("A time must be whole nanoseconds since 1970, written with 0 to 9 decimals.", "recording_invalid")
    secs, rest = divmod(ns, NS)
    d = _EPOCH + _dt.timedelta(seconds=secs)
    text = f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}:{d.second:02d}"
    return text + (("." + f"{rest:09d}"[:digits]) if digits else "") + "Z"


def group_prefix(run_id) -> str:
    """'stim-<run8>-': the start of the id of every note that a run adds (run8 = the first 8 characters of the 16 hex characters of the run id)."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise StimulusError("The run id must be 16 lower-case hex characters.", "run_id_invalid")
    return f"{ID_PREFIX}{run_id[:8]}-"


# ---------------------------------------------------------------------------------------------------------------------------------
# the study (the rules of the presenter's validateStudy)
# ---------------------------------------------------------------------------------------------------------------------------------
def _plain_file_name(name) -> bool:
    return (isinstance(name, str) and 1 <= _js_len(name) <= MAX_FILE_NAME_CHARS and not re.search(r'[\\/:*?"<>|]', name) and not _CONTROL.search(name) and name not in (".", "..")
            and name[0] not in _JS_SPACE and name[-1] not in _JS_SPACE and not name.endswith(".") and _encodable(name))


def validate_study(study) -> dict:
    """The clean copy of a study, with the same content as the presenter's: {"version", "title" (trimmed), "order", "seed", "blank_ms", "fixation_ms", "flash", "items"}
    with defaults filled in and unknown fields left out; an item has {"id", "kind", "text" | "colour" | "file", "duration_ms" | "until", and "group" / "interval_ms"
    when given}. What the presenter accepts this accepts (a whole number written 5.0 counts, a tab or a line feed in a title is fine); it is not more severe. Raises
    StimulusError(code "study_invalid", or "study_too_big" for more than MAX_ITEMS stimuli) with the first problem as its sentence and every problem in `.errors`."""
    errors: list[str] = []
    big = False

    def bad(message):
        if len(errors) < 30:
            errors.append(message)

    if not isinstance(study, dict):
        raise StimulusError("The study must be an object with a list of stimuli.", "study_invalid")
    clean = {"version": STUDY_VERSION, "title": "", "order": "fixed", "seed": 1, "blank_ms": 500, "fixation_ms": 0, "flash": True, "items": []}
    if "version" in study and (isinstance(study["version"], bool) or study["version"] != 1):
        bad("This study is from a different version of GazeWake and cannot be read.")
    if "title" in study:
        if _bad_text(study["title"], MAX_TITLE_CHARS, allow_empty=True):
            bad(f"The title must be text of at most {MAX_TITLE_CHARS} characters, without control characters.")
        else:
            clean["title"] = _js_trim(study["title"])
    if "order" in study:
        if study["order"] not in ORDERS:
            bad("The order must be fixed, shuffle or blocks.")
        else:
            clean["order"] = study["order"]
    for key, label, lo, hi in (("seed", "The seed", 0, MAX_SEED), ("blank_ms", "The blank time between stimuli", 0, MAX_INTERVAL_MS),
                               ("fixation_ms", "The fixation cross time", 0, MAX_FIXATION_MS)):
        if key in study:
            value = _whole(study[key], lo, hi)
            if value is None:
                bad(f"{label} must be a whole number from {lo} to {hi:,}." if key != "seed" else f"{label} must be a whole number from {lo} to {hi}.")
            else:
                clean[key] = value
    if "flash" in study:
        if not isinstance(study["flash"], bool):
            bad("The start and end flash must be switched on or off.")
        else:
            clean["flash"] = study["flash"]
    items = study.get("items")
    if not isinstance(items, list) or not items:
        bad("The study needs a list of at least one stimulus.")
    elif len(items) > MAX_ITEMS:
        big = True
        bad(f"The study has {len(items):,} stimuli; GazeWake allows at most {MAX_ITEMS:,}.")
    else:
        seen = set()
        for n, raw in enumerate(items, 1):
            clean["items"].append(_clean_item(raw, n, seen, bad))
    if errors:
        more = "" if len(errors) == 1 else f" (and {len(errors) - 1} more problem{'s' if len(errors) > 2 else ''})"
        first = errors[0]
        raise StimulusError(first[:-1] + more + "." if more and first.endswith(".") else first + more, "study_too_big" if big else "study_invalid", errors)
    return clean


def _clean_item(raw, n: int, seen: set, bad) -> dict:
    where = f"Stimulus {n}"
    item: dict = {}
    if not isinstance(raw, dict):
        bad(f"{where} is not a set of settings.")
        return item
    sid = raw.get("id")
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        bad(f"{where} needs an id of 1 to {MAX_ID_CHARS} letters, digits, dots, dashes or underscores (for example S01).")
    elif sid in seen:
        bad(f"{where} uses an id that an earlier stimulus already has.")
    else:
        seen.add(sid)
        item["id"] = sid
    kind = raw.get("kind")
    if kind not in KINDS:
        bad(f"{where} needs a kind: text, colour, image or video.")
    else:
        item["kind"] = kind
    if kind == "text":
        text = raw.get("text")
        if not isinstance(text, str) or _js_trim(text) == "" or _js_len(text) > MAX_TEXT_CHARS or _CONTROL.search(text) or not _encodable(text):
            bad(f"{where} needs its text (1 to {MAX_TEXT_CHARS} characters, without control characters).")
        else:
            item["text"] = text
    elif kind == "colour":
        colour = raw.get("colour")
        if not isinstance(colour, str) or not COLOUR_RE.fullmatch(colour):
            bad(f"{where} needs a colour written as # and six hex digits (for example #808080).")
        else:
            item["colour"] = colour.lower()
    elif kind in ("image", "video"):
        if not _plain_file_name(raw.get("file")):
            bad(f"{where} needs the name of its file without a folder or drive letter (at most {MAX_FILE_NAME_CHARS} characters).")
        else:
            item["file"] = raw["file"]
    has_ms = raw.get("duration_ms") is not None
    has_until = raw.get("until") is not None
    if has_ms and has_until:
        bad(f"{where}: give either a time in ms or the word until, not both.")
    elif has_ms:
        ms = _whole(raw["duration_ms"], MIN_DURATION_MS, MAX_DURATION_MS)
        if ms is None:
            bad(f"{where}: the time on screen must be a whole number of ms from {MIN_DURATION_MS} to {MAX_DURATION_MS:,}.")
        else:
            item["duration_ms"] = ms
    elif has_until:
        if raw["until"] not in UNTIL:
            bad(f"{where}: until must be key (until a key is pressed) or end (until a video ends).")
        elif raw["until"] == "end" and kind != "video":
            bad(f"{where}: only a video can play to its end.")
        else:
            item["until"] = raw["until"]
    elif kind == "video":
        item["until"] = "end"
    else:
        bad(f"{where} needs a time on screen in ms, or until key.")
    group = raw.get("group")
    if group is not None and group != "":
        if _bad_text(group, MAX_GROUP_CHARS):
            bad(f"{where}: the group must be text of at most {MAX_GROUP_CHARS} characters, without control characters.")
        else:
            item["group"] = group
    if raw.get("interval_ms") is not None:
        gap = _whole(raw["interval_ms"], 0, MAX_INTERVAL_MS)
        if gap is None:
            bad(f"{where}: the blank time after it must be a whole number of ms from 0 to {MAX_INTERVAL_MS:,}.")
        else:
            item["interval_ms"] = gap
    return item


# ---------------------------------------------------------------------------------------------------------------------------------
# the seeded shuffle
# ---------------------------------------------------------------------------------------------------------------------------------
_MASK = 0xFFFFFFFF


def _mulberry32(seed: int):
    """An endless stream of 32-bit integers (see the docstring of the module for the same lines in JavaScript)."""
    state = seed & _MASK
    while True:
        state = (state + 0x6D2B79F5) & _MASK
        t = ((state ^ (state >> 15)) * (state | 1)) & _MASK
        t = t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & _MASK)) & _MASK)
        yield (t ^ (t >> 14)) & _MASK


def _shuffled(sequence, stream) -> list:
    out = list(sequence)
    for i in range(len(out) - 1, 0, -1):
        j = (next(stream) * (i + 1)) >> 32
        out[i], out[j] = out[j], out[i]
    return out


def shuffle_indices(n: int, seed: int) -> list[int]:
    """A permutation of 0 .. n-1: Fisher-Yates from the end with the stream of `seed` (the same list in the browser)."""
    if not _is_int(n, 0, MAX_ITEMS) or not _is_int(seed, 0, MAX_SEED):
        raise StimulusError(f"The shuffle needs a count of 0 to {MAX_ITEMS:,} and a seed from 0 to {MAX_SEED}.", "study_invalid")
    return _shuffled(range(n), _mulberry32(seed))


def planned_order(study) -> list[int]:
    """The indexes into study["items"] in the order they are shown. fixed: the list; shuffle: the shuffled list; blocks: the groups in the order in which each
    first appears, the items inside each group shuffled (one stream of the generator, group after group)."""
    study = validate_study(study)
    items = study["items"]
    if study["order"] == "fixed":
        return list(range(len(items)))
    stream = _mulberry32(study["seed"])
    if study["order"] == "shuffle":
        return _shuffled(range(len(items)), stream)
    groups: dict[str, list[int]] = {}
    for i, item in enumerate(items):
        groups.setdefault(item.get("group", ""), []).append(i)
    out: list[int] = []
    for members in groups.values():
        out.extend(_shuffled(members, stream))
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the run log: the presenter's records (every field name of the wire format is in these tables)
# ---------------------------------------------------------------------------------------------------------------------------------
# field -> (kind of value, required). A kind ending in ? may be null. int: whole number >= 0; perf: browser clock time >= 0 (rounded to a nanosecond); num: any finite
# number; wall: decimal text of nanoseconds; id: a stimulus id; kind: a kind of stimulus or "flash"; until/action/outcome: one of the words; text: short text; flags;
# video: the summary of a video's callbacks. A field that is not named here is dropped from the clean copy.
RECORD_SPEC = {
    "clock": {"read_perf_ms": ("perf", True), "read_wall_ns": ("wall?", True), "step_ms": ("num?", False)},
    "refresh": {"raf_perf_ms": ("perf?", False), "interval_ms": ("num?", False), "gaps_used": ("int?", False), "min_gap_ms": ("num?", False), "max_gap_ms": ("num?", False),
                "reason": ("text?", False)},
    "on": {"step": ("int", True), "id": ("id", True), "kind": ("kind", True), "frame_no": ("int", True), "raf_perf_ms": ("perf", True), "dom_perf_ms": ("perf?", False),
           "dom_wall_ns": ("wall?", False), "planned_frames": ("int?", False), "until": ("until?", False)},
    "off": {"step": ("int", True), "id": ("id", True), "frame_no": ("int?", False), "raf_perf_ms": ("perf?", True), "dom_perf_ms": ("perf?", False),
            "dom_wall_ns": ("wall?", False), "next_raf_perf_ms": ("perf?", False), "planned_frames": ("int?", False), "actual_frames": ("int?", False),
            "actual_duration_ms": ("num?", False), "action": ("action?", False), "action_perf_ms": ("perf?", False), "max_gap_ms": ("num?", False),
            "hidden_ms": ("num?", False), "flags": ("flags", False), "video": ("video?", False)},
    "blank": {"step": ("int?", False), "role": ("text?", False), "frame_no": ("int?", False), "raf_perf_ms": ("perf?", False), "off_raf_perf_ms": ("perf?", False),
              "planned_frames": ("int?", False), "actual_frames": ("int?", False), "actual_duration_ms": ("num?", False), "max_gap_ms": ("num?", False),
              "hidden_ms": ("num?", False), "flags": ("flags", False)},
    "gap": {"frame_no": ("int?", False), "raf_perf_ms": ("perf?", False), "gap_ms": ("num?", False), "during": ("text?", False)},
    "video_gap": {"id": ("id?", False), "now_perf_ms": ("perf?", False), "media_time_s": ("num?", False), "presented_frames": ("int?", False), "missed": ("int?", False)},
    "pause": {"step": ("int?", False), "id": ("id?", False), "hidden_perf_ms": ("perf?", False), "visible_perf_ms": ("perf?", False), "resumed_perf_ms": ("perf?", False),
              "paused_ms": ("num?", False)},
    "part": {"n": ("int?", False), "sent_perf_ms": ("perf?", False), "bytes": ("int?", False), "records": ("int?", False), "during": ("text?", False)},
    "end": {"outcome": ("outcome", True), "ended_perf_ms": ("perf?", False)},
}
VIDEO_SPEC = {"callbacks": "int?", "first_media_time_s": "num?", "last_media_time_s": "num?", "first_presented_frames": "int?", "last_presented_frames": "int?",
              "missed_total": "int?", "events_logged": "int?", "events_dropped": "int?", "first_now_perf_ms": "perf?", "first_presentation_perf_ms": "perf?",
              "first_expected_display_perf_ms": "perf?"}
DISPLAY_SPEC = {"refresh_interval_ms": ("num?", True), "refresh_estimate_callbacks": ("int?", False), "window_width_px": ("int?", True), "window_height_px": ("int?", True),
                "screen_width_px": ("int?", False), "screen_height_px": ("int?", False), "device_pixel_ratio": ("num?", True), "fullscreen": ("bool?", True),
                "browser": ("text?", True), "os": ("text?", False)}
PLAN_SPEC = {"stimuli": "int?", "steps": "int?"}                     # plus order_ids: a list of ids


def _run_error(message: str) -> StimulusError:
    return StimulusError(message, "run_invalid")


def _value(kind: str, v, where: str):
    """The clean value of a field of the kind named in the tables above; raises StimulusError("run_invalid")."""
    nullable = kind.endswith("?")
    base = kind.rstrip("?")
    if v is None:
        if nullable:
            return None
        raise _run_error(f"{where} must not be empty.")
    if base == "int":
        out = _whole(v, 0, MAX_COUNT)
        if out is None:
            raise _run_error(f"{where} must be a whole number.")
        return out
    if base in ("perf", "num"):
        if not _finite(v) or abs(v) > MAX_PERF_MS or (base == "perf" and v < 0):
            raise _run_error(f"{where} must be {'a browser clock time in milliseconds (0 to 1e10)' if base == 'perf' else 'a number'}.")
        return round(v, 6) if isinstance(v, float) else v                         # to the nanosecond
    if base == "wall":
        if not isinstance(v, str) or not WALL_RE.fullmatch(v) or int(v) >= 2 ** 63:
            raise _run_error(f"{where} must be a whole number of nanoseconds written as text.")
        return v
    if base == "id":
        if not isinstance(v, str) or not ID_RE.fullmatch(v):
            raise _run_error(f"{where} must be the id of a stimulus.")
        return v
    if base == "kind":
        if v not in KINDS and v != "flash":
            raise _run_error(f"{where} must be text, colour, image, video or flash.")
        return v
    if base in ("until", "action", "outcome"):
        words = {"until": UNTIL, "action": ACTIONS, "outcome": OUTCOMES}[base]
        if not isinstance(v, str) or v not in words:
            raise _run_error(f"{where} must be one of {', '.join(words)}.")
        return v
    if base == "text":
        if _bad_text(v, 80, allow_empty=True):
            raise _run_error(f"{where} must be a short text.")
        return v
    if base == "bool":
        if not isinstance(v, bool):
            raise _run_error(f"{where} must be true or false.")
        return v
    if base == "flags":
        if not isinstance(v, list) or len(v) > 40:
            raise _run_error(f"{where} must be a list of flags.")
        out = []
        for f in v:
            if isinstance(f, str) and f in FLAG_CODES and f not in out:               # a flag that this version does not know is left out, not refused
                out.append(f)
        return out
    if base == "video":
        if not isinstance(v, dict):
            raise _run_error(f"{where} must be an object.")
        return {key: _value(k, v[key], f"{where}: {key}") for key, k in VIDEO_SPEC.items() if key in v}
    raise AssertionError(kind)


def _record(rec, n: int):
    """The clean record, or None for a kind of record this version does not know."""
    where = f"Logged record {n}"
    if not isinstance(rec, dict):
        raise _run_error(f"{where} is not an object.")
    kind = rec.get("type")
    spec = RECORD_SPEC.get(kind) if isinstance(kind, str) else None
    if spec is None:
        return None
    out: dict = {"type": kind}
    for field, (k, required) in spec.items():
        if field not in rec:
            if required:
                raise _run_error(f"{where} ({kind}) needs {field}.")
            if k == "flags":
                out[field] = []
            continue
        out[field] = _value(k, rec[field], f"{where} ({kind}): {field}")
    return out


def validate_part(part) -> dict:
    """A numbered part {"n": int, "events": [record, ...]} as the presenter sends it, clean: {"n", "events"}. The records are checked one by one; nothing is said here
    about records of other parts (an "off" may belong to an "on" that an earlier part holds)."""
    if not isinstance(part, dict) or "events" not in part:
        raise _run_error("A part of the log must be an object with its number and its records.")
    n = _value("int", part.get("n"), "The number of the part")
    return {"n": n, "events": validate_events(part["events"])}


def validate_events(events, study=None, *, whole: bool = False) -> list[dict]:
    """The clean list of records (records of a kind this version does not know are left out; unknown fields are dropped). With `whole=True` the list is the whole log in
    order, and the records are also checked against each other: every "on" has its own step, an "off" comes after the "on" of its step, with the same id and a raf time that
    is not earlier, there are at most two flashes and one "end"; with `study` (a clean study) every id must be one of its stimuli or a flash."""
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise _run_error(f"The records must be a list of at most {MAX_EVENTS:,}.")
    out = []
    for n, rec in enumerate(events, 1):
        clean = _record(rec, n)
        if clean is not None:
            out.append(clean)
    if not whole:
        return out
    if study is not None and not (isinstance(study, dict) and isinstance(study.get("items"), list)):
        raise _run_error("The records can only be checked against a study that was checked itself.")
    kinds = {} if study is None else {item["id"]: item["kind"] for item in study["items"]}
    ons: dict[int, dict] = {}
    offs: set[int] = set()
    ends = flashes = 0
    for e in out:
        t = e["type"]
        if t == "on":
            if e["step"] in ons:
                raise _run_error(f"Step {e['step']} is logged as going on twice.")
            if e["kind"] == "flash":
                flashes += 1
                if e["id"] not in FLASH_IDS:
                    raise _run_error("A flash must be FLASH_START or FLASH_END.")
            elif e["id"] in FLASH_IDS:
                raise _run_error("FLASH_START and FLASH_END are flashes, not stimuli.")
            elif study is not None and kinds.get(e["id"]) != e["kind"]:
                raise _run_error(f"Step {e['step']} names a stimulus that is not in the study, or of another kind.")
            ons[e["step"]] = e
        elif t == "off":
            on = ons.get(e["step"])
            if on is None or e["step"] in offs:
                raise _run_error(f"Step {e['step']} is logged as taken away without having gone on, or twice.")
            if on["id"] != e["id"]:
                raise _run_error(f"Step {e['step']} goes on and off under two different ids.")
            if e["raf_perf_ms"] is not None and e["raf_perf_ms"] < on["raf_perf_ms"]:
                raise _run_error(f"Step {e['step']} ends before it starts.")
            offs.add(e["step"])
        elif t == "end":
            ends += 1
    if flashes > MAX_FLASHES or len({e["id"] for e in ons.values() if e["kind"] == "flash"}) != flashes:
        raise _run_error("There can be one start flash and one end flash.")
    if ends > 1:
        raise _run_error("The log ends twice.")
    return out


def validate_header(header) -> dict:
    """The clean header of a run {"format", "wording", "study" (clean), "plan", "display", "label", "time_origin_wall_ns", "started_perf_ms"}: the body the presenter sends
    to start a run. The display facts (refresh estimate, window size, devicePixelRatio, fullscreen, browser) are needed; the label is only ever a label (at most
    MAX_RUN_LABEL_CHARS characters, a control character in it becomes a space; it may hold a participant code). Raises StimulusError("run_invalid"); a bad study inside is "run_invalid" too, with its sentence."""
    if not isinstance(header, dict):
        raise _run_error("The header of the log must be an object.")
    if "format" in header and (isinstance(header["format"], bool) or header["format"] != FORMAT_VERSION):
        raise _run_error(f"The log must have format {FORMAT_VERSION}.")
    if "study" not in header or "display" not in header:
        raise _run_error("The header of the log needs the study and the display facts.")
    try:
        study = validate_study(header["study"])
    except StimulusError as e:
        raise _run_error("The study inside the log is not valid: " + str(e)) from None
    label = header.get("label", "")
    if not isinstance(label, str) or _js_len(label) > MAX_RUN_LABEL_CHARS or not _encodable(label):               # the presenter checks the length only: a stray control character is replaced by a space, not refused
        raise _run_error(f"The run label must be text of at most {MAX_RUN_LABEL_CHARS} characters.")
    label = _CONTROL.sub(" ", label)
    wording = header.get("wording", "")
    if _bad_text(wording, MAX_WORDING_CHARS, allow_empty=True):
        raise _run_error("The wording of the log must be a short text.")
    raw = header["display"]
    if not isinstance(raw, dict):
        raise _run_error("The display facts must be an object.")
    display = {}
    for field, (k, required) in DISPLAY_SPEC.items():
        if field not in raw:
            if required:
                raise _run_error(f"The display facts need {field}.")
            display[field] = None
        else:
            display[field] = _value(k, raw[field], f"The display fact {field}")
    plan = None
    if header.get("plan") is not None:
        raw_plan = header["plan"]
        if not isinstance(raw_plan, dict):
            raise _run_error("The plan must be an object.")
        ids = raw_plan.get("order_ids", [])
        if not isinstance(ids, list) or len(ids) > MAX_ITEMS or not all(isinstance(i, str) and ID_RE.fullmatch(i) for i in ids):
            raise _run_error("The planned order must be a list of ids.")
        plan = {"order_ids": list(ids), **{key: _value(k, raw_plan.get(key), f"The plan: {key}") for key, k in PLAN_SPEC.items()}}
    return {"format": FORMAT_VERSION, "wording": wording, "study": study, "plan": plan, "display": display, "label": label,
            "time_origin_wall_ns": _value("wall?", header.get("time_origin_wall_ns"), "The time origin"),
            "started_perf_ms": _value("perf?", header.get("started_perf_ms"), "The start time")}


def validate_run(run) -> dict:
    """The clean assembled log {"header", "events", "status"}: `run` is {"header": HEADER, "events": [RECORD, ...]} (also what the presenter's 'Save a copy' writes).
    status is derived from the "end" record: "complete", "aborted" (the run was stopped) or "running" (no end record yet). The whole is checked as validate_events does with
    whole=True and must not be larger than MAX_LOG_BYTES as compact JSON. Raises StimulusError("run_invalid")."""
    if not isinstance(run, dict) or "header" not in run or "events" not in run:
        raise _run_error("A log needs its header and its records.")
    header = validate_header(run["header"])
    events = validate_events(run["events"], header["study"], whole=True)
    end = next((e for e in events if e["type"] == "end"), None)
    clean = {"header": header, "events": events, "status": "running" if end is None else ("complete" if end["outcome"] == "complete" else "aborted")}
    size = len(_dumps(clean))
    if size > MAX_LOG_BYTES:
        raise _run_error(f"The log is {size // 1000:,} KB; GazeWake saves at most {MAX_LOG_BYTES // 1000:,} KB per run.")
    return clean


def _dumps(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _steps(run: dict):
    """(stimuli, flashes) of a CLEAN run. stimuli: one dict per stimulus that went on, in the order shown: {"position" (0-based), "step", "id", "index" (0-based place in the
    study), "item" (the study's), "on", "off" (or None: the log has no end for it)}. flashes: {"start": record, "end": record} of the "on" records of the flashes."""
    items = {item["id"]: (i, item) for i, item in enumerate(run["header"]["study"]["items"])}
    offs = {e["step"]: e for e in run["events"] if e["type"] == "off"}
    stimuli, flashes = [], {}
    for e in run["events"]:
        if e["type"] != "on":
            continue
        if e["kind"] == "flash":
            flashes[FLASH_IDS[e["id"]]] = e
        else:
            index, item = items[e["id"]]
            stimuli.append({"position": len(stimuli), "step": e["step"], "id": e["id"], "index": index, "item": item, "on": e, "off": offs.get(e["step"])})
    return stimuli, flashes


def _end_ms(off):
    """The browser time at which a stimulus ended: the callback that took it away; for a run that was stopped while it was on (no callback) the reading right after the
    change; None when the log has neither."""
    if off is None:
        return None
    return off["raf_perf_ms"] if off["raf_perf_ms"] is not None else off.get("dom_perf_ms")


def run_clock_pairs(run) -> list[dict]:
    """Every reading of the browser clock and the PC clock taken together in a log: [{"read_perf_ms", "read_wall_ns"}], from the "clock" records and from the reading right
    after each change ("on" and "off": dom_perf_ms with dom_wall_ns). Readings without a PC clock value are left out."""
    run = validate_run(run)
    pairs = []
    for e in run["events"]:
        if e["type"] == "clock" and e["read_wall_ns"] is not None:
            pairs.append({"read_perf_ms": e["read_perf_ms"], "read_wall_ns": e["read_wall_ns"]})
        elif e["type"] in ("on", "off") and e.get("dom_perf_ms") is not None and e.get("dom_wall_ns") is not None:
            pairs.append({"read_perf_ms": e["dom_perf_ms"], "read_wall_ns": e["dom_wall_ns"]})
    return pairs


def run_meta(run) -> dict:
    """What the list of runs shows, from a log (validated here): {"label", "study_title", "status", "n_items", "n_shown", "started_iso" (UTC, seconds; None without a PC clock
    reading), "duration_s" (first stimulus on to the last record; None without a stimulus), "flags_count", "flag_counts" {code: n}, "max_gap_ms", "refresh_ms_est",
    "notes": [sentence]}. The notes say so when the planned order or the order shown is not the one the seed gives."""
    run = validate_run(run)
    header = run["header"]
    stimuli, _ = _steps(run)
    counts: dict[str, int] = {}
    for s in stimuli:
        for code in (s["off"] or {}).get("flags", []):
            counts[code] = counts.get(code, 0) + 1
    started = duration = None
    if stimuli:
        first = stimuli[0]["on"]["raf_perf_ms"]
        last = max(x for x in (stimuli[-1]["on"]["raf_perf_ms"], _end_ms(stimuli[-1]["off"])) if x is not None)
        duration = round(float((_exact(last) - _exact(first)) / 1000), 1)
        pairs = run_clock_pairs(run)
        if pairs:
            started = iso_utc(_perf_ns(first) + clock_offset(pairs)["offset_ns"], 0)
    gaps = [s["off"]["max_gap_ms"] for s in stimuli if s["off"] and s["off"].get("max_gap_ms") is not None]
    notes = []
    expected = [header["study"]["items"][i]["id"] for i in planned_order(header["study"])]
    if header["plan"] is not None and header["plan"]["order_ids"] and header["plan"]["order_ids"] != expected:
        notes.append("The order planned by the presenter is not the order that the seed of the study gives.")
    if [s["id"] for s in stimuli] != expected[:len(stimuli)]:
        notes.append("The stimuli were not shown in the order that the seed of the study gives.")
    if run["status"] == "aborted":
        notes.append(f"The run was stopped after {len(stimuli)} of {len(header['study']['items'])} stimuli.")
    return {"label": header["label"], "study_title": header["study"]["title"], "status": run["status"], "n_items": len(header["study"]["items"]), "n_shown": len(stimuli),
            "started_iso": started, "duration_s": duration, "flags_count": sum(counts.values()), "flag_counts": counts, "max_gap_ms": max(gaps) if gaps else None,
            "refresh_ms_est": header["display"]["refresh_interval_ms"], "notes": notes}


# ---------------------------------------------------------------------------------------------------------------------------------
# clocks
# ---------------------------------------------------------------------------------------------------------------------------------
def _median(values: list[int]) -> int:
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) // 2


def clock_offset(pairs) -> dict:
    """The offset of the PC's wall clock against the browser clock, in INTEGER nanoseconds, from readings taken together: `pairs` is a list of {"read_perf_ms": number,
    "read_wall_ns": "digits"} (a "clock" record of the log is one; other fields are ignored). For each pair the wall reading minus the browser reading (rounded to a whole
    nanosecond), then the MEDIAN of these (for an even count the two middle values added and floor-divided by 2). Returns {"offset_ns": int, "spread_ns": largest minus
    smallest, "min_ns", "max_ns", "n": count, "step": spread above CLOCK_STEP_NS}. wall_ns = perf ns + offset_ns. Raises StimulusError("no_clock_pairs") without a reading.
    Nothing here is a float, so a reading of 1.7e18 ns loses nothing. The PC clock is read in whole milliseconds, so a single offset can be up to 1 ms low."""
    if not isinstance(pairs, list) or len(pairs) > MAX_EVENTS:
        raise _run_error("The clock readings must be a list.")
    if not pairs:
        raise StimulusError("The run has no clock reading, so its times cannot be put on the PC clock.", "no_clock_pairs")
    offsets = []
    for n, p in enumerate(pairs, 1):
        if not isinstance(p, dict) or "read_perf_ms" not in p or "read_wall_ns" not in p:
            raise _run_error(f"Clock reading {n} needs read_perf_ms and read_wall_ns.")
        perf = _value("perf", p["read_perf_ms"], f"Clock reading {n}: read_perf_ms")
        wall = _value("wall", p["read_wall_ns"], f"Clock reading {n}: read_wall_ns")
        offsets.append(int(wall) - _perf_ns(perf))
    return {"offset_ns": _median(offsets), "spread_ns": max(offsets) - min(offsets), "min_ns": min(offsets), "max_ns": max(offsets), "n": len(offsets),
            "step": max(offsets) - min(offsets) > CLOCK_STEP_NS}


def flash_anchor(frame_stamps, marked_frame: int, *, unit: str = "ms") -> dict:
    """The recording time of a flash from the time stamps of the scene-video frames (the world camera's own stamps, never the gaze clock). The person marks the first
    frame in which the screen is bright; the flash happened somewhere between that frame and the one before it, so the anchor is the MIDPOINT of the two stamps.
    `frame_stamps`: increasing stamps since the recording start (unit "ms", or "ns" for whole nanoseconds); `marked_frame`: the 0-based index of the marked frame (the
    first frame has no frame before it and is refused). Returns {"t_ms": midpoint, "interval_ms": distance of the two stamps, "frame": marked_frame}.
    [0, 33.3, 66.7, 100.0] with marked frame 2 gives t_ms 50.0 and interval_ms 33.4 (exact decimal arithmetic)."""
    if unit not in ("ms", "ns"):
        raise StimulusError("The frame stamps must be in ms or ns.", "anchor_invalid")
    if not isinstance(frame_stamps, (list, tuple)) or len(frame_stamps) < 2 or not all(_finite(s) for s in frame_stamps):
        raise StimulusError("The scene video needs at least two frame time stamps.", "anchor_invalid")
    if not _is_int(marked_frame, 0, len(frame_stamps) - 1):
        raise StimulusError("The marked frame is not one of the frames of the recording.", "anchor_invalid")
    if marked_frame == 0:
        raise StimulusError("The first frame has no frame before it, so a flash cannot be placed from it. Mark a later frame.", "anchor_invalid")
    before, at = (_exact(frame_stamps[marked_frame - 1]), _exact(frame_stamps[marked_frame]))
    if at <= before:
        raise StimulusError("The frame time stamps must rise.", "anchor_invalid")
    scale = 1_000_000 if unit == "ns" else 1
    return {"t_ms": float((before + at) / 2 / scale), "interval_ms": float((at - before) / scale), "frame": marked_frame}


def combine_anchor_offsets(offsets_ms) -> dict:
    """{"median": ..., "spread": largest minus smallest, "n": count} of a list of offsets (the median of an even count is the mean of the two middle values; exact
    decimal arithmetic). [100, 102, 98] gives median 100.0 and spread 4.0."""
    if not isinstance(offsets_ms, (list, tuple)) or not offsets_ms or not all(_finite(x) for x in offsets_ms):
        raise StimulusError("At least one anchor offset is needed.", "no_anchors")
    values = sorted(_exact(x) for x in offsets_ms)
    n = len(values)
    median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
    return {"median": float(median), "spread": float(values[-1] - values[0]), "n": n}


def validate_anchors(anchors) -> list[dict]:
    """The clean list of anchors: [{"flash": "start" | "end", "t_ms": the recording time of the flash (from flash_anchor), "interval_ms": number | null,
    "frame": int | null}]. At most one anchor per flash."""
    if not isinstance(anchors, list) or len(anchors) > MAX_FLASHES:
        raise StimulusError("The anchors must be a list.", "anchor_invalid")
    out = []
    for n, a in enumerate(anchors, 1):
        if not isinstance(a, dict) or set(a) - {"flash", "t_ms", "interval_ms", "frame"} or a.get("flash") not in FLASH_NAMES:
            raise StimulusError(f"Anchor {n} needs the flash it belongs to (start or end) and its time.", "anchor_invalid")
        if not _finite(a.get("t_ms")) or abs(a["t_ms"]) > MAX_T_MS:
            raise StimulusError(f"Anchor {n}: the time must be a number of milliseconds since the start of the recording.", "anchor_invalid")
        interval = a.get("interval_ms")
        if interval is not None and (not _finite(interval) or not 0 <= interval <= MAX_T_MS):
            raise StimulusError(f"Anchor {n}: the frame interval must be a number of milliseconds.", "anchor_invalid")
        frame = a.get("frame")
        if frame is not None and not _is_int(frame):
            raise StimulusError(f"Anchor {n}: the frame must be a whole number.", "anchor_invalid")
        if any(o["flash"] == a["flash"] for o in out):
            raise StimulusError(f"Two anchors belong to the {a['flash']} flash.", "anchor_invalid")
        out.append({"flash": a["flash"], "t_ms": a["t_ms"], "interval_ms": interval, "frame": frame})
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the uncertainty block
# ---------------------------------------------------------------------------------------------------------------------------------
_SUMMED_KEY = re.compile(r"total|sum|combin|overall|aggregat|altogether|plus_?minus|margin|error|uncertain|accura|precis|toleran|bound|\+/-|\u00b1", re.IGNORECASE)
_SUMMED_WORD = re.compile(r"total|\bsum\b|summed|combined|overall|altogether|\bin all\b|\btogether\b|plus or minus|\u00b1|\ball (?:the )?parts\b", re.IGNORECASE)


def check_uncertainty(block, basis: str | None = None) -> list[str]:
    """The problems of an uncertainty block (empty = fine). A block is exactly {"known": [{"what": text, "ms": number >= 0}, ...], "unmeasured": [text, ...]}: a list
    of the parts that are known and a list of the parts that were not measured, NEVER one summed number. Rejected: a key other than these (also one that names a
    total, sum, error, margin or bound, at any depth), a number anywhere but in the `ms` of a known part, a known part whose text says total or combined or whose
    number equals the sum of two or more others, an unmeasured text with a digit in it, an empty unmeasured list. With basis "wall_clock" the block has no known
    part at all (there is no number anywhere) and `unmeasured` names the eye-tracker clock."""
    problems: list[str] = []

    def walk(obj, path: str):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if _SUMMED_KEY.search(str(key)):
                    problems.append(f"{path}.{key}: a field that names a total, error or bound is not allowed (give the parts, never their sum)")
                walk(value, f"{path}.{key}")
        elif isinstance(obj, (list, tuple)):
            for i, value in enumerate(obj):
                walk(value, f"{path}[{i}]")

    if not isinstance(block, dict):
        return ["the block must be an object {known: [...], unmeasured: [...]}"]
    walk(block, "uncertainty")
    if set(block) != {"known", "unmeasured"}:
        return problems + ["the block must be exactly {known: [...], unmeasured: [...]}, found the keys " + ", ".join(sorted(map(str, block)))[:80]]
    known, unmeasured = block["known"], block["unmeasured"]
    if not isinstance(known, list):
        return problems + ["known must be a list"]
    values = []
    for i, part in enumerate(known):
        if not isinstance(part, dict) or set(part) != {"what", "ms"}:
            problems.append(f"known[{i}] must be exactly {{what, ms}}")
            continue
        if not isinstance(part["what"], str) or not part["what"].strip():
            problems.append(f"known[{i}].what must be a text")
        elif _SUMMED_WORD.search(part["what"]):
            problems.append(f"known[{i}].what talks about a total or a combination: {part['what'][:60]!r}")
        if not _finite(part["ms"]) or part["ms"] < 0:
            problems.append(f"known[{i}].ms must be a finite number of at least 0")
        else:
            values.append(part["ms"])
    for i, v in enumerate(values):
        others = values[:i] + values[i + 1:]
        if len(others) >= 2 and sum(others) > 0 and abs(sum(others) - v) <= 1e-9 * max(1.0, abs(v)):
            problems.append(f"known[{i}].ms equals the sum of the other parts: that is a summed number")
    if not isinstance(unmeasured, list) or not unmeasured:
        problems.append("unmeasured must be a list with at least one part")
    else:
        for i, text in enumerate(unmeasured):
            if not isinstance(text, str) or not text.strip():
                problems.append(f"unmeasured[{i}] must be a text")
            elif re.search(r"\d", text):
                problems.append(f"unmeasured[{i}] must not carry a number (it was not measured): {text[:60]!r}")
            elif _SUMMED_WORD.search(text):
                problems.append(f"unmeasured[{i}] talks about a total or a combination: {text[:60]!r}")
    if basis == BASIS_WALL:
        if known:
            problems.append("the wall_clock basis gives no number: known must be an empty list")
        if not (isinstance(unmeasured, list) and any("eye-tracker clock" in str(t) for t in unmeasured)):
            problems.append("the wall_clock basis must name the difference to the eye-tracker clock among the unmeasured parts")
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# mapping a run onto a recording
# ---------------------------------------------------------------------------------------------------------------------------------
def _recording(start_ns, duration_ms, need_start: bool):
    if not _finite(duration_ms) or not 0 < duration_ms <= MAX_T_MS:
        raise StimulusError("The recording needs a length in milliseconds.", "recording_invalid")
    if need_start and not (isinstance(start_ns, int) and not isinstance(start_ns, bool) and 0 <= start_ns < 2 ** 63):
        raise StimulusError("The recording needs its start as whole nanoseconds since 1970.", "recording_invalid")
    return _exact(duration_ms)


def _spread_text(spread: float) -> str:
    return f"{spread:.1f}"


def map_run(run, basis: str, *, duration_ms, start_ns=None, anchors=None, anchor_rule: str = "median") -> dict:
    """Put the stimuli of a run onto a recording. `run`: the log {"header", "events"} (validated here); `basis`: "wall_clock" (needs `start_ns`, the recording's start in
    whole ns since 1970) or "flash_anchors" (needs `anchors`, see validate_anchors; the run must have logged the flashes they belong to); `duration_ms`: the recording's
    length; `anchor_rule`: "median" (one offset, the median of the anchors') or "nearest" (each stimulus takes the offset of the anchor nearest to its START in time, and keeps it
    for its end, so its length is the one the log gives; a tie takes the earlier anchor). A stimulus is kept when its start AND end lie inside [0, duration_ms]; the others are counted, never clamped: `outside` (before, after, straddling) and
    `no_end` (the log has no end for them).
    Returns {"basis", "basis_text", "offset_ms" (recording ms = browser ms + offset_ms; for "nearest" the median), "offset_ns" (wall_clock: whole ns, else None),
    "spread_ms" (wall_clock: the observed spread of the PC clock readings against the browser clock, else the spread of the anchors; None for one reading or anchor),
    "n_sources" (clock readings or anchors), "anchor_rule", "stimuli": [{"position", "item_id", "kind", "label" ("S03 (image)"), "group", "code" (1-based place in the
    study), "t0_ms", "t1_ms", "planned_frames", "action", "flags"}], "n_shown", "outside": {"total", "before", "after", "straddling"}, "no_end", "uncertainty":
    {"known", "unmeasured"}, "notes": [sentence]}. Times are exact decimal arithmetic rounded to 0.001 ms. Raises StimulusError (basis_invalid, no_clock_pairs, no_anchors,
    anchor_invalid, recording_invalid, run_invalid)."""
    if basis not in BASES:
        raise StimulusError("The basis must be wall_clock or flash_anchors.", "basis_invalid")
    if anchor_rule not in ANCHOR_RULES:
        raise StimulusError("The anchor rule must be median or nearest.", "basis_invalid")
    run = validate_run(run)
    length = _recording(start_ns, duration_ms, basis == BASIS_WALL)
    stimuli, flash_records = _steps(run)
    notes: list[str] = []
    if basis == BASIS_WALL:
        co = clock_offset(run_clock_pairs(run))
        offset_ns = co["offset_ns"] - start_ns

        def to_ms(perf, onset=None) -> Fraction:                                         # one offset for the whole run: `onset` is not needed
            return Fraction(_perf_ns(perf) + offset_ns, 1_000_000)

        offset_ms = float(Fraction(offset_ns, 1_000_000))
        spread = round(co["spread_ns"] / 1_000_000, 6) if co["n"] > 1 else None          # the PC clock against the browser clock: not an uncertainty of the basis
        n_sources, basis_text, rule = co["n"], BASIS_WALL_TEXT, None
        known: list[dict] = []                                                          # the wall_clock basis gives no number at all
        unmeasured = [TRACKER_CLOCK_UNMEASURED, SCREEN_DELAY_UNMEASURED]
        notes.append("The PC clock is assumed to equal the eye-tracker clock. This was not measured, and the two may differ (the difference can be large).")
        notes.append("The PC clock is read in whole milliseconds, so times on this basis are not finer than that.")
        if co["step"]:                                          # no number here: on this basis the difference to the eye-tracker clock is the unmeasured part, and a number would stand in for it
            notes.append("The PC clock stepped against the browser clock during the run; the clock records of the log show the step. This says nothing about the difference to the "
                         "eye-tracker clock, which is not measured.")
    else:
        anchors = validate_anchors([] if anchors is None else anchors)
        if not anchors:
            raise StimulusError("Mark the flash in the scene video first: no anchor was given.", "no_anchors")
        pairs = []
        for a in anchors:
            if a["flash"] not in flash_records:
                raise StimulusError(f"The run has no {a['flash']} flash, so that anchor cannot be used.", "anchor_invalid")
            perf = _exact(flash_records[a["flash"]]["raf_perf_ms"])
            pairs.append((perf, _exact(a["t_ms"]) - perf))
        values = sorted(o for _, o in pairs)
        n = len(values)
        median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2      # the same rule as combine_anchor_offsets, kept exact
        spread_exact = (values[-1] - values[0]) if n > 1 else None
        offset_ms, offset_ns, n_sources, rule = float(median), None, n, anchor_rule
        spread = float(spread_exact) if n > 1 else None

        def offset_for(perf):
            """The offset of the anchor nearest to `perf` in time (a tie takes the earlier anchor), or the median."""
            if anchor_rule == "median" or n == 1:
                return median
            return min(pairs, key=lambda po: (abs(_exact(perf) - po[0]), po[0]))[1]

        def to_ms(perf, onset=None) -> Fraction:
            """`perf` on the recording's clock. One offset serves a whole stimulus: the one chosen by its START (`onset`), so a stimulus that lies across the middle between two
            anchors keeps the length the log gives it (two offsets would stretch or shrink it by the disagreement of the anchors)."""
            return _exact(perf) + offset_for(perf if onset is None else onset)

        basis_text = f"flash anchors, spread {_spread_text(spread)} ms" if n > 1 else "flash anchors, one anchor, spread not known"
        known = []
        if n > 1:
            known.append({"what": "the spread of the offsets that the flash anchors give", "ms": float(spread_exact)})
        intervals = [a["interval_ms"] for a in anchors if a["interval_ms"] is not None]
        if intervals:
            known.append({"what": "the interval between the video frames at the marked frames (the flash happened somewhere between two frames)", "ms": max(intervals)})
        unmeasured = [SCREEN_DELAY_UNMEASURED, CAMERA_UNMEASURED, DRIFT_UNMEASURED] + ([SECOND_ANCHOR_UNMEASURED] if n == 1 else [])
        if n == 1:
            notes.append("Only one flash anchor was used, so no spread can be shown; a second anchor from the other flash would show it.")
    kept, before, after, straddling, no_end = [], 0, 0, 0, 0
    for s in stimuli:
        end = _end_ms(s["off"])
        if end is None:
            no_end += 1
            continue
        t0, t1 = to_ms(s["on"]["raf_perf_ms"]), to_ms(end, s["on"]["raf_perf_ms"])
        if t1 < t0:                                                                     # an end before the start is no usable end: it is counted with those that have none
            no_end += 1
            continue
        if t0 >= 0 and t1 <= length:
            item = s["item"]
            kept.append({"position": s["position"], "item_id": s["id"], "kind": item["kind"], "label": f"{s['id']} ({item['kind']})", "group": item.get("group", ""),
                         "code": s["index"] + 1, "t0_ms": _ms_float(t0), "t1_ms": _ms_float(t1), "planned_frames": s["off"].get("planned_frames"), "action": s["off"].get("action"),
                         "flags": list(s["off"].get("flags", []))})
        elif t1 < 0:
            before += 1
        elif t0 > length:
            after += 1
        else:
            straddling += 1
    outside = {"total": before + after + straddling, "before": before, "after": after, "straddling": straddling}
    n_shown = len(stimuli)
    if outside["total"]:
        notes.append(f"Stimuli outside the recording were left out: {outside['total']} of {n_shown} ({before} before it, {after} after it, {straddling} partly inside).")
    if no_end:
        notes.append(f"Stimuli with no end in the log were left out: {no_end} of {n_shown} (the run stopped before they ended, a part of the log is missing, or the end is written before the start).")
    if not kept and n_shown:
        notes.append("No stimulus of this run falls inside the recording.")
    flagged = sum(1 for s in kept if s["flags"])
    if flagged:
        notes.append(f"Flags from the page (late or missing callbacks, a hidden page and so on) are named in the notes of {flagged} of the {len(kept)} stimuli.")
    return {"basis": basis, "basis_text": basis_text, "offset_ms": offset_ms, "offset_ns": offset_ns if basis == BASIS_WALL else None, "spread_ms": spread,
            "n_sources": n_sources, "anchor_rule": rule, "stimuli": kept, "n_shown": n_shown, "outside": outside, "no_end": no_end,
            "uncertainty": {"known": known, "unmeasured": unmeasured}, "notes": notes}


# ---------------------------------------------------------------------------------------------------------------------------------
# the notes for the timeline
# ---------------------------------------------------------------------------------------------------------------------------------
def check_write_allowed(basis: str, confirmed=False, n_anchors: int = 0) -> None:
    """Raises StimulusError unless notes may be written: the wall_clock basis needs `confirmed` to be exactly True (the person ticked WALL_CLOCK_CONFIRMATION;
    code "not_confirmed"), the flash_anchors basis needs at least one anchor (code "no_anchors")."""
    if basis == BASIS_WALL:
        if confirmed is not True:
            raise StimulusError("Please confirm first: the PC clock is only assumed to equal the eye-tracker clock, and nothing was written.", "not_confirmed")
    elif basis == BASIS_FLASH:
        if not n_anchors:
            raise StimulusError("Mark the flash in the scene video first: no anchor was given, and nothing was written.", "no_anchors")
    else:
        raise StimulusError("The basis must be wall_clock or flash_anchors.", "basis_invalid")


def cap_problem(n_new: int, existing_total: int = 0, replaced: int = 0):
    """None when `n_new` notes may be written, else {"code", "error"} with a plain sentence. `existing_total`: notes on the recording now (the person's own included);
    `replaced`: those of them that carry this run's prefix (they are removed first, so they do not count). Refused, never cut: more than MAX_GENERATED at once
    ("too_many_notes"), or more than MAX_TOTAL_NOTES afterwards ("timeline_full")."""
    if not (_is_int(n_new, 0, 10 ** 9) and _is_int(existing_total, 0, 10 ** 9) and _is_int(replaced, 0, 10 ** 9)):
        raise StimulusError("The numbers of notes must be whole numbers.", "recording_invalid")
    if n_new > MAX_GENERATED:
        return {"code": "too_many_notes", "error": f"This run would add {n_new:,} notes at once; GazeWake adds at most {MAX_GENERATED:,} at a time. Nothing was added."}
    after = existing_total - replaced + n_new
    if after > MAX_TOTAL_NOTES:
        return {"code": "timeline_full", "error": f"The timeline would then hold {after:,} notes; GazeWake keeps at most {MAX_TOTAL_NOTES:,} on a recording when stimuli are "
                                                  "added. Delete some notes first. Nothing was added."}
    return None


def _note(stimulus: dict, basis_text: str) -> str:
    parts = [f"Time basis: {basis_text}.", TIMING_SENTENCE]
    if stimulus["flags"]:
        parts.append("Flags: " + ", ".join(FLAG_TEXT[c] for c in stimulus["flags"]) + ".")
    if stimulus.get("action") == "stopped":
        parts.append("The run was stopped while this stimulus was on.")
    return " ".join(parts)


def annotation_items(mapping: dict, run_id: str, *, confirmed=False) -> list[dict]:
    """The notes of a mapping (the answer of map_run), ready for the annotation store: [{"id": "stim-<run8>-NNN" (NNN = the position shown + 1, at least 3 digits),
    "lane": "Stimulus", "label": "S03 (image)" (the id and kind of the stimulus, never its text or the run's label), "t0_ms", "t1_ms", "note"}], no `created`
    (the store adds it). Every note starts with the time basis. Raises StimulusError: "not_confirmed" for the wall_clock basis unless `confirmed` is True,
    "too_many_notes" above MAX_GENERATED (the stimuli left out for lying outside the recording are not counted: they are not in the mapping)."""
    if not (isinstance(mapping, dict) and isinstance(mapping.get("stimuli"), list) and mapping.get("basis") in BASES and isinstance(mapping.get("basis_text"), str)):
        raise StimulusError("The notes can only be made from the answer of map_run.", "basis_invalid")
    prefix = group_prefix(run_id)
    check_write_allowed(mapping["basis"], confirmed, mapping.get("n_sources", 0) if mapping["basis"] == BASIS_FLASH else 0)
    problem = cap_problem(len(mapping["stimuli"]))
    if problem:
        raise StimulusError(problem["error"], problem["code"])
    return [{"id": f"{prefix}{s['position'] + 1:03d}", "lane": LANE, "label": s["label"], "t0_ms": s["t0_ms"], "t1_ms": s["t1_ms"], "note": _note(s, mapping["basis_text"])}
            for s in mapping["stimuli"]]


def preview(run, basis: str, *, run_id: str, duration_ms, start_ns=None, anchors=None, anchor_rule: str = "median", confirmed=False, existing_total=None,
            existing_in_group: int = 0) -> dict:
    """What the Stimulus tab shows before anything is written: map_run's answer plus "count" (the notes that would be written), "group" (the id prefix),
    "needs_confirmation" and "confirmation_text" (the wall_clock basis: the person ticks it), "confirmed", "items" and "problem". `items` holds the notes only when they
    may be written now: the wall_clock basis needs `confirmed` to be True (until then `items` is [] and `needs_confirmation` is True), and a cap that refuses gives
    "problem": {"code", "error"} and no items (the person's own notes `existing_total` and those of this run's group `existing_in_group` are taken into account when
    `existing_total` is given). Nothing is written by this function."""
    mapping = map_run(run, basis, duration_ms=duration_ms, start_ns=start_ns, anchors=anchors, anchor_rule=anchor_rule)
    prefix = group_prefix(run_id)
    count = len(mapping["stimuli"])
    problem = cap_problem(count, existing_total or 0, existing_in_group if existing_total is not None else 0)
    if problem is None and not count:
        problem = {"code": "nothing_inside", "error": "No stimulus of this run falls inside the recording, so there is nothing to add."}
    needs = basis == BASIS_WALL
    items = [] if problem or (needs and confirmed is not True) else annotation_items(mapping, run_id, confirmed=confirmed)
    return {**mapping, "items": items, "count": count, "group": prefix, "needs_confirmation": needs, "confirmation_text": WALL_CLOCK_CONFIRMATION if needs else None,
            "confirmed": confirmed is True, "problem": problem}


# ---------------------------------------------------------------------------------------------------------------------------------
# the two CSV files
# ---------------------------------------------------------------------------------------------------------------------------------
BOM = "\ufeff"
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
LOG_CSV_HEADER = ("position", "step", "id", "kind", "group", "code", "planned_frames", "actual_frames",
                  "on_frame_no", "on_raf_perf_ms", "on_dom_perf_ms", "on_dom_wall_utc", "off_frame_no", "off_raf_perf_ms", "off_dom_perf_ms", "next_raf_perf_ms",
                  "span_raf_perf_ms", "actual_duration_ms", "action", "flags", "max_gap_ms", "hidden_ms", "video_missed_total")
LOG_CSV_TEXT_COLUMNS = ("id", "kind", "group", "on_dom_wall_utc", "action", "flags")      # only these are guarded against a spreadsheet formula
SIGNAL_CSV_HEADER = ("time_utc", "stimulus_code_pc_clock")


def _guard(text: str) -> str:
    """A spreadsheet reads a text cell that starts with = + - @ as a formula; a leading apostrophe keeps it text. Numbers are never passed through this."""
    return "'" + text if text[:1] in FORMULA_START else text


def _num_text(x) -> str:
    if x is None:
        return ""
    if isinstance(x, int):
        return str(x)
    text = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def log_csv(run) -> bytes:
    """The flat table of a run, one row per step that was logged (the stimuli and the two flashes), in the order they went on: UTF-8 with a BOM, CRLF, the header
    LOG_CSV_HEADER. `position` is the place among the stimuli (empty for a flash), `code` the 1-based place of the stimulus in the study. Text columns
    (LOG_CSV_TEXT_COLUMNS) are guarded against a spreadsheet formula; number columns are written as numbers and never guarded (a negative number stays a number).
    `on_dom_wall_utc` is the PC's wall clock read right after the change (whole milliseconds), not the eye-tracker's."""
    run = validate_run(run)
    items = {item["id"]: (i, item) for i, item in enumerate(run["header"]["study"]["items"])}
    offs = {e["step"]: e for e in run["events"] if e["type"] == "off"}
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(LOG_CSV_HEADER)
    position = 0
    for on in (e for e in run["events"] if e["type"] == "on"):
        off = offs.get(on["step"]) or {}
        flash = on["kind"] == "flash"
        index, item = (None, {}) if flash else items[on["id"]]
        end = off.get("raf_perf_ms")
        span = None if end is None else float(_exact(end) - _exact(on["raf_perf_ms"]))
        wall = "" if on.get("dom_wall_ns") is None else iso_utc(int(on["dom_wall_ns"]), 3)
        video = off.get("video") or {}
        w.writerow(["" if flash else position, on["step"], _guard(on["id"]), _guard(on["kind"]), _guard(item.get("group", "")), "" if flash else index + 1,
                    _num_text(on.get("planned_frames")), _num_text(off.get("actual_frames")), on["frame_no"], _num_text(on["raf_perf_ms"]), _num_text(on.get("dom_perf_ms")),
                    _guard(wall), _num_text(off.get("frame_no")), _num_text(end), _num_text(off.get("dom_perf_ms")), _num_text(off.get("next_raf_perf_ms")),
                    _num_text(span), _num_text(off.get("actual_duration_ms")), _guard(off.get("action") or ""), _guard(" ".join(off.get("flags", []))),
                    _num_text(off.get("max_gap_ms")), _num_text(off.get("hidden_ms")), _num_text(video.get("missed_total"))])
        position += 0 if flash else 1
    return (BOM + out.getvalue()).encode("utf-8")


def signal_csv(run) -> bytes:
    """The stimulus code as a signal for the signals importer (Alignment tab), on the PC's wall clock only (the column name says so): `time_utc,stimulus_code_pc_clock`,
    code 0 between stimuli and the 1-based place of the stimulus in the study while it is shown (a flash is not a stimulus: 0). The importer draws a LINE track and keeps
    one row per time, so each change is two rows: the old value SIGNAL_STEP_NS (1 microsecond) before the change and the new value at the change (a change at the same
    callback as the end of the one before replaces it; a step that would not be later than the row before is written alone). Raises StimulusError("no_clock_pairs")
    without a reading of the PC clock."""
    run = validate_run(run)
    offset = clock_offset(run_clock_pairs(run))["offset_ns"]
    stimuli, _ = _steps(run)
    steps: list[tuple[int, int]] = []
    for s in sorted(stimuli, key=lambda s: s["on"]["raf_perf_ms"]):
        end = _end_ms(s["off"])
        for t, value in ((_perf_ns(s["on"]["raf_perf_ms"]), s["index"] + 1), (None if end is None else _perf_ns(end), 0)):
            if t is None:
                continue
            if steps and steps[-1][0] == t:
                steps[-1] = (t, value)
            else:
                steps.append((t, value))
    rows: list[tuple[int, int]] = []
    previous = 0
    for t, value in steps:
        t += offset
        if not rows or t - SIGNAL_STEP_NS > rows[-1][0]:
            rows.append((t - SIGNAL_STEP_NS, previous))
        rows.append((t, value))
        previous = value
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(SIGNAL_CSV_HEADER)
    for t, value in rows:
        w.writerow([iso_utc(t, 9), value])
    return (BOM + out.getvalue()).encode("utf-8")
