"""The tables of one eye-tracker export that the study's per-minute table needs: gaze samples and pupil sizes summed up for every second, and the fixations,
blinks, saccades and events one by one. They are read straight from the zip file: nothing is unpacked to disk and the video is never opened. No Qt,
standard library only.

    read_eye_tables(zip_path, progress=None, cancelled=None)  -> study_model.EyeTables

`progress(fraction 0..1, sentence)` is told how far the reading is; `cancelled()` is asked as often and, when it answers True, study_scan.StudyCancelled is
raised. ReaderError, a plain sentence that names files only (never a folder), for an export that cannot be used.

THE RULES IN SHORT
    tables      found by their name alone, in any folder of the zip and in any capitals (what a Mac adds when it packs a folder is passed over);
                gaze.csv is needed, the others may be missing (named in `missing`, their list is None; without eye states there are no pupil sizes)
    times       whole nanoseconds since 1970 UTC, kept exactly; a row without a readable one makes the table unusable
    numbers     an empty cell, "nan" and an infinite value are no value (None); other text that is not a number makes the table unusable
    worn        the whole number in the cell ("true" counts as 1 and "false" as 0, in any capitals), an empty cell counts as 0; the "worn samples" of a
                second are the sum of these numbers
    pupils      each gaze row gets the eye-state row that is nearest in time (of two equally near ones the earlier), if it is at most 3 ms away
    a second    gaze rows, worn samples, and for each eye the mean pupil size over the rows with worn = 1 that got a value
"""
from __future__ import annotations

import array
import contextlib
import csv
import io
import lzma
import math
import os
import re
import struct
import zipfile
import zlib

from gazewake import library

from . import study_readers
from .study_model import EyeTables, ReaderError
from .study_scan import StudyCancelled

__all__ = ["read_eye_tables"]

NS = 1_000_000_000
MAX_MEMBER_BYTES = 1_500_000_000                         # one table, unpacked (4 hours of gaze at 200 Hz are about 0.7 GB)
MAX_SAMPLE_ROWS = 20_000_000                             # gaze and eye states: more than a day at 200 Hz
MAX_EVENT_ROWS = 1_000_000                               # fixations, blinks, saccades, events: a long day has a few hundred thousand
MATCH_TOLERANCE_NS = 3_000_000                           # an eye-state row further from a gaze row than this does not belong to it
CHECK_ROWS = 20_000                                      # after this many rows: "stop?" and "how far?"
_HUGE = 1e12                                             # no size, angle, speed or length is that large: such a cell holds no value
_MAX_WORN = 1_000_000
_WORN_WORDS = {"true": 1, "false": 0}                    # the worn column as some programs write it (the viewer, gazewake/neon.py, knows "false" too)
_READING_SHARE = 0.9                                     # of the progress: reading the tables; the rest is matching the pupils to the gaze
_GAZE, _STATES = "gaze.csv", "3d_eye_states.csv"
_OPTIONAL = (_STATES, "fixations.csv", "blinks.csv", "saccades.csv", "events.csv")
_COLUMNS = {
    _GAZE: ("timestamp [ns]", "worn"),
    _STATES: ("timestamp [ns]", "pupil diameter left [mm]", "pupil diameter right [mm]"),
    "fixations.csv": ("start timestamp [ns]", "duration [ms]", "azimuth [deg]", "elevation [deg]"),
    "blinks.csv": ("start timestamp [ns]",),
    "saccades.csv": ("start timestamp [ns]", "amplitude [deg]", "peak velocity [px/s]"),
    "events.csv": ("timestamp [ns]",),
}
# table -> the names of its values in a row of EyeTables, in the order of _COLUMNS (the first one is the time)
_KEYS = {"fixations.csv": ("start_ns", "duration_ms", "azimuth_deg", "elevation_deg"), "blinks.csv": ("start_ns",),
         "saccades.csv": ("start_ns", "amplitude_deg", "peak_velocity_px_s"), "events.csv": ("t_ns",)}
_STAMP = re.compile(r"[0-9]{1,19}")
_ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, struct.error, EOFError, NotImplementedError, RuntimeError, ValueError)


def _file_name(path) -> str:
    """The file name alone: the only part of a path that may appear in a message."""
    text = os.fsdecode(os.fspath(path))
    return os.path.basename(text.rstrip("/\\")) or "(without a name)"


def _damaged(name: str, base: str | None = None) -> ReaderError:
    what = f"The eye-tracker export {name}" if base is None else f"The table {base} in the eye-tracker export {name}"
    return ReaderError(f"{what} cannot be read. It may be damaged or not completely copied: download the recording again.")


def _cannot_open(name: str) -> ReaderError:
    return ReaderError(f"The eye-tracker export {name} could not be opened. Check that it still exists, that you may read it and that no other program is "
                       "using it.")


def _too_large(name: str, base: str) -> ReaderError:
    return ReaderError(f"The table {base} in the eye-tracker export {name} is far larger than any recording, so the export may be damaged. Download the "
                       "recording again.")


class _Limited(io.BufferedIOBase):
    """The bytes of one table. It never hands out more than `limit` bytes (the size that the zip states is only a claim), and whatever a damaged zip
    raises while it is read becomes a ReaderError."""

    def __init__(self, raw, limit: int, name: str, base: str):
        super().__init__()
        self._raw, self._limit, self._name, self._base = raw, limit, name, base
        self.count = 0

    def readable(self) -> bool:
        return True

    def _take(self, read, size) -> bytes:
        most = self._limit - self.count + 1
        try:
            data = read(most if size is None or size < 0 else min(size, most))
        except OSError:
            raise _cannot_open(self._name) from None
        except _ZIP_ERRORS:
            raise _damaged(self._name, self._base) from None
        self.count += len(data)
        if self.count > self._limit:
            raise _too_large(self._name, self._base)
        return data

    def read(self, size=-1) -> bytes:
        if size is None or size < 0:
            pieces = []
            while True:
                piece = self._take(self._raw.read, 1 << 20)
                if not piece:
                    return b"".join(pieces)
                pieces.append(piece)
        return self._take(self._raw.read, size)

    def read1(self, size=-1) -> bytes:
        return self._take(self._raw.read1, 65536 if size is None or size < 0 else size)


class _Export:
    """The open zip file and the questions "stop?" and "how far?"."""

    def __init__(self, zf: zipfile.ZipFile, name: str, progress, cancelled):
        self.zf, self.name, self.progress, self.cancelled = zf, name, progress, cancelled
        self.members = self._find()
        self.total = max(1, sum(m.file_size for m in self.members.values()))
        self.done = 0                                                        # bytes of the tables that are finished

    def _find(self) -> dict:
        """table name -> member of the zip, for the tables that are read."""
        found: dict = {}
        for member in self.zf.infolist():
            if member.is_dir() or library.is_archive_junk(member.filename):
                continue
            base = member.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
            if base not in _COLUMNS:
                continue
            if base in found:
                raise ReaderError(f"The eye-tracker export {self.name} holds the table {base} twice, so it is not clear which one counts. Each recording "
                                  "needs its own zip file.")
            found[base] = member
        if _GAZE not in found:
            raise ReaderError(f"The eye-tracker export {self.name} holds no {_GAZE}, so it is not a complete export. Download the recording again.")
        for base, member in found.items():
            if member.flag_bits & 0x1:
                raise ReaderError(f"The eye-tracker export {self.name} is protected with a password. Download the recording again without one.")
            if member.file_size > MAX_MEMBER_BYTES:
                raise _too_large(self.name, base)
        return found

    def check(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise StudyCancelled()

    def tell(self, fraction: float, sentence: str) -> None:
        self.check()
        if self.progress is not None:
            self.progress(max(0.0, min(1.0, fraction)), sentence)

    @contextlib.contextmanager
    def table(self, base: str, limit: int):
        """(the places of the needed columns, the rows as (line number, cells)) of one table."""
        member = self.members[base]
        sentence = f"Reading {base} of the eye-tracker export {self.name}"
        where = f"The table {base} in the eye-tracker export {self.name}"
        self.tell(_READING_SHARE * self.done / self.total, sentence)
        try:
            raw = self.zf.open(member)
        except OSError:
            raise _cannot_open(self.name) from None
        except _ZIP_ERRORS:
            raise _damaged(self.name, base) from None
        with raw:
            limited = _Limited(raw, MAX_MEMBER_BYTES, self.name, base)
            reader = csv.reader(io.TextIOWrapper(limited, encoding="utf-8-sig", newline=""), strict=True)

            def rows(width: int):
                count = 0
                for cells in reader:
                    if len(cells) != width:
                        if not cells or (len(cells) == 1 and not cells[0].strip()):          # an empty line
                            continue
                        raise ReaderError(f"{where} has {len(cells)} values in line {reader.line_num}, but its heading has {width}. The file may be damaged "
                                          "or cut off.")
                    count += 1
                    if count > limit:
                        raise ReaderError(f"{where} has far more rows than any recording, so the export may be damaged. Download the recording again.")
                    if not count % CHECK_ROWS:
                        self.tell(_READING_SHARE * (self.done + limited.count) / self.total, sentence)
                    yield reader.line_num, cells

            try:
                header = next(reader, None)
                if header is None:
                    raise ReaderError(f"{where} is empty: it has not even a heading line. Download the recording again.")
                names = [cell.strip().lower() for cell in header]
                places = []
                for column in _COLUMNS[base]:
                    if column not in names:
                        raise ReaderError(f"{where} has no column {column}. Check that it is the right export, and that its files were not changed.")
                    if names.count(column) > 1:
                        raise ReaderError(f"{where} has the column {column} twice, so it is not clear which one counts.")
                    places.append(names.index(column))
                yield places, rows(len(header))
            except UnicodeDecodeError:
                raise ReaderError(f"{where} is not saved as plain text in the usual format (UTF-8), so it cannot be read. Download the recording again.") from None
            except csv.Error:
                raise ReaderError(f"{where} is damaged near line {reader.line_num}, so it cannot be read.") from None
        self.done += member.file_size

    # -------------------------------------------------------------------------------------------------------------- cells
    def _no_time(self, base: str, line: int) -> ReaderError:
        return ReaderError(f"The table {base} in the eye-tracker export {self.name} has a row without a readable time in line {line}.")

    def time(self, cell: str, base: str, line: int) -> int:
        """A time stamp in nanoseconds, exactly as written (it never passes through a floating-point number)."""
        text = cell.strip()
        if _STAMP.fullmatch(text):
            value = int(text)
            if 0 < value < study_readers.MAX_START_NS:
                return value
        raise self._no_time(base, line)

    def number(self, cell: str, base: str, line: int, column: str) -> float | None:
        try:
            value = float(cell)
        except ValueError:
            if not cell.strip():
                return None
            raise ReaderError(f"The table {base} in the eye-tracker export {self.name} has a value that is not a number in line {line}, column "
                              f"{column}.") from None
        return value if -_HUGE < value < _HUGE else None                     # "nan" fails both comparisons

    # -------------------------------------------------------------------------------------------------------------- the tables
    def gaze(self) -> tuple:
        """(times, worn values) of gaze.csv, in time order."""
        times, worn = array.array("q"), array.array("i")
        with self.table(_GAZE, MAX_SAMPLE_ROWS) as (places, rows):
            at_time, at_worn = places
            for line, cells in rows:
                times.append(self.time(cells[at_time], _GAZE, line))
                value = _WORN_WORDS.get(cells[at_worn].strip().lower())
                if value is None:
                    value = self.number(cells[at_worn], _GAZE, line, "worn")
                if value is None:
                    worn.append(0)
                    continue
                if not -_MAX_WORN <= value <= _MAX_WORN:
                    raise ReaderError(f"The table {_GAZE} in the eye-tracker export {self.name} has a value that cannot be right in line {line}, column worn.")
                worn.append(int(value))
        return _in_time_order(times, worn)

    def eye_states(self) -> tuple:
        """(times, left pupil, right pupil) of 3d_eye_states.csv, in time order; not-a-number where there is no value."""
        times, left, right = array.array("q"), array.array("d"), array.array("d")
        with self.table(_STATES, MAX_SAMPLE_ROWS) as (places, rows):
            at_time, at_left, at_right = places
            name_left, name_right = _COLUMNS[_STATES][1:]
            for line, cells in rows:
                times.append(self.time(cells[at_time], _STATES, line))
                value = self.number(cells[at_left], _STATES, line, name_left)
                left.append(math.nan if value is None else value)
                value = self.number(cells[at_right], _STATES, line, name_right)
                right.append(math.nan if value is None else value)
        return _in_time_order(times, left, right)

    def events(self, base: str) -> list | None:
        """One dict for each row of a table of events (fixations, blinks ...), in the order of the file; None when the export has no such table."""
        if base not in self.members:
            return None
        keys, columns, out = _KEYS[base], _COLUMNS[base], []
        with self.table(base, MAX_EVENT_ROWS) as (places, rows):
            for line, cells in rows:
                record = {keys[0]: self.time(cells[places[0]], base, line)}
                for key, column, place in zip(keys[1:], columns[1:], places[1:]):
                    record[key] = self.number(cells[place], base, line, column)
                out.append(record)
        return out


def _in_time_order(times: array.array, *values: array.array) -> tuple:
    """The columns sorted by time; rows with the same time keep their order."""
    if all(times[i - 1] <= times[i] for i in range(1, len(times))):
        return (times, *values)
    order = sorted(range(len(times)), key=times.__getitem__)
    return tuple(array.array(column.typecode, (column[i] for i in order)) for column in (times, *values))


def _per_second(export: _Export, gaze: tuple, states: tuple | None) -> dict:
    """second -> {n_gaze, n_worn, pupil_left_mm, pupil_right_mm}. Both tables are in time order, so one pass through each matches them."""
    times, worn = gaze
    eye_times, eye_left, eye_right = states if states is not None else ((), (), ())
    count, eyes = len(times), len(eye_times)
    seconds: dict = {}
    after = first = 0                                        # the eye-state rows at or before the gaze time; the first one at or after it
    current = None
    n_gaze = n_worn = 0
    lefts: list = []
    rights: list = []

    def finish() -> None:
        if current is not None:
            seconds[current] = {"n_gaze": n_gaze, "n_worn": n_worn, "pupil_left_mm": math.fsum(lefts) / len(lefts) if lefts else None,
                                "pupil_right_mm": math.fsum(rights) / len(rights) if rights else None}

    for index in range(count):
        if not index % CHECK_ROWS:
            export.tell(_READING_SHARE + (1.0 - _READING_SHARE) * index / count, f"Matching pupil sizes to the gaze of {export.name}")
        t, on_head = times[index], worn[index]
        second = t // NS
        if second != current:
            finish()
            current, n_gaze, n_worn = second, 0, 0
            lefts.clear()
            rights.clear()
        n_gaze += 1
        n_worn += on_head
        if on_head != 1:
            continue
        while after < eyes and eye_times[after] <= t:
            after += 1
        while first < eyes and eye_times[first] < t:
            first += 1
        best, distance = -1, MATCH_TOLERANCE_NS + 1
        if after and t - eye_times[after - 1] < distance:
            best, distance = after - 1, t - eye_times[after - 1]
        if first < eyes and eye_times[first] - t < distance:             # only when strictly nearer: a tie goes to the earlier row
            best = first
        if best >= 0:
            left, right = eye_left[best], eye_right[best]
            if left == left:                                             # not-a-number: no value
                lefts.append(left)
            if right == right:
                rights.append(right)
    finish()
    return seconds


def read_eye_tables(zip_path, progress=None, cancelled=None) -> EyeTables:
    """The tables of one eye-tracker export (see the top of this module)."""
    if cancelled is not None and cancelled():
        raise StudyCancelled()
    name = _file_name(zip_path)
    info = study_readers.read_eye_info(zip_path)                             # also the checks of the file itself: on this PC, an ordinary file
    try:
        zf = zipfile.ZipFile(os.fsdecode(os.fspath(zip_path)))
    except OSError:
        raise _cannot_open(name) from None
    except _ZIP_ERRORS:
        raise _damaged(name) from None
    with zf:
        export = _Export(zf, name, progress, cancelled)
        states = export.eye_states() if _STATES in export.members else None
        gaze = export.gaze()
        fixations, blinks, saccades, events = (export.events(base) for base in _OPTIONAL[1:])
        seconds = _per_second(export, gaze, states)
        missing = [base for base in _OPTIONAL if base not in export.members]
        times = gaze[0]
        export.tell(1.0, f"The eye-tracker export {name} has been read.")
    return EyeTables(info=info, seconds=seconds, fixations=fixations, blinks=blinks, saccades=saccades, events=events,
                     first_gaze_ns=times[0] if times else None, last_gaze_ns=times[-1] if times else None, n_gaze=len(times), missing=missing)
