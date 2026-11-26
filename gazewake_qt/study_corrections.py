"""The time corrections of a study: the shifts that a person gave one device, kept in <study folder>/_gazewake/corrections.json. The data files are never
changed: the study scan and the combined table add the shifts while they read. No Qt, standard library and gazewake only.

    path_of(root)                                               -> str
    load(root)                                                  -> list of study_model.Correction, the removed ones too   StudyError: the file cannot be used
    active(records)                                             -> those that are in force
    add(root, source, day, pid, shift_s, reason, now=None)      -> Correction                                             StudyError
    remove(root, correction_id, now=None)                       -> Correction                                             StudyError

`now` is the time that is written down, in seconds since 1970-01-01 UTC (None: the clock of the PC).

THE FILE      {"version": 1, "corrections": [{"id", "source", "day", "pid", "shift_s", "reason", "made_utc", "removed_utc"}, ...]} in UTF-8
THE RULES     a file that cannot be read in full is never passed over and never replaced: every function stops with a StudyError that says what is wrong.
              A correction is never deleted: taking it back sets removed_utc. Before a change the file is read again while a lock is held, and the new file
              replaces the old one in one step, so two windows cannot lose each other's corrections.

Here are also the few things that every writer of the folder _gazewake shares (study_db, study_export): own_folder, is_link, replace_file, shift_text.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import re
import secrets
import stat
import time
import unicodedata
from pathlib import Path

from gazewake import localpath, timeutil
from gazewake.annotations import SaveLock, StoreError, atomic_write

from .study_model import CORRECTABLE, MAX_SHIFT_S, Correction, StudyError

__all__ = ["OWN_FOLDER", "FILE_NAME", "DEVICE_WORDS", "path_of", "load", "active", "add", "remove", "as_correction", "shift_text", "own_folder", "is_link",
           "replace_file"]

OWN_FOLDER = "_gazewake"                                     # of the chosen study folder: the only place of a study into which anything is written
FILE_NAME = "corrections.json"
LOCK_NAME = "corrections.json.lock"                          # there only while a change is being saved
VERSION = 1
MAX_FILE_BYTES = 1 << 20                                     # thousands of corrections: far more than a study can need
MAX_REASON = 500
DEVICE_WORDS = {"gps": "phone GPS", "wrist": "wristband", "air": "air sensor"}
_FIELDS = tuple(f.name for f in dataclasses.fields(Correction))
_ID = re.compile(r"[0-9a-f]{16}")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_PID = re.compile(r"P[0-9]{2,}")
_INSTANT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_NOT_IN_A_REASON = ("Cc", "Cs", "Zl", "Zp")                  # control characters, halves of characters, line and paragraph breaks
_MOUNT_POINT = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_REPLACE_TRIES = 6


# ------------------------------------------------------------------------------------------------------------------ shared with the other writers
def is_link(path) -> bool:
    """Is `path` itself a symbolic link or a junction (a folder that points somewhere else)? What it points to is not asked."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == _MOUNT_POINT


def _root_text(root) -> str:
    """The study folder as an absolute path, judged from its text before the file system is asked: none and one on a network are refused."""
    try:
        text = os.fsdecode(os.fspath(root))
    except TypeError:
        raise StudyError("No study folder was given.") from None
    if not text.strip() or "\0" in text:
        raise StudyError("No study folder was given.")
    try:
        localpath.require_local(text, "The study folder")
        full = os.path.abspath(text)
        localpath.require_local(full, "The study folder")
    except localpath.NetworkPathError:                                       # its own message holds the whole path: not passed on
        raise StudyError("The study folder is on a network, or is a link to a folder on a network. Copy the study to a drive in this PC and open that "
                         "copy.") from None
    except (OSError, ValueError):
        raise StudyError("The name of the study folder cannot be used.") from None
    return full


def _refuse_linked_folder(folder: str) -> None:
    if is_link(folder):
        raise StudyError(f"The folder {OWN_FOLDER} of this study is a link to another place, which is not followed. Put the folder itself there.")


def own_folder(root, create: bool = False) -> str:
    """<study folder>/_gazewake. StudyError when the study folder is not there or the folder is a link; with `create` the folder is made when it is missing
    (never the study folder itself)."""
    full = _root_text(root)
    if not os.path.isdir(full):
        raise StudyError("The study folder was not found, or it is not a folder. Check that it still exists.")
    folder = os.path.join(full, OWN_FOLDER)
    _refuse_linked_folder(folder)
    if create:
        try:
            os.mkdir(folder)
        except FileExistsError:
            pass
        except OSError:
            raise StudyError(f"The folder {OWN_FOLDER} could not be made in the study folder. Check that you may write there.") from None
        _refuse_linked_folder(folder)
        if not os.path.isdir(folder):
            raise StudyError(f"The study folder holds a file named {OWN_FOLDER} where a folder of that name is needed. Rename or remove that file.")
    return folder


def replace_file(source: str, target: str) -> None:
    """os.replace, tried a few times: on Windows a virus scanner or a sync program may hold the target for a moment."""
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def shift_text(shift_s: int) -> str:
    """A shift in plain words: "2 hours later", "1 hour 30 minutes earlier", "45 seconds later"."""
    hours, rest = divmod(abs(int(shift_s)), 3600)
    minutes, seconds = divmod(rest, 60)
    parts = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in ((hours, "hour"), (minutes, "minute"), (seconds, "second")) if n]
    return f"{' '.join(parts) or '0 seconds'} {'earlier' if shift_s < 0 else 'later'}"


# ------------------------------------------------------------------------------------------------------------------ what a correction may hold
def _source_problem(source) -> str:
    if isinstance(source, str) and source in CORRECTABLE:
        return ""
    return "Only the times of the phone GPS, the wristband and the air sensor can be corrected."


def _day_problem(day) -> str:
    if isinstance(day, str) and _DAY.fullmatch(day):
        try:
            dt.date.fromisoformat(day)
            return ""
        except ValueError:
            pass
    return "The day of a correction must be a real date written as year-month-day, for example 2031-03-04."


def _pid_problem(source, pid) -> str:
    if source == "air":
        return "" if pid is None else "A correction of the air sensor belongs to a whole day, so it has no participant number."
    if isinstance(pid, str) and _PID.fullmatch(pid):
        return ""
    return "A correction of the phone GPS or the wristband needs the participant number, written like P01."


def _shift_problem(shift_s) -> str:
    if not isinstance(shift_s, int) or isinstance(shift_s, bool):
        return "The shift must be a whole number of seconds."
    if shift_s == 0:
        return "A shift of 0 seconds changes nothing. Give a shift that is not 0."
    if abs(shift_s) > MAX_SHIFT_S:
        return f"A correction can move the times by at most {MAX_SHIFT_S // 3600} hours."
    return ""


def _reason_problem(reason) -> str:
    if not isinstance(reason, str) or not reason.strip():
        return "Please say why the times are corrected."
    if len(reason) > MAX_REASON:
        return f"The reason is longer than {MAX_REASON} characters. Please make it shorter."
    if any(unicodedata.category(c) in _NOT_IN_A_REASON for c in reason):
        return "The reason must be ordinary text on one line, without line breaks, tabs or other control characters."
    return ""


def _is_instant(text) -> bool:
    if not isinstance(text, str) or not _INSTANT.fullmatch(text):
        return False
    try:
        dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _problem_of(source, day, pid, shift_s, reason) -> str:
    return _source_problem(source) or _day_problem(day) or _pid_problem(source, pid) or _shift_problem(shift_s) or _reason_problem(reason)


def as_correction(value) -> Correction:
    """The Correction that a record of the file stands for; ValueError (a sentence) when it is not complete or holds something that cannot be right."""
    if not isinstance(value, dict) or set(value) != set(_FIELDS):
        raise ValueError(f"It does not hold exactly these values: {', '.join(_FIELDS)}.")
    problem = _problem_of(value["source"], value["day"], value["pid"], value["shift_s"], value["reason"])
    if not problem and not (isinstance(value["id"], str) and _ID.fullmatch(value["id"])):
        problem = "Its identifying number (id) is not 16 characters of 0 to 9 and a to f."
    if not problem and not (_is_instant(value["made_utc"]) and (value["removed_utc"] is None or _is_instant(value["removed_utc"]))):
        problem = "A time at which it was made or taken back is not written like 2031-03-04T10:00:00Z."
    if problem:
        raise ValueError(problem)
    return Correction(**value)


# ------------------------------------------------------------------------------------------------------------------ the file
def path_of(root) -> str:
    return os.path.join(os.fsdecode(os.fspath(root)), OWN_FOLDER, FILE_NAME)


def _unusable(why: str) -> StudyError:
    return StudyError(f"The file {OWN_FOLDER}/{FILE_NAME}, which holds the time corrections of this study, cannot be used: {why} The file is left untouched. "
                      "Repair it or move it somewhere else, then try again.")


def _no_repeats(pairs: list) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("a name is used twice")
    return value


def _no_constant(name: str):
    raise ValueError(f"{name} is not a number")


def _parse(data: bytes) -> list:
    if len(data) > MAX_FILE_BYTES:
        raise _unusable("it is larger than 1 MB, which is far more than such a list holds.")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_no_repeats, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise _unusable("it is damaged, or not written the way this program writes it (JSON).") from None
    if not isinstance(value, dict) or "version" not in value:
        raise _unusable("it does not hold a list of corrections with a version number.")
    if type(value["version"]) is not int or value["version"] != VERSION:
        raise _unusable(f"it was written by another version of the program (its version number is not {VERSION}).")
    if set(value) != {"version", "corrections"} or not isinstance(value["corrections"], list):
        raise _unusable("it does not hold a version number and a list of corrections, and nothing else.")
    records, seen = [], set()
    for number, entry in enumerate(value["corrections"], 1):
        try:
            record = as_correction(entry)
        except ValueError as e:
            raise _unusable(f"entry number {number} of the list is not right. {e}") from None
        if record.id in seen:
            raise _unusable(f"entry number {number} of the list has the same identifying number (id) as an earlier one.")
        seen.add(record.id)
        records.append(record)
    return records


def load(root) -> list:
    """Every correction of the study, the removed ones too, in the order of the file; [] when the study has no such file. Nothing is written."""
    path = os.path.join(_root_text(root), OWN_FOLDER, FILE_NAME)
    _refuse_linked_folder(os.path.dirname(path))
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except (OSError, ValueError):
        raise _unusable("it could not be opened. Check that you may read it.") from None
    if is_link(path):
        raise _unusable("it is a link to another place, which is not followed.")
    if not stat.S_ISREG(info.st_mode):
        raise _unusable("it is not a file.")
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise _unusable("it could not be opened. Check that you may read it and that no other program is using it.") from None
    return _parse(data)


def active(records) -> list:
    """The corrections that are in force: those that were not taken back."""
    return [c for c in records if c.removed_utc is None]


def _not_saved() -> StudyError:
    return StudyError(f"The correction could not be saved in the folder {OWN_FOLDER} of the study. Check that you may write there, that the drive is not "
                      f"full and that no other program has the file {FILE_NAME} open. Nothing was changed.")


def _change(root, change) -> Correction:
    """change(records) alters the list and returns the correction it is about. The list is read while a lock is held and saved before the lock is given up."""
    folder = own_folder(root, create=True)
    lock_path = os.path.join(folder, LOCK_NAME)
    if is_link(lock_path):
        raise StudyError(f"The file {OWN_FOLDER}/{LOCK_NAME} is a link to another place, which is not followed. Remove that link.")
    lock = SaveLock(lock_path)
    try:
        lock.acquire()
    except StoreError:
        raise StudyError("Another GazeWake window is saving a correction of this study right now. Try again in a moment.") from None
    try:
        records = load(root)
        result = change(records)
        text = json.dumps({"version": VERSION, "corrections": [dataclasses.asdict(c) for c in records]}, ensure_ascii=False, indent=1) + "\n"
        data = text.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise StudyError(f"The list of corrections of this study is full: the file {FILE_NAME} would become larger than 1 MB. Nothing was saved.")
        try:
            atomic_write(Path(folder, FILE_NAME), data)
        except OSError:
            raise _not_saved() from None
        return result
    finally:
        lock.release()


def _instant(now) -> str:
    return timeutil.ns_to_iso(int(time.time() if now is None else now) * 1_000_000_000, precision="s")


def add(root, source, day, pid, shift_s, reason, now=None) -> Correction:
    """A new correction: `shift_s` whole seconds (+ later) are added to the times of the source on that day, of participant `pid` (None for the air sensor,
    whose one file of a day serves everyone). StudyError, a plain sentence, for values that cannot be used or a file that cannot be saved."""
    reason = reason.strip() if isinstance(reason, str) else reason
    problem = _problem_of(source, day, pid, shift_s, reason)
    if problem:
        raise StudyError(problem)
    made = _instant(now)

    def change(records: list) -> Correction:
        taken = {c.id for c in records}
        new_id = secrets.token_hex(8)
        while new_id in taken:
            new_id = secrets.token_hex(8)
        records.append(Correction(new_id, source, day, pid, int(shift_s), reason, made))
        return records[-1]

    return _change(root, change)


def _find(records: list, correction_id) -> int:
    """The place of a correction that can be taken back."""
    for place, record in enumerate(records):
        if record.id == correction_id:
            if record.removed_utc is not None:
                raise StudyError("This correction was already taken back.")
            return place
    raise StudyError("This correction is not among the corrections of the study. Read the study folder again.")


def remove(root, correction_id, now=None) -> Correction:
    """Take a correction back: it stays in the file, with the time at which it was removed. StudyError for one that is unknown or was already removed."""
    _find(load(root), correction_id)                                         # before anything is made or locked
    removed = _instant(now)

    def change(records: list) -> Correction:
        place = _find(records, correction_id)
        records[place] = dataclasses.replace(records[place], removed_utc=removed)
        return records[place]

    return _change(root, change)
