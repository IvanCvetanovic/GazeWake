"""Face add-on, the pure core (Phase 9, planned release 0.13.0). OPTIONAL and OFF unless the owner switches it on (features.enabled("face")). EXPERIMENTAL: built and tested on
made-up numbers only; nothing here says that it works on a real recording.

What the add-on does: it turns a table of numbers that ANOTHER program wrote about a face recording (a CSV in the style of the action-unit tables of OpenFace, or the lines that
an engine program prints) into ordinary line tracks, one number for every 0.2 s step. GazeWake ships no engine, no model and no weights, and it never gives the scene video to
anybody. The numbers are estimates of facial movement made by a program. This file never says anything about the inner state of a person, never names a person and keeps no picture.

This file holds no file access of its own, no thread, no clock, no network and no way to start a program: everything takes its input as an argument. The one thing it may touch is a
file handle that the caller gives it (the fingerprint). Standard library only. Importing it makes nothing and prints nothing. The store, the folder reader, the runner, the routes and the
page are other files; they build on the names below, so the names, the shapes and the codes are the contract.

PUBLIC NAMES (all in __all__; the shapes are in each docstring)
  errors     FaceError(code) a ValueError with a fixed plain sentence and a status (CODES, SENTENCES, STATUS_OF_CODE), attribute `void` (the refusal ended a confirmation)
  limits     BIN_MS, MIN_CONFIDENCE, SCALE_TOLERANCE, MAX_BINS, MAX_TIME_S, MAX_COLUMNS, MAX_CSV_*, MAX_LINE_BYTES, MAX_OUTPUT_BYTES, MAX_INVALID_LINES, MAX_ROWS, ..., limits()
  manifest   validate_manifest(obj) -> ManifestCheck, Manifest, manifest_hash(), engine_id(), build_argv(), stamp_targets(), make_engine_stamp(), stamp_limit(), PLACEHOLDERS, LICENCE_CLASSES
  tracks     Column, make_column(), Binner, BinnedTrack, BinnedResult, result_to_json(), result_from_json(), SOURCE, GROUP, SHARE_ID, FACS_LABELS, FACS_REVIEWED
  readers    parse_face_csv(source, permit, ...) -> BinnedResult, JsonlReader(permit, ...) with feed(raw) -> Event and finish() -> BinnedResult, Event
  gate       CONFIRMATION_VERSION, CONFIRMATION_TEXT, LICENCE_STATEMENT, confirmation_info(), Fingerprint, EngineStamp, Binding, block_plan(), fingerprint(), fingerprint_of(),
             read_block(), check_reference(), check_utc(), confirmation_record(), parse_confirmation(), judge(), Gate (confirm, verdict, check, authorize, start, verify, void, end,
             revoke, counts), Permit, Verdict, require(), same_place(), scene_video_problem(), check_not_scene_video()
  words      CAVEATS, CAVEAT_IDS, caveats(), ESTIMATE_SENTENCE, EXPERIMENTAL_TEXT, STATES, STATE_TEXT, ... (the sentences that the page shows)

THE NUMBERS ONLY RULE. Of a table, only the columns whose NAME fits a short list of patterns are read: the time column (timestamp in seconds, t_ms in milliseconds), the column that
says whether a face was found, the column of confidence, and the columns called AU<nn>_r (the strength of an action unit, in the scale of the program) and AU<nn>_c (present or
not, 0 or 1). The kept columns are picked by their NUMBER in the header; every other cell of every line is never converted and never kept, and the names of the other columns are
never kept either: the notes only count them. A column that holds positions or directions of the face (outline points, gaze, head pose) is therefore never read. The tracks
carry GazeWake's own labels from the table of action units (FACS_LABELS, flagged for review by a person who knows the coding system), never a name that came with the file.

THE BINNER. A step is 200 ms and half open: a line at exactly 200 ms belongs to the second step. A line is USABLE when a face was found and its confidence is at least MIN_CONFIDENCE.
The value of a step is the mean of the values of its usable lines; a step without a usable line is NaN (a gap), never 0 and never filled in. One more track holds the share of lines
of each step that were usable (0.0 when a step has lines but none is usable, NaN when it has no line at all). Values are rounded to 3 decimals. A value that is not a number is a gap; a
value up to SCALE_TOLERANCE (2 % of the width of the scale) beyond an end of its scale is moved to that end; a value further out is a gap. Times are whole microseconds inside, so a time
such as 0.6 s is on a step edge.

THE GATE (the operator confirmation). GazeWake cannot check that anybody agreed to anything: the operator says so, GazeWake keeps the statement WITH THE RESULTS (the caller stores
the record that confirmation_record() builds). CONFIRMATION_TEXT is the server's text; it has a version and a test pins the text to that version. The record is bound to the
recording key, to the fingerprint of the face file (size, modification time in nanoseconds, ten sampled blocks of bytes) and, for a run of an engine program, to the hash of the
normalised manifest and to the size and modification time of EACH FILE OF THE PROGRAM that its command names (stamp_targets: the .exe, the script that {python} runs, libraries and files of
weights; make_engine_stamp). A command that names none of them binds the description only (stamp_limit says so). A swapped file, a changed manifest or program, and a withdrawal each VOID the confirmation for good:
the refusal (a FaceError with `void` true, or a Verdict with `void` true) tells the caller to delete the saved record and to take the tracks out of the session; presenting the old
file again does not bring the confirmation back (a new confirmation is needed). No table is read, parsed or decoded and no engine is started before a live Permit exists: every reader
calls require(permit) first (and every 256 lines after that), and the Gate counts its steps (Gate(hook=), Gate.counts()) so that a test can see it. A job that reads a file or runs a
program works out the binding again on the OPENED handle at its start (Gate.start) and once more before it keeps a result (Gate.verify): a file that was overwritten in place meanwhile voids
the confirmation and nothing is kept.

WHAT THE CALLER HAS TO DO (this file cannot): delete the saved record whenever a refusal or a Verdict says `void`, and take the face tracks out of the session; pass the saved record to
Gate.revoke(key, record) when the operator withdraws (the memory of voided records is per run of the program and holds at most MAX_VOIDED); never send record["key"] to the page; keep the
text of engine_stamp_text() beside the result (result_to_json does not hold it); show the words of a program's error line only through engine_message() and as plain text.

THE SCENE VIDEO. fingerprint() with a block reader works on any byte source (a file on disk or a member of an archive), and Fingerprint.same_content() compares size and blocks WITHOUT the
modification time, so a byte-identical copy of the scene video is found although its time differs. scene_video_problem() refuses an archive path, a zip file and a copy of any scene
video. Limit: a copy that was converted again (another size or format) is not found, and GazeWake cannot stop an engine program from reading other files.
"""
from __future__ import annotations

import array
import csv
import datetime
import hashlib
import itertools
import json
import math
import os
import re
import struct
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, NamedTuple

__all__ = [
    "FaceError", "CODES", "SENTENCES", "CSV_TIME_HEADER", "STATUS_OF_CODE", "FEATURE", "NS", "SHARE_COLUMN", "RESULT_VERSION", "MAX_VOIDED", "BIN_MS", "MIN_CONFIDENCE", "SCALE_TOLERANCE", "VALUE_DECIMALS", "MAX_BINS", "MAX_TIME_S", "MAX_COLUMNS",
    "MAX_CSV_BYTES", "MAX_CSV_COLUMNS", "MAX_CSV_LINE_CHARS", "MAX_LINE_BYTES", "MAX_OUTPUT_BYTES", "MAX_INVALID_LINES", "MAX_ROWS", "MAX_MESSAGE_CHARS", "MAX_RESULT_BYTES", "REQUIRE_EVERY",
    "MAX_MANIFEST_BYTES", "MAX_NAME_CHARS", "MAX_VERSION_CHARS", "MAX_LICENCE_CHARS", "MAX_COMMAND_ELEMENTS", "MAX_ARGUMENT_CHARS", "IDLE_S_MAX", "TIMEOUT_S_MAX", "IDLE_S_DEFAULT",
    "TIMEOUT_S_DEFAULT", "DEFAULT_SCALE", "PRESENCE_SCALE", "REFERENCE_MIN", "REFERENCE_MAX", "MAX_KEY_LENGTH", "MAX_RECORDS", "BLOCK_BYTES", "INTERIOR_BLOCKS", "MAX_FINGERPRINT_BYTES",
    "TIME_LIMIT_NS", "FACE_FOLDER", "CSV_SUFFIX", "VIDEO_SUFFIXES", "limits", "scale_bounds", "PLACEHOLDERS", "LICENCE_CLASSES", "KINDS", "Manifest", "ManifestCheck", "validate_manifest",
    "manifest_hash", "engine_id", "engine_stamp_text", "build_argv", "clean_text", "Column", "make_column", "SHARE_ID", "SOURCE", "GROUP", "FACS_LABELS", "FACS_REVIEWED", "FACS_REVIEW_NOTE",
    "TRACK_ID_RE", "Binner", "BinnedTrack", "BinnedResult", "result_to_json", "result_from_json", "parse_face_csv", "JsonlReader", "Event", "CONFIRMATION_VERSION", "CONFIRMATION_TEXT",
    "CONFIRMATION_SHA256", "LICENCE_STATEMENT", "DECLARED_TEXT", "confirmation_info", "Fingerprint", "EngineStamp", "Binding", "block_plan", "fingerprint", "fingerprint_of", "read_block",
    "check_reference", "check_utc", "confirmation_record", "parse_confirmation", "Confirmation", "record_ident", "judge", "Gate", "Permit", "Verdict", "require", "same_place",
    "scene_video_problem", "check_not_scene_video", "STAMP_EXTENSIONS", "STAMP_LIMIT_TEXT", "stamp_targets", "stamp_limit", "make_engine_stamp", "Caveat", "CAVEATS", "CAVEAT_IDS", "caveats", "ESTIMATE_SENTENCE", "EXPERIMENTAL_TEXT", "ENGINE_SAYS", "ENGINE_SILENT", "engine_message", "REFERENCE_HINT", "CANNOT_CHECK_TEXT", "NO_ENGINE_TEXT",
    "FINGERPRINT_NOTE", "SCENE_LIMIT_TEXT", "ENGINE_LIMIT_TEXT", "RELOAD_NOTE", "ALIGN_TEXT", "STATES", "STATE_TEXT", "session_note",
]

FEATURE = "face"                                           # the name that features.enabled() and routes.feature() use
NS = 1_000_000_000

# ---------------------------------------------------------------------------------------------------------------------------------
# limits
# ---------------------------------------------------------------------------------------------------------------------------------
BIN_MS = 200                                               # the step of every track
MIN_CONFIDENCE = 0.5                                       # a line with less confidence is not usable (exactly this much is)
SCALE_TOLERANCE = 0.02                                     # a value up to this share of the width of its scale beyond an end is moved to the end; further out it is a gap
VALUE_DECIMALS = 3
MAX_BINS = 200_000                                         # per series (11.1 hours of 200 ms steps)
MAX_TIME_S = MAX_BINS * BIN_MS // 1000                     # 40,000 s: a line at this time or later is not a line (it would need more steps than MAX_BINS)
MAX_COLUMNS = 40                                           # series that are kept (a table with more keeps the first ones; an engine that announces more is refused)
MAX_CSV_BYTES = 200 * 1024 * 1024                          # characters of a table that are read
MAX_CSV_COLUMNS = 2000                                     # cells of the header line
MAX_CSV_LINE_CHARS = 100_000
MAX_LINE_BYTES = 8192                                      # one line of an engine's output
MAX_OUTPUT_BYTES = 256 * 1024 * 1024                       # all lines of an engine's output
MAX_INVALID_LINES = 100                                    # lines that do not fit the format: one more than this and the reading is stopped
MAX_ROWS = 1_500_000                                       # lines of numbers
MAX_MESSAGE_CHARS = 200                                    # the words of an engine's error line
MAX_RESULT_BYTES = 40 * 1024 * 1024                        # what a saved result file may hold (the caller checks the size of the text; result_from_json checks the shape)
REQUIRE_EVERY = 256                                        # a reader asks for a live permit again after this many lines
MAX_MANIFEST_BYTES = 16 * 1024
MAX_NAME_CHARS, MAX_VERSION_CHARS, MAX_LICENCE_CHARS = 80, 40, 200
MAX_COMMAND_ELEMENTS, MAX_ARGUMENT_CHARS = 32, 260
IDLE_S_MAX, TIMEOUT_S_MAX = 600, 43200
IDLE_S_DEFAULT, TIMEOUT_S_DEFAULT = 180, 14400
DEFAULT_SCALE = (0.0, 5.0)                                 # the scale of the strength columns (_r) when nothing says otherwise
PRESENCE_SCALE = (0.0, 1.0)                                # the presence columns (_c) are 0 or 1; the mean of a step is the share of lines in which it was found
REFERENCE_MIN, REFERENCE_MAX = 3, 80
MAX_KEY_LENGTH = 100
MAX_RECORDS = 256                                          # confirmations kept in memory at once (the oldest is dropped)
MAX_VOIDED = 1024
BLOCK_BYTES = 4096
INTERIOR_BLOCKS = 8
MAX_FINGERPRINT_BYTES = (INTERIOR_BLOCKS + 2) * BLOCK_BYTES        # all that is read of a file before a confirmation
TIME_LIMIT_NS = 9_000_000_000_000_000_000
FACE_FOLDER = "face_camera"                                # the folder next to the recording's zip file where the face file is put
CSV_SUFFIX = ".csv"
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm")
assert MAX_TIME_S * 1000 == MAX_BINS * BIN_MS
_NAN = float("nan")
_MIN_SPACING_INTERVALS = 20                                # fewer intervals than this are not judged for a variable frame rate


def limits() -> dict:
    """The limits as the status of the add-on shows them (numbers only)."""
    return {"bin_ms": BIN_MS, "min_confidence": MIN_CONFIDENCE, "scale_tolerance": SCALE_TOLERANCE, "max_bins": MAX_BINS, "max_time_s": MAX_TIME_S, "max_columns": MAX_COLUMNS,
            "max_csv_bytes": MAX_CSV_BYTES, "max_csv_columns": MAX_CSV_COLUMNS, "max_line_bytes": MAX_LINE_BYTES, "max_output_bytes": MAX_OUTPUT_BYTES,
            "max_invalid_lines": MAX_INVALID_LINES, "max_rows": MAX_ROWS, "max_message_chars": MAX_MESSAGE_CHARS, "idle_s_max": IDLE_S_MAX, "timeout_s_max": TIMEOUT_S_MAX,
            "reference": {"min": REFERENCE_MIN, "max": REFERENCE_MAX}}


# ---------------------------------------------------------------------------------------------------------------------------------
# errors: fixed sentences, never the words of a file, an engine, a path or a key
# ---------------------------------------------------------------------------------------------------------------------------------
ESTIMATE_SENTENCE = "The results are estimates of facial movement, not feelings."     # the ONE sentence that the lint lets through (see tests/face_oracle.py)
CSV_TIME_HEADER = f"time_ms [start of each {BIN_MS / 1000:g} second step; each value is the mean of the usable frames of its step]"      # the first column of the numbers file: the time of a row is the START of its step
DECLARED_TEXT = "declared by whoever set it up"
SENTENCES: dict[str, str] = {
    # the gate
    "not_confirmed": "Please confirm first that the person in the recording has agreed. Until you do, GazeWake does not analyse the face file (it only looks at its size, date and a few small pieces of it, to tell it from other files).",
    "confirmation_voided": "The earlier confirmation was voided: the file or the program changed. Please confirm again.",
    "file_changed": "The face file is not the one that was confirmed (it was replaced or changed), so the confirmation no longer applies. Please look at the file again and confirm again.",
    "engine_file_missing": "A file that the description of the program names was not found in the folder of the program, so the program cannot be used.",
    "engine_changed": "The program is not the one that was confirmed (its description or its file changed), so the confirmation no longer applies. Please confirm again.",
    "confirmation_withdrawn": "The confirmation was withdrawn before the analysis was finished. Nothing was kept. Please confirm again.",
    "confirmation_version": "The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again.",
    "permit_used": "This analysis was started before. Please ask for a new one.",
    "record_invalid": "The saved confirmation could not be read, so it does not count. Please confirm again.",
    "request_invalid": "That request is not valid.",
    "reference_invalid": f"Please type a form or file number of {REFERENCE_MIN} to {REFERENCE_MAX} characters (letters, digits, spaces and - _ . / # :) with at least one digit. Never a name or an "
                         "email address. This is only a rough check: GazeWake cannot tell a number from a name.",
    "licence_unchecked": f"Please also confirm that the licence of this program, as {DECLARED_TEXT}, allows your use.",
    "scene_video": "This looks like the scene camera video of a recording. Face analysis is only for a separate face-camera file.",
    "zip_file": "This is a zip file or the file of a recording, not a face-camera file. Nothing was read.",
    "several_faces": "The file holds more than one face for the same moments, so GazeWake cannot tell which one belongs to the participant. Nothing was kept.",
    # the table and the engine's lines
    "no_header": "The file has no line of column names that GazeWake can read.",
    "csv_unreadable": "The file could not be read as a table of numbers.",
    "no_time_column": "The file has no column of time that GazeWake can use. It looks for a column called timestamp (in seconds) or t_ms (in milliseconds).",
    "no_columns": "No column of action-unit numbers was found. GazeWake reads columns called like AU12_r (the strength) or AU12_c (present or not).",
    "no_rows": "The file holds no line of numbers that GazeWake can use.",
    "time_constant": "The times in the file do not advance, so the numbers cannot be placed on a time line.",
    "file_too_large": "The file is bigger than GazeWake reads. Nothing was kept. For a table, write it again with only the columns of the action units (the AU columns) and the time.",
    "too_many_rows": "The file has more lines of numbers than GazeWake reads. Nothing was kept.",
    "too_many_columns": "The file has more columns than GazeWake reads. Nothing was kept.",
    "line_too_long": "A line is longer than GazeWake reads. Nothing was kept.",
    "output_too_big": "The program sent more than GazeWake accepts. Nothing was kept.",
    "too_many_invalid_lines": "Too many lines do not follow the agreed format. Nothing was kept.",
    "header_invalid": "The program's list of columns does not follow the agreed format. Nothing was kept.",
    "no_done": "The program stopped before it said that it was finished. Nothing was kept.",
    "engine_error": "The program reported an error. Nothing was kept.",
    "time_decreasing": "The times of the lines go backwards.",
    "time_out_of_range": "A time is outside what GazeWake accepts.",
    "result_invalid": "A saved result could not be read, so it was not used.",
    "start_invalid": "The start time is not a number that GazeWake can use.",
    "fps_invalid": "The frame rate is not a number between 1 and 240.",
    # the description of a program (why it is not usable)
    "manifest_invalid": "The description of the program is not a list of settings that GazeWake understands.",
    "manifest_unknown_key": "The description of the program holds a setting that GazeWake does not know.",
    "manifest_protocol": "The description of the program is for another version of the agreement between GazeWake and programs.",
    "name_invalid": f"The description of the program needs a name of 1 to {MAX_NAME_CHARS} characters and a version of 1 to {MAX_VERSION_CHARS} characters.",
    "licence_missing": f"The description of the program does not say what its licence is (1 to {MAX_LICENCE_CHARS} characters). A program without a licence is not used.",
    "licence_class_invalid": "The description of the program does not say which kind of licence it has (permissive, copyleft, research-only, commercial or unknown). The program is not used.",
    "kind_unsupported": "This program makes another kind of numbers than action units, which GazeWake does not accept in this version.",
    "output_unsupported": "This program writes a file instead of sending its numbers one line at a time, which GazeWake does not run. A table that another program wrote can be put in the face_camera folder.",
    "scale_invalid": "The scale of the program must be two finite numbers, the first smaller than the second.",
    "command_invalid": f"The command of the program must be a list of 1 to {MAX_COMMAND_ELEMENTS} pieces of text, each of 1 to {MAX_ARGUMENT_CHARS} characters without control characters.",
    "command_placeholder": "A piece of the command mixes text with a placeholder, or names a placeholder that does not exist. A piece is either plain text or exactly one placeholder.",
    "command_first": "The command must start with {python} or with the name of an .exe file in the folder of the program.",
    "command_extension": "The command may not start a script of the kind .bat, .cmd, .ps1 or .lnk.",
    "command_path": "A piece of the command points outside the folder of the program (an absolute path, a network path, a drive letter or two dots).",
    "command_video": "The command must hold exactly one {video}, the place where GazeWake puts the face file.",
    "placeholder_misplaced": "A placeholder is used in a place where it does not belong.",
    "idle_invalid": f"The time that the program may stay silent must be more than 0 and at most {IDLE_S_MAX} seconds.",
    "timeout_invalid": f"The time that the program may run must be more than 0 and at most {TIMEOUT_S_MAX} seconds.",
    "fps_hint_invalid": "The frame rate hint of the program must be a number between 1 and 240.",
}
CODES: tuple[str, ...] = tuple(SENTENCES)
# docs/INTERFACES.md section 9: 400 wrong as it stands, 409 a clash with the state, 412 a missing precondition, 413 too big; never 403 or 404.
STATUS_OF_CODE: dict[str, int] = {code: 400 for code in SENTENCES}
STATUS_OF_CODE.update({
    "not_confirmed": 412, "confirmation_voided": 412, "file_changed": 409, "engine_changed": 409, "confirmation_withdrawn": 409, "confirmation_version": 409, "permit_used": 409,
    "record_invalid": 412, "licence_unchecked": 412, "engine_file_missing": 409, "scene_video": 409, "zip_file": 409, "several_faces": 409, "file_too_large": 413, "too_many_rows": 413, "too_many_columns": 413,
    "line_too_long": 413, "output_too_big": 413, "no_done": 409, "engine_error": 409, "too_many_invalid_lines": 409, "header_invalid": 409, "result_invalid": 409,
})
for _code in ("no_header", "csv_unreadable", "no_time_column", "no_columns", "no_rows", "time_constant"):
    STATUS_OF_CODE[_code] = 400


class FaceError(ValueError):
    """A refusal with a fixed plain sentence (`str(e)`), a short code (`e.code`, one of CODES), the status a route answers it with (`e.status`: 400, 409, 412 or 413) and `e.void`
    (true when the refusal ended a confirmation: the caller deletes the saved record and takes the tracks out of the session). The sentence never repeats what the caller, a file or a
    program said."""

    def __init__(self, code: str, *, void: bool = False):
        super().__init__(SENTENCES[code])
        self.code = code
        self.status = STATUS_OF_CODE[code]
        self.void = bool(void)


def _is_number(x) -> bool:
    """A real number as the readers see it: exactly an int or a float (a bool, a text, a Decimal is not one)."""
    t = type(x)
    return t is int or t is float


_INT_LIMIT = 2 ** 63                                       # a whole number beyond this is no value, no time and no setting of any column (and is too big for a float: it is never converted)


def _finite(x) -> bool:
    """True for an int or a float that is a usable number; never raises. A float must be finite; an int must lie within +- 2 ** 63 (math.isfinite raises OverflowError for an int above about 1e308,
    and a line of a program may hold hundreds of digits)."""
    t = type(x)
    if t is float:
        return math.isfinite(x)
    return t is int and -_INT_LIMIT <= x <= _INT_LIMIT


def clean_text(text) -> str:
    """The text without control characters, format characters (also the ones that turn a text round), lone surrogates and line breaks; other white space becomes a single space; NFC.
    Not a number: an empty answer is possible."""
    if type(text) is not str:
        return ""
    out = []
    for ch in unicodedata.normalize("NFC", text):
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            continue
        out.append(" " if cat == "Zs" else ch)
    return " ".join("".join(out).split())


# ---------------------------------------------------------------------------------------------------------------------------------
# the description of a program (the manifest)
# ---------------------------------------------------------------------------------------------------------------------------------
PLACEHOLDERS = ("{python}", "{engine_dir}", "{video}", "{out_dir}")
LICENCE_CLASSES = ("permissive", "copyleft", "research-only", "commercial", "unknown")
KINDS = ("action_units",)
_BAD_EXTENSIONS = (".bat", ".cmd", ".ps1", ".lnk", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".scr", ".pif", ".com", ".msi", ".cpl")
_MANIFEST_KEYS = frozenset({"protocol", "name", "version", "licence", "licence_class", "kind", "scale", "output", "command", "idle_s", "timeout_s", "fps_hint"})
_DRIVE = re.compile(r"[A-Za-z]:")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class Manifest(NamedTuple):
    """A description of a program that passed validate_manifest(): every text is cleaned (clean_text) and within its length; `scale` is (lo, hi) of the strength columns; `command` a tuple
    of pieces (plain text or exactly one of PLACEHOLDERS); idle_s, timeout_s and fps_hint are floats (fps_hint may be None)."""
    name: str
    version: str
    licence: str
    licence_class: str
    kind: str
    scale: tuple
    output: str
    command: tuple
    idle_s: float
    timeout_s: float
    fps_hint: float | None

    def normalised(self) -> dict:
        """The manifest as the plain data that the hash is made from: what is used is what is hashed, and nothing else."""
        return {"protocol": 1, "name": self.name, "version": self.version, "licence": self.licence, "licence_class": self.licence_class, "kind": self.kind,
                "scale": [float(self.scale[0]), float(self.scale[1])], "output": self.output, "command": list(self.command), "idle_s": float(self.idle_s),
                "timeout_s": float(self.timeout_s), "fps_hint": None if self.fps_hint is None else float(self.fps_hint)}


class ManifestCheck(NamedTuple):
    """The verdict on a description: `usable`; `manifest` (a Manifest when usable, else None); `reasons` the (code, sentence) of every fault in a fixed order; `why_not` the first sentence
    (None when usable); `name`, `version`, `licence`, `licence_class` the cleaned values that were valid, for a list that shows an engine that is not usable (None otherwise)."""
    usable: bool
    manifest: Manifest | None
    reasons: tuple
    why_not: str | None
    name: str | None
    version: str | None
    licence: str | None
    licence_class: str | None


def engine_id(folder_name) -> str:
    """Eight hex characters of the SHA-256 of the folder name (UTF-8, lone surrogates kept as they are): what the page may use to name an engine, so the folder name never reaches it."""
    return hashlib.sha256(str(folder_name).encode("utf-8", "surrogatepass")).hexdigest()[:8]


def manifest_hash(manifest: Manifest) -> str:
    """The SHA-256 (64 hex) of the canonical form of the normalised manifest (sorted keys, ASCII JSON): a change of any setting that is used changes it."""
    return hashlib.sha256(json.dumps(manifest.normalised(), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()


def engine_stamp_text(manifest: Manifest) -> str:
    """The sentence that goes with every number of a run: the program, its version and its licence, with the class said to be 'declared by whoever set it up'."""
    return f"Made by the program {manifest.name} {manifest.version}, licence: {manifest.licence} ({manifest.licence_class}, {DECLARED_TEXT})."


def _text_field(obj: dict, key: str, limit: int, reasons: list, code: str):
    """The cleaned text of obj[key] or None (a fault is added once). The raw text may be at most four times the limit."""
    value = obj.get(key)
    if type(value) is not str or len(value) > 4 * limit:
        reasons.append(code)
        return None
    cleaned = clean_text(value)
    if not 1 <= len(cleaned) <= limit:
        reasons.append(code)
        return None
    return cleaned


def _path_problem(element: str) -> bool:
    """True for a piece of text that points outside the folder of the program: a drive letter, a network or absolute path, a stream name, a component of two dots."""
    if _DRIVE.match(element) or element.startswith(("\\", "/")):
        return True
    return any(part == ".." for part in re.split(r"[\\/]", element))


def _extension_problem(element: str) -> bool:
    base = element.rstrip(" .").lower()
    return base.endswith(_BAD_EXTENSIONS)


def _check_command(command) -> tuple[tuple | None, list]:
    """(the command as a tuple, the codes of its faults)."""
    faults: list[str] = []
    if type(command) is not list or not 1 <= len(command) <= MAX_COMMAND_ELEMENTS:
        return None, ["command_invalid"]
    if any(type(el) is not str or not 1 <= len(el) <= MAX_ARGUMENT_CHARS or _CONTROL.search(el) for el in command):
        return None, ["command_invalid"]
    videos = 0
    for index, el in enumerate(command):
        if "{" in el or "}" in el:
            if el not in PLACEHOLDERS:
                faults.append("command_placeholder")
            elif el == "{python}" and index != 0:
                faults.append("command_placeholder")
            elif index == 0 and el != "{python}":
                faults.append("command_first")
            elif el == "{out_dir}":
                faults.append("placeholder_misplaced")
            elif el == "{video}":
                videos += 1
            continue
        if _extension_problem(el):
            faults.append("command_extension")
        elif _path_problem(el):
            faults.append("command_path")
        elif ":" in el and index == 0:
            faults.append("command_path")
    first = command[0]
    if "{" not in first and "}" not in first and not _extension_problem(first) and not _path_problem(first) and ":" not in first:
        if not first.rstrip(" .").lower().endswith(".exe"):
            faults.append("command_first")
    if videos != 1:
        faults.append("command_video")
    return tuple(command), list(dict.fromkeys(faults))


def validate_manifest(obj) -> ManifestCheck:
    """Judge a description of a program (the object that loads from its engine.json). Pure: nothing is opened. Exact types and lengths (a number is an int or a float, never a bool; a
    text is a str), control characters are taken out of the texts, `licence` and `licence_class` are mandatory, `kind` must be action_units, `output` jsonl, `command` a list run without a shell:
    every piece is plain text without braces or exactly one placeholder; the first is {python} or the relative name of a .exe in the folder of the program (never a .bat, .cmd, .ps1, .lnk or
    a name that only ends like one after dots and spaces are dropped); {python} only first; exactly one {video}; no drive letter, absolute or network path, stream name or two dots; `scale`
    two finite numbers lo < hi; idle_s above 0 and at most IDLE_S_MAX; timeout_s above 0 and at most TIMEOUT_S_MAX; fps_hint between 1 and 240; no other key. Every fault is listed, in a
    fixed order, and the first is the reason shown."""
    if type(obj) is not dict:
        return _unusable(["manifest_invalid"], None, None, None, None)
    reasons: list[str] = []
    if any(type(k) is not str or k not in _MANIFEST_KEYS for k in obj):
        reasons.append("manifest_unknown_key")
    if type(obj.get("protocol")) is not int or obj.get("protocol") != 1:
        reasons.append("manifest_protocol")
    name = _text_field(obj, "name", MAX_NAME_CHARS, reasons, "name_invalid")
    version = _text_field(obj, "version", MAX_VERSION_CHARS, [], "name_invalid")
    if version is None and "name_invalid" not in reasons:
        reasons.append("name_invalid")
    licence = _text_field(obj, "licence", MAX_LICENCE_CHARS, reasons, "licence_missing")
    licence_class = obj.get("licence_class")
    if type(licence_class) is not str or licence_class not in LICENCE_CLASSES:
        reasons.append("licence_class_invalid")
        licence_class = None
    kind = obj.get("kind", "action_units")
    if type(kind) is not str or kind not in KINDS:
        reasons.append("kind_unsupported")
    output = obj.get("output", "jsonl")
    if type(output) is not str or output != "jsonl":
        reasons.append("output_unsupported")
    scale = obj.get("scale", list(DEFAULT_SCALE))
    if (type(scale) is not list or len(scale) != 2 or not all(_finite(x) and abs(x) <= 1e6 for x in scale) or not scale[0] < scale[1]):
        reasons.append("scale_invalid")
    command, faults = _check_command(obj.get("command"))
    reasons.extend(faults)
    idle = obj.get("idle_s", IDLE_S_DEFAULT)
    if not _finite(idle) or not 0 < idle <= IDLE_S_MAX:
        reasons.append("idle_invalid")
    timeout = obj.get("timeout_s", TIMEOUT_S_DEFAULT)
    if not _finite(timeout) or not 0 < timeout <= TIMEOUT_S_MAX:
        reasons.append("timeout_invalid")
    fps = obj.get("fps_hint")
    if fps is not None and (not _finite(fps) or not 1 <= fps <= 240):
        reasons.append("fps_hint_invalid")
    reasons = list(dict.fromkeys(reasons))
    if reasons:
        return _unusable(reasons, name, version, licence, licence_class)
    manifest = Manifest(name, version, licence, licence_class, kind, (float(scale[0]), float(scale[1])), output, command, float(idle), float(timeout), None if fps is None else float(fps))
    return ManifestCheck(True, manifest, (), None, name, version, licence, licence_class)


def _unusable(codes, name, version, licence, licence_class) -> ManifestCheck:
    reasons = tuple((c, SENTENCES[c]) for c in codes)
    return ManifestCheck(False, None, reasons, reasons[0][1], name, version, licence, licence_class)


STAMP_EXTENSIONS = (".exe", ".py", ".pyw", ".pyz", ".pyd", ".dll", ".onnx", ".pt", ".pth", ".tflite", ".task", ".pb", ".h5", ".ckpt", ".safetensors")
STAMP_LIMIT_TEXT = ("The command does not name a file of the program, so a change of the program itself may go undetected; only its description is bound to the confirmation.")


def stamp_targets(manifest: Manifest) -> tuple:
    """The files of the program that a confirmation is bound to, as the command writes them (relative to the folder of the program; the runner opens each one, takes its size and time with
    os.fstat of the OPENED handle and gives the pairs to make_engine_stamp in this order): every plain piece of the command (never a placeholder, never a piece that starts with a hyphen) whose
    name, after dots and spaces at its end are dropped, ends in one of STAMP_EXTENSIONS: the program (.exe), the script that {python} runs (.py), libraries and files of weights. Each name once.
    Not the interpreter that {python} stands for. A command that names no such file gives (): see stamp_limit()."""
    out = []
    for el in manifest.command:
        if el in PLACEHOLDERS or "{" in el or "}" in el or el.startswith("-"):
            continue
        if el.rstrip(" .").lower().endswith(STAMP_EXTENSIONS) and el not in out:
            out.append(el)
    return tuple(out)


def stamp_limit(manifest: Manifest) -> str | None:
    """STAMP_LIMIT_TEXT when the command names no file of the program (a change of the program itself cannot then be noticed, only a change of its description), else None."""
    return None if stamp_targets(manifest) else STAMP_LIMIT_TEXT


def make_engine_stamp(manifest: Manifest, infos) -> EngineStamp:
    """The EngineStamp of a program: `infos` has one (size, mtime_ns) pair of whole numbers for every file of stamp_targets(manifest), in that order. exe_size is the sum of the sizes, exe_mtime_ns the
    latest time (0 when there is no file), `files` the SHA-256 of the list of pairs: a change of one file, also one that keeps the sum and the latest time, changes it. Raises request_invalid."""
    if not isinstance(manifest, Manifest):
        raise FaceError("request_invalid")
    targets = stamp_targets(manifest)
    ok = type(infos) in (list, tuple) and len(infos) == len(targets) and all(type(i) in (list, tuple) and len(i) == 2 and all(type(x) is int for x in i) and i[0] >= 0 and abs(i[1]) < _INT_LIMIT for i in infos)
    if not ok:
        raise FaceError("request_invalid")
    pairs = [[i[0], i[1]] for i in infos]
    files = hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode("ascii")).hexdigest()
    return EngineStamp(manifest_hash(manifest), sum(i[0] for i in infos), max((i[1] for i in infos), default=0), manifest.licence_class, files)


def build_argv(manifest: Manifest, *, python: str, engine_dir: str, video: str) -> list:
    """The argument list to run: every piece that is exactly a placeholder is replaced by the text given (python, engine_dir or video), every other piece is used as it stands; a first piece
    that names a .exe is placed inside `engine_dir`. Nothing is run and nothing is looked at. The command is judged again as validate_manifest judges it (a Manifest can be made by hand or with
    _replace): the first fault is raised (command_invalid, command_placeholder, command_first, command_extension, command_path, command_video, placeholder_misplaced). The three texts must be
    plain texts without control characters (command_placeholder); {out_dir} is never given a text."""
    if not isinstance(manifest, Manifest):
        raise FaceError("request_invalid")
    faults = _check_command(list(manifest.command) if type(manifest.command) in (list, tuple) else None)[1]
    if faults:
        raise FaceError(faults[0])
    values = {"{python}": python, "{engine_dir}": engine_dir, "{video}": video}
    if type(engine_dir) is not str or not engine_dir or _CONTROL.search(engine_dir):
        raise FaceError("command_placeholder")
    argv = []
    for index, el in enumerate(manifest.command):
        if el in PLACEHOLDERS:
            if el not in values or type(values[el]) is not str or not values[el] or _CONTROL.search(values[el]):
                raise FaceError("command_placeholder")
            argv.append(values[el])
        elif index == 0:
            argv.append(os.path.join(engine_dir, el))
        else:
            argv.append(el)
    return argv


# ---------------------------------------------------------------------------------------------------------------------------------
# the words: the table of action units, caveats and the sentences of the page
# ---------------------------------------------------------------------------------------------------------------------------------
SOURCE = "face camera"                                     # the Track.source: not an eye clock, shifted in the Alignment tab
GROUP = "Face camera (estimated)"
SHARE_ID = "face_usable_est"
TRACK_ID_RE = re.compile(r"face_au(\d{2})_([rc])_est|face_usable_est")
FACS_REVIEWED = False
FACS_REVIEW_NOTE = ("The names of the action units were entered from memory of the Facial Action Coding System. A person who knows that system has to check them against the manual "
                    "before anyone relies on them.")
FACS_LABELS: Mapping[int, str] = {
    1: "inner brow raiser", 2: "outer brow raiser", 4: "brow lowerer", 5: "upper lid raiser", 6: "cheek raiser", 7: "lid tightener", 9: "nose wrinkler", 10: "upper lip raiser",
    11: "nasolabial deepener", 12: "lip corner puller", 13: "sharp lip puller", 14: "dimpler", 15: "lip corner depressor", 16: "lower lip depressor", 17: "chin raiser",
    18: "lip pucker", 20: "lip stretcher", 22: "lip funneler", 23: "lip tightener", 24: "lip pressor", 25: "lips part", 26: "jaw drop", 27: "mouth stretch", 28: "lip suck",
    41: "lid droop", 42: "slit", 43: "eyes closed", 44: "squint", 45: "blink", 46: "wink"}

ALIGN_TEXT = ("The face camera has its own clock. GazeWake placed its start at the start of the recording, but the real difference is not known. Shift it in the Alignment tab only if you "
              "know a moment that is visible in both.")


class Caveat(NamedTuple):
    id: str
    text: str


CAVEATS: tuple[Caveat, ...] = (
    Caveat("movement_only", ESTIMATE_SENTENCE + " A person's inner state is often not shown on the face, and the same movement can go with very different ones."),
    Caveat("estimates", "A computer program estimated these numbers from video. They are guesses about facial movement, not measurements of muscles, and different programs give different "
                        "numbers for the same video. Values are 200 ms averages, so a very short movement may be lost."),
    Caveat("unchecked_here", "Nobody has checked this program against people who rate faces by hand, on recordings like yours. Treat the lines as a first look at the data, not as a finding."),
    Caveat("conditions", "The estimates may be worse when the head turns or moves, when glasses, a hand, hair, a mask or shadows cover the face, in strong sun or low light, with a small or "
                         "blurry picture, and for some faces more than for others."),
    Caveat("scale", "Each number has the scale of the program that made it (for example 0 to 5 for a strength, or 0 or 1 for present or not). Do not compare numbers between programs or "
                    "between people. A face at rest may already score above zero."),
    Caveat("gaps", "A gap in a line is a moment with no usable value: no face was found, the program was less than half sure of it (a limit that GazeWake chose: 0.5), no frame fell into "
                   "the step, or a value could not be used. A still face is not the same as a gap, and gaps are not filled in."),
    Caveat("clock", ALIGN_TEXT),
    Caveat("privacy", "A face recording and the numbers made from it are personal data. The recording may also contain other people's faces. Keep both with the study's data and share them "
                      "only as far as the person agreed."),
)
CAVEAT_IDS: tuple[str, ...] = tuple(c.id for c in CAVEATS)


def caveats() -> list:
    """The eight caveats as the page shows them: [{"id", "text"}] in a fixed order. They travel with the data and are not collapsible."""
    return [{"id": c.id, "text": c.text} for c in CAVEATS]


EXPERIMENTAL_TEXT = "Experimental: not validated on real recordings."
ENGINE_SAYS = "The program says: "
ENGINE_SILENT = "The program reported an error without saying what it was."
CANNOT_CHECK_TEXT = "GazeWake cannot check that anybody agreed to anything. It only keeps the confirmation of the person who operates it."
REFERENCE_HINT = "Type a form or file number, never a name or an email address. This is only a rough check: GazeWake cannot tell a number from a name."
NO_ENGINE_TEXT = ("GazeWake includes no program that makes estimates of facial movement. A table of numbers that another program wrote can be put in a folder called face_camera, next "
                  "to the recording's zip file.")
FINGERPRINT_NOTE = ("GazeWake notes the size of the face file, the time it was last changed and ten small pieces of its bytes, taken from its start, its middle and its end. A change "
                    "elsewhere in the file that keeps the size and the time is not detected.")
SCENE_LIMIT_TEXT = ("GazeWake refuses a file that is a copy of the scene video of a recording, also under another name. A copy that was converted again to another size or format is not "
                    "detected.")
ENGINE_LIMIT_TEXT = ("GazeWake never gives the scene video to a program. It starts a program as a separate program and cannot stop it from reading other files or from using the "
                     "network.")
RELOAD_NOTE = ("The lines of the face camera appear in the list of signals, under Face camera (estimated), after the page is reloaded. They are not ticked at first.")
STATES: tuple[str, ...] = ("no_file", "several_files", "refused", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled")
STATE_TEXT: dict[str, str] = {
    "no_file": "No face file was found. Put a table of numbers that another program wrote about the face recording in a folder called face_camera, next to the recording's zip file.",
    "several_files": "More than one file was found in the folder called face_camera. Keep only one.",
    "refused": SENTENCES["scene_video"],
    "unreadable": "The face file could not be read.",
    "needs_confirmation": "Please read the confirmation and confirm before anything is read.",
    "ready": "The file is confirmed. You can read it now.",
    "running": "The numbers are being read.",
    "done": "The numbers are read and saved on this PC. They are estimates.",
    "failed": "The numbers could not be read. Nothing was kept.",
    "cancelled": "The reading was stopped. Nothing was kept.",
}


def engine_message(text) -> str:
    """What the page shows of the words of a program's error line (Event.value of kind 'error', or JsonlReader.error_text): ENGINE_SAYS and then the words, cleaned of control and format characters and
    cut to MAX_MESSAGE_CHARS; ENGINE_SILENT when nothing is left. Plain text for textContent, never markup."""
    words = clean_text(text)[:MAX_MESSAGE_CHARS].strip()
    return ENGINE_SAYS + words if words else ENGINE_SILENT


def session_note(given_utc: str, engine_text: str | None = None) -> str:
    """The note that the session shows while face tracks are attached (the caller adds it with the tracks and takes it away with them): plain sentences, the date of the confirmation, no
    reference and no name. `engine_text` (engine_stamp_text) is added when a program made the numbers."""
    when = check_utc(given_utc)
    text = (f"Face analysis was switched on for a separate face recording. The operator confirmed on {when[:10]} that the person agreed; the confirmation is saved on this PC with the "
            f"results. {ESTIMATE_SENTENCE}")
    return text if engine_text is None else text + " " + clean_text(engine_text)


def confirmation_info(licence_class: str | None = None) -> dict:
    """What the page shows of the confirmation: {"version", "text", "licence_statement" (the extra sentence for a program whose licence class is not permissive, else None), "cannot_check",
    "reference_hint", "fingerprint_note", "experimental"}. A licence_class that is not one of LICENCE_CLASSES counts as 'unknown'."""
    needs = licence_class is not None and licence_class != "permissive"
    return {"version": CONFIRMATION_VERSION, "text": CONFIRMATION_TEXT, "licence_statement": LICENCE_STATEMENT if needs else None, "cannot_check": CANNOT_CHECK_TEXT,
            "reference_hint": REFERENCE_HINT, "fingerprint_note": FINGERPRINT_NOTE, "experimental": EXPERIMENTAL_TEXT}


# ---------------------------------------------------------------------------------------------------------------------------------
# one column of numbers
# ---------------------------------------------------------------------------------------------------------------------------------
class Column(NamedTuple):
    """One series that a reader keeps: its `id` (also the label of the column in a file), `kind` ('intensity', 'presence' or 'share'), the number of the action unit (`au`, None for the share),
    GazeWake's own `label`, `unit`, `header` (id and unit), `description` (hedged), and the scale [lo, hi] of the values."""
    id: str
    kind: str
    au: int | None
    label: str
    unit: str
    header: str
    description: str
    lo: float
    hi: float


def _au_name(au: int) -> str:
    name = FACS_LABELS.get(au)
    return f"AU{au:02d}" + (f" {name}" if name else "")


def make_column(au: int, suffix: str, scale=DEFAULT_SCALE) -> Column:
    """The Column of action unit `au` (1 to 46) and `suffix` 'r' (strength, on `scale`) or 'c' (present or not, 0 to 1). Ids are face_au<nn>_<r|c>_est; labels, units and headers say 'estimated'."""
    if type(au) is not int or not 1 <= au <= 46 or suffix not in ("r", "c"):
        raise FaceError("request_invalid")
    ident = f"face_au{au:02d}_{suffix}_est"
    if suffix == "r":
        if type(scale) not in (tuple, list) or len(scale) != 2 or not all(_finite(x) and abs(x) <= 1e6 for x in scale) or not scale[0] < scale[1]:
            raise FaceError("scale_invalid")
        lo, hi = float(scale[0]), float(scale[1])
        unit = f"estimated strength (scale {lo:g} to {hi:g})"
        label = f"{_au_name(au)} (estimated strength)"
        description = (f"An estimate, made by a program from video, of how strongly {_au_name(au)} may be showing, on the scale of that program ({lo:g} to {hi:g}). It is a guess about "
                       "facial movement, not a measurement of a muscle.")
        kind = "intensity"
    else:
        lo, hi = PRESENCE_SCALE
        unit = "estimated presence (share of frames from 0 to 1)"
        label = f"{_au_name(au)} (estimated presence)"
        description = (f"An estimate, made by a program from video, of whether {_au_name(au)} may be present. The value of a 200 ms step is the share of its usable frames in which the "
                       "program found it, from 0 to 1.")
        kind = "presence"
    return Column(ident, kind, au, label, unit, f"{ident} [{unit}]", description, lo, hi)


_SHARE_UNIT = "share of frames (0 to 1)"
SHARE_COLUMN = Column(SHARE_ID, "share", None, "Frames with a usable face (share, estimated)", _SHARE_UNIT, f"{SHARE_ID} [{_SHARE_UNIT}]",
                      "The share of the frames of each 200 ms step in which the program found a face and was at least half sure of it (a limit that GazeWake chose: a confidence of 0.5 or more), from 0 to 1. A step without any frame is a gap.", 0.0, 1.0)


def scale_bounds(lo, hi) -> tuple[float, float]:
    """The ends beyond which a value is a gap: SCALE_TOLERANCE (2 %) of the width of the scale on either side of [lo, hi]."""
    span = hi - lo
    tol = SCALE_TOLERANCE * span
    return lo - tol, hi + tol


# ---------------------------------------------------------------------------------------------------------------------------------
# the binner
# ---------------------------------------------------------------------------------------------------------------------------------
class BinnedTrack(NamedTuple):
    """One finished line: the Column's fields, `times_ns` (the start of each step in whole nanoseconds, the SAME array in every track of a result) and `values` (an array of 'd', NaN = a gap),
    both of the same length; `numbers` the count of steps that have a number."""
    id: str
    kind: str
    au: int | None
    label: str
    unit: str
    header: str
    description: str
    lo: float
    hi: float
    times_ns: array.array
    values: array.array
    numbers: int


class BinnedResult(NamedTuple):
    """What a reader returns. `bin_ms`, `start_ns` (added to every time), `first_bin` (the index of the first step, None when there is no line), `times_ns` (array 'q'), `tracks` (the
    BinnedTrack of every column, then the share of usable frames last), `rows` (lines used), `rows_usable`, `stats` (a dict of counts), `notes` (plain sentences, counts only).
    t_ms() gives the times in milliseconds since the start of the face video as an array of 'd'."""
    bin_ms: int
    start_ns: int
    first_bin: int | None
    times_ns: array.array
    tracks: tuple
    rows: int
    rows_usable: int
    stats: Mapping[str, int]
    notes: tuple

    def t_ms(self) -> array.array:
        return array.array("d", (t / 1e6 for t in self.times_ns))


def _flag(found):
    t = type(found)
    if t is bool:
        return found
    if t is int and found in (0, 1):
        return bool(found)
    if found is None:
        return None
    raise FaceError("request_invalid")


def _confidence(c):
    """A confidence as the readers use it: None for anything that is not a finite number from -2 % to 102 % (moved into 0 to 1 inside that range)."""
    if c is None or not _finite(c):
        return None
    if c < -SCALE_TOLERANCE or c > 1 + SCALE_TOLERANCE:
        return None
    return min(max(float(c), 0.0), 1.0)


class Binner:
    """Streams lines into 200 ms steps with O(columns) memory apart from the finished arrays. add(t_us, found, confidence, values) takes the time in whole microseconds (0 to just below
    MAX_BINS steps; it may repeat but never go back), `found` (True, False, 1, 0 or None), `confidence` (a number or None) and one value per column (a number or None, in the order of
    `columns`). finish() returns the BinnedResult. Notes and counts that a reader works out are given to finish()."""

    def __init__(self, columns, *, bin_ms: int = BIN_MS, min_confidence: float = MIN_CONFIDENCE, start_ns: int = 0):
        columns = tuple(columns)
        if (not all(isinstance(c, Column) for c in columns) or len(columns) > MAX_COLUMNS or len({c.id for c in columns}) != len(columns) or any(c.kind == "share" for c in columns)):
            raise FaceError("request_invalid")
        if type(bin_ms) is not int or not 10 <= bin_ms <= 60_000 or not _is_number(min_confidence) or not 0 <= min_confidence <= 1:
            raise FaceError("request_invalid")
        if type(start_ns) is not int or not 0 <= start_ns < TIME_LIMIT_NS:
            raise FaceError("start_invalid")
        self.columns = columns
        self._n = len(columns)
        self._bin_us = bin_ms * 1000
        self._bin_ms = bin_ms
        self._max_us = MAX_BINS * self._bin_us
        self._min_conf = float(min_confidence)
        self._start_ns = start_ns
        self._bounds = [scale_bounds(c.lo, c.hi) for c in columns]
        self._ends = [(c.lo, c.hi) for c in columns]
        self._first: int | None = None
        self._cur: int | None = None
        self._last_us: int | None = None
        self._sum = [0.0] * self._n
        self._cnt = [0] * self._n
        self._rows_bin = 0
        self._usable_bin = 0
        self._out = [array.array("d") for _ in columns]
        self._share = array.array("d")
        self.rows = 0
        self.rows_usable = 0
        self.duplicate_times = 0
        self.gaps_nonfinite = 0
        self.gaps_range = 0
        self.confidence_bad = 0
        self.found_bad = 0                                      # lines whose "was a face found" is not known (an unreadable cell of a table)
        self._spacing = _Spacing()
        self._finished = False

    def accepts(self, t_us) -> bool:
        """True when add() would take a line at this time: a whole number of microseconds from 0 to just below the limit and not earlier than the line before."""
        return type(t_us) is int and 0 <= t_us < self._max_us and (self._last_us is None or t_us >= self._last_us)

    def add(self, t_us, found, confidence, values) -> None:
        if self._finished:
            raise FaceError("request_invalid")
        if type(t_us) is not int or not 0 <= t_us < self._max_us:
            raise FaceError("time_out_of_range")
        if self._last_us is not None and t_us < self._last_us:
            raise FaceError("time_decreasing")
        if len(values) != self._n:
            raise FaceError("request_invalid")
        found = _flag(found)
        if found is None:
            self.found_bad += 1
        conf = _confidence(confidence)
        if confidence is not None and conf is None:
            self.confidence_bad += 1
        k = t_us // self._bin_us
        if self._cur is None:
            self._cur = self._first = k
        elif k != self._cur:
            self._advance(k)
        if self._last_us is not None and t_us == self._last_us:
            self.duplicate_times += 1
        self._spacing.add(t_us)
        self._last_us = t_us
        self.rows += 1
        self._rows_bin += 1
        if not (found is True and conf is not None and conf >= self._min_conf):
            return
        self.rows_usable += 1
        self._usable_bin += 1
        for i in range(self._n):
            x = values[i]
            if x is None or not _finite(x):
                self.gaps_nonfinite += 1
                continue
            lo_ok, hi_ok = self._bounds[i]
            if x < lo_ok or x > hi_ok:
                self.gaps_range += 1
                continue
            lo, hi = self._ends[i]
            self._sum[i] += min(max(float(x), lo), hi)
            self._cnt[i] += 1

    def _flush(self) -> None:
        for i in range(self._n):
            c = self._cnt[i]
            lo, hi = self._ends[i]
            self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else _NAN)          # (clamped AFTER the rounding: an end with more than 3 decimals must not be passed by the rounding)
            self._sum[i] = 0.0
            self._cnt[i] = 0
        rows = self._rows_bin
        self._share.append(round(self._usable_bin / rows, VALUE_DECIMALS) + 0.0 if rows else _NAN)
        self._rows_bin = self._usable_bin = 0

    def _advance(self, k: int) -> None:
        self._flush()
        for _ in range(k - self._cur - 1):
            for out in self._out:
                out.append(_NAN)
            self._share.append(_NAN)
        self._cur = k

    @property
    def variable_spacing(self) -> bool:
        return self._spacing.variable()

    @property
    def spacing_intervals(self) -> int:
        """How many gaps of at least a millisecond between two lines were seen (0 when every line has the same time)."""
        return self._spacing._n

    def finish(self, notes=(), stats: Mapping[str, int] | None = None) -> BinnedResult:
        """Close the last step and return the result. `notes` (sentences) and `stats` (counts) of the reader are added to those of the binner."""
        if self._finished:
            raise FaceError("request_invalid")
        self._finished = True
        if self._cur is not None:
            self._flush()
        n = len(self._share)
        bin_ns = self._bin_ms * 1_000_000
        first = self._first
        times = array.array("q", (self._start_ns + (first + i) * bin_ns for i in range(n))) if first is not None else array.array("q")
        tracks = []
        for column, values in (*zip(self.columns, self._out), (SHARE_COLUMN, self._share)):
            numbers = sum(1 for v in values if v == v)
            tracks.append(BinnedTrack(column.id, column.kind, column.au, column.label, column.unit, column.header, column.description, column.lo, column.hi, times, values, numbers))
        all_stats = {"rows": self.rows, "rows_usable": self.rows_usable, "rows_unusable": self.rows - self.rows_usable, "gaps_nonfinite": self.gaps_nonfinite,
                     "gaps_range": self.gaps_range, "confidence_bad": self.confidence_bad, "found_bad": self.found_bad, "duplicate_times": self.duplicate_times, "steps": n}
        all_stats.update(stats or {})
        out_notes = list(notes)
        if self.confidence_bad:
            out_notes.append(f"{_plural(self.confidence_bad, 'confidence value', 'confidence values')} could not be used; the frames count as not found.")
        if self.found_bad:
            out_notes.append(f"{_plural(self.found_bad, 'cell', 'cells')} of the column that says whether a face was found could not be read; those lines count as not found.")
        gaps = self.gaps_nonfinite + self.gaps_range
        if gaps:
            out_notes.append(f"{_plural(gaps, 'value', 'values')} could not be used (not a number, or outside the scale of the program) and {'was' if gaps == 1 else 'were'} left as "
                             f"{'a gap' if gaps == 1 else 'gaps'}.")
        if self.duplicate_times:
            n = self.duplicate_times
            out_notes.append(f"{_plural(n, 'line has', 'lines have')} the same time as the line before and {'is' if n == 1 else 'are'} averaged into the same step.")
        if self.variable_spacing:
            out_notes.append("The time between frames is not constant (the video may have a variable frame rate). The steps of 0.2 seconds then hold different numbers of frames.")
        steps = len(self._share)
        if steps >= 10 and sum(1 for v in self._share if v != v) * 2 > steps:
            out_notes.append("More than half of the 0.2 second steps hold no line at all: the lines come less often than that, or the unit of the times was read wrongly. Those steps are gaps; "
                             "they do not mean that no face was found.")
        if self.rows and not self.rows_usable:
            out_notes.append("No frame had a usable face. All lines are gaps.")
        elif self.rows and any(t.numbers == 0 for t in tracks[:-1]):
            empty = sum(1 for t in tracks[:-1] if t.numbers == 0)
            out_notes.append(f"{_plural(empty, 'column has', 'columns have')} no number at all and {'is a gap' if empty == 1 else 'are gaps'} all through.")
        return BinnedResult(self._bin_ms, self._start_ns, first, times, tuple(tracks), self.rows, self.rows_usable, all_stats, tuple(out_notes))


class _Spacing:
    """The times between lines, counted per whole millisecond (at most 256 different values are told apart), to tell a steady frame rate from a variable one."""

    def __init__(self):
        self._last: int | None = None
        self._hist: dict[int, int] = {}
        self._other = 0
        self._n = 0

    def add(self, t_us: int) -> None:
        last, self._last = self._last, t_us
        if last is None or t_us <= last:
            return
        d = round((t_us - last) / 1000)
        if d <= 0:
            return
        self._n += 1
        if d in self._hist or len(self._hist) < 256:
            self._hist[d] = self._hist.get(d, 0) + 1
        else:
            self._other += 1

    def variable(self) -> bool:
        if self._n < _MIN_SPACING_INTERVALS or not self._hist:
            return False
        seen, median = 0, None
        for d in sorted(self._hist):
            seen += self._hist[d]
            if seen * 2 >= self._n - self._other:
                median = d
                break
        if median is None:
            return False
        slack = max(2, 0.2 * median)
        off = self._other + sum(count for d, count in self._hist.items() if abs(d - median) > slack)
        return off * 10 > self._n


# ---------------------------------------------------------------------------------------------------------------------------------
# a saved result (strictly read back)
# ---------------------------------------------------------------------------------------------------------------------------------
RESULT_VERSION = 1
_RESULT_KEYS = frozenset({"version", "bin_ms", "start_ns", "first_bin", "n", "scales", "series", "rows", "rows_usable", "notes"})


def result_to_json(result: BinnedResult) -> dict:
    """The result as plain JSON data: {"version", "bin_ms", "start_ns", "first_bin", "n", "scales": {id: [lo, hi]}, "series": {id: [number or null]}, "rows", "rows_usable", "notes": [text]}.
    A gap is null; the numbers are the 3-decimal values of the binner. Labels, units and texts are NOT stored: result_from_json() makes them again from the ids."""
    return {"version": RESULT_VERSION, "bin_ms": result.bin_ms, "start_ns": result.start_ns, "first_bin": result.first_bin, "n": len(result.times_ns),
            "scales": {t.id: [t.lo, t.hi] for t in result.tracks}, "series": {t.id: [None if v != v else v for v in t.values] for t in result.tracks},
            "rows": result.rows, "rows_usable": result.rows_usable, "notes": list(result.notes)}


def _bad_result():
    return FaceError("result_invalid")


def result_from_json(obj) -> BinnedResult:
    """The strict reading of result_to_json(): exact keys and types, every id one of ours, every value finite and inside its scale or null, equal lengths, at most MAX_COLUMNS + 1 series and
    MAX_BINS steps. Texts are made again from the ids (a saved file cannot bring words of its own). Raises FaceError result_invalid, with no word of the file in it."""
    try:
        return _result_from_json(obj)
    except Exception:                                                                              # noqa: BLE001 - whatever a damaged file does, the answer is the same sentence
        raise _bad_result() from None


def _result_from_json(obj) -> BinnedResult:
    if type(obj) is not dict or set(obj) != _RESULT_KEYS or type(obj["version"]) is not int or obj["version"] != RESULT_VERSION:
        raise _bad_result()
    bin_ms, start_ns, first, n = obj["bin_ms"], obj["start_ns"], obj["first_bin"], obj["n"]
    if type(bin_ms) is not int or not 10 <= bin_ms <= 60_000 or type(start_ns) is not int or not 0 <= start_ns < TIME_LIMIT_NS or type(n) is not int or not 0 <= n <= MAX_BINS:
        raise _bad_result()
    if (first is None) != (n == 0) or (first is not None and (type(first) is not int or not 0 <= first < MAX_BINS)):
        raise _bad_result()
    if first is not None and first + n > MAX_BINS:
        raise _bad_result()
    scales, series = obj["scales"], obj["series"]
    if type(scales) is not dict or type(series) is not dict or set(scales) != set(series) or not 1 <= len(series) <= MAX_COLUMNS + 1 or SHARE_ID not in series:
        raise _bad_result()
    rows, usable, notes = obj["rows"], obj["rows_usable"], obj["notes"]
    if (type(rows) is not int or type(usable) is not int or not 0 <= usable <= rows <= MAX_ROWS or type(notes) is not list or len(notes) > 64
            or any(type(t) is not str or len(t) > 400 or clean_text(t) != t for t in notes)):
        raise _bad_result()
    bin_ns = bin_ms * 1_000_000
    times = array.array("q", (start_ns + (first + i) * bin_ns for i in range(n))) if n else array.array("q")
    tracks = []
    for ident in series:
        m = TRACK_ID_RE.fullmatch(ident) if type(ident) is str else None
        values, scale = series[ident], scales[ident]
        if m is None or type(values) is not list or len(values) != n or type(scale) is not list or len(scale) != 2:
            raise _bad_result()
        if ident == SHARE_ID:
            column = SHARE_COLUMN
            if scale != [0.0, 1.0] and scale != [0, 1]:
                raise _bad_result()
        else:
            au, suffix = int(m.group(1)), m.group(2)
            if not all(_finite(x) for x in scale):
                raise _bad_result()
            column = make_column(au, suffix, scale if suffix == "r" else PRESENCE_SCALE)
            if suffix == "c" and [float(scale[0]), float(scale[1])] != [0.0, 1.0]:
                raise _bad_result()
        arr = array.array("d")
        for v in values:
            if v is None:
                arr.append(_NAN)
            elif _finite(v) and column.lo <= v <= column.hi:
                arr.append(float(v))
            else:
                raise _bad_result()
        tracks.append(BinnedTrack(column.id, column.kind, column.au, column.label, column.unit, column.header, column.description, column.lo, column.hi, times, arr,
                                  sum(1 for v in arr if v == v)))
    if tracks[-1].id != SHARE_ID or len({t.id for t in tracks}) != len(tracks):
        raise _bad_result()
    return BinnedResult(bin_ms, start_ns, first, times, tuple(tracks), rows, usable, {"rows": rows, "rows_usable": usable, "steps": n}, tuple(notes))


# ---------------------------------------------------------------------------------------------------------------------------------
# reading a table (the pattern parser)
# ---------------------------------------------------------------------------------------------------------------------------------
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_AU_NAME = re.compile(r"au_?([0-9]{1,2})_?([rc])")
_AU_STRICT = re.compile(r"AU([0-9]{2})_([rc])")
_FRAME_NUMBER = re.compile(r"[0-9]{1,9}")
_SECONDS_NAMES = frozenset({"timestamp", "time_s", "time_sec", "seconds", "t_s", "timestamp_s", "time_seconds"})
_MS_NAMES = frozenset({"timestamp_ms", "time_ms", "t_ms", "ms", "milliseconds", "time_millis"})
_FRAME_NAMES = frozenset({"frame", "frame_id", "frame_no", "frame_number"})
_FOUND_NAMES = frozenset({"success", "found", "face_found", "detected", "face_detected"})
_CONFIDENCE_NAMES = frozenset({"confidence", "conf", "face_confidence"})
_FACE_ID_NAMES = frozenset({"face_id", "faceid"})
_GEOMETRY = re.compile(r"(?:^|_)(?:x|y|z)_?[0-9]+$|lmk|landmark|gaze|pose|head|eye_|rect|bbox|box|^p_|^pdm|shape|^t[xyz]$|^r[xyz]$|angle|yaw|pitch|roll|mesh")
_FOUND_CELL = {"0": False, "1": True, "0.0": False, "1.0": True, "false": False, "true": True}


def _found_of(cell):
    """True / False for the cell of the column that says whether a face was found (0 or 1 in any plain spelling, or true / false), None when it cannot be read."""
    text = cell.strip().strip('"').strip().lower()
    got = _FOUND_CELL.get(text)
    if got is not None:
        return got
    x = _to_float(text)
    return None if x is None or x not in (0.0, 1.0) else x == 1.0


def _norm_name(cell) -> str:
    return cell.lstrip("\ufeff").strip().strip('"').strip().lower() if type(cell) is str else ""


def _to_float(cell):
    """The float of a cell that is a plain decimal number (ASCII digits only) or None: not 1_0, not nan, not infinity, not a number in other digits."""
    if type(cell) is not str or len(cell) > 64:
        return None
    text = cell.strip()
    if _NUMBER.fullmatch(text) is None:
        return None
    x = float(text)
    return x if math.isfinite(x) else None


class _Plan(NamedTuple):
    time_index: int | None
    time_ms: bool
    frame_index: int | None
    found_index: int | None
    conf_index: int | None
    face_index: int | None
    kept: tuple                     # ((index, Column), ...)
    geometry: int
    unknown: int
    repeated: int
    over_limit: int
    time_columns: int
    width: int                      # the number of cells that every line has to hold at least (highest used index + 1)


def _plan_header(names, scale, *, strict: bool = False) -> _Plan:
    """Pick the columns by the NAME of each: the result holds the INDEX of each kept column; every other cell is never touched again. Names that fit nothing are counted, never kept."""
    time_idx = frame_idx = found_idx = conf_idx = face_idx = None
    time_ms, times, geometry, unknown, repeated, over = False, 0, 0, 0, 0, 0
    kept, seen = [], set()
    for i, raw in enumerate(names):
        name = _norm_name(raw)
        if not strict and name in _SECONDS_NAMES | _MS_NAMES:
            times += 1
            if time_idx is None:
                time_idx, time_ms = i, name in _MS_NAMES
            else:
                repeated += 1
        elif not strict and name in _FRAME_NAMES:
            if frame_idx is None:
                frame_idx = i
            else:
                repeated += 1
        elif not strict and name in _FOUND_NAMES:
            if found_idx is None:
                found_idx = i
            else:
                repeated += 1
        elif not strict and name in _CONFIDENCE_NAMES:
            if conf_idx is None:
                conf_idx = i
            else:
                repeated += 1
        elif not strict and name in _FACE_ID_NAMES:
            if face_idx is None:
                face_idx = i
            else:
                repeated += 1
        else:
            m = _AU_STRICT.fullmatch(raw) if strict and type(raw) is str else (_AU_NAME.fullmatch(name) if not strict else None)
            if m is None:
                if _GEOMETRY.search(name):
                    geometry += 1
                else:
                    unknown += 1
                continue
            au, suffix = int(m.group(1)), m.group(2)
            if not 1 <= au <= 46:
                geometry += 1
            elif (au, suffix) in seen:
                repeated += 1
            elif len(kept) >= MAX_COLUMNS:
                over += 1
            else:
                seen.add((au, suffix))
                kept.append((i, make_column(au, suffix, scale)))
    used = [x for x in (time_idx, frame_idx, found_idx, conf_idx, face_idx) if x is not None] + [i for i, _ in kept]
    return _Plan(time_idx, time_ms, frame_idx, found_idx, conf_idx, face_idx, tuple(kept), geometry, unknown, repeated, over, times, max(used) + 1 if used else 0)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _header_notes(plan: _Plan) -> list:
    notes = []
    if plan.geometry:
        notes.append(f"{_plural(plan.geometry, 'column', 'columns')} about positions or directions of the face (outline points, gaze, head pose) {'was' if plan.geometry == 1 else 'were'} "
                     "left out. GazeWake never reads them.")
    if plan.unknown:
        notes.append(f"{_plural(plan.unknown, 'column', 'columns')} that GazeWake does not know {'was' if plan.unknown == 1 else 'were'} left out.")
    if plan.repeated:
        notes.append(f"{_plural(plan.repeated, 'repeated column', 'repeated columns')} {'was' if plan.repeated == 1 else 'were'} left out.")
    if plan.over_limit:
        notes.append(f"Only the first {MAX_COLUMNS} columns of numbers were kept; {plan.over_limit} more were left out.")
    return notes


def _check_start(start_ns):
    if type(start_ns) is not int or not 0 <= start_ns < TIME_LIMIT_NS:
        raise FaceError("start_invalid")


def _check_scale(scale):
    if (type(scale) not in (tuple, list) or len(scale) != 2 or not all(_finite(x) and abs(x) <= 1e6 for x in scale) or not scale[0] < scale[1]):
        raise FaceError("scale_invalid")


def _guarded_lines(source, permit, counter: dict):
    """Pass the lines of `source` on, counting characters, refusing a line or a file that is too long, and asking for a live permit again every REQUIRE_EVERY lines."""
    n = 0
    for line in source:
        if type(line) is not str:
            raise FaceError("csv_unreadable")
        n += 1
        if n % REQUIRE_EVERY == 0:
            require(permit)
        counter["chars"] += len(line)
        if len(line) > MAX_CSV_LINE_CHARS:
            raise FaceError("line_too_long")
        if counter["chars"] > MAX_CSV_BYTES:
            raise FaceError("file_too_large")
        yield line


def _delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=lambda d: (counts[d], d == ","))
    return best if counts[best] else ","


def parse_face_csv(source, permit, *, scale=DEFAULT_SCALE, fps=None, start_ns: int = 0, hook: Callable[[str], None] | None = None) -> BinnedResult:
    """Read a table of numbers that another program wrote (text, or any iterable of text lines, for example a file opened with newline='') and return the BinnedResult. `permit` must be
    live (require(permit) is the first thing that happens: not_confirmed, and not one line of `source` is asked for); it is asked again every REQUIRE_EVERY lines and at the end (a
    withdrawal while the table is read gives confirmation_withdrawn and no result). `scale` is the scale of the strength columns (_r). `fps` (1 to 240) is for a table that has frame numbers
    but no column of time: the times are then (frame - first frame) / fps; without it such a table is refused (no_time_column). The delimiter is the comma, the semicolon or the tab,
    whichever the first line holds most. Raises FaceError: no_header, csv_unreadable, no_time_column, no_columns, no_rows, time_constant, several_faces, too_many_invalid_lines (more than
    MAX_INVALID_LINES lines whose time is missing, not a number, out of range or earlier than the line before), too_many_rows, too_many_columns, line_too_long, file_too_large."""
    require(permit)
    _check_scale(scale)
    _check_start(start_ns)
    if fps is not None and (not _finite(fps) or not 1 <= fps <= 240):
        raise FaceError("fps_invalid")
    if hook is not None:
        hook("parse")
    lines = source.splitlines(keepends=True) if type(source) is str else source
    counter = {"chars": 0}
    guarded = _guarded_lines(lines, permit, counter)
    first = None
    for line in guarded:
        if line.strip():
            first = line
            break
    if first is None:
        raise FaceError("no_header")
    try:
        reader = csv.reader(itertools.chain([first], guarded), delimiter=_delimiter(first), skipinitialspace=True)          # (a table written as `0.1, "0.9", 1` is the same table)
        header = next(reader, None)
        if header is None:
            raise FaceError("no_header")
        if len(header) > MAX_CSV_COLUMNS:
            raise FaceError("too_many_columns")
        plan = _plan_header(header, scale)
        if plan.time_index is None and (plan.frame_index is None or fps is None):
            raise FaceError("no_time_column")
        if not plan.kept:
            raise FaceError("no_columns")
        return _read_rows(reader, plan, permit, fps, start_ns)
    except csv.Error:
        raise FaceError("csv_unreadable") from None


def _read_rows(reader, plan: _Plan, permit, fps, start_ns: int) -> BinnedResult:
    binner = Binner([c for _, c in plan.kept], start_ns=start_ns)
    kept = plan.kept
    seconds = not plan.time_ms
    invalid = 0
    first_frame = first_face = None
    tcol, fcol, ocol, ccol, icol, width = plan.time_index, plan.frame_index, plan.found_index, plan.conf_index, plan.face_index, plan.width
    for row in reader:
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(row) < width:
            invalid += 1
        else:
            if icol is not None:
                face = row[icol].strip()
                if first_face is None:
                    first_face = face
                elif face != first_face:
                    raise FaceError("several_faces")
            if tcol is not None:
                t_us = _time_of_cell(row[tcol], seconds)
            else:
                t_us, first_frame = _time_of_frame(row[fcol], fps, first_frame)
            if t_us is None or not binner.accepts(t_us):
                invalid += 1
            else:
                if binner.rows >= MAX_ROWS:
                    raise FaceError("too_many_rows")
                found = True if ocol is None else _found_of(row[ocol])
                if ccol is None:
                    conf = 1.0
                else:
                    conf = _to_float(row[ccol])
                    conf = _NAN if conf is None else conf
                binner.add(t_us, found, conf, [_to_float(row[i]) for i, _ in kept])
        if invalid > MAX_INVALID_LINES:
            raise FaceError("too_many_invalid_lines")
    require(permit)
    if not binner.rows:
        raise FaceError("no_rows")
    if binner.rows > 1 and not binner.spacing_intervals:
        raise FaceError("time_constant")
    notes = _header_notes(plan)
    if invalid:
        notes.append(f"{_plural(invalid, 'line was', 'lines were')} not used (the time was missing, not a number, out of range or earlier than the line before).")
    if plan.time_columns > 1:
        notes.append("More than one column of time was found; the first one was used.")
    if plan.time_index is None:
        notes.append("The times were worked out from the frame numbers and the frame rate that was given.")
    if plan.conf_index is None:
        notes.append("The file has no column of confidence. Every line was treated as fully confident.")
    if plan.found_index is None:
        notes.append("The file has no column that says whether a face was found. Every line was treated as a found face.")
    assumed = []
    if plan.time_index is not None:
        assumed.append("the times as " + ("milliseconds" if plan.time_ms else "seconds"))
    strength = next((c for _, c in kept if c.kind == "intensity"), None)
    if strength is not None:
        assumed.append(f"the strength columns as numbers from {strength.lo:g} to {strength.hi:g}")
    if assumed:
        notes.append(f"GazeWake read {' and '.join(assumed)}. It cannot check this; if the table uses other units, the lines are not right.")
    result = binner.finish(notes, {"rows_invalid": invalid, "columns_kept": len(kept), "columns_geometry": plan.geometry, "columns_unknown": plan.unknown,
                                   "columns_repeated": plan.repeated, "columns_over_limit": plan.over_limit})
    if not permit.live():
        raise FaceError("confirmation_withdrawn")
    return result


def _time_of_cell(cell, seconds: bool):
    """The time of a line in whole microseconds from its time cell, or None when it cannot be used."""
    x = _to_float(cell)
    if x is None:
        return None
    v = x * (1e6 if seconds else 1e3)
    return round(v) if math.isfinite(v) else None


def _time_of_frame(cell, fps, first_frame):
    """(the time in whole microseconds or None, the number of the first frame): the times of a table without a column of time are (frame - first frame) / fps."""
    text = cell.strip()
    if _FRAME_NUMBER.fullmatch(text) is None:
        return None, first_frame
    frame = int(text)
    if first_frame is None:
        return 0, frame
    if frame < first_frame:
        return None, first_frame
    return round((frame - first_frame) * 1e6 / fps), first_frame


# ---------------------------------------------------------------------------------------------------------------------------------
# reading an engine's lines (strict)
# ---------------------------------------------------------------------------------------------------------------------------------
class Event(NamedTuple):
    """What JsonlReader.feed() makes of one line: `kind` is 'hello' (value (engine, version)), 'header' (value: the number of columns kept), 'row' (None), 'progress' (value: 0 to 1), 'error'
    (value: the words of the program, cleaned; shown only through engine_message(): cut to MAX_MESSAGE_CHARS, as text, after 'The program says'), 'done' (value: the number of frames the program claims), 'blank' (an
    empty line) or 'invalid' (a line that does not fit the format; it is counted)."""
    kind: str
    value: object = None


def _reject_constant(_name):
    raise ValueError("not a number")


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("repeated key")
        out[key] = value
    return out


_LINE_KEYS = {"hello": frozenset({"type", "protocol", "engine", "version"}), "header": frozenset({"type", "columns"}), "row": frozenset({"type", "r"}),
              "progress": frozenset({"type", "done"}), "error": frozenset({"type", "message"}), "done": frozenset({"type", "frames"})}


class JsonlReader:
    """The strict reader of the lines that an engine program prints (one JSON object per line). It never says anything of a program's words except the cleaned `message` of an error line and
    the name and version of a hello line (both only as text). Lines (bytes or text): {"type": "hello", "protocol": 1, "engine": text, "version": text} (optional, before the header),
    {"type": "header", "columns": [names]} (once, before the first row; at most MAX_COLUMNS names, each exactly AU<nn>_r or AU<nn>_c; names that are not on the list of action units 1 to 46
    or are repeated are left out with a note), {"type": "row", "r": [t_ms, found, confidence, v1 ...]} (t_ms a finite number 0 to just below MAX_TIME_S, not before the row before; found 0 or
    1; confidence a number or null; one number or null for each column of the header; text, booleans and anything else make the line invalid; a value that is not finite or is more than 2 %
    outside its scale becomes a gap), {"type": "progress", "done": 0 to 1}, {"type": "error", "message": text; its words are cleaned here and cut to MAX_MESSAGE_CHARS where they are shown (a longer message is still an error of the program)} and {"type": "done", "frames": whole number}
    (nothing may follow it). No other key, no repeated key, no NaN or infinity word. require(permit) comes before every line. Aborts (FaceError): line_too_long (a line above MAX_LINE_BYTES),
    output_too_big (all lines above MAX_OUTPUT_BYTES), too_many_invalid_lines (more than MAX_INVALID_LINES), too_many_rows, header_invalid (a header that is not a list of 1 to MAX_COLUMNS
    texts, or none of whose names is a column that is read), not_confirmed (no live permit). finish() returns the BinnedResult after the last line: engine_error (an error line was seen), no_header
    (no header or no row), no_done (no done line), confirmation_withdrawn (the permit died while the lines were read)."""

    def __init__(self, permit, *, scale=DEFAULT_SCALE, start_ns: int = 0, hook: Callable[[str], None] | None = None):
        require(permit)
        _check_scale(scale)
        _check_start(start_ns)
        self._permit, self._scale, self._start_ns, self._hook = permit, tuple(float(x) for x in scale), start_ns, hook
        self.lines = self.invalid_lines = self.bytes_seen = 0
        self.error_text: str | None = None
        self.reported: tuple | None = None                         # (engine, version) of the hello line
        self._binner: Binner | None = None
        self._plan: _Plan | None = None
        self._slots: list = []                                      # (index in the row, index in the binner's columns) for every kept column
        self._n_cells = 0
        self._done_frames: int | None = None
        self._stage = 0                                             # 0 start, 1 after hello, 2 after header, 3 after done
        self._result: BinnedResult | None = None

    def _bad(self) -> Event:
        self.invalid_lines += 1
        if self.invalid_lines > MAX_INVALID_LINES:
            raise FaceError("too_many_invalid_lines")
        return Event("invalid")

    def feed(self, raw) -> Event:
        require(self._permit)
        if self._result is not None:
            raise FaceError("request_invalid")
        if type(raw) is str:
            size = len(raw.encode("utf-8", "surrogatepass"))
        elif type(raw) in (bytes, bytearray):
            size = len(raw)
        else:
            raise FaceError("request_invalid")
        if size > MAX_LINE_BYTES:
            raise FaceError("line_too_long")
        self.bytes_seen += size
        if self.bytes_seen > MAX_OUTPUT_BYTES:
            raise FaceError("output_too_big")
        if self._hook is not None:
            self._hook("line")
        try:
            text = raw if type(raw) is str else bytes(raw).decode("utf-8")
            text = text.lstrip("\ufeff") if self.lines == 0 else text
        except UnicodeError:
            self.lines += 1
            return self._bad()
        text = text.strip(" \t\r\n")
        if not text:
            return Event("blank")
        self.lines += 1
        try:
            obj = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)
        except (ValueError, RecursionError):
            return self._bad()
        kind = obj.get("type") if type(obj) is dict else None
        if type(kind) is not str or kind not in _LINE_KEYS or set(obj) != _LINE_KEYS[kind] or self._stage == 3:
            return self._bad()
        return getattr(self, "_on_" + kind)(obj)

    # -- one method for every kind of line
    def _on_hello(self, obj) -> Event:
        engine, version = obj["engine"], obj["version"]
        if (self._stage != 0 or type(obj["protocol"]) is not int or obj["protocol"] != 1 or type(engine) is not str or type(version) is not str
                or len(engine) > MAX_NAME_CHARS or len(version) > MAX_VERSION_CHARS):
            return self._bad()
        self._stage = 1
        self.reported = (clean_text(engine), clean_text(version))
        return Event("hello", self.reported)

    def _on_header(self, obj) -> Event:
        names = obj["columns"]
        if self._stage > 1:
            return self._bad()
        if type(names) is not list or not 1 <= len(names) <= MAX_COLUMNS or any(type(n) is not str for n in names):
            raise FaceError("header_invalid")
        plan = _plan_header(names, self._scale, strict=True)
        if not plan.kept:
            raise FaceError("header_invalid")
        self._plan = plan
        self._n_cells = len(names)
        self._binner = Binner([c for _, c in plan.kept], start_ns=self._start_ns)
        self._stage = 2
        return Event("header", len(plan.kept))

    def _on_row(self, obj) -> Event:
        cells = obj["r"]
        if self._stage != 2 or type(cells) is not list or len(cells) != 3 + self._n_cells:
            return self._bad()
        t, found, conf = cells[0], cells[1], cells[2]
        if not _finite(t) or type(found) is not int or found not in (0, 1) or (conf is not None and not _is_number(conf)):
            return self._bad()
        if any(c is not None and not _is_number(c) for c in cells[3:]):
            return self._bad()
        v = t * 1e3
        if not math.isfinite(v) or t < 0:
            return self._bad()
        t_us = round(v)
        if not self._binner.accepts(t_us):
            return self._bad()
        if self._binner.rows >= MAX_ROWS:
            raise FaceError("too_many_rows")
        self._binner.add(t_us, bool(found), conf, [cells[3 + i] for i, _ in self._plan.kept])
        return Event("row")

    def _on_progress(self, obj) -> Event:
        done = obj["done"]
        if not _finite(done) or not 0 <= done <= 1:
            return self._bad()
        return Event("progress", float(done))

    def _on_error(self, obj) -> Event:
        message = obj["message"]
        if type(message) is not str:
            return self._bad()
        self.error_text = clean_text(message)                                                    # (long words are not refused: the line is still an error of the program; they are CUT to MAX_MESSAGE_CHARS where they are shown, after the known paths were hidden: engine_message)
        return Event("error", self.error_text)

    def _on_done(self, obj) -> Event:
        frames = obj["frames"]
        if self._stage != 2 or type(frames) is not int or not 0 <= frames <= MAX_ROWS:
            return self._bad()
        self._stage = 3
        self._done_frames = frames
        return Event("done", frames)

    def finish(self) -> BinnedResult:
        """The BinnedResult, after the last line. See the class text for the refusals."""
        require(self._permit)
        if self._result is not None:
            return self._result
        if self.error_text is not None:
            raise FaceError("engine_error")
        if self._binner is None:
            raise FaceError("no_header")
        if not self._binner.rows:
            raise FaceError("no_rows")
        if self._stage != 3:
            raise FaceError("no_done")
        plan = self._plan
        notes = _header_notes(plan)
        if self.invalid_lines:
            notes.append(f"{_plural(self.invalid_lines, 'line was', 'lines were')} left out; {'it' if self.invalid_lines == 1 else 'they'} did not follow the agreed format.")
        if self._done_frames != self._binner.rows:
            notes.append(f"The program said that it wrote {self._done_frames} frames; GazeWake used {self._binner.rows}.")
        result = self._binner.finish(notes, {"rows_invalid": self.invalid_lines, "columns_kept": len(plan.kept), "columns_geometry": plan.geometry, "columns_unknown": plan.unknown,
                                             "columns_repeated": plan.repeated, "columns_over_limit": plan.over_limit, "lines": self.lines})
        if not self._permit.live():
            raise FaceError("confirmation_withdrawn")
        self._result = result
        return result


# ---------------------------------------------------------------------------------------------------------------------------------
# the reference, the date, the fingerprint
# ---------------------------------------------------------------------------------------------------------------------------------
_REFERENCE_OK = re.compile(r"[A-Za-z0-9 ._/#:\-]+")
_UUID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_LONG_WORD = re.compile(r"[A-Za-z]{3,}")
_UTC = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z")


def check_reference(text) -> str:
    """The form or file number that the operator typed, tidied (outer spaces cut, runs of spaces made one): REFERENCE_MIN to REFERENCE_MAX characters from letters, digits, space and . _ / # : -
    (ASCII only), at least one digit, no UUID-like text and at most two words of three or more letters (a name such as 'Anna Maria Meier 12' does not pass; 'Anna 12' does: this is a rough
    check, and the text says so). Raises reference_invalid."""
    if type(text) is not str or len(text) > 4 * REFERENCE_MAX:
        raise FaceError("reference_invalid")
    tidy = re.sub(r" {2,}", " ", text.strip(" "))
    if (not REFERENCE_MIN <= len(tidy) <= REFERENCE_MAX or _REFERENCE_OK.fullmatch(tidy) is None or not any(ch in "0123456789" for ch in tidy) or _UUID_LIKE.search(tidy)
            or len(_LONG_WORD.findall(tidy)) > 2):
        raise FaceError("reference_invalid")
    return tidy


def check_utc(text) -> str:
    """`text` when it is a date and time like 2026-11-17T10:30:00Z that exists (taken as an argument, never read from a clock); else request_invalid."""
    m = _UTC.fullmatch(text) if type(text) is str else None
    if m is None:
        raise FaceError("request_invalid")
    try:
        datetime.datetime(*(int(g) for g in m.groups()))
    except ValueError:
        raise FaceError("request_invalid") from None
    return text


@dataclass(frozen=True)
class Fingerprint:
    """Stands for a file without its name: its size, its modification time (nanoseconds) and a SHA-256 of ten blocks of its bytes (the first, the last and eight spread over the inside; the whole
    file when it is small). Two files that differ outside those blocks and have the same size and time cannot be told apart: that is the limit (FINGERPRINT_NOTE)."""
    size: int
    mtime_ns: int
    digest: str

    def mark(self) -> str:
        """Twelve hex characters worked out from the three fields: what a page may hold to say 'the file I showed' (no name, no path)."""
        return hashlib.sha256(f"{self.size}:{self.mtime_ns}:{self.digest}".encode("ascii")).hexdigest()[:12]

    def content_key(self) -> tuple:
        """(size, digest): the file without its modification time."""
        return self.size, self.digest

    def same_content(self, other) -> bool:
        """True when `other` has the same size and the same sampled blocks, whatever its modification time (a copy of a file has another time)."""
        return isinstance(other, Fingerprint) and self.content_key() == other.content_key()


def block_plan(size) -> tuple[tuple[int, int], ...]:
    """The (offset, length) blocks that the fingerprint of a file of `size` bytes reads, in file order, never overlapping. A file of at most MAX_FINGERPRINT_BYTES is read whole (in blocks of
    BLOCK_BYTES); a bigger one gets the first block, INTERIOR_BLOCKS at offsets (size - BLOCK_BYTES) * i // (INTERIOR_BLOCKS + 1) for i = 1 to INTERIOR_BLOCKS, and the last block."""
    if type(size) is not int or not 0 < size <= 2 ** 62:
        raise FaceError("request_invalid")
    if size <= MAX_FINGERPRINT_BYTES:
        return tuple((offset, min(BLOCK_BYTES, size - offset)) for offset in range(0, size, BLOCK_BYTES))
    spread = [(size - BLOCK_BYTES) * i // (INTERIOR_BLOCKS + 1) for i in range(1, INTERIOR_BLOCKS + 1)]
    return tuple((offset, BLOCK_BYTES) for offset in [0, *spread, size - BLOCK_BYTES])


def read_block(handle, offset: int, length: int) -> bytes:
    """The default block reader: seek and read on the caller's handle. A test (or a reader of an archive member) gives fingerprint() its own reader of the same shape."""
    handle.seek(offset)
    return handle.read(length)


def fingerprint(handle, size, mtime_ns, *, block_reader: Callable = None) -> Fingerprint:
    """The fingerprint of the bytes behind `handle` (a binary file object or anything that `block_reader(handle, offset, length) -> bytes` can read), for the given size and modification time.
    Reads exactly the blocks of block_plan(size) and decodes nothing. Raises request_invalid (size or time not whole numbers) or csv_unreadable (a read failed or came back short)."""
    plan = block_plan(size)
    if type(mtime_ns) is not int or abs(mtime_ns) >= _INT_LIMIT:
        raise FaceError("request_invalid")
    reader = read_block if block_reader is None else block_reader
    digest = hashlib.sha256(b"gazewake-face-fingerprint-1")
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
        raise FaceError("csv_unreadable")
    return Fingerprint(size, mtime_ns, digest.hexdigest())


def fingerprint_of(handle, *, block_reader: Callable = None, stat: Callable = None) -> Fingerprint:
    """fingerprint() with the size and the modification time taken from the OPENED HANDLE itself (os.fstat of its descriptor), so that a caller cannot pass the numbers of a path that has been
    swapped since. `stat(fileno)` may be given for tests. Raises csv_unreadable when the handle cannot be asked."""
    try:
        info = (os.fstat if stat is None else stat)(handle.fileno())
        size, mtime_ns = info.st_size, info.st_mtime_ns
    except (OSError, ValueError, AttributeError):
        raise FaceError("csv_unreadable") from None
    return fingerprint(handle, size, mtime_ns, block_reader=block_reader)


def same_place(a, b) -> bool:
    """True when two real paths name the same place as far as text can tell: letter case, slash direction, a trailing slash and the \\\\?\\ prefix of Windows do not matter."""
    return type(a) is str and type(b) is str and _fold(a) == _fold(b)


def _fold(place: str) -> str:
    text = place.replace("\\", "/").lower()
    if text.startswith("//?/"):
        text = text[4:]
    return text.rstrip("/")


def scene_video_problem(place, fp, *, zip_places: Iterable = (), scene_fps: Iterable = ()) -> str | None:
    """The code of what is wrong with a candidate for a face file, or None. `place` is its real path as text, `fp` its Fingerprint, `zip_places` the real paths of the zip files of every
    recording of the library and `scene_fps` the Fingerprints of the scene video of every recording (also of the one that is open), each worked out by fingerprint() with a block reader of
    the member of its zip. 'zip_file': the name ends in .zip (after trailing dots and spaces are dropped, in any letter case) or is the place of a zip of the library; 'scene_video': the
    candidate has the same size and sampled bytes as a scene video, whatever its name and modification time. A copy that was converted again is not found."""
    if type(place) is not str or not isinstance(fp, Fingerprint):
        raise FaceError("request_invalid")
    if place.rstrip(" .").lower().endswith(".zip") or any(same_place(place, z) for z in zip_places):
        return "zip_file"
    if any(fp.same_content(s) for s in scene_fps):
        return "scene_video"
    return None


def check_not_scene_video(place, fp, *, zip_places: Iterable = (), scene_fps: Iterable = ()) -> None:
    """scene_video_problem() as a refusal: raises FaceError zip_file or scene_video."""
    code = scene_video_problem(place, fp, zip_places=zip_places, scene_fps=scene_fps)
    if code is not None:
        raise FaceError(code)


# ---------------------------------------------------------------------------------------------------------------------------------
# the operator confirmation
# ---------------------------------------------------------------------------------------------------------------------------------
CONFIRMATION_VERSION = 1
CONFIRMATION_TEXT = (
    "I confirm that the person in this face recording has agreed that GazeWake may turn it into estimates of facial movement on this PC, and that this agreement is written down in "
    "the reference I give (a form or file number, never a name). GazeWake cannot check this; it only keeps my confirmation, together with the results, on this PC until I delete them. "
    "The recording may also contain other people's faces. " + ESTIMATE_SENTENCE)
CONFIRMATION_SHA256 = hashlib.sha256(CONFIRMATION_TEXT.encode("utf-8")).hexdigest()
LICENCE_STATEMENT = f"I have checked that the licence of this program, as {DECLARED_TEXT}, allows my use."


class EngineStamp(NamedTuple):
    """What a run of an engine program is bound to: the SHA-256 of the normalised manifest (manifest_hash); the size (the sum of the sizes) and the modification time in nanoseconds (the latest) of
    the files of the program (stamp_targets), which a person may read; the declared class of its licence; and `files`, the SHA-256 of the list of (size, modification time) of EVERY such file in
    order, which is what a swap of one file is noticed by. make_engine_stamp() makes it."""
    manifest: str
    exe_size: int
    exe_mtime_ns: int
    licence_class: str
    files: str


_HEX64 = re.compile(r"[0-9a-f]{64}")


def _valid_stamp(s) -> bool:
    return (isinstance(s, EngineStamp) and type(s.manifest) is str and _HEX64.fullmatch(s.manifest) is not None and type(s.files) is str and _HEX64.fullmatch(s.files) is not None
            and type(s.exe_size) is int and s.exe_size >= 0
            and type(s.exe_mtime_ns) is int and abs(s.exe_mtime_ns) < 2 ** 63 and type(s.licence_class) is str and s.licence_class in LICENCE_CLASSES)


def _valid_key(key) -> bool:
    if type(key) is not str or not 1 <= len(key) <= MAX_KEY_LENGTH or _CONTROL.search(key):
        return False
    try:
        key.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _valid_fingerprint(fp) -> bool:
    return (isinstance(fp, Fingerprint) and type(fp.size) is int and fp.size >= 1 and type(fp.mtime_ns) is int and abs(fp.mtime_ns) < 2 ** 63 and type(fp.digest) is str
            and _HEX64.fullmatch(fp.digest) is not None)


@dataclass(frozen=True)
class Binding:
    """What a confirmation belongs to: the recording `key` (text, 1 to MAX_KEY_LENGTH characters, as the caller names the recording), the Fingerprint of the face file and, for a run of an
    engine program, its EngineStamp (None for a table that is only read)."""
    key: str
    file: Fingerprint
    engine: EngineStamp | None = None

    def mark(self) -> str:
        """Twelve hex characters worked out from the file and the engine (not the key): what a page may hold to say 'the file and program I showed'."""
        e = self.engine
        text = f"{self.file.size}:{self.file.mtime_ns}:{self.file.digest}|" + ("-" if e is None else f"{e.manifest}:{e.exe_size}:{e.exe_mtime_ns}:{e.licence_class}:{e.files}")
        return hashlib.sha256(text.encode("ascii")).hexdigest()[:12]


def _valid_binding(b) -> bool:
    return isinstance(b, Binding) and _valid_key(b.key) and _valid_fingerprint(b.file) and (b.engine is None or _valid_stamp(b.engine))


_RECORD_KEYS = frozenset({"text_version", "text_sha256", "key", "reference", "given_utc", "licence_checked", "file", "engine"})
_FILE_KEYS = frozenset({"size", "mtime_ns", "digest"})
_ENGINE_KEYS = frozenset({"manifest", "exe_size", "exe_mtime_ns", "licence_class", "files"})


def confirmation_record(binding: Binding, *, reference, given_utc, licence_checked: bool = False) -> dict:
    """The record that is stored with the results (the caller writes it into its file, with its own revision): {"text_version", "text_sha256", "key", "reference", "given_utc", "licence_checked",
    "file": {"size", "mtime_ns", "digest"}, "engine": null or {"manifest", "exe_size", "exe_mtime_ns", "licence_class", "files"}}. Plain JSON data. Raises request_invalid or reference_invalid."""
    if not _valid_binding(binding) or type(licence_checked) is not bool:
        raise FaceError("request_invalid")
    ref = check_reference(reference)
    when = check_utc(given_utc)
    f, e = binding.file, binding.engine
    return {"text_version": CONFIRMATION_VERSION, "text_sha256": CONFIRMATION_SHA256, "key": binding.key, "reference": ref, "given_utc": when, "licence_checked": licence_checked,
            "file": {"size": f.size, "mtime_ns": f.mtime_ns, "digest": f.digest},
            "engine": None if e is None else {"manifest": e.manifest, "exe_size": e.exe_size, "exe_mtime_ns": e.exe_mtime_ns, "licence_class": e.licence_class, "files": e.files}}


class Confirmation(NamedTuple):
    """A record that passed parse_confirmation(): its fields and the Binding it stands for."""
    text_version: int
    text_sha256: str
    reference: str
    given_utc: str
    licence_checked: bool
    binding: Binding


def parse_confirmation(obj) -> Confirmation:
    """The strict reading of a saved record: exact keys and types, a reference that passes check_reference unchanged, a date that exists. Raises record_invalid with no word of the record in it."""
    try:
        if type(obj) is not dict or set(obj) != _RECORD_KEYS:
            raise ValueError
        f, e = obj["file"], obj["engine"]
        if type(f) is not dict or set(f) != _FILE_KEYS or (e is not None and (type(e) is not dict or set(e) != _ENGINE_KEYS)):
            raise ValueError
        stamp = None if e is None else EngineStamp(e["manifest"], e["exe_size"], e["exe_mtime_ns"], e["licence_class"], e["files"])
        binding = Binding(obj["key"], Fingerprint(f["size"], f["mtime_ns"], f["digest"]), stamp)
        text_version, sha, licence_checked = obj["text_version"], obj["text_sha256"], obj["licence_checked"]
        if (not _valid_binding(binding) or type(text_version) is not int or type(sha) is not str or _HEX64.fullmatch(sha) is None or type(licence_checked) is not bool
                or check_reference(obj["reference"]) != obj["reference"]):
            raise ValueError
        return Confirmation(text_version, sha, obj["reference"], check_utc(obj["given_utc"]), licence_checked, binding)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError, FaceError):
        raise FaceError("record_invalid") from None


def record_ident(record) -> str:
    """Sixteen hex characters that stand for one saved record (a hash of its canonical form): what the gate remembers of a confirmation it voided."""
    try:
        text = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise FaceError("record_invalid") from None
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


def judge(confirmation: Confirmation, binding_now: Binding) -> str | None:
    """None when the confirmation applies to `binding_now`, else the code that says why not, in this order: confirmation_version (the text or its version is not the current one),
    not_confirmed (it belongs to another recording), file_changed (size, modification time or sampled bytes differ), engine_changed (the manifest, the size or time of the program file or its
    licence class differ, or one side has a program and the other has none)."""
    if confirmation.text_version != CONFIRMATION_VERSION or confirmation.text_sha256 != CONFIRMATION_SHA256:
        return "confirmation_version"
    mine = confirmation.binding
    if mine.key != binding_now.key:
        return "not_confirmed"
    if mine.file != binding_now.file:
        return "file_changed"
    if mine.engine != binding_now.engine:
        return "engine_changed"
    return None


class Verdict(NamedTuple):
    """The gate's judgement of a saved record: `valid`; else `code` and `text` (the plain sentence) and `void` (true when the confirmation was ended by this judgement or is a record that was voided
    before: delete the saved record, take the tracks out of the session); `ident` (record_ident, None when there was no readable record)."""
    valid: bool
    code: str | None
    text: str | None
    void: bool
    ident: str | None


class _Entry(NamedTuple):
    binding: Binding
    ident: str
    serial: int


class Permit:
    """The permission to read ONE face file (or run ONE program) once. Only Gate.authorize() makes one. It carries the Binding it was given for; `live()` is true from Gate.start() until
    Gate.end(), a withdrawal, a void or a new confirmation of another file. Its text form says nothing."""
    __slots__ = ("_gate", "_key", "_serial", "_binding", "_ident", "_started", "_ended")

    def __init__(self, gate: "Gate", key: str, serial: int, binding: Binding, ident: str):
        self._gate, self._key, self._serial, self._binding, self._ident = gate, key, serial, binding, ident
        self._started = self._ended = False

    def live(self) -> bool:
        return self._gate._live(self)

    def __repr__(self) -> str:
        return "<Permit>"


def require(permit) -> None:
    """The one check that every reader and every start of a program makes first: raises not_confirmed unless `permit` is a Permit that is live (started, not ended, its confirmation in force)."""
    if not isinstance(permit, Permit) or not permit.live():
        raise FaceError("not_confirmed")


class Gate:
    """The confirmations of this run of the program as the program knows them, in memory; the saved record (with the results) is the caller's. Thread-safe: every step takes a lock for a few
    comparisons and never reads a file or calls out while it holds it. `hook(name)` (it must not raise) is called after each step outside the lock; counts() gives the totals:
    confirm, verdict, authorize, start, end, revoke, void, refused.
    The steps: confirm(binding, version, reference, given_utc, seen_mark=, licence_checked=) -> the record to save (refusals in this order: request_invalid, confirmation_version, file_changed
    for a `seen_mark` that is not binding.mark(), licence_unchecked for a program whose class is not permissive, reference_invalid); verdict(key, record, binding_now) -> Verdict (never
    raises for a bad record: it says so); check(...) the same as a refusal (a FaceError with `void`); authorize(key, record, binding_now) -> Permit; start(permit, binding_now) at the start
    of the job with the binding worked out again ON THE OPENED HANDLE (permit_used, confirmation_withdrawn, file_changed or engine_changed: the last two void); end(permit); void(permit,
    code) when a job finds that the file or the program changed while it ran; revoke(key, record=None) the operator withdraws.
    VOID means the confirmation is gone for good: its record is remembered as voided, so that presenting the old file again gives confirmation_voided (or not_confirmed once the caller
    has deleted the record), never a valid verdict; only a new confirmation() makes a new record."""

    def __init__(self, hook: Callable[[str], None] | None = None, max_records: int = MAX_RECORDS):
        self._lock = threading.Lock()
        self._records: OrderedDict[str, _Entry] = OrderedDict()
        self._voided: OrderedDict[str, None] = OrderedDict()
        self._serial = 0
        self._max = max(1, int(max_records))
        self._hook = hook
        self._counts = {"confirm": 0, "verdict": 0, "authorize": 0, "start": 0, "verify": 0, "end": 0, "revoke": 0, "void": 0, "refused": 0}

    # -- bookkeeping
    def _note(self, name: str) -> None:
        with self._lock:
            self._counts[name] += 1
        if self._hook is not None:
            self._hook(name)

    def _refuse(self, code: str, *, void: bool = False) -> FaceError:
        self._note("refused")
        return FaceError(code, void=void)

    def counts(self) -> dict:
        with self._lock:
            return dict(self._counts)

    def _void_locked(self, key: str, ident: str | None) -> None:
        if ident is not None:
            self._voided[ident] = None
            self._voided.move_to_end(ident)
            while len(self._voided) > MAX_VOIDED:
                self._voided.popitem(last=False)
        entry = self._records.get(key)
        if entry is not None and (ident is None or entry.ident == ident):
            del self._records[key]

    def _adopt_locked(self, key: str, binding: Binding, ident: str) -> int:
        entry = self._records.get(key)
        if entry is not None and entry.binding == binding:
            self._records[key] = entry._replace(ident=ident)
            self._records.move_to_end(key)
            return entry.serial
        self._serial += 1
        self._records.pop(key, None)
        while len(self._records) >= self._max:
            self._records.popitem(last=False)
        self._records[key] = _Entry(binding, ident, self._serial)
        return self._serial

    # -- the steps
    def confirm(self, binding: Binding, version, reference, given_utc, *, seen_mark=None, licence_checked: bool = False) -> dict:
        """Keep the operator's confirmation for `binding` and return the record to save. Confirming the same file and program again changes nothing for a job that runs; another file or program
        replaces the confirmation (and ends every permit of the old one). A fresh confirmation also lifts the 'voided' mark of an identical record."""
        if not _valid_binding(binding) or type(licence_checked) is not bool:
            raise FaceError("request_invalid")
        if type(version) is not int or version != CONFIRMATION_VERSION:
            raise self._refuse("confirmation_version")
        if seen_mark is not None and seen_mark != binding.mark():
            raise self._refuse("file_changed")
        if binding.engine is not None and binding.engine.licence_class != "permissive" and not licence_checked:
            raise self._refuse("licence_unchecked")
        try:
            record = confirmation_record(binding, reference=reference, given_utc=given_utc, licence_checked=licence_checked)
        except FaceError as e:
            raise self._refuse(e.code) from None
        ident = record_ident(record)
        with self._lock:
            self._voided.pop(ident, None)
            self._adopt_locked(binding.key, binding, ident)
        self._note("confirm")
        return record

    def revoke(self, key, record=None) -> bool:
        """Withdraw the confirmation of `key` (and remember `record`, the saved one, as voided so that it cannot come back): True when this run of the program held one. Every permit made from
        it is dead at once, also one that runs."""
        if not _valid_key(key):
            raise FaceError("request_invalid")
        try:
            saved = None if record is None else record_ident(record)
        except FaceError:
            saved = None
        with self._lock:
            entry = self._records.pop(key, None)
            for ident in (saved, None if entry is None else entry.ident):
                if ident is not None:
                    self._voided[ident] = None
                    self._voided.move_to_end(ident)
            while len(self._voided) > MAX_VOIDED:
                self._voided.popitem(last=False)
        self._note("revoke")
        return entry is not None

    def verdict(self, key, record, binding_now: Binding) -> Verdict:
        """The judgement of a saved `record` (a dict, or None) for the binding as it is now. Voids the confirmation when it does not apply (see the class text). Reads nothing."""
        if not _valid_key(key) or not _valid_binding(binding_now) or binding_now.key != key:
            raise FaceError("request_invalid")
        self._note("verdict")
        if record is None:
            return Verdict(False, "not_confirmed", SENTENCES["not_confirmed"], False, None)
        try:
            ident = record_ident(record)
            confirmation = parse_confirmation(record)
        except FaceError:
            return Verdict(False, "record_invalid", SENTENCES["record_invalid"], True, None)
        with self._lock:
            if ident in self._voided:
                return Verdict(False, "confirmation_voided", SENTENCES["confirmation_voided"], True, ident)
            code = judge(confirmation, binding_now)
            if code is not None:
                self._void_locked(key, ident)
                self._counts["void"] += 1
                void = True
            else:
                self._adopt_locked(key, binding_now, ident)
                void = False
        if self._hook is not None and code is not None:
            self._hook("void")
        return Verdict(code is None, code, None if code is None else SENTENCES[code], void, ident)

    def check(self, key, record, binding_now: Binding) -> Verdict:
        """verdict() as a refusal: returns the Verdict when it is valid, else raises FaceError(code, void=...)."""
        v = self.verdict(key, record, binding_now)
        if not v.valid:
            raise self._refuse(v.code, void=v.void)
        return v

    def authorize(self, key, record, binding_now: Binding) -> Permit:
        """At the request: a Permit for `key` and `binding_now` when the saved `record` applies to it (check()); decodes and reads nothing."""
        v = self.check(key, record, binding_now)
        with self._lock:
            entry = self._records.get(key)
            if entry is None or entry.ident != v.ident:
                permit = None
            else:
                permit = Permit(self, key, entry.serial, binding_now, v.ident)
        if permit is None:
            raise self._refuse("confirmation_withdrawn")
        self._note("authorize")
        return permit

    def start(self, permit, binding_now: Binding) -> None:
        """At the start of the job, with `binding_now` worked out again on the handle that the job opened. Raises permit_used, confirmation_withdrawn, file_changed or engine_changed (checked in
        that order; the last two void the confirmation); on success the permit is live."""
        if not isinstance(permit, Permit) or permit._gate is not self or not _valid_binding(binding_now):
            raise FaceError("request_invalid")
        code, void = None, False
        with self._lock:
            entry = self._records.get(permit._key)
            if permit._started or permit._ended:
                code = "permit_used"
            elif entry is None or entry.serial != permit._serial:
                code = "confirmation_withdrawn"
            elif binding_now != permit._binding:
                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"
                void = True
                self._void_locked(permit._key, entry.ident)
                self._counts["void"] += 1
            else:
                permit._started = True
        if code is not None:
            if void and self._hook is not None:
                self._hook("void")
            raise self._refuse(code, void=void)
        self._note("start")

    def verify(self, permit, binding_now: Binding) -> None:
        """A job calls this before it keeps a result, with the binding worked out again on the handle that is still open (a file can be overwritten in place while it is read, and the program may
        have been replaced): the permit must still be live AND `binding_now` must be the binding it was started for. Raises not_confirmed (not live: never started, or ended),
        confirmation_withdrawn (withdrawn or replaced meanwhile), file_changed or engine_changed (the binding differs: the confirmation is voided, the permit is dead, `void` is true). Nothing is changed
        when it passes."""
        if not isinstance(permit, Permit) or permit._gate is not self or not _valid_binding(binding_now):
            raise FaceError("request_invalid")
        code, void = None, False
        with self._lock:
            entry = self._records.get(permit._key)
            if not permit._started or permit._ended:
                code = "not_confirmed"
            elif entry is None or entry.serial != permit._serial:
                code = "confirmation_withdrawn"
            elif binding_now != permit._binding:
                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"
                void = True
                permit._ended = True
                self._void_locked(permit._key, entry.ident)
                self._counts["void"] += 1
        if code is not None:
            if void and self._hook is not None:
                self._hook("void")
            raise self._refuse(code, void=void)
        self._note("verify")

    def void(self, permit, code: str = "file_changed") -> None:
        """A job found that the file or the program changed while it ran: the confirmation is voided and the permit is dead at once. `code` is file_changed or engine_changed."""
        if not isinstance(permit, Permit) or permit._gate is not self or code not in ("file_changed", "engine_changed"):
            raise FaceError("request_invalid")
        with self._lock:
            permit._ended = True
            self._void_locked(permit._key, permit._ident)
            self._counts["void"] += 1
        if self._hook is not None:
            self._hook("void")

    def end(self, permit) -> None:
        """The job is over (finished, failed or stopped): the permit is dead. Calling it twice does no harm."""
        if isinstance(permit, Permit) and permit._gate is self:
            with self._lock:
                permit._ended = True
            self._note("end")

    def _live(self, permit: Permit) -> bool:
        with self._lock:
            entry = self._records.get(permit._key)
            return permit._started and not permit._ended and entry is not None and entry.serial == permit._serial
