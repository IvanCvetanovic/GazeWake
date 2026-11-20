"""The library: which eye-tracker recordings can GazeWake show?

scan() walks a data folder and looks INTO each zip file cheaply (only the list of member names is read, never the data), keeping zips that look
like a "Timeseries Data + Scene Video" export. Labels come from folder names, never from the zip's own file name (it contains the recording's
id). Only zips that really lie below the chosen folder are offered: links and junctions that lead out of it are not followed. Network paths are
refused before anything touches them (see localpath.py), and so are links that lead to one.
"""
from __future__ import annotations

import os
import re
import secrets
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

from . import localpath

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
REQUIRED_MEMBERS = ("info.json", "gaze.csv", "world_timestamps.csv")
DB_NAME = "urban_heat.sqlite"
MAX_DEPTH = 6                                              # how many folder levels below the chosen folder are searched
SIGNALS_FOLDER = "signals"                                 # a folder with this name next to a recording's zip holds extra signals (*.csv, see signals.py)
MAX_SIGNAL_FILES = 20
PARTICIPANT_FOLDER = re.compile(r"[Pp]\d{1,4}")               # the participant folder of <YYMMDD>/<P..>/eyetracker/
_UUID_START = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-")
_HEX_RUN = re.compile(r"[0-9a-fA-F]{8,}")


def _is_date8(run: str) -> bool:
    """True for a plain calendar date written as 8 digits (YYYYMMDD): that is a date, not an identifier."""
    if len(run) != 8 or not run.isdigit():
        return False
    try:
        date(int(run[:4]), int(run[4:6]), int(run[6:]))
    except ValueError:
        return False
    return 1900 <= int(run[:4]) <= 2100


def looks_like_id(name: str) -> bool:
    """True if a folder name probably holds a recording id: a UUID, or any run of 8 or more hex characters (the short id in
    '2027-07-20_14-00-00-ab12cd34' counts even when it happens to be all digits) - except a plain date such as 20270720."""
    if _UUID_START.search(name):
        return True
    return any(not _is_date8(m.group()) for m in _HEX_RUN.finditer(name))


def is_archive_junk(name: str) -> bool:
    """True for zip members that a Mac adds when it repacks a folder (`__MACOSX/...`, `._name`): they are not part of the export. The one rule for
    this library and for the reader of the export (neon.py), so that a zip the list offers can also be opened."""
    n = name.replace("\\", "/")
    return n.startswith("__MACOSX/") or PurePosixPath(n).name.startswith("._")


class LibraryError(Exception):
    """A folder or file the user named cannot be used. The message is plain words (it is shown in the console, never in the browser)."""


@dataclass(frozen=True)
class LibraryEntry:
    rid: str                    # opaque, random per run: the browser addresses a recording by this, never by a path
    label: str
    zip_path: str
    db_path: str | None
    signals: tuple[str, ...] = ()    # CSV files with extra signals for this recording (signals.py); a tuple, so that an entry stays hashable


class ScanResult(list):
    """The entries found (a plain list) plus `.skipped`: plain sentences about zip files that were left out, and `.db_path` (or None)."""

    def __init__(self, entries=(), skipped=(), db_path=None):
        super().__init__(entries)
        self.skipped = list(skipped)
        self.db_path = db_path


# ------------------------------------------------------------------------------------------------ one zip
def check_export_zip(path: str | os.PathLike) -> str | None:
    """None if the zip looks like an eye-tracker export GazeWake can play; else a short plain reason ('is not ...'), to follow the file's name."""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile:
        return "is not a readable zip file (damaged, or not a zip at all)"
    except OSError:
        return "could not be opened (no permission, or another program is using it)"
    names, videos = set(), []
    for i in infos:
        n = i.filename.replace("\\", "/")
        base = PurePosixPath(n).name.lower()
        if n.endswith("/") or is_archive_junk(n):
            continue
        names.add(base)
        if base.endswith(".mp4"):
            videos.append(i)
    missing = [m for m in REQUIRED_MEMBERS if m not in names]
    if missing:
        return f"is a zip file, but not an eye-tracker export ({', '.join(missing)} missing)"
    if len(videos) != 1:
        return "has no scene video inside" if not videos else "has more than one video inside"
    v = videos[0]
    if v.flag_bits & 0x1:
        return "is password-protected"
    if v.compress_type != zipfile.ZIP_STORED:
        return "has a compressed video; GazeWake needs the export 'Timeseries Data + Scene Video' as the eye-tracker app saves it"
    return None


def study_parts(zip_path: str | os.PathLike) -> tuple[str, date] | None:
    """(participant folder, date) for <YYMMDD>/<P1..P9999>/eyetracker/<zip>, else None."""
    parent = Path(zip_path).parent
    parts = parent.parts
    if parent.name.lower() == "eyetracker" and len(parts) >= 3 and PARTICIPANT_FOLDER.fullmatch(parts[-2]) and re.fullmatch(r"\d{6}", parts[-3]):
        try:
            return parts[-2], date(2000 + int(parts[-3][:2]), int(parts[-3][2:4]), int(parts[-3][4:]))
        except ValueError:
            return None
    return None


def label_for(zip_path: str | os.PathLike) -> str:
    """'P01 - 20 Jul 2027' for <YYMMDD>/<P1..P9999>/eyetracker/<zip>; otherwise the name of the zip's folder; 'Recording' if that looks like an id."""
    found = study_parts(zip_path)
    if found:
        participant, d = found
        return f"{participant} - {d.day} {MONTHS[d.month - 1]} {d.year}"
    name = Path(zip_path).parent.name
    return name if name and not looks_like_id(name) else "Recording"


def _sort_key(path: str, label: str) -> tuple:
    """Recordings from the study layout first, by participant number and then by date (so '1 Aug' comes before '10 Aug'); everything else by label."""
    found = study_parts(path)
    if found:
        participant, d = found
        return (0, int(participant[1:]), participant.casefold(), d, os.path.normcase(path))
    return (1, label.casefold(), os.path.normcase(path))


def make_entry(zip_path: str | os.PathLike, label: str | None = None, db_path: str | None = None, signals: tuple[str, ...] = ()) -> LibraryEntry:
    """An entry for one zip, without looking inside it (check_export_zip does that)."""
    path = os.path.abspath(zip_path)
    return LibraryEntry(rid=secrets.token_hex(8), label=label or label_for(path), zip_path=path, db_path=db_path, signals=tuple(signals))


# ------------------------------------------------------------------------------------------------ the database
def find_db(root: str | os.PathLike | None, explicit: str | os.PathLike | None = None) -> str | None:
    """--db if given (it must exist); else <root>/../database/build/urban_heat.sqlite; else <root>/database/build/urban_heat.sqlite; else None."""
    if explicit:
        _require_local(explicit, "The database file")
        if not os.path.isfile(explicit):
            raise LibraryError(f"The database file was not found: {explicit}")
        return os.path.abspath(explicit)
    if root:
        base = Path(os.path.abspath(root))
        for candidate in (base.parent / "database" / "build" / DB_NAME, base / "database" / "build" / DB_NAME):
            if candidate.is_file():
                return str(candidate)
    return None


def _require_local(path, what: str) -> None:
    """LibraryError (plain words) when `path` is a network path or a link to one; the file system is not asked for a network path."""
    try:
        localpath.require_local(path, what)
    except localpath.NetworkPathError as e:
        raise LibraryError(str(e)) from None


# ------------------------------------------------------------------------------------------------ scanning a folder
def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:                                       # another drive
        return False


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def scan(root: str | os.PathLike, max_depth: int = MAX_DEPTH, db_path: str | os.PathLike | None = None) -> ScanResult:
    """The recordings below `root`, folders up to `max_depth` levels deep. Raises LibraryError (plain words) when the folder cannot be used."""
    _require_local(root, "The data folder")
    if not os.path.exists(root):
        raise LibraryError(f"The folder was not found: {root}")
    if not os.path.isdir(root):
        raise LibraryError(f"This is a file, not a folder: {root}")
    db = find_db(root, db_path)
    real_root = _real(os.fspath(root))
    found: list[tuple[str, str]] = []                        # (zip path, label)
    skipped: list[str] = []
    seen: set[str] = set()
    stack = [(os.path.abspath(root), 0)]
    first = True
    while stack:
        folder, depth = stack.pop()
        real = _real(folder)
        if real in seen or not _inside(real, real_root):
            if real not in seen:
                skipped.append(f"{_shown(folder, root)}: a link that leads out of the chosen folder; not followed")
            continue
        seen.add(real)
        try:
            with os.scandir(folder) as it:
                children = sorted(it, key=lambda e: e.name.lower())
        except PermissionError:
            if first:
                raise LibraryError(f"GazeWake is not allowed to read this folder: {root}") from None
            skipped.append(f"{_shown(folder, root)}: no permission to read this folder")
            continue
        except OSError:
            if first:
                raise LibraryError(f"This folder cannot be read: {root}") from None
            skipped.append(f"{_shown(folder, root)}: this folder cannot be read")
            continue
        first = False
        for e in children:
            try:
                if localpath.link_points_to_network(e.path, e):          # looked at before is_dir(): that would follow the link and contact the other computer
                    skipped.append(f"{_shown(e.path, root)}: a link to a network folder; not followed")
                    continue
                if e.is_dir():
                    if depth < max_depth:
                        stack.append((e.path, depth + 1))
                elif e.name.lower().endswith(".zip") and e.is_file():
                    if not _inside(_real(e.path), real_root):
                        skipped.append(f"{_shown(e.path, root)}: a link that leads out of the chosen folder; not followed")
                        continue
                    problem = check_export_zip(e.path)
                    if problem:
                        skipped.append(f"{_shown(e.path, root)} {problem}")
                    else:
                        found.append((e.path, label_for(e.path)))
            except OSError:
                skipped.append(f"{_shown(e.path, root)}: cannot be read")
    found.sort(key=lambda t: _sort_key(t[0], t[1]))
    counts: dict[str, int] = {}
    entries = []
    for path, label in found:
        counts[label] = counts.get(label, 0) + 1
        entries.append(make_entry(path, label if counts[label] == 1 else f"{label} ({counts[label]})", db, signal_files(path, real_root, root, skipped)))
    return ScanResult(entries, skipped, db)


def signal_files(zip_path: str, real_root: str, root: str | os.PathLike, skipped: list[str]) -> tuple[str, ...]:
    """The *.csv files of a folder called 'signals' next to the zip file (up to MAX_SIGNAL_FILES, by name). Only files that really lie below the chosen
    folder: a link that leads out of it, or to a network folder, is left out and reported in `skipped`. `real_root` is the chosen folder after links
    are resolved (see scan)."""
    folder = os.path.join(os.path.dirname(zip_path), SIGNALS_FOLDER)

    def say(text: str) -> None:                       # the walk through the folders in scan() may have reported the same folder already: once is enough
        if text not in skipped:
            skipped.append(text)
    try:
        if localpath.link_points_to_network(folder):
            say(f"{_shown(folder, root)}: a link to a network folder; not followed")
            return ()
        if not os.path.isdir(folder):
            return ()
        if not _inside(_real(folder), real_root):
            say(f"{_shown(folder, root)}: a link that leads out of the chosen folder; not followed")
            return ()
        with os.scandir(folder) as it:
            children = sorted(it, key=lambda e: e.name.lower())
    except OSError:
        say(f"{_shown(folder, root)}: this folder cannot be read")
        return ()
    files = []
    for e in children:
        if not e.name.lower().endswith(".csv"):
            continue
        try:
            if localpath.link_points_to_network(e.path, e):
                say(f"{_shown(e.path, root)}: a link to a network folder; not followed")
            elif not e.is_file():
                continue
            elif not _inside(_real(e.path), real_root):
                say(f"{_shown(e.path, root)}: a link that leads out of the chosen folder; not followed")
            else:
                files.append(e.path)
        except OSError:
            say(f"{_shown(e.path, root)}: cannot be read")
    if len(files) > MAX_SIGNAL_FILES:
        say(f"{_shown(folder, root)}: {len(files)} signal files; only the first {MAX_SIGNAL_FILES} are used")
        files = files[:MAX_SIGNAL_FILES]
    return tuple(files)


def _shown(path: str, root: str | os.PathLike) -> str:
    """A path as shown in console messages: relative to the chosen folder."""
    try:
        return os.path.relpath(path, root)
    except ValueError:
        return path
