"""The study database: the combined table of a study (study_table) kept as an SQLite file, <study folder>/_gazewake/study.sqlite, with the tables that the
viewer reads (gazewake/urbanheat.py), so that a recording opens with its wristband, air-sensor and weather lines and its route. No Qt, standard library and
gazewake only.

    database_path(root)                                          -> "<root>/_gazewake/study.sqlite"
    ensure_database(info, progress=None, cancelled=None, force=False)
                                                                 -> (path, rebuilt, StudyTable or None)       StudyError, study_scan.StudyCancelled
    fingerprint(info)                                            -> str: changes whenever something that the table is made of changes
    write_database(path, table, descriptions, fingerprint)          a whole new file in place of the old one                       StudyError
    load_table(path)                                             -> StudyTable                                                     StudyError
    existing_descriptions(database_path)                         -> {column: (unit, description)} of an older database of the study, {} when there is none
    track_names(path)                                            -> {column: (name, unit)}: the names the viewer gives its lines, {} when it cannot be read
    participant_day(path, pid)                                   -> "YYYY-MM-DD" of a participant number in the database, None      StudyError

THE TABLES    analysis_minute (the columns of study_table, one row for each participant and minute), data_dictionary (what each column means), participant,
              walk, gps_fix (the positions, one a second), neon_recording (which eye recording belongs to whom) and db_info (what the database was built from,
              the notes of the table and the time corrections applied). All times are UTC, written like 2031-03-04T10:00:00Z.
THE RULES     the only file ever written is <study folder>/_gazewake/study.sqlite: it is made under another name first and put in place in one step. Every
              database is opened for reading in a way that creates no file beside it, and an older database of the study is never changed.
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from gazewake import __version__, localpath, timeutil, urbanheat

from . import study_corrections, study_table
from .study_model import StudyError, StudyInfo, StudyTable, TableParticipant
from .study_scan import StudyCancelled

__all__ = ["DATABASE_NAME", "database_path", "ensure_database", "fingerprint", "write_database", "load_table", "existing_descriptions", "track_names",
           "participant_day"]

DATABASE_NAME = "study.sqlite"
BUILD_VERSION = 1                      # raised when the same files would give another database: every database made before is then built again
NS = 1_000_000_000
READ_TIMEOUT_S = 30                    # how long one reading of a database may compute
PROGRESS_STEPS = 100_000               # the time limit is looked at every this many steps of SQLite
MAX_ROWS = 500_000                     # minutes in the table (a thousand participants have about as many)
MAX_FIXES = 5_000_000                  # positions, one a second
MAX_DICTIONARY_ROWS = 2_000
_NAME_LENGTH, _UNIT_LENGTH, _TEXT_LENGTH = 100, 40, 2_000
_BUILD_SHARE = 0.9                     # of the progress: building the table; the rest is writing it
_KIND = {"text": "TEXT", "int": "INTEGER", "real": "REAL"}
_FIX_VALUES = ("lat", "lon", "ele_m", "speed_ms", "course_deg", "hacc_m", "vacc_m")

# table -> ((column, type), ...)
_TABLES = {
    "participant": (("participant_id", "TEXT PRIMARY KEY"), ("study_day", "TEXT"), ("empatica_id", "TEXT"), ("neon_recording_id", "TEXT"), ("wrist", "TEXT"),
                    ("note", "TEXT")),
    "walk": (("participant_id", "TEXT PRIMARY KEY"), ("first_fix_utc", "TEXT"), ("last_fix_utc", "TEXT"), ("n_fix", "INTEGER")),
    "gps_fix": (("participant_id", "TEXT"), ("t_utc", "TEXT"), *((name, "REAL") for name in _FIX_VALUES), ("n_raw", "INTEGER")),
    "neon_recording": (("recording_id", "TEXT"), ("participant_id", "TEXT"), ("source_logical_id", "TEXT"), ("start_ns", "INTEGER"), ("start_utc", "TEXT"),
                       ("end_ns", "INTEGER"), ("end_utc", "TEXT"), ("first_gaze_ns", "INTEGER"), ("last_gaze_ns", "INTEGER"), ("n_gaze", "INTEGER"),
                       ("duration_s", "REAL"), ("app_version", "TEXT"), ("data_format_version", "TEXT")),
    "data_dictionary": (("table_name", "TEXT"), ("column_name", "TEXT"), ("unit", "TEXT"), ("description", "TEXT"), ("rule", "TEXT")),
    "analysis_minute": tuple((column.name, _KIND[column.kind]) for column in study_table.COLUMNS),
    "db_info": (("key", "TEXT PRIMARY KEY"), ("value", "TEXT")),
}
_TABLE_RULES = {"gps_fix": "PRIMARY KEY (participant_id, t_utc)"}


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def database_path(root) -> str:
    return os.path.join(os.fsdecode(os.fspath(root)), study_corrections.OWN_FOLDER, DATABASE_NAME)


# ------------------------------------------------------------------------------------------------------------------ reading
def _open_readonly(path) -> sqlite3.Connection:
    """A database opened for reading only: nothing is locked and no file is made beside it. A network path is refused before anything is asked of it."""
    text = os.fsdecode(os.fspath(path))
    localpath.require_local(text, "The database")
    file = Path(text).resolve()
    if not file.is_file():
        raise FileNotFoundError("no database")
    con = sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)
    deadline = time.monotonic() + READ_TIMEOUT_S
    con.set_progress_handler(lambda: time.monotonic() > deadline, PROGRESS_STEPS)                # true: the running query is stopped
    return con


def _require_table(con, table: str, columns) -> None:
    """ValueError unless `table` is a real table (a view or a virtual table can hide a calculation that never ends) with all of these columns."""
    found = con.execute("SELECT type, sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()
    if found is None or found[0] != "table" or str(found[1] or "").lstrip().upper().startswith("CREATE VIRTUAL"):
        raise ValueError(f"no table {table}")
    # asked for by name: SQLite reads a quoted name that is no column as a text, which would pass for a value
    if not set(columns) <= {row[1] for row in con.execute(f"PRAGMA table_info({_quote(table)})")}:
        raise ValueError(f"a column of {table} is missing")


def _require_tables(con) -> None:
    for table, columns in _TABLES.items():
        _require_table(con, table, [name for name, _ in columns])


def existing_descriptions(database_path) -> dict:
    """{column: (unit, description)} of the per-minute table, as an existing study database describes them; {} when it cannot be read, whatever the reason."""
    try:
        with contextlib.closing(_open_readonly(database_path)) as con:
            _require_table(con, "data_dictionary", ("table_name", "column_name", "unit", "description"))
            rows = con.execute("SELECT substr(column_name, 1, ?), substr(unit, 1, ?), substr(description, 1, ?) FROM data_dictionary "
                               "WHERE table_name = 'analysis_minute' LIMIT ?",
                               (_NAME_LENGTH + 1, _UNIT_LENGTH, _TEXT_LENGTH, MAX_DICTIONARY_ROWS)).fetchall()
    except MemoryError:
        raise
    except Exception:                                                        # noqa: BLE001 - a database from elsewhere: any problem means "none"
        return {}
    found: dict = {}
    for name, unit, text in rows:
        if isinstance(name, str) and len(name) <= _NAME_LENGTH and isinstance(text, str) and text.strip():
            found.setdefault(name, (unit if isinstance(unit, str) else "", text))
    return found


def _track_columns(con) -> list:
    """The columns of the per-minute table that the viewer can show as lines, chosen as urbanheat.UrbanHeatDb.minute_tracks chooses them, here over the
    rows of everyone: no identifier, time or position; no row with a text (an empty one counts as no value) and at least one finite number."""
    columns = [row[1] for row in con.execute(f"PRAGMA table_info({_quote('analysis_minute')})") if row[1].lower() not in urbanheat.EXCLUDED_COLUMNS]
    if not columns:
        return []
    cursor = con.execute(f"SELECT {', '.join(map(_quote, columns))} FROM analysis_minute LIMIT ?", (MAX_ROWS + 1,))
    numbers, others, count = set(), set(), 0
    while batch := cursor.fetchmany(1000):
        count += len(batch)
        for column, values in zip(columns, zip(*batch)):
            for value in values:
                if isinstance(value, (int, float)):
                    if math.isfinite(value):
                        numbers.add(column)
                elif value is not None and not (isinstance(value, str) and not value.strip()):
                    others.add(column)
    if count > MAX_ROWS:
        raise ValueError("more rows than a study can have")
    return [column for column in columns if column in numbers and column not in others]


def track_names(path) -> dict:
    """{column: (name, unit)} for the measurements of a study database, named as the viewer names its lines (urbanheat.make_labels) from the descriptions
    that this database holds, which may be those of an older database of the study. {} when it cannot be read, whatever the reason."""
    try:
        with contextlib.closing(_open_readonly(path)) as con:
            _require_table(con, "analysis_minute", ())
            _require_table(con, "data_dictionary", ("table_name", "column_name", "unit", "description"))
            columns = _track_columns(con)
            rows = con.execute("SELECT column_name, substr(unit, 1, ?), substr(description, 1, ?) FROM data_dictionary "
                               "WHERE table_name = 'analysis_minute' LIMIT ?", (_UNIT_LENGTH, _TEXT_LENGTH, MAX_DICTIONARY_ROWS)).fetchall()
        about = {name: [value if isinstance(value, str) else "" for value in (unit, text)] for name, unit, text in rows}  # of two rows the last, as there
        labels = urbanheat.make_labels(columns, {column: about[column][1] for column in columns if column in about})
        return {column: (labels[column], about[column][0] if column in about else "") for column in columns}
    except MemoryError:
        raise
    except Exception:                                                        # noqa: BLE001 - without names the screens use their own
        return {}


def participant_day(path, pid: str) -> str | None:
    """The day ("YYYY-MM-DD") of the participant `pid` in a study database; None when it does not hold this number. StudyError for a file that cannot be
    read as a study database."""
    try:
        with contextlib.closing(_open_readonly(path)) as con:
            _require_table(con, "participant", ("participant_id", "study_day"))
            row = con.execute("SELECT study_day FROM participant WHERE participant_id = ?", (pid,)).fetchone()
        return None if row is None else _value("text", row[0])
    except (OSError, sqlite3.Error, ValueError, localpath.NetworkPathError):
        raise StudyError("The study database cannot be read.") from None


def _value(kind: str, value):
    """A value of the database as a column of this kind keeps it; ValueError for one that such a column never holds."""
    if value is None:
        return None
    if kind == "int" and type(value) is int:
        return value
    if kind == "real" and type(value) in (int, float):
        return float(value)
    if kind == "text" and type(value) is str:
        return value
    raise ValueError("a value of the wrong kind")


def _all(con, sql: str, most: int) -> list:
    rows = con.execute(f"{sql} LIMIT ?", (most + 1,)).fetchall()
    if len(rows) > most:
        raise ValueError("more rows than a study can have")
    return rows


def _second(text) -> int:
    return timeutil.iso_to_ns(text) // NS


def _read_participants(con) -> list:
    walks = {row[0]: row[1:] for row in _all(con, "SELECT participant_id, first_fix_utc, last_fix_utc, n_fix FROM walk", MAX_ROWS)}
    recordings: dict = {}
    for row in _all(con, "SELECT participant_id, start_ns, end_ns, first_gaze_ns, last_gaze_ns, n_gaze FROM neon_recording ORDER BY rowid", MAX_ROWS):
        recordings.setdefault(row[0], [_value("int", v) for v in row[1:]])
    fixes: dict = {}
    names = ", ".join(("participant_id", "t_utc", *_FIX_VALUES, "n_raw"))
    for pid, when, *values, raw in _all(con, f"SELECT {names} FROM gps_fix ORDER BY participant_id, t_utc", MAX_FIXES):
        fix = {"t_s": _second(when), **{name: _value("real", v) for name, v in zip(_FIX_VALUES, values)}, "n_raw": _value("int", raw)}
        fixes.setdefault(pid, []).append(fix)
    participants = []
    for pid, day, wrist, recording in _all(con, "SELECT participant_id, study_day, empatica_id, neon_recording_id FROM participant ORDER BY rowid", MAX_ROWS):
        p = TableParticipant(_value("text", pid), _value("text", day), recording_id=_value("text", recording), wrist_id=_value("text", wrist),
                             gps=fixes.get(pid, []))
        if pid in recordings:
            start, end, p.first_gaze_ns, p.last_gaze_ns, p.n_gaze = recordings[pid]
            p.recording_start_ns = start
            p.recording_duration_ns = None if start is None or end is None else end - start
        if pid in walks:
            first, last, count = walks[pid]
            p.walk_first_s, p.walk_last_s, p.walk_n_fix = _second(first), _second(last), _value("int", count)
        participants.append(p)
    return participants


def _read_table(con) -> StudyTable:
    about = dict(_all(con, "SELECT key, value FROM db_info", MAX_DICTIONARY_ROWS))
    if not isinstance(about.get("fingerprint"), str) or not isinstance(about.get("local_tz"), str):
        raise ValueError("not a study database")
    notes, corrections = json.loads(about["notes"]), json.loads(about["corrections"])
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes) or not isinstance(corrections, list):
        raise ValueError("notes or corrections that cannot be read")
    station = about.get("weather_station")
    columns = list(study_table.COLUMNS)
    names = ", ".join(_quote(column.name) for column in columns)
    rows = [{column.name: _value(column.kind, value) for column, value in zip(columns, found)}
            for found in _all(con, f"SELECT {names} FROM analysis_minute ORDER BY rowid", MAX_ROWS)]
    return StudyTable(columns=columns, rows=rows, participants=_read_participants(con),
                      corrections=[study_corrections.as_correction(value) for value in corrections],
                      weather_station=None if station is None else int(station), notes=notes, local_tz=about["local_tz"], pad_min=int(about["pad_min"]))


def load_table(path) -> StudyTable:
    """The table that a study database holds, as study_table.build_table gave it. StudyError for a file that is not such a database."""
    try:
        with contextlib.closing(_open_readonly(path)) as con:
            _require_tables(con)
            return _read_table(con)
    except FileNotFoundError:
        raise StudyError("The study database was not found. Read the study folder again to build it.") from None
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError, localpath.NetworkPathError):
        raise StudyError("The file is not a study database that can be read (it may be damaged, or come from another program or version). Build it again "
                         "from the study folder.") from None


# ------------------------------------------------------------------------------------------------------------------ writing
def _clean(value):
    """A text that can be saved: a half of a character (which a file of the eye tracker could hold) becomes a question mark."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    return value


def _utc(t_ns: int) -> str:
    return timeutil.ns_to_iso(t_ns, precision="s")


def _insert(con, table: str, rows) -> None:
    marks = ", ".join("?" * len(_TABLES[table]))
    con.executemany(f"INSERT INTO {_quote(table)} VALUES ({marks})", ([_clean(value) for value in row] for row in rows))


def _fill(con, table: StudyTable, descriptions: dict, mark: str) -> None:
    for name, columns in _TABLES.items():
        parts = [f"{_quote(column)} {kind}" for column, kind in columns] + ([_TABLE_RULES[name]] if name in _TABLE_RULES else [])
        con.execute(f"CREATE TABLE {_quote(name)} ({', '.join(parts)})")
    con.execute("CREATE UNIQUE INDEX analysis_minute_participant_time ON analysis_minute (participant, time_utc)")
    people = table.participants
    _insert(con, "participant", ((p.pid, p.day, p.wrist_id, p.recording_id, None, None) for p in people))
    _insert(con, "walk", ((p.pid, _utc(p.walk_first_s * NS), _utc(p.walk_last_s * NS), p.walk_n_fix) for p in people
                          if p.walk_first_s is not None and p.walk_last_s is not None))
    _insert(con, "gps_fix", ((p.pid, _utc(fix["t_s"] * NS), *(fix[name] for name in _FIX_VALUES), fix["n_raw"]) for p in people for fix in p.gps))
    recordings = []
    for p in people:
        start, length = p.recording_start_ns, p.recording_duration_ns
        if start is None:                                                    # no eye recording that could be read
            continue
        end = None if length is None else start + length
        recordings.append((p.recording_id, p.pid, None, start, _utc(start), end, None if end is None else _utc(end), p.first_gaze_ns, p.last_gaze_ns,
                           p.n_gaze, None if length is None else length / NS, None, None))
    _insert(con, "neon_recording", recordings)
    names = [column.name for column in study_table.COLUMNS]
    _insert(con, "analysis_minute", ([row.get(name) for name in names] for row in table.rows))
    _insert(con, "data_dictionary", (("analysis_minute", column.name, *(descriptions.get(column.name) or (column.unit, column.description)), None)
                                     for column in study_table.COLUMNS))
    _insert(con, "db_info", (("fingerprint", mark), ("built_utc", _utc(int(time.time()) * NS)), ("program", f"GazeWake {__version__}"),
                             ("local_tz", table.local_tz), ("pad_min", str(table.pad_min)),
                             ("weather_station", None if table.weather_station is None else str(table.weather_station)),
                             ("notes", json.dumps(list(table.notes))),                   # ASCII: whatever a file name holds can be saved
                             ("corrections", json.dumps([dataclasses.asdict(c) for c in table.corrections]))))


def _not_saved() -> StudyError:
    return StudyError(f"The study database could not be saved. Check that you may write in the folder {study_corrections.OWN_FOLDER} of the study, that the "
                      f"drive is not full and that no other program has the file {DATABASE_NAME} open.")


def write_database(path, table: StudyTable, descriptions: dict | None, fingerprint: str) -> None:
    """Write the database as a new file under a temporary name in the folder of `path` and put it in place. `descriptions` {column: (unit, description)}
    replaces those of study_table for the columns it names. StudyError when it cannot be saved; the file that was there then stays as it was."""
    target = os.path.abspath(os.fsdecode(os.fspath(path)))
    try:
        handle, temporary = tempfile.mkstemp(dir=os.path.dirname(target), prefix=os.path.basename(target) + ".", suffix=".tmp")
        os.close(handle)
    except OSError:
        raise _not_saved() from None
    try:
        with contextlib.closing(sqlite3.connect(temporary)) as con:          # the journal mode of a new file: never the log file mode (WAL)
            _fill(con, table, descriptions or {}, fingerprint)
            con.commit()
        study_corrections.replace_file(temporary, target)
    except (OSError, sqlite3.Error, OverflowError):
        raise _not_saved() from None
    finally:                                                                 # closed by now, so Windows lets go of the files
        for leftover in (temporary, temporary + "-journal"):
            with contextlib.suppress(OSError):
                os.remove(leftover)


# ------------------------------------------------------------------------------------------------------------------ building it when something changed
def _files(p, source: str) -> list:
    found = p.sources.get(source)
    return list(found.files) if found is not None else []


def fingerprint(info: StudyInfo) -> str:
    """What the database of a study would be built from, as one short text: the way of building, the settings, the corrections in force, the participants,
    and the place (from the study folder), size and time of last change of every file that is read for the table."""
    def stamp(path) -> list:
        try:
            name = os.path.relpath(path, info.root)
        except ValueError:                                                   # on another drive than the study
            name = os.path.basename(path)
        name = name.replace("\\", "/")
        try:
            found = os.stat(path)
        except (OSError, ValueError):
            return [name, "gone"]
        return [name, found.st_size, found.st_mtime_ns]

    people, weather = [], {}
    for p in info.participants:
        for path in _files(p, "weather"):
            weather.setdefault(os.path.normcase(os.path.normpath(path)), path)
        # why a source has no file is told in the notes of the table, so it counts too
        why = [[name, found.status, found.detail] for name, found in sorted(p.sources.items()) if name != "weather" and not found.files]
        why += [f.text for f in p.findings if p.gpx_path is None and f.source == "gps" and f.severity == "problem"]
        people.append({"pid": p.pid, "day": p.day, "why": why,
                       "eye": [stamp(path) for path in ([p.zip_path] if p.zip_path else [])],
                       "gps": [stamp(path) for path in ([p.gpx_path] if p.gpx_path else [])],
                       "wrist": [stamp(path) for path in _files(p, "wrist")],
                       "air": [stamp(path) for path in _files(p, "air")[:1]]})
    corrections = sorted((dataclasses.asdict(c) for c in info.corrections if c.removed_utc is None), key=lambda c: c["id"])
    made_of = {"build": BUILD_VERSION, "settings": dataclasses.asdict(info.settings), "corrections": corrections, "participants": people,
               "weather": [stamp(path) for path in weather.values()],
               "descriptions": None if info.database_path is None else stamp(info.database_path)}
    return hashlib.sha256(json.dumps(made_of, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def _stored_fingerprint(path: str) -> str | None:
    """The fingerprint of a study database that is complete; None when there is none, or it cannot be used (then it is built again)."""
    try:
        with contextlib.closing(_open_readonly(path)) as con:
            _require_tables(con)
            if con.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                return None
            row = con.execute("SELECT value FROM db_info WHERE key = 'fingerprint'").fetchone()
    except (OSError, sqlite3.Error, ValueError, localpath.NetworkPathError):
        return None
    return row[0] if row is not None and isinstance(row[0], str) else None


def ensure_database(info: StudyInfo, progress=None, cancelled=None, force: bool = False) -> tuple:
    """The study database of a study that study_scan has read: (path, False, None) when the one there was built from the same files, settings and
    corrections; else the table is built (study_table.build_table) and saved: (path, True, the StudyTable). `force`: build it in any case.
    `progress(fraction 0..1, sentence)`; study_scan.StudyCancelled when `cancelled()` answers True. StudyError when it cannot be saved."""
    def check() -> None:
        if cancelled is not None and cancelled():
            raise StudyCancelled()

    def tell(fraction: float, sentence: str) -> None:
        if progress is not None:
            progress(fraction, sentence)

    check()
    path = os.path.join(study_corrections.own_folder(info.root), DATABASE_NAME)          # refuses a linked folder before anything is read
    if study_corrections.is_link(path):
        raise StudyError(f"The file {study_corrections.OWN_FOLDER}/{DATABASE_NAME} is a link to another place, which is not followed. Remove that link.")
    mark = fingerprint(info)                                                 # taken before the files are read: a change during the reading shows next time
    if not force and _stored_fingerprint(path) == mark:
        tell(1.0, "The study database is up to date.")
        return path, False, None
    table = study_table.build_table(info, None if progress is None else lambda f, sentence: progress(_BUILD_SHARE * f, sentence), cancelled)
    descriptions = existing_descriptions(info.database_path) if info.database_path else {}
    check()
    tell(_BUILD_SHARE, "Saving the study database")
    study_corrections.own_folder(info.root, create=True)
    write_database(path, table, descriptions, mark)
    tell(1.0, "The study database has been saved.")
    return path, True, table
