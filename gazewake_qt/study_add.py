"""Bringing new downloads into a study folder: what each file is, where it belongs in the study layout (see study_scan), and copying it there. No Qt, standard
library and gazewake only.

NOTHING THAT EXISTS IS EVER CHANGED, MOVED, RENAMED, REPLACED OR DELETED, neither among the downloads nor in the study folder. The downloads are only opened
for reading. The only files that are ever removed are the ones this module made itself in the same run: its temporary files, and the finished files of an item
that could not be added completely (after their content was compared once more). The only folders ever removed are empty ones that it made in the same run.

    can_start_study(folder)                                          -> does it hold nothing yet, so that a new study can be started in it?
    settings_for(info_or_folder)                                     -> study_model.StudySettings                     StudyError
    recognise(paths, settings=None, progress=None, cancelled=None)   -> list of Item                                  study_scan.StudyCancelled
    plan(info_or_folder, items, choices=None, progress=None, cancelled=None, leave_out=())
                                                                     -> list of Planned, one for each item            StudyError, StudyCancelled
    copy(planned, progress=None, cancelled=None)                     -> Report (a file that fails or a stop is part of the report, never an exception)

`info_or_folder` is the StudyInfo of study_scan.scan_study, or the chosen folder itself (a folder that holds nothing but possibly _gazewake is the start of a
new study). `progress(fraction 0..1, sentence)` is told how far the work is and `cancelled()` is asked often; both are called on the thread that called the
function. All of them may run for a while (files of several GB are read), so a screen calls them on a worker thread. plan() remembers what it read and
compared, so asking again after a choice is quick. recognise() and plan() write nothing into the study; recognise() unpacks wristband tables of a zip into a
temporary folder of the PC that it removes before it returns.

RECOGNITION (by content; folder names say nothing)
    eye      a .zip with a gaze.csv (or an info.json) that study_readers.read_eye_info and the checks of study_eye accept
    gps      a .gpx that read_gps reads, with at least one position
    wrist    files named ..._YYYY-MM-DD_<data name>.csv, also inside a .zip without gaze.csv; one Item for each wristband id and date, read by read_wrist.
             A file named like that whose heading is the one of an air-sensor or weather table is that. What else a zip of tables holds (.gpx, .zip, .csv)
             is named in an "unknown" Item. Of all zips of one call at most MAX_UNPACK_BYTES are unpacked, and never the last room of the drive
    air      a .csv whose first heading begins with "Date", read by read_air
    weather  a .csv with the headings time and station, read by read_weather
    unknown  everything else; the files of an unpacked eye export are passed over, and its folder is named once
An Item that has a `problem` can never be added.

THE PLAN
    day           from the times in the file, in the study's time zone (weather has none); a file over two days goes to the day it starts, and `why` says so
    participant   suggested only when exactly one answer fits:
                  eye    the participant who already holds the same recording id; else the one participant of the day without an eye export whose walk or worn
                         wristband falls in the time of the recording
                  gps    the one participant of the day without a GPS file whose eye recording falls in the time of the track
                  wrist  the participant of the day with the same wristband id, or whose number ends the id; else the one without wristband files whose walk
                         or eye recording falls in its time
                  new    files of one day that fit nobody and overlap in time (at least two, at most one of each kind) share a new number: the one that ends
                         their wristband id when no participant has it, else one more than the highest number of the study
                  "falls in the time": at least one minute in common (all of the shorter one when that is shorter than a minute)
    destinations  <data folder>/<yymmdd>/<Pxx>/eyetracker|gps|empatica/<name>, <data folder>/<yymmdd>/atmotube/<name>, <study>/_gazewake/weather/<name>;
                  folders that the study scan already reads for the same thing are used instead; file names are kept (of a zip member its base name)
    status        READY; NEEDS_PARTICIPANT; ALREADY_THERE (the same size and SHA-256 are in that place, or are added to it by an earlier row; a file that
                  the study holds with some participant stays there unless the person chooses another place); BLOCKED (`reason`); CANNOT_BE_ADDED
    note          a saved time correction of that participant or day will move the times of the new file too (suggestions compare the moved times)
A download that was written to after it was looked at (its size or time of change differ) is not added, and nothing is added for a new participant number
whose folder somebody else made after the plan.
"""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import errno
import hashlib
import io
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, field

from gazewake import library, localpath, timeutil

from . import study_checks as checks
from . import study_corrections, study_eye, study_readers, study_scan
from .study_model import SOURCE_NAMES, StudyError, StudyInfo, StudySettings, offsets_for
from .study_scan import StudyCancelled

__all__ = ["Item", "Target", "Planned", "Added", "NotAdded", "Report", "can_start_study", "settings_for", "recognise", "plan", "copy", "KINDS", "KIND_WORDS",
           "PERSON_KINDS", "STATUSES", "READY", "NEEDS_PARTICIPANT", "ALREADY_THERE", "BLOCKED", "CANNOT_BE_ADDED"]

KINDS = ("eye", "gps", "wrist", "air", "weather", "unknown")
KIND_WORDS = {**SOURCE_NAMES, "eye": "Eye-tracker export", "gps": "GPS track", "wrist": "Wristband tables", "air": "Air-sensor table",
              "weather": "Weather table", "unknown": "Not recognised"}
PERSON_KINDS = ("eye", "gps", "wrist")                       # these belong to one participant; air to a day, weather to the study
READY = "ready"
NEEDS_PARTICIPANT = "needs a participant"
ALREADY_THERE = "already there"
BLOCKED = "blocked"
CANNOT_BE_ADDED = "cannot be added"
STATUSES = (READY, NEEDS_PARTICIPANT, ALREADY_THERE, BLOCKED, CANNOT_BE_ADDED)

MAX_ENTRIES = 20_000                                         # files and folders looked at for one call of recognise
MAX_UNPACK_BYTES = 1 << 30                                   # of wristband tables unpacked from zips in one call (a day of one band is a few MB)
MIN_OVERLAP_S = checks.EYE_MIN_OVERLAP_S
CHUNK = 1 << 20
SPARE_BYTES = 100 * 1024 * 1024                              # left free on the drive beside the files that are added
TEMP_PREFIX = "~$gazewake-add-"                              # a name that study_scan leaves out
_FOLDER_NAMES = {"eye": "eyetracker", "gps": "gps", "wrist": "empatica", "air": "atmotube"}                  # of folders that have to be made
_ONE_OF = {"eye": "an eye-tracker export", "gps": "a GPS file"}
_DEVICE = {"eye": "eye tracker", "gps": "GPS", "wrist": "wristband"}
_RIVALS = {"eye": ("gps",), "gps": ("eye",), "wrist": ("eye", "gps")}   # a new file of these kinds at the same time may be another person
_EXPORT_NAMES = frozenset(("gaze.csv", "3d_eye_states.csv", "fixations.csv", "blinks.csv", "saccades.csv", "events.csv", "imu.csv", "labels.csv",
                           "world_timestamps.csv", "sections.csv", "template.csv", "enrichment_info.txt", "info.json", "scene_camera.json", "template.json",
                           "wearer.json"))
_EXPORT_SUFFIXES = (".mp4", ".time", ".raw", ".time_aux")
_UNPACKED = (("gaze.csv",), ("info.json", "world_timestamps.csv"), ("sections.csv", "enrichment_info.txt"))   # a folder with all of one of these
# the digits after COM and LPT include the three raised ones (1, 2, 3), which Windows reads as digits too
_RESERVED = frozenset(("con", "prn", "aux", "nul", "conin$", "conout$", *(f"{p}{n}" for p in ("com", "lpt") for n in "123456789\u00b9\u00b2\u00b3")))
_NOT_IN_A_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_CODE_AT_END = re.compile(r"(?:^|[^0-9A-Za-z])([Pp][0-9]{1,4})$")             # the participant number that ends a wristband id: ...-P03
_WINDOWS = os.name == "nt"
_RENAME_TRIES = 6
_LONG_PATH = 248                                             # from this length on a path may be more than Windows takes
_CACHE: dict = {}                                            # what was read of files that were compared: (what, path, size, time of change) -> value
_CACHE_LIMIT = 50_000

_WHY_UNKNOWN = ("This kind of file has no place in a study. A study takes the eye-tracker export (.zip), the GPS track (.gpx) and the wristband, air-sensor "
                "and weather tables (.csv).")
_WHY_TABLE = "This table is not a wristband, air-sensor or weather-station table, so there is no place for it in the study."
_WHY_UNZIPPED = "This is part of an unpacked eye-tracker export. Add the .zip file as it was downloaded."
_WHY_LINK = "This is a link to another place, which is not followed. Choose the file or folder itself."
_WHY_NETWORK = "This is on a network. Copy it to this PC first and add that copy."
_WHY_WEB = "This is a web address, not a file on this PC. Download the file first and add the downloaded file."
_STOPPED = "Stopped before it was added."
_CHANGED_STUDY = "The study folder has changed since this list was made, so it was not added. Look at the list again."
_NO_ROOM_HERE = ("There is not enough free space on this PC to look into {zipped}: its tables are unpacked for a moment into the folder for temporary files. "
                 "Free some space and add it again.")


# ------------------------------------------------------------------------------------------------------------------ what is handed over
@dataclass
class Item:
    """One thing that can be added: a file, or the wristband tables of one band on one day."""
    kind: str                                                # one of KINDS
    files: list = field(default_factory=list)                # each a path (str) or (path of a zip, name of the member in it)
    name: str = ""                                           # for the screen
    size: int = 0                                            # bytes, all files together
    start_s: int | None = None                               # first and last time in the file(s), UTC seconds (end exclusive)
    end_s: int | None = None
    wrist_id: str = ""
    recording_id: str = ""
    detail: str = ""                                         # one or two plain sentences
    problem: str = ""                                        # why it can never be added ("" when it can)
    sizes: list = field(default_factory=list)                # bytes of each of `files` when it was looked at
    spans: list = field(default_factory=list)                # (start_s, end_s) compared with other times; a wristband's: when it was worn
    date: str | None = None                                  # wristband: the date in the file names, "YYYY-MM-DD"
    stamps: list = field(default_factory=list)               # the time of change (ns) of each of `files` (of a zip member: of its zip) when looked at
    zoneless: bool = False                                   # a GPS track whose times name no time zone: read as world time, perhaps the phone's clock


@dataclass
class Target:
    """One file of an item and where it goes."""
    source: object                                           # as in Item.files
    destination: str                                         # absolute path; for a file that is there already, the path of that file
    size: int
    present: bool = False                                    # the study holds this very content in that place: it is not copied
    twice: bool = False                                      # an earlier row of the list brings the same data for that place (copied if that one fails)


@dataclass
class Planned:
    index: int                                               # the place of the item in the list given to plan()
    item: Item
    status: str = CANNOT_BE_ADDED                            # one of STATUSES
    day: str | None = None                                   # "YYYY-MM-DD"
    pid: str | None = None                                   # "P01"
    why: str = ""                                            # why this day and participant, in plain words
    reason: str = ""                                         # why it is not ready ("" when it is, and for NEEDS_PARTICIPANT a request to choose)
    where: str = ""                                          # the destination folder relative to the study folder, with "/"; "" when there is none
    files: list = field(default_factory=list)                # Target
    people: list = field(default_factory=list)               # choices: the participants of that day in the study ("P01", ...)
    new_people: list = field(default_factory=list)           # choices: numbers for a new participant on that day (those of this list, then the next free one)
    days: list = field(default_factory=list)                 # choices: the days of the study and those that the file covers ("YYYY-MM-DD")
    chosen: bool = False                                     # day and participant are the person's choice
    root: str = ""                                           # the study folder
    data_folder: str = ""
    note: str = ""                                           # more that the person should know before adding: a saved time change that will apply
    fresh: bool = False                                      # there was no folder of this participant on this day when the plan was made

    @property
    def to_copy(self) -> list:
        return [t for t in self.files if not t.present] if self.status == READY else []

    @property
    def new_files(self) -> list:
        """`to_copy` without what an earlier row of the list brings as well: summed over the rows, how many files will be added."""
        return [t for t in self.to_copy if not t.twice]

    @property
    def bytes_to_copy(self) -> int:
        return sum(t.size for t in self.to_copy)


@dataclass
class Added:
    index: int
    name: str
    kind: str
    day: str | None
    pid: str | None
    files: list = field(default_factory=list)                # the paths of the new files


@dataclass
class NotAdded:
    index: int
    name: str
    reason: str


@dataclass
class Report:
    added: list = field(default_factory=list)                # Added: complete items only
    not_added: list = field(default_factory=list)            # NotAdded: every other row that was given, with the reason
    cancelled: bool = False
    bytes_copied: int = 0                                    # of the added items
    left_behind: bool = False                                # files of an item that is not complete could not be taken back: they are in the study

    @property
    def files_added(self) -> int:
        return sum(len(a.files) for a in self.added)

    @property
    def participants(self) -> list:
        """[(pid, day), ...] of the participants who got files, in the order of the items."""
        return list(dict.fromkeys((a.pid, a.day) for a in self.added if a.pid))

    @property
    def summary(self) -> str:
        n, others = self.files_added, len(self.not_added)
        text = "Stopped. " if self.cancelled else ""
        text += f"{n} {'file was' if n == 1 else 'files were'} added to the study." if n else "Nothing was added to the study."
        if others:
            text += f" {others} {'item was' if others == 1 else 'items were'} not added."
        if self.left_behind:
            text += " Some files that had been copied could not be removed again and are still in the study."
        return text


# ------------------------------------------------------------------------------------------------------------------ small things
class _Job:
    """The questions "stop?" and "how far?"."""

    def __init__(self, progress=None, cancelled=None):
        self.progress, self.cancelled = progress, cancelled

    def check(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise StudyCancelled()

    def tell(self, fraction: float, sentence: str) -> None:
        self.check()
        if self.progress is not None:
            self.progress(max(0.0, min(1.0, fraction)), sentence)


def _member_base(member: str) -> str:
    return member.replace("\\", "/").rsplit("/", 1)[-1]


def _base(ref) -> str:
    """The file name of a path or of a zip member."""
    if isinstance(ref, tuple):
        return _member_base(ref[1])
    return os.path.basename(ref.rstrip("/\\")) or ref


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _local_day(t: int, tz: str) -> str:
    return checks._local_date(t, tz).isoformat()


def _by_number(pids) -> list:
    """Participant numbers in the order of the numbers (P2 before P10)."""
    return sorted(set(pids), key=lambda p: (int(p[1:]), p))


def _when(start: int, end: int, tz: str) -> str:
    """"09:45 to 09:59 on 4 Mar 2031", with both dates when they differ."""
    first, last = _local_day(start, tz), _local_day(max(start, end - 1), tz)
    begins, ends = checks.clock_text(start, tz), checks.clock_text(end, tz)
    if first != last:
        return f"{begins} on {checks.date_text(first)} to {ends} on {checks.date_text(last)}"
    return f"{begins} to {'24:00' if ends == '00:00' else ends} on {checks.date_text(first)}"


def _size_text(n: int) -> str:
    return f"{n / (1 << 30):.1f} GB" if n >= 1 << 30 else f"{max(1, round(n / (1 << 20)))} MB"


def _name_problem(name: str) -> str:
    """Why a file of this name cannot be put into a study, else ""."""
    if name in ("", ".", "..") or _NOT_IN_A_NAME.search(name) or name.endswith((" ", ".")):
        return "Windows cannot use this file name. Give the downloaded file a simple name and add it again."
    if name.split(".")[0].rstrip(" ").casefold() in _RESERVED:
        return "Windows keeps this file name for itself. Give the downloaded file another name and add it again."
    try:
        long = len(name.encode("utf-16-le")) // 2 > 255
        name.encode("utf-8")
    except UnicodeError:
        return "the file name holds characters that cannot be saved. Give the downloaded file a simple name and add it again."
    if long:
        return "the file name is too long for Windows. Give the downloaded file a shorter name and add it again."
    if study_scan.is_left_out(name):
        return ("The study never reads files whose names begin with _ , a full stop or ~$, or that the system makes itself. Give the downloaded file another "
                "name and add it again.")
    return ""


def _size_of(ref) -> int | None:
    """The bytes of a file or zip member now; None when it cannot be asked. The list of a zip is read once while the zip stays as it is (a zip of many days
    holds thousands of tables, and every one of them is asked about)."""
    try:
        if isinstance(ref, tuple):
            localpath.require_local(ref[0], "The file")
            zipped = os.stat(ref[0])

            def sizes() -> dict:
                with zipfile.ZipFile(ref[0]) as zf:
                    return {member.filename: member.file_size for member in zf.infolist()}

            return _remember(("zip", _key(ref[0]), zipped.st_size, zipped.st_mtime_ns), sizes)[ref[1]]
        info = os.stat(ref)
        return info.st_size if stat.S_ISREG(info.st_mode) else None
    except MemoryError:
        raise
    except Exception:                                                        # noqa: BLE001 - gone, locked, no longer a zip ...
        return None


def _stamp(ref) -> int | None:
    """The time of change of a file, or of the zip of a member, now; None when it cannot be asked."""
    try:
        return os.stat(ref[0] if isinstance(ref, tuple) else ref).st_mtime_ns
    except (OSError, ValueError):
        return None


def _listed(names: list, shown: int = 5) -> str:
    more = len(names) - shown
    return ", ".join(names[:shown]) + (f" and {more} more" if more > 0 else "")


def _remember(key: tuple, make):
    if key in _CACHE:
        return _CACHE[key]
    value = make()
    if value is not None:                                                    # a failure is asked again next time
        if len(_CACHE) >= _CACHE_LIMIT:
            _CACHE.clear()
        _CACHE[key] = value
    return value


def _hash(stream, job: _Job) -> tuple:
    """(bytes, SHA-256) of everything that can still be read from a stream."""
    digest, count = hashlib.sha256(), 0
    while True:
        job.check()
        piece = stream.read(CHUNK)
        if not piece:
            return count, digest.hexdigest()
        count += len(piece)
        digest.update(piece)


def _digest(ref, job: _Job) -> str | None:
    """The SHA-256 of a file or zip member (remembered while the file keeps its size and time of change); None when it cannot be read."""
    path = ref[0] if isinstance(ref, tuple) else ref
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None

    def read():
        try:
            if isinstance(ref, tuple):
                with zipfile.ZipFile(path) as zf, zf.open(ref[1]) as stream:
                    return _hash(stream, job)[1]
            with open(path, "rb") as stream:
                return _hash(stream, job)[1]
        except (StudyCancelled, MemoryError):
            raise
        except Exception:                                                    # noqa: BLE001 - unreadable: equal to nothing
            return None

    member = ref[1] if isinstance(ref, tuple) else None
    return _remember(("sha", _key(path), member, info.st_size, info.st_mtime_ns), read)


def _same(first, second, job: _Job) -> bool:
    """The same content: the same size and the same SHA-256. The files are only read when their sizes agree."""
    size = _size_of(first)
    if size is None or size != _size_of(second):
        return False
    digest = _digest(first, job)
    return digest is not None and digest == _digest(second, job)


# ------------------------------------------------------------------------------------------------------------------ recognising
@dataclass
class _Table:
    """A wristband table before the tables are grouped."""
    ref: object
    local: str                                               # the file that the reader opens (of a zip member: its unpacked temporary copy)
    base: str
    size: int
    problem: str = ""


def _unknown(name: str, ref, why: str, size: int = 0) -> Item:
    return Item("unknown", [ref], name, size, detail=why, problem=why, sizes=[size])


def _chosen(path) -> tuple:
    """(absolute path, "") of a file or folder that the person chose, or (the text, why it is not looked at)."""
    text = os.fsdecode(os.fspath(path))
    if "://" in text:
        return text, _WHY_WEB
    if localpath.is_network_path(text):                                      # judged from the text: the file system is never asked
        return text, _WHY_NETWORK
    if not text.strip() or "\0" in text:
        return text, "This is not the name of a file."
    try:
        full = os.path.abspath(text)
        localpath.require_local(full, "The file")
    except localpath.NetworkPathError:
        return text, _WHY_NETWORK
    except (OSError, ValueError):
        return text, "This name cannot be used."
    try:
        info = os.lstat(full)
    except (OSError, ValueError):
        return full, "This file was not found. Check that it still exists."
    if study_corrections.is_link(full):
        return full, _WHY_LINK
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        return full, "This is neither a file nor a folder."
    return full, ""


def _is_export_part(name: str) -> bool:
    """Is this the name of a file that an eye-tracker export holds?"""
    low = name.casefold()
    return low in _EXPORT_NAMES or low.endswith(_EXPORT_SUFFIXES)


def _gather(job: _Job, paths) -> list:
    """The files to look at (paths), with an Item for everything that is already decided: a refused path, a link, an unpacked export, too many files."""
    out: list = []
    folders: list = []                                       # (path, is it inside an unpacked eye-tracker export?)
    seen: set = set()
    count = 0

    def new(path: str) -> bool:
        key = _key(path)
        if key in seen:
            return False
        seen.add(key)
        return True

    for path in paths:
        job.check()
        full, why = _chosen(path)
        name = os.path.basename(full.rstrip("/\\")) or full
        if why:
            out.append(_unknown(name[:200], full, why))
        elif os.path.isdir(full):
            folders.append((full, False))
        elif new(full):
            out.append(full)
            count += 1
    while folders:
        folder, unpacked = folders.pop(0)
        if not new(folder):
            continue
        job.tell(0.0, f"Looking in the folder {_base(folder)}")
        listing = study_scan._list(folder)
        if listing is None:
            out.append(_unknown(_base(folder), folder, "This folder could not be read. Check that you may open it."))
            continue
        entries = ([("link", name) for name in listing.links] + [("file", e) for e in listing.files] + [("folder", e) for e in listing.folders])
        room = max(0, MAX_ENTRIES - count)
        count += len(entries)
        names = {e.name.casefold() for kind, e in entries[:room] if kind == "file"}
        if not unpacked and any(names.issuperset(marks) for marks in _UNPACKED):
            unpacked = True
            out.append(_unknown(_base(folder), folder, _WHY_UNZIPPED))
        for kind, entry in entries[:room]:
            if kind == "link":
                out.append(_unknown(entry, os.path.join(folder, entry), _WHY_LINK))
            elif kind == "folder":
                folders.append((entry.path, unpacked))
            elif unpacked and _is_export_part(entry.name):
                continue                                                     # said once for the folder of the export
            elif new(entry.path):
                out.append(entry.path)
        if len(entries) > room:
            out.append(_unknown(_base(folder), folder, f"There are too many files here: only the first {MAX_ENTRIES:,} files and folders were looked at. "
                                "Choose a smaller folder, or the files themselves."))
            break
    return out


def _item(kind: str, path: str, size: int, **values) -> Item:
    return Item(kind, [path], _base(path), size, sizes=[size], **values)


def _eye_item(path: str, size: int, tz: str) -> Item:
    def read():
        try:
            archive = zipfile.ZipFile(path)
        except Exception:                                                    # noqa: BLE001 - read_eye_info says what is wrong
            return study_readers.read_eye_info(path)
        with archive:
            study_eye._Export(archive, _base(path), None, None)              # what the study table will ask: gaze.csv there once, no password
        return study_readers.read_eye_info(path)

    info, why = study_scan._attempt(path, read)
    if info is None:
        return _item("eye", path, size, detail=why, problem=why)
    span = checks.eye_spans(info)[0]
    return _item("eye", path, size, start_s=span.start_s, end_s=span.end_s, spans=[(span.start_s, span.end_s)], recording_id=info.recording_id,
                 detail=f"Recorded {_when(span.start_s, span.end_s, tz)} ({checks.length_text(span.end_s - span.start_s)}).")


def _gps_item(path: str, size: int, tz: str) -> Item:
    def read():
        data = study_readers.read_gps(path)
        fixes = checks.gps_fixes(data)
        return fixes, checks.gps_spans(fixes), data.zoneless

    value, why = study_scan._attempt(path, read)
    if value is not None and not value[0]:
        why = f"The GPS file {_base(path)} holds no position at all, so it cannot be used."
    if why:
        return _item("gps", path, size, detail=why, problem=why)
    fixes, spans, zoneless = value
    start, end = fixes[0][0], fixes[-1][0] + 1
    detail = f"Recorded {_when(start, end, tz)} ({checks.length_text(end - start)})."
    if zoneless:
        detail += " Its times carry no time zone, so they were read as world time (UTC)."
    return _item("gps", path, size, start_s=start, end_s=end, spans=[(s.start_s, s.end_s) for s in spans], detail=detail, zoneless=bool(zoneless))


def _air_item(path: str, size: int, settings: StudySettings) -> Item:
    def read():
        data = study_readers.read_air(path, settings.air_tz, settings.air_warmup_min)
        rows = [r for r in data.rows if not r["is_placeholder"]] or data.rows
        times = [r["row_start_s"] for r in rows]
        spans = checks.merge_spans([(t, t + 60) for t in times], max_gap=checks.AIR_SPLIT_S - 60)
        return min(times), max(times) + 60, [(s.start_s, s.end_s) for s in spans]

    value, why = study_scan._attempt(path, read)
    if value is None:
        return _item("air", path, size, detail=why, problem=why)
    start, end, spans = value
    return _item("air", path, size, start_s=start, end_s=end, spans=spans, detail=f"Measured {_when(start, end, settings.local_tz)}.")


def _weather_item(path: str, size: int, tz: str) -> Item:
    def read():
        stations = study_readers.read_weather([path]).stations
        labels = [t for rows in stations.values() for t in rows]
        return min(labels), max(labels) + checks.WEATHER_LABEL_S, sorted(stations)

    value, why = study_scan._attempt(path, read)
    if value is None:
        return _item("weather", path, size, detail=why, problem=why)
    start, end, stations = value
    who = f"station {stations[0]}" if len(stations) == 1 else f"{len(stations)} stations"
    return _item("weather", path, size, start_s=start, end_s=end, spans=[(start, end)], detail=f"Values of {who}, {_when(start, end, tz)}.")


def _can_open(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            f.read(1)
    except (OSError, ValueError):
        return False
    return True


def _heading(path: str) -> list:
    """The cells of the first line of a table that holds anything; [] when it cannot be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
        line = next((x for x in head.decode("utf-8-sig", "replace").splitlines() if x.strip()), "")
        return [c.strip() for c in next(csv.reader(io.StringIO(line)), [])]
    except (OSError, csv.Error):
        return []


def _members_read(members: list) -> list:
    """(member, base name) of the members that the study would read: no left-out name anywhere in their path."""
    found = []
    for member in members:
        parts = [p for p in member.filename.replace("\\", "/").split("/") if p]
        if parts and not any(study_scan.is_left_out(p) for p in parts):
            found.append((member, parts[-1]))
    return found


@dataclass
class _Scratch:
    """The temporary folder of one call of recognise, and how much may still be unpacked into it."""
    folder: str
    left: int


def _no_room_to_unpack(scratch: _Scratch, size: int) -> bool:
    try:
        return shutil.disk_usage(scratch.folder).free < size + SPARE_BYTES
    except OSError:                                                          # not known: writing says so if there is none
        return False


def _unpack(job: _Job, archive, path: str, members: list, scratch: _Scratch) -> list:
    """The wristband tables of a zip, each unpacked into a folder of its own below the scratch folder for the reader."""
    tables = []
    names = Counter(m.filename for m in archive.infolist())
    for member in members[:MAX_ENTRIES]:
        job.check()
        base, zipped = _member_base(member.filename), _base(path)
        table = _Table((path, member.filename), "", base, member.file_size)
        tables.append(table)
        if member.flag_bits & 0x1:
            table.problem = f"The file {zipped} is protected with a password. Download the wristband tables again without one."
        elif names[member.filename] > 1:
            table.problem = f"The file {zipped} holds {base} twice, so it is not clear which one counts."
        elif member.file_size > study_readers.MAX_TABLE_BYTES:
            table.problem = f"The wristband file {base} in {zipped} is far larger than such a file can be. Check that it is the right file."
        elif member.file_size > scratch.left:
            table.problem = (f"The zips hold more wristband tables than can be looked at in one go, so {base} in {zipped} was passed over. Add fewer zips at "
                             "a time, or unpack this one and add its tables.")
        elif _no_room_to_unpack(scratch, member.file_size):
            table.problem = _NO_ROOM_HERE.format(zipped=zipped)
        else:
            scratch.left -= member.file_size
            try:
                safe = _NOT_IN_A_NAME.sub("-", base)
                if _name_problem(safe):                      # never make a name that Windows takes for a device or cannot hold
                    safe = f"t-{safe[-100:]}"
                table.local = os.path.join(tempfile.mkdtemp(dir=scratch.folder), safe)
                with archive.open(member) as source, open(table.local, "xb") as out:
                    left = member.file_size
                    while True:
                        job.check()
                        piece = source.read(CHUNK)
                        if not piece:
                            break
                        left -= len(piece)
                        if left < 0:
                            raise ValueError("more than the zip states")
                        out.write(piece)
                    if left:
                        raise ValueError("less than the zip states")
            except (StudyCancelled, MemoryError):
                raise
            except Exception as e:                                           # noqa: BLE001 - a damaged member, a full drive ...
                full = isinstance(e, OSError) and (e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112))
                table.problem = (_NO_ROOM_HERE.format(zipped=zipped) if full else
                                 f"The wristband file {base} in {zipped} cannot be read. The zip may be damaged: download it again.")
    if len(members) > MAX_ENTRIES:
        tables.append(_unknown(_base(path), path, f"This zip holds too many files: only the first {MAX_ENTRIES:,} wristband tables were looked at."))
    return tables


def _look_at_zip(job: _Job, path: str, size: int, settings: StudySettings, scratch: _Scratch) -> list:
    bases: set = set()
    inside: list = []                                        # (member, base name)
    try:
        study_readers._check_file(path, "file")
        with zipfile.ZipFile(path) as archive:
            members = [m for m in archive.infolist() if not m.is_dir() and not library.is_archive_junk(m.filename)]
            bases = {_member_base(m.filename).lower() for m in members}
            inside = _members_read(members)
            if "gaze.csv" not in bases:
                tables = [m for m, base in inside if study_readers._WRIST_FILE.search(base)]
                if tables:
                    found = _unpack(job, archive, path, tables, scratch)
                    others = sorted({base for _, base in inside if base.casefold().endswith(study_scan._DATA_SUFFIXES)
                                     and not study_readers._WRIST_FILE.search(base)}, key=str.casefold)
                    if others:
                        found.append(_unknown(f"Other files in {_base(path)}", path, f"The file {_base(path)} also holds other files that are not added "
                                              f"from it ({_listed(others)}). If they belong to the study, unpack the zip and add those files too.", size))
                    return found
    except (StudyCancelled, MemoryError):
        raise
    except Exception:                                                        # noqa: BLE001 - a damaged zip fails in many ways
        return [_unknown(_base(path), path, f"The file {_base(path)} cannot be opened as a zip file. It may be damaged or not completely downloaded: download "
                         "it again.", size)]
    if bases & {"gaze.csv", "info.json"}:
        item = _eye_item(path, size, settings.local_tz)
        others = sorted({base for _, base in inside if base.casefold().endswith(".gpx") or study_readers._WRIST_FILE.search(base)}, key=str.casefold)
        if others and not item.problem:
            item.detail += (f" The zip also holds other files ({_listed(others)}). They are not added separately: if they belong to the study, unpack the "
                            "zip and add them.")
        return [item]
    return [_unknown(_base(path), path, f"The file {_base(path)} holds neither an eye-tracker export nor wristband tables. If it holds other files of the "
                     "study, unpack it and add those.", size)]


def _look_at(job: _Job, path: str, settings: StudySettings, scratch: _Scratch) -> list:
    """What one file is: a list of Items, or of wristband tables that still have to be grouped."""
    low = _base(path).casefold()
    size = _size_of(path) or 0
    if low.endswith(".zip"):
        return _look_at_zip(job, path, size, settings, scratch)
    if low.endswith(".gpx"):
        return [_gps_item(path, size, settings.local_tz)]
    if low.endswith(".csv"):
        if study_readers._WRIST_FILE.search(_base(path)):
            head = _heading(path)                            # what it holds counts: an air or weather table may be named like a wristband table
            if not head or "timestamp_unix" in head or not (head[0].startswith("Date") or {"time", "station"} <= set(head)):
                return [_Table(path, path, _base(path), size)]
        if not _can_open(path):                              # nothing can be told about it (study_scan._starts_with_date would call it an air table)
            return [_unknown(_base(path), path, f"The file {_base(path)} could not be opened. Check that you may read it and that no other program is using "
                             "it.", size)]
        if study_scan._starts_with_date(path):
            return [_air_item(path, size, settings)]
        if {"time", "station"} <= set(_heading(path)):
            return [_weather_item(path, size, settings.local_tz)]
        return [_unknown(_base(path), path, _WHY_UNZIPPED if _is_export_part(low) else _WHY_TABLE, size)]
    return [_unknown(_base(path), path, _WHY_UNZIPPED if _is_export_part(low) else _WHY_UNKNOWN, size)]


def _stream(ref) -> str:
    """The data name of a wristband file, for example "pulse-rate"."""
    match = study_readers._WRIST_FILE.search(_base(ref))
    return match.group(2).lower() if match else ""


def _file_date(name: str) -> str | None:
    """The date in the name of a wristband file, when it is a real one."""
    match = study_readers._WRIST_FILE.search(name)
    if not match:
        return None
    try:
        return dt.date.fromisoformat(match.group(1)).isoformat()
    except ValueError:
        return None


def _wrist_item(job: _Job, tables: list, wrist_id: str, date: str | None, settings: StudySettings) -> Item:
    """One item of the tables of one wristband on one date; a table that is there twice with the same content is taken once."""
    kept: list = []
    for table in tables:
        if not any(_stream(k.base) == _stream(table.base) and _same(k.local, table.local, job) for k in kept):
            kept.append(table)
    copies = len(tables) - len(kept)
    kept.sort(key=lambda t: t.base.casefold())
    who = wrist_id or "without a number"
    name = kept[0].base if len(kept) == 1 else f"Wristband {who}, {checks.date_text(date or '(no date)')} ({len(kept)} tables)"
    item = Item("wrist", [t.ref for t in kept], name, sum(t.size for t in kept), wrist_id=wrist_id, sizes=[t.size for t in kept], date=date)

    def read():
        data = study_readers.read_wrist([t.local for t in kept], settings.wrist_label_offset_s)
        spans = checks.wrist_spans(data)
        worn = [(s.start_s, s.end_s) for s in spans if s.kind == "worn"]
        used = worn or [(s.start_s, s.end_s) for s in spans] or [(s.start_s, s.end_s) for s in checks.merge_spans((t, t + 60) for t in data.minutes)]
        if worn:
            words = "Worn on the wrist from"
        elif any(row["wear_pct"] is not None for row in data.minutes.values()):
            words = "Never worn on the wrist; its values run from"
        else:                                                # no table says whether it was worn
            words = "Values from"
        return words, used

    value, why = study_scan._attempt(kept[0].local, read)
    if value is None:
        item.detail = item.problem = why
        return item
    words, item.spans = value
    names = ", ".join(sorted(_stream(t.base) for t in kept))
    if item.spans:
        item.start_s, item.end_s = min(s for s, _ in item.spans), max(e for _, e in item.spans)
        item.detail = f"{words} {_when(item.start_s, item.end_s, settings.local_tz)}."
    else:
        item.detail = "These tables hold no rows."
    item.detail += f" Data: {names}."
    if copies:
        item.detail += f" {copies} further {'copy' if copies == 1 else 'copies'} of the same tables {'is' if copies == 1 else 'are'} left aside."
    return item


def _group_wristband(job: _Job, found: list, settings: StudySettings) -> list:
    """`found` holds Items and wristband tables in the order they were met: the tables of one wristband id and date become one Item, at the place of the
    first of them. A table that cannot be read stays an Item of its own, with the reason."""
    out: list = list(found)
    readable: list = []                                      # (place, table, wristband id, date)
    for place, entry in enumerate(found):
        if not isinstance(entry, _Table):
            continue
        job.check()
        out[place] = None
        date = _file_date(entry.base)
        data, why = (None, entry.problem) if entry.problem else study_scan._attempt(
            entry.local, lambda: study_readers.read_wrist([entry.local], settings.wrist_label_offset_s))
        if data is None:
            out[place] = Item("wrist", [entry.ref], entry.base, entry.size, detail=why, problem=why, sizes=[entry.size], date=date)
        else:
            readable.append((place, entry, data.wrist_id, date))
    groups: dict = {}
    prefix = {place: study_readers._WRIST_FILE.split(entry.base)[0].casefold() for place, entry, _, _ in readable}
    for place, entry, wrist_id, date in sorted(readable, key=lambda r: (not r[2], r[0])):     # tables that name their band first
        key = (wrist_id, date or "")
        if not wrist_id:                                     # a table without an id joins the one band of that date whose files are named like it
            like = [k for k, members in groups.items() if k[0] and k[1] == (date or "") and any(prefix[p] == prefix[place] for p, _ in members)]
            key = like[0] if len(like) == 1 else ("", date or "", prefix[place])
        groups.setdefault(key, []).append((place, entry))
    for key, members in groups.items():
        job.check()
        out[min(p for p, _ in members)] = _wrist_item(job, [t for _, t in members], key[0], key[1] or None, settings)
    return [item for item in out if item is not None]


def recognise(paths, settings: StudySettings | None = None, progress=None, cancelled=None) -> list:
    """What the files and folders that a person chose or dropped are (see the top of this module). A list of Item; nothing is changed or written there."""
    settings = settings or StudySettings()
    job = _Job(progress, cancelled)
    if isinstance(paths, (str, bytes, os.PathLike)):
        paths = [paths]
    job.tell(0.0, "Looking for files")
    found = _gather(job, paths)
    stamps: dict = {}                                        # _key(path) -> its time of change before it was read
    with tempfile.TemporaryDirectory(prefix="gazewake-add-", ignore_cleanup_errors=True) as folder:
        scratch = _Scratch(folder, MAX_UNPACK_BYTES)
        looked: list = []
        for number, entry in enumerate(found):
            if isinstance(entry, Item):
                looked.append(entry)
                continue
            job.tell(0.05 + 0.85 * number / len(found), f"Looking at {_base(entry)}")
            stamps[_key(entry)] = _stamp(entry)
            looked.extend(_look_at(job, entry, settings, scratch))
        job.tell(0.9, "Putting the wristband tables together")
        items = _group_wristband(job, looked, settings)
    for item in items:
        item.stamps = [stamps.get(_key(ref[0] if isinstance(ref, tuple) else ref)) for ref in item.files]
    job.tell(1.0, "The files have been looked at.")
    return items


# ------------------------------------------------------------------------------------------------------------------ the study folder as it is now
@dataclass
class _Study:
    root: str
    data_folder: str
    settings: StudySettings | None = None
    corrections: list = field(default_factory=list)
    described: dict = field(default_factory=dict)            # _key(participant folder) -> ParticipantInfo of the reading that was given


def _nothing_there(root: str) -> bool:
    """Does the folder hold no file at all and no day folder (apart from _gazewake and what the system makes itself)? Then a study can be started in it."""
    waiting, looked = [root], 0
    while waiting:
        folder = waiting.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    looked += 1
                    if looked > MAX_ENTRIES:
                        return False
                    if entry.name.casefold() in study_scan._SYSTEM_FILES:
                        continue
                    real = entry.is_dir(follow_symlinks=False) and not study_corrections.is_link(entry.path)
                    if real and folder == root and entry.name.casefold() == study_scan.OWN_FOLDER:
                        continue
                    if not real or study_scan.day_of_folder(entry.name):
                        return False
                    waiting.append(entry.path)
        except OSError:
            return False
    return True


def _data_folder(root: str) -> str:
    """The folder that holds, or will hold, the day folders. StudyError for a folder that is neither a study nor empty."""
    try:
        return study_scan.find_data_folder(root)
    except StudyError:
        if _nothing_there(root):
            return root
        raise


def _open(info_or_folder) -> _Study:
    if isinstance(info_or_folder, StudyInfo):
        info = info_or_folder
        root = study_scan._checked_root(info.root)
        data = os.path.abspath(info.data_folder)
        if not os.path.isdir(data):
            raise StudyError("The folder with the study data was not found. Read the study folder again.")
        return _Study(root, data, info.settings, study_corrections.active(info.corrections), {_key(p.folder): p for p in info.participants})
    root = study_scan._checked_root(info_or_folder)
    data = _data_folder(root)
    return _Study(root, data, study_scan.load_settings(root, data), study_corrections.active(study_corrections.load(root)))


def settings_for(info_or_folder) -> StudySettings:
    """The settings to call recognise() with. StudyError for a folder that cannot receive data: not a study and not empty, or its files cannot be used."""
    return _open(info_or_folder).settings


def can_start_study(folder) -> bool:
    """Does the folder hold nothing but possibly _gazewake (and what the system makes itself), and can it receive data: can a new study be started in it?
    Nothing is changed. It may look at many folders, so a screen asks on a worker thread."""
    try:
        root = study_scan._checked_root(folder)
        if not _nothing_there(root):
            return False
        settings_for(root)
    except (StudyError, OSError, ValueError):
        return False
    return True


@dataclass
class _Place:
    """One participant folder."""
    day: str
    pid: str
    path: str
    name: str
    readable: bool = True
    folders: dict = field(default_factory=dict)              # "eye" / "gps" / "wrist" -> names of the folders that study_scan reads for it
    files: dict = field(default_factory=dict)                # ... -> the paths of the files that study_scan looks at for it
    problems: dict = field(default_factory=dict)             # ... -> the Finding with which study_scan leaves them aside, or None


@dataclass
class _DayFolder:
    day: str
    name: str
    path: str
    readable: bool = True
    people: list = field(default_factory=list)               # _Place
    air_folders: list = field(default_factory=list)          # names
    air_files: list = field(default_factory=list)
    air_problem: object = None


@dataclass
class _Disk:
    days: dict = field(default_factory=dict)                 # "YYYY-MM-DD" -> _DayFolder
    weather: list = field(default_factory=list)              # the weather files that study_scan reads
    known: dict = field(default_factory=dict)                # _key(participant folder) -> _Known

    def places(self) -> list:
        return [p for day in sorted(self.days) for p in self.days[day].people]

    def at(self, day: str, pid: str) -> list:
        return [p for p in self.days[day].people if p.pid == pid] if day in self.days else []

    def numbers(self) -> set:
        return {int(p.pid[1:]) for p in self.places()}

    def other_days(self, pid: str, day: str) -> list:
        return sorted({p.day for p in self.places() if p.pid == pid and p.day != day})


def _source_files(scan, source: str, folders: list, loose: list) -> list:
    """Every file that study_scan._find_source looks at. Needed only when it uses none of them (two files, two folders) and so does not name them."""
    if source == "wrist":
        wanted, depth = (lambda name: study_scan._WRIST_FILE.search(name) is not None), study_scan._DEEP
    else:
        wanted, depth = study_scan._suffix(".zip" if source == "eye" else ".gpx"), 1
    files = [path for folder in folders for path in scan.files(folder.path, depth, wanted)[0]]
    return files + [entry.path for entry in loose if wanted(entry.name)]


def _look(study: _Study, job: _Job) -> _Disk:
    """What the study folder holds now, found the way study_scan finds it. No data file is read except the first line of tables beside the day folders."""
    scan = study_scan._Scan(None, job.cancelled)
    top = scan.list(study.data_folder)
    if top is None:
        raise StudyError("The folder with the study data could not be read. Check that you may open it.")
    disk = _Disk()
    for entry in top.folders:
        day = study_scan.day_of_folder(entry.name)
        if day is None:
            continue
        folder = disk.days[day] = _DayFolder(day, entry.name, entry.path)
        listing = scan.list(entry.path)
        if listing is None:
            folder.readable = False
            continue
        air = []
        for sub in listing.folders:
            pid = study_scan.participant_of_folder(sub.name)
            if pid is None:
                if study_scan.is_air_folder(sub.name):
                    air.append(sub)
                continue
            place = _Place(day, pid, sub.path, sub.name)
            folder.people.append(place)
            inside = scan.list(sub.path)
            if inside is None:
                place.readable = False
                continue
            for source in PERSON_KINDS:
                folders = [f for f in inside.folders if study_scan.source_of_folder(f.name) == source]
                place.folders[source] = [f.name for f in folders]
                found = study_scan._find_source(scan, source, folders, inside.files)
                place.problems[source] = found.problem
                place.files[source] = found.files if found.problem is None else _source_files(scan, source, folders, inside.files)
        folder.air_folders = [f.name for f in air]
        found = study_scan._find_air(scan, air, listing.files)
        folder.air_problem, folder.air_files = found.problem, found.files
        if found.problem is not None:                        # as in _source_files: study_scan names none of the files then
            folder.air_files = [path for f in air for path in scan.files(f.path, 1, study_scan._suffix(".csv"))[0]]
            folder.air_files += [e.path for e in listing.files if e.name.casefold().endswith(".csv") and study_scan._starts_with_date(e.path)]
    disk.weather = study_scan._weather_files(scan, study.root, study_scan._candidates(study.root, study.data_folder))
    return disk


@dataclass
class _Known:
    """The times and numbers of one participant that new files are compared with."""
    eye: list = field(default_factory=list)                  # (start_s, end_s)
    walk: list = field(default_factory=list)
    worn: list = field(default_factory=list)
    recordings: set = field(default_factory=set)
    wrist_ids: set = field(default_factory=set)


def _read(what: str, paths: list, extra: tuple, reader):
    """reader() on files of the study, remembered while they stay as they are; None when they cannot be read."""
    try:
        marks = tuple((_key(p), os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in paths)
    except (OSError, ValueError):
        return None
    return _remember((what, marks, extra), lambda: study_scan._attempt(paths[0], reader)[0])


def _band_of(path: str) -> str:
    """The wristband id that a wristband table of the study names; "" when it names none or cannot be read."""
    return _read("band", [path], (), lambda: study_readers.read_wrist([path], 0).wrist_id) or ""


def _known(study: _Study, disk: _Disk, place: _Place, job: _Job) -> _Known:
    """From the reading of the study when it describes the same files, else from the files themselves (read as the study scan reads them)."""
    key = _key(place.path)
    if key in disk.known:
        return disk.known[key]
    job.check()
    known = disk.known[key] = _Known()
    if not place.readable:
        return known
    settings = study.settings
    offsets = offsets_for(study.corrections, place.pid, place.day)
    info = study.described.get(key)

    def usable(source: str) -> list:
        return [] if place.problems[source] is not None else place.files[source]

    def described(source: str):
        if info is None or info.day != place.day or source not in info.sources:
            return None
        found = info.sources[source]
        same = sorted(map(_key, found.files)) == sorted(map(_key, usable(source)))
        return found if same else None

    for path in place.files["eye"]:
        data = _read("eye", [path], (), lambda: study_readers.read_eye_info(path))
        if data is None:
            continue
        if data.recording_id:
            known.recordings.add(data.recording_id.casefold())
        if usable("eye"):
            known.eye += [(s.start_s, s.end_s) for s in checks.eye_spans(data)]
    files = usable("gps")
    if len(files) == 1:
        if described("gps") is not None:
            walk = info.walk
        else:
            walk = _read("gps", files, (offsets["gps"],),
                         lambda: (checks.walk_of(checks.gps_fixes(study_readers.read_gps(files[0], offsets["gps"]))),))
            walk = walk[0] if walk else None
        if walk is not None:
            known.walk = [(walk.start_s, walk.end_s)]
    files = usable("wrist")
    if files:
        found = described("wrist")
        if found is None:
            spans = _read("worn", files, (settings.wrist_label_offset_s, offsets["wrist"]), lambda: checks.wrist_spans(
                study_readers.read_wrist(files, settings.wrist_label_offset_s, offsets["wrist"])))
        else:
            spans = found.spans
        known.worn = [(s.start_s, s.end_s) for s in spans or () if s.kind == "worn"]
    for path in place.files["wrist"]:                        # one table that names the band is enough
        band = _band_of(path)
        if band:
            known.wrist_ids.add(band.casefold())
            break
    return known


def _in_study(disk: _Disk, item: Item, job: _Job):
    """(participant folder, Targets) when the study already holds this very eye export, GPS track or wristband tables with some participant."""
    if item.kind not in PERSON_KINDS or (item.kind == "wrist" and item.start_s is None):   # a table without rows is the same for every band
        return None
    for place in disk.places():
        targets = []
        for ref, size in zip(item.files, item.sizes):
            twin = next((p for p in place.files.get(item.kind, ()) if (item.kind != "wrist" or _stream(p) == _stream(ref)) and _same(ref, p, job)), None)
            if twin is None:
                break
            targets.append(Target(ref, twin, size, True))
        if targets and len(targets) == len(item.files):
            return place, targets
    return None


# ------------------------------------------------------------------------------------------------------------------ may it go there?
@dataclass
class _Verdict:
    status: str
    reason: str = ""
    files: list = field(default_factory=list)                # Target
    folder: str = ""                                         # the destination folder, absolute


def _blocked(reason: str) -> _Verdict:
    return _Verdict(BLOCKED, reason)


def _day_name(day) -> str:
    """The day folder of "YYYY-MM-DD", or "" when no folder that study_scan reads stands for that day."""
    if not isinstance(day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        return ""
    name = day[2:4] + day[5:7] + day[8:10]
    return name if study_scan.day_of_folder(name) == day else ""


def _path_problem(root: str, folder: str) -> str:
    """Why nothing may be put into `folder`: outside the study, through a link, or a file where a folder is needed."""
    outside = "The place for it lies outside the study folder, so nothing is put there."
    try:
        parts = os.path.relpath(folder, root).split(os.sep)
    except ValueError:                                                       # another drive
        return outside
    if parts[0] in (os.curdir, os.pardir):
        return outside
    current = reached = root
    for part in parts:
        current = os.path.join(current, part)
        if not os.path.lexists(current):
            break
        if study_corrections.is_link(current):
            return f"The folder {part} of the study is a link to another place, which is not followed, so nothing is put there."
        if not os.path.isdir(current):
            return f"A file named {part} is where the study needs a folder of that name. Move that file somewhere else yourself."
        reached = current
    real_root, real = (os.path.normcase(os.path.realpath(p)) for p in (root, reached))
    if real != real_root and not real.startswith(real_root.rstrip(os.sep) + os.sep):
        return outside
    return ""


def _finish(study: _Study, folder: str, targets: list, job: _Job) -> _Verdict:
    """The last look at the places of the new files: none of them may be taken."""
    for target in targets:
        if target.present or not os.path.lexists(target.destination):
            continue
        name = os.path.basename(target.destination)
        if not study_corrections.is_link(target.destination) and os.path.isfile(target.destination) and _same(target.source, target.destination, job):
            target.present = True
            continue
        return _blocked(f"Something named {name} already lies in that folder and holds something else. Nothing is ever replaced: if the new file should take "
                        "its place, first move the old one out of the study folder yourself.")
    if all(t.present for t in targets):
        return _Verdict(ALREADY_THERE, "The study already holds this in that place, so there is nothing to add.", targets, folder)
    return _Verdict(READY, "", targets, folder)


def _one_file(study: _Study, folder: str, item: Item, existing: list, taken: str, job: _Job) -> _Verdict:
    """A place that holds exactly one file: the eye export or the GPS track of a participant, the air file of a day."""
    ref, size = item.files[0], item.sizes[0]
    twin = next((p for p in existing if _same(ref, p, job)), None)
    if twin is not None:
        return _Verdict(ALREADY_THERE, "The study already holds this in that place, so there is nothing to add.", [Target(ref, twin, size, True)],
                        os.path.dirname(twin))
    if existing:
        names = ", ".join(os.path.basename(p) for p in existing[:5])
        return _blocked(f"{taken}: {names}. There can be only one. If the new file should replace it, first move the old file out of the study folder "
                        "yourself.")
    return _finish(study, folder, [Target(ref, os.path.join(folder, _base(ref)), size)], job)


def _source_problem(item: Item) -> str:
    """The files of an item: names that can be used, still there, and not written to since they were looked at (their size and time of change)."""
    for ref, size, stamp in zip(item.files, item.sizes, item.stamps or [None] * len(item.files)):
        name = _base(ref)
        why = _name_problem(name)
        if why:
            return f'The file "{name}" cannot be added. {why[:1].upper()}{why[1:]}'
        now = _size_of(ref)
        if now is None:
            return f"The file {name} is no longer there, or it cannot be opened."
        if now != size or stamp is not None and _stamp(ref) != stamp:
            return f"The file {name} has changed since it was looked at (it may still have been downloading). Add it again."
    return ""


def _verdict(study: _Study, disk: _Disk, item: Item, day, pid, job: _Job, held: bool = True) -> _Verdict:
    """May this item be added for this day and participant, and where would its files go? Asked again just before copying. `held`: an eye export, GPS track
    or wristband tables that the study holds with any participant are already there; without it (the person chose the place, or the plan that is being
    copied settled it) only the place itself counts."""
    if item.kind not in KINDS or item.kind == "unknown" or item.problem:
        return _Verdict(CANNOT_BE_ADDED, item.problem or _WHY_UNKNOWN)
    why = _source_problem(item)
    if why:
        return _blocked(why)
    if item.kind == "weather":
        ref, size = item.files[0], item.sizes[0]
        twin = next((p for p in disk.weather if _same(ref, p, job)), None)
        if twin is not None:
            return _Verdict(ALREADY_THERE, "The study already holds this weather table.", [Target(ref, twin, size, True)], os.path.dirname(twin))
        folder = os.path.join(study.root, study_scan.OWN_FOLDER, "weather")
        why = _path_problem(study.root, folder)
        return _blocked(why) if why else _finish(study, folder, [Target(ref, os.path.join(folder, _base(ref)), size)], job)
    there = _in_study(disk, item, job) if held else None
    if there is not None:
        place, targets = there
        return _Verdict(ALREADY_THERE, f"This is already in the study, with {place.pid} on {checks.date_text(place.day)}, so it is not added again.", targets,
                        os.path.dirname(targets[0].destination))
    if day is None:
        return _blocked("The day of this file is not known, so there is no place for it.")
    if not _day_name(day):
        return _blocked(f"No day folder can be made for {checks.date_text(str(day))} (the study takes days of the years 2020 to 2035). The clock of the "
                        "device was probably wrong: choose the right day.")
    if item.kind in PERSON_KINDS:
        if not pid:
            return _Verdict(NEEDS_PARTICIPANT, "Choose the participant it belongs to.")
        if study_scan.participant_of_folder(pid) != pid:
            return _blocked(f'"{pid}" is not a participant number. A number is written like P01.')
        others = disk.other_days(pid, day)
        if others:
            return _blocked(f"The number {pid} is already used on {', '.join(checks.date_text(d) for d in others)}. Each participant needs a number of its "
                            "own: choose another one, or another day.")
    folder = disk.days.get(day)
    if folder is not None and not folder.readable:
        return _blocked(f"The day folder {folder.name} cannot be read. Check that you may open it.")
    day_path = folder.path if folder is not None else os.path.join(study.data_folder, _day_name(day))

    if item.kind == "air":
        if folder is not None and folder.air_problem is not None and folder.air_problem.code.endswith("_UNREADABLE"):
            return _blocked(folder.air_problem.text)
        names = folder.air_folders if folder is not None else []
        sub = next((n for n in names if n.casefold() == _FOLDER_NAMES["air"]), names[0] if names else _FOLDER_NAMES["air"])
        target = os.path.join(day_path, sub)
        why = _path_problem(study.root, target)
        if why:
            return _blocked(why)
        return _one_file(study, target, item, folder.air_files if folder is not None else [],
                         f"The day {checks.date_text(day)} already has an air-sensor file", job)

    people = disk.at(day, pid)
    if len(people) > 1:
        return _blocked(f"More than one folder stands for {pid} on this day ({', '.join(p.name for p in people)}), so the study cannot tell them apart. Keep "
                        "only one of them.")
    place = people[0] if people else None
    if place is not None and not place.readable:
        return _blocked(f"The folder {place.name} cannot be read. Check that you may open it.")
    folders = place.folders[item.kind] if place is not None else []
    if len(folders) > 1:
        return _blocked(f"{pid} has {len(folders)} folders for the {_DEVICE[item.kind]} ({', '.join(folders)}), so the study uses neither. Keep only one of "
                        "them.")
    problem = place.problems[item.kind] if place is not None else None
    if problem is not None and problem.code.endswith("_UNREADABLE"):
        return _blocked(problem.text)
    target = os.path.join(day_path, place.name if place is not None else pid, folders[0] if folders else _FOLDER_NAMES[item.kind])
    why = _path_problem(study.root, target)
    if why:
        return _blocked(why)
    existing = place.files[item.kind] if place is not None else []
    if item.kind != "wrist":
        return _one_file(study, target, item, existing, f"{pid} already has {_ONE_OF[item.kind]}", job)
    targets = []
    for ref, size in zip(item.files, item.sizes):
        taken = [p for p in existing if _stream(p) == _stream(ref)]
        twin = next((p for p in taken if _same(ref, p, job)), None)
        if twin is not None:
            targets.append(Target(ref, twin, size, True))
        elif taken:
            return _blocked(f'{pid} already has a wristband file for the data "{_stream(ref)}": {", ".join(os.path.basename(p) for p in taken[:5])}. There can '
                            "be only one. If the new file should replace it, first move the old file out of the study folder yourself.")
        else:
            targets.append(Target(ref, os.path.join(target, _base(ref)), size))
    if item.wrist_id and not all(t.present for t in targets):    # study_readers.read_wrist refuses tables of two bands for one participant
        for path in existing:
            band = _band_of(path)
            if band and band != item.wrist_id:
                return _blocked(f"{pid} has wristband files of another wristband ({band}, in {os.path.basename(path)}) than these ({item.wrist_id}). The "
                                "study cannot read the tables of two wristbands for one participant: choose the participant these belong to.")
    return _finish(study, target, targets, job)


# ------------------------------------------------------------------------------------------------------------------ suggesting day and participant
def _total(spans: list) -> int:
    return sum(end - start for start, end in spans)


def _fits(first: list, second: list) -> bool:
    """Do two sets of (start, end) share at least a minute (or all of the shorter one)?"""
    shared = sum(max(0, min(a, c) - max(b, d)) for b, a in first for d, c in second)
    return bool(first and second) and shared >= max(1, min(MIN_OVERLAP_S, _total(first), _total(second)))


def _own_day(item: Item, tz: str) -> str | None:
    if item.kind == "weather":
        return None
    return _local_day(item.start_s, tz) if item.start_s is not None else item.date


def _two_days(item: Item, tz: str) -> str:
    if item.kind == "weather" or item.start_s is None:
        return ""
    first, last = _local_day(item.start_s, tz), _local_day(max(item.start_s, item.end_s - 1), tz)
    if first == last:
        return ""
    return f" It starts on {checks.date_text(first)} and ends on {checks.date_text(last)}; it is filed under the day it starts."


def _code(wrist_id: str) -> str | None:
    match = _CODE_AT_END.search(wrist_id.strip())
    return study_scan.participant_of_folder(match.group(1)) if match else None


@dataclass
class _Guess:
    row: Planned
    how: str = "none"                                        # "sure" (by a number in the files), "time" (by overlap), "many", "none"
    pid: str | None = None
    why: str = "No participant of this day fits it. Choose one, or a new number."


def _holders(study: _Study, disk: _Disk, recording_id: str, job: _Job) -> list:
    """[(day, participant), ...] of the participant folders that hold an eye export with this recording id."""
    return sorted({(p.day, p.pid) for p in disk.places() if recording_id.casefold() in _known(study, disk, p, job).recordings})


def _wants(study: _Study, disk: _Disk, row: Planned, pid: str, job: _Job, earlier: int = 0) -> bool:
    """Could this item be what the participant of that day is still without, judged by the times? `earlier`: seconds taken off the times of the item."""
    people = disk.at(row.day, pid)
    kind = row.item.kind
    if any(not p.readable or p.files[kind] or len(p.folders[kind]) > 1 for p in people):
        return False
    shift = offsets_for(study.corrections, pid, row.day).get(kind, 0)       # the study would read the new file with this saved change
    mine = [(start + shift - earlier, end + shift - earlier) for start, end in row.item.spans]
    for place in people:
        known = _known(study, disk, place, job)
        others = {"eye": (known.walk, known.worn), "gps": (known.eye,), "wrist": (known.walk, known.eye)}[kind]
        if any(_fits(mine, spans) for spans in others):
            return True
    return False


def _guess(study: _Study, disk: _Disk, row: Planned, job: _Job) -> _Guess:
    item, guess = row.item, _Guess(row)

    def many(pids) -> _Guess:
        guess.how, guess.why = "many", f"More than one participant fits ({', '.join(pids)}), so none is chosen."
        return guess

    if item.kind == "eye" and item.recording_id:
        found = _holders(study, disk, item.recording_id, job)
        if len(found) == 1:
            row.day, guess.pid = found[0]
            guess.how, guess.why = "sure", f"The study already holds this recording (the same recording id) with {guess.pid}."
            return guess
        if found:
            return many(f"{pid} on {checks.date_text(day)}" for day, pid in found)
    if row.day is None:
        guess.why = "Its day is not known."
        return guess
    pids = _by_number(p.pid for p in disk.days[row.day].people) if row.day in disk.days else []
    if item.kind == "wrist" and item.wrist_id:
        code = _code(item.wrist_id)
        same = {pid for pid in pids if any(item.wrist_id.casefold() in _known(study, disk, p, job).wrist_ids for p in disk.at(row.day, pid))}
        named = same | ({code} & set(pids))
        if len(named) == 1:
            guess.how, guess.pid = "sure", next(iter(named))
            guess.why = (f"{guess.pid} of this day has files with the same wristband id." if same else
                         f"The wristband id ends in {guess.pid}, a participant of this day.")
            return guess
        if named:
            return many(_by_number(named))
    fitting = [pid for pid in pids if _wants(study, disk, row, pid, job)]
    if fitting and item.zoneless:                            # the times may be the phone's own clock: whoever fits them read that way is a rival
        ahead = timeutil.utc_offset_s(item.start_s * 1_000_000_000, study.settings.local_tz)
        fitting = _by_number(fitting + [pid for pid in pids if _wants(study, disk, row, pid, job, ahead)])
    if len(fitting) > 1:
        return many(fitting)
    if fitting:
        guess.how, guess.pid = "time", fitting[0]
        guess.why = {"eye": f"{guess.pid} is the only participant of this day without an eye-tracker export whose walk or worn wristband is at the same time.",
                     "gps": f"{guess.pid} is the only participant of this day without a GPS file whose eye recording is at the same time.",
                     "wrist": f"{guess.pid} is the only participant of this day without wristband files whose walk or eye recording is at the same time."}
        guess.why = guess.why[item.kind]
    return guess


def _new_groups(guesses: list, job: _Job) -> list:
    """The files that fit nobody, in groups that belong together: overlapping in time, at most one of each kind, at least two. A file that is there twice
    goes along with its twin."""
    groups = []
    for day in sorted({g.row.day for g in guesses if g.row.day}):
        found, twins = [], {}
        for guess in (g for g in guesses if g.row.day == day):
            twin = next((f for f in found if f.row.item.kind == guess.row.item.kind and _same_files(f.row.item, guess.row.item, job)), None)
            if twin is None:
                found.append(guess)
            else:
                twins.setdefault(twin.row.index, []).append(guess)
        parts: list = []
        for guess in (g for g in found if g.row.item.kind != "wrist"):
            joined = [p for p in parts if any(_fits(guess.row.item.spans, other.row.item.spans) for other in p)]
            parts = [p for p in parts if p not in joined] + [[g for p in joined for g in p] + [guess]]
        bands = [(g, [p for p in parts if any(_fits(g.row.item.spans, o.row.item.spans) for o in p)]) for g in found if g.row.item.kind == "wrist"]
        for guess, near in bands:                            # judged against the eye and GPS files alone: a band worn all day must not join two walks
            if len(near) == 1:
                near[0].append(guess)
        for part in parts:
            kinds = [g.row.item.kind for g in part]
            if len(part) > 1 and len(kinds) == len(set(kinds)):
                groups.append((day, min(g.row.item.start_s for g in part), part + [t for g in part for t in twins.get(g.row.index, ())]))
    return [g for _, _, g in sorted(groups, key=lambda g: g[:2])]


def _same_files(first: Item, second: Item, job: _Job) -> bool:
    return len(first.files) == len(second.files) and all(_same(a, b, job) for a, b in zip(first.files, second.files))


def _suggest(study: _Study, disk: _Disk, every: list, new: list, picked: dict, job: _Job) -> None:
    """Fill pid, day and why of the rows in `new` (eye, gps and wrist files that the study does not hold yet). Nothing is suggested when two answers fit,
    and no suggestion by time goes against a choice of the person. `every`: all rows; `picked`: {row index: (pid, day)}, the choices."""
    own: dict = {}                                           # (kind, day, participant) -> the rows that the person put there
    numbers: dict = {}                                       # participant number -> the days for which the person chose it
    for row in every:
        pid, day = picked.get(row.index, (None, None))
        if pid and row.item.kind in PERSON_KINDS:
            day = day or _own_day(row.item, study.settings.local_tz)
            numbers.setdefault(pid, set()).add(day)
            own.setdefault((row.item.kind, day, pid), []).append(row)
    guesses = []
    for row in new:
        job.check()
        guesses.append(_guess(study, disk, row, job))
    claims: dict = {}
    for guess in (g for g in guesses if g.how in ("time", "sure") and g.row.index not in picked):
        claims.setdefault((guess.row.item.kind, guess.row.day, guess.pid), []).append(guess)
    for place, claim in claims.items():                      # two different files for one empty place
        wanting = [g.row for g in claim] + own.get(place, [])
        for guess in [g for g in claim if g.how == "time"]:  # one that is named by its number keeps the place
            if any(not _same_files(guess.row.item, other.item, job) for other in wanting):
                guess.why = f"More than one new file would fit {guess.pid}, so none is chosen."
                guess.how, guess.pid = "many", None
    nobody = [g for g in guesses if g.how == "none"]
    for guess in (g for g in guesses if g.how == "time"):
        if any(n.row.day == guess.row.day and n.row.item.kind in _RIVALS[guess.row.item.kind] and _fits(n.row.item.spans, guess.row.item.spans)
               and picked.get(n.row.index, (None, None))[0] != guess.pid for n in nobody):
            guess.why = f"It may belong to {guess.pid}, or to a new participant like another new file of the same time, so none is chosen."
            guess.how, guess.pid = "many", None

    groups = _new_groups(nobody, job)
    used = disk.numbers()

    def free(pid: str, day: str) -> bool:
        return int(pid[1:]) not in used and not numbers.get(pid, set()) - {day}

    wanted = []
    for group in groups:
        codes = {_code(g.row.item.wrist_id) for g in group if g.row.item.wrist_id} - {None}
        code = next(iter(codes)) if len(codes) == 1 else None
        wanted.append(code if code and free(code, group[0].row.day) else None)
    given = [code if code and wanted.count(code) == 1 else None for code in wanted]
    taken = {int(pid[1:]) for pid in given if pid}
    for place, group in enumerate(groups):
        day = group[0].row.day
        if given[place] is None:
            number = max(used | taken, default=0) + 1
            while not free(f"P{number:02d}", day):
                number += 1
            given[place] = f"P{number:02d}"
            taken.add(number)
        for guess in group:
            guess.pid = given[place]
            guess.why = f"No participant of this day fits it. It is at the same time as other new files, so they share the new number {given[place]}."
    for guess in guesses:
        guess.row.pid, guess.row.why = guess.pid, guess.why


def _settle(rows: list, leave_out: set, job: _Job) -> None:
    """The rows of one list against each other: one number for two days, two wristbands for one participant, and two items for one place."""
    ready = [r for r in rows if r.status == READY and r.index not in leave_out]
    days: dict = {}
    for row in ready:
        if row.item.kind in PERSON_KINDS:
            days.setdefault(row.pid, set()).add(row.day)
    for row in ready:
        if row.item.kind in PERSON_KINDS and len(days[row.pid]) > 1:
            row.status = BLOCKED
            row.reason = (f"In this list the number {row.pid} is meant for more than one day ({', '.join(checks.date_text(d) for d in sorted(days[row.pid]))})."
                          " Each participant needs a number of its own: choose another one for one of them.")
    bands: dict = {}                                         # (day, participant) -> the wristband ids that this list brings
    named = [r for r in ready if r.status == READY and r.item.kind == "wrist" and r.item.wrist_id]
    for row in named:
        bands.setdefault((row.day, row.pid), set()).add(row.item.wrist_id)
    for row in named:
        ids = bands[(row.day, row.pid)]
        if len(ids) > 1:
            row.status = BLOCKED
            row.reason = (f"In this list the tables of different wristbands ({', '.join(sorted(ids))}) are meant for {row.pid}. The study cannot read the "
                          "tables of two wristbands for one participant: choose another participant for one of them, or leave it out.")
    places: dict = {}                                        # place -> [(row, Target)]
    for row in (r for r in ready if r.status == READY):
        for target in row.to_copy:
            kind = row.item.kind
            if kind == "weather":
                where = (kind, _base(target.source).casefold())
            elif kind == "air":
                where = (kind, row.day)
            else:
                where = (kind, row.day, row.pid, _stream(target.source) if kind == "wrist" else "")
            places.setdefault(where, []).append((row, target))
    rivals: dict = {}                                        # row index -> names of the rows that want one of its places with other content
    for wanting in places.values():
        job.check()
        if all(_same(wanting[0][1].source, target.source, job) for _, target in wanting[1:]):
            continue
        for row, _ in wanting:
            rivals.setdefault(row.index, {}).update({other.index: other.item.name for other, _ in wanting if other is not row})
    for row in ready:
        if row.index in rivals:
            names = ", ".join(dict.fromkeys(rivals[row.index].values()))
            row.status = BLOCKED
            row.reason = (f"Another item of this list wants the same place: {names}. Only one of them can be added. Change the participant or day of the one "
                          "that does not belong there, or leave it out of the list.")
    taken: set = set()
    weather: list = []                                       # the weather tables that are added, whatever their names are
    for row in (r for r in ready if r.status == READY):
        mine = [where for where, wanting in places.items() if any(other is row for other, _ in wanting)]
        twice = row.item.kind == "weather" and any(_same(row.item.files[0], other, job) for other in weather)
        if twice or mine and all(where in taken for where in mine):
            row.status, row.reason = ALREADY_THERE, "Another item of this list holds the same data and is added for that place."
            continue
        for where in taken.intersection(mine):               # a part of this row comes with an earlier one as well
            for other, target in places[where]:
                if other is row:
                    target.twice = True
        taken.update(mine)
        if row.item.kind == "weather":
            weather.append(row.item.files[0])


def _covered_days(item: Item, tz: str) -> list:
    """The local days that a file covers (its first and last ones when there are very many), or the date in its name."""
    if item.start_s is None:
        return [item.date] if item.date else []
    first, last = _local_day(item.start_s, tz), _local_day(max(item.start_s, item.end_s - 1), tz)
    start, count = dt.date.fromisoformat(first), (dt.date.fromisoformat(last) - dt.date.fromisoformat(first)).days
    if count > 31:                                           # a wrong time stamp can stretch a file over years
        return [first, last]
    return [(start + dt.timedelta(days=n)).isoformat() for n in range(count + 1)]


def _elsewhere(study: _Study, disk: _Disk, row: Planned, there, job: _Job) -> str:
    """What the person should know about a place chosen for something that the study already holds with a participant. `there`: the folder that holds it."""
    here = (row.day, row.pid)
    if there is not None:
        if (there.day, there.pid) == here:
            return ""
        text = f" The same data are already in the study with {there.pid} on {checks.date_text(there.day)}."
        if row.item.kind != "gps":
            text += " Added a second time, the study check will report it."
        return text
    if row.item.kind == "eye" and row.item.recording_id:
        others = [(day, pid) for day, pid in _holders(study, disk, row.item.recording_id, job) if (day, pid) != here]
        if others:
            return (f" The study already holds an eye recording with the same recording id with {others[0][1]} on {checks.date_text(others[0][0])}. The "
                    "study check will report it if both stay.")
    return ""


def _saved_change(study: _Study, row: Planned) -> str:
    """What the person should know when a time correction that is saved already will move the times of a new file; "" when none will."""
    kind = row.item.kind
    if kind not in ("gps", "wrist", "air") or not row.day:
        return ""
    shift = offsets_for(study.corrections, row.pid or "", row.day)[kind]
    if not shift:
        return ""
    return (f"A saved time change applies to this file too: the study will read its times moved {study_corrections.shift_text(shift)}. Check the times "
            "after adding (\"Fix time...\").")


def plan(info_or_folder, items, choices=None, progress=None, cancelled=None, leave_out=()) -> list:
    """Where every item would go (see the top of this module). `choices`: {item index: (pid or None, "YYYY-MM-DD" or None)} replaces the suggestion; None for
    the day means the day of the file, None for the participant means "not chosen" (for the air sensor only the day counts, for weather nothing). Give only
    what the person chose: a chosen row is judged for the chosen place alone. `leave_out`: indexes of items that the person will not add, so that they do
    not take a place from the others. StudyError for a folder that cannot receive data. Nothing is written."""
    job = _Job(progress, cancelled)
    job.tell(0.0, "Looking at the study folder")
    study = _open(info_or_folder)
    disk = _look(study, job)
    tz = study.settings.local_tz
    picked: dict = {}
    for index, (pid, day) in (choices or {}).items():
        text = str(pid).strip() if pid else ""
        picked[index] = (study_scan.participant_of_folder(text) or text or None, day or None)
    rows = [Planned(index, item, root=study.root, data_folder=study.data_folder) for index, item in enumerate(items)]
    new = []                                                 # eye, gps and wrist files that the study does not hold yet
    held: dict = {}                                          # row index -> the participant folder that holds the very same data
    for row in rows:
        item = row.item
        if item.problem or item.kind == "unknown":
            continue
        job.tell(0.1 + 0.4 * row.index / max(1, len(rows)), f"Comparing {item.name} with the study")
        row.day = _own_day(item, tz)
        if item.kind == "air":
            row.why = "The day on which its measurements start."
            if row.index not in picked:                      # held already on another day (a file that covers several days)
                other = next((d for d in sorted(disk.days) if any(_same(item.files[0], p, job) for p in disk.days[d].air_files)), None)
                if other is not None:
                    row.day, row.why = other, "The study already holds this file on that day."
        elif item.kind == "weather":
            row.why = "Weather values belong to the whole study, not to one day or participant."
        else:
            there = _in_study(disk, item, job) if not _source_problem(item) else None
            if there is None:
                new.append(row)
            else:
                held[row.index] = there[0]
                row.day, row.pid, row.why = there[0].day, there[0].pid, "The study already holds this there."
    job.tell(0.5, "Comparing the times with the participants of the study")
    _suggest(study, disk, rows, new, picked, job)
    for row in rows:
        job.tell(0.6 + 0.35 * row.index / max(1, len(rows)), f"Finding the place for {row.item.name}")
        usable = not row.item.problem and row.item.kind != "unknown"
        if usable and row.index in picked and row.item.kind != "weather":
            pid, day = picked[row.index]
            row.pid, row.day = (pid if row.item.kind in PERSON_KINDS else None), day or _own_day(row.item, tz)
            row.why, row.chosen = "Chosen by you.", True
            if row.item.kind in PERSON_KINDS and row.pid:
                row.why += _elsewhere(study, disk, row, held.get(row.index), job)
        verdict = _verdict(study, disk, row.item, row.day, row.pid, job, held=not row.chosen)
        row.status, row.reason, row.files = verdict.status, verdict.reason, verdict.files
        row.where = os.path.relpath(verdict.folder, study.root).replace(os.sep, "/") if verdict.folder else ""
        if usable:
            row.why += _two_days(row.item, tz)
        if row.item.kind in PERSON_KINDS:
            row.fresh = bool(row.day and row.pid) and not disk.at(row.day, row.pid)
        if row.status == READY:
            row.note = _saved_change(study, row)
    _settle(rows, set(leave_out), job)
    used = disk.numbers()
    meant: dict = {}                                         # participant number -> the days for which a row of this list means it
    for row in rows:
        if row.item.kind in PERSON_KINDS and row.day and row.pid and study_scan.participant_of_folder(row.pid) == row.pid:
            meant.setdefault(row.pid, set()).add(row.day)
    next_free = f"P{max(used | {int(pid[1:]) for pid in meant}, default=0) + 1:02d}"
    for row in rows:
        if row.item.problem or row.item.kind in ("unknown", "weather"):
            continue
        row.days = sorted({*disk.days, *(d for d in (*_covered_days(row.item, tz), row.day) if _day_name(d))})
        if row.item.kind in PERSON_KINDS and row.day:
            row.people = _by_number(p.pid for p in disk.days[row.day].people) if row.day in disk.days else []
            offered = [pid for pid, days in meant.items() if row.day in days and int(pid[1:]) not in used]
            code = _code(row.item.wrist_id) if row.item.wrist_id else None
            if code and int(code[1:]) not in used and not meant.get(code, set()) - {row.day}:
                offered.append(code)                         # the number that the wristband names
            row.new_people = _by_number(offered)
            if next_free not in row.new_people:
                row.new_people.append(next_free)
    job.tell(1.0, "The places have been worked out.")
    return rows


# ------------------------------------------------------------------------------------------------------------------ copying
class _Failed(Exception):
    """One item cannot be added; the message is a plain sentence."""


def _write_failed(error: OSError, name: str, path: str = "") -> _Failed:
    if error.errno == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112):
        return _Failed(f"The drive is full, so {name} could not be added.")
    too_long = error.errno in (errno.ENOENT, errno.ENAMETOOLONG) or getattr(error, "winerror", None) in (3, 206)
    if len(path) >= _LONG_PATH and too_long:
        return _Failed(f"The full name of {name} in the study folder is too long for Windows, so it could not be added. Move the study folder to a place "
                       "with a shorter name, or give the downloaded file a shorter name.")
    if isinstance(error, PermissionError):
        return _Failed(f"{name} could not be written into the study folder. Check that you may write there and that no other program (for example a sync "
                       "program or a virus scanner) is holding the folder.")
    return _Failed(f"{name} could not be written into the study folder. Check the drive that holds the study.")


def _unreadable_source(name: str) -> _Failed:
    return _Failed(f"The file {name} could not be read. Check that it is still there, that no other program is using it and that it is not damaged.")


def _changed_source(name: str) -> _Failed:
    return _Failed(f"The file {name} has changed since it was looked at, so it was not added. Add it again.")


def _insist(remove, path: str) -> bool:
    """os.remove or os.rmdir of something that this run made, asked again for a moment while another program (a virus scanner, a sync program) holds it.
    True when it is gone."""
    for attempt in range(_RENAME_TRIES):
        try:
            remove(path)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if attempt < _RENAME_TRIES - 1:
                time.sleep(0.05 * (attempt + 1))
        except OSError:                                                      # for example a folder that is not empty
            return False
    return False


@contextlib.contextmanager
def _open_source(ref, size: int, stamp: int | None = None):
    """A download, opened for reading only; _Failed when it is not what it was."""
    path = ref[0] if isinstance(ref, tuple) else ref
    name = _base(ref)
    try:
        localpath.require_local(path, "The file")
        usual = stat.S_ISREG(os.lstat(path).st_mode) and not study_corrections.is_link(path)
        archive = zipfile.ZipFile(path) if usual and isinstance(ref, tuple) else None
    except MemoryError:
        raise
    except Exception:                                                        # noqa: BLE001 - gone, a network link, no longer a zip
        raise _unreadable_source(name) from None
    if not usual:
        raise _unreadable_source(name)
    with archive if archive is not None else contextlib.nullcontext():
        try:
            if archive is None:
                stream = open(path, "rb")
                try:
                    now = os.fstat(stream.fileno()).st_size
                except BaseException:
                    stream.close()
                    raise
            else:
                member = archive.getinfo(ref[1])
                now = member.file_size
                stream = archive.open(member)
        except KeyError:
            raise _changed_source(name) from None
        except MemoryError:
            raise
        except Exception:                                                    # noqa: BLE001 - locked, a password, a way of packing that is not known
            raise _unreadable_source(name) from None
        with stream:
            if now != size or stamp is not None and _stamp(ref) != stamp:
                raise _changed_source(name)
            yield stream


def _exclusive_copy(source: str, target: str, sha: str, job: _Job) -> None:
    """Give a finished temporary file its name where no second name can be given to a file: made as a new file only, never over an existing one."""
    with open(source, "rb") as stream:
        out = open(target, "xb")                                             # FileExistsError: something is there, and stays
        try:
            with out:
                shutil.copyfileobj(stream, out, CHUNK)
                out.flush()
                os.fsync(out.fileno())
            with open(target, "rb") as written:
                if _hash(written, job)[1] != sha:
                    raise OSError(errno.EIO, "the copy differs")
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(target)                                            # made just now by this function
            raise


def _publish(temporary: str, target: str, sha: str, job: _Job) -> None:
    """The temporary file gets its final name in a way that never replaces anything: FileExistsError when something of that name is there."""
    if _WINDOWS:
        for attempt in range(_RENAME_TRIES):
            try:
                os.rename(temporary, target)                                 # on Windows it fails when the target exists
                return
            except PermissionError:                                          # a virus scanner may hold the new file for a moment
                if os.path.lexists(target):
                    raise FileExistsError(errno.EEXIST, "the name is taken") from None
                if attempt == _RENAME_TRIES - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))
    try:
        os.link(temporary, target)                                           # fails when the target exists
    except FileExistsError:
        raise
    except OSError:                                                          # a drive that knows no second names
        _exclusive_copy(temporary, target, sha, job)
    with contextlib.suppress(OSError):
        os.remove(temporary)


class _Writer:
    """The copying of one run: what it made (so that only that can be taken back) and how far it is."""

    def __init__(self, progress, cancelled, total: int):
        self.job = _Job(progress, cancelled)
        self.total, self.done = max(1, 2 * total), 0         # every byte is copied and then read back
        self.folders: list = []                              # made by this run, in the order of making
        self.left = ""                                       # what could not be taken back

    def tick(self, count: int, sentence: str) -> None:
        self.done += count
        self.job.tell(self.done / self.total, sentence)

    def add(self, row: Planned) -> Added:
        """Copy the files of one ready row, all of them or none. _Failed, StudyError or StudyCancelled."""
        root = study_scan._checked_root(row.root)
        study = _Study(root, _data_folder(root))
        if _key(study.data_folder) != _key(row.data_folder):
            raise _Failed(_CHANGED_STUDY)
        disk = _look(study, self.job)                        # asked again: something may have arrived since the list was made
        verdict = _verdict(study, disk, row.item, row.day, row.pid, self.job, held=False)      # the plan settled the rest: only the place counts now
        if verdict.status != READY:
            raise _Failed(verdict.reason or _CHANGED_STUDY)
        agreed = {(t.source, _key(t.destination)) for t in row.to_copy}
        wanted = [t for t in verdict.files if not t.present]
        if any((t.source, _key(t.destination)) not in agreed for t in wanted):
            raise _Failed(_CHANGED_STUDY)
        mine = {_key(folder) for folder in self.folders}
        if row.fresh and any(_key(p.path) not in mine for p in disk.at(row.day, row.pid)):     # the list showed a new participant: now somebody is there
            raise _Failed(f"{row.pid} has appeared in the study folder since this list was made, so nothing was added for it. Look at the list again.")
        stamps = dict(zip(row.item.files, row.item.stamps))
        made: list = []                                      # (path, SHA-256) of the finished files of this item
        try:
            for target in wanted:
                self.copy_file(root, target, made, stamps.get(target.source))
        except BaseException:
            self.take_back(made)
            self.remove_folders()
            raise
        return Added(row.index, row.item.name, row.item.kind, row.day, row.pid, [path for path, _ in made])

    def make_folders(self, root: str, folder: str) -> None:
        current = root
        for part in os.path.relpath(folder, root).split(os.sep):
            current = os.path.join(current, part)
            try:
                os.mkdir(current)
                self.folders.append(current)
            except FileExistsError:
                pass
            except OSError as e:
                raise _write_failed(e, f"the folder {part}", current) from None
            if study_corrections.is_link(current) or not os.path.isdir(current):
                raise _Failed(_CHANGED_STUDY)

    def copy_file(self, root: str, target: Target, made: list, stamp: int | None = None) -> None:
        name = os.path.basename(target.destination)
        folder = os.path.dirname(target.destination)
        sentence = f"Copying {name}"
        self.job.tell(self.done / self.total, sentence)
        temporary, ours = os.path.join(folder, f"{TEMP_PREFIX}{secrets.token_hex(6)}.part"), False
        try:
            with _open_source(target.source, target.size, stamp) as source:
                self.make_folders(root, folder)
                digest, count = hashlib.sha256(), 0
                try:
                    with open(temporary, "xb") as out:
                        ours = True
                        while True:
                            self.job.check()
                            try:
                                piece = source.read(CHUNK)
                            except MemoryError:
                                raise
                            except Exception:                                # noqa: BLE001 - the drive, or a damaged zip member
                                raise _unreadable_source(_base(target.source)) from None
                            if not piece:
                                break
                            count += len(piece)
                            if count > target.size:
                                raise _changed_source(_base(target.source))
                            digest.update(piece)
                            out.write(piece)
                            self.tick(len(piece), sentence)
                        out.flush()
                        os.fsync(out.fileno())
                except OSError as e:
                    raise _write_failed(e, name, target.destination) from None
            if count != target.size or stamp is not None and _stamp(target.source) != stamp:      # written to while it was copied
                raise _changed_source(_base(target.source))
            sha = digest.hexdigest()
            try:
                back = self.read_back(temporary, f"Checking the copy of {name}")
            except OSError:
                raise _Failed(f"The copy of {name} could not be read back to check it, so it was removed.") from None
            if back != (count, sha):
                raise _Failed(f"The copy of {name} did not come out the same as the file (checked by reading it back), so it was removed.")
            self.job.check()
            try:
                _publish(temporary, target.destination, sha, self.job)
            except FileExistsError:
                raise _Failed(f"A file named {name} appeared in the study folder meanwhile. It was left as it is; nothing was replaced.") from None
            except OSError as e:
                raise _write_failed(e, name, target.destination) from None
            made.append((target.destination, sha))
        finally:
            if ours and not _insist(os.remove, temporary):   # gone already when it got its final name
                self.left += (f" A temporary file could not be removed and is still in the study folder: {os.path.basename(temporary)}, in "
                              f"{os.path.relpath(folder, root)}. The study never reads it; you can delete it yourself.")

    def read_back(self, path: str, sentence: str) -> tuple:
        digest, count = hashlib.sha256(), 0
        with open(path, "rb") as stream:
            while True:
                self.job.check()
                piece = stream.read(CHUNK)
                if not piece:
                    return count, digest.hexdigest()
                count += len(piece)
                digest.update(piece)
                self.tick(len(piece), sentence)

    def take_back(self, made: list) -> None:
        """Remove the finished files of an item that is not complete - only those this run made, and only while they still hold what it wrote."""
        kept = []
        for path, sha in reversed(made):
            try:
                if study_corrections.is_link(path) or not os.path.isfile(path):
                    raise OSError("not the file that was written")
                with open(path, "rb") as stream:
                    if _hash(stream, _Job())[1] != sha:
                        raise OSError("changed meanwhile")
                if not _insist(os.remove, path):
                    raise OSError("held by another program")
            except OSError:
                kept.append(os.path.basename(path))
        if kept:
            self.left += f" These files of it had been added already and could not be taken back, so they are still in the study: {', '.join(kept)}."

    def remove_folders(self) -> None:
        """The folders this run made that are empty (os.rmdir removes nothing else)."""
        for folder in reversed(self.folders):
            if not study_corrections.is_link(folder):
                _insist(os.rmdir, folder)
        self.folders = [f for f in self.folders if os.path.isdir(f)]


def _no_room(root: str, needed: int) -> str:
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        return "The free space on the drive of the study could not be found out, so nothing was added."
    if free < needed + SPARE_BYTES:
        return (f"There is not enough free space on the drive of the study: {_size_text(needed + SPARE_BYTES)} are needed (the files and 100 MB to spare), "
                f"{_size_text(free)} are free. Nothing was added.")
    return ""


def copy(planned, progress=None, cancelled=None) -> Report:
    """Add the READY rows of a plan (every one that is given: give the ticked ones only). Each is checked once more, copied into a temporary file beside its
    place, read back and compared, and only then given its name - never over an existing file. An item is added completely or not at all; a stop also takes
    back the files of the item that is being added. Returns a Report; every row that was not added is in it with the reason."""
    report = Report()
    ready = []
    for row in planned:
        if row.status == READY:
            ready.append(row)
        else:
            report.not_added.append(NotAdded(row.index, row.item.name, row.reason or row.status))
    if not ready:
        return report
    needed = sum(row.bytes_to_copy for row in ready)
    full = _no_room(ready[0].root, needed)
    if full:
        report.not_added += [NotAdded(row.index, row.item.name, full) for row in ready]
        return report
    writer = _Writer(progress, cancelled, needed)
    for row in ready:
        writer.left = ""
        reason = ""
        try:
            writer.job.check()
            if report.cancelled:
                raise StudyCancelled()
            added = writer.add(row)
        except StudyCancelled:
            report.cancelled, reason = True, _STOPPED
        except (_Failed, StudyError) as e:
            reason = str(e)
        except MemoryError:
            raise
        except Exception as e:                                               # noqa: BLE001 - one item never ends the run without a report
            reason = f"It could not be added because of an unexpected error ({type(e).__name__})."
        else:
            report.added.append(added)
            report.bytes_copied += row.bytes_to_copy
        if reason:
            report.not_added.append(NotAdded(row.index, row.item.name, reason + writer.left))
            report.left_behind = report.left_behind or bool(writer.left)
    return report
