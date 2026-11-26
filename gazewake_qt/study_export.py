"""The combined table of a study as a CSV file for a spreadsheet or a statistics program, with a text file beside it that says where the numbers come from.
No Qt, standard library and gazewake only.

    export_csv(table, path, style, info=None)    -> (path of the table, path of the notes)                        StudyError

STYLES        "standard"  UTF-8, values separated by commas, decimal point, lines ending LF (for R, Python and other programs)
              "excel"     UTF-8 with the byte order mark, semicolons, decimal comma, lines ending CR LF (for Excel set to German or another language with a
                          decimal comma)
VALUES        the first line holds the column names; a missing value is an empty cell; a number is written so that it reads back exactly; a text that a
              spreadsheet would run as a formula (it starts with =, +, @, a tab or a carriage return) gets an apostrophe in front
THE NOTES     <name>_notes.txt beside the table: the study, the time of the export, the people and days, the notes of the table and the time corrections
THE RULES     nothing is saved among the files of the study (its data folder, its older database folder, its weather folder, or in place of any file that
              is read). Both files are made under temporary names first and put in place when both are complete; when one cannot be saved, neither is changed.

`path` may leave out ".csv". `info` (study_scan.scan_study) says which folders and files are protected and names the study; always give it.
"""
from __future__ import annotations

import contextlib
import math
import os
import shutil
import tempfile
import time

from gazewake import localpath, timeutil

from . import study_checks as checks
from . import study_corrections, study_table
from .study_model import StudyError, StudyInfo, StudyTable

__all__ = ["export_csv", "STYLES"]

# style -> (between two values, decimal sign, end of a line, bytes at the start of the file)
STYLES = {"standard": (",", ".", "\n", b""), "excel": (";", ",", "\r\n", b"\xef\xbb\xbf")}
_FORMULA_START = ("=", "+", "@", "\t", "\r")


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------------------------------------------------------------ the table
def _quoted(text: str, between: str) -> str:
    if any(c in text for c in (between, '"', "\r", "\n")):
        return '"' + text.replace('"', '""') + '"'
    return text


def _cell(kind: str, value, between: str, decimal: str) -> str:
    if value is None:
        return ""
    if kind == "int":
        return str(int(value))
    if kind == "real":
        number = float(value)
        return repr(number).replace(".", decimal) if math.isfinite(number) else ""
    text = str(value)
    if text.startswith(_FORMULA_START):
        text = "'" + text
    return _quoted(text, between)


def _table_bytes(table: StudyTable, style: str) -> bytes:
    between, decimal, end, start = STYLES[style]
    columns = table.columns or list(study_table.COLUMNS)
    lines = [between.join(_quoted(column.name, between) for column in columns)]
    lines += [between.join(_cell(column.kind, row.get(column.name), between, decimal) for column in columns) for row in table.rows]
    return start + "".join(line + end for line in lines).encode("utf-8", "replace")


# ------------------------------------------------------------------------------------------------------------------ the notes
def _one_line(text) -> str:
    return " ".join(str(text).splitlines())


def _study_name(info: StudyInfo | None) -> str:
    if info is None:
        return "(not recorded)"
    return os.path.basename(info.root.rstrip("/\\")) or "(a whole drive)"                # the name only: never the place on this PC


def _correction_line(c) -> str:
    if c.source == "air":
        what = f"Air sensor file of {checks.date_text(c.day)} (used for everyone of that day)"
    else:
        words = study_corrections.DEVICE_WORDS.get(c.source, c.source)
        what = f"{words[:1].upper()}{words[1:]} of {c.pid} on {checks.date_text(c.day)}"
    return f"{what}: moved {study_corrections.shift_text(c.shift_s)}. Reason given: {c.reason} (made {c.made_utc})"


def _notes_bytes(table: StudyTable, info: StudyInfo | None, table_name: str) -> bytes:
    def block(title: str, entries: list) -> list:
        return ["", title, *([f"- {_one_line(entry)}" for entry in entries] or ["- none"])]

    station = "none" if table.weather_station is None else str(table.weather_station)
    lines = ["Notes on an exported study table", "",
             f"Table file: {table_name}",
             f"Study folder: {_study_name(info)}",
             f"Exported: {timeutil.ns_to_iso(_now() * 1_000_000_000, precision='s')} (world time, UTC)",
             f"Time zone of the column time_local: {table.local_tz}",
             f"Weather station: {station}",
             f"Rows: {len(table.rows)} (one for each participant and minute)"]
    lines += block("Participants and days in the table:", [f"{p.pid}, {checks.date_text(p.day)}" for p in table.participants])
    lines += block("Notes about the table:", table.notes)
    lines += block("Time corrections that were applied:", [_correction_line(c) for c in table.corrections])
    lines += ["", "The data files of the study were not changed: time corrections are applied while the files are read.", ""]
    return "\n".join(lines).encode("utf-8", "replace")


# ------------------------------------------------------------------------------------------------------------------ where it may be saved
def _target(path) -> str:
    """The full name of the table file, with ".csv"; StudyError for no name, a network path or a folder that is not there."""
    try:
        text = os.fsdecode(os.fspath(path))
    except TypeError:
        raise StudyError("No file name was given for the export.") from None
    if not text.strip() or "\0" in text:
        raise StudyError("No file name was given for the export.")
    try:
        localpath.require_local(text, "The file")
        if not text.lower().endswith(".csv"):
            text += ".csv"
        full = os.path.abspath(text)
        localpath.require_local(full, "The file")
    except localpath.NetworkPathError:                                       # its own message holds the whole path: not passed on
        raise StudyError("The export cannot be saved on a network drive path. Choose a folder on this PC.") from None
    except (OSError, ValueError):
        raise StudyError("The file name for the export cannot be used.") from None
    if os.path.basename(full).lower() in ("", ".csv"):
        raise StudyError("Give the export a file name.")
    if not os.path.isdir(os.path.dirname(full)):
        raise StudyError("The folder chosen for the export does not exist. Choose another folder.")
    return full


def _real(path) -> str:
    """The place that a path really leads to (links and short names followed), in one spelling for comparing: without the \\\\?\\ that Windows allows in front."""
    return os.path.normcase(os.path.realpath(path)).removeprefix("\\\\?\\")


def _inside(target: str, folder: str) -> bool:
    """Is `target` (a _real path) the folder or something in it?"""
    base = _real(folder)
    return target == base or target.startswith(base.rstrip(os.sep) + os.sep)


def _refuse(targets: tuple, info: StudyInfo) -> None:
    """StudyError when one of the files would be saved among the files of the study."""
    sources = [s for p in info.participants for s in p.sources.values()]
    read = [path for s in sources for path in s.files]
    read += [path for p in info.participants for path in (p.zip_path, p.gpx_path) if path]
    if info.database_path:
        read.append(info.database_path)
    weather = {os.path.dirname(path) for s in sources if s.source == "weather" for path in s.files}
    weather.add(os.path.join(info.root, study_corrections.OWN_FOLDER, "weather"))
    databases = [os.path.join(info.root, "database")]
    if info.database_path:                                                   # <folder>/database/build/<file>: it can lie above the folder that was chosen
        above = os.path.dirname(os.path.dirname(info.database_path))
        if os.path.basename(above).casefold() == "database":
            databases.append(above)
    forbidden = ((info.data_folder, "in the folder that holds the study data"),
                 *((folder, "in the database folder of the study") for folder in databases),
                 *((folder, "in a folder with the weather files of the study") for folder in sorted(weather)))
    known = {_real(path) for path in read}
    for path in targets:
        target = _real(path)
        for folder, where in forbidden:
            if _inside(target, folder):
                raise StudyError(f"The export cannot be saved {where}: nothing there is ever changed. Choose a folder outside it.")
        same = target in known
        if not same and os.path.exists(path):                                # a second name for the same file
            for other in read:
                with contextlib.suppress(OSError):
                    same = same or os.path.samefile(path, other)
        if same:
            raise StudyError(f"The file {os.path.basename(path)} is one of the files that the study is read from, so it is not replaced. Choose another name.")


# ------------------------------------------------------------------------------------------------------------------ saving
def _cannot_save() -> StudyError:
    return StudyError("The export could not be saved. Check that you may write in the chosen folder and that the drive is not full. Nothing was changed.")


def _blocked(path: str) -> StudyError:
    return StudyError(f"The file {os.path.basename(path)} could not be replaced. It may be open in another program (for example a spreadsheet program) or be "
                      "protected against changes: close it there and try again, or choose another name. Nothing was changed.")


def _temporary(path: str, temporaries: list) -> str:
    handle, name = tempfile.mkstemp(dir=os.path.dirname(path), prefix=os.path.basename(path) + ".", suffix=".tmp")
    temporaries.append(name)
    os.close(handle)
    return name


def _save_pair(first: tuple, second: tuple) -> None:
    """Save two files [(path, bytes), ...] so that either both are replaced or neither is."""
    for path, _ in (first, second):
        if os.path.isdir(path):
            raise StudyError(f"{os.path.basename(path)} is a folder, so no file of that name can be saved. Choose another name.")
    temporaries: list = []
    try:
        ready = []
        for path, data in (first, second):
            name = _temporary(path, temporaries)
            with open(name, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            ready.append((name, path))
        (new_first, path_first), (new_second, path_second) = ready
        old_first = _temporary(path_first, temporaries) if os.path.exists(path_first) else None
        try:
            if old_first is not None:                                        # kept aside until the second file is in place too
                shutil.copyfile(path_first, old_first)                       # the content alone: a protected file's copy could not be removed again
            study_corrections.replace_file(new_first, path_first)
        except PermissionError:
            raise _blocked(path_first) from None
        try:
            study_corrections.replace_file(new_second, path_second)
        except BaseException as failure:
            with contextlib.suppress(OSError):                               # put the first file back as it was
                if old_first is None:
                    os.remove(path_first)
                else:
                    study_corrections.replace_file(old_first, path_first)
            if isinstance(failure, PermissionError):
                raise _blocked(path_second) from None
            raise
    except OSError:
        raise _cannot_save() from None
    finally:
        for name in temporaries:
            with contextlib.suppress(OSError):
                os.remove(name)


def export_csv(table: StudyTable, path, style: str, info: StudyInfo | None = None) -> tuple:
    """Save the table as CSV in the style "standard" or "excel", and the notes beside it. Returns (path of the table, path of the notes). StudyError, a plain
    sentence, for a place that may not be used or a file that cannot be saved; then no file was changed."""
    if style not in STYLES:
        raise StudyError('The kind of table must be "standard" or "excel".')
    table_path = _target(path)
    notes_path = table_path[:-len(".csv")] + "_notes.txt"
    if info is not None:
        _refuse((table_path, notes_path), info)
    _save_pair((table_path, _table_bytes(table, style)), (notes_path, _notes_bytes(table, info, os.path.basename(table_path))))
    return table_path, notes_path
