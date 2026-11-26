"""The combined table of a study: one row for every participant and every minute, from a few minutes before the walk to as many after it, with the columns of
the study database's analysis_minute table in its order. Everything is read through study_readers and study_eye. No Qt, standard library only.

    COLUMNS                                             the 90 study_model.Column of the table
    build_table(info, progress=None, cancelled=None)    -> study_model.StudyTable

`info` is what study_scan.scan_study found. `progress(fraction 0..1, sentence)` is told how far the work is; `cancelled()` is asked between files (and often
while an eye-tracker export is read) and, when it answers True, study_scan.StudyCancelled is raised. Nothing is written anywhere.

THE RULES IN SHORT
    who         every participant with one GPS file that can be read and gives a walk; of a number used twice only the first. A note says who is left out.
    times       the corrections in force (info.corrections) move the GPS, wristband and air-sensor times; the eye tracker is never moved
    minutes     named by their start; one row for every minute from pad_min minutes before the first minute of the walk to pad_min after its last one
    a source    gives a minute the values of its row of that minute (the first one in time order when there are two). Nothing is made up or filled in:
                a missing value is None. A source whose files cannot be read gives a note and empty columns, and the participant stays in the table.
    weather     one station for the whole table; a 10-minute value carries a label time T. Temperature, humidity and pressure come from T = the start of the
                ten minutes that hold the minute; radiation, sunshine and wind from the label ten minutes later
    eye         only for a minute with at least one second of gaze; blinks, fixations, saccades and events count in the minute in which they start
"""
from __future__ import annotations

import functools
import math
import os

from gazewake import timeutil

from . import study_checks as checks
from . import study_eye, study_readers
from .study_model import CORRECTABLE, Column, ReaderError, StudyError, StudyInfo, StudyTable, TableParticipant, offsets_for
from .study_scan import StudyCancelled

__all__ = ["COLUMNS", "build_table"]

NS = 1_000_000_000
MAX_PAD_MIN = 1440                                       # more context than a day around a walk is a mistake in the settings
MAX_WALK_S = 2 * 86400                                   # a longer "walk" comes from one wrong time stamp in a track; its minutes are not written out
MAX_TIME_S = study_readers.MAX_START_NS // NS            # 1 January 2100
NO_WRIST_ROW = "missing:no_empatica_row"
_LARGEST_INT = 2 ** 63 - 1                               # the largest whole number that the study database can hold

# ------------------------------------------------------------------------------------------------------------------ the columns
# The first part of a description, up to its first comma, is the name of the track on screen: short, and different from the others of the same device.
COLUMNS = tuple(Column(*entry) for entry in (
    ("participant", "text", "", "Participant number, as on the participant folder"),
    ("date", "text", "", "Day of the walk, written as year-month-day"),
    ("time_local", "text", "local", "Local time of the minute, the clock time at its start with the difference from world time"),
    ("time_utc", "text", "UTC", "World time of the minute, its start in UTC"),
    ("phase", "text", "", "Part of the recording, pre before the walk, walk during it and post after it"),
    ("walk_min", "int", "min", "Minute of the walk, 0 for its first minute and below 0 before it"),
    ("gps_lat", "real", "deg", "Latitude of the walker, the middle value of the phone positions in the minute"),
    ("gps_lon", "real", "deg", "Longitude of the walker, the middle value of the phone positions in the minute"),
    ("gps_speed_ms", "real", "m/s", "Walking speed, the average of the speeds that the phone reported in the minute"),
    ("gps_dist_m", "real", "m", "Distance walked in the minute, the sum of the steps between positions without jumps faster than 4 metres per second"),
    ("gps_cum_dist_m", "real", "m", "Distance walked so far, the running sum of the minute distances up to and including this minute"),
    ("gps_n_fix", "int", "", "Seconds with a position, the number of seconds of the minute for which the phone gave a position"),
    ("gps_moving_frac", "real", "", "Share of time moving, of the seconds with a speed those faster than 0.5 metres per second, from 0 to 1"),
    ("gps_hacc_m", "real", "m", "Worst horizontal accuracy, the largest position uncertainty that the phone reported in the minute"),
    ("emp_hr_bpm", "real", "bpm", "Heart rate, as the wristband reports it"),
    ("emp_hr_clean", "real", "bpm", "Heart rate after screening, left empty just after the band was put on and when implausibly low for walking"),
    ("emp_hr_flag", "text", "", "Heart rate warnings, short codes separated by semicolons, empty when there is no concern"),
    ("emp_steps", "real", "steps/min", "Steps, counted by the wristband in the minute"),
    ("emp_acc_std_g", "real", "g", "Variation of wrist movement, how much the acceleration at the wrist varied in the minute"),
    ("emp_met", "real", "MET", "Energy use, the wristband's estimate in multiples of the energy used at rest"),
    ("emp_activity_class", "text", "", "Activity type, the wristband's guess such as still or walking"),
    ("emp_skin_temp_c", "real", "degC", "Skin temperature at the wrist, the temperature of the skin and not of the air"),
    ("emp_wear_pct", "real", "%", "Share of the minute worn, how much of the minute the band was on the wrist"),
    ("emp_min_worn", "real", "min", "Minutes since the band was put on, counted from the start of the current stretch of wearing"),
    ("atmo_temp_c", "real", "degC", "Air temperature at the air sensor, it can be raised by sun, body heat or a recent start of the sensor"),
    ("atmo_rh_pct", "real", "%", "Humidity at the air sensor, the relative humidity of the air"),
    ("atmo_pm1", "real", "ug/m3", "Fine dust PM1.0, particles smaller than 1 micrometre"),
    ("atmo_pm25", "real", "ug/m3", "Fine dust PM2.5, particles smaller than 2.5 micrometres"),
    ("atmo_pm10", "real", "ug/m3", "Dust PM10, particles smaller than 10 micrometres"),
    ("atmo_co2_ppm", "real", "ppm", "Carbon dioxide, its concentration at the air sensor"),
    ("atmo_tvoc_index", "real", "index", "Organic gases index, the sensor's own scale for volatile organic compounds"),
    ("atmo_pressure_hpa", "real", "hPa", "Air pressure at the air sensor, as the sensor measured it"),
    ("atmo_warmup", "int", "", "Air sensor warming up, 1 for the first minutes after it starts to report, a hint only"),
    ("atmo_min_valid", "real", "min", "Minutes of unbroken readings, counted from the start of the current stretch of valid readings"),
    ("atmo_motion", "int", "", "Air sensor in motion, 1 when its status code says that it was moving"),
    ("ref_tl_c", "real", "degC", "Station air temperature, the reading stamped at the start of the ten minutes that hold this minute"),
    ("ref_cglo_wm2", "real", "W/m2", "Station sun radiation, the global radiation of the ten minutes that hold this minute, stamped at their end"),
    ("ref_so_s", "real", "s", "Station sunshine time, seconds of sunshine in the ten minutes that hold this minute, stamped at their end"),
    ("ref_ffam_ms", "real", "m/s", "Station mean wind speed, the average over the ten minutes that hold this minute, stamped at their end"),
    ("neon_n_seconds", "int", "", "Seconds of eye data, the number of seconds of the minute that have gaze samples"),
    ("neon_n_worn_samples", "int", "", "Gaze samples while worn, the number taken in the minute while the glasses were on the head"),
    ("neon_pupil_left_mm", "real", "mm", "Left pupil diameter, the average over the time in which the glasses were worn"),
    ("neon_pupil_right_mm", "real", "mm", "Right pupil diameter, the average over the time in which the glasses were worn"),
    ("neon_n_blinks", "int", "", "Blinks, the number that started in the minute"),
    ("neon_n_fixations", "int", "", "Fixations, the number of times the eyes came to rest, counted in the minute in which each began"),
    ("neon_fixation_mean_ms", "real", "ms", "Average fixation length, over the fixations that started in the minute"),
    ("gps_ele_mean_m", "real", "m", "Height above sea level, the average height that the phone reported in the minute"),
    ("gps_vacc_max_m", "real", "m", "Worst vertical accuracy, the largest height uncertainty that the phone reported in the minute"),
    ("gps_course_mean_deg", "real", "deg", "Walking direction, the average direction in degrees clockwise from north"),
    ("emp_hr_reason", "text", "", "Why heart rate is missing, the reason that the wristband gave"),
    ("emp_state_reason", "text", "", "Why movement data are missing, the reason that the wristband gave for its acceleration values"),
    ("emp_activity_counts", "real", "counts", "Activity counts, the wristband's measure of how much the wrist moved"),
    ("emp_intensity", "text", "", "Activity intensity, the wristband's class from resting to vigorous"),
    ("emp_eda_scl_us", "real", "uS", "Skin conductance level, the slowly changing electrical conductance of the skin"),
    ("emp_prv_rmssd_ms", "real", "ms", "Pulse rate variability, the variation of the time between successive beats, often empty while moving"),
    ("emp_resp_brpm", "real", "breaths/min", "Breathing rate, estimated by the wristband and often empty while moving"),
    ("emp_actigraphy_x", "real", "counts", "Actigraphy counts x axis, movement along the first axis of the wristband"),
    ("emp_actigraphy_y", "real", "counts", "Actigraphy counts y axis, movement along the second axis of the wristband"),
    ("emp_actigraphy_z", "real", "counts", "Actigraphy counts z axis, movement along the third axis of the wristband"),
    ("emp_actigraphy_vm", "real", "counts", "Actigraphy counts all axes, the combined size of the movement of the three axes"),
    ("emp_acticounts_x", "real", "counts", "Acticounts x axis, a second kind of movement count along the first axis"),
    ("emp_acticounts_y", "real", "counts", "Acticounts y axis, a second kind of movement count along the second axis"),
    ("emp_acticounts_z", "real", "counts", "Acticounts z axis, a second kind of movement count along the third axis"),
    ("emp_bodypos_left", "text", "", "Body position for the left wrist, the wristband's estimate if it is worn on the left"),
    ("emp_bodypos_right", "text", "", "Body position for the right wrist, the wristband's estimate if it is worn on the right"),
    ("atmo_aqs", "real", "0-100", "Air quality score, the sensor's own score in which higher means cleaner air"),
    ("atmo_tvoc_ppm", "real", "ppm", "Organic gases, the concentration of volatile organic compounds"),
    ("atmo_nox_index", "real", "index", "Nitrogen oxides index, the sensor's own scale"),
    ("atmo_lat", "real", "deg", "Latitude in the air sensor file, the place that the phone app wrote beside the reading, often rough"),
    ("atmo_lon", "real", "deg", "Longitude in the air sensor file, the place that the phone app wrote beside the reading, often rough"),
    ("atmo_alt_m", "real", "m", "Altitude in the air sensor file, written by the phone app and often empty"),
    ("atmo_pos_err_m", "real", "m", "Position error in the air sensor file, how uncertain the place beside the reading is"),
    ("atmo_battery_pct", "real", "%", "Air sensor battery, the charge that was left"),
    ("atmo_charging", "text", "", "Air sensor charging, the word of the file, blank when it was not on the charger"),
    ("atmo_motion_raw", "text", "", "Motion as written in the file, the motion cell of the air sensor table"),
    ("atmo_phone_gps", "text", "", "Phone GPS note of the air sensor, the cell about the phone's position in the air sensor table"),
    ("atmo_status_flags", "int", "", "Air sensor status code, a number whose bits describe the state of the sensor"),
    ("atmo_f_pm_on", "int", "", "Dust sensor switched on, 1 when the status code says that the particle sensor was running"),
    ("atmo_f_charging", "int", "", "Charging by the status code, 1 when the code says that the sensor was charging"),
    ("atmo_f_recently_charged", "int", "", "Recently charged, 1 when the status code says that the sensor had been charging shortly before"),
    ("ref_tl_flag", "int", "", "Station temperature quality code, the code that the weather service gave the temperature reading"),
    ("ref_rf_pct", "real", "%", "Station humidity, the relative humidity stamped at the start of the ten minutes that hold this minute"),
    ("ref_p_hpa", "real", "hPa", "Station air pressure, the reading stamped at the start of the ten minutes that hold this minute"),
    ("ref_ff_ms", "real", "m/s", "Station wind speed, the value ff of the station, stamped at the end of the ten minutes that hold this minute"),
    ("neon_n_saccades", "int", "", "Saccades, the number of quick eye movements that started in the minute"),
    ("neon_saccade_amplitude_mean_deg", "real", "deg", "Average saccade size, the mean angle of the quick eye movements that started in the minute"),
    ("neon_saccade_peak_velocity_mean_px_s", "real", "px/s", "Average saccade peak speed, the mean of the highest speeds in the scene picture"),
    ("neon_fixation_azimuth_mean_deg", "real", "deg", "Average gaze angle sideways, the mean horizontal angle of the fixations that started in the minute"),
    ("neon_fixation_elevation_mean_deg", "real", "deg", "Average gaze angle up or down, the mean vertical angle of the fixations that started in the minute"),
    ("neon_n_events", "int", "", "Events, the number of event markers of the eye tracker in the minute"),
))
_NAMES = tuple(column.name for column in COLUMNS)

# table column -> the name of the value in what the reader returns
_GPS_VALUES = (("gps_lat", "lat_median"), ("gps_lon", "lon_median"), ("gps_speed_ms", "speed_mean_ms"), ("gps_dist_m", "dist_m"), ("gps_n_fix", "n_fix"),
               ("gps_moving_frac", "moving_frac"), ("gps_hacc_m", "hacc_max_m"), ("gps_ele_mean_m", "ele_mean_m"), ("gps_vacc_max_m", "vacc_max_m"),
               ("gps_course_mean_deg", "course_mean_deg"))
_WRIST_VALUES = tuple((f"emp_{key}", key) for key in (
    "hr_bpm", "hr_clean", "hr_flag", "steps", "acc_std_g", "met", "activity_class", "skin_temp_c", "wear_pct", "min_worn", "hr_reason", "state_reason",
    "activity_counts", "intensity", "eda_scl_us", "prv_rmssd_ms", "resp_brpm", "actigraphy_x", "actigraphy_y", "actigraphy_z", "actigraphy_vm",
    "acticounts_x", "acticounts_y", "acticounts_z", "bodypos_left", "bodypos_right"))
_AIR_VALUES = (*((f"atmo_{key}", key) for key in (
    "temp_c", "rh_pct", "pm1", "pm25", "pm10", "co2_ppm", "tvoc_index", "pressure_hpa", "warmup", "min_valid", "aqs", "tvoc_ppm", "nox_index", "lat", "lon",
    "alt_m", "pos_err_m", "battery_pct", "charging", "phone_gps", "status_flags", "f_pm_on", "f_charging", "f_recently_charged")),
    ("atmo_motion", "f_motion"), ("atmo_motion_raw", "motion"))
# the weather values of the label at the start of the ten minutes, and of the label ten minutes later
_WEATHER_AT_START = (("ref_tl_c", "tl_c"), ("ref_tl_flag", "tl_flag"), ("ref_rf_pct", "rf_pct"), ("ref_p_hpa", "p_hpa"))
_WEATHER_AT_END = (("ref_cglo_wm2", "cglo_wm2"), ("ref_so_s", "so_s"), ("ref_ffam_ms", "ffam_ms"), ("ref_ff_ms", "ff_ms"))
# a table of the eye tracker that may be missing -> what stays empty then
_EYE_TABLES = {"3d_eye_states.csv": "the pupil sizes", "fixations.csv": "the fixation values", "blinks.csv": "the number of blinks",
               "saccades.csv": "the saccade values", "events.csv": "the number of events"}


# ------------------------------------------------------------------------------------------------------------------ small things
def _convert(kind: str, value):
    """The value as the column keeps it: int (True and False become 1 and 0), float or str; None stays None."""
    if value is None:
        return None
    if kind == "text":
        return str(value)
    if kind == "real":
        return float(value)
    number = int(value)
    return number if -_LARGEST_INT <= number <= _LARGEST_INT else None


def _mean(values) -> float | None:
    """The mean of the values that are there; None when there is none."""
    known = [v for v in values if v is not None]
    return math.fsum(known) / len(known) if known else None


@functools.lru_cache(maxsize=4096)
def _offset_of_quarter(quarter: int, tz: str) -> int:
    return timeutil.utc_offset_s(quarter * 900 * NS, tz)     # zone rules change on quarter hours: one question for each of them is enough


def _local_text(t: int, tz: str) -> str:
    """The clock time at `t` in zone `tz`, like 2031-03-04T10:00:00+01:00."""
    offset = _offset_of_quarter(t // 900, tz)
    hours, minutes = divmod(abs(offset) // 60, 60)
    return f"{timeutil.ns_to_iso((t + offset) * NS, precision='s')[:-1]}{'-' if offset < 0 else '+'}{hours:02d}:{minutes:02d}"


def _and(words: list) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _who(p) -> str:
    return f"{p.pid} ({checks.date_text(p.day)})"


def _attempt(path: str, read):
    """(what read() returns, "") or (None, the plain sentence why the file cannot be used). One bad file never stops the table."""
    try:
        return read(), ""
    except ReaderError as e:
        return None, str(e)
    except (MemoryError, StudyCancelled):
        raise
    except Exception as e:                                                   # noqa: BLE001 - a file that breaks a reader in an unforeseen way
        return None, f"The file {os.path.basename(path)} could not be read because of an unexpected error ({type(e).__name__})."


def _files_of(p, source: str) -> list:
    found = p.sources.get(source)
    return list(found.files) if found is not None else []


def _unusable(p, source: str) -> str:
    """Why a source without a file to read is a problem (two files, a folder that cannot be opened), or "" when there is simply nothing."""
    found = p.sources.get(source)
    if found is None or found.files or found.status != "problem":
        return ""
    return found.detail or "It is not clear which of its files counts."


class _Job:
    """The questions "stop?" and "how far?", and the notes of the table."""

    def __init__(self, progress, cancelled, files: int):
        self.progress, self.cancelled = progress, cancelled
        self.done, self.total = 0, max(1, files)
        self.notes: list = []

    def check(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise StudyCancelled()

    def report(self, fraction: float, sentence: str) -> None:
        if self.progress is not None:
            self.progress(max(0.0, min(1.0, fraction)), sentence)

    def step(self, sentence: str) -> None:
        """Before one file is read: stop when asked to, and say what comes next."""
        self.check()
        self.report(self.done / self.total, sentence)
        self.done += 1

    def within(self, fraction: float, sentence: str) -> None:
        """How far the file of the last step is."""
        self.report((self.done - 1 + fraction) / self.total, sentence)


# ------------------------------------------------------------------------------------------------------------------ reading
def _walk(job: _Job, p, offset_s: int) -> tuple | None:
    """(GpsData, the positions, the walk) of a participant; None, with a note, for one who cannot be in the table."""
    def left_out(why: str) -> None:
        job.notes.append(f"{_who(p)} is not in the table, because the walk is not known. {why}")

    if p.gpx_path is None:
        why = _unusable(p, "gps") or next((f.text for f in p.findings if f.source == "gps" and f.severity == "problem"), "")
        return left_out(why or "No GPS file (.gpx) was found.")
    job.step(f"Reading {p.pid}: the GPS track")
    gps, why = _attempt(p.gpx_path, lambda: study_readers.read_gps(p.gpx_path, offset_s))
    if gps is None:
        return left_out(why)
    fixes = checks.gps_fixes(gps)
    walk = checks.walk_of(fixes)
    if walk is None:
        return left_out(f"The GPS file {os.path.basename(p.gpx_path)} holds too few positions to place a walk (at least {checks.GPS_MIN_FIXES} positions "
                        "over 1 minute are needed).")
    if not (0 <= walk.start_s and walk.end_s <= MAX_TIME_S and walk.end_s - walk.start_s <= MAX_WALK_S):
        return left_out(f"The times in the GPS file {os.path.basename(p.gpx_path)} would make a walk of more than 2 days or lie outside the years 1970 to "
                        "2099, so at least one of them must be wrong.")
    return gps, fixes, walk


def _eye(job: _Job, p) -> tuple:
    """(the EyeTables or None, the EyeInfo or None) of a participant. When a table cannot be read, info.json alone still says which recording it is, so
    that the study database can link the recording to the participant."""
    if p.zip_path is None:
        why = _unusable(p, "eye")
        if why:
            job.notes.append(f"{_who(p)}: the eye-tracker columns are empty. {why}")
        return None, None
    job.step(f"Reading {p.pid}: the eye-tracker export")
    tables, why = _attempt(p.zip_path, lambda: study_eye.read_eye_tables(p.zip_path, job.within, job.cancelled))
    if tables is None:
        job.notes.append(f"{_who(p)}: the eye-tracker columns are empty. {why}")
        return None, _attempt(p.zip_path, lambda: study_readers.read_eye_info(p.zip_path))[0]
    if tables.missing:
        words = [_EYE_TABLES.get(name, name) for name in tables.missing]
        job.notes.append(f"{_who(p)}: the eye-tracker export has no {_and(tables.missing)}, so these stay empty: {_and(words)}.")
    if not tables.n_gaze:
        job.notes.append(f"{_who(p)}: the gaze table of the eye-tracker export has no rows, so the eye-tracker columns are empty.")
    return tables, tables.info


def _wrist(job: _Job, p, settings, offset_s: int) -> tuple:
    """(WristData or None, readable): readable is False for files that are there and cannot be used (then even the flag column stays empty)."""
    files = _files_of(p, "wrist")
    if not files:
        why = _unusable(p, "wrist")
        if why:
            job.notes.append(f"{_who(p)}: the wristband columns are empty. {why}")
        return None, not why
    job.step(f"Reading {p.pid}: the wristband tables")
    data, why = _attempt(files[0], lambda: study_readers.read_wrist(files, settings.wrist_label_offset_s, offset_s))
    if data is None:
        job.notes.append(f"{_who(p)}: the wristband columns are empty. {why}")
    return data, data is not None


def _first_of_each_minute(entries) -> dict:
    """minute start -> values, of (time, values) pairs in time order: of two in one minute the first counts."""
    minutes: dict = {}
    for t, values in entries:
        minutes.setdefault(t - t % 60, values)
    return minutes


def _air(job: _Job, p, settings, offset_s: int, read: dict) -> dict:
    """minute start -> row of the air sensor. `read` keeps what was read: one file serves everyone of its day."""
    files = _files_of(p, "air")
    if not files:
        why = _unusable(p, "air")
        if why:
            job.notes.append(f"{_who(p)}: the air sensor columns are empty. {why}")
        return {}
    path = files[0]
    key = (os.path.normcase(os.path.normpath(path)), offset_s)
    if key not in read:
        job.step(f"Reading the air sensor file of {checks.date_text(p.day)}")
        data, why = _attempt(path, lambda: study_readers.read_air(path, settings.air_tz, settings.air_warmup_min, offset_s))
        if data is None:
            read[key] = (None, why)
        else:
            measured = sorted((row for row in data.rows if not row["is_placeholder"]), key=lambda row: row["row_start_s"])
            read[key] = (_first_of_each_minute((row["row_start_s"], row) for row in measured), "")
    minutes, why = read[key]
    if minutes is None:
        job.notes.append(f"{_who(p)}: the air sensor columns are empty. {why}")
        return {}
    return minutes


def _weather_paths(info: StudyInfo) -> list:
    """Every weather file of the study, each once, in the order in which the participants name them."""
    paths: dict = {}
    for p in info.participants:
        for path in _files_of(p, "weather"):
            paths.setdefault(os.path.normcase(os.path.normpath(path)), path)
    return list(paths.values())


def _weather(job: _Job, paths: list, settings) -> tuple:
    """(the chosen station or None, its rows by label time)."""
    stations: dict = {}
    for path in paths:
        job.step(f"Reading the weather file {os.path.basename(path)}")
        data, why = _attempt(path, lambda: study_readers.read_weather([path]))
        if data is None:
            job.notes.append(f"A weather file is not used. {why}")
            continue
        for station, rows in data.stations.items():
            known = stations.setdefault(station, {})
            for label, row in rows.items():
                known.setdefault(label, row)                                 # a repeated station and time keeps the first
    usable = sorted(station for station, rows in stations.items() if any(v is not None for row in rows.values() for v in row.values()))
    if not usable:
        job.notes.append("No weather values were found, so the weather station columns are empty.")
        return None, {}
    primary = settings.weather_primary
    chosen = primary if primary in usable else next((s for s in settings.weather_stations if s in usable), usable[0])
    if primary is not None and chosen != primary:
        job.notes.append(f"The weather station columns hold the values of station {chosen}, because the main station {primary} has no values.")
    elif primary is None and len(stations) > 1:
        job.notes.append(f"The weather files hold more than one station. The weather station columns hold the values of station {chosen}.")
    return chosen, stations[chosen]


# ------------------------------------------------------------------------------------------------------------------ the eye tracker, minute by minute
def _starting(records: list | None, key: str = "start_ns") -> dict | None:
    """minute start -> the records that start in it; None for a table that the export does not hold."""
    if records is None:
        return None
    minutes: dict = {}
    for record in records:
        t = record[key] // NS
        minutes.setdefault(t - t % 60, []).append(record)
    return minutes


def _weighted_pupil(seconds: list, key: str) -> float | None:
    """The mean of the per-second pupil sizes, each weighted with the worn samples of its second."""
    known = [(s[key], s["n_worn"]) for s in seconds if s[key] is not None]
    weight = sum(n for _, n in known)
    return math.fsum(value * n for value, n in known) / weight if weight else None


def _eye_minutes(tables) -> dict:
    """minute start -> the eye-tracker columns, for every minute with at least one second of gaze."""
    if tables is None:
        return {}
    seconds: dict = {}
    for second in sorted(tables.seconds):
        seconds.setdefault(second - second % 60, []).append(tables.seconds[second])
    blinks, fixations = _starting(tables.blinks), _starting(tables.fixations)
    saccades, events = _starting(tables.saccades), _starting(tables.events, "t_ns")
    out: dict = {}
    for minute, found in seconds.items():
        values = out[minute] = {"neon_n_seconds": len(found), "neon_n_worn_samples": sum(s["n_worn"] for s in found),
                                "neon_pupil_left_mm": _weighted_pupil(found, "pupil_left_mm"),
                                "neon_pupil_right_mm": _weighted_pupil(found, "pupil_right_mm")}
        if blinks is not None:
            values["neon_n_blinks"] = len(blinks.get(minute, ()))
        if fixations is not None:
            here = fixations.get(minute, ())
            values["neon_n_fixations"] = len(here)
            values["neon_fixation_mean_ms"] = _mean(r["duration_ms"] for r in here)
            values["neon_fixation_azimuth_mean_deg"] = _mean(r["azimuth_deg"] for r in here)
            values["neon_fixation_elevation_mean_deg"] = _mean(r["elevation_deg"] for r in here)
        if saccades is not None:
            here = saccades.get(minute, ())
            values["neon_n_saccades"] = len(here)
            values["neon_saccade_amplitude_mean_deg"] = _mean(r["amplitude_deg"] for r in here)
            values["neon_saccade_peak_velocity_mean_px_s"] = _mean(r["peak_velocity_px_s"] for r in here)
        if events is not None:
            values["neon_n_events"] = len(events.get(minute, ()))
    return out


# ------------------------------------------------------------------------------------------------------------------ the rows
def _copy(row: dict, values: dict | None, pairs: tuple) -> None:
    if values is not None:
        for column, key in pairs:
            row[column] = values.get(key)


def _rows(p, tz: str, pad_min: int, walk, gps_minutes: dict, wrist_minutes: dict | None, air_minutes: dict, weather: dict, eye_minutes: dict) -> list:
    """The rows of one participant. `wrist_minutes` is None when the wristband files cannot be read."""
    first, last = walk.start_s, walk.end_s - 1
    first_min, last_min = first - first % 60, last - last % 60
    walked = 0.0
    rows = []
    for minute in range(first_min - pad_min * 60, last_min + pad_min * 60 + 1, 60):
        row = dict.fromkeys(_NAMES)
        row.update(participant=p.pid, date=p.day, time_local=_local_text(minute, tz), time_utc=timeutil.ns_to_iso(minute * NS, precision="s"),
                   phase="pre" if minute < first_min else "post" if minute > last_min else "walk", walk_min=(minute - first_min) // 60)
        gps = gps_minutes.get(minute)
        _copy(row, gps, _GPS_VALUES)
        if gps is None:
            row["gps_n_fix"] = 0
        if row["gps_dist_m"] is not None:
            walked += row["gps_dist_m"]
        if row["gps_n_fix"] > 0:
            row["gps_cum_dist_m"] = walked
        if wrist_minutes is not None:
            wrist = wrist_minutes.get(minute)
            if wrist is None:
                row["emp_hr_flag"] = NO_WRIST_ROW
            else:
                _copy(row, wrist, _WRIST_VALUES)
        _copy(row, air_minutes.get(minute), _AIR_VALUES)
        label = minute - minute % 600
        _copy(row, weather.get(label), _WEATHER_AT_START)
        _copy(row, weather.get(label + 600), _WEATHER_AT_END)
        row.update(eye_minutes.get(minute, ()))
        rows.append({column.name: _convert(column.kind, row[column.name]) for column in COLUMNS})
    return rows


def _participant(p, walk, fixes: list, gps, eye, recording, wrist) -> TableParticipant:
    out = TableParticipant(p.pid, p.day, walk_first_s=walk.start_s, walk_last_s=walk.end_s - 1, walk_n_fix=len(fixes))
    positions = {t for t, _, _ in fixes}
    out.gps = [second for second in gps.seconds if second["t_s"] in positions]
    if recording is not None:
        out.recording_id = recording.recording_id or None
        out.recording_start_ns, out.recording_duration_ns = recording.start_ns, recording.duration_ns
    if eye is not None:
        out.first_gaze_ns, out.last_gaze_ns, out.n_gaze = eye.first_gaze_ns, eye.last_gaze_ns, eye.n_gaze
    if wrist is not None:
        out.wrist_id = wrist.wrist_id or None
    return out


def build_table(info: StudyInfo, progress=None, cancelled=None) -> StudyTable:
    """The combined table of the study (see the top of this module). A file that cannot be read never raises: the notes of the table say what is missing.
    StudyError for a time zone that cannot be used."""
    settings = info.settings
    try:
        timeutil.validate_tz(settings.local_tz)
    except timeutil.TimeZoneError as e:
        raise StudyError(str(e)) from None
    weather_paths = _weather_paths(info)
    air_files = {(path, p.day) for p in info.participants for path in _files_of(p, "air")[:1]}
    files = len(weather_paths) + len(air_files) + sum((p.gpx_path is not None) + (p.zip_path is not None) + bool(_files_of(p, "wrist"))
                                                      for p in info.participants)
    job = _Job(progress, cancelled, files + 1)
    job.check()
    job.report(0.0, "Putting the table together")
    station, weather = _weather(job, weather_paths, settings)
    pad_min = max(0, min(settings.pad_min, MAX_PAD_MIN))
    taken: dict = {}                                                         # participant number -> the participant that counts
    rows: list = []
    participants: list = []
    air_read: dict = {}
    for p in info.participants:
        job.check()
        first = taken.setdefault(p.pid, p)
        if first is not p:
            other = "the same day" if first.day == p.day else checks.date_text(first.day)
            job.notes.append(f"The number {p.pid} is used for more than one participant folder. Only the first one (of {other}) is looked at; the one of "
                             f"{checks.date_text(p.day)} is left out of the table.")
            continue
        offsets = offsets_for(info.corrections, p.pid, p.day)
        walked = _walk(job, p, offsets["gps"])
        if walked is None:
            continue
        gps, fixes, walk = walked
        eye, recording = _eye(job, p)
        wrist, readable = _wrist(job, p, settings, offsets["wrist"])
        air = _air(job, p, settings, offsets["air"], air_read)
        job.check()
        wrist_minutes = None
        if readable:
            entries = sorted(wrist.minutes.items()) if wrist is not None else []
            wrist_minutes = _first_of_each_minute(entries)
        rows += _rows(p, settings.local_tz, pad_min, walk, gps.minutes, wrist_minutes, air, weather, _eye_minutes(eye))
        participants.append(_participant(p, walk, fixes, gps, eye, recording, wrist))
        del gps, eye, wrist, walked                                          # the values of one participant at a time: the PC may have little memory
    people = {(t.pid, t.day) for t in participants}
    days = {t.day for t in participants}
    applied = [c for c in info.corrections if c.removed_utc is None and c.source in CORRECTABLE
               and (c.day in days if c.source == "air" else (c.pid, c.day) in people)]
    job.check()
    job.report(1.0, "The table has been put together.")
    return StudyTable(columns=list(COLUMNS), rows=rows, participants=participants, corrections=applied, weather_station=station, notes=job.notes,
                      local_tz=settings.local_tz, pad_min=pad_min)
