"""Extra signals from CSV files (a wristband, a logger, a weather file ...), read into tracks.

    parse_signals(path_or_bytes, tz) -> SignalFile          # a list of SignalTrack, plus .stem, .rows, .t_ns, .notes

The file has a header row. One column holds the time; every other column that holds numbers becomes a track.

Time column (the first of these names that the header has, upper or lower case): time_utc (ISO 8601 with Z or an offset; without either it is read as
UTC), timestamp_ns or "timestamp [ns]" (whole nanoseconds since 1970), unix_ms, unix_s (decimals allowed), time_local (ISO 8601 WITH an offset), and
last a naive `time` (no zone: read in `tz`; a clock time that happens twice, or not at all, on the night the clocks change is refused).
Units: a trailing [unit] or (unit) of a header ("Heart rate [bpm]"). Empty cells and the words nan, na, n/a, null, none, "-" mean "no value".
A column with text in it is skipped, and a note says so. A comma works as the decimal mark when the file uses ';' or a tab between the cells, with
one exception: a column in which EVERY cell that has a comma looks like 1,234 (one to three digits, a comma, exactly three digits) could be written with
a decimal comma (1.234) or with a thousands comma (1234), and a wrong guess would be wrong by a factor of 1000; it is skipped, with a note. One cell
like 12,5 or 0,123 in the column settles it as a decimal comma. Numbers written with a thousands comma and a point (1,234.5) are text, with a note.
Rows may come in any order (they are sorted); a repeated time keeps the first row. Everything about the file that GazeWake changed or left out
is in `.notes`, in plain sentences.

Limits (module constants): 50 MB, 2 million rows, 60 columns with numbers, 4 million numbers (rows times columns with numbers: the memory of the file,
and of every answer made from it, grows with that), 2,000 columns of any kind (a longer header is refused before anything is built). UTF-8 with or
without the byte-order mark; CRLF or LF. A file whose times are regular (see _typical_step_ms) holds steps of that width, otherwise lines.
Nothing but the one given file is ever opened. The messages name lines and columns, never a folder, and never repeat a cell other than a time. The
file's name reaches the page (track ids, group names, notes) only as `display_stem()`: a name that looks like an identifier is replaced.
"""
from __future__ import annotations

import array
import csv
import datetime as dt
import io
import math
import os
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path

from . import localpath, timeutil
from .library import looks_like_id

__all__ = ["SignalError", "SignalTrack", "SignalFile", "parse_signals", "display_stem", "ALIGN_IMPORTED", "MAX_BYTES", "MAX_ROWS", "MAX_NUMERIC_COLUMNS", "MAX_CELLS",
           "MAX_HEADER_COLUMNS"]

MAX_BYTES = 50 * 1024 * 1024
MAX_ROWS = 2_000_000
MAX_NUMERIC_COLUMNS = 60
MAX_CELLS = 4_000_000                        # rows x columns with numbers
MAX_HEADER_COLUMNS = 2000                    # columns of any kind
MIN_STEP_MS = 5000.0                         # regular steps of at least this are step tracks; faster data are lines
ALIGN_IMPORTED = "imported file; times as given (use Alignment to shift)"
NS = 1_000_000_000
MINUTE_NS = 60 * NS
INT64_LIMIT = 9_000_000_000_000_000_000
LABEL_MAX = 60
STEM_MAX = 40
TIME_NAMES = ("time_utc", "timestamp_ns", "timestamp [ns]", "unix_ms", "unix_s", "time_local", "time")      # in the order of preference
TIME_NAMES_TEXT = "time_utc, timestamp_ns, unix_ms, unix_s, time_local or time"
MISSING = frozenset({"", "nan", "na", "n/a", "null", "none", "-", "--", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"})
_EPOCH_DAYS = dt.date(1970, 1, 1).toordinal()
_CLOCK = re.compile(r"(\d{4})-(\d\d)-(\d\d)[Tt ](\d\d):(\d\d):(\d\d)(?:[.,](\d{1,9}))?(Z|z|[+-]\d\d(?::?\d\d)?)?", re.ASCII)
_WHOLE = re.compile(r"-?[0-9]+")
_DECIMAL = re.compile(r"-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
_NUMBER = re.compile(r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
_AMBIGUOUS_COMMA = re.compile(r"[-+]?[1-9][0-9]{0,2},[0-9]{3}")                  # 1,234  12,345  123,456: a decimal comma or a thousands comma?
_DECIMAL_COMMA = re.compile(r"[-+]?[0-9]+,[0-9]+(?:[eE][-+]?[0-9]+)?")            # one comma between digits (the ambiguous cells are a part of these)
_THOUSANDS = re.compile(r"[-+]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]*)?")           # 1,234,567  1,234.5: written with a thousands comma
_UNIT = re.compile(r"^(.*?)\s*(?:\[([^\[\]]{1,20})\]|\(([^\[\]()\s]{1,16})\))\s*$")
_ID_BAD = re.compile(r"[^a-z0-9_.-]+")
_EMPATICA_ID = re.compile(r"\d{4}-\d-\d-\d{8}")


class SignalError(Exception):
    """The file cannot be used. The message is a plain sentence that says what is wrong (with the line or column) and what to do. It does not name the
    file or its folder: whoever shows it adds the file's name."""


class _BadTime(Exception):
    """A time cell that cannot be read; the message completes the sentence 'Line N: ...'."""


@dataclass
class SignalTrack:
    """A track in the shape of session.Track, except that its times are absolute (`t_ns`, nanoseconds since the Unix epoch, UTC): the session turns
    them into milliseconds since the start of the recording. All tracks of one file share the same `t_ns` array."""
    id: str
    group: str
    label: str
    unit: str
    kind: str                     # "step" | "line"
    dt_ms: float | None
    t_ns: array.array             # 'q'
    v: array.array                # 'd', NaN = no value
    align: str
    description: str


class SignalFile(list):
    """The tracks of one file (a plain list) plus `.stem` (the file's name as it may be shown), `.rows` (rows kept), `.t_ns` (the shared times) and
    `.notes` (plain sentences about what was changed or left out)."""

    def __init__(self, tracks=(), stem="signals", rows=0, t_ns=None, notes=()):
        super().__init__(tracks)
        self.stem, self.rows, self.t_ns, self.notes = stem, rows, t_ns if t_ns is not None else array.array("q"), list(notes)


def display_stem(stem: str) -> str:
    """A file name without its ending, as it may appear in track ids, group names and notes: short, without control characters, and 'signals' when it
    looks like an identifier (a participant or recording id): such a name must not reach the page."""
    s = re.sub(r"[\x00-\x1f\x7f]", "_", str(stem)).strip()[:STEM_MAX].strip()
    if not s or looks_like_id(s) or _EMPATICA_ID.search(s):
        return "signals"
    return s


def _id_part(text: str, fallback: str) -> str:
    return _ID_BAD.sub("_", text.lower()).strip("_") or fallback


# ------------------------------------------------------------------------------------------------ time
class _Clock:
    """Reads the cells of the time column. Created once per file."""

    def __init__(self, kind: str, tz: str):
        self.kind, self.tz = kind, tz
        self._memo_key: tuple | None = None            # the wall minute of the row before: rows come in order, one minute holds many of them
        self._memo_ns = 0
        self._offsets: dict[int, int] = {}             # naive clock minute -> offset (seconds) of the zone then

    def read(self, cell: str) -> int:
        """Nanoseconds since the epoch (UTC) of a time cell, or raises _BadTime."""
        kind = self.kind
        if kind in ("timestamp_ns", "timestamp [ns]"):
            if not _WHOLE.fullmatch(cell):
                raise _BadTime(f"'{cell[:30]}' is not a whole number of nanoseconds (a spreadsheet may have rounded it). Save the column as text or use another time column.")
            ns = int(cell)
        elif kind in ("unix_ms", "unix_s"):
            ns = self._unix(cell, 1_000_000 if kind == "unix_ms" else NS)
        else:
            ns = self._iso(cell)
        if not -INT64_LIMIT < ns < INT64_LIMIT:
            raise _BadTime(f"the time '{cell[:30]}' is outside the years GazeWake can handle (1678 to 2262).")
        return ns

    @staticmethod
    def _unix(cell: str, factor: int) -> int:
        what = "milliseconds" if factor == 1_000_000 else "seconds"
        if len(cell) > 40 or not _DECIMAL.fullmatch(cell):
            raise _BadTime(f"'{cell[:30]}' is not a number of {what} since 1970.")
        if cell.lstrip("-").isdigit():
            return int(cell) * factor
        try:
            d = Decimal(cell)
            if abs(d.adjusted()) > 25:
                raise _BadTime(f"the time '{cell[:30]}' is outside the years GazeWake can handle (1678 to 2262).")
            return int((d * factor).to_integral_value(ROUND_HALF_EVEN))
        except (InvalidOperation, ArithmeticError):
            raise _BadTime(f"'{cell[:30]}' is not a number of {what} since 1970.") from None

    def _iso(self, cell: str) -> int:
        m = _CLOCK.fullmatch(cell)
        if m is None:
            raise _BadTime(f"'{cell[:30]}' is not a date and time like 2026-08-06T09:06:40Z or 2026-08-06 11:06:40.")
        y, mo, d, h, mi, s = (int(g) for g in m.group(1, 2, 3, 4, 5, 6))
        if h > 23 or mi > 59 or s > 59:
            raise _BadTime(f"the time of day in '{cell[:30]}' is out of range.")
        key = (y, mo, d, h, mi)
        if key != self._memo_key:
            try:
                days = dt.date(y, mo, d).toordinal() - _EPOCH_DAYS
            except ValueError:
                raise _BadTime(f"the date in '{cell[:30]}' does not exist.") from None
            self._memo_key, self._memo_ns = key, (((days * 24 + h) * 60 + mi) * 60) * NS
        wall = self._memo_ns + s * NS + int((m.group(7) or "0").ljust(9, "0"))
        zone = m.group(8)
        if zone is not None:                                         # the time says its own offset: it is exact
            return wall - self._zone_seconds(zone, cell) * NS
        if self.kind == "time_local":
            raise _BadTime(f"'{cell[:30]}' has no UTC offset (like +02:00). A column called time_local must carry the offset; "
                           "a column called time may give a clock time in a time zone.")
        if self.kind == "time_utc":
            return wall                                              # the name says UTC
        return wall - self._local_offset(wall - wall % MINUTE_NS, cell) * NS

    @staticmethod
    def _zone_seconds(zone: str, cell: str) -> int:
        if zone in ("Z", "z"):
            return 0
        digits = zone[1:].replace(":", "")
        hh, mm = int(digits[:2]), int(digits[2:4] or 0)
        if hh > 18 or mm > 59:
            raise _BadTime(f"the UTC offset in '{cell[:30]}' is not usable.")
        return (hh * 60 + mm) * 60 * (-1 if zone[0] == "-" else 1)

    def _local_offset(self, wall_minute_ns: int, cell: str) -> int:
        """The offset (seconds) of the time zone for a clock reading taken as if it were UTC, or _BadTime when the reading happens twice or never.
        Worked out once per clock minute: the zone's rules change only on whole minutes."""
        key = wall_minute_ns // MINUTE_NS
        got = self._offsets.get(key)
        if got is None:
            try:
                got = self._resolve(wall_minute_ns, cell)
            except (OSError, AttributeError, TypeError):             # the Windows time-zone library itself failed
                raise _BadTime("GazeWake cannot read the time-zone rules of this PC. Use a time column with the UTC time (time_utc) "
                               "or with the offset (time_local).") from None
            self._offsets[key] = got
        return got

    def _resolve(self, wall: int, cell: str) -> int:
        try:
            before = timeutil.utc_offset_s(wall - 86_400 * NS, self.tz)
            after = timeutil.utc_offset_s(wall + 86_400 * NS, self.tz)
        except timeutil.TimeZoneError as e:
            raise _BadTime(str(e)) from None
        fits = [o for o in dict.fromkeys((before, after)) if timeutil.utc_offset_s(wall - o * NS, self.tz) == o]
        if len(fits) == 1:
            return fits[0]
        if not fits:
            raise _BadTime(f"the clock time '{cell[:30]}' does not exist in the time zone {self.tz[:40]} (the clocks jump forward then). "
                           "Check the time zone (--signals-tz) and the file.")
        raise _BadTime(f"the clock time '{cell[:30]}' happens twice on that night (the clocks go back), so GazeWake cannot tell which one is meant. "
                       "Use a time column with the UTC time (time_utc) or with the offset (time_local) instead.")


# ------------------------------------------------------------------------------------------------ cells and columns
def _decimal_comma(cell: str) -> str:
    return cell.replace(",", ".") if cell.count(",") == 1 and "." not in cell else cell


def _delimiter(head_text: str) -> str:
    """The separator of the cells, judged by the header line: the one of , ; and tab that splits it into the most cells (a comma wins a tie)."""
    head = next((ln for ln in io.StringIO(head_text) if ln.strip()), "")
    best, best_n = ",", 0
    for d in (",", ";", "\t"):
        try:
            n = len(next(csv.reader([head], delimiter=d), []))
        except csv.Error:
            n = 0
        if n > best_n:
            best, best_n = d, n
    return best


def _split_header(raw: str, number: int) -> tuple[str, str]:
    """(label, unit) of a header cell: 'Heart rate [bpm]' -> ('Heart rate', 'bpm'); no unit when the cell has none."""
    text = " ".join(raw.split())
    m = _UNIT.match(text)
    label, unit = (m.group(1).strip(), (m.group(2) or m.group(3) or "").strip()) if m else (text, "")
    if not label:
        label = f"column {number}"
    return label[:LABEL_MAX], unit


def _typical_step_ms(times: array.array) -> float | None:
    """The spacing of regular data in milliseconds, or None when the times are not regular or are closer than MIN_STEP_MS. Regular: every gap is a
    whole number of the typical (median) gap, give or take 2 % of that gap (at least 1 second), so that a missing minute, or a logger whose time
    stamps wobble by a fraction of a second, does not spoil a per-minute file. A spacing within 1 % of a whole number of seconds is that number
    (a wobbling 60.01 s is 60 s: everything downstream treats exactly 60000 ms as 'one value per minute')."""
    if len(times) < 2:
        return None
    gaps = [b - a for a, b in zip(times, times[1:])]
    base = sorted(gaps)[len(gaps) // 2]
    if base < MIN_STEP_MS * 1e6:
        return None
    tol = max(NS, base // 50)
    for g in gaps:
        k = (g + base // 2) // base
        if k < 1 or abs(g - k * base) > tol:
            return None
    step = round(base / 1e6, 3)
    whole = round(step / 1000.0) * 1000.0
    return whole if abs(step - whole) <= 0.01 * whole else step


# ------------------------------------------------------------------------------------------------ reading the file
def _read(source, name: str | None) -> tuple[bytes, str]:
    if isinstance(source, (bytes, bytearray)):
        data, stem = bytes(source), name or "signals"
    else:
        try:
            path = Path(os.fspath(source))
        except TypeError:
            raise SignalError("This is not the name of a file.") from None
        stem = path.stem
        if localpath.is_network_path(path) or localpath.link_points_to_network(path):
            raise SignalError(f"The file is on a network. {localpath.NETWORK_HELP}")
        try:
            with open(path, "rb") as f:
                data = f.read(MAX_BYTES + 1)
        except FileNotFoundError:
            raise SignalError("The file was not found. Check that it has not been moved or deleted.") from None
        except OSError:
            raise SignalError("The file could not be opened (no permission, another program is using it, or it is not a file).") from None
    if len(data) > MAX_BYTES:
        raise SignalError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB. Cut it into the part you need.")
    return data, stem


def parse_signals(source, tz: str, name: str | None = None) -> SignalFile:
    """Reads a CSV file (a path, or its bytes together with `name`) into tracks. `tz` is the time zone of a naive `time` column. Raises SignalError
    (and nothing else) with a plain message; see the module text for the rules."""
    try:
        return _parse(source, tz, name)
    except SignalError:
        raise
    except MemoryError:
        raise SignalError("The file is too big to read on this PC. Cut it into the part you need.") from None
    except Exception:                                          # noqa: BLE001 - whatever else a broken file does must not stop the viewer
        raise SignalError("The file could not be read as a table of numbers. Check that it is a CSV file with a header row.") from None


def _first_line_columns(data: bytes, delimiter: str) -> int:
    """About how many cells the first non-empty line has (its delimiters plus one), counted on the raw bytes without splitting anything: a file whose
    first line is huge is refused before a single cell is built."""
    i, n = 0, len(data)
    while i < n and data[i] in (10, 13):
        i += 1
    ends = [e for e in (data.find(b"\n", i), data.find(b"\r", i)) if e >= 0]
    return data.count(delimiter.encode("ascii"), i, min(ends) if ends else n) + 1


def _too_wide() -> SignalError:
    return SignalError(f"The file has more than {MAX_HEADER_COLUMNS:,} columns; GazeWake reads at most {MAX_NUMERIC_COLUMNS} columns with numbers. "
                       "Remove the columns you do not need and try again.")


def _parse(source, tz: str, name: str | None) -> SignalFile:
    data, raw_stem = _read(source, name)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise SignalError("The file is saved as UTF-16 ('Unicode text'). Save it again as 'CSV UTF-8' and try again.")
    if b"\0" in data:
        raise SignalError("This is not a text file (it contains binary data). GazeWake reads CSV files with a header row.")
    try:
        data.decode("utf-8-sig")                               # only to learn that it is text; the rows are decoded one by one below
    except UnicodeDecodeError:
        raise SignalError("The file is not UTF-8 text. Save it again as 'CSV UTF-8' and try again.") from None
    if not data.strip():
        raise SignalError("The file is empty.")
    delimiter = _delimiter(data[:65536].decode("utf-8-sig", errors="replace"))
    if _first_line_columns(data, delimiter) > MAX_HEADER_COLUMNS:
        raise _too_wide()                                      # before anything is built: a header of a million cells would cost seconds and hundreds of MB
    stream = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline="")
    reader = csv.reader(stream, delimiter=delimiter)
    stem = display_stem(raw_stem)
    notes: list[str] = []
    try:
        header = next((row for row in reader if any(c.strip() for c in row)), None)
        if header is None:
            raise SignalError("The file is empty.")
        if len(header) > MAX_HEADER_COLUMNS:
            raise _too_wide()
        names = [c.strip() for c in header]
        if len(names) < 2:
            raise SignalError("The file needs a column with the time and at least one column with numbers. "
                              "No separator (comma, semicolon or tab) was found in the first line.")
        lowered = [" ".join(n.lower().split()) for n in names]
        time_col, kind = next(((lowered.index(t), t) for t in TIME_NAMES if t in lowered), (None, None))
        if time_col is None:
            raise SignalError(f"No time column was found in the first line. The column must be called {TIME_NAMES_TEXT}.")
        clock = _Clock(kind, tz)
        value_cols = [j for j in range(len(names)) if j != time_col and lowered[j] not in TIME_NAMES]
        width = len(names)
        times = array.array("q")
        columns = {j: array.array("d") for j in value_cols}        # the columns that still look like numbers (a column that turns out to be text is dropped at once)
        live = list(columns.items())
        first_text: dict[int, int] = {}                            # column -> the line of the first cell that is not a number
        thousands: set[int] = set()                                # the columns whose first such cell is a number written with a thousands comma (1,234.5)
        ambiguous: dict[int, int] = {}                             # column -> the line of the first cell like 1,234 (a decimal comma or a thousands comma?)
        decimal_comma: set[int] = set()                            # the columns that have a cell which can only be a decimal comma (12,5  0,123  3,14159)
        comma = delimiter != ","
        nan = math.nan
        unsorted = repeated = 0
        previous = None
        for row in reader:
            ln = reader.line_num
            if not any(c.strip() for c in row):
                continue
            if len(row) > width and any(c.strip() for c in row[width:]):
                raise SignalError(f"Line {ln} has more cells than the header ({len(row)} instead of {width}). "
                                  "Check for a separator inside a text; put such text in quotes.")
            if len(times) >= MAX_ROWS:
                raise SignalError(f"The file has more than {MAX_ROWS:,} rows. Cut it into the part you need.")
            cell = row[time_col].strip() if time_col < len(row) else ""
            if not cell:
                raise SignalError(f"Line {ln}: the time is empty.")
            try:
                t = clock.read(cell)
            except _BadTime as e:
                raise SignalError(f"Line {ln}: {e}") from None
            if previous is not None:
                if t < previous:
                    unsorted += 1
                elif t == previous:
                    repeated += 1
            previous = t
            times.append(t)
            if len(times) * len(live) > MAX_CELLS:                 # rows x columns with numbers: bounds the memory of the file and of every answer made from it
                raise SignalError(f"The file holds more numbers than GazeWake reads from one file ({MAX_CELLS:,}: rows times columns with numbers; with "
                                  f"{len(live)} such column{'s' if len(live) != 1 else ''} that is {MAX_CELLS // len(live):,} rows). "
                                  "Cut it into the part you need, for example the hours of the walk, or remove the columns you do not need.")
            died = False
            for j, col in live:
                c = row[j].strip() if j < len(row) else ""
                if c.lower() in MISSING:
                    col.append(nan)
                    continue
                if comma and "," in c:
                    if _AMBIGUOUS_COMMA.fullmatch(c):
                        ambiguous.setdefault(j, ln)
                    elif _DECIMAL_COMMA.fullmatch(c):
                        decimal_comma.add(j)
                    c = _decimal_comma(c)
                if _NUMBER.fullmatch(c):
                    x = float(c)
                    col.append(x if math.isfinite(x) else nan)
                else:
                    first_text[j] = ln
                    if _THOUSANDS.fullmatch(c):
                        thousands.add(j)
                    died = True
            if died:
                live = [(j, col) for j, col in live if j not in first_text]
                for j in first_text:
                    columns.pop(j, None)
    except csv.Error:
        raise SignalError(f"Line {reader.line_num}: this is not a readable CSV file (a quote is not closed, or a cell is far too long).") from None
    finally:
        stream.detach()                                            # (the bytes belong to this function; nothing to close on disk)
    if not times:
        raise SignalError("The file has a header row but no rows with data.")

    if unsorted or repeated:                                       # sort by time (rows of equal times keep their order), keep the first row of each time
        order = sorted(range(len(times)), key=times.__getitem__)
        keep = [i for k, i in enumerate(order) if k == 0 or times[i] != times[order[k - 1]]]
        times = array.array("q", (times[i] for i in keep))
        columns = {j: array.array("d", (col[i] for i in keep)) for j, col in columns.items()}
        if unsorted:
            notes.append("The rows of the file were not in time order. GazeWake put them in order.")
        if len(keep) < len(order):
            dropped = len(order) - len(keep)
            notes.append(f"{dropped} row{'s' if dropped != 1 else ''} had the same time as an earlier row; only the first row of each time was kept.")

    step_ms = _typical_step_ms(times)
    usable: list[tuple[int, str, str]] = []                        # (column, label, unit) of the columns that become tracks
    for j in value_cols:
        label, unit = _split_header(names[j], j + 1)
        if j in first_text:
            if j in thousands:
                notes.append(f'The column "{label}" has numbers written with a thousands comma (for example on line {first_text[j]}), so it is not used. '
                             "Write the numbers without it (1234.5, not 1,234.5).")
            else:
                notes.append(f'The column "{label}" holds text, not numbers (for example on line {first_text[j]}), so it is not used.')
            continue
        if j in ambiguous and j not in decimal_comma:              # every cell with a comma looks like 1,234: 1.234 or 1234? Guessing could be wrong by a factor of 1000
            notes.append(f'The column "{label}" has numbers like 1,234 (for example on line {ambiguous[j]}) that could mean 1.234 or 1234, so it is not used. '
                         "Write the numbers with a point as the decimal mark (1.234) and without a thousands comma (1234), then add the file again.")
            continue
        if not any(x == x for x in columns[j]):                    # no number at all (x != x is NaN)
            if names[j]:
                notes.append(f'The column "{label}" has no numbers, so it is not used.')
            continue
        usable.append((j, label, unit))
    if len(usable) > MAX_NUMERIC_COLUMNS:                          # (checked before a single track is built)
        raise SignalError(f"The file has {len(usable)} columns with numbers; GazeWake reads at most {MAX_NUMERIC_COLUMNS}. "
                          "Remove the columns you do not need and try again.")
    tracks: list[SignalTrack] = []
    taken: set[str] = set()
    stem_id = _id_part(stem, "signals")
    for j, label, unit in usable:
        base = f"sig_{stem_id}_{_id_part(label, f'column{j + 1}')}"
        tid, k = base, 2
        while tid in taken:
            tid, k = f"{base}_{k}", k + 1
        taken.add(tid)
        tracks.append(SignalTrack(id=tid, group=f"Imported: {stem}", label=label if k == 2 else f"{label} ({k - 1})", unit=unit,
                                  kind="step" if step_ms else "line", dt_ms=step_ms, t_ns=times, v=columns[j], align=ALIGN_IMPORTED,
                                  description=f'Column "{" ".join(names[j].split())[:100]}" of the imported file "{stem}".'))
    if not tracks:
        raise SignalError("The file has no column with numbers. " + " ".join(notes))
    return SignalFile(tracks, stem=stem, rows=len(times), t_ns=times, notes=notes)
