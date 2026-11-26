"""Readers for the data files of a study folder: the eye-tracker export, the phone GPS track (GPX 1.1), the wristband tables, the air-sensor table and the
weather-station tables. No Qt, standard library only. What the readers return is described in study_model.

    read_eye_info(zip_path)                                             -> EyeInfo       reads info.json inside the zip, nothing else (the frame
                                                                                       times too when info.json gives no usable length)
    read_gps(gpx_path, offset_s=0)                                      -> GpsData       one row per second, one summary per minute
    read_wrist(folder_or_files, label_offset_s, offset_s=0)             -> WristData     the streams joined per minute, with the wearing and heart-rate flags
    read_air(csv_path, tz, warmup_min, offset_s=0)                      -> AirData       local clock times turned into UTC, with the status and warm-up flags
    read_weather(paths)                                                 -> WeatherData   10-minute station values

Every reader raises ReaderError, a plain sentence that names the file (never a folder), for a file it cannot use. All instants are whole seconds since
1970-01-01 UTC. `offset_s` is a time correction in whole seconds (+ later) that is added to the times of the file before anything else is computed. A missing
value is None. Nothing is ever written, nothing is read from a network, and no file outside the one asked for is opened (links inside a wristband folder
are not followed).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import os
import re
import stat
import zipfile
from xml.parsers import expat

from gazewake import library, localpath, timeutil

from .study_model import AirData, EyeInfo, GpsData, ReaderError, WeatherData, WristData

__all__ = ["read_eye_info", "read_gps", "read_wrist", "read_air", "read_weather"]

NS = 1_000_000_000
MAX_INFO_BYTES = 1 << 20                                 # info.json (a real one is about 2 kB)
MAX_GPX_BYTES = 50 * 1024 * 1024
MAX_TABLE_BYTES = 100 * 1024 * 1024                      # one wristband, air-sensor or weather table (a day of minutes is far below 1 MB)
MAX_START_NS = 4_102_444_800 * NS                        # 1 January 2100: a later start time is not a time stamp in nanoseconds
MAX_DURATION_NS = 24 * 3600 * NS                         # no recording is longer
MAX_FRAMES_BYTES = 1 << 30                               # world_timestamps.csv (4 hours at 30 frames a second are a few tens of MB)


# ------------------------------------------------------------------------------------------------------------------ files and cells
def _name(path) -> str:
    """The file name alone: the only part of a path that may appear in a message."""
    text = os.fsdecode(os.fspath(path))
    return os.path.basename(text.rstrip("/\\")) or "(without a name)"


def _require_local(path: str, what: str) -> None:
    try:
        localpath.require_local(path, "The file")
    except localpath.NetworkPathError:                                       # its own message holds the whole path: not passed on
        raise ReaderError(f"The {what} {_name(path)} is on a network, or is a link to one. Copy it to this PC and use that copy.") from None


def _cannot_open(name: str, what: str) -> ReaderError:
    return ReaderError(f"The {what} {name} could not be opened. Check that it still exists, that you may read it and that no other program is using it.")


def _check_file(path, what: str, limit: int | None = None) -> str:
    """The path as text, after the checks that come before any reading: on this PC, an ordinary file, not too large."""
    text = os.fsdecode(os.fspath(path))
    _require_local(text, what)
    try:
        info = os.stat(text)
    except (OSError, ValueError):
        raise _cannot_open(_name(text), what) from None
    if not stat.S_ISREG(info.st_mode):
        raise ReaderError(f"The {what} {_name(text)} is not a file.")
    if limit is not None and info.st_size > limit:
        raise _too_large(_name(text), what, limit)
    return text


def _too_large(name: str, what: str, limit: int) -> ReaderError:
    return ReaderError(f"The {what} {name} is larger than {limit // (1 << 20)} MB, which is far more than such a file holds. Check that it is the right file.")


def _read_bytes(path, what: str, limit: int) -> bytes:
    text = _check_file(path, what, limit)
    try:
        with open(text, "rb") as f:
            data = f.read()
    except OSError:
        raise _cannot_open(_name(text), what) from None
    if len(data) > limit:
        raise _too_large(_name(text), what, limit)
    return data


def _read_table(path, what: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """(heading cells, [(line number, cells)]) of a comma separated text file in UTF-8, with or without the byte order mark. Empty lines are left out;
    every other line must have as many values as the heading."""
    name = _name(path)
    try:
        text = _read_bytes(path, what, MAX_TABLE_BYTES).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ReaderError(f"The {what} {name} is not saved as plain text in the usual format (UTF-8), so it cannot be read. Download it again and do not save it "
                          "with another program.") from None
    if "\0" in text:
        raise ReaderError(f"The {what} {name} is not a text table (it holds empty bytes). It may be damaged: download it again.")
    header, rows = None, []
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue
            if header is None:
                header = [c.strip() for c in cells]
                if any(";" in c for c in header):
                    raise ReaderError(f"The {what} {name} separates its values with semicolons, not commas. It was probably saved again by a spreadsheet program: "
                                      "download it again and use the file as it is.")
            elif len(cells) != len(header):
                raise ReaderError(f"The {what} {name} has {len(cells)} values in line {reader.line_num}, but its heading has {len(header)}. The file may be "
                                  "damaged or cut off.")
            else:
                rows.append((reader.line_num, cells))
    except csv.Error:
        raise ReaderError(f"The {what} {name} is damaged near line {reader.line_num}, so it cannot be read.") from None
    if header is None:
        raise ReaderError(f"The {what} {name} is empty.")
    return header, rows


def _require_columns(header: list[str], needed, name: str, what: str) -> None:
    missing = [c for c in needed if c not in header]
    if missing:
        raise ReaderError(f"The {what} {name} has no column {', '.join(missing)}. Check that it is the right file and that its heading line was not changed.")


def _number(cell: str, name: str, what: str, line: int, column: str) -> float | None:
    """The number in a cell; None for a blank cell and for 'nan' or an infinite value. Other text is an error."""
    text = cell.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ReaderError(f"The {what} {name} has a value that is not a number in line {line}, column {column}.") from None
    return value if math.isfinite(value) else None


def _whole(cell: str, name: str, what: str, line: int, column: str) -> int | None:
    value = _number(cell, name, what, line, column)
    if value is None:
        return None
    if not value.is_integer():
        raise ReaderError(f"The {what} {name} has a value that is not a whole number in line {line}, column {column}.")
    return int(value)


# ------------------------------------------------------------------------------------------------------------------ eye tracker
_FRAME_TIME = re.compile(r"[0-9]{1,19}")


def _above_zero(value) -> bool:
    """A number of info.json that can be a time or a length: a whole or a finite number above 0 (true and false are not numbers here)."""
    return (type(value) is int or (type(value) is float and math.isfinite(value))) and value > 0


def _length_from_frames(path: str, start_ns: int) -> int | None:
    """The last time of world_timestamps.csv (the video frames) minus the start of the recording; None when the export has no such table, it cannot be
    read, or the length would be negative or more than a day. The table is read as a stream: only the last time is kept."""
    try:
        with zipfile.ZipFile(path) as zf:
            found = [m for m in zf.infolist() if not m.is_dir() and not library.is_archive_junk(m.filename)
                     and m.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "world_timestamps.csv"]
            if len(found) != 1 or found[0].flag_bits & 0x1 or found[0].file_size > MAX_FRAMES_BYTES:
                return None
            last = column = None
            with zf.open(found[0]) as member:                                # never gives more than the size the zip states, which was just checked
                for cells in csv.reader(io.TextIOWrapper(member, encoding="utf-8-sig", newline="")):
                    if column is None:
                        column = [c.strip().lower() for c in cells].index("timestamp [ns]")
                    elif column < len(cells) and _FRAME_TIME.fullmatch(cells[column].strip()):
                        last = int(cells[column])                            # a row without a readable time is passed over, as the viewer does
    except MemoryError:
        raise
    except Exception:                                                        # a damaged zip or table, or a table without that column
        return None
    if last is None or not 0 <= last - start_ns <= MAX_DURATION_NS:
        return None
    return last - start_ns


def read_eye_info(zip_path) -> EyeInfo:
    """The recording id, start and length from info.json of an eye-tracker export. As in the viewer, a start time written with a decimal point is cut to a
    whole number, and when info.json has no usable length, the length is the time of the last video frame (world_timestamps.csv) after the start. The video
    is never read."""
    what = "eye-tracker export"
    name = _name(zip_path)
    path = _check_file(zip_path, what)
    try:
        with zipfile.ZipFile(path) as zf:
            found = [m for m in zf.infolist() if not m.is_dir() and not library.is_archive_junk(m.filename)
                     and m.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "info.json"]
            if not found:
                raise ReaderError(f"The {what} {name} holds no info.json, so it is not a complete export. Download the recording again.")
            if len(found) > 1:
                raise ReaderError(f"The {what} {name} holds more than one recording. Each recording needs its own zip file.")
            if found[0].flag_bits & 0x1:
                raise ReaderError(f"The {what} {name} is protected with a password. Download the recording again without one.")
            with zf.open(found[0]) as member:
                data = member.read(MAX_INFO_BYTES + 1)                       # a wrong size in the index of the zip cannot make this read more
    except ReaderError:
        raise
    except OSError:
        raise _cannot_open(name, what) from None
    except Exception:                                                        # a damaged zip fails in many ways (BadZipFile, zlib.error, EOFError ...)
        raise ReaderError(f"The {what} {name} is not a readable zip file. It may be damaged or not completely copied: download it again.") from None
    broken = ReaderError(f"The recording information (info.json) in the {what} {name} cannot be read. The export may be damaged: download it again.")
    if len(data) > MAX_INFO_BYTES:
        raise broken
    try:
        info = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise broken from None
    if not isinstance(info, dict):
        raise broken
    start, duration = info.get("start_time"), info.get("duration")
    if not _above_zero(start) or not start < MAX_START_NS:
        raise ReaderError(f"The recording information (info.json) in the {what} {name} has no usable start time, so the recording cannot be placed in time.")
    start = int(start)
    length = int(duration) if _above_zero(duration) else None
    if length is None or length > MAX_DURATION_NS:
        length = _length_from_frames(path, start)
    if length is None:
        raise ReaderError(f"The recording information (info.json) in the {what} {name} has no usable length of the recording.")
    recording_id = str(info.get("recording_id") or "")
    return EyeInfo(recording_id=recording_id if recording_id.strip() else "", start_ns=start, duration_ns=length)


# ------------------------------------------------------------------------------------------------------------------ phone GPS
GPX_NS = "http://www.topografix.com/GPX/1/1"
EARTH_RADIUS_M = 6371000.0
MAX_STEP_SPEED_MS = 4.0                                  # a faster step between two seconds is a jump of the position, not walking
MOVING_SPEED_MS = 0.5
_HUGE = 1e12                                             # no elevation, speed, direction or accuracy is that large: such text is no value
_UNSAFE = re.compile(rb"<!(?:doctype|entity)", re.IGNORECASE)
_ZONE_AT_END = re.compile(r"(?:[Zz]|[+-]\d{2}(?::?\d{2})?)$")                # Z or +hh:mm (also written +hhmm or +hh): the time says its zone
_EXTENSION_VALUES = {f"{GPX_NS} speed": "speed", f"{GPX_NS} course": "course", f"{GPX_NS} hAcc": "hacc", f"{GPX_NS} vAcc": "vacc"}
_POINT_VALUES = {f"{GPX_NS} time": "time", f"{GPX_NS} ele": "ele"}
_PER_SECOND = ("lat", "lon", "ele", "speed", "course", "hacc", "vacc")


def _gpx_value(text: str | None) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and abs(value) < _HUGE else None


def _doctype(name: str) -> ReaderError:
    return ReaderError(f"The GPS file {name} holds special instructions for the program that reads it, which a normal GPS track never has. For safety it is "
                       "not opened. Export the track again from the phone app.")


def _parse_gpx(data: bytes, name: str, offset_s: int) -> tuple[dict, int]:
    """(second -> [lat values, lon values, ele, speed, course, hacc, vacc, number of points], the number of points whose time has no time zone), from every
    track point of the file."""
    if b"\0" in data or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ReaderError(f"The GPS file {name} is not saved as plain text in the usual format (UTF-8). Export the track again.")
    if _UNSAFE.search(data):                                                 # checked on the bytes first, and again by the parser below
        raise _doctype(name)
    seconds: dict = {}
    nowhere: dict = {}                                                       # the same for the points at 0, 0: what a phone writes when it has no position
    depth = count = zoneless = 0
    point = field = None                                                     # the track point being read; (name, depth) of the value being read
    point_depth = extensions_depth = 0
    text: list[str] = []

    def finish_point(values: dict) -> None:
        nonlocal zoneless
        when = values.get("time")
        if not when:
            raise ReaderError(f"The GPS file {name} has a track point without a time (point number {count}), so the track cannot be placed in time.")
        try:
            ns = timeutil.iso_to_ns(when, assume_utc=True)
        except (ValueError, OverflowError):
            raise ReaderError(f"The GPS file {name} has a track point with a time that cannot be read (point number {count}).") from None
        if not _ZONE_AT_END.search(when.strip()):
            zoneless += 1                                                    # read as world time (UTC), and counted so that the person can be told
        lat, lon = _gpx_value(values.get("lat")), _gpx_value(values.get("lon"))
        if lat is None or lon is None or not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            lat = lon = None                                                 # half a position is no position
        second = ns // NS + offset_s
        kept = nowhere if lat == 0 and lon == 0 else seconds
        entry = kept.get(second)
        if entry is None:
            entry = kept[second] = [[] for _ in _PER_SECOND] + [0]
        for i, value in enumerate((lat, lon, *(_gpx_value(values.get(key)) for key in _PER_SECOND[2:]))):
            if value is not None:
                entry[i].append(value)
        entry[-1] += 1

    def start(tag, attributes):
        nonlocal depth, count, point, field, point_depth, extensions_depth
        depth += 1
        if depth == 1:
            if tag != f"{GPX_NS} gpx":
                raise ReaderError(f"The file {name} is not a GPS track of the kind GPX 1.1. Check that it is the right file, or export the track again.")
        elif point is None:
            if tag == f"{GPX_NS} trkpt":
                count += 1
                point, point_depth = {"lat": attributes.get("lat"), "lon": attributes.get("lon")}, depth
        elif field is None:
            if depth == point_depth + 1 and tag in _POINT_VALUES:
                field = (_POINT_VALUES[tag], depth)
                text.clear()
            elif depth == point_depth + 1 and tag == f"{GPX_NS} extensions":
                extensions_depth = depth
            elif extensions_depth and tag in _EXTENSION_VALUES:
                field = (_EXTENSION_VALUES[tag], depth)
                text.clear()

    def end(_tag):
        nonlocal depth, point, field, extensions_depth
        if point is not None:
            if field is not None and field[1] == depth:
                point.setdefault(field[0], "".join(text).strip())
                field = None
            elif depth == extensions_depth:
                extensions_depth = 0
            elif depth == point_depth:
                finish_point(point)
                point = None
        depth -= 1

    def characters(piece):
        if field is not None:
            text.append(piece)

    def no_dtd(*_args):
        raise _doctype(name)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, characters
    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = no_dtd
    try:
        parser.Parse(data, True)
    except expat.ExpatError as e:
        raise ReaderError(f"The GPS file {name} is broken near line {e.lineno}. Check that it was copied completely, or export the track again.") from None
    except (ValueError, LookupError):                                        # a text encoding that the XML reader does not know
        raise ReaderError(f"The GPS file {name} uses a text encoding that cannot be read. Export the track again.") from None
    for second, other in nowhere.items():
        entry = seconds.get(second)
        if entry is None:
            seconds[second] = other                                          # nothing but 0, 0: the second keeps what the file says
            continue
        if not entry[0]:                                                     # no real position in this second either
            for mine, theirs in zip(entry[:-1], other[:-1]):
                mine.extend(theirs)
        entry[-1] += other[-1]                                               # beside a real position a point at 0, 0 is only counted: no half-way place
    return seconds, zoneless


def _mean(values: list) -> float | None:
    return math.fsum(values) / len(values) if values else None


def _median(values: list) -> float | None:
    if not values:
        return None
    ordered, middle = sorted(values), len(values) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _circular_mean_deg(values: list) -> float | None:
    """The mean direction in degrees (350 and 10 give 0, not 180). A single value is returned as it is."""
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    north = math.fsum(math.cos(math.radians(v)) for v in values) / len(values)
    east = math.fsum(math.sin(math.radians(v)) for v in values) / len(values)
    degrees = math.degrees(math.atan2(east, north)) % 360.0
    return 0.0 if degrees >= 360.0 else degrees                              # a tiny negative angle comes out of % as 360.0


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def _placed(row: dict) -> bool:
    """Does this second have a position? 0, 0 is what a phone writes when it has none."""
    return row["lat"] is not None and not (row["lat"] == 0 and row["lon"] == 0)


def _gps_minutes(seconds: list) -> dict:
    grouped: dict = {}                                                       # minute start -> [(second row, step in metres, moving)]
    previous = None
    for row in seconds:
        step = None
        if previous is not None and _placed(row) and _placed(previous):
            distance = _haversine_m(previous["lat"], previous["lon"], row["lat"], row["lon"])
            if distance / (row["t_s"] - previous["t_s"]) <= MAX_STEP_SPEED_MS:
                step = distance
        if _placed(row):                                  # what stands beside "no position" belongs to no place: it gives the minute nothing
            speed = row["speed_ms"]
            moving = None if speed is None else 1.0 if speed > MOVING_SPEED_MS else 0.0
            grouped.setdefault(row["t_s"] - row["t_s"] % 60, []).append((row, step, moving))
        previous = row
    minutes = {}
    for minute, items in grouped.items():
        def column(key):
            return [row[key] for row, _, _ in items if row[key] is not None]
        steps = [step for _, step, _ in items if step is not None]
        minutes[minute] = {"lat_median": _median(column("lat")), "lon_median": _median(column("lon")),
                           "speed_mean_ms": _mean(column("speed_ms")), "dist_m": math.fsum(steps) if steps else None, "n_fix": len(items),
                           "moving_frac": _mean([m for _, _, m in items if m is not None]), "hacc_max_m": max(column("hacc_m"), default=None),
                           "ele_mean_m": _mean(column("ele_m")), "vacc_max_m": max(column("vacc_m"), default=None),
                           "course_mean_deg": _circular_mean_deg(column("course_deg"))}
    return minutes


def read_gps(gpx_path, offset_s: int = 0) -> GpsData:
    """A GPX 1.1 track, one row per second and one summary per minute. A track without any point gives an empty GpsData (first_s and last_s are None).
    0, 0 is no position: such a point gives values only to a second without a real position, and a second at 0, 0 gives its minute nothing."""
    name = _name(gpx_path)
    raw, zoneless = _parse_gpx(_read_bytes(gpx_path, "GPS file", MAX_GPX_BYTES), name, int(offset_s))
    seconds = []
    for second in sorted(raw):
        lat, lon, ele, speed, course, hacc, vacc, n = raw[second]
        seconds.append({"t_s": second, "lat": _mean(lat), "lon": _mean(lon), "ele_m": _mean(ele), "speed_ms": _mean(speed),
                        "course_deg": _circular_mean_deg(course), "hacc_m": _mean(hacc), "vacc_m": _mean(vacc), "n_raw": n})
    return GpsData(seconds=seconds, minutes=_gps_minutes(seconds), first_s=seconds[0]["t_s"] if seconds else None,
                   last_s=seconds[-1]["t_s"] if seconds else None, zoneless=zoneless)


# ------------------------------------------------------------------------------------------------------------------ wristband
_WRIST_FILE = re.compile(r"_(\d{4}-\d{2}-\d{2})_([a-z\-]+)\.csv$", re.IGNORECASE)
_WRIST_COLUMNS = {"pulse_rate_bpm": "hr_bpm", "temperature_celsius": "skin_temp_c", "step_counts": "steps", "accelerometers_std_g": "acc_std_g",
                  "activity_counts": "activity_counts", "activity_class": "activity_class", "activity_intensity": "intensity", "met": "met",
                  "wearing_detection_percentage": "wear_pct", "eda_scl_usiemens": "eda_scl_us", "prv_rmssd_ms": "prv_rmssd_ms",
                  "respiratory_rate_brpm": "resp_brpm", "counts_x_axis": "actigraphy_x", "counts_y_axis": "actigraphy_y", "counts_z_axis": "actigraphy_z",
                  "vector_magnitude": "actigraphy_vm", "acticounts_x_axis": "acticounts_x", "acticounts_y_axis": "acticounts_y",
                  "acticounts_z_axis": "acticounts_z", "body_position_left": "bodypos_left", "body_position_right": "bodypos_right"}
_WRIST_TEXT = frozenset({"activity_class", "intensity", "bodypos_left", "bodypos_right"})
_WRIST_REASONS = {"pulse-rate": "hr_reason", "accelerometers-std": "state_reason"}       # whose missing_value_reason is kept
_WRIST_VALUES = (*_WRIST_COLUMNS.values(), *_WRIST_REASONS.values())
_MILLISECONDS = re.compile(r"([0-9]{1,15})(?:\.0+)?")
_MIN_MILLISECONDS = 10 ** 11                             # March 1973: a smaller number is a time in seconds or something else
WORN_BREAK_S = 180                                       # worn rows further apart than this start a new worn stretch
HR_WARMUP_MIN = 2
HR_JUMP_BPM = 25
_WHAT_WRIST = "wristband file"


def _left_out(name: str) -> bool:
    return name.startswith(("_", ".", "~$")) or name.lower() in ("thumbs.db", "desktop.ini", ".ds_store")


def _is_link(entry: os.DirEntry) -> bool:
    """A symbolic link or a junction (a folder that points somewhere else)."""
    if entry.is_symlink():
        return True
    tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
    return bool(tag) and tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)


def _wrist_files(source) -> list[str]:
    """The files to read: the list as given, or every file named like a wristband export below a folder, at any depth."""
    if not isinstance(source, (str, bytes, os.PathLike)):
        return [os.fsdecode(os.fspath(p)) for p in source]
    top = os.fsdecode(os.fspath(source))
    _require_local(top, "wristband folder")
    if os.path.isfile(top):
        return [top]
    found, waiting = [], [top]
    while waiting:
        folder = waiting.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if _left_out(entry.name) or _is_link(entry):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        waiting.append(entry.path)
                    elif _WRIST_FILE.search(entry.name):
                        found.append(entry.path)
        except OSError:
            raise ReaderError(f"The wristband folder {_name(folder)} could not be read. Check that it still exists and that you may read it.") from None
    return found


def _wrist_streams(files: list[str]) -> dict:
    """stream name -> file, one file per stream."""
    streams: dict = {}
    for path in sorted(files, key=lambda p: (_name(p).lower(), p)):
        match = _WRIST_FILE.search(_name(path))
        if not match:
            raise ReaderError(f"The file {_name(path)} is not named like a wristband table (its name should end in a date and a data name, for example "
                              "_2000-01-31_pulse-rate.csv).")
        stream = match.group(2).lower()
        if stream in streams:
            raise ReaderError(f"There are two wristband files for the data stream {stream} ({_name(streams[stream])} and {_name(path)}), so it is not clear "
                              "which one counts. Keep only one of them.")
        streams[stream] = path
    return streams


def _add_wrist_file(path: str, stream: str, rows: dict, ids: set) -> None:
    """Add the rows of one stream to `rows` (label second -> values) and the wristband ids in it to `ids`."""
    name = _name(path)
    header, table = _read_table(path, _WHAT_WRIST)
    _require_columns(header, ("timestamp_unix", "participant_full_id"), name, _WHAT_WRIST)
    used = [c for c in header if c in _WRIST_COLUMNS or c in ("timestamp_unix", "participant_full_id", "missing_value_reason")]
    if len(used) != len(set(used)):
        raise ReaderError(f"The {_WHAT_WRIST} {name} has the same column twice, so it is not clear which one counts.")
    minutes = set()
    for line, cells in table:
        record = dict(zip(header, cells))
        match = _MILLISECONDS.fullmatch(record["timestamp_unix"].strip())
        if not match or int(match.group(1)) < _MIN_MILLISECONDS:
            raise ReaderError(f"The {_WHAT_WRIST} {name} has a time in line {line} that is not a whole number of milliseconds. A spreadsheet program may have "
                              "changed the file: download it again and use it as it is.")
        ms = int(match.group(1))
        if ms // 60000 in minutes:
            raise ReaderError(f"The {_WHAT_WRIST} {name} lists the same minute twice (line {line}).")
        minutes.add(ms // 60000)
        wrist_id = record["participant_full_id"].strip()
        if wrist_id:
            ids.add(wrist_id)
            if len(ids) > 1:
                raise ReaderError(f"The wristband files name two different wristband participants (found in {name}). The files of two people may have been "
                                  "mixed in one folder.")
        label = ms // 1000
        row = rows.get(label)
        if row is None:
            row = rows[label] = dict.fromkeys(_WRIST_VALUES)
        for column, key in _WRIST_COLUMNS.items():
            if column not in record:
                continue
            value = (record[column].strip() or None) if key in _WRIST_TEXT else _number(record[column], name, _WHAT_WRIST, line, column)
            if value is not None and row[key] is None:
                row[key] = value
        if stream in _WRIST_REASONS:
            row[_WRIST_REASONS[stream]] = record.get("missing_value_reason", "").strip() or None


def _derive_wrist(rows: dict) -> None:
    """Add label_s, worn, min_worn, hr_flag and hr_clean to every row."""
    stretch_start = last_worn = previous = None
    for label in sorted(rows):
        row = rows[label]
        worn = row["wear_pct"] == 100
        min_worn = None
        if worn:
            if last_worn is None or label - last_worn > WORN_BREAK_S:
                stretch_start = label
            last_worn = label
            min_worn = (label - stretch_start) / 60
        hr, steps = row["hr_bpm"], row["steps"]
        flags = []
        if hr is None:
            flags.append("missing:" + (row["hr_reason"] or "unknown"))
        else:
            if min_worn is not None and min_worn < HR_WARMUP_MIN:
                flags.append("warmup")
            if previous is not None and label - previous[0] == 60 and previous[1] is not None and abs(hr - previous[1]) >= HR_JUMP_BPM:
                flags.append("jump")
            if hr < 75 and steps is not None and steps >= 90:
                flags.append("check:low_hr_walking")
            if hr >= 120 and steps == 0:
                flags.append("check:high_hr_rest")
        dropped = hr is None or "warmup" in flags or "check:low_hr_walking" in flags
        row.update(label_s=label, worn=int(worn), min_worn=min_worn, hr_flag=";".join(flags), hr_clean=None if dropped else hr)
        previous = (label, hr)


def read_wrist(folder_or_files, label_offset_s: int, offset_s: int = 0) -> WristData:
    """The wristband tables of one participant (a folder, or the list of its files), joined on their time stamps. A minute is filed under
    label + label_offset_s + offset_s; `label_s` in its values stays the time stamp of the file. No files at all gives an empty WristData."""
    streams = _wrist_streams(_wrist_files(folder_or_files))
    rows: dict = {}
    ids: set = set()
    for stream in sorted(streams):
        _add_wrist_file(streams[stream], stream, rows, ids)
    _derive_wrist(rows)
    shift = int(label_offset_s) + int(offset_s)
    return WristData(wrist_id=next(iter(ids), ""), minutes={label + shift: rows[label] for label in sorted(rows)}, streams=set(streams))


# ------------------------------------------------------------------------------------------------------------------ air sensor
_AIR_COLUMNS = {"AQS": "aqs", "PM1.0": "pm1", "PM2.5": "pm25", "PM10": "pm10", "Temperature": "temp_c", "Humidity": "rh_pct", "Pressure": "pressure_hpa",
                "TVOC Index": "tvoc_index", "TVOC": "tvoc_ppm", "NOx Index": "nox_index", "Latitude": "lat", "Longitude": "lon", "Altitude": "alt_m",
                "Position Error": "pos_err_m", "Battery": "battery_pct", "Charging": "charging", "Motion": "motion", "Phone GPS": "phone_gps",
                "Status Flags": "status_flags"}
_AIR_VALUES = ("co2_ppm", *_AIR_COLUMNS.values())
_AIR_REQUIRED = {"aqs": "AQS", "pm25": "PM2.5", "temp_c": "Temperature", "co2_ppm": "CO2", "charging": "Charging", "status_flags": "Status Flags"}
_AIR_BITS = (("f_motion", 12), ("f_pm_on", 13), ("f_charging", 14), ("f_recently_charged", 15))
_PARENTHESIS = re.compile(r"\s*\(.*\)\s*$")
_HEADER_OFFSET = re.compile(r"UTC([+-])([0-9]{2}):([0-9]{2})")
_AIR_TIMES = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")
_EPOCH = dt.datetime(1970, 1, 1)
_WHAT_AIR = "air sensor file"


def _air_header(header: list[str], name: str) -> tuple[list[str], int]:
    """(the value name of every column, the stated difference of the file's clock from UTC in seconds)."""
    targets, stated = [], None
    for cell in header:
        key = _PARENTHESIS.sub("", cell).strip()
        if key.startswith("Date"):
            target = "date_local_raw"
            match = _HEADER_OFFSET.search(cell)
            if match:
                stated = (int(match.group(2)) * 3600 + int(match.group(3)) * 60) * (-1 if match.group(1) == "-" else 1)
        elif key.startswith("CO"):
            target = "co2_ppm"
        else:
            target = _AIR_COLUMNS.get(key)
        if target is None:
            raise ReaderError(f"The {_WHAT_AIR} {name} has a column that is not known: {cell[:60]!r}. It may come from another version of the sensor's app.")
        if target in targets:
            raise ReaderError(f"The {_WHAT_AIR} {name} has two columns for the same value ({cell[:60]!r}).")
        targets.append(target)
    if "date_local_raw" not in targets:
        raise ReaderError(f"The {_WHAT_AIR} {name} has no date column. Check that it is the right file.")
    if stated is None:
        raise ReaderError(f"The {_WHAT_AIR} {name} does not say in the heading of its date column how its clock relates to world time (UTC). The heading "
                          "should look like Date (UTC+02:00).")
    missing = [label for target, label in _AIR_REQUIRED.items() if target not in targets]
    if missing:
        raise ReaderError(f"The {_WHAT_AIR} {name} has no column {', '.join(missing)}. Check that it is the right file and that its heading line was not changed.")
    return targets, stated


def _wall_seconds(text: str, name: str, line: int) -> int:
    """The clock time of a row, read as if it were UTC."""
    for pattern in _AIR_TIMES:
        try:
            moment = dt.datetime.strptime(text, pattern)
        except ValueError:
            continue
        return (moment - _EPOCH) // dt.timedelta(seconds=1)
    raise ReaderError(f"The {_WHAT_AIR} {name} has a date and time that cannot be read in line {line} (expected like 2000-01-31 14:05:00).")


def _valid_offsets(wall: int, tz: str) -> list[int]:
    """The differences from UTC (seconds) that the local clock time `wall` can have in zone `tz`: none (the clocks jumped over it), one, or two (the
    hour that happens twice); the larger one, which is the earlier instant, comes first."""
    candidates = {timeutil.utc_offset_s((wall - 86400) * NS, tz), timeutil.utc_offset_s((wall + 86400) * NS, tz)}
    return sorted((o for o in candidates if timeutil.utc_offset_s((wall - o) * NS, tz) == o), reverse=True)


def _utc_times(walls: list[int], lines: list[int], tz: str, stated: int, name: str) -> list[int]:
    """The instants of the local clock times, in file order. In the hour that happens twice, one backward jump of the clock separates the first run from the
    second; without a jump the difference stated in the heading chooses."""
    jumps = [i for i in range(1, len(walls)) if walls[i] < walls[i - 1]]
    times, offsets = [], []
    for i, wall in enumerate(walls):
        valid = _valid_offsets(wall, tz)
        if not valid:
            raise ReaderError(f"The {_WHAT_AIR} {name} has a time in line {lines[i]} that did not exist in the time zone {tz}: the clocks jumped over it when "
                              "summer time began. Check the time zone setting.")
        if len(valid) == 1:
            offset = valid[0]
        elif len(jumps) == 1:
            offset = valid[0] if i < jumps[0] else valid[1]
        elif jumps:
            raise ReaderError(f"The {_WHAT_AIR} {name} goes back in time more than once, so the hour that happens twice when summer time ends cannot be sorted out.")
        elif stated in valid:
            offset = stated
        else:
            raise ReaderError(f"The {_WHAT_AIR} {name} has times in the hour that happens twice when summer time ends, and its date heading fits neither of the "
                              "two. Check the time zone setting.")
        offsets.append(offset)
        times.append(wall - offset)
    for i in range(1, len(times)):
        if times[i] <= times[i - 1]:
            raise ReaderError(f"The {_WHAT_AIR} {name} has a time in line {lines[i]} that is not later than the one before it. Each time may appear only once, "
                              "oldest first.")
    if stated not in (offsets[0], offsets[-1]):
        raise ReaderError(f"The date heading of the {_WHAT_AIR} {name} does not fit the time zone {tz} on the days in the file. Check the time zone setting.")
    return times


def read_air(csv_path, tz: str, warmup_min: int, offset_s: int = 0) -> AirData:
    """The air-sensor table: one row per line of the file, its local clock time (zone `tz`) turned into UTC, plus the placeholder, status, validity and
    warm-up flags. A temperature is flagged as warming up for the first `warmup_min` rows of every stretch of valid minutes."""
    name = _name(csv_path)
    try:
        timeutil.validate_tz(tz)
    except timeutil.TimeZoneError as e:
        raise ReaderError(f"The {_WHAT_AIR} {name} cannot be placed in time. {e}") from None
    header, table = _read_table(csv_path, _WHAT_AIR)
    targets, stated = _air_header(header, name)
    if not table:
        raise ReaderError(f"The {_WHAT_AIR} {name} has a heading but no rows.")
    rows, walls, lines = [], [], []
    for line, cells in table:
        row = {"row_start_s": 0, "date_local_raw": "", "is_placeholder": 0, **dict.fromkeys(_AIR_VALUES)}
        for column, target, cell in zip(header, targets, cells):
            if target == "date_local_raw":
                row[target] = cell.strip()
            elif target == "charging":
                row[target] = cell.strip()
            elif target in ("motion", "phone_gps"):
                row[target] = cell.strip() or None
            elif target == "status_flags":
                row[target] = _whole(cell, name, _WHAT_AIR, line, column)
            else:
                row[target] = _number(cell, name, _WHAT_AIR, line, column)
        walls.append(_wall_seconds(row["date_local_raw"], name, line))
        lines.append(line)
        rows.append(row)
    times = _utc_times(walls, lines, tz, stated, name)
    previous_time = None
    stretch = 0                                                              # how many valid rows the current stretch holds so far
    for row, time_s in zip(rows, times):
        empty = row["pm25"] is None and row["temp_c"] is None and row["co2_ppm"] is None
        row["is_placeholder"] = int(empty and row["aqs"] == 100)
        flags = row["status_flags"]
        for key, bit in _AIR_BITS:
            row[key] = None if flags is None else (flags >> bit) & 1
        valid = row["temp_c"] is not None and row["charging"] not in ("yes", "cd") and not row["is_placeholder"]
        if previous_time is None or time_s - previous_time != 60:
            stretch = 0
        row["valid"] = int(valid)
        row["min_valid"] = stretch if valid else None
        row["warmup"] = int(stretch < warmup_min) if valid else None
        stretch = stretch + 1 if valid else 0
        row["row_start_s"] = time_s + int(offset_s)
        previous_time = time_s
    return AirData(rows=rows)


# ------------------------------------------------------------------------------------------------------------------ weather station
_WEATHER_COLUMNS = (("tl", "tl_c"), ("tl_flag", "tl_flag"), ("rf", "rf_pct"), ("cglo", "cglo_wm2"), ("so", "so_s"), ("ffam", "ffam_ms"), ("ff", "ff_ms"),
                    ("p", "p_hpa"))
_NO_SECONDS = re.compile(r"^(\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2})(?=[Zz+-]|$)")      # station exports write 2000-01-31T14:10+00:00
_WHAT_WEATHER = "weather file"


def _add_weather_file(path, stations: dict) -> None:
    name = _name(path)
    header, table = _read_table(path, _WHAT_WEATHER)
    _require_columns(header, ("time", "station", "tl"), name, _WHAT_WEATHER)
    temperatures = 0
    for line, cells in table:
        record = dict(zip(header, cells))
        try:
            label = timeutil.iso_to_ns(_NO_SECONDS.sub(r"\1:00", record["time"].strip())) // NS
        except (ValueError, OverflowError):
            raise ReaderError(f"The {_WHAT_WEATHER} {name} has a time in line {line} that cannot be read (expected like 2000-01-31T14:10+00:00).") from None
        station = _whole(record["station"], name, _WHAT_WEATHER, line, "station")
        if station is None:
            raise ReaderError(f"The {_WHAT_WEATHER} {name} has no station number in line {line}.")
        values = {}
        for column, key in _WEATHER_COLUMNS:
            read = _whole if key == "tl_flag" else _number
            values[key] = read(record.get(column, ""), name, _WHAT_WEATHER, line, column)
        temperatures += values["tl_c"] is not None
        stations.setdefault(station, {}).setdefault(label, values)           # a repeated station and time keeps the first
    if not temperatures:
        raise ReaderError(f"The {_WHAT_WEATHER} {name} holds no air temperature at all, so it cannot be used.")


def read_weather(paths) -> WeatherData:
    """The 10-minute values of one or several station exports (one path, or a list of paths in the order of preference)."""
    if isinstance(paths, (str, bytes, os.PathLike)):
        paths = [paths]
    stations: dict = {}
    for path in paths:
        _add_weather_file(path, stations)
    return WeatherData(stations={s: dict(sorted(stations[s].items())) for s in sorted(stations)})
