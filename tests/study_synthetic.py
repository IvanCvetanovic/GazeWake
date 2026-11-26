"""A made-up study folder for the tests of the study import: several days and participants, and options that break it. Everything is generated while the test
runs, in a folder the test gives; nothing here comes from a real study (the days lie in 2031, the place is the made-up one of synthetic.py).

    built = build_study(folder)                                          the good study: 2 days, 3 participants, every source present
    built = build_study(folder, [Day("310304", [Person("P01", eye_shift_s=7200)])])
    truth = built.person("P01")                                          what was written, for assertions (instants in whole seconds since 1970 UTC)
    before = snapshot(folder); ...; assert snapshot(folder) == before    nothing was written

THE GOOD STUDY
    <folder>/Study_Data/310304/P01/Eyetracker/*.zip             a small zip with info.json only (all the study scan reads); full_zip=True: a real made-up export
                              /GPS/*.gpx                        one point each second of the walk
                              /Empatica/2031-03-04/digital_biomarkers/<id>_2031-03-04_<data name>.csv     from 30 minutes before the walk to 30 after
                    /Atmotube/day.csv                           06:00 to 18:00 local; during a walk the sensor is where the walker is, else some kilometres away
    <folder>/_gazewake/weather/stations.csv                     10-minute values for the whole of every day
Walks: P01 10:00 and P02 13:30 on 4 March 2031, P03 09:00 on 5 March 2031, 14 minutes each. The eye recording starts 30 s after the walk and ends 30 s before it.

BREAKING IT (all times local, all shifts in seconds, + = the device wrote times that are that much LATER than the true ones)
    Person: eye_shift_s, gps_shift_s, wrist_shift_s     a device whose clock is wrong
            wrist="not_worn" | "no_heart" | "none"      a band that was not worn (no heart rate, wearing 0) / worn but without heart rate / no files
            gps_gaps=((from, to), ...)                  no position from second `from` to second `to` of the walk
            eye=False, gps=False                        no file
            two_zips=True, two_gpx=True, two_streams=True     two files where one is expected
            folder="p5", eye_folder="Eye_Tracker" ...   other names (None: the files lie directly in the participant folder)
    Day:    air="ok" | None, air_clock_error_s, air_positions=False, air_without=(("09:50", "10:20"),) (rows left out), two_air=True, air_folder
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _folder in (str(ROOT), str(ROOT / "tests")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import synthetic  # noqa: E402
from gazewake import timeutil  # noqa: E402

NS = 1_000_000_000
TZ = "Europe/Vienna"                                         # the default of the study settings
DAY1, DAY2 = "310304", "310305"                              # 4 and 5 March 2031 (winter time: one hour ahead of UTC)
DATA_NAME = "Study_Data"
AWAY_NORTH_DEG = 0.05                                        # about 5.5 km: where the air sensor stands when nobody walks
STATION = 99999
AIR_HEADER = ("Date (UTC{offset}),AQS,PM1.0 (ug/m3),PM2.5 (ug/m3),PM10 (ug/m3),Temperature (C),Humidity (%),Pressure (hPa),CO2 (ppm),TVOC Index,TVOC (ppm),"
              "NOx Index,Latitude,Longitude,Altitude (m),Position Error (m),Battery (%),Charging,Motion,Phone GPS,Status Flags")
WRIST_STREAMS = (("pulse-rate", "pulse_rate_bpm"), ("wearing-detection", "wearing_detection_percentage"), ("step-counts", "step_counts"))


@dataclass
class Person:
    folder: str = "P01"
    start: str = "10:00"                                     # the true local start of the walk
    walk_min: int = 14
    eye: bool = True
    gps: bool = True
    wrist: str = "ok"                                        # "ok", "not_worn", "no_heart", "none"
    eye_shift_s: int = 0
    gps_shift_s: int = 0
    wrist_shift_s: int = 0
    eye_lead_s: int = 30
    gps_gaps: tuple = ()
    gps_step_s: float = 1.0
    wrist_pad_min: int = 30
    eye_folder: str | None = "Eyetracker"
    gps_folder: str | None = "GPS"
    wrist_folder: str | None = "Empatica"
    recording_id: str | None = None                          # None: one of its own; "": none in info.json
    wrist_id: str | None = None                              # None: one of its own; "": empty cells
    two_zips: bool = False
    two_gpx: bool = False
    two_streams: bool = False


@dataclass
class Day:
    folder: str = DAY1
    people: list = field(default_factory=list)
    air: str | None = "ok"
    air_folder: str | None = "Atmotube"                      # None: the file lies directly in the day folder
    air_hours: tuple = ("06:00", "18:00")
    air_clock_error_s: int = 0
    air_positions: bool = True
    air_without: tuple = ()
    two_air: bool = False


@dataclass
class Truth:
    """What was written for one participant folder."""
    pid: str
    day: str                                                 # "YYYY-MM-DD"
    folder: Path
    start_s: int                                             # the true start of the walk
    end_s: int                                               # the true last second of the walk + 1
    zip_path: Path | None = None
    gpx_path: Path | None = None
    eye: tuple | None = None                                 # (start, end) as written (with the shift)
    wrist: tuple | None = None                               # (first minute start, end of the last) as the reader will file them
    wrist_files: list = field(default_factory=list)
    points: list = field(default_factory=list)               # the true positions: dicts of synthetic.gpx_points


@dataclass
class Built:
    root: Path
    data: Path
    people: dict = field(default_factory=dict)               # (day "YYYY-MM-DD", folder name) -> Truth
    air: dict = field(default_factory=dict)                  # day -> Path
    weather: Path | None = None

    def person(self, folder: str, day: str | None = None) -> Truth:
        found = [t for (d, name), t in self.people.items() if name == folder and (day is None or d == day)]
        if len(found) != 1:
            raise KeyError(f"{len(found)} folders named {folder}")
        return found[0]


def good_days() -> list:
    return [Day(DAY1, [Person("P01", "10:00"), Person("P02", "13:30")]), Day(DAY2, [Person("P03", "09:00")])]


def iso_day(folder: str) -> str:
    return f"20{folder[:2]}-{folder[2:4]}-{folder[4:]}"


def local_s(day: str, clock: str, tz: str = TZ) -> int:
    """The instant of a local clock time "HH:MM" or "HH:MM:SS" on "YYYY-MM-DD" (the made-up days have no change of the clocks)."""
    parts = [int(x) for x in clock.split(":")] + [0]
    date = dt.date.fromisoformat(day)
    wall = (date.toordinal() - dt.date(1970, 1, 1).toordinal()) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]
    return wall - timeutil.utc_offset_s((wall - 3600) * NS, tz)


def utc_text(t: int) -> str:
    return timeutil.ns_to_iso(t * NS, precision="s")


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def eye_zip(path: Path, recording_id: str, start_ns: int, duration_ns: int) -> Path:
    """The smallest thing the study scan accepts as an export: a zip with info.json (and one more member that must stay unread)."""
    info = {"start_time": start_ns, "duration": duration_ns}
    if recording_id:
        info["recording_id"] = recording_id
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("recording/info.json", json.dumps(info))
        zf.writestr("recording/events.csv", "recording id,timestamp [ns],name,type\n")
    return _write(path, buffer.getvalue())


def gpx_text(points: list, shift_s: int = 0) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<gpx version="1.1" creator="Synthetic phone app" xmlns="http://www.topografix.com/GPX/1/1">',
             "  <trk><trkseg>"]
    for p in points:
        lines.append(f'    <trkpt lat="{p["lat"]}" lon="{p["lon"]}"><ele>{p["ele"]}</ele><time>{utc_text(p["t_ns"] // NS + shift_s)}</time><extensions>'
                     f'<speed>{p["speed"]}</speed><course>{p["course"]}</course><hAcc>{p["hacc"]}</hAcc><vAcc>{p["vacc"]}</vAcc></extensions></trkpt>')
    return "\n".join(lines + ["  </trkseg></trk>", "</gpx>", ""])


def wrist_csv(column: str, wrist_id: str, rows: list) -> str:
    """rows: [(label second, value or "", reason)]."""
    lines = [f"timestamp_unix,timestamp_iso,participant_full_id,{column},missing_value_reason"]
    lines += [f"{label * 1000},{utc_text(label)},{wrist_id},{value},{reason}" for label, value, reason in rows]
    return "\n".join(lines) + "\n"


def _wrist_files(person: Person, truth: Truth, folder: Path) -> None:
    wrist_id = f"synthetic-band-{truth.day}-{person.folder}" if person.wrist_id is None else person.wrist_id
    first = truth.start_s - truth.start_s % 60 - person.wrist_pad_min * 60 + person.wrist_shift_s
    last = truth.end_s - truth.end_s % 60 + person.wrist_pad_min * 60 + person.wrist_shift_s
    minutes = list(range(first, last + 60, 60))
    truth.wrist = (first, last + 60)
    for stream, column in WRIST_STREAMS:
        rows = []
        for i, minute in enumerate(minutes):
            value, reason = {"pulse-rate": 80 + i % 7, "wearing-detection": 100, "step-counts": 40}[stream], ""
            if person.wrist == "not_worn":
                value, reason = (0, "") if stream == "wearing-detection" else ("", "device_not_worn_correctly")
            elif person.wrist == "no_heart" and stream == "pulse-rate":
                value, reason = "", "low_signal_quality"
            rows.append((minute + 60, value, reason))                        # a row is stamped with the END of its minute
        name = f"{wrist_id or 'nobody'}_{truth.day}_{stream}.csv"
        place = folder if person.wrist_folder is None else folder / truth.day / "digital_biomarkers"      # without a folder: directly beside the others
        truth.wrist_files.append(_write(place / name, wrist_csv(column, wrist_id, rows)))
    if person.two_streams:
        _write(folder / f"copy_{truth.day}_pulse-rate.csv", truth.wrist_files[0].read_bytes())


def _build_person(day: Day, person: Person, day_folder: Path, seed: int, full_zip: bool) -> Truth:
    date = iso_day(day.folder)
    start = local_s(date, person.start)
    folder = day_folder / person.folder
    folder.mkdir(parents=True, exist_ok=True)
    points = synthetic.gpx_points(start_ns=start * NS, seconds=person.walk_min * 60, step_s=person.gps_step_s, seed=seed)
    truth = Truth(person.folder, date, folder, start, points[-1]["t_ns"] // NS + 1, points=points)
    stem = f"{day.folder}_{person.folder}"

    def place(name: str | None) -> Path:
        return folder if name is None else folder / name

    if person.eye:
        eye_start = start + person.eye_lead_s + person.eye_shift_s
        length = person.walk_min * 60 - 2 * person.eye_lead_s
        truth.eye = (eye_start, eye_start + length)
        recording_id = f"synthetic-recording-{stem}" if person.recording_id is None else person.recording_id
        truth.zip_path = place(person.eye_folder) / f"export_{stem}.zip"
        if full_zip:
            truth.zip_path.parent.mkdir(parents=True, exist_ok=True)
            synthetic.build_export_zip(truth.zip_path, seconds=length, fps=5.0, start_ns=eye_start * NS, seed=seed, deflate=False)
        else:
            eye_zip(truth.zip_path, recording_id, eye_start * NS, length * NS)
        if person.two_zips:
            eye_zip(truth.zip_path.with_name(f"second_{stem}.zip"), recording_id + "-2", eye_start * NS, length * NS)
    if person.gps:
        kept = [p for p in points if not any(a <= p["t_ns"] // NS - start < b for a, b in person.gps_gaps)]
        truth.gpx_path = _write(place(person.gps_folder) / f"walk_{stem}.gpx", gpx_text(kept, person.gps_shift_s))
        if person.two_gpx:
            _write(truth.gpx_path.with_name(f"second_{stem}.gpx"), gpx_text(kept, person.gps_shift_s))
    if person.wrist != "none":
        _wrist_files(person, truth, place(person.wrist_folder))
    return truth


def air_csv(day: Day, walks: list) -> str:
    """The air sensor's table of a day. `walks` are the Truth records of the day: while one walks, the sensor is with that walker."""
    date = iso_day(day.folder)
    where = {}
    for truth in walks:
        for p in truth.points:
            where.setdefault(p["t_ns"] // NS, (p["lat"], p["lon"]))
    away = (round(synthetic.LAT0 + AWAY_NORTH_DEG, 7), synthetic.LON0)
    left_out = [(local_s(date, a), local_s(date, b)) for a, b in day.air_without]
    offset = timeutil.utc_offset_s(local_s(date, "12:00") * NS, TZ)
    lines = [AIR_HEADER.format(offset=f"+{offset // 3600:02d}:00")]
    for t in range(local_s(date, day.air_hours[0]), local_s(date, day.air_hours[1]), 60):
        if any(a <= t < b for a, b in left_out):
            continue
        written = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=t + offset + day.air_clock_error_s)
        lat, lon = where.get(t, away) if day.air_positions else ("", "")
        lines.append(f"{written:%Y-%m-%d %H:%M:%S},90,3,5,7,8.5,60,980,450,100,0.1,1,{lat},{lon},410,5,80,no,yes,yes,0")
    return "\n".join(lines) + "\n"


def weather_csv(days: list, station: int = STATION) -> str:
    """10-minute station values for the whole of every day (folder names)."""
    lines = ["time,station,tl,tl_flag,rf,cglo,so,ffam,ff,p"]
    for folder in days:
        date = iso_day(folder)
        for t in range(local_s(date, "00:00"), local_s(date, "00:00") + 86400, 600):
            lines.append(f"{timeutil.ns_to_iso(t * NS, precision='s')[:16]}+00:00,{station},7.5,12,55,120,300,1.5,2.5,975")
    return "\n".join(lines) + "\n"


def build_study(root, days: list | None = None, *, data_folder: str = DATA_NAME, weather: bool = True, settings: dict | None = None,
                full_zip: bool = False) -> Built:
    """Write a study below `root` (an empty folder of the test) and say what was written. `data_folder`: where the day folders go below root ("" = root)."""
    root = Path(root)
    data = root / data_folder if data_folder else root
    data.mkdir(parents=True, exist_ok=True)
    days = good_days() if days is None else days
    built = Built(root, data)
    seed = 0
    for day in days:
        date, day_folder = iso_day(day.folder), data / day.folder
        day_folder.mkdir(exist_ok=True)
        walks = []
        for person in day.people:
            seed += 1
            truth = _build_person(day, person, day_folder, seed, full_zip)
            built.people[(date, person.folder)] = truth
            walks.append(truth)
        if day.air is not None:
            place = day_folder if day.air_folder is None else day_folder / day.air_folder
            built.air[date] = _write(place / f"air_{day.folder}.csv", air_csv(day, walks))
            if day.two_air:
                _write(place / f"air_{day.folder}_again.csv", air_csv(day, walks))
    if weather:
        built.weather = _write(root / "_gazewake" / "weather" / "stations.csv", weather_csv([d.folder for d in days]))
    if settings is not None:
        _write(root / "_gazewake" / "settings.json", json.dumps(settings))
    return built


def snapshot(root) -> dict:
    """Every file and folder below `root` (links are not followed): relative path -> (kind, size, time of last change, hash of the content)."""
    found = {}
    waiting = [str(root)]
    found["."] = ("folder", 0, os.stat(root).st_mtime_ns, "")
    while waiting:
        folder = waiting.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                info = os.lstat(entry.path)
                name = os.path.relpath(entry.path, root)
                if entry.is_symlink() or getattr(info, "st_reparse_tag", 0):
                    found[name] = ("link", 0, info.st_mtime_ns, "")
                elif entry.is_dir(follow_symlinks=False):
                    found[name] = ("folder", 0, info.st_mtime_ns, "")
                    waiting.append(entry.path)
                else:
                    with open(entry.path, "rb") as f:
                        digest = hashlib.sha256(f.read()).hexdigest()
                    found[name] = ("file", info.st_size, info.st_mtime_ns, digest)
    return found
