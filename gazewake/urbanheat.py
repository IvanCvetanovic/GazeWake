"""The study database (SQLite), opened strictly read-only.

GazeWake reads six tables: `analysis_minute` (the merged per-minute table of wristband, air sensor, weather station, phone GPS and eye tracker),
`data_dictionary` (what the columns mean), `gps_fix` (1 Hz phone GPS), `walk`, `participant` and `neon_recording` (which recording belongs to whom).
Every call opens its own short connection, so the threaded server needs no sharing rules and no file stays locked. The database is addressed as
`file:<path>?mode=ro` built with `Path.resolve().as_uri()` (folders may contain spaces, `#` or `%`). Messages are plain language and never contain a path.

The database is data from outside, so it is not trusted either: the six names must be real tables (not views or virtual tables, which can hide a
calculation that never ends), every connection has a time limit (QUERY_TIMEOUT_S) enforced by a progress handler, the number of rows read per call
is limited (MAX_MINUTE_ROWS, MAX_GPS_ROWS), and nothing is ever written next to the file: a database in WAL mode is opened with `immutable=1` (no
-shm / -wal files are created) when it has no unsaved log, and refused when it has one. `warnings` collects plain sentences (counts only) about rows
that were skipped or ambiguous; the Session shows them as notes.
"""
from __future__ import annotations

import array
import math
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import timeutil

__all__ = ["UrbanHeatError", "UrbanHeatDb", "MinuteTrack", "Route", "EXCLUDED_COLUMNS", "GROUPS", "OTHER_GROUP"]

GROUPS = (("emp_", "Wristband (Empatica)"), ("atmo_", "Air sensor (Atmotube)"), ("ref_", "Weather station"), ("gps_", "Phone GPS"), ("neon_", "Eye tracker"))
OTHER_GROUP = "Other"
# Columns of analysis_minute that are not signals: identifiers, time, phase, the minute counter, and the position (the map shows it).
EXCLUDED_COLUMNS = frozenset({"participant", "date", "time_local", "time_utc", "phase", "walk_min", "gps_lat", "gps_lon", "atmo_lat", "atmo_lon"})
LABEL_MAX = 60
BUSY_TIMEOUT_S = 10          # how long to wait when another program (a database editor) holds the file
QUERY_TIMEOUT_S = 20         # how long one connection may compute before it is interrupted (a normal call takes well under a second)
PROGRESS_STEPS = 100_000     # the time limit is checked every this many SQLite virtual-machine steps
MAX_MINUTE_ROWS = 100_000    # minutes read for one participant (a day is 1,440; 100,000 are 69 days)
MAX_GPS_ROWS = 1_000_000     # GPS fixes read for one participant (1 Hz: a day is 86,400; 1,000,000 are 11 days)
_NEEDED = {
    "participant": ("participant_id", "neon_recording_id"),
    "walk": ("participant_id", "first_fix_utc", "last_fix_utc"),
    "gps_fix": ("participant_id", "t_utc", "lat", "lon", "speed_ms", "hacc_m"),
    "neon_recording": ("recording_id", "participant_id"),
    "data_dictionary": ("table_name", "column_name", "unit", "description"),
    "analysis_minute": ("participant", "time_utc"),
}
_REBUILD = "Build the database again with Run_Urban_Heat_Database.bat, or open the recording without a database."


class UrbanHeatError(Exception):
    """The database cannot be used. The message is plain language: what is missing and what to do (no path, no id)."""


@dataclass
class Route:
    t_ns: array.array         # 'q'  UTC, nanoseconds since the epoch, one fix per second
    lat: array.array          # 'd'
    lon: array.array          # 'd'
    speed_ms: array.array     # 'd'  NaN when unknown
    hacc_m: array.array       # 'd'  NaN when unknown


@dataclass
class MinuteTrack:
    column: str
    group: str
    label: str
    unit: str
    description: str
    t_ns: array.array         # 'q'  START of each minute, UTC
    v: array.array            # 'd'  NaN where the minute has no value


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def group_of(column: str) -> str:
    low = column.lower()
    return next((name for prefix, name in GROUPS if low.startswith(prefix)), OTHER_GROUP)


_RANK = {name: i for i, name in enumerate([name for _, name in GROUPS] + [OTHER_GROUP])}


def _strip_notes(text: str) -> str:
    return re.sub(r"\[[^\]]*\]", " ", text)                                   # "[same value as ...]" notes


def _delimiter_length(text: str, i: int) -> int:
    """Length of a clause delimiter at position i (0 = none): ', ' '; ' ': ' and '. ' (a colon inside a word, as in check:low, is none) or ' - '."""
    c = text[i]
    if (c in ",;:." and text[i + 1:i + 2] in (" ", "")) and not (c == "." and i + 1 == len(text)):
        return 1
    return 3 if text.startswith(" - ", i) or text.startswith(" – ", i) else 0


def _top_level_clause(text: str, keep_parentheses: bool, clauses: int = 1) -> str:
    """The first `clauses` clauses of the text: up to the delimiter that is not inside parentheses. Parentheses are dropped or kept."""
    out, depth, seen, i = [], 0, 0, 0
    while i < len(text):
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")" and depth:
            depth -= 1
        elif not depth:
            step = _delimiter_length(text, i)
            if step:
                seen += 1
                if seen >= clauses:
                    break
                out.append(", ")
                i += step
                continue
        if keep_parentheses or (not depth and c not in "()"):
            out.append(c)
        i += 1
    return " ".join("".join(out).split()).strip(" .")


def _shorten(clause: str) -> str:
    if len(clause) <= LABEL_MAX:
        return clause
    cut = clause[:LABEL_MAX - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-(") + "…"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:] if text[:1].islower() else text


def _fallback_label(column: str) -> str:
    low = column.lower()
    for prefix, _ in GROUPS:
        if low.startswith(prefix):
            low = low[len(prefix):]
    return _capital(low.replace("_", " ").strip() or column)


_CODE_DEFINITION = re.compile(r"""^['"]?[\w.-]{1,12}['"]?\s*=\s""")          # '1 = less than 90 min ...': explains a code, makes a poor name


def make_labels(columns: list[str], descriptions: dict[str, str]) -> dict[str, str]:
    """Short names for the track list: the first clause of each description (parentheses and [notes] left out), at most 60 characters; a description
    that starts by defining a code ('1 = ...') gives the column name instead. Columns of one group that would get the same name are told apart, in
    this order, by the parenthesis of the description ('axis x'), by its first two clauses, and finally by the column name in brackets."""
    labels, alternatives = {}, {}
    for c in columns:
        text = _strip_notes(descriptions.get(c, ""))
        first = _top_level_clause(text, keep_parentheses=False)
        labels[c] = _fallback_label(c) if not first or _CODE_DEFINITION.match(first) else _shorten(first)
        alternatives[c] = [_shorten(_top_level_clause(text, True)), _shorten(_top_level_clause(text, False, clauses=2)),
                           _shorten(_top_level_clause(text, True, clauses=2))]

    def clashes(c: str) -> bool:
        return any(o != c and group_of(o) == group_of(c) and labels[o].lower() == labels[c].lower() for o in columns)
    for step in range(3):
        clashing = [c for c in columns if clashes(c)]
        for c in clashing:
            if alternatives[c][step] and not _CODE_DEFINITION.match(alternatives[c][step]):
                labels[c] = alternatives[c][step]
    for c in [c for c in columns if clashes(c)]:
        suffix = f" ({c})"
        room = LABEL_MAX - len(suffix)
        labels[c] = (labels[c] if len(labels[c]) <= room else labels[c][:room - 1].rstrip() + "…") + suffix
    return {c: _capital(label) for c, label in labels.items()}


class UrbanHeatDb:
    def __init__(self, path: str):
        self.warnings: list[str] = []                                        # plain sentences about skipped / ambiguous rows (counts only); no duplicates
        self._warn_lock = threading.Lock()
        try:
            p = Path(path)
            if not p.is_file():
                raise UrbanHeatError("The Urban Heat database file could not be found. Check that it has not been moved or deleted.")
            self._file = p.resolve()
            self._uri = self._file.as_uri() + "?mode=ro"
        except (OSError, ValueError):
            raise UrbanHeatError("The Urban Heat database file could not be opened. Check the file name and that you may read it.") from None
        with self._db() as con:                                              # a real query: a file that is not SQLite only fails here
            kinds = {}                                                       # name -> "table" for a real table, "view" for a view or a virtual table
            for name, typ, sql in con.execute("SELECT name, type, sql FROM sqlite_master WHERE type IN ('table', 'view')"):
                virtual = typ == "table" and (sql or "").lstrip().upper().startswith("CREATE VIRTUAL")
                kinds[name] = "view" if typ == "view" or virtual else "table"
            missing = [t for t in _NEEDED if t not in kinds]
            if missing:
                names = ", ".join(f"'{t}'" for t in missing)
                raise UrbanHeatError(f"The Urban Heat database is missing the table{'s' if len(missing) > 1 else ''} {names}. {_REBUILD}")
            not_real = [t for t in _NEEDED if kinds[t] != "table"]
            if not_real:
                names = ", ".join(f"'{t}'" for t in not_real)
                raise UrbanHeatError(f"In the Urban Heat database {names} {'is' if len(not_real) == 1 else 'are'} a view, not a real table. GazeWake reads only real "
                                     f"tables, because a view can hide a calculation that never ends. {_REBUILD}")
            for table, needed in _NEEDED.items():
                have = {r[1] for r in con.execute(f"PRAGMA table_info({_quote(table)})")}
                absent = [c for c in needed if c not in have]
                if absent:
                    raise UrbanHeatError(f"The table '{table}' of the Urban Heat database has no column '{absent[0]}'. {_REBUILD}")

    def _warn(self, text: str) -> None:
        with self._warn_lock:
            if text not in self.warnings:
                self.warnings.append(text)

    def _wal_state(self) -> str:
        """'' = not a WAL database; 'clean' = WAL mode and no unsaved log file beside it; 'pending' = WAL mode and a -wal file with content.
        A WAL database opened the normal way creates -shm and -wal files next to itself, even when opened read-only."""
        try:
            with open(self._file, "rb") as f:
                head = f.read(20)
        except OSError:
            return ""                                                        # the connection reports the problem in plain words
        if len(head) < 20 or not head.startswith(b"SQLite format 3\x00") or 2 not in (head[18], head[19]):   # bytes 18 / 19: 2 = WAL
            return ""
        try:
            pending = Path(str(self._file) + "-wal").stat().st_size > 0
        except OSError:
            pending = False
        return "pending" if pending else "clean"

    @contextmanager
    def _db(self):
        state = self._wal_state()
        if state == "pending":
            raise UrbanHeatError("The Urban Heat database has changes that are not saved into the file itself yet (a database editor still has it open, or it "
                                 "was not closed properly). Close the other program and try again, so that the complete data are shown.")
        uri = self._uri
        if state == "clean":
            uri += "&immutable=1"                                            # no locks, no -shm / -wal files created next to the database
            self._warn("The Urban Heat database is saved in WAL mode (a log file mode). GazeWake opened it without locking it and without writing anything "
                       "next to it, so changes that another program makes while GazeWake is open are not seen.")
        try:
            con = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_S)
        except sqlite3.Error:
            raise UrbanHeatError("The Urban Heat database file could not be opened. Check that it still exists and that you may read it.") from None
        deadline = time.monotonic() + QUERY_TIMEOUT_S
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, PROGRESS_STEPS)      # nonzero = interrupt the running query
        try:
            yield con
        except sqlite3.Error as e:
            text = str(e).lower()
            if "interrupted" in text:
                raise UrbanHeatError(f"Reading the Urban Heat database took too long (more than {QUERY_TIMEOUT_S:g} seconds). The database may be damaged "
                                     "or built in an unusual way.") from None
            if "not a database" in text or "malformed" in text or "encrypted" in text:
                raise UrbanHeatError("This file is not a usable Urban Heat database (it is not a SQLite file, or it is damaged). "
                                     "Check that you picked the right file.") from None
            if "locked" in text or "busy" in text:
                raise UrbanHeatError("The Urban Heat database is in use by another program (for example a database editor). Close it there and try again.") from None
            raise UrbanHeatError(f"The Urban Heat database could not be read. {_REBUILD}") from None
        finally:
            con.close()

    @staticmethod
    def _ns(text, what: str) -> int:
        try:
            return timeutil.iso_to_ns(str(text), assume_utc=True)
        except ValueError:
            raise UrbanHeatError(f"The Urban Heat database has a {what} that cannot be read as a date and time. {_REBUILD}") from None

    # ------------------------------------------------------------------ queries
    def participant_for_recording(self, recording_id: str) -> str | None:
        """The participant who owns the recording. When more than one participant lists it, the first by participant id is used (always the same
        one) and `warnings` says so."""
        rec = str(recording_id or "").strip().lower()
        if not rec:
            return None
        with self._db() as con:
            rows = con.execute("SELECT DISTINCT participant_id FROM neon_recording WHERE lower(recording_id) = ? AND participant_id IS NOT NULL "
                               "ORDER BY participant_id", (rec,)).fetchall()
            if not rows:
                rows = con.execute("SELECT DISTINCT participant_id FROM participant WHERE lower(neon_recording_id) = ? AND participant_id IS NOT NULL "
                                   "ORDER BY participant_id", (rec,)).fetchall()
        if len(rows) > 1:
            self._warn(f"The Urban Heat database lists this recording for {len(rows)} participants. Only the first one (in the order of their ids) is shown.")
        return None if not rows else str(rows[0][0])

    def walk_ns(self, pid) -> tuple[int, int] | None:
        """First and last GPS fix of the participant (UTC ns): the definition of the walk. Without a row in the walk table, the first and last fix that has
        a position (a fix at exactly (0, 0) is a phone without a fix: route() skips it, and so does the walk)."""
        with self._db() as con:
            row = con.execute("SELECT first_fix_utc, last_fix_utc FROM walk WHERE participant_id = ?", (pid,)).fetchone()
            if row is None or row[0] is None or row[1] is None:
                row = con.execute("SELECT MIN(t_utc), MAX(t_utc) FROM gps_fix WHERE participant_id = ? AND NOT (lat = 0 AND lon = 0)", (pid,)).fetchone()
        if row is None or row[0] is None or row[1] is None:
            return None
        return self._ns(row[0], "walk start"), self._ns(row[1], "walk end")

    def route(self, pid) -> Route | None:
        """The participant's GPS fixes (1 Hz) in time order, or None when there are none. A fix whose latitude or longitude is empty, is not a number,
        lies outside the globe (latitude -90..90, longitude -180..180) or is exactly (0, 0) (what a phone reports without a fix: it would add a step of
        thousands of kilometres to the route) is skipped and counted in `warnings`. The fixes are sorted by their parsed time whatever text format the
        stamps have (the database sorts them as text, which is not the time order when formats are mixed); of fixes with the same time the first is kept
        and the others are counted in `warnings`."""
        with self._db() as con:
            rows = con.execute("SELECT t_utc, lat, lon, speed_ms, hacc_m FROM gps_fix WHERE participant_id = ? ORDER BY t_utc LIMIT ?",
                               (pid, MAX_GPS_ROWS + 1)).fetchall()
        if len(rows) > MAX_GPS_ROWS:
            raise UrbanHeatError(f"The Urban Heat database holds more than {MAX_GPS_ROWS:,} GPS fixes for this participant, which is more than a walk can have "
                                 f"(about {MAX_GPS_ROWS // 86400} days at one fix per second). {_REBUILD}")
        fixes, skipped = [], 0
        for t, lat, lon, speed, hacc in rows:
            lat, lon = _number(lat), _number(lon)                             # NaN for None, text, blobs and infinity; NaN fails both range tests
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (lat == 0.0 and lon == 0.0):
                skipped += 1
                continue
            fixes.append((self._ns(t, "GPS time"), lat, lon, _number(speed), _number(hacc)))
        if skipped:
            self._warn(f"{skipped} GPS fix{'es' if skipped != 1 else ''} in the Urban Heat database had no usable position and {'were' if skipped != 1 else 'was'} skipped.")
        times = [f[0] for f in fixes]
        if all(a < b for a, b in zip(times, times[1:])):                      # the usual case: already in time order, no repeats
            keep = range(len(fixes))
        else:                                                                 # mixed text formats, or the same instant written twice
            keep = _first_of_each_minute(times)
            dropped = len(fixes) - len(keep)
            if dropped:
                self._warn(f"{dropped} GPS fix{'es' if dropped != 1 else ''} in the Urban Heat database {'repeat' if dropped != 1 else 'repeats'} a time that is already "
                           f"there and {'were' if dropped != 1 else 'was'} ignored.")
        route = Route(array.array("q", (fixes[i][0] for i in keep)), array.array("d", (fixes[i][1] for i in keep)), array.array("d", (fixes[i][2] for i in keep)),
                      array.array("d", (fixes[i][3] for i in keep)), array.array("d", (fixes[i][4] for i in keep)))
        return route if len(route.t_ns) else None

    def minute_tracks(self, pid) -> list[MinuteTrack]:
        """One track per numeric column of analysis_minute that has at least one value for this participant. One row = one minute; the time is the
        START of the minute. A column counts as numeric when none of its values is text (empty text counts as no value). Order: by group
        (wristband, air sensor, weather station, phone GPS, eye tracker, other), then by column order in the table."""
        with self._db() as con:
            columns = [r[1] for r in con.execute(f"PRAGMA table_info({_quote('analysis_minute')})")]
            candidates = [c for c in columns if c.lower() not in EXCLUDED_COLUMNS]
            if not candidates:
                return []
            select = ", ".join(_quote(c) for c in ["time_utc"] + candidates)
            rows = con.execute(f"SELECT {select} FROM {_quote('analysis_minute')} WHERE participant = ? ORDER BY time_utc LIMIT ?",
                               (pid, MAX_MINUTE_ROWS + 1)).fetchall()
            dictionary = {c: (u, d) for c, u, d in con.execute(
                "SELECT column_name, unit, description FROM data_dictionary WHERE table_name = 'analysis_minute'")}
        if len(rows) > MAX_MINUTE_ROWS:
            raise UrbanHeatError(f"The Urban Heat database holds more than {MAX_MINUTE_ROWS:,} minutes for this participant, which is more than a walk can have "
                                 f"(about {MAX_MINUTE_ROWS // 1440} days). {_REBUILD}")
        if not rows:
            return []
        times = [self._ns(r[0], "minute time") for r in rows]
        keep = _first_of_each_minute(times)                                  # time order, one row per minute (the first one)
        dropped = len(rows) - len(keep)
        if dropped:
            self._warn(f"{dropped} row{'s' if dropped != 1 else ''} of the Urban Heat database for this recording "
                       f"{'repeat a minute' if dropped != 1 else 'repeats a minute'} that is already there and {'were' if dropped != 1 else 'was'} ignored "
                       "(only one row per minute is shown).")
        if keep != list(range(len(rows))):                                   # a repeated minute, or a text order that was not the time order (mixed formats)
            rows = [rows[i] for i in keep]
            times = [times[i] for i in keep]
        t_ns = array.array("q", times)
        kept: list[tuple[str, array.array]] = []
        for j, column in enumerate(candidates, start=1):
            values, numeric, has_value = array.array("d"), True, False
            for r in rows:
                v = r[j]
                if v is None or (isinstance(v, str) and not v.strip()):
                    values.append(math.nan)
                elif isinstance(v, (int, float)):
                    f = float(v)
                    has_value = has_value or math.isfinite(f)
                    values.append(f if math.isfinite(f) else math.nan)
                else:
                    numeric = False
                    break
            if numeric and has_value:
                kept.append((column, values))
        labels = make_labels([c for c, _ in kept], {c: (dictionary.get(c) or (None, ""))[1] or "" for c, _ in kept})
        tracks = [MinuteTrack(column=c, group=group_of(c), label=labels[c], unit=(dictionary.get(c) or ("", ""))[0] or "",
                              description=(dictionary.get(c) or ("", ""))[1] or "", t_ns=t_ns, v=v) for c, v in kept]
        tracks.sort(key=lambda t: _RANK[t.group])                          # stable: column order is kept inside a group
        return tracks


def _number(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return math.nan
    return f if math.isfinite(f) else math.nan


def _first_of_each_minute(times: list[int]) -> list[int]:
    """Indices of `times` in time order, keeping only the first row of each time (stable: of equal times the one that came first in the list)."""
    keep, last = [], None
    for i in sorted(range(len(times)), key=times.__getitem__):
        if times[i] != last:
            keep.append(i)
            last = times[i]
    return keep
