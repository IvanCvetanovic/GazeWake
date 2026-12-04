"""Plain data shared by the study-folder code (study_readers, study_scan, study_checks) and its screens (study_window, study_timeline). No Qt, standard library only.

All instants are whole seconds since 1970-01-01 UTC (`int`). A minute is named by its start: `t - t % 60`. A missing value is `None`, never 0 and never an empty text
(text columns that the source file leaves blank are `None` too). The names of the values of a minute or a second are the column names of the study database
(for example `hr_bpm`, `temp_c`, `dist_m`).
"""
from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["DEFAULT_ZONE", "SOURCES", "SOURCE_NAMES", "SEVERITIES", "StudySettings", "Span", "SourceInfo", "Finding", "ParticipantInfo", "StudyInfo", "StudyError", "ReaderError",
           "EyeInfo", "GpsData", "WristData", "AirData", "WeatherData", "CORRECTABLE", "MAX_SHIFT_S", "Correction", "offsets_for", "EyeTables", "Column",
           "TableParticipant", "StudyTable"]

DEFAULT_ZONE = "Europe/Vienna"                                            # the time zone of a study whose settings name none (the one place that spells it out)
CORRECTABLE = ("gps", "wrist", "air")                                     # the sources whose clock can be corrected (never the eye tracker: video and gaze are the reference)
MAX_SHIFT_S = 86400                                                       # no correction moves a source by more than a day

SOURCES = ("eye", "gps", "wrist", "air", "weather")                       # the order of the lanes on screen
SOURCE_NAMES = {"eye": "Eye tracker", "gps": "Phone GPS", "wrist": "Wristband", "air": "Air sensor", "weather": "Weather station"}
SEVERITIES = ("problem", "check", "note")                                 # problem: something is wrong or missing that is needed; check: please look; note: for information
STATUSES = ("ok", "check", "problem", "missing")                         # of one source of one participant


class StudyError(Exception):
    """The study folder cannot be used. The message is a plain sentence for a person who does not program."""


class ReaderError(Exception):
    """One data file cannot be read. The message is a plain sentence that names the file (the file name only, never a folder) and says what is wrong."""


@dataclass(frozen=True)
class StudySettings:
    """How the files of a study are to be read. Defaults suit the study layout described in docs; a study can override them (see study_scan.load_settings)."""
    local_tz: str = DEFAULT_ZONE                     # the clock of the people (day folders, screen times)
    air_tz: str = DEFAULT_ZONE                       # the zone of the air sensor's local time stamps
    pad_min: int = 5                                 # minutes of context before and after the walk
    wrist_label_offset_s: int = -60                  # a wristband row's time stamp is the END of its minute: add this to get the start
    air_warmup_min: int = 90                         # an air-sensor temperature is flagged "warming up" for this many minutes after it starts reporting
    weather_stations: tuple = ()                     # station numbers of a weather service (empty: none configured)
    weather_primary: int | None = None


@dataclass(frozen=True)
class Span:
    """One stretch of time a source has data for: start_s <= t < end_s. kind: "data", "worn" (wristband on the wrist) or "walk"."""
    start_s: int
    end_s: int
    kind: str = "data"


@dataclass
class SourceInfo:
    source: str                                      # one of SOURCES
    status: str                                      # one of STATUSES
    files: list = field(default_factory=list)        # absolute paths (str) of the files read for this participant
    spans: list = field(default_factory=list)        # Span, in time order
    detail: str = ""                                 # one plain sentence, for example "Recorded 09:45 to 09:59 (14 min)."


@dataclass
class Finding:
    severity: str                                    # one of SEVERITIES
    code: str                                        # short upper-case word for tests, for example "EYE_NO_OVERLAP"
    text: str                                        # one or two plain sentences, without jargon
    source: str | None = None                        # one of SOURCES, or None for the whole participant / study
    suggestion_s: int | None = None                  # a shift in seconds that MAY fix it (+ later); never applied without the person's confirmation


@dataclass
class ParticipantInfo:
    pid: str                                         # "P01"
    day: str                                         # "YYYY-MM-DD" from the day folder
    folder: str                                      # absolute path of the participant folder
    sources: dict = field(default_factory=dict)      # source -> SourceInfo (every one of SOURCES present)
    walk: Span | None = None                         # first to last GPS fix (end_s = last fix + 1), kind "walk"; None without usable GPS
    findings: list = field(default_factory=list)     # Finding
    zip_path: str | None = None                      # the one eye-tracker export, if there is exactly one
    gpx_path: str | None = None                      # the one GPS file, if there is exactly one

    @property
    def status(self) -> str:
        """The worst status of the sources and findings: "problem" before "check" before "ok" ("missing" counts as "check")."""
        worst = {s.status for s in self.sources.values()} | {f.severity for f in self.findings}
        if "problem" in worst:
            return "problem"
        return "check" if worst & {"check", "missing"} else "ok"


@dataclass
class StudyInfo:
    root: str                                        # the folder the person chose
    data_folder: str                                 # the folder that holds the day folders
    settings: StudySettings
    participants: list = field(default_factory=list)  # ParticipantInfo, ordered by participant number then day
    findings: list = field(default_factory=list)     # Finding about the study as a whole (folders left out, names not recognised ...)
    database_path: str | None = None                 # an existing study database, if one is found (it is only read)
    corrections: list = field(default_factory=list)  # the Correction records in force when the folder was read (active ones only)


@dataclass(frozen=True)
class Correction:
    """A time correction of one device that a person made. The data files are never changed: the shift is added while they are read."""
    id: str                                          # 16 lowercase hex characters
    source: str                                      # one of CORRECTABLE
    day: str                                         # "YYYY-MM-DD"
    pid: str | None                                  # "P01" for "gps" and "wrist"; None for "air" (one file for the whole day, shared by everyone on that day)
    shift_s: int                                     # whole seconds added to the times of the device (+ later), not 0, at most MAX_SHIFT_S in size
    reason: str                                      # the person's words, 1 to 500 characters
    made_utc: str                                    # "YYYY-MM-DDTHH:MM:SSZ"
    removed_utc: str | None = None                   # set when the person took it back; the record stays as history


# ------------------------------------------------------------------------------------------------------------------ what the readers return
@dataclass
class EyeInfo:
    recording_id: str
    start_ns: int
    duration_ns: int


@dataclass
class GpsData:
    seconds: list = field(default_factory=list)      # dicts: t_s, lat, lon, ele_m, speed_ms, course_deg, hacc_m, vacc_m, n_raw (one per second, in time order)
    minutes: dict = field(default_factory=dict)      # minute start -> dict of the gps_minute columns (only minutes with a fix)
    first_s: int | None = None
    last_s: int | None = None
    zoneless: int = 0                                # track points whose time carries no time zone (they are read as UTC)


@dataclass
class WristData:
    wrist_id: str = ""                               # participant_full_id inside the files ("" when the files carry none)
    minutes: dict = field(default_factory=dict)      # minute start (label + label offset + correction) -> dict of the empatica_minute and empatica_derived columns
    streams: set = field(default_factory=set)        # the stream names found, for example {"pulse-rate", "wearing-detection"}


@dataclass
class AirData:
    rows: list = field(default_factory=list)         # dicts: row_start_s, date_local_raw, is_placeholder and the atmotube_minute columns (in time order)


@dataclass
class WeatherData:
    stations: dict = field(default_factory=dict)     # station number -> {label time (s) -> dict: tl_c, tl_flag, rf_pct, cglo_wm2, so_s, ffam_ms, ff_ms, p_hpa}


def offsets_for(corrections, pid: str, day: str) -> dict:
    """{"gps": seconds, "wrist": seconds, "air": seconds} to add to the file times of this participant on this day: the sum of the corrections in force.
    A correction of the air sensor belongs to the day (one file, shared by everyone); the others belong to one participant on one day."""
    total = dict.fromkeys(CORRECTABLE, 0)
    for c in corrections:
        if c.removed_utc is None and c.source in total and c.day == day and (c.source == "air" or c.pid == pid):
            total[c.source] += c.shift_s
    return total


@dataclass
class EyeTables:
    """The per-second and per-event values of one eye-tracker export. None for a table that the export does not hold (listed in `missing`)."""
    info: EyeInfo
    seconds: dict = field(default_factory=dict)      # second (UTC s) -> dict: n_gaze, n_worn, pupil_left_mm, pupil_right_mm
    fixations: list | None = None                    # dicts: start_ns, duration_ms, azimuth_deg, elevation_deg
    blinks: list | None = None                       # dicts: start_ns
    saccades: list | None = None                     # dicts: start_ns, amplitude_deg, peak_velocity_px_s
    events: list | None = None                       # dicts: t_ns
    first_gaze_ns: int | None = None
    last_gaze_ns: int | None = None
    n_gaze: int = 0
    missing: list = field(default_factory=list)      # file names that are not in the export, for example "blinks.csv"


# ------------------------------------------------------------------------------------------------------------------ the combined per-minute table
@dataclass(frozen=True)
class Column:
    name: str                                        # as in the study database, for example "emp_hr_bpm"
    kind: str                                        # "text", "int" or "real"
    unit: str                                        # "" when it has none
    description: str                                 # plain words; its first clause serves as the short name on screen


@dataclass
class TableParticipant:
    pid: str
    day: str
    recording_id: str | None = None
    recording_start_ns: int | None = None
    recording_duration_ns: int | None = None
    first_gaze_ns: int | None = None
    last_gaze_ns: int | None = None
    n_gaze: int | None = None
    wrist_id: str | None = None
    walk_first_s: int | None = None                  # first and last GPS position (UTC s), after corrections
    walk_last_s: int | None = None
    walk_n_fix: int = 0
    gps: list = field(default_factory=list)          # the GPS seconds with a position: dicts as in GpsData.seconds, after corrections


@dataclass
class StudyTable:
    """One row per participant and minute, with the columns of the study database's analysis_minute table in its order."""
    columns: list = field(default_factory=list)      # Column
    rows: list = field(default_factory=list)         # dicts: column name -> value (str, int, float or None); ordered by participant, then time
    participants: list = field(default_factory=list)  # TableParticipant, only those that are in the table
    corrections: list = field(default_factory=list)  # the Correction records that were applied
    weather_station: int | None = None               # the station whose values are in the ref_ columns
    notes: list = field(default_factory=list)        # plain sentences: who is not in the table and why, tables that were missing ...
    local_tz: str = DEFAULT_ZONE                     # the zone of the study it was made from: study_table, study_db and the comparison set it, the default is for a table made by hand
    pad_min: int = 5
