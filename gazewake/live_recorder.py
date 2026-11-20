"""Live recording: the folder of one session, the raw record that is written while it runs, and the files for the viewer that are made from it. Standard library only.
Nothing happens when this module is imported (no thread, no file, no folder, no console line). There is no real clock in it: the program passes a clock object, and every call
that depends on time can be given the time (`now_ns`) instead, so that the tests step time by hand and never sleep. The disk is reached through ONE small object
(RealFiles; the tests hand in one that counts the calls and fails on demand). The recorder starts no thread: the hub calls append_samples / append_gaps from its source
threads and tick() from its watchdog, at least once a second.

WHERE THINGS ARE. Everything lies below <home>/live/sessions/<YYYYMMDD-HHMMSS>/ ("home" is GazeWake's own folder; the name of a session is its UTC start time, with -2, -3 ...
when two start in the same second; it carries no label and no personal data). Nothing is written anywhere else (the home folder and `live` are made when the first recording
starts; reading and listing never create anything):
    session.json                      the summary: written first, rewritten every 5 s (the heartbeat), and last at the end (atomic: the old file stays until the new one is whole)
    gaps.csv                          one line per gap of every source (stream, kind, t_start_ns, t_end_ns, missing_estimate, note); only ever added to
    streams/<stem>.raw.csv            the record of one source, one line per row, only ever added to (the source of truth; never changed after the recording)
    signals/<stem>.csv                what the viewer reads (made at the end, and again by rebuild()); <stem>_p001.csv ... when a session is cut into parts
<stem> is 'simulated_<id>' for made-up data and 'untested_<kind>_<id>' for every real kind (live.stem_for), within 40 characters, so that the group the viewer shows
('Imported: simulated_sine') says what the data are.

THE RAW LINE. Plain ASCII, "\\n" at the end of every line, a header line first:  seq,arrival_ns,device_seq,device_t_ns,t_ns,flags,c1,...,cN
seq counts the rows of this file from 0; device_seq and device_t_ns are empty when the device gave none; flags is live.flags_to_text; every value is live.format_value (empty =
no value). A line is COMPLETE when it ends with "\\n", has exactly the right number of cells and every cell reads back. Anything else is not: a last line cut in the middle (the
program or the PC stopped while it was written) is left out, and so is a damaged line inside the file (counted, and said in the notes). The record is not changed afterwards.

WHEN THE DISK IS TOUCHED. Rows wait in memory; they are written to the file at most one second after they were added (FLUSH_S) and the files are forced to the disk (fsync) at
most five seconds after that (SYNC_S): a closed window loses at most about a second of rows, a power cut at most about six. The summary is rewritten every HEARTBEAT_S and the
free space is looked at every DISK_CHECK_S: below DISK_STOP_MB the recording STOPS ITSELF (it keeps what it has, says so in a plain sentence, and refuses more rows); the same
when the disk refuses a write. A full disk never raises into a source's thread: append_* returns False and `problem` holds the sentence.

THE FILES FOR THE VIEWER are derived from the raw record by ONE function (at stop() and in rebuild(), so that both give the same bytes): the complete lines, the rows live.export_rows
keeps (not duplicate, not late), one empty row at the start of each gap (it breaks the line in the viewer, see live.py), in parts that the importer reads whole (at most
PART_MAX_ROWS rows, PART_MAX_CELLS numbers, PART_MAX_BYTES bytes; counted while writing). A gap row is only ever written BETWEEN two rows of values of the same part: a part never
begins or ends with one (a file of nothing but empty rows is refused by the importer), and a gap that falls on the cut between two parts stays in gaps.csv. A part is
written under a temporary name and swapped in; the parts of an earlier export of the same source are removed first, so that none is left over to be imported twice.

A SOURCE STARTED AGAIN inside a recording (the hub makes a new live.Stream for every start, which cannot see the hole before its first row): Recorder.new_run(id) says so, and the
next row of that source then closes a 'disconnect' gap that starts at the last row before it.

AN INTERRUPTED SESSION is one whose summary still says 'recording' while no recorder in this program owns it (the program was closed, crashed, or the PC lost power). list_sessions()
shows it as 'interrupted' (and says `maybe_running` when its heartbeat is at most RUNNING_S old: another GazeWake window may still be writing it); rebuild() makes its files for the
viewer from the complete lines. A session's id from the page is checked against a strict pattern before anything is opened, and the stems of the files are worked out again from
kind and id, never taken from the summary file.

HONESTY. Every stream carries live.verification(kind) (only 'simulated' is 'synthetic'; every real kind is 'unverified'); the summary says whether any made-up or untested data are
in the session. No sentence here names a device; labels come from live.json only. No answer holds a path, an address or a name of a device.
"""
from __future__ import annotations

import csv
import datetime as dt
import errno
import io
import json
import os
import re
import shutil
import stat
import threading
from pathlib import Path
from typing import Iterable, Iterator, Mapping, NamedTuple, Sequence

from . import __version__, live, signals
from .annotations import StoreError, atomic_write, check_folder, _replace as _replace_file

__all__ = [
    "RecorderError", "CODES", "not_recording", "Recorder", "RealFiles", "AppendFile", "PartLimits", "StreamSpec",
    "list_sessions", "session_summary", "rebuild", "signal_files", "check_session_id", "session_id_for", "live_folder", "sessions_folder",
    "parse_raw_line", "raw_header", "raw_line", "read_raw", "read_gaps", "gap_lines",
    "FORMAT_VERSION", "LIVE_FOLDER", "SESSIONS_FOLDER", "MANIFEST", "GAPS_FILE", "RAW_FOLDER", "SIGNALS_FOLDER", "RAW_SUFFIX", "RAW_COLUMNS", "STOP_REASONS",
    "FLUSH_S", "SYNC_S", "HEARTBEAT_S", "DISK_CHECK_S", "RUNNING_S", "WRITE_EARLY_BYTES", "MAX_PENDING_BYTES", "MAX_LINE_BYTES", "MAX_MANIFEST_BYTES", "MAX_LISTED", "DRIFT_NOTE_MS",
    "STATES", "SIGNALS_STATES",
]

NS = 1_000_000_000
FORMAT_VERSION = 1
LIVE_FOLDER = "live"
SESSIONS_FOLDER = "sessions"
MANIFEST = "session.json"
GAPS_FILE = "gaps.csv"
RAW_FOLDER = "streams"
SIGNALS_FOLDER = "signals"
RAW_SUFFIX = ".raw.csv"
RAW_COLUMNS = ("seq", "arrival_ns", "device_seq", "device_t_ns", "t_ns", "flags")

FLUSH_S = 1                      # rows are written to the file at least this often ...
SYNC_S = 5                       # ... and forced to the disk at least this often
HEARTBEAT_S = 5                  # the summary is rewritten this often while recording
DISK_CHECK_S = 5                 # the free space is looked at this often while recording
RUNNING_S = 30                   # a summary that says 'recording' and was written at most this long ago may belong to a recording that still runs
WRITE_EARLY_BYTES = 256 * 1024   # waiting rows are written at once when they take this much memory
MAX_PENDING_BYTES = 32 * 1024 * 1024    # rows that wait for a slow disk: more than this are not kept (and counted)
MAX_LINE_BYTES = 8192            # a raw line is at most 6 + 60 x 25 + some bytes; a longer one is damaged
MAX_MANIFEST_BYTES = 1_000_000   # a bigger summary file is not read
MAX_LISTED = 200                 # sessions in a list: the newest
DRIFT_NOTE_MS = 50               # the PC clock moved by at least this much during a recording: say so
CHUNK = 1 << 20
STATES = ("recording", "closed", "interrupted", "damaged")
SIGNALS_STATES = ("none", "ready", "failed")
STOP_REASONS = ("user", "exit", "disk_low", "write_error", "interrupted")
_USER_REASONS = ("user", "exit")
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_SESSION_ID = re.compile(r"[0-9]{8}-[0-9]{6}(?:-(?:[2-9]|[1-9][0-9]))?")
_ID = re.compile(r"[a-z][a-z0-9_]{0,23}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_LABEL_BAD = re.compile(r"[\[\],;\"]")
_WHOLE = re.compile(r"-?[0-9]{1,19}")
_COUNT = re.compile(r"[0-9]{1,15}")
_FLOAT = re.compile(r"-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[-+]?[0-9]+)?")
_PART_FILE = "{stem}.p{n}.tmp"
_GAPS_HEADER = ",".join(live.GAP_COLUMNS)

# ---------------------------------------------------------------------------------------------------------------------------------
# errors and the sentences of this module
# ---------------------------------------------------------------------------------------------------------------------------------
CODES = ("no_sources", "too_many_sources", "source_invalid", "duplicate_source", "name_clash", "bad_label", "clock_invalid", "unknown_stream", "bad_session_id", "unknown_session",
         "limits_invalid", "bad_reason", "not_recording", "session_active", "session_damaged", "folder_invalid", "disk_low", "disk_unknown", "not_saved", "not_readable")

TEXT_NO_SOURCES = "Choose at least one source to record."
TEXT_TOO_MANY = f"A recording can hold at most {live.MAX_SOURCES} sources."
TEXT_BAD_SOURCE = "A source of the recording is not usable. Check it in live.json."
TEXT_DUPLICATE = "Two sources have the same id, so nothing was started."
TEXT_CLASH = "Two sources would write files with the same name, so nothing was started. Change one of the ids in live.json."
TEXT_BAD_LABEL = f"The label must be text of at most {live.LABEL_MAX} characters, without line breaks."
TEXT_BAD_CLOCK = "The clock of the recording is not usable."
TEXT_UNKNOWN_STREAM = "That source is not part of this recording."
TEXT_BAD_ID = "That is not the name of a live session. Choose one from the list."
TEXT_NO_SESSION = "GazeWake has no live session like that. Choose one from the list."
TEXT_BAD_LIMITS = "The sizes of a part of a session are not usable."
TEXT_BAD_REASON = "That way of stopping is not one GazeWake knows."
TEXT_NOT_RECORDING = "No live recording is running."
TEXT_ACTIVE = "This session is still recording. Stop it first."
TEXT_DAMAGED = "The summary file of this session is damaged, so GazeWake cannot rebuild it."
TEXT_FOLDER = "GazeWake cannot keep live recordings in its own folder (it may be on a network drive, or inside the program folder)."
TEXT_DISK_UNKNOWN = "GazeWake could not find out how much space is free on the disk, so the recording was not started."
TEXT_NOT_SAVED = "GazeWake could not save the live recording (the folder may be read-only, full, or on a drive that was disconnected)."
TEXT_NOT_READABLE = "The saved live sessions cannot be read (no permission, or the drive is not there)."
TEXT_WRITE_FAILED = "GazeWake could not save to the disk, so the recording was stopped. What was saved before is safe."
TEXT_DISK_FULL = "The disk is full, so the recording was stopped. What was saved before is safe. Free some space, then rebuild the session or start a new one."
TEXT_SUMMARY_NOT_SAVED = "GazeWake could not save the summary of the recording. The recorded values are safe; use Rebuild on the session to finish it."
STOP_TEXT = {
    "user": "You stopped the recording.",
    "exit": "GazeWake was closed while recording. The recording was saved.",
    "disk_low": None,                       # the sentence of live.disk_problem is kept as the problem
    "write_error": TEXT_WRITE_FAILED,
    "interrupted": "The recording was cut off, for example by a power cut or a closed window. GazeWake rebuilt the files from the lines that were saved.",
}
NOTE_NO_VALUES = "No values arrived from this source, so there is no file for the viewer."
NOTE_CUT = "The last line of the raw record was cut off and left out."
NOTE_CUT_GAPS = "The last line of the list of gaps was cut off and left out."
NOTE_GAPS_UNREADABLE = "The list of gaps could not be read, so the gaps are not marked in the files for the viewer."
NOTE_RAW_UNREADABLE = "The raw record of this source could not be read, so there is no file for the viewer."
NOTE_SIGNALS_FAILED = "The files for the viewer could not be made (the disk may be full). The raw record is safe: use Rebuild on the session after freeing some space."
NOTE_TOO_MANY_PARTS = f"The session would need more than {live.MAX_PARTS} files for the viewer, so none was made. Record shorter sessions."


def note_damaged(n: int, what: str = "raw record") -> str:
    return f"{n} line{'s' if n != 1 else ''} of the {what} could not be read and {'were' if n != 1 else 'was'} left out."


def note_unordered(n: int) -> str:
    return f"{n} row{'s' if n != 1 else ''} had a time that was not later than the row before, so {'they were' if n != 1 else 'it was'} left out of the files for the viewer."


def note_empty_channel(channel: int, part_name: str | None) -> str:
    where = f"the file {part_name}" if part_name else "the file"
    return f"Channel {channel} had no numbers in {where}, so the viewer leaves it out."


def note_not_saved(n: int) -> str:
    return f"{n} row{'s' if n != 1 else ''} could not be saved, because the disk was too slow or the recording had stopped."


def note_drift(ms: int) -> str:
    return f"The PC clock changed by {ms} ms during this recording; the times in the files are as at the start."


class RecorderError(ValueError):
    """A refusal with ONE plain sentence (`str(e)`), a short snake_case `code` (CODES) and the HTTP `status` a route answers with: 400 (wrong as it stands), 409 (clashes with the
    state), 412 (a condition is not met: low disk, a folder that may not be used), 500 (the disk failed). Never 403 or 404 (docs/INTERFACES.md section 9). The sentence never holds
    a path, an address or a name typed by someone. NOTE: a ValueError, like live.LiveError: never catch a bare ValueError around a call into this module."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


def not_recording() -> RecorderError:
    """The refusal a route raises when a request needs a running recording and there is none (409). It lives here so that the sentence and the status exist once."""
    return RecorderError("not_recording", TEXT_NOT_RECORDING, 409)


# ---------------------------------------------------------------------------------------------------------------------------------
# the disk, as the recorder sees it
# ---------------------------------------------------------------------------------------------------------------------------------
class AppendFile:
    """One file that is only ever added to. write() hands bytes to the operating system (no buffering of its own: the recorder decides when), sync() forces them to the disk."""

    def __init__(self, path):
        self._f = open(path, "ab", buffering=0)
        self.size = os.fstat(self._f.fileno()).st_size

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        while len(view):
            n = self._f.write(view)
            if not n:
                raise OSError(errno.EIO, "no progress")
            view = view[n:]
        self.size += len(data)

    def sync(self) -> None:
        os.fsync(self._f.fileno())

    def close(self) -> None:
        self._f.close()


READ_TRIES = 5                                          # a file that is being replaced (the summary, every 5 s) may be refused to a reader for a moment on Windows: it is tried this often


def _pause(seconds: float) -> None:
    threading.Event().wait(seconds)                     # a wait on an event that nobody sets is a pause (this module reads no clock and imports no time module); tests replace it


def _read_retrying(fn):
    """fn(), tried READ_TRIES times when the system says 'no permission' (a file that is replaced at this moment; waits of 0.02, 0.04, 0.06, 0.08 s between the tries)."""
    for attempt in range(READ_TRIES):
        try:
            return fn()
        except PermissionError:
            if attempt == READ_TRIES - 1:
                raise
            _pause(0.02 * (attempt + 1))


class RealFiles:
    """The disk. Every file operation of the recorder goes through one of these methods, so that a test can count them, make them fail, or keep them away from a real folder."""

    def makedirs(self, path) -> None:
        os.makedirs(path, exist_ok=True)

    def mkdir(self, path) -> None:
        os.mkdir(path)                                      # FileExistsError when it is there already

    def open_append(self, path) -> AppendFile:
        return AppendFile(path)

    def write_atomic(self, path, data: bytes) -> None:
        atomic_write(Path(path), data)

    def read_bytes(self, path, limit: int) -> bytes | None:
        """At most limit + 1 bytes of the file, or None when there is no such file."""
        def read():
            with open(path, "rb") as f:
                return f.read(limit + 1)
        try:
            return _read_retrying(read)
        except FileNotFoundError:
            return None

    def open_read(self, path):
        try:
            return _read_retrying(lambda: open(path, "rb"))
        except FileNotFoundError:
            return None

    def _names(self, path, want_dirs: bool) -> list[str]:
        out = []
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if getattr(st, "st_file_attributes", 0) & _REPARSE or stat.S_ISLNK(st.st_mode):
                        continue                            # a link or a junction is never followed
                    if (stat.S_ISDIR(st.st_mode) if want_dirs else stat.S_ISREG(st.st_mode)):
                        out.append(e.name)
        except (FileNotFoundError, NotADirectoryError):
            return []
        return sorted(out)

    def list_dirs(self, path) -> list[str]:
        return self._names(path, True)

    def list_files(self, path) -> list[str]:
        return self._names(path, False)

    def replace(self, src, dst) -> None:
        _replace_file(str(src), Path(dst))

    def remove(self, path) -> None:
        os.unlink(path)

    def rmtree(self, path) -> None:
        shutil.rmtree(path)

    def free_bytes(self, path) -> int:
        probe = Path(path)
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        return shutil.disk_usage(probe).free


class PartLimits(NamedTuple):
    """How big one file for the viewer may be (the importer reads 2,000,000 rows, 4,000,000 numbers and 50 MB). The defaults are live.PART_MAX_*; the tests hand in small ones."""
    max_rows: int = live.PART_MAX_ROWS
    max_cells: int = live.PART_MAX_CELLS
    max_bytes: int = live.PART_MAX_BYTES


class StreamSpec(NamedTuple):
    """What the recorder keeps of one source: id, kind, label (from live.json), stem (live.stem_for), channels (tuple of live.Channel), nominal rate, where the times come from."""
    id: str
    kind: str
    label: str
    stem: str
    channels: tuple
    rate_hz: float | None
    time_basis: str
    simulated: bool


# ---------------------------------------------------------------------------------------------------------------------------------
# checks of what comes in
# ---------------------------------------------------------------------------------------------------------------------------------
def _is_int(x, lo: int, hi: int) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and lo <= x <= hi


def _text_ok(value, max_chars: int, *, allow_empty: bool = False) -> bool:
    if not isinstance(value, str) or (not value and not allow_empty) or len(value) > max_chars or _CONTROL.search(value):
        return False
    try:
        value.encode("utf-8")                               # a lone surrogate cannot be written to a file
    except UnicodeEncodeError:
        return False
    return True


def _check_label(label) -> str:
    if not _text_ok(label, live.LABEL_MAX, allow_empty=True):
        raise RecorderError("bad_label", TEXT_BAD_LABEL)
    return label


def _check_now(now_ns) -> int | None:
    if now_ns is not None and not _is_int(now_ns, 0, 1 << 62):
        raise RecorderError("clock_invalid", TEXT_BAD_CLOCK)
    return now_ns


def check_session_id(session_id) -> str:
    """The id of a session (the name of its folder) when it has the strict shape YYYYMMDD-HHMMSS with an optional -2 ... -99; RecorderError("bad_session_id") otherwise."""
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise RecorderError("bad_session_id", TEXT_BAD_ID)
    return session_id


def session_id_for(now_ns: int) -> str:
    """'YYYYMMDD-HHMMSS' (UTC) of a time in nanoseconds since 1970."""
    if not _is_int(now_ns, 0, 253_402_300_799 * NS):
        raise RecorderError("clock_invalid", TEXT_BAD_CLOCK)
    return dt.datetime.fromtimestamp(now_ns // NS, dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def _utc_text(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns // NS, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_channels(channels) -> tuple:
    """The channels as live.Channel tuples, or ValueError: ids c1 ... cN by place, labels and units that the importer reads back exactly as written."""
    if not isinstance(channels, (list, tuple)) or not 1 <= len(channels) <= live.MAX_CHANNELS:
        raise ValueError("channels")
    out, seen = [], set()
    for i, c in enumerate(channels, 1):
        cid, label, unit = c.id, c.label, c.unit
        if cid != f"c{i}" or not _text_ok(label, live.LABEL_MAX) or not _text_ok(unit, live.UNIT_MAX, allow_empty=True):
            raise ValueError("channel")
        if _LABEL_BAD.search(label) or _LABEL_BAD.search(unit) or label[0] in "=+-@" or label != " ".join(label.split()) or unit != " ".join(unit.split()):
            raise ValueError("channel text")
        cell = live.header_cell(label, unit)
        folded = " ".join(label.lower().split())
        if folded in signals.TIME_NAMES or " ".join(cell.lower().split()) in signals.TIME_NAMES or signals._split_header(cell, i) != (label, unit) or folded in seen:
            raise ValueError("channel label")
        seen.add(folded)
        out.append(live.Channel(cid, label, unit))
    return tuple(out)


def _make_spec(cfg, time_basis: str) -> StreamSpec:
    """A StreamSpec from a live.SourceConfig-like object; the stem is worked out again here. ValueError when anything is not as live.json would have made it."""
    kind, sid = cfg.kind, cfg.id
    if kind not in live.KINDS or not isinstance(sid, str) or not _ID.fullmatch(sid) or len(sid) > live.max_id_length(kind):
        raise ValueError("kind or id")
    stem = live.stem_for(kind, sid)
    if len(stem) > live.STEM_MAX or signals.display_stem(stem) != stem or time_basis not in live.TIME_BASES:
        raise ValueError("stem")
    label = cfg.label
    if not _text_ok(label, live.LABEL_MAX):
        raise ValueError("label")
    rate = cfg.rate_hz
    if rate is not None and not (isinstance(rate, (int, float)) and not isinstance(rate, bool) and 0 < rate <= live.MAX_SAMPLE_RATE_HZ):
        raise ValueError("rate")
    return StreamSpec(sid, kind, label, stem, _check_channels(cfg.channels), None if rate is None else float(rate), time_basis, kind == "simulated")


def _stems_clash(specs: Sequence[StreamSpec]) -> bool:
    """Two sources whose file names could be the same: equal stems, or one stem that is the other plus the ending of a part."""
    for a in specs:
        for b in specs:
            if a is not b and (a.stem == b.stem or re.fullmatch(re.escape(a.stem) + r"_p[0-9]{3}", b.stem)):
                return True
    return False


def _specs_from_sources(sources, time_bases) -> list[StreamSpec]:
    try:
        listed = list(sources)
    except TypeError:
        raise RecorderError("source_invalid", TEXT_BAD_SOURCE) from None
    if not listed:
        raise RecorderError("no_sources", TEXT_NO_SOURCES)
    if len(listed) > live.MAX_SOURCES:
        raise RecorderError("too_many_sources", TEXT_TOO_MANY)
    bases = time_bases if isinstance(time_bases, Mapping) else {}
    specs = []
    for cfg in listed:
        try:
            specs.append(_make_spec(cfg, bases.get(cfg.id, "arrival")))
        except (ValueError, TypeError, AttributeError, KeyError):           # a ValueError here is our own check or the Channel check: the source is not usable
            raise RecorderError("source_invalid", TEXT_BAD_SOURCE) from None
    if len({s.id for s in specs}) != len(specs):
        raise RecorderError("duplicate_source", TEXT_DUPLICATE)
    if _stems_clash(specs):
        raise RecorderError("name_clash", TEXT_CLASH)
    return specs


def _check_limits(limits) -> PartLimits:
    if limits is None:
        return PartLimits()
    if not isinstance(limits, PartLimits) or not all(_is_int(v, 1, 1 << 50) for v in limits):
        raise RecorderError("limits_invalid", TEXT_BAD_LIMITS)
    return limits


def live_folder(home) -> Path:
    """<home>/live, after refusing a network folder and a place inside the program folder. Nothing is made. RecorderError("folder_invalid") (412) otherwise."""
    try:
        return check_folder(Path(home) / LIVE_FOLDER)
    except (StoreError, TypeError, ValueError, OSError):
        raise RecorderError("folder_invalid", TEXT_FOLDER, 412) from None


def sessions_folder(home) -> Path:
    return live_folder(home) / SESSIONS_FOLDER


# ---------------------------------------------------------------------------------------------------------------------------------
# the raw line
# ---------------------------------------------------------------------------------------------------------------------------------
def raw_header(n_channels: int) -> bytes:
    """The header line of a raw file (with its "\\n")."""
    return (",".join(RAW_COLUMNS + tuple(f"c{i}" for i in range(1, n_channels + 1))) + "\n").encode("ascii")


def _cell(x) -> str:
    try:
        return live.format_value(x)
    except live.LiveError:
        return ""                                           # a value that is not a finite number is an empty cell


def raw_line(seq: int, s: live.Sample) -> bytes:
    """The raw line of one Sample (with its "\\n"). A value that is not a finite number is written as an empty cell."""
    cells = [str(seq), str(s.arrival_ns), "" if s.device_seq is None else str(s.device_seq), "" if s.device_t_ns is None else str(s.device_t_ns), str(s.t_ns),
             live.flags_to_text(s.flags)]
    cells.extend(_cell(v) for v in s.values)
    return (",".join(cells) + "\n").encode("ascii")


def parse_raw_line(line: bytes, n_channels: int) -> live.Sample | None:
    """The Sample of one COMPLETE line (without its "\\n"), or None when the line is not a line this module wrote: not ASCII, the wrong number of cells, a number that does not
    read back, a flag that is not known, a value that is not a finite number. The seq cell is not returned (the order of the lines is the order of the rows)."""
    if len(line) > MAX_LINE_BYTES:
        return None
    try:
        text = line.decode("ascii")
    except UnicodeDecodeError:
        return None
    cells = text.split(",")
    if len(cells) != len(RAW_COLUMNS) + n_channels:
        return None
    seq, arrival, dseq, dev, t, flags = cells[:6]
    if not _COUNT.fullmatch(seq) or not _WHOLE.fullmatch(arrival) or not _WHOLE.fullmatch(t) or (dseq and not _COUNT.fullmatch(dseq)) or (dev and not _WHOLE.fullmatch(dev)):
        return None
    try:
        f = live.flags_from_text(flags)
    except live.LiveError:
        return None
    values = []
    for c in cells[6:]:
        if not c:
            values.append(None)
            continue
        if len(c) > 32 or not _FLOAT.fullmatch(c):
            return None
        x = float(c)
        if x - x != 0.0:                                    # inf or nan
            return None
        values.append(x)
    big = 1 << 62
    nums = (int(arrival), int(t), int(dseq) if dseq else 0, int(dev) if dev else 0)
    if any(abs(v) > big for v in nums):
        return None
    return live.Sample(int(t), tuple(values), f, int(arrival), int(dseq) if dseq else None, int(dev) if dev else None)


class _Lines:
    """The lines of a file that was written by appending: reads in chunks, never holds more than a chunk and one line. `damaged` counts lines that were longer than the limit;
    `cut` is True when the file ends in the middle of a line (the bytes after the last "\\n" are left out)."""

    def __init__(self, f):
        self.f, self.damaged, self.cut = f, 0, False

    def __iter__(self) -> Iterator[bytes | None]:
        """Complete lines without their "\\n"; None stands for a line that was too long to be one of ours."""
        buf, skipping = b"", False
        while True:
            chunk = self.f.read(CHUNK)
            if not chunk:
                break
            parts = (buf + chunk).split(b"\n")
            buf = parts.pop()
            for p in parts:
                if skipping:
                    skipping = False
                    yield None
                elif len(p) > MAX_LINE_BYTES:
                    yield None
                else:
                    yield p
            if len(buf) > MAX_LINE_BYTES:
                buf, skipping = b"", True
        self.cut = bool(buf) or skipping


def read_raw(f, n_channels: int, stats: dict | None = None) -> Iterator[live.Sample]:
    """The Samples of a raw file `f` (opened for reading in binary), in the order written: only complete lines that read back. A header that is not the header of this module
    gives nothing. `stats` (a dict) receives: lines (complete lines that were Samples), damaged (complete lines that were not), cut (the file ended in the middle of a line),
    header_ok."""
    stats = stats if stats is not None else {}
    stats.update(lines=0, damaged=0, cut=False, header_ok=False)
    lines = _Lines(f)
    first = True
    for line in lines:
        if first:
            first = False
            stats["header_ok"] = line == raw_header(n_channels)[:-1]
            if not stats["header_ok"]:
                break
            continue
        s = None if line is None else parse_raw_line(line, n_channels)
        if s is None:
            stats["damaged"] += 1
            continue
        stats["lines"] += 1
        yield s
    stats["cut"] = lines.cut


def gap_lines(stream_id: str, gaps: Iterable[live.Gap]) -> bytes:
    """The lines of gaps.csv for some gaps (csv quoting, "\\n" at the end of every line)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for g in gaps:
        w.writerow(live.gap_row(stream_id, g))
    return buf.getvalue().encode("utf-8")


def read_gaps(f, stream_ids: Iterable[str], stats: dict | None = None) -> dict[str, list[live.Gap]]:
    """The gaps of a gaps.csv `f` (binary), per stream id: only complete lines that live.gap_from_row accepts (a line cut in the middle, a line of an unknown stream, a damaged
    line are left out). `stats`: lines, damaged, cut, header_ok."""
    stats = stats if stats is not None else {}
    stats.update(lines=0, damaged=0, cut=False, header_ok=False)
    known = set(stream_ids)
    out: dict[str, list[live.Gap]] = {i: [] for i in known}
    lines = _Lines(f)
    first = True
    for line in lines:
        if first:
            first = False
            stats["header_ok"] = line == _GAPS_HEADER.encode("ascii")
            if not stats["header_ok"]:
                break
            continue
        try:
            if line is None:
                raise ValueError("long")
            row = next(csv.reader([line.decode("utf-8")]))
            if row[0] not in known:
                raise ValueError("stream")
            gap = live.gap_from_row(row[1:])
        except (ValueError, UnicodeDecodeError, StopIteration, IndexError, csv.Error):           # LiveError is a ValueError: any line that is not a gap of ours
            stats["damaged"] += 1
            continue
        stats["lines"] += 1
        out[row[0]].append(gap)
    stats["cut"] = lines.cut
    return {i: live.merge_gaps(found) for i, found in out.items()}                 # one hole, one gap: a source stopped and started again inside a recording says the same hole twice


# ---------------------------------------------------------------------------------------------------------------------------------
# the files for the viewer
# ---------------------------------------------------------------------------------------------------------------------------------
def _old_signal_names(names: Iterable[str], stem: str) -> list[str]:
    pattern = re.compile(re.escape(stem) + r"(?:_p[0-9]{3})?\.csv")
    return [n for n in names if pattern.fullmatch(n)]


class _PartWriter:
    """One part of a signals file under a temporary name: counts rows and bytes as it writes."""

    def __init__(self, files, path: Path, header: bytes, n_channels: int):
        self.files, self.path, self.n = files, path, n_channels
        self.rows = self.data_rows = 0
        self.bytes = len(header)
        self.has_number = [False] * n_channels
        self._chunks = [header]
        self._size = len(header)
        try:
            files.remove(path)
        except FileNotFoundError:
            pass
        self.handle = files.open_append(path)

    def add(self, line: bytes, values) -> None:
        self._chunks.append(line)
        self._size += len(line)
        self.bytes += len(line)
        self.rows += 1
        if values is not None:
            self.data_rows += 1
            for j, v in enumerate(values):
                if v is not None:
                    self.has_number[j] = True
        if self._size >= 1 << 16:
            self._flush()

    def _flush(self) -> None:
        if self._chunks:
            self.handle.write(b"".join(self._chunks))
            self._chunks, self._size = [], 0

    def close(self) -> None:
        try:
            self._flush()
            self.handle.sync()
        finally:
            self.handle.close()


def _derive_stream(files, session_dir: Path, spec: StreamSpec, gaps: list[live.Gap], limits: PartLimits) -> dict:
    """The files for the viewer of ONE source, made from its raw record and its gaps. Returns the numbers and notes that go into the summary. Writes only below
    <session>/signals. Raises OSError when the disk fails; the caller turns that into the 'failed' state."""
    n = len(spec.channels)
    raw_path = session_dir / RAW_FOLDER / (spec.stem + RAW_SUFFIX)
    signals_dir = session_dir / SIGNALS_FOLDER
    result = {"raw_rows": 0, "damaged_lines": 0, "cut": False, "duplicates": 0, "late": 0, "repaired": 0, "empty_cells": 0, "unordered": 0, "data_rows": 0, "gap_rows": 0, "exported_rows": 0,
              "parts": [], "first_t_ns": None, "last_t_ns": None, "gaps": {}, "gap_count": len(gaps), "missing": sum(g.missing or 0 for g in gaps), "notes": []}
    for g in gaps:
        result["gaps"][g.kind] = result["gaps"].get(g.kind, 0) + 1
    notes = result["notes"]
    f = files.open_read(raw_path)
    if f is None:
        notes.append(NOTE_RAW_UNREADABLE)
        _remove_old(files, signals_dir, spec.stem, keep=())
        return result
    stats: dict = {}
    header = (",".join(live.signals_header(spec.channels)) + "\r\n").encode("utf-8")
    try:
        cap = live.rows_per_part(n, 1, len(header), max_rows=limits.max_rows, max_cells=limits.max_cells, max_bytes=limits.max_bytes)
    except live.LiveError:
        f.close()
        raise RecorderError("limits_invalid", TEXT_BAD_LIMITS) from None
    files.makedirs(signals_dir)
    parts: list[_PartWriter] = []
    cur: _PartWriter | None = None
    pending_gap: bytes | None = None
    offered = [0]                                           # rows that may go into the files (not duplicate, not late): export_rows leaves out those whose time is not later than the row before

    def samples() -> Iterator[live.Sample]:
        for s in read_raw(f, n, stats):
            if s.flags & live.FLAG_DUPLICATE:
                result["duplicates"] += 1
            if s.flags & live.FLAG_LATE:
                result["late"] += 1
            if s.flags & live.FLAG_REPAIRED:
                result["repaired"] += 1
            result["empty_cells"] += sum(v is None for v in s.values)
            if live.is_exportable(s):
                offered[0] += 1
            yield s

    try:
        for t, values in live.export_rows(samples(), gaps):
            if values is None:                              # a gap row: only between two rows of values of one part
                if cur is not None and cur.data_rows and pending_gap is None:
                    pending_gap = (str(t) + "," * n + "\r\n").encode("ascii")
                continue
            line = (",".join([str(t)] + [live.format_value(v) for v in values]) + "\r\n").encode("utf-8")
            extra = len(pending_gap) if pending_gap is not None else 0
            if cur is None or cur.rows + (2 if pending_gap is not None else 1) > cap or cur.bytes + extra + len(line) > limits.max_bytes:
                if cur is not None:
                    cur.close()
                cur = _PartWriter(files, signals_dir / _PART_FILE.format(stem=spec.stem, n=len(parts) + 1), header, n)
                parts.append(cur)
                pending_gap = None
            if pending_gap is not None:
                cur.add(pending_gap, None)
                pending_gap = None
            cur.add(line, values)
            if result["first_t_ns"] is None:
                result["first_t_ns"] = t
            result["last_t_ns"] = t
        if cur is not None:
            cur.close()
    except BaseException:
        for p in parts:
            try:
                p.handle.close()
            except OSError:
                pass
            try:
                files.remove(p.path)
            except OSError:
                pass
        raise
    finally:
        f.close()
    result["raw_rows"], result["damaged_lines"], result["cut"] = stats.get("lines", 0), stats.get("damaged", 0), bool(stats.get("cut"))
    result["unordered"] = offered[0] - sum(p.data_rows for p in parts)
    if result["unordered"]:
        notes.append(note_unordered(result["unordered"]))
    if not stats.get("header_ok", False) and not parts:
        notes.append(NOTE_RAW_UNREADABLE)
    if result["damaged_lines"]:
        notes.append(note_damaged(result["damaged_lines"]))
    if result["cut"]:
        notes.append(NOTE_CUT)
    total = len(parts)
    if total > live.MAX_PARTS:
        for p in parts:
            files.remove(p.path)
        notes.append(NOTE_TOO_MANY_PARTS)
        _remove_old(files, signals_dir, spec.stem, keep=())
        return result
    finals = []
    for k, p in enumerate(parts, 1):
        name = live.part_stem(spec.stem, k, total)
        finals.append((p, name))
        result["parts"].append({"name": name, "rows": p.rows})
        result["data_rows"] += p.data_rows
        result["gap_rows"] += p.rows - p.data_rows
        for j, ok in enumerate(p.has_number, 1):
            if not ok:
                notes.append(note_empty_channel(j, name + ".csv" if total > 1 else None))
    result["exported_rows"] = result["data_rows"] + result["gap_rows"]
    if not parts and stats.get("header_ok", False):
        notes.append(NOTE_NO_VALUES)
    biggest = max((p.rows for p in parts), default=0)
    size_note = live.browser_size_note(biggest, n)
    if size_note:
        notes.append(size_note)
    _remove_old(files, signals_dir, spec.stem, keep=())     # the parts of an earlier export of this source go first, so that none is left over
    for p, name in finals:
        files.replace(p.path, signals_dir / (name + ".csv"))
    return result


def _remove_old(files, signals_dir: Path, stem: str, keep) -> None:
    for name in _old_signal_names(files.list_files(signals_dir), stem):
        if name not in keep:
            files.remove(signals_dir / name)


def _derive_session(files, session_dir: Path, specs: Sequence[StreamSpec], limits: PartLimits) -> tuple[dict, list]:
    """(results per source id, notes about the session): the files for the viewer of every source of a session, from its raw records and gaps.csv. The same function serves
    stop() and rebuild()."""
    stats: dict = {}
    notes: list[str] = []
    f = files.open_read(session_dir / GAPS_FILE)
    if f is None:
        gaps = {s.id: [] for s in specs}
        notes.append(NOTE_GAPS_UNREADABLE)
    else:
        try:
            gaps = read_gaps(f, [s.id for s in specs], stats)
        finally:
            f.close()
        if not stats.get("header_ok"):
            notes.append(NOTE_GAPS_UNREADABLE)
        if stats.get("damaged"):
            notes.append(note_damaged(stats["damaged"], "list of gaps"))
        if stats.get("cut"):
            notes.append(NOTE_CUT_GAPS)
    results = {}
    for spec in specs:
        results[spec.id] = _derive_stream(files, session_dir, spec, sorted(gaps[spec.id], key=lambda g: (g.t_start_ns, g.t_end_ns)), limits)
    return results, notes


# ---------------------------------------------------------------------------------------------------------------------------------
# the summary file
# ---------------------------------------------------------------------------------------------------------------------------------
def _dumps(doc: dict) -> bytes:
    return (json.dumps(doc, ensure_ascii=True, allow_nan=False, indent=1) + "\n").encode("ascii")


def _stream_doc(spec: StreamSpec, live_rows: int, not_saved: int, gap_count: int, last_t: int | None, result: dict | None) -> dict:
    d = {"id": spec.id, "kind": spec.kind, "label": spec.label, "stem": spec.stem, "simulated": spec.simulated, "verification": live.verification(spec.kind),
         "time_basis": spec.time_basis, "rate_hz": spec.rate_hz, "channels": [{"id": c.id, "label": c.label, "unit": c.unit} for c in spec.channels],
         "raw_file": spec.stem + RAW_SUFFIX, "written_rows": live_rows, "rows_not_saved": not_saved, "written_gaps": gap_count, "last_t_ns": last_t, "result": result}
    return d


class _Doc(NamedTuple):
    """A summary file that has been read and checked: the dict as written and the specs of its streams."""
    data: dict
    specs: list


def _read_doc(files, session_dir: Path, session_id: str) -> _Doc | None:
    """The checked summary of a session, or None when there is none that can be used (missing, too big, not JSON, not what this module writes). OSError (the disk) is
    turned into RecorderError("not_readable")."""
    try:
        raw = files.read_bytes(session_dir / MANIFEST, MAX_MANIFEST_BYTES)
    except OSError:
        raise RecorderError("not_readable", TEXT_NOT_READABLE, 500) from None
    if raw is None or len(raw) > MAX_MANIFEST_BYTES:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
        return _Doc(doc, _check_doc(doc, session_id))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):       # any problem with the file means 'damaged'; the file is not trusted at all
        return None


def _no_constant(name):
    raise ValueError(name)


def _check_doc(doc, session_id: str) -> list:
    if not isinstance(doc, dict) or doc.get("version") != FORMAT_VERSION or doc.get("id") != session_id or doc.get("state") not in ("recording", "closed"):
        raise ValueError("shape")
    if not _text_ok(doc.get("label"), live.LABEL_MAX, allow_empty=True) or not _is_int(doc.get("started_ns"), 0, 1 << 62) or not _is_int(doc.get("heartbeat_ns"), 0, 1 << 62):
        raise ValueError("fields")
    streams = doc.get("streams")
    if not isinstance(streams, list) or not 1 <= len(streams) <= live.MAX_SOURCES:
        raise ValueError("streams")
    specs = []
    for s in streams:
        if not isinstance(s, dict):
            raise ValueError("stream")
        chans = tuple(live.Channel(c["id"], c["label"], c["unit"]) for c in s["channels"])
        cfg = StreamSpec(s["id"], s["kind"], s["label"], "", chans, s["rate_hz"], s["time_basis"], False)
        specs.append(_make_spec(cfg, s["time_basis"]))
    if len({s.id for s in specs}) != len(specs) or _stems_clash(specs):
        raise ValueError("clash")
    return specs


def _summary_doc(doc: dict, specs: Sequence[StreamSpec], *, owned: bool, now_ns: int | None) -> dict:
    """The JSON-safe entry of one session for the page: no path, no time in nanoseconds (times are milliseconds since 1970, which a page can hold), sentences only."""
    on_disk = doc["state"]
    beat = doc["heartbeat_ns"]
    maybe = bool(on_disk == "recording" and not owned and now_ns is not None and abs(now_ns - beat) <= RUNNING_S * NS)
    state = "recording" if owned and on_disk == "recording" else "interrupted" if on_disk == "recording" else "closed"
    started = doc["started_ns"]
    ended = doc.get("ended_ns") if _is_int(doc.get("ended_ns"), 0, 1 << 62) else None
    streams, bytes_total, gap_total, kinds = [], 0, 0, []
    for spec, s in zip(specs, doc["streams"]):
        r = s.get("result") if isinstance(s.get("result"), dict) else None
        kinds.append(spec.kind)
        rows = r["raw_rows"] if r else _count(s.get("written_rows"))
        gaps = r["gap_count"] if r else _count(s.get("written_gaps"))
        gap_total += gaps
        first = r.get("first_t_ns") if r else None
        last = r.get("last_t_ns") if r else s.get("last_t_ns")
        streams.append({
            "id": spec.id, "kind": spec.kind, "title": live.KIND_TITLES[spec.kind], "label": spec.label, "stem": spec.stem, "simulated": spec.simulated,
            "verification": live.verification(spec.kind), "time_basis": spec.time_basis, "rate_hz": spec.rate_hz, "channels": len(spec.channels),
            "rows": rows, "exported_rows": r["exported_rows"] if r else None, "duplicates": r["duplicates"] if r else None, "late": r["late"] if r else None,
            "gaps": gaps, "gap_kinds": dict(r["gaps"]) if r else {}, "missing": r["missing"] if r else None, "parts": len(r["parts"]) if r else None,
            "first_ms": _ms(first), "last_ms": _ms(last), "rows_not_saved": _count(s.get("rows_not_saved")), "notes": list(r["notes"]) if r else [],
        })
    reason = doc.get("stopped_reason") if doc.get("stopped_reason") in STOP_REASONS else None
    problem = doc.get("problem") if isinstance(doc.get("problem"), str) else None
    stopped_text = problem or (STOP_TEXT.get(reason) if reason else None)
    end_for_duration = ended if ended is not None else beat
    notes = [n for n in doc.get("notes", []) if isinstance(n, str)]
    return {
        "id": doc["id"], "state": state, "label": doc["label"], "started_ms": started // 1_000_000, "started_utc": _utc_text(started),
        "ended_ms": None if ended is None else ended // 1_000_000, "duration_s": None if end_for_duration is None else max(0.0, (end_for_duration - started) / NS),
        "stopped_reason": reason, "stopped_text": stopped_text, "problem": problem, "recovered": bool(doc.get("recovered")), "rebuilds": _count(doc.get("rebuilds")),
        "maybe_running": maybe, "heartbeat_age_s": None if now_ns is None else max(0.0, (now_ns - beat) / NS),
        "contains_simulated": any(k == "simulated" for k in kinds), "all_simulated": all(k == "simulated" for k in kinds), "banner": live.banner_text(kinds),
        "signals_state": doc.get("signals_state") if doc.get("signals_state") in SIGNALS_STATES else "none",
        "drift_ms": None if not _is_int(doc.get("drift_ns"), -(1 << 62), 1 << 62) else round(doc["drift_ns"] / 1_000_000),
        "gap_count": gap_total, "streams": streams, "notes": notes, "app_version": doc.get("app_version") if isinstance(doc.get("app_version"), str) else None,
    }


def _count(x) -> int:
    return x if _is_int(x, 0, 1 << 62) else 0


def _ms(ns) -> int | None:
    return ns // 1_000_000 if _is_int(ns, -(1 << 62), 1 << 62) else None


def _damaged_entry(session_id: str) -> dict:
    return {"id": session_id, "state": "damaged", "label": "", "started_ms": None, "started_utc": None, "ended_ms": None, "duration_s": None, "stopped_reason": None,
            "stopped_text": TEXT_DAMAGED, "problem": None, "recovered": False, "rebuilds": 0, "maybe_running": False, "heartbeat_age_s": None, "contains_simulated": False, "all_simulated": False,
            "banner": None, "signals_state": "none", "drift_ms": None, "gap_count": 0, "streams": [], "notes": [], "app_version": None}


def list_sessions(home, *, owned: Iterable[str] = (), now_ns: int | None = None, files=None, limit: int = MAX_LISTED) -> list[dict]:
    """The newest `limit` sessions (at most MAX_LISTED), newest first, as JSON-safe summaries (see session_summary). `owned`: the ids of the sessions a recorder in THIS program
    is writing (they are 'recording'; any other session whose summary says 'recording' is 'interrupted'). `now_ns`: the time now, for `maybe_running`. Nothing is created or
    changed; a missing folder gives []. RecorderError: folder_invalid (412) or not_readable (500)."""
    files = files or RealFiles()
    own = set(owned)
    _check_now(now_ns)
    folder = sessions_folder(home)
    try:
        names = [n for n in files.list_dirs(folder) if _SESSION_ID.fullmatch(n)]
    except OSError:
        raise RecorderError("not_readable", TEXT_NOT_READABLE, 500) from None
    names.sort(reverse=True)
    out = []
    for name in names[:limit if _is_int(limit, 0, MAX_LISTED) else MAX_LISTED]:
        out.append(_entry(files, folder / name, name, name in own, now_ns))
    return out


def _entry(files, session_dir: Path, session_id: str, owned: bool, now_ns) -> dict:
    doc = _read_doc(files, session_dir, session_id)
    if doc is None:
        return _damaged_entry(session_id)
    try:
        return _summary_doc(doc.data, doc.specs, owned=owned, now_ns=now_ns)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):       # a summary file whose numbers are not as written by this module
        return _damaged_entry(session_id)


def session_summary(home, session_id, *, owned: Iterable[str] = (), now_ns: int | None = None, files=None) -> dict:
    """The JSON-safe summary of ONE session (the shape of an entry of list_sessions). RecorderError: bad_session_id (400), unknown_session (400), folder_invalid, not_readable."""
    files = files or RealFiles()
    sid = check_session_id(session_id)
    _check_now(now_ns)
    folder = sessions_folder(home)
    try:
        known = sid in files.list_dirs(folder)
    except OSError:
        raise RecorderError("not_readable", TEXT_NOT_READABLE, 500) from None
    if not known:
        raise RecorderError("unknown_session", TEXT_NO_SESSION)
    return _entry(files, folder / sid, sid, sid in set(owned), now_ns)


def signal_files(home, session_id, *, files=None) -> list[Path]:
    """The full paths of the files for the viewer of a session, sorted by name. FOR THE CONSOLE ONLY: a path must never be sent to the page. [] when there are none."""
    files = files or RealFiles()
    sid = check_session_id(session_id)
    sessions = sessions_folder(home)
    try:
        if sid not in files.list_dirs(sessions):                  # a link or a junction with the name of a session is not a session
            return []
        folder = sessions / sid / SIGNALS_FOLDER
        return [folder / n for n in files.list_files(folder) if n.endswith(".csv")]
    except OSError:
        raise RecorderError("not_readable", TEXT_NOT_READABLE, 500) from None


def rebuild(home, session_id, *, owned: Iterable[str] = (), now_ns: int | None = None, files=None, limits: PartLimits | None = None) -> dict:
    """Makes the files for the viewer of a session again from its raw records and gaps.csv: complete lines only, the same function that stop() uses, so that a second rebuild gives
    the same bytes. A session whose summary said 'recording' is closed (stopped_reason 'interrupted', recovered). The raw records are never changed. Returns the new summary.
    RecorderError: bad_session_id / unknown_session (400), session_active (409: a recorder of this program owns it), session_damaged (409), folder_invalid (412), not_saved /
    not_readable (500)."""
    files = files or RealFiles()
    sid = check_session_id(session_id)
    limits = _check_limits(limits)
    _check_now(now_ns)
    if sid in set(owned):
        raise RecorderError("session_active", TEXT_ACTIVE, 409)
    folder = sessions_folder(home)
    try:
        known = sid in files.list_dirs(folder)
    except OSError:
        raise RecorderError("not_readable", TEXT_NOT_READABLE, 500) from None
    if not known:
        raise RecorderError("unknown_session", TEXT_NO_SESSION)
    session_dir = folder / sid
    doc = _read_doc(files, session_dir, sid)
    if doc is None:
        raise RecorderError("session_damaged", TEXT_DAMAGED, 409)
    data = dict(doc.data)
    was_recording = data["state"] == "recording"
    _clean_summary_temp(files, session_dir)
    signals_state, results, session_notes = "failed", {}, []
    try:
        results, session_notes = _derive_session(files, session_dir, doc.specs, limits)
        signals_state = "ready" if any(r["parts"] for r in results.values()) else "none"
    except (OSError, RecorderError, live.LiveError):
        _clean_temp(files, session_dir)
    data["state"] = "closed"
    data["rebuilds"] = _count(data.get("rebuilds")) + 1
    data["revision"] = _count(data.get("revision")) + 1
    data["signals_state"] = signals_state
    if was_recording:
        data["stopped_reason"], data["recovered"] = "interrupted", True
        last = [r["last_t_ns"] for r in results.values() if r.get("last_t_ns") is not None]
        data["ended_ns"] = max(last + [data["started_ns"]])
    streams = []
    for spec, s in zip(doc.specs, data["streams"]):
        s = dict(s)
        if spec.id in results:
            s["result"] = results[spec.id]
        streams.append(s)
    data["streams"] = streams
    data["notes"] = _notes_of(data, signals_state) + session_notes
    try:
        files.write_atomic(session_dir / MANIFEST, _dumps(data))
    except OSError:
        raise RecorderError("not_saved", TEXT_NOT_SAVED, 500) from None
    return _summary_doc(data, doc.specs, owned=False, now_ns=now_ns)


def _clean_summary_temp(files, session_dir: Path) -> None:
    """The temporary files of a summary that was being written when the program stopped (atomic_write names them session.json.<letters>.tmp)."""
    try:
        for name in files.list_files(session_dir):
            if re.fullmatch(r"session\.json\.[A-Za-z0-9_]+\.tmp", name):
                files.remove(session_dir / name)
    except OSError:
        pass


def _clean_temp(files, session_dir: Path) -> None:
    folder = session_dir / SIGNALS_FOLDER
    try:
        for name in files.list_files(folder):
            if name.endswith(".tmp"):
                files.remove(folder / name)
    except OSError:
        pass


def _notes_of(data: dict, signals_state: str) -> list[str]:
    notes = []
    if signals_state == "failed":
        notes.append(NOTE_SIGNALS_FAILED)
    drift = data.get("drift_ns")
    if _is_int(drift, -(1 << 62), 1 << 62) and abs(drift) >= DRIFT_NOTE_MS * 1_000_000:
        notes.append(note_drift(round(abs(drift) / 1_000_000)))
    return notes


# ---------------------------------------------------------------------------------------------------------------------------------
# the recorder
# ---------------------------------------------------------------------------------------------------------------------------------
class _Out:
    """One file the recorder adds to: the bytes that wait for the next write, and what has been written and forced to the disk."""

    def __init__(self, handle):
        self.handle = handle
        self.pending: list[bytes] = []
        self.pending_bytes = 0
        self.pending_rows = 0
        self.written = handle.size
        self.unsynced = False


class _Stream:
    def __init__(self, spec: StreamSpec, out: _Out):
        self.spec, self.out = spec, out
        self.seq = 0                                        # rows added so far
        self.new_run = False                                # the source was started again: the next row closes a gap
        self.gaps = 0
        self.last_t: int | None = None
        self.rejected = 0
        self.not_saved = 0


class Recorder:
    """ONE recording. Recorder.start(home, sources, label=..., clock=...) creates the folder of the session and the files, writes the summary, and returns the recorder.

        rec = Recorder.start(home, [source_config, ...], label="P07", clock=anchored_clock, time_bases={"wrist": "device_mapped"})
        rec.append_samples("wrist", samples)           # from the source's own thread: the Samples that Stream.feed returned
        rec.append_gaps("wrist", stream.take_gaps())   # the Gaps that Stream made (also from that thread)
        rec.tick()                                     # from the watchdog, at least once a second: flush, fsync, heartbeat, disk check
        rec.new_run("wrist")                           # the source was stopped and started again inside this recording: the hole before its next row is a gap
        rec.stop("user", streams={"wrist": stream})    # finish the streams' open gaps (or pass none when the hub already did), save everything, make the files for the viewer;
                                                       # returns the summary

    `clock` has now_ns() (nanoseconds since 1970, steady: live.AnchoredClock) and drift_ns(). Every method that depends on time takes `now_ns` as well (the time of the caller),
    so that tests step time by hand. Thread-safe: any number of threads may append; nobody waits for the disk, except stop(). Raises RecorderError (CODES) only from start(), stop()
    and for an unknown source id; a failing disk never raises into append_* / tick (see `problem`).
    pump_on_append=True (the default; what the tests use): the thread that appends also does what is due on the disk (it may wait for a write or an fsync). A program whose source
    threads must never wait for the disk passes False and calls tick() from a thread of its own (the hub's watchdog), at least once a second: appends then only put bytes in memory
    (at most MAX_PENDING_BYTES; rows beyond that are not kept and are counted)."""

    @classmethod
    def start(cls, home, sources, *, label: str = "", clock, files=None, time_bases: Mapping[str, str] | None = None, limits: PartLimits | None = None,
              pump_on_append: bool = True) -> "Recorder":
        return cls(home, sources, label=label, clock=clock, files=files, time_bases=time_bases, limits=limits, pump_on_append=pump_on_append)

    def __init__(self, home, sources, *, label: str = "", clock, files=None, time_bases: Mapping[str, str] | None = None, limits: PartLimits | None = None,
                 pump_on_append: bool = True):
        if not callable(getattr(clock, "now_ns", None)) or not callable(getattr(clock, "drift_ns", None)):
            raise RecorderError("clock_invalid", TEXT_BAD_CLOCK)
        self._files = files or RealFiles()
        self._clock = clock
        self._pump_on_append = bool(pump_on_append)
        self._limits = _check_limits(limits)
        specs = _specs_from_sources(sources, time_bases)
        self._label = _check_label(label)
        base = live_folder(home)
        now = self._now(None)
        files = self._files
        try:
            free = files.free_bytes(base)
        except OSError:
            raise RecorderError("disk_unknown", TEXT_DISK_UNKNOWN, 412) from None
        problem = live.disk_problem(free, recording=False)
        if problem:
            raise RecorderError("disk_low", problem, 412)
        self._lock = threading.Lock()                       # short: appends to the waiting bytes and the counters
        self._io = threading.Lock()                         # one writer to the disk at a time (a source's thread that finds it taken goes on)
        self._stop_lock = threading.Lock()
        self._state = "recording"                           # recording | halted | closed
        self._accepting = True
        self._problem: str | None = None
        self._halt_reason: str | None = None
        self._results: dict | None = None
        self._signals_state = "none"
        self._session_notes: list[str] = []
        self._not_saved_total = 0
        self._revision = 0
        self._stopped_reason: str | None = None
        self._ended_ns: int | None = None
        self._halted_ns: int | None = None                  # when the recording stopped itself: what it holds ends there, however long the window stays open afterwards
        self._drift_ns: int | None = None
        self._free_bytes: int | None = free
        self._streams: dict[str, _Stream] = {}
        self._specs = specs
        self._gaps_out: _Out | None = None
        self._dir = self._create(base / SESSIONS_FOLDER, now)
        self._started_ns = now
        self._heartbeat_ns = now
        self._t_flush = self._t_sync = self._t_beat = self._t_disk = now
        try:
            self._write_manifest(now)
        except OSError:
            self._undo()
            raise RecorderError("not_saved", TEXT_NOT_SAVED, 500) from None

    # ---- opening
    def _create(self, sessions: Path, now: int) -> Path:
        files = self._files
        sid = session_id_for(now)
        made: Path | None = None
        try:
            files.makedirs(sessions)
            for n in range(1, 100):
                name = sid if n == 1 else f"{sid}-{n}"
                try:
                    files.mkdir(sessions / name)
                except FileExistsError:
                    continue
                made = sessions / name
                break
            if made is None:
                raise OSError(errno.EEXIST, "no free name")
            self.id = made.name
            files.makedirs(made / RAW_FOLDER)
            for spec in self._specs:
                out = self._open_out(made / RAW_FOLDER / (spec.stem + RAW_SUFFIX), raw_header(len(spec.channels)))
                self._streams[spec.id] = _Stream(spec, out)
            self._gaps_out = self._open_out(made / GAPS_FILE, (_GAPS_HEADER + "\n").encode("ascii"))
            self._dir = made
        except OSError:
            self._dir = made
            self._undo()
            raise RecorderError("not_saved", TEXT_NOT_SAVED, 500) from None
        return made

    def _open_out(self, path: Path, header: bytes) -> _Out:
        handle = self._files.open_append(path)
        try:
            out = _Out(handle)
            handle.write(header)
            handle.sync()
        except BaseException:
            try:
                handle.close()                                  # a file that is still open cannot be removed on Windows
            except OSError:
                pass
            raise
        out.written = handle.size
        return out

    def _undo(self) -> None:
        """A recording that could not start leaves nothing behind (only the folder this recorder made itself is removed)."""
        for st in self._streams.values():
            self._close_quietly(st.out)
        if self._gaps_out is not None:
            self._close_quietly(self._gaps_out)
        folder = getattr(self, "_dir", None)
        if folder is not None and _SESSION_ID.fullmatch(folder.name):
            try:
                self._files.rmtree(folder)
            except OSError:
                pass
        self._state = "closed"

    @staticmethod
    def _close_quietly(out: _Out) -> None:
        if out.handle is not None:
            try:
                out.handle.close()
            except OSError:
                pass
            out.handle = None

    # ---- the clock
    def _now(self, now_ns) -> int:
        v = now_ns if now_ns is not None else self._clock.now_ns()
        if not _is_int(v, 0, 1 << 62):
            raise RecorderError("clock_invalid", TEXT_BAD_CLOCK)
        return v

    # ---- state
    @property
    def state(self) -> str:
        """'recording', 'halted' (the recording stopped itself: see `problem`; call stop() to finish it) or 'closed'."""
        return self._state

    @property
    def problem(self) -> str | None:
        """The plain sentence that says why the recording stopped itself (low disk, a failing disk), or None."""
        return self._problem

    @property
    def halted(self) -> bool:
        return self._state == "halted"

    @property
    def recording(self) -> bool:
        return self._state == "recording"

    @property
    def owned_ids(self) -> tuple:
        """(id,) while this recorder owns its session (until stop() has finished), else ()."""
        return (self.id,) if self._state != "closed" else ()

    @property
    def limits(self) -> PartLimits:
        return self._limits

    # ---- adding rows
    def append_samples(self, stream_id: str, samples: Iterable[live.Sample], now_ns: int | None = None) -> bool:
        """Adds the Samples of one source (in order). True when they are kept; False when the recording is not taking rows (stopped, halted, or the waiting bytes are full):
        a row that is not kept is counted (`rows_not_saved` in status()) while the recording is halted or the disk is too slow. RecorderError("unknown_stream") for an id that is not part of this recording."""
        st = self._stream(stream_id)
        try:
            batch = list(samples)
        except TypeError:
            return False
        with self._lock:
            if self._accepting:
                kept = self._add_rows(st, batch)
            else:
                kept = False
                if self._state == "halted":                  # the recording stopped itself: what is offered now is lost, and counted
                    st.not_saved += len(batch)
                    self._not_saved_total += len(batch)
        if self._pump_on_append:
            self._maybe_pump(now_ns)
        return kept

    def _stream(self, stream_id) -> _Stream:
        st = self._streams.get(stream_id) if isinstance(stream_id, str) else None
        if st is None:
            raise RecorderError("unknown_stream", TEXT_UNKNOWN_STREAM)
        return st

    def new_run(self, stream_id: str) -> None:
        """The source was stopped and started again inside this recording (the hub makes a new Stream for every start, so the stream itself cannot see the hole). The next row of
        this source is then taken to follow a hole: a 'disconnect' gap from the last row before to that row is recorded (when there was a row before, and time has passed)."""
        st = self._stream(stream_id)
        with self._lock:
            st.new_run = True

    def _run_gap(self, st: _Stream, first_t: int) -> live.Gap | None:
        """The gap between the last row of the earlier run and `first_t`, or None."""
        last = st.last_t
        if last is None or first_t <= last:
            return None
        missing = live.missing_values(first_t - last, live.period_ns(st.spec.rate_hz))     # the same count as live.Stream makes for its own holes
        return live.Gap("disconnect", last, first_t, missing, live.GAP_TEXT["disconnect"])

    def _add_rows(self, st: _Stream, batch: list) -> bool:
        lines, n = [], len(st.spec.channels)
        seq, last_t = st.seq, st.last_t
        run_gap = None
        for s in batch:
            if not isinstance(s, live.Sample) or len(s.values) != n or not _is_int(s.t_ns, -(1 << 62), 1 << 62):
                st.rejected += 1
                continue
            if st.new_run and not lines:
                run_gap = self._run_gap(st, s.t_ns)
            lines.append(raw_line(seq, s))
            seq += 1
            last_t = s.t_ns
        size = sum(map(len, lines))
        if self._pending_total() + size > MAX_PENDING_BYTES:
            st.not_saved += len(lines)
            self._not_saved_total += len(lines)
            return False
        if lines:
            st.new_run = False
            if run_gap is not None:
                self._add_gaps(st, [run_gap])
            out = st.out
            out.pending.extend(lines)
            out.pending_bytes += size
            out.pending_rows += len(lines)
            st.seq, st.last_t = seq, last_t
        return True

    def _pending_total(self) -> int:
        total = self._gaps_out.pending_bytes if self._gaps_out else 0
        for st in self._streams.values():
            total += st.out.pending_bytes
        return total

    def append_gaps(self, stream_id: str, gaps: Iterable[live.Gap], now_ns: int | None = None) -> bool:
        """Adds the Gaps of one source (Stream.take_gaps()) to gaps.csv. Same return value and refusals as append_samples."""
        st = self._stream(stream_id)
        try:
            batch = list(gaps)
        except TypeError:
            return False
        with self._lock:
            kept = self._accepting and self._add_gaps(st, batch)
        if self._pump_on_append:
            self._maybe_pump(now_ns)
        return kept

    def _add_gaps(self, st: _Stream, batch: list) -> bool:
        if not batch:
            return True
        blob = gap_lines(st.spec.id, batch)
        out = self._gaps_out
        if self._pending_total() + len(blob) > MAX_PENDING_BYTES:
            return False
        out.pending.append(blob)
        out.pending_bytes += len(blob)
        st.gaps += len(batch)
        return True

    # ---- the disk
    def tick(self, now_ns: int | None = None) -> None:
        """Does what is due: writes waiting rows (every FLUSH_S), forces the files to the disk (every SYNC_S), rewrites the summary (every HEARTBEAT_S), looks at the free space
        (every DISK_CHECK_S). Cheap when nothing is due; never raises for a failing disk (see `problem`)."""
        self._maybe_pump(now_ns)

    def _maybe_pump(self, now_ns) -> None:
        if self._state == "closed":
            return
        now = self._now(now_ns)
        if not self._io.acquire(blocking=False):
            return
        try:
            self._pump(now)
        finally:
            self._io.release()

    def _pump(self, now: int) -> None:
        """Call with self._io held."""
        if self._state == "closed":
            return
        try:
            if self._state == "recording":
                if now - self._t_flush >= FLUSH_S * NS or self._pending_total() >= WRITE_EARLY_BYTES:
                    self._write_pending()
                    self._t_flush = now
                if now - self._t_sync >= SYNC_S * NS:
                    self._sync_all()
                    self._t_sync = now
                if now - self._t_beat >= HEARTBEAT_S * NS:
                    self._heartbeat_ns = now
                    self._write_manifest(now)
                    self._t_beat = now
                if now - self._t_disk >= DISK_CHECK_S * NS:
                    self._t_disk = now
                    self._check_disk(now)
        except OSError as e:
            self._halt("write_error", TEXT_DISK_FULL if _is_disk_full(e) else TEXT_WRITE_FAILED, now)

    def _outs(self) -> list[_Out]:
        outs = [st.out for st in self._streams.values()]
        if self._gaps_out is not None:
            outs.append(self._gaps_out)
        return [o for o in outs if o.handle is not None]

    def _write_pending(self) -> None:
        failed: OSError | None = None
        for out in self._outs():
            with self._lock:
                chunks, out.pending = out.pending, []
                size, rows = out.pending_bytes, out.pending_rows
                out.pending_bytes = out.pending_rows = 0
            if not chunks or failed is not None:
                if chunks:
                    self._lose(out, rows)
                continue
            try:
                out.handle.write(b"".join(chunks))
                out.written += size
                out.unsynced = True
            except OSError as e:
                failed = e
                self._lose(out, rows)
        if failed is not None:
            raise failed

    def _lose(self, out: _Out, rows: int) -> None:
        with self._lock:
            for st in self._streams.values():
                if st.out is out:
                    st.not_saved += rows
            self._not_saved_total += rows

    def _sync_all(self) -> None:
        for out in self._outs():
            if out.unsynced:
                out.handle.sync()
                out.unsynced = False

    def _check_disk(self, now: int) -> None:
        try:
            free = self._files.free_bytes(self._dir)
        except OSError:
            return                                          # not being able to ask is not a reason to stop
        self._free_bytes = free
        problem = live.disk_problem(free, recording=True)
        if problem:
            self._halt("disk_low", problem, now)

    def _halt(self, reason: str, text: str, at_ns: int) -> None:
        """The recording stops itself at `at_ns`: keeps what it can (best effort), closes the files, refuses more rows. Call with self._io held."""
        with self._lock:
            if self._state != "recording":
                return
            self._state = "halted"
            self._accepting = False
            self._halt_reason, self._problem, self._halted_ns = reason, text, at_ns
        for out in self._outs():
            try:
                if out.pending:
                    chunks, out.pending = out.pending, []
                    out.handle.write(b"".join(chunks))
                    out.unsynced = True
                if out.unsynced:
                    out.handle.sync()
            except OSError:
                self._lose(out, out.pending_rows)
            out.pending, out.pending_bytes, out.pending_rows = [], 0, 0
            self._close_quietly(out)

    def _write_manifest(self, now: int) -> None:
        self._revision += 1
        self._files.write_atomic(self._dir / MANIFEST, _dumps(self._doc()))

    def _doc(self) -> dict:
        with self._lock:
            streams = [_stream_doc(st.spec, st.seq, st.not_saved, st.gaps, st.last_t, (self._results or {}).get(st.spec.id)) for st in self._streams.values()]
            not_saved = self._not_saved_total
        doc = {"version": FORMAT_VERSION, "revision": self._revision, "id": self.id, "state": "closed" if self._state == "closed" else "recording", "label": self._label,
               "started_ns": self._started_ns, "started_utc": _utc_text(self._started_ns), "ended_ns": self._ended_ns if self._ended_ns is not None else self._halted_ns, "heartbeat_ns": self._heartbeat_ns,
               "stopped_reason": self._stopped_reason, "problem": self._problem, "recovered": False, "rebuilds": 0, "drift_ns": self._drift_ns, "app_version": __version__,
               "contains_simulated": any(s.simulated for s in self._specs), "signals_state": self._signals_state, "notes": self._notes(not_saved),
               "streams": streams}
        return doc

    def _notes(self, not_saved: int) -> list[str]:
        notes = []
        if not_saved:
            notes.append(note_not_saved(not_saved))
        if self._signals_state == "failed":
            notes.append(NOTE_SIGNALS_FAILED)
        if self._drift_ns is not None and abs(self._drift_ns) >= DRIFT_NOTE_MS * 1_000_000:
            notes.append(note_drift(round(abs(self._drift_ns) / 1_000_000)))
        return notes + list(self._session_notes)

    # ---- the end
    def stop(self, reason: str = "user", *, streams: Mapping[str, live.Stream] | None = None, end_ns: int | None = None, now_ns: int | None = None) -> dict:
        """Ends the recording: closes the open gaps of `streams` (Stream.finish at `end_ns`), writes what waits, forces the files to the disk, closes them, makes the files for the
        viewer, and writes the final summary. `reason`: 'user' or 'exit' (a recording that stopped itself keeps its own reason, 'disk_low' or 'write_error'). Never fails because
        the disk is full: the raw record stays and signals_state says 'failed'. Returns the JSON-safe summary (session_summary shape); calling it again returns the same summary.
        RecorderError("bad_reason") for another reason."""
        if reason not in _USER_REASONS:
            raise RecorderError("bad_reason", TEXT_BAD_REASON)
        with self._stop_lock:
            if self._state == "closed":
                return self.summary(now_ns)
            end = self._now(end_ns if end_ns is not None else now_ns)
            with self._lock:
                self._accepting = False
            if streams and self._state == "recording":          # a recording that stopped itself saw nothing after that: no hole is closed up to now
                for sid, s in streams.items():
                    st = self._stream(sid)
                    with self._lock:
                        self._add_gaps(st, s.finish(end))
            with self._io:
                if self._state == "recording":
                    try:
                        self._write_pending()
                        self._sync_all()
                    except OSError as e:
                        self._halt("write_error", TEXT_DISK_FULL if _is_disk_full(e) else TEXT_WRITE_FAILED, end)
                for out in self._outs():
                    try:
                        if out.unsynced:
                            out.handle.sync()
                    except OSError:
                        pass
                    self._close_quietly(out)
                self._stopped_reason = self._halt_reason or reason
                self._ended_ns = self._halted_ns if self._halted_ns is not None else end
                try:
                    self._drift_ns = int(self._clock.drift_ns())
                except Exception:                           # noqa: BLE001 - a clock that cannot say how far it drifted is no reason to lose the recording
                    self._drift_ns = None
                self._derive()
                self._state = "closed"
                self._heartbeat_ns = end
                try:
                    self._write_manifest(end)
                except OSError:
                    self._problem = self._problem or TEXT_SUMMARY_NOT_SAVED
            return self.summary(now_ns)

    def _derive(self) -> None:
        try:
            self._results, self._session_notes = _derive_session(self._files, self._dir, self._specs, self._limits)
            self._signals_state = "ready" if any(r["parts"] for r in self._results.values()) else "none"
        except (OSError, RecorderError, live.LiveError):
            self._signals_state = "failed"
            self._results = None
            _clean_temp(self._files, self._dir)

    def abandon(self) -> None:
        """Closes the files at once, writing and syncing nothing more: what a crash does. FOR TESTS (a handle that stays open cannot be deleted on Windows). The session stays
        'recording' on the disk, so it is listed as 'interrupted'."""
        with self._lock:
            self._accepting = False
            self._state = "closed"
        for out in self._outs():
            out.pending, out.pending_bytes, out.pending_rows = [], 0, 0
            self._close_quietly(out)

    # ---- what the page shows
    def status(self, now_ns: int | None = None) -> dict:
        """A small JSON-safe answer for the record panel: state, the sentence of a problem, elapsed seconds, bytes saved and waiting, free space as known, rows and gaps per source."""
        now = self._now(now_ns)
        with self._lock:
            rows = {sid: {"rows": st.seq, "gaps": st.gaps, "rows_not_saved": st.not_saved, "last_ms": _ms(st.last_t)} for sid, st in self._streams.items()}
            written = sum(o.written for o in self._outs()) if self._state != "closed" else None
            waiting = self._pending_total()
        return {"id": self.id, "state": self._state, "label": self._label, "problem": self._problem, "started_ms": self._started_ns // 1_000_000,
                "elapsed_s": max(0.0, ((self._halted_ns if self._halted_ns is not None else now) - self._started_ns) / NS) if self._state != "closed" else None, "bytes_saved": written, "bytes_waiting": waiting,
                "free_mb": None if self._free_bytes is None else self._free_bytes // (1024 * 1024), "rows_not_saved": self._not_saved_total, "streams": rows}

    def summary(self, now_ns: int | None = None) -> dict:
        """The JSON-safe summary of this session (the shape of list_sessions entries), from memory: the state is 'recording' until stop() has finished."""
        now = self._now(now_ns) if now_ns is not None or self._state != "closed" else None
        doc = self._doc()
        return _summary_doc(doc, self._specs, owned=self._state != "closed", now_ns=now)


def _is_disk_full(e: OSError) -> bool:
    return e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112)
