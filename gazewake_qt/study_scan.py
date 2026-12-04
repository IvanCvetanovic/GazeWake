"""A study folder: where its files are (the layout rules), how they are to be read (the settings) and the scan that reads every participant and says what it
found. Everything is only read; nothing is ever written (the settings are written by study_settings.py, on the person's request). No Qt, standard library only.

    info = scan_study(folder, progress=None, cancelled=None, preview=())  -> study_model.StudyInfo   StudyError: the folder cannot be used
    settings = load_settings(chosen, data_folder)                 -> study_model.StudySettings
    found = read_settings(chosen, data_folder)                    -> SettingsRead: the same settings, and which file each value comes from

TIME CORRECTIONS (study_corrections) in force are added to the GPS, wristband and air-sensor times while the files are read, never to the eye tracker's, so
that everything the scan says is about the corrected data. Every participant concerned gets a note for each correction, and a correction that concerns nobody
is named for the study.
A PREVIEW (`preview`: Correction records that nobody saved) reads the study as if they were saved too, so that a person can look before saving. They are
never written, their sentences say "(preview, not saved)", and StudyInfo.corrections holds the saved ones only: a study is never prepared from a preview.

THE LAYOUT
    <chosen folder>/ ... /<data folder>/<day>/<participant>/<source folders>     and     <day>/<air sensor folder>/*.csv
    data folder    the folder that holds the day folders: the chosen one, else one up to two levels below it; of several, the one whose name ends in "data"
    day            six digits YYMMDD, a real date of 2020 to 2035
    participant    P or p and a number ("p5" is read as P05)
    sources        folders whose name begins with gps; empatica or embrace; eyetracker, eye or neon (capitals, spaces, "_" and "-" do not matter)
    files          one *.gpx, one *.zip, the wristband tables (..._YYYY-MM-DD_<data name>.csv, one for each data name, at any depth); a file may lie one folder
                   deeper than usual, or directly in the participant folder
    air sensor     one *.csv for each day: in a folder whose name begins with atmo, or directly in the day folder with a first column named "Date..."
Names that begin with "_", "." or "~$" and the system files Thumbs.db, desktop.ini and .DS_Store are left out everywhere. Links to other places (symbolic
links and junctions) are never followed. Network paths are refused.
"""
from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import io
import json
import os
import re
import stat
from dataclasses import dataclass, field

from gazewake import localpath, timeutil

from . import study_checks as checks
from . import study_corrections, study_readers
from .study_model import SOURCES, Finding, ParticipantInfo, ReaderError, SourceInfo, StudyError, StudyInfo, StudySettings, offsets_for

__all__ = ["scan_study", "load_settings", "read_settings", "SettingsRead", "StudyCancelled", "find_data_folder", "is_left_out", "day_of_folder",
           "participant_of_folder", "source_of_folder", "is_air_folder"]

PREFERRED_NAME_END = "data"                                  # of several folders with day folders, the one named "...data" (Data, Study_Data) is taken
OWN_FOLDER = "_gazewake"                                     # of the chosen folder: settings.json and weather/*.csv
MAX_SETTINGS_BYTES = 1 << 20
MAX_PARENTS = 3                                              # how many folders above the data folder are asked for an older database program's files
_SYSTEM_FILES = ("thumbs.db", "desktop.ini", ".ds_store")
_SOURCE_PREFIXES = (("gps", ("gps",)), ("wrist", ("empatica", "embrace")), ("eye", ("eyetracker", "eye", "neon")))
_AIR_PREFIXES = ("atmotube", "atmo")
_DATA_SUFFIXES = (".gpx", ".zip", ".csv")                    # a folder that holds such a file "holds data"
_DEEP = 32                                                   # no real study is nested this deeply
_MAX_LOOKED_AT = 20_000                                      # entries looked at in one folder that is not part of the layout
_NAMES_SHOWN = 5
_WRIST_FILE = re.compile(r"_(\d{4}-\d{2}-\d{2})_([a-z\-]+)\.csv$", re.IGNORECASE)
_MOUNT_POINT = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_LEGACY_KEYS = {"local_tz": "local_tz", "atmotube_tz": "air_tz", "pad_min": "pad_min", "empatica_label_offset_s": "wrist_label_offset_s",
                "atmotube_warmup_min": "air_warmup_min", "reference_stations": "weather_stations", "reference_primary_station": "weather_primary"}
_WHAT = {"eye": ("eye tracker", "eye-tracker export (.zip file)"), "gps": ("GPS", "GPS file (.gpx)"), "wrist": ("wristband", "wristband table (.csv)")}
_NO_FILE = {"eye": "No .zip file of the eye tracker was found.", "gps": "No GPS file (.gpx) was found.", "wrist": "No wristband tables (.csv) were found.",
            "air": "No air sensor file (.csv) was found for this day.", "weather": "No weather file was found."}
_NO_DATA_FOLDER = ("No study data was found in this folder. A study has one folder for each day, named with six digits (year, month, day, for example 310304), "
                   "with one folder for each participant (P01, P02, ...) in it. Those day folders must lie in the folder you choose, or at most two folders "
                   "below it.")
_NO_ZONE = ("The times in this GPS file carry no time zone, so they were read as world time (UTC). If the phone wrote local time, the track may be shifted by "
            "a few hours.")


class NoStudyData(StudyError):
    """The folder has no day folder at all. It may hold nothing yet: then a study can be started in it (study_add.can_start_study)."""


class StudyCancelled(Exception):
    """The person stopped the reading of a study folder."""


# ------------------------------------------------------------------------------------------------------------------ the layout rules
def is_left_out(name: str) -> bool:
    """Files and folders that are never looked at."""
    return name.startswith(("_", ".", "~$")) or name.casefold() in _SYSTEM_FILES


def day_of_folder(name: str) -> str | None:
    """"YYYY-MM-DD" for a day folder name like 310304, else None."""
    if not re.fullmatch(r"[0-9]{6}", name):
        return None
    year = 2000 + int(name[:2])
    if not 2020 <= year <= 2035:
        return None
    try:
        return dt.date(year, int(name[2:4]), int(name[4:])).isoformat()
    except ValueError:
        return None


def participant_of_folder(name: str) -> str | None:
    """"P05" for P5, p05 or P005, else None."""
    match = re.fullmatch(r"[Pp]([0-9]+)", name)
    return f"P{int(match.group(1)):02d}" if match else None


def _plain(name: str) -> str:
    return re.sub(r"[ _\-]", "", name.casefold())


def source_of_folder(name: str) -> str | None:
    """"gps", "wrist" or "eye" for a source folder of a participant, else None."""
    plain = _plain(name)
    return next((source for source, prefixes in _SOURCE_PREFIXES if plain.startswith(prefixes)), None)


def is_air_folder(name: str) -> bool:
    return _plain(name).startswith(_AIR_PREFIXES)


# ------------------------------------------------------------------------------------------------------------------ looking at folders
@dataclass
class _Listing:
    folders: list = field(default_factory=list)              # os.DirEntry, by name
    files: list = field(default_factory=list)                # os.DirEntry, by name
    links: list = field(default_factory=list)                # the names of the links that are left out


def _is_link_stat(info) -> bool:
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == _MOUNT_POINT


def _list(path: str) -> _Listing | None:
    """What is in a folder, without the left-out names and without following any link; None when it cannot be read."""
    try:
        with os.scandir(path) as entries:
            ordered = sorted(entries, key=lambda e: (e.name.casefold(), e.name))
    except (OSError, ValueError):
        return None
    out = _Listing()
    for entry in ordered:
        if is_left_out(entry.name):
            continue
        try:
            if entry.is_symlink() or _is_link_stat(entry.stat(follow_symlinks=False)):
                out.links.append(entry.name)
            elif entry.is_dir(follow_symlinks=False):
                out.folders.append(entry)
            elif entry.is_file(follow_symlinks=False):
                out.files.append(entry)
        except OSError:
            continue
    return out


def _plain_path(base: str, *parts: str) -> tuple[str | None, bool]:
    """(base/part/part..., False) when every part exists and none is a link; (None, True) when one is a link; (None, False) when one is not there."""
    path = base
    for part in parts:
        path = os.path.join(path, part)
        try:
            info = os.lstat(path)
        except (OSError, ValueError):
            return None, False
        if _is_link_stat(info):
            return None, True
    return path, False


def _checked_root(folder) -> str:
    """The absolute path of the chosen folder, after the checks that come before anything is read."""
    try:
        text = os.fsdecode(os.fspath(folder))
    except TypeError:
        raise StudyError("No study folder was given.") from None
    if not text.strip():
        raise StudyError("No study folder was given.")
    try:
        localpath.require_local(text, "The study folder")                    # judged from the text before the file system is asked
        root = os.path.abspath(text)
        localpath.require_local(root, "The study folder")
    except localpath.NetworkPathError:
        raise StudyError("The study folder is on a network, or is a link to a folder on a network. Copy the study to a drive in this PC and open that "
                         "copy.") from None
    except (OSError, ValueError):
        raise StudyError("The name of the study folder cannot be used.") from None
    if not os.path.isdir(root):
        raise StudyError("The study folder was not found, or it is not a folder. Check that it still exists.")
    return root


def _holds_days(listing: _Listing) -> bool:
    return any(day_of_folder(entry.name) for entry in listing.folders)


def find_data_folder(chosen, check=None) -> str:
    """The folder that holds the day folders: the chosen one, else the one such folder up to two levels below it. Of several, the only one whose name ends in
    "data" is taken. StudyError when there is none, or when it is not clear which one is meant. `check()` is called between folders (it may raise to stop)."""
    root = _checked_root(chosen)
    top = _list(root)
    if top is None:
        raise StudyError("The study folder could not be read. Check that you may open it.")
    if _holds_days(top):
        return root
    candidates = []
    for child in top.folders:
        if check is not None:
            check()
        listing = _list(child.path)
        if listing is None:
            continue
        if _holds_days(listing):
            candidates.append(child.path)
            continue
        for grandchild in listing.folders:
            if check is not None:
                check()
            below = _list(grandchild.path)
            if below is not None and _holds_days(below):
                candidates.append(grandchild.path)
    preferred = [c for c in candidates if _plain(os.path.basename(c)).endswith(PREFERRED_NAME_END)]
    if len(preferred) == 1:
        return preferred[0]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        names = ", ".join(f'"{os.path.relpath(c, root)}"' for c in candidates)
        raise StudyError(f"More than one folder here holds day folders: {names}. Choose the one you mean as the study folder.")
    raise NoStudyData(_NO_DATA_FOLDER)


# ------------------------------------------------------------------------------------------------------------------ the settings
def _candidates(chosen: str, data_folder: str) -> list:
    """The folders that may hold the files of an older database program: the chosen one, the data folder and up to three folders above it."""
    found, folder = [chosen, data_folder], data_folder
    for _ in range(MAX_PARENTS):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        found.append(parent)
        folder = parent
    unique: dict = {}
    for path in found:
        unique.setdefault(os.path.normcase(os.path.normpath(path)), path)
    return list(unique.values())


def _read_settings(path: str, where: str) -> dict:
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_SETTINGS_BYTES + 1)
    except OSError:
        raise StudyError(f"The settings file {where} could not be opened. Check that you may read it.") from None
    try:
        if len(data) > MAX_SETTINGS_BYTES:
            raise ValueError("too large")
        value = json.loads(data.decode("utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("not a list of named settings")
    except (ValueError, RecursionError):
        raise StudyError(f"The settings file {where} is damaged or is not written as settings (JSON: names and values between curly brackets).") from None
    return value


def _setting(name: str, key: str, value, where: str, older: bool):
    """The value of the setting `name` as StudySettings keeps it. `older`: from the older program's file, where a station number may be written as text."""
    def number(item):
        if older and isinstance(item, str) and re.fullmatch(r"\s*[0-9]{1,9}\s*", item):
            return int(item)
        return item if type(item) is int else None

    expected, result = "", None
    if name in ("local_tz", "air_tz"):
        expected, result = "the name of a time zone, like Europe/Vienna", value if isinstance(value, str) else None
    elif name == "weather_stations":
        expected = "a list of station numbers"
        if isinstance(value, list) and all(number(v) is not None for v in value):
            result = tuple(number(v) for v in value)
    elif name == "weather_primary":
        if value is None:
            return None
        expected, result = "a station number", number(value)
    else:
        expected, result = "a whole number", value if type(value) is int else None
    if result is None:
        raise StudyError(f'In the settings file {where}, "{key}" must be {expected}.')
    return result


@dataclass(frozen=True)
class SettingsRead:
    """The settings of a study and where they come from."""
    settings: StudySettings
    source: str                                              # the file that was used: "own" (_gazewake/settings.json), "older" (the older program's) or "default" (none)
    origin: dict                                             # setting name -> "own", "older" or "default": where that value comes from (a name that the file leaves out: "default")
    own: dict | None                                         # what the study's own file holds, as it was read (the names that this program does not know too); None without that file


def read_settings(chosen, data_folder) -> SettingsRead:
    """The settings of a study: those of <chosen>/_gazewake/settings.json; else those of an older database program (database/config/settings.json next to the
    chosen folder, the data folder or up to three folders above it); else the defaults. StudyError for a file that cannot be used."""
    root, data_folder = _checked_root(chosen), _checked_root(data_folder)
    values: dict = {}
    source, own_values = "default", None
    where = f"{OWN_FOLDER}/settings.json"
    own, linked = _plain_path(root, OWN_FOLDER, "settings.json")
    if linked:
        raise StudyError(f"The settings file {where} is a link to another place, which is not followed. Put the file itself there.")
    if own is not None:
        source, own_values = "own", _read_settings(own, where)
        for key, value in own_values.items():
            if key in StudySettings.__dataclass_fields__:
                values[key] = _setting(key, key, value, where, older=False)
    else:
        where = "database/config/settings.json"
        for folder in _candidates(root, data_folder):
            older, _ = _plain_path(folder, "database", "config", "settings.json")
            if older is None or not os.path.isfile(older):
                continue
            source = "older"
            for key, value in _read_settings(older, where).items():
                name = _LEGACY_KEYS.get(key)
                if name is not None and value is not None:
                    values[name] = _setting(name, key, value, where, older=True)
            break
    settings = StudySettings(**values)
    for name, zone in (("local_tz", settings.local_tz), ("air_tz", settings.air_tz)):
        try:
            timeutil.validate_tz(zone)
        except timeutil.TimeZoneError as e:
            source_text = f"The setting {name} of the study cannot be used. " if name in values else ""
            raise StudyError(f"{source_text}{e}") from None
    return SettingsRead(settings, source, {name: (source if name in values else "default") for name in StudySettings.__dataclass_fields__}, own_values)


def load_settings(chosen, data_folder) -> StudySettings:
    """The settings of a study (see read_settings). StudyError for a file that cannot be used."""
    return read_settings(chosen, data_folder).settings


# ------------------------------------------------------------------------------------------------------------------ what is where (nothing is read yet)
@dataclass
class _Found:
    """What was found for one source of one participant (or for the air sensor of one day)."""
    files: list = field(default_factory=list)                # the files to read
    problem: Finding | None = None                           # why none of them is used


@dataclass
class _Person:
    info: ParticipantInfo
    name: str                                                # the folder name
    found: dict = field(default_factory=dict)                # "eye" / "gps" / "wrist" -> _Found
    states: dict = field(default_factory=dict)               # source -> _State, filled by the reading
    fixes: list = field(default_factory=list)                # the positions of the walk, kept until the air sensor of the day is checked


@dataclass
class _Day:
    day: str                                                 # "YYYY-MM-DD"
    name: str                                                # the folder name
    people: list = field(default_factory=list)
    air: _Found = field(default_factory=_Found)


class _Scan:
    """The state of one reading: the questions "stop?" and "how far?", and what is said about the study as a whole."""

    def __init__(self, progress, cancelled):
        self.progress, self.cancelled = progress, cancelled
        self.done, self.total = 0, 1
        self.links: list = []                                # names of links that were left out
        self.unreadable: list = []                           # names of folders that could not be read
        self.findings: list = []
        self.preview: tuple = ()                             # the corrections that are only looked at, not saved

    def is_preview(self, correction) -> bool:
        return any(correction is p for p in self.preview)    # the record itself: one that merely looks like a saved one stays a preview

    def check(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise StudyCancelled()

    def step(self, sentence: str) -> None:
        """Before one file is read: stop when asked to, and say what comes next."""
        self.check()
        self.report(self.done / max(1, self.total), sentence)
        self.done += 1

    def report(self, fraction: float, sentence: str) -> None:
        if self.progress is not None:
            self.progress(max(0.0, min(1.0, fraction)), sentence)

    def list(self, path: str) -> _Listing | None:
        self.check()
        listing = _list(path)
        if listing is None:
            self.unreadable.append(os.path.basename(path))
        else:
            self.links.extend(listing.links)
        return listing

    def files(self, folder: str, depth: int, wanted) -> tuple[list, list]:
        """(paths of the files for which wanted(name) is true, in the folder and `depth` levels below it; names of the folders that could not be read)."""
        found, blocked, waiting = [], [], [(folder, depth)]
        while waiting:
            path, levels = waiting.pop(0)
            listing = self.list(path)
            if listing is None:
                blocked.append(os.path.basename(path))
                continue
            found += [entry.path for entry in listing.files if wanted(entry.name)]
            if levels > 0:
                waiting += [(entry.path, levels - 1) for entry in listing.folders]
        return found, blocked

    def holds_data(self, folder: str) -> bool:
        """Is there any file of a kind that a study holds, anywhere below this folder?"""
        waiting, looked = [(folder, _DEEP)], 0
        while waiting and looked < _MAX_LOOKED_AT:
            path, levels = waiting.pop(0)
            listing = self.list(path)
            if listing is None:
                continue
            if any(entry.name.casefold().endswith(_DATA_SUFFIXES) for entry in listing.files):
                return True
            looked += 1 + len(listing.files)
            if levels > 0:
                waiting += [(entry.path, levels - 1) for entry in listing.folders]
        return False


def _suffix(suffix: str):
    return lambda name: name.casefold().endswith(suffix)


def _names(paths: list) -> str:
    shown = [os.path.basename(p) for p in paths[:_NAMES_SHOWN]]
    more = len(paths) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def _cannot_read_folder(source: str, names: list) -> Finding:
    return Finding("problem", f"{source.upper()}_UNREADABLE", f'The folder "{names[0]}" could not be read, so the files in it are not known. Check that you may '
                   "open it.", source)


def _find_source(scan: _Scan, source: str, folders: list, loose: list) -> _Found:
    """The files of one source: from its folder (if there is exactly one) and from the participant folder itself."""
    label, file_word = _WHAT[source]
    if len(folders) > 1:
        return _Found(problem=Finding("problem", f"{source.upper()}_TWO_FOLDERS", f"There are {len(folders)} folders for the {label} "
                                      f"({_names([f.path for f in folders])}), so it is not clear which one counts. Neither is used: keep only one of them.", source))
    if source == "wrist":
        wanted, depth = (lambda name: _WRIST_FILE.search(name) is not None), _DEEP
    else:
        wanted, depth = _suffix(".zip" if source == "eye" else ".gpx"), 1
    files, blocked = scan.files(folders[0].path, depth, wanted) if folders else ([], [])
    if blocked:
        return _Found(problem=_cannot_read_folder(source, blocked))
    files += [entry.path for entry in loose if wanted(entry.name)]
    if source != "wrist":
        if len(files) > 1:
            return _Found(problem=Finding("problem", f"{source.upper()}_TWO_FILES", f"There are {len(files)} files of the kind {file_word}: {_names(files)}. "
                                          "It is not clear which one counts: keep only one of them.", source))
        return _Found(files)
    streams: dict = {}
    for path in files:
        streams.setdefault(_WRIST_FILE.search(os.path.basename(path)).group(2).lower(), []).append(path)
    for stream, paths in sorted(streams.items()):
        if len(paths) > 1:
            return _Found(problem=Finding("problem", "WRIST_TWO_FILES", f'There are {len(paths)} wristband files for the data "{stream}": {_names(paths)}. It '
                                          "is not clear which one counts: keep only one of them.", source))
    return _Found(files)


def _starts_with_date(path: str) -> bool:
    """Does the first column of this table have a name that begins with "Date" (an air-sensor table)? A file that cannot be opened counts too, so that it is
    reported instead of being passed over."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
    except OSError:
        return True
    line = next((x for x in head.decode("utf-8-sig", "replace").splitlines() if x.strip()), "")
    try:
        cells = next(csv.reader(io.StringIO(line)), [])
    except csv.Error:
        return False
    return bool(cells) and cells[0].strip().startswith("Date")


def _find_air(scan: _Scan, folders: list, loose: list) -> _Found:
    files, blocked = [], []
    for folder in folders:
        found, closed = scan.files(folder.path, 1, _suffix(".csv"))
        files += found
        blocked += closed
    if blocked:
        return _Found(problem=_cannot_read_folder("air", blocked))
    for entry in loose:
        if entry.name.casefold().endswith(".csv"):
            scan.check()
            if _starts_with_date(entry.path):
                files.append(entry.path)
    if len(files) > 1:
        return _Found(problem=Finding("problem", "AIR_TWO_FILES", f"There are {len(files)} air sensor files for this day: {_names(files)}. It is not clear "
                                      "which one counts: keep only one file for each day.", "air"))
    return _Found(files)


def _look_at_participant(scan: _Scan, entry, pid: str, day: str) -> _Person:
    person = _Person(ParticipantInfo(pid, day, entry.path), entry.name)
    listing = scan.list(entry.path)
    if entry.name != pid:
        person.info.findings.append(Finding("note", "NAME_CHANGED", f'The folder "{entry.name}" is read as participant {pid}.'))
    if listing is None:
        for source in _WHAT:
            person.found[source] = _Found(problem=_cannot_read_folder(source, [entry.name]))
        return person
    folders: dict = {source: [] for source in _WHAT}
    for sub in listing.folders:
        source = source_of_folder(sub.name)
        if source is not None:
            folders[source].append(sub)
    for source in _WHAT:
        person.found[source] = _find_source(scan, source, folders[source], listing.files)
    for source, attribute in (("eye", "zip_path"), ("gps", "gpx_path")):
        found = person.found[source]
        if found.problem is None and len(found.files) == 1:
            setattr(person.info, attribute, found.files[0])
    return person


def _not_used(scan: _Scan, name: str, where: str, why: str) -> None:
    scan.findings.append(Finding("check", "FOLDER_LEFT_OUT", f'The folder "{name}"{where} holds data files but {why}, so it is not used.'))


def _older_database_folder(path: str) -> bool:
    """The folder of the older database program: its settings, database and reference tables are read from there and are not study folders."""
    return any(_plain_path(path, *parts)[0] is not None for parts in (("config", "settings.json"), ("build", "urban_heat.sqlite"), ("work", "reference")))


def _look_at_study(scan: _Scan, data_folder: str) -> list:
    """Every day folder with its participants and files, oldest day first."""
    top = scan.list(data_folder)
    if top is None:
        raise StudyError("The folder with the study data could not be read. Check that you may open it.")
    days = []
    for entry in top.folders:
        date = day_of_folder(entry.name)
        if date is None:
            if not (entry.name.casefold() == "database" and _older_database_folder(entry.path)) and scan.holds_data(entry.path):
                _not_used(scan, entry.name, "", "is not a day folder (a day folder is named with six digits: year, month, day)")
            continue
        listing = scan.list(entry.path)
        if listing is None:
            continue
        day, air_folders = _Day(date, entry.name), []
        for sub in listing.folders:
            pid = participant_of_folder(sub.name)
            if pid is not None:
                day.people.append(_look_at_participant(scan, sub, pid, date))
            elif is_air_folder(sub.name):
                air_folders.append(sub)
            elif scan.holds_data(sub.path):
                _not_used(scan, sub.name, f" in the day folder {entry.name}", "is neither a participant folder (P01, P02, ...) nor the air sensor folder")
        day.air = _find_air(scan, air_folders, listing.files)
        days.append(day)
    return sorted(days, key=lambda d: d.day)


def _number_findings(days: list) -> None:
    """The same participant number twice on one day, or on two days."""
    folders: dict = {}                                       # pid -> day -> people
    for day in days:
        for person in day.people:
            folders.setdefault(person.info.pid, {}).setdefault(day.day, []).append(person)
    for pid, by_day in folders.items():
        for people in by_day.values():
            if len(people) > 1:
                names = ", ".join(p.name for p in people)
                for p in people:
                    p.info.findings.append(Finding("problem", "SAME_NUMBER_ONE_DAY", f"On this day more than one folder stands for participant {pid} ({names}). "
                                                   "Each participant needs one folder of its own."))
        if len(by_day) > 1:
            dates = ", ".join(checks.date_text(d) for d in sorted(by_day))
            for people in by_day.values():
                for p in people:
                    p.info.findings.append(Finding("problem", "SAME_NUMBER_TWO_DAYS", f"The number {pid} is used on more than one day ({dates}). Each "
                                                   "participant needs a number of its own: please check the folder names."))


# ------------------------------------------------------------------------------------------------------------------ reading
def _attempt(path: str, read):
    """(what read() returns, "") or (None, the plain sentence why the file cannot be used). One bad file never stops the reading of the study."""
    try:
        return read(), ""
    except ReaderError as e:
        return None, str(e)
    except MemoryError:
        raise
    except Exception as e:                                                   # noqa: BLE001 - a file that breaks a reader in an unforeseen way
        return None, f"The file {os.path.basename(path)} could not be read because of an unexpected error ({type(e).__name__})."


@dataclass
class _Weather:
    stations: dict = field(default_factory=dict)             # as WeatherData.stations, of all files that could be read
    files: list = field(default_factory=list)                # ... those files
    errors: list = field(default_factory=list)               # (path, sentence) of the others


def _weather_files(scan: _Scan, root: str, candidates: list) -> list:
    """<chosen>/_gazewake/weather/*.csv, then the reference tables (klima_*.csv) of an older database program."""
    places = [(root, (OWN_FOLDER, "weather"), _suffix(".csv"))]
    places += [(folder, ("database", "work", "reference"), lambda n: n.casefold().startswith("klima_") and n.casefold().endswith(".csv")) for folder in candidates]
    found: dict = {}
    for base, parts, wanted in places:
        folder, linked = _plain_path(base, *parts)
        if linked:
            scan.links.append(parts[-1])
        if folder is None or not os.path.isdir(folder):
            continue
        for path in scan.files(folder, 0, wanted)[0]:
            found.setdefault(os.path.normcase(os.path.normpath(path)), path)
    return list(found.values())


def _read_weather(scan: _Scan, paths: list) -> _Weather:
    weather = _Weather()
    for path in paths:
        scan.step(f"Reading the weather file {os.path.basename(path)}")
        data, sentence = _attempt(path, lambda: study_readers.read_weather([path]))
        if data is None:
            weather.errors.append((path, sentence))
            scan.findings.append(Finding("problem", "WEATHER_UNREADABLE", sentence, "weather"))
            continue
        weather.files.append(path)
        for station, rows in data.stations.items():
            known = weather.stations.setdefault(station, {})
            for label, row in rows.items():
                known.setdefault(label, row)                                 # a repeated station and time keeps the first
    return weather


@dataclass
class _State:
    """One source of one participant while it is put together."""
    info: SourceInfo
    present: bool = False                                    # there is something that was read
    broken: bool = False                                     # a file cannot be read or it is not clear which file counts


def _problem(person: ParticipantInfo, state: _State, finding: Finding) -> None:
    person.findings.append(finding)
    state.broken, state.info.detail = True, finding.text


def _unreadable(source: str, sentence: str) -> Finding:
    return Finding("problem", f"{source.upper()}_UNREADABLE", sentence, source)


def _missing(person: ParticipantInfo, state: _State, detail: str = "") -> None:
    source = state.info.source
    person.findings.append(checks.missing_finding(source))
    state.info.detail = detail or _NO_FILE[source]


def _span_words(spans: list, tz: str, day: str) -> str:
    return checks.range_text(spans[0].start_s, max(s.end_s for s in spans), tz, day)


def _concerns(correction, pid: str, day: str) -> bool:
    """Does a correction move times of this participant on this day? One of the air sensor moves those of everyone on its day."""
    return correction.day == day and (correction.source == "air" or correction.pid == pid)


_PREVIEW = " (preview, not saved)"


def _corrected_finding(c, preview: bool = False) -> Finding:
    what = f"air sensor file of {checks.date_text(c.day)}" if c.source == "air" else study_corrections.DEVICE_WORDS[c.source]
    mark = _PREVIEW if preview else ""
    return Finding("note", "CORRECTED", f"The times of the {what} are corrected: moved {study_corrections.shift_text(c.shift_s)} (reason given: {c.reason})"
                   f"{mark}. The files are not changed.", c.source)


def _unused_finding(c, preview: bool = False) -> Finding:
    moved = f"(moved {study_corrections.shift_text(c.shift_s)}){_PREVIEW if preview else ''}"
    if c.source == "air":
        text = (f"A time correction of the air sensor file of {checks.date_text(c.day)} {moved} concerns no day of this study that has participants, so it "
                "changes nothing. Check the day, or take the correction back.")
    else:
        text = (f"A time correction of the {study_corrections.DEVICE_WORDS[c.source]} of {c.pid} on {checks.date_text(c.day)} {moved} fits no participant "
                "folder of this study, so it changes nothing. Check the participant number and the day, or take the correction back.")
    return Finding("check", "CORRECTION_UNUSED", text, c.source)


def _read_participant(scan: _Scan, person: _Person, air: tuple, weather: _Weather, settings: StudySettings, corrections: list) -> tuple:
    """Fill in the participant's sources, walk and findings. `air` is (_Found, AirData or None, sentence) of the day, `corrections` are those in force.
    Returns (eye recording id, wristband id)."""
    info, tz, day = person.info, settings.local_tz, person.info.day
    day_start, day_end = checks.day_bounds(day, tz)
    offsets = offsets_for(corrections, info.pid, day)
    states = {source: _State(SourceInfo(source, "ok")) for source in SOURCES}
    results: dict = {}

    def read(source: str, sentence: str, reader):
        """The result of reader(files) for a source with something to read; None when it is missing or cannot be used."""
        state, found = states[source], person.found[source]
        if found.problem is not None:
            _problem(info, state, found.problem)
            return None
        if not found.files:
            _missing(info, state)
            return None
        scan.step(f"Reading {info.pid}: {sentence}")
        state.info.files = list(found.files)
        value, why = _attempt(found.files[0], lambda: reader(found.files))
        if value is None:
            _problem(info, state, _unreadable(source, why))
            return None
        state.present = True
        return value

    # ---- eye tracker
    def eye_reader(files):
        data = study_readers.read_eye_info(files[0])
        return data.recording_id, checks.eye_spans(data)

    eye = read("eye", "the eye-tracker export", eye_reader)
    eye_span = None
    if eye is not None:
        recording_id, spans = eye
        eye_span = spans[0]
        states["eye"].info.spans = spans
        states["eye"].info.detail = f"Recorded {_span_words(spans, tz, day)} ({checks.length_text(eye_span.end_s - eye_span.start_s)})."
        results["eye"] = recording_id

    # ---- GPS
    def gps_reader(files):
        data = study_readers.read_gps(files[0], offsets["gps"])
        fixes = checks.gps_fixes(data)
        return fixes, checks.gps_spans(fixes), checks.walk_of(fixes), checks.check_gps(fixes, tz, day), data.zoneless

    gps = read("gps", "the GPS track", gps_reader)
    fixes = []
    if gps is not None:
        fixes, spans, info.walk, found, zoneless = gps
        info.findings.extend(found)
        if zoneless:
            info.findings.append(Finding("note", "GPS_NO_ZONE", _NO_ZONE, "gps"))
        states["gps"].info.spans = spans
        if spans:
            breaks = len(spans) - 1
            extra = "" if not breaks else f", with {breaks} {'break' if breaks == 1 else 'breaks'} of more than 2 minutes"
            states["gps"].info.detail = (f"Recorded {_span_words(spans, tz, day)} "
                                         f"({checks.length_text(spans[-1].end_s - spans[0].start_s)}){extra}.")
        else:
            states["gps"].info.detail = "The GPS file holds no position."

    # ---- wristband
    def wrist_reader(files):
        data = study_readers.read_wrist(files, settings.wrist_label_offset_s, offsets["wrist"])
        return data, checks.wrist_spans(data)

    wrist = read("wrist", "the wristband tables", wrist_reader)
    wrist_data = None
    if wrist is not None:
        wrist_data, spans = wrist
        states["wrist"].info.spans = spans
        heart, worn = checks.wrist_minutes(wrist_data)
        if spans:
            states["wrist"].info.detail = (f"Heart rate for {checks.length_text(len(heart) * 60)} and worn on the wrist for "
                                           f"{checks.length_text(len(worn) * 60)}, from {_span_words(spans, tz, day)}.")
        else:
            states["wrist"].info.detail = "The wristband tables hold no heart rate and no time worn on the wrist."
        results["wrist"] = wrist_data.wrist_id

    # ---- air sensor (one file for the whole day)
    found, air_data, why = air
    state = states["air"]
    if found.problem is not None:
        _problem(info, state, dataclasses.replace(found.problem))          # every participant of the day has its own
    elif not found.files:
        _missing(info, state)
    else:
        state.info.files = list(found.files)
        if air_data is None:
            _problem(info, state, _unreadable("air", why))
        else:
            spans, why = _attempt(found.files[0], lambda: checks.air_spans(air_data, day_start, day_end))
            if spans is None:
                _problem(info, state, _unreadable("air", why))
                air_data = None
            else:
                state.present, state.info.spans = True, spans
                state.info.detail = (f"Measured {_span_words(spans, tz, day)} ({checks.length_text(sum(s.end_s - s.start_s for s in spans))})."
                                     if spans else "The air sensor file holds no measurements on this day.")

    # ---- weather stations (files for the whole study)
    state = states["weather"]
    spans = checks.weather_spans(weather.stations, day_start, day_end)
    if spans:
        state.present, state.info.spans, state.info.files = True, spans, list(weather.files)
        state.info.detail = f"Values for {_span_words(spans, tz, day)} ({checks.length_text(sum(s.end_s - s.start_s for s in spans))})."
    elif weather.errors:
        state.info.files = [path for path, _ in weather.errors]
        for _path, sentence in weather.errors:
            _problem(info, state, _unreadable("weather", sentence))
    else:
        _missing(info, state, "The weather files hold no values for this day." if weather.files else "")

    # ---- the sources against the walk
    if info.walk is not None:
        try:
            info.findings.extend(checks.check_walk_sources(info.walk, fixes, tz, day, eye_span, wrist_data, air_data))
        except MemoryError:
            raise
        except Exception as e:                                               # noqa: BLE001 - values that no check foresaw never stop the reading
            info.findings.append(Finding("problem", "CHECK_FAILED", "The times of this participant's data could not be compared because of an unexpected "
                                         f"error ({type(e).__name__})."))
    info.findings.extend(_corrected_finding(c, scan.is_preview(c)) for c in corrections if _concerns(c, info.pid, day))

    info.sources = {source: states[source].info for source in SOURCES}
    person.states, person.fixes = states, fixes
    return results.get("eye", ""), results.get("wrist", "")


def _check_air_clock(air_data, people: list) -> None:
    """The air sensor's one file of a day against the walks of everyone whose values come from it."""
    walkers = [p for p in people if p.states["air"].present and p.info.walk is not None]
    if air_data is not None and walkers:
        try:
            found = checks.check_air_clock(air_data, [(p.fixes, p.info.walk) for p in walkers])
        except MemoryError:
            raise
        except Exception as e:                                               # noqa: BLE001 - values that no check foresaw never stop the reading
            found = [[Finding("problem", "CHECK_FAILED", "The air sensor's times could not be checked because of an unexpected error "
                              f"({type(e).__name__}).", "air")] for _ in walkers]
        for person, findings in zip(walkers, found):
            person.info.findings.extend(findings)
    for person in people:
        person.fixes = []


def _database(root: str, candidates: list, participants: list) -> str | None:
    """An existing study database (it is only noted, never opened here)."""
    from . import data                                       # the loader of the viewer, which brings the whole viewer data layer with it
    for person in participants:
        if person.zip_path:
            found = data.find_database(person.zip_path)
            if found:
                return found
    for folder in candidates:
        path, _ = _plain_path(folder, "database", "build", "urban_heat.sqlite")
        if path is not None and os.path.isfile(path):
            return path
    return None


def scan_study(folder, progress=None, cancelled=None, preview=()) -> StudyInfo:
    """Read a study folder. `progress(fraction 0..1, sentence)` is told how far the reading is; `cancelled()` is asked between files and, when it answers True,
    StudyCancelled is raised. StudyError for a folder (or settings, or a file of time corrections) that cannot be used. A data file that cannot be read never
    raises: the participant gets a finding with the reason and the source the status "problem". Nothing is written anywhere.

    `preview`: Correction records applied on top of the saved ones, as if they were saved (those with removed_utc are left aside). Everything the result says is
    about the data with them, their findings say "(preview, not saved)", and the result's `corrections` still holds the saved ones only."""
    scan = _Scan(progress, cancelled)
    scan.check()
    root = _checked_root(folder)
    scan.preview = tuple(study_corrections.active(preview or ()))
    saved = study_corrections.active(study_corrections.load(root))
    corrections = saved + list(scan.preview)
    scan.report(0.0, "Looking at the folders")
    data_folder = find_data_folder(root, scan.check)
    scan.check()
    settings = load_settings(root, data_folder)
    candidates = _candidates(root, data_folder)
    days = _look_at_study(scan, data_folder)
    _number_findings(days)
    weather_files = _weather_files(scan, root, candidates)
    scan.total = len(weather_files) + sum(len(day.air.files[:1]) * bool(day.people) + sum(bool(f.files) for p in day.people for f in p.found.values())
                                          for day in days) + 1
    weather = _read_weather(scan, weather_files)

    people, ids = [], []
    for day in days:
        if not day.people:
            continue
        air_data, why = None, ""
        if day.air.problem is None and day.air.files:
            path = day.air.files[0]
            shift = offsets_for(corrections, "", day.day)["air"]           # the one file of the day: its corrections belong to no participant
            scan.step(f"Reading the air sensor file of {checks.date_text(day.day)}")
            air_data, why = _attempt(path, lambda: study_readers.read_air(path, settings.air_tz, settings.air_warmup_min, shift))
        for person in day.people:                            # the raw values of a participant are let go as soon as its spans and findings are known
            eye_id, wrist_id = _read_participant(scan, person, (day.air, air_data, why), weather, settings, corrections)
            people.append(person)
            ids.append((person.info, eye_id, wrist_id))
        _check_air_clock(air_data, day.people)

    people.sort(key=lambda p: (int(p.info.pid[1:]), p.info.day, p.name.casefold()))
    ids.sort(key=lambda e: (int(e[0].pid[1:]), e[0].day))
    checks.duplicate_findings(ids)
    for person in people:
        for source, state in person.states.items():
            state.info.status = checks.source_status(source, state.present, state.broken, person.info.findings)

    scan.check()
    participants = [p.info for p in people]
    if scan.unreadable:
        scan.findings.append(Finding("check", "FOLDER_UNREADABLE", f"Some folders could not be read: {_names(sorted(set(scan.unreadable)))}."))
    if scan.links:
        scan.findings.append(Finding("note", "LINK_LEFT_OUT", "Links to other places are not followed, so these were left out: "
                                     f"{_names(sorted(set(scan.links)))}."))
    scan.findings.extend(_unused_finding(c, scan.is_preview(c)) for c in corrections if not any(_concerns(c, p.pid, p.day) for p in participants))
    info = StudyInfo(root, data_folder, settings, participants, scan.findings, _database(root, candidates, participants), saved)
    scan.check()
    scan.report(1.0, "The study folder has been read.")
    return info
