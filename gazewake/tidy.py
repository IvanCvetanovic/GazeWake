"""Tidy files for R, SPSS and Excel (docs/FEATURES_SPEC.md, Statistics tab, part A): the long file, the wide file, the codebook, the bundle.

Pure functions over plain data: nothing here opens a recording, a file or the network, and nothing is written to disk (the routes of api_stats.py
send the bytes to the browser, which saves them in its download folder). The only other gazewake module used is `stats`.

THE FILES (all UTF-8 with a byte-order mark, because Excel needs it; CRLF line ends; an EMPTY cell means "no value"; never NA or -999):

  tidy_long.csv    one row per walk x stretch x variable (and x area for the area-of-interest numbers).   LONG_COLUMNS
  walks_wide.csv   one row per walk x stretch, one column per variable. No area-of-interest numbers (every walk has its own areas).   WIDE_FIXED + variables
  codebook.csv     one row for every column and every variable: label, unit, how it is worked out, when it is empty, whether it can be pooled.   CODEBOOK_COLUMNS
  read_in_R.R, read_in_SPSS.sps, README.txt   the bundle (bundle.zip) holds all six; both scripts are marked UNTESTED because neither R nor SPSS was available.

Two CSV styles (STYLES): "csv" = comma between columns and a point in numbers; "excel_de" = semicolon between columns and a comma in numbers, for Excel with
German or Austrian settings. Both round-trip through Python's csv module (tests/test_tidy.py). Neither has been opened in Excel on the project PC.
Numbers are written with their shortest exact text (repr), so a file read back gives the very same floats.

THE STRETCHES of a walk are those of metrics.segment_windows: the whole recording, the walk, and the saved marks by start time. At most MAX_SEGMENTS per walk
are written (the recording and the walk always come first); the variable `segments_left_out` on the recording row says how many were left out.

THE KEYS. `walk_key` is the key of GazeWake's own notes file for the recording (the first 16 hex characters of the SHA-256 of the recording id, or of a fingerprint of the zip file when the export carries no id; it does not reveal
the id): the same recording has the same key on every PC and in every export, so it can be used to join files made at different times. `walk_no` is the position
of the walk in the library list and CHANGES when recordings are added or removed: do not use it to join. No recording id (rid), UUID, file path or participant
name is ever written. Two copies of one export in the list share a key; a row is identified by `walk_key` with `walk_no`. "Without names and clock times" empties
`walk_label` and `start_local`, numbers the marks (`annotation:1` ... instead of the id the page made from the moment of typing: `visible_segment_ids`) and the
callers (api_stats.py) name the imported signal files by position instead of by file name; it does NOT remove the free text that a person typed on the timeline
(`segment`) or on an area (`area`), nor the column titles of an imported signals file: the README says so (leak risk).

THE VARIABLES. Fixed ones (the numbers of the Metrics tab, FIXED), twelve numbers for every signal track of a walk (SIGNAL_STATS: n, missing, coverage, mean, sd,
median, quartiles, smallest, largest, first, last), and fourteen area-of-interest numbers (AOI_FIELDS). One registry (`Variable`) drives the codebook, the
columns of the wide file, the order of the long file and which numbers the comparison may use (`pool`). Quartiles are R type 7 = Excel QUARTILE.INC.

POOLING (stats.pool): a walk's value built from several stretches follows ONE fixed rule per variable: rates = total count / total minutes, durations and
means = weighted by their number of events, signal means = weighted by covered minutes, counts and distances = added up. A median, a spread, a smallest or
largest value, a first or last value, a position and a pupil size cannot be built from the stretches and are marked as such in the codebook.
"""
from __future__ import annotations

import bisect
import csv
import hashlib
import io
import math
import re
import zipfile
from typing import NamedTuple

from . import stats

# ---------------------------------------------------------------------------------------------------------------------------------
# limits and names
# ---------------------------------------------------------------------------------------------------------------------------------
MAX_SEGMENTS = 200                    # stretches per walk in the files: the recording, the walk and the first 198 saved marks (by start time)
STYLES = ("csv", "excel_de")
DEFAULT_STYLE = "csv"
STYLE_INFO = {"csv": {"delimiter": ",", "decimal": ".", "name": "comma and decimal point"},
              "excel_de": {"delimiter": ";", "decimal": ",", "name": "semicolon and decimal comma (Excel with German or Austrian settings)"}}
BOM = "﻿"
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
MAX_SIGNAL_BASE = 23                  # 32 (the Stata/SPSS limit for a name) minus "_coverage" (9)
GROUP_NAMES = {"a": "A", "b": "B"}

FILE_LONG = "tidy_long.csv"
FILE_WIDE = "walks_wide.csv"
FILE_CODEBOOK = "codebook.csv"
FILE_R = "read_in_R.R"
FILE_SPSS = "read_in_SPSS.sps"
FILE_README = "README.txt"
BUNDLE_MEMBERS = (FILE_README, FILE_LONG, FILE_WIDE, FILE_CODEBOOK, FILE_R, FILE_SPSS)     # the order of the zip
BUNDLE_DATE = (2000, 1, 1, 0, 0, 0)                                                         # fixed, so that two builds give the same bytes

WALK_COLUMNS = ["walk_key", "walk_no", "walk_label", "group", "segment_id", "segment", "kind", "start_video_s", "end_video_s", "start_local", "duration_s"]
LONG_COLUMNS = WALK_COLUMNS + ["area_no", "area", "variable", "value", "unit", "flag"]
WIDE_FIXED = WALK_COLUMNS + ["flag"]
CODEBOOK_COLUMNS = ["name", "role", "label", "unit", "group", "statistic", "source", "files", "pooling", "definition", "missing", "alignment"]
NUMBER_COLUMNS = frozenset({"walk_no", "start_video_s", "end_video_s", "duration_s", "area_no", "value"})      # the only columns that hold numbers; all others are text

# The words of the `flag` column (a space-separated list; empty = nothing special). Written out for the codebook and the README.
FLAG_HELP = {
    "point_mark_5s": "The stretch is a mark without an end: the 5 seconds after it are used.",
    "window_cut": "The stretch reaches outside the recording; only the part inside the recording is counted.",
    "outside_recording": "The stretch lies outside the recording, so there is nothing to count.",
    "no_walk": "The recording has no walk (no phone GPS route), so there are no numbers for the walk row.",
    "walk_outside_whole_recording": "The walk lies outside the recording (or is a single moment); the numbers of the walk row are those of the whole recording.",
    "not_computed": "GazeWake could not work out the numbers of this stretch; they are empty.",
    "areas_left_out": "The area-of-interest numbers of this stretch are empty: they would have taken too long to work out, or could not be used.",
}

ID_HELP = {          # column -> (label, definition, files, unit)
    "walk_key": ("Stable key of the walk",
                 "The first 16 hex characters of the SHA-256 of the recording id (or of a fingerprint of the zip file when the export has no id): the key of GazeWake's own annotation (notes) file for this recording. The same recording has the same "
                 "key in every export, on every PC, so it can be used to join files made at different times. It does not reveal the recording id. A recording that has no id is keyed by a fingerprint of its zip file; the cell is empty only if the key could not be made. "
                 "Two copies of the same export in the list of recordings have the SAME key: identify a row by walk_key together with walk_no.",
                 "long, wide", ""),
    "walk_no": ("Walk number (NOT stable)",
                "The position of the walk in GazeWake's list of recordings (1 = the first). It CHANGES when recordings are added or removed, so do not use it to join "
                "files made at different times; use walk_key.", "long, wide", ""),
    "walk_label": ("Name of the walk",
                   "The walk's name as GazeWake shows it (for example the participant folder and the date). Empty when the file was made 'without names and clock times'.",
                   "long, wide", ""),
    "group": ("Group", "A or B when the walk was put in a group in the Statistics tab, otherwise empty.", "long, wide", ""),
    "segment_id": ("Stretch id", "recording, walk, or annotation:<id> of a saved mark. Unique within a walk. The id of a mark is made by the page from the moment the mark was "
                 "made, so in a file made 'without names and clock times' the marks are numbered instead (annotation:1, annotation:2 ... by start time).", "long, wide", ""),
    "segment": ("Stretch name",
                "Whole recording, The walk, or the label that a person typed for the mark. Free text: it may hold anything the person typed (see the README).",
                "long, wide", ""),
    "kind": ("Kind of stretch", "recording, walk or annotation.", "long, wide", ""),
    "start_video_s": ("Start of the stretch", "Seconds on the video clock (cut to the recording).", "long, wide", "s"),
    "end_video_s": ("End of the stretch", "Seconds on the video clock (cut to the recording).", "long, wide", "s"),
    "start_local": ("Clock time of the start", "Local clock time of the start, ISO 8601 with the UTC offset. Empty when the file was made 'without names and clock times'.",
                    "long, wide", ""),
    "duration_s": ("Length of the stretch", "Seconds, after the stretch was cut to the recording.", "long, wide", "s"),
    "area_no": ("Number of the area", "Position of the area in the walk's list of areas (1 = the first). Only for the area-of-interest variables; empty otherwise.", "long", ""),
    "area": ("Name of the area", "The label a person typed for the area (free text, see the README). Only for the area-of-interest variables; empty otherwise.", "long", ""),
    "variable": ("Variable", "The name of the number in this row; every name has one row in this codebook.", "long", ""),
    "value": ("Value", "The number. Empty = no value (see the column 'missing' of the codebook for the reasons).", "long", ""),
    "unit": ("Unit of the value", "The unit of the variable in this row, copied from this codebook.", "long", ""),
    "flag": ("Note on the stretch", "A space-separated list of words, or empty. " + " ".join(f"{k}: {v}" for k, v in FLAG_HELP.items()), "long, wide", ""),
}
LONG_ONLY = ("area_no", "area", "variable", "value", "unit")
FORMAT_COLUMNS = ("variable", "value", "unit")           # role "column" in the codebook (the other columns of the table are identifiers)

RESERVED = frozenset({"all", "and", "by", "eq", "ge", "gt", "le", "lt", "ne", "not", "or", "to", "with",             # SPSS
                      "if", "else", "repeat", "while", "function", "for", "next", "break", "true", "false", "null", "inf", "nan", "na", "in"})   # R


# ---------------------------------------------------------------------------------------------------------------------------------
# the variables
# ---------------------------------------------------------------------------------------------------------------------------------
class Variable(NamedTuple):
    name: str            # the column of the wide file and the value in the `variable` column of the long file
    label: str
    unit: str
    group: str
    statistic: str       # count | rate | mean | median | sd | quartile | min | max | first | last | sum | share | ...
    source: str
    pool: str            # a kind of stats.pool: rate, count_weighted_mean, coverage_weighted_mean, sum (can be pooled) or median, sd, quartile, min, max, first, last, position, pupil
    definition: str
    files: str           # "long, wide" or "long"
    missing: str
    alignment: str


_NO_TABLE = "The export has no table of these events, or the stretch is shorter than 5 seconds (rates)."
_NO_TABLE_COUNT = "The export has no table of these events (a count of 0 is written when the table exists and no event starts in the stretch)."
_EYE_MISSING = "The stretch holds no usable gaze sample, or it lies outside the recording."

# (name, label, unit, group, statistic, pool, definition, missing, path into the metrics answer, source)
FIXED = [
    ("gaze_samples", "Gaze samples", "count", "Eye tracker", "count", "sum", "Number of gaze samples of the eye tracker in the stretch.",
     "Empty only when the stretch could not be worked out.", ("eye", "gaze_samples"), "eye tracker"),
    ("worn_fraction", "Share of gaze samples with the glasses on", "fraction", "Eye tracker", "share", "count_weighted_mean",
     "Share (0 to 1) of the gaze samples at which the glasses were worn.", "No gaze sample in the stretch.", ("eye", "worn_fraction"), "eye tracker"),
    ("valid_fraction", "Share of gaze samples that count", "fraction", "Eye tracker", "share", "count_weighted_mean",
     "Share (0 to 1) of the gaze samples that count: glasses worn, eyes found, no blink, a position.", "No gaze sample in the stretch.",
     ("eye", "valid_fraction"), "eye tracker"),
    ("fixation_count", "Fixations", "count", "Eye movement", "count", "sum", "Fixations that start inside the stretch.", _NO_TABLE_COUNT, ("eye", "fixations", "count"), "eye tracker"),
    ("fixations_per_min", "Fixations per minute", "per min", "Eye movement", "rate", "rate",
     "Fixations that start inside the stretch divided by its length in minutes.", _NO_TABLE, ("eye", "fixations", "per_minute"), "eye tracker"),
    ("fixation_mean_ms", "Mean fixation duration", "ms", "Eye movement", "mean", "count_weighted_mean",
     "Mean duration of the fixations that start inside the stretch.", "No fixation in the stretch.", ("eye", "fixations", "mean_duration_ms"), "eye tracker"),
    ("fixation_median_ms", "Median fixation duration", "ms", "Eye movement", "median", "median",
     "Median duration of the fixations that start inside the stretch.", "No fixation in the stretch.", ("eye", "fixations", "median_duration_ms"), "eye tracker"),
    ("saccade_count", "Saccades", "count", "Eye movement", "count", "sum", "Saccades that start inside the stretch.", _NO_TABLE_COUNT, ("eye", "saccades", "count"), "eye tracker"),
    ("saccade_mean_amplitude_deg", "Mean saccade amplitude", "deg", "Eye movement", "mean", "count_weighted_mean",
     "Mean size of the saccades that start inside the stretch, in degrees of the visual field.", "No saccade in the stretch, or the export has no amplitude.",
     ("eye", "saccades", "mean_amplitude_deg"), "eye tracker"),
    ("saccade_mean_peak_velocity_px_s", "Mean saccade peak velocity", "px/s", "Eye movement", "mean", "count_weighted_mean",
     "Mean of the highest speed of the saccades that start inside the stretch, in picture pixels per second.",
     "No saccade in the stretch, or the export has no peak velocity.", ("eye", "saccades", "mean_peak_velocity_px_s"), "eye tracker"),
    ("blink_count", "Blinks", "count", "Eye movement", "count", "sum", "Blinks that start inside the stretch.", _NO_TABLE_COUNT, ("eye", "blinks", "count"), "eye tracker"),
    ("blinks_per_min", "Blinks per minute", "per min", "Eye movement", "rate", "rate",
     "Blinks that start inside the stretch divided by its length in minutes.", _NO_TABLE, ("eye", "blinks", "per_minute"), "eye tracker"),
    ("blink_mean_ms", "Mean blink duration", "ms", "Eye movement", "mean", "count_weighted_mean",
     "Mean duration of the blinks that start inside the stretch.", "No blink in the stretch.", ("eye", "blinks", "mean_duration_ms"), "eye tracker"),
    ("pupil_left_mm", "Pupil diameter, left eye", "mm", "Eye tracker", "mean", "pupil",
     "Mean over steps of 0.1 s in which the glasses were worn and no blink was going on.", "No such step in the stretch, or the export has no pupil sizes.",
     ("eye", "pupil_mm", "left"), "eye tracker"),
    ("pupil_right_mm", "Pupil diameter, right eye", "mm", "Eye tracker", "mean", "pupil",
     "Mean over steps of 0.1 s in which the glasses were worn and no blink was going on.", "No such step in the stretch, or the export has no pupil sizes.",
     ("eye", "pupil_mm", "right"), "eye tracker"),
    ("gaze_mean_x_px", "Mean gaze position, horizontal", "px", "Eye tracker", "mean", "position",
     "Mean horizontal position of the counted gaze samples on the camera picture.", _EYE_MISSING, ("eye", "gaze_px", "mean_x"), "eye tracker"),
    ("gaze_mean_y_px", "Mean gaze position, vertical", "px", "Eye tracker", "mean", "position",
     "Mean vertical position of the counted gaze samples on the camera picture (0 is the top).", _EYE_MISSING, ("eye", "gaze_px", "mean_y"), "eye tracker"),
    ("gaze_sd_x_px", "Spread of the gaze position, horizontal", "px", "Eye tracker", "sd", "sd",
     "Sample standard deviation (divided by n - 1) of the horizontal gaze position.", "Fewer than 2 counted gaze samples.", ("eye", "gaze_px", "sd_x"), "eye tracker"),
    ("gaze_sd_y_px", "Spread of the gaze position, vertical", "px", "Eye tracker", "sd", "sd",
     "Sample standard deviation (divided by n - 1) of the vertical gaze position.", "Fewer than 2 counted gaze samples.", ("eye", "gaze_px", "sd_y"), "eye tracker"),
    ("route_fixes", "Phone GPS fixes", "count", "Route", "count", "sum", "Number of GPS fixes of the phone inside the stretch.",
     "The recording has no phone GPS route.", ("route", "fixes"), "phone GPS"),
    ("route_coverage_fraction", "Share of the stretch with a usable GPS step", "fraction", "Route", "share", "coverage_weighted_mean",
     "Share (0 to 1) of the stretch covered by counted GPS steps (steps across a gap of 5 seconds or more, or across a fix without a position, are not counted).",
     "The recording has no phone GPS route.", ("route", "coverage_fraction"), "phone GPS"),
    ("route_distance_m", "Distance walked", "m", "Route", "sum", "sum",
     "Sum of the straight-line distances between GPS fixes one second apart. GPS noise can make the distance too long.", "No counted GPS step in the stretch.",
     ("route", "distance_m"), "phone GPS"),
    ("route_mean_speed_ms", "Mean walking speed", "m/s", "Route", "mean", "coverage_weighted_mean",
     "Distance divided by the time that the counted GPS steps cover.", "No counted GPS step in the stretch.", ("route", "mean_speed_ms"), "phone GPS"),
    ("route_max_speed_ms", "Top walking speed", "m/s", "Route", "max", "max",
     "The fastest single GPS step. GPS noise can make it too high.", "No counted GPS step in the stretch.", ("route", "max_speed_ms"), "phone GPS"),
]
FIXED_NAMES = tuple(f[0] for f in FIXED)
FIXED_PATHS = {f[0]: f[8] for f in FIXED}

LEFT_OUT = Variable("segments_left_out", "Stretches left out of the file", "count", "File", "count", "GazeWake", "sum",
                    f"Only on the row of the whole recording: how many saved marks of this walk are NOT in the file because the file holds at most {MAX_SEGMENTS} "
                    f"stretches per walk (the whole recording, the walk and the first {MAX_SEGMENTS - 2} marks by start time). 0 = nothing left out.",
                    "long, wide", "Never empty on the row of the whole recording of a walk that was worked out. Empty on the row of a recording that could not be opened "
                    "(flag not_computed): then nothing is known about its marks.", "")

# What stats.pool needs for each pooled variable, besides the value itself: the count that weights it, or the coverage.
COUNT_OF = {                                          # variable -> path of the number of events (or gaze samples) behind it
    "fixations_per_min": ("eye", "fixations", "count"), "blinks_per_min": ("eye", "blinks", "count"),
    "fixation_mean_ms": ("eye", "fixations", "count"), "blink_mean_ms": ("eye", "blinks", "count"),
    "saccade_mean_amplitude_deg": ("eye", "saccades", "count"), "saccade_mean_peak_velocity_px_s": ("eye", "saccades", "count"),
    "worn_fraction": ("eye", "gaze_samples"), "valid_fraction": ("eye", "gaze_samples"),
}
RATE_COUNT_NAME = {"fixations_per_min": "fixation_count", "blinks_per_min": "blink_count"}      # the count variable behind a rate

SIGNAL_STATS = (          # (suffix, statistic, pool kind, label, definition)
    ("mean", "mean", "coverage_weighted_mean", "mean", "Mean of the values in the stretch, as in the Metrics tab (a signal with one value per step is weighted by "
                                                  "how much of each step lies inside the stretch)."),
    ("sd", "sd", "sd", "standard deviation", "Sample standard deviation (divided by n - 1) of the values, each step or sample counted once."),
    ("median", "median", "median", "median", "Median of the values, each step or sample counted once."),
    ("q1", "quartile", "quartile", "first quartile", "Inclusive quartile (R type 7, Excel QUARTILE.INC); other programs may use another rule with few values."),
    ("q3", "quartile", "quartile", "third quartile", "Inclusive quartile (R type 7, Excel QUARTILE.INC); other programs may use another rule with few values."),
    ("min", "min", "min", "smallest value", "Smallest value in the stretch."),
    ("max", "max", "max", "largest value", "Largest value in the stretch."),
    ("first", "first", "first", "first value", "Value at the start of the stretch (the first step that overlaps it, or the first sample)."),
    ("last", "last", "last", "last value", "Value at the end of the stretch (the last step that overlaps it, or the last sample)."),
    ("n", "count", "sum", "number of values", "Number of values used (steps or samples with a number)."),
    ("missing", "count", "sum", "values missing", "Number of steps or samples in the stretch that have no number."),
    ("coverage", "share", "coverage_weighted_mean", "share of the stretch with values",
     "Share (0 to 1) of the stretch covered by values, as in the Metrics tab."),
)
SIGNAL_SUFFIXES = tuple(s[0] for s in SIGNAL_STATS)
SIGNAL_COUNT_SUFFIXES = ("n", "missing")

AOI_FIELDS = ("present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms", "fixations_while_present",
              "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits")
AOI_UNITS = {"present_s": "s", "valid_samples_present": "count", "hit_samples": "count", "share_of_view_in_area": "fraction", "gaze_share_fraction": "fraction",
             "dwell_ms": "ms", "fixations_while_present": "count", "total_fixations": "count", "total_fixation_duration_ms": "ms",
             "average_fixation_duration_ms": "ms", "time_to_first_fixation_ms": "ms", "ttff_zero_ms": "ms", "visits": "count", "revisits": "count"}
AOI_STATISTICS = {"share_of_view_in_area": "share", "gaze_share_fraction": "share", "average_fixation_duration_ms": "mean", "time_to_first_fixation_ms": "first",
                  "ttff_zero_ms": "first"}
AOI_POOL = {"present_s": "sum", "valid_samples_present": "sum", "hit_samples": "sum", "dwell_ms": "sum", "fixations_while_present": "sum", "total_fixations": "sum",
            "total_fixation_duration_ms": "sum", "visits": "sum", "revisits": "sum", "share_of_view_in_area": "ratio", "gaze_share_fraction": "ratio",
            "average_fixation_duration_ms": "ratio", "time_to_first_fixation_ms": "first", "ttff_zero_ms": "position"}
AOI_PREFIX = "aoi_"


class Signal(NamedTuple):
    """One signal track of a walk, as the files describe it. `base` is the safe name (see safe_base) that the twelve variables of the signal start with."""
    id: str
    base: str
    label: str
    unit: str
    group: str
    source: str
    align: str
    kind: str


class AreaRow(NamedTuple):
    number: int
    label: str
    values: dict          # AOI_FIELDS -> number | None


class Segment(NamedTuple):
    segment_id: str
    label: str
    kind: str
    start_s: float | None
    end_s: float | None
    start_local: str
    duration_s: float | None
    flag: str
    values: dict          # variable name -> number | None (fixed and signal variables; segments_left_out on the recording row)
    areas: tuple = ()     # AreaRow ...


class Walk(NamedTuple):
    number: int           # walk_no (position in the library)
    key: str              # walk_key ("" only if the key could not be made)
    label: str
    group: str            # "", "A" or "B"
    signals: tuple        # Signal ...
    segments: tuple       # Segment ...
    left_out: int         # saved marks not in `segments`
    problems: tuple = ()  # plain sentences (for the route; the files show them as flags)


def safe_base(signal_id: str) -> str:
    """A name for a signal that every program accepts: lower case, [a-z0-9_] only, starts with a letter, at most MAX_SIGNAL_BASE characters (so that base + "_coverage"
    is at most 32, the limit of Stata and old SPSS). An id that is already like that is kept; anything else is cleaned and, when it was changed or cut, ends in
    "_" + 6 hex characters of the SHA-256 of the original id, so that two ids practically never get the same name. A name that would start like the area-of-interest
    variables ("aoi_") is changed too. Deterministic: the name depends on the id only."""
    sid = str(signal_id)
    clean = re.sub(r"[^a-z0-9_]+", "_", sid.lower()).strip("_")
    clean = re.sub(r"_+", "_", clean)
    if clean and not clean[0].isalpha():
        clean = "s_" + clean
    if clean == sid and clean and len(clean) <= MAX_SIGNAL_BASE and not clean.startswith(AOI_PREFIX):
        return clean
    digest = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:6]
    stem = (clean or "signal")[:MAX_SIGNAL_BASE - 7].rstrip("_") or "signal"
    if stem.startswith(AOI_PREFIX):
        stem = "s_" + stem[:MAX_SIGNAL_BASE - 9]
    return f"{stem}_{digest}"


def final_name(base: str, suffix: str) -> str:
    """base + "_" + suffix, with a leading "v_" when that happens to be a reserved word of SPSS or R (cannot, for the suffixes in use: a guard for the tests)."""
    name = f"{base}_{suffix}"
    return "v_" + name if name in RESERVED else name


def signal_variables(sig: Signal) -> list[Variable]:
    """The twelve variables of one signal track."""
    out = []
    for suffix, statistic, pool, what, definition in SIGNAL_STATS:
        unit = {"n": "count", "missing": "count", "coverage": "fraction"}.get(suffix, sig.unit)
        out.append(Variable(final_name(sig.base, suffix), f"{sig.label}: {what}", unit, sig.group, statistic, sig.source, pool, definition, "long, wide",
                            "No value in the stretch (n = 0), or the stretch lies outside the recording." if suffix not in SIGNAL_COUNT_SUFFIXES + ("coverage",)
                            else "The stretch could not be worked out.", sig.align))
    return out


def fixed_variables() -> list[Variable]:
    return [Variable(n, label, unit, group, statistic, source, pool, definition, "long, wide", missing, "")
            for n, label, unit, group, statistic, pool, definition, missing, _path, source in FIXED] + [LEFT_OUT]


def aoi_variables() -> list[Variable]:
    try:
        from .aoi import DEFINITIONS            # the sentences are the engine's own; lazy, so a broken aoi.py cannot stop the other files
    except Exception:                           # noqa: BLE001
        DEFINITIONS = {}
    caveat = "The drawn areas rest on a match between the gaze position and the camera picture that has not yet been checked on real recordings."
    return [Variable(AOI_PREFIX + f, "Area: " + f.replace("_", " "), AOI_UNITS[f], "Areas of interest", AOI_STATISTICS.get(f, "count" if AOI_UNITS[f] == "count" else "sum"),
                     "gaze and fixations, areas drawn by a person", AOI_POOL[f], DEFINITIONS.get(f, ""), "long",
                     "The area is not in view in the stretch, no counted sample falls in it, or the work for the stretch was too large (flag areas_left_out).", caveat)
            for f in AOI_FIELDS]


def variables_for(walks) -> list[Variable]:
    """All variables of a set of walks, in the order of the files: the fixed ones, the signals (each signal once, in the order the walks first show them), then the
    area-of-interest ones when at least one walk has areas. Raises ValueError if two variables would get the same name (the codebook has one row per variable)."""
    out = fixed_variables()
    seen = set()
    for w in walks:
        for sig in w.signals:
            if sig.id not in seen:
                seen.add(sig.id)
                out += signal_variables(sig)
    if any(seg.areas for w in walks for seg in w.segments):
        out += aoi_variables()
    names = [v.name for v in out]
    if len(set(names)) != len(names):
        raise ValueError("two variables would get the same name")
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------------------------------------------------------------
def check_style(style) -> str:
    if style not in STYLES:
        raise stats.StatsError("The style must be csv or excel_de.")
    return style


def guard(text) -> str:
    """A spreadsheet reads a TEXT cell that starts with = + - @ (or a tab or carriage return) as a formula; a leading apostrophe keeps it text. Called for text
    columns only, by the declared type of the column: a number such as -0.5 is never changed."""
    text = "" if text is None else str(text)
    return "'" + text if text[:1] in FORMULA_START else text


def number_text(x, style: str = DEFAULT_STYLE) -> str:
    """A number as text: its shortest exact form (repr), no apostrophe, no thousands separator; the decimal sign of the style; an empty cell for None, NaN and infinity.
    A bool is refused (it is a bug of the caller, not a number)."""
    if x is None:
        return ""
    if isinstance(x, bool):
        raise TypeError("a number column holds a number, not a bool")
    if isinstance(x, int):
        text = str(x)
    elif isinstance(x, float):
        if not math.isfinite(x):
            return ""
        text = repr(x)
        if text.endswith(".0"):
            text = text[:-2]
        if text == "-0":
            text = "0"
    else:
        raise TypeError("a number column holds a number")
    return text.replace(".", STYLE_INFO[style]["decimal"]) if style != DEFAULT_STYLE else text


def to_csv(header, rows, style: str = DEFAULT_STYLE, number_columns=NUMBER_COLUMNS) -> bytes:
    """The bytes of a CSV file: BOM, header, rows, CRLF. A cell of a column named in `number_columns` is a number or None; every other cell is text (None = empty),
    and a text cell that starts with = + - @ tab CR gets an apostrophe. No row may have more or fewer cells than the header."""
    style = check_style(style)
    numeric = [name in number_columns for name in header]
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=STYLE_INFO[style]["delimiter"], lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        if len(row) != len(header):
            raise ValueError("a row has a different number of cells than the header")
        writer.writerow([number_text(c, style) if num else guard(c) for c, num in zip(row, numeric)])
    return (BOM + out.getvalue()).encode("utf-8")


def read_csv(data: bytes, style: str = DEFAULT_STYLE) -> list[list[str]]:
    """The rows of a file made by to_csv, as text (for the tests and for people who want to check): the BOM is dropped, nothing else is changed."""
    text = data.decode("utf-8")
    if not text.startswith(BOM):
        raise ValueError("no byte-order mark")
    return list(csv.reader(io.StringIO(text[1:], newline=""), delimiter=STYLE_INFO[check_style(style)]["delimiter"]))


# ---------------------------------------------------------------------------------------------------------------------------------
# the tables
# ---------------------------------------------------------------------------------------------------------------------------------
def visible_segment_ids(w: Walk, without_names: bool) -> list[str]:
    """The `segment_id` cell of each stretch of a walk. The id of a saved mark is made by the page from the moment the mark was made ("a" + the time in base 36 +
    a random part), so it tells when the person typed it. A file made 'without names and clock times' therefore numbers the marks instead: annotation:1,
    annotation:2 ... in the order of the walk's stretches (by start time). The recording and the walk keep their ids."""
    if not without_names:
        return [seg.segment_id for seg in w.segments]
    out, n = [], 0
    for seg in w.segments:
        if seg.kind == "annotation":
            n += 1
            out.append(f"annotation:{n}")
        else:
            out.append(seg.segment_id)
    return out


def _walk_cells(w: Walk, seg: Segment, without_names: bool, segment_id: str | None = None) -> list:
    return [w.key, w.number, "" if without_names else w.label, w.group, seg.segment_id if segment_id is None else segment_id, seg.label, seg.kind, seg.start_s, seg.end_s,
            "" if without_names else seg.start_local, seg.duration_s]


def walk_variable_names(w: Walk) -> list[str]:
    """The names of the variables (not the area ones) that a walk has: the fixed ones, segments_left_out, and twelve per signal of the walk."""
    return list(FIXED_NAMES) + [LEFT_OUT.name] + [final_name(sig.base, s) for sig in w.signals for s in SIGNAL_SUFFIXES]


def long_rows(walks, variables=None, *, without_names: bool = False):
    """The rows of tidy_long.csv (without the header): per walk, per stretch, the variables that the walk has in the order of `variables` (default
    variables_for(walks)), then the area-of-interest numbers per area. A variable without a value is a row with an empty value. segments_left_out is only on the
    row of the whole recording."""
    variables = list(variables if variables is not None else variables_for(walks))
    by_name = {v.name: v for v in variables}
    order = [v.name for v in variables if v.files != "long"]
    aoi = [v for v in variables if v.files == "long"]
    for w in walks:
        mine = set(walk_variable_names(w))
        names = [n for n in order if n in mine]
        for seg, segment_id in zip(w.segments, visible_segment_ids(w, without_names)):
            head = _walk_cells(w, seg, without_names, segment_id)
            for n in names:
                if n == LEFT_OUT.name and seg.kind != "recording":
                    continue
                yield head + [None, "", n, seg.values.get(n), by_name[n].unit, seg.flag]
            for area in seg.areas:
                for v in aoi:
                    yield head + [area.number, area.label, v.name, area.values.get(v.name[len(AOI_PREFIX):]), v.unit, seg.flag]


def long_row_count(walks, variables=None) -> int:
    """How many rows long_rows would give (without writing them): for the README, which says when Excel cannot open the file."""
    variables = list(variables if variables is not None else variables_for(walks))
    n_aoi = sum(1 for v in variables if v.files == "long")
    total = 0
    for w in walks:
        names = set(walk_variable_names(w))
        per_stretch = sum(1 for v in variables if v.files != "long" and v.name in names and v.name != LEFT_OUT.name)
        has_left = LEFT_OUT.name in names
        for seg in w.segments:
            total += per_stretch + (1 if has_left and seg.kind == "recording" else 0) + len(seg.areas) * n_aoi
    return total


def wide_columns(variables) -> list[str]:
    """The header of walks_wide.csv: the fixed columns, then every variable that is not an area-of-interest one."""
    return WIDE_FIXED + [v.name for v in variables if v.files != "long"]


def wide_rows(walks, variables=None, *, without_names: bool = False):
    """The rows of walks_wide.csv (without the header): one per walk and stretch; a variable that the walk does not have is an empty cell (segments_left_out is
    only on the row of the whole recording)."""
    variables = list(variables if variables is not None else variables_for(walks))
    names = [v.name for v in variables if v.files != "long"]
    for w in walks:
        for seg, segment_id in zip(w.segments, visible_segment_ids(w, without_names)):
            values = seg.values if seg.kind == "recording" else {k: x for k, x in seg.values.items() if k != LEFT_OUT.name}
            yield _walk_cells(w, seg, without_names, segment_id) + [seg.flag] + [values.get(n) for n in names]


def codebook_rows(variables) -> list[list]:
    """The rows of codebook.csv: one for every column of the long and wide files that is not a variable, then exactly one per variable."""
    rows = []
    for name in LONG_COLUMNS:
        label, definition, files, unit = ID_HELP[name]
        role = "column" if name in FORMAT_COLUMNS else "identifier"
        missing = "Empty only if the key could not be made." if name == "walk_key" else "An empty cell means no value."
        rows.append([name, role, label, unit, "", "", "GazeWake", files, "", definition, missing, ""])
    for v in variables:
        rows.append([v.name, "measure", v.label, v.unit, v.group, v.statistic, v.source, v.files, _pooling_text(v.pool), v.definition, v.missing, v.alignment])
    return rows


POOLING_TEXT = {
    "rate": "Yes: total count divided by total minutes (not the mean of the rates of the stretches).",
    "count_weighted_mean": "Yes: weighted by the number of events (or gaze samples) of each stretch.",
    "coverage_weighted_mean": "Yes: weighted by the minutes that really have data.",
    "sum": "Yes: added up.",
    "ratio": "Yes, from the counts behind it, not from the shares.",
}


def _pooling_text(kind: str) -> str:
    if kind in POOLING_TEXT:
        return POOLING_TEXT[kind]
    return "No: this number of several stretches cannot be worked out from the numbers of the stretches, so the Statistics tab does not combine it."


def codebook_csv(variables, style: str = DEFAULT_STYLE) -> bytes:
    return to_csv(CODEBOOK_COLUMNS, codebook_rows(variables), style, number_columns=())


def long_csv(walks, variables=None, style: str = DEFAULT_STYLE, *, without_names: bool = False) -> bytes:
    return to_csv(LONG_COLUMNS, long_rows(walks, variables, without_names=without_names), style)


def wide_csv(walks, variables=None, style: str = DEFAULT_STYLE, *, without_names: bool = False) -> bytes:
    variables = list(variables if variables is not None else variables_for(walks))
    numbers = NUMBER_COLUMNS | {v.name for v in variables if v.files != "long"}           # every variable is a number; only the declared text columns are guarded
    return to_csv(wide_columns(variables), wide_rows(walks, variables, without_names=without_names), style, number_columns=numbers)


# ---------------------------------------------------------------------------------------------------------------------------------
# README, the R script, the SPSS syntax
# ---------------------------------------------------------------------------------------------------------------------------------
UNTESTED_SENTENCE = ("NOT TESTED: this file was written without R or SPSS being available to run it. Read it, try it on a copy, and tell the person who maintains "
                     "GazeWake what needs to be fixed.")
NOT_CLAIM = (
    "A fixation count, a gaze position or a time on an area shows where the eyes pointed. It does not show what the person noticed, understood or liked.",
    "A sensor value (heart rate, skin temperature, air temperature) is a reading of that sensor. It says nothing about how the person was doing: a rising level may come "
    "from sweating to cool down, from a slope, or from the sun on the sensor.",
    "Wristband, air sensor and weather values line up with the video only to about a minute, so they cannot say what happened second by second.",
    "Area-of-interest numbers rest on a match between the gaze position and the camera picture that has not yet been checked on real recordings, so they may be off "
    "by some distance.",
    "GPS distances can be too long and top speeds too high because of GPS noise.",
    "Walks of the same person are not independent of each other. If a person appears in more than one walk, there are fewer independent walks than rows.",
    "With a handful of walks a difference can easily come from chance. A comparison of a few walks is a first look, not an answer; the Statistics tab shows "
    "how big a difference is and how uncertain it is, and it shows a p-value only when the number of walks allows one.",
)


EXCEL_MAX_ROWS = 1_048_576             # rows of one Excel sheet, the header row included
EXCEL_MAX_COLUMNS = 16_384


def readme_text(style: str, *, n_walks: int, without_names: bool, left_out_total: int = 0, walks_left_out: int = 0, long_rows: int = 0, wide_columns: int = 0) -> str:
    info = STYLE_INFO[check_style(style)]
    lines = [
        "GazeWake export for R, SPSS and Excel",
        "=====================================",
        "",
        f"Made by the Statistics tab of GazeWake. It holds numbers of {n_walks} walk{'s' if n_walks != 1 else ''}, worked out from eye tracker recordings on this PC.",
        "Nothing was sent anywhere.",
        "",
        "THE FILES",
        f"  {FILE_LONG:<18}One row per walk, per stretch of the walk and per variable. The best file for R and for plots.",
        f"  {FILE_WIDE:<18}One row per walk and stretch, one column per variable. Easier to open in Excel and SPSS. It has no area-of-interest numbers",
        f"  {'':<18}(every walk has its own areas); those are in {FILE_LONG}.",
        f"  {FILE_CODEBOOK:<18}One row for every column and every variable: what it is, its unit, how it is worked out, when it is empty, and whether it can be",
        f"  {'':<18}combined from several stretches.",
        f"  {FILE_R:<18}A few lines that read the files into R. NOT TESTED (see below).",
        f"  {FILE_SPSS:<18}Syntax that reads {FILE_WIDE} into SPSS. NOT TESTED (see below).",
        f"  {FILE_README:<18}This text.",
        "",
        "HOW TO READ THEM",
        f"  Style: {info['name']}. The files are UTF-8 with a byte-order mark (Excel needs it) and CRLF line ends.",
        "  Style csv uses a comma between columns and a point in numbers. Style excel_de uses a semicolon and a decimal comma, for Excel with German or Austrian",
        "  settings, which tends to show a comma file in one column. Neither style has been tried in Excel on the project PC.",
        "  An EMPTY cell means there is no value (never NA, never -999). The codebook says why a number can be empty.",
        "  A text cell that starts with = + - or @ has an apostrophe in front (so that a spreadsheet does not read it as a formula). Numbers never have one.",
        "  Quartiles are the inclusive ones (R type 7, Excel QUARTILE.INC); other programs may use another rule with few values.",
        "  Every walk counts once. Do not treat the minutes or gaze samples of several walks as separate cases: they are not independent.",
        f"  At most {MAX_SEGMENTS} stretches per walk are in the files (the whole recording, the walk and the first {MAX_SEGMENTS - 2} saved marks by start time). The variable",
        "  segments_left_out, on the row of the whole recording, says how many were left out" + (f" (together {left_out_total} in this export)." if left_out_total else "."),
        f"  Excel opens at most {EXCEL_MAX_ROWS:,} rows and {EXCEL_MAX_COLUMNS:,} columns in one sheet and drops the rest of a larger file. Use R or SPSS for a file that is larger.",
    ]
    if long_rows >= EXCEL_MAX_ROWS:
        lines.append(f"  THIS {FILE_LONG} HAS {long_rows:,} ROWS: Excel cannot open all of it. Use R or SPSS, or make the file again with fewer walks.")
    if wide_columns > EXCEL_MAX_COLUMNS:
        lines.append(f"  THIS {FILE_WIDE} HAS {wide_columns:,} COLUMNS: Excel cannot open all of it. Use R or SPSS, or make the file again with fewer walks.")
    if walks_left_out:
        lines.append(f"  GazeWake exports at most 40 walks at a time; {walks_left_out} more were left out.")
    lines += [
        "",
        "KEYS",
        "  walk_key  Stable: the key of GazeWake's own annotation (notes) file for the recording (a shortened hash of the recording id, or of a fingerprint of the zip file when it has none; it does not reveal the id). Use it to join",
        "            files made at different times. Two copies of the same export in GazeWake's list have the SAME key: a row is identified by walk_key together with walk_no.",
        "  walk_no   The position in GazeWake's list of recordings. It is NOT stable: it changes when recordings are added or removed.",
        "",
        "PERSONAL DATA",
        "  These files can be personal data. Move them to the protected project folder, delete the copy in the Downloads folder (it may be backed up to a cloud),",
        "  and do not share them outside the team while the participants' consent is not settled.",
    ]
    if without_names:
        lines += ["  This export was made WITHOUT names and clock times: walk_label and start_local are empty, the marks on the timeline are numbered (annotation:1, annotation:2 ...)",
                  "  instead of keeping the id that the page made when they were typed (that id holds the moment of typing), and the files of imported signals are called",
                  "  'Imported file 1', 'Imported file 2' ... (in the order of each walk) instead of by their file names.",
                  "  That does NOT remove the free text that a person typed: the names of marks on the timeline (column segment), the labels of areas (column area) and the",
                  "  column titles of an imported signals file (they are in the labels of the variables) are still in the files. Read them before you share anything: it is a leak risk."]
    else:
        lines += ["  walk_label is the walk's name as GazeWake shows it (participant folder and date) and start_local is a clock time. The name of an imported signals file is part of",
                  "  the names of its variables, of the codebook (columns group and source) and of read_in_SPSS.sps; if a file is named after a person, so are they.",
                  "  The Statistics tab can make the files 'without names and clock times'. Even then the free text that a person typed stays in the files: the names of marks on",
                  "  the timeline (column segment), the labels of areas (column area) and the column titles of an imported signals file. Read it before you share anything: it is a leak risk."]
    lines += ["", "WHAT THESE NUMBERS DO NOT SHOW (please do not write any of this in a report)"]
    lines += [f"  - {s}" for s in NOT_CLAIM]
    lines += ["", "NOT TESTED",
              f"  {FILE_R} and {FILE_SPSS} were written without R or SPSS to run them on. The Excel styles have not been opened in Excel on the project PC.",
              "  The intervals and p-values of the Statistics tab are computed by GazeWake and have not been cross-checked against R."]
    return "\n".join(lines) + "\n"


def _label_text(text: str) -> str:
    return text.replace("'", "''").replace("\r", " ").replace("\n", " ")[:250]


def r_script(style: str) -> str:
    check_style(style)
    reader = "read.csv" if style == "csv" else "read.csv2"
    return "\n".join([
        f"# {FILE_R}",
        f"# {UNTESTED_SENTENCE}",
        "#",
        "# Put this file in the same folder as the CSV files and set the working directory to that folder",
        "# (RStudio: Session > Set Working Directory > To Source File Location).",
        "",
        f'long     <- {reader}("{FILE_LONG}", fileEncoding = "UTF-8-BOM", stringsAsFactors = FALSE)',
        f'wide     <- {reader}("{FILE_WIDE}", fileEncoding = "UTF-8-BOM", stringsAsFactors = FALSE)',
        f'codebook <- {reader}("{FILE_CODEBOOK}", fileEncoding = "UTF-8-BOM", stringsAsFactors = FALSE)',
        "",
        "# An empty cell is read as NA in a number column. Look at the codebook to see why a number can be empty.",
        "str(long)",
        "",
        '# One number per walk, for example the fixations per minute of the walk (the row called "The walk"):',
        'walk_rows <- subset(long, kind == "walk" & variable == "fixations_per_min")',
        "summary(walk_rows$value)",
        "",
        "# Every walk counts once. Do not average the minutes or gaze samples of several walks as if each were an independent case.",
        "",
    ])


def spss_syntax(style: str, variables) -> str:
    """The SPSS syntax that reads walks_wide.csv: every column of the file is declared once (text as A<width>, numbers as F16.8) and labelled from the codebook."""
    check_style(style)
    info = STYLE_INFO[style]
    cols = wide_columns(list(variables))
    widths = {"walk_key": 16, "walk_label": 80, "group": 4, "segment_id": 64, "segment": 250, "kind": 12, "start_local": 32, "flag": 250}
    declared = []
    for name in cols:
        if name in widths:
            declared.append(f"    {name} A{widths[name]}")
        elif name == "walk_no":
            declared.append(f"    {name} F6.0")
        else:
            declared.append(f"    {name} F16.8")
    labels = {r[0]: r[2] for r in codebook_rows(list(variables))}
    lines = [
        f"* {FILE_SPSS}.",
        f"* {UNTESTED_SENTENCE}",
        "* Put this file in the same folder as the CSV files and make that folder the current one (File > Change Directory, or the CD command).",
        "",
    ]
    if style == "excel_de":
        lines += ["SET DECIMAL=COMMA.", ""]
    lines += [
        "GET DATA",
        "  /TYPE=TXT",
        f"  /FILE='{FILE_WIDE}'",
        "  /ENCODING='UTF8'",
        f"  /DELIMITERS=\"{info['delimiter']}\"",
        "  /QUALIFIER='\"'",
        "  /ARRANGEMENT=DELIMITED",
        "  /FIRSTCASE=2",
        "  /VARIABLES=",
        *declared,
        "  .",
        "EXECUTE.",
        "",
        "VARIABLE LABELS",
        *[f"  {name} '{_label_text(labels.get(name, name))}'" for name in cols],
        "  .",
        "EXECUTE.",
        "",
        "* An empty cell is read as system-missing. See the codebook for why a number can be empty.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------------------------
# the bundle
# ---------------------------------------------------------------------------------------------------------------------------------
SAFE_MEMBER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}")


def build_zip(members) -> bytes:
    """A zip of (name, bytes) in the given order: fixed time stamp, fixed attributes, one compression level, so that two builds of the same members give the same
    bytes. A name must be a plain file name (no folder, no drive, no "..")."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, data in members:
            if not SAFE_MEMBER.fullmatch(name) or ".." in name:
                raise ValueError("a member of the bundle must have a plain file name")
            info = zipfile.ZipInfo(name, BUNDLE_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3                          # the default differs between Windows and the others
            info.external_attr = 0o644 << 16
            zf.writestr(info, data, compresslevel=6)
    return out.getvalue()


def build_bundle(walks, style: str = DEFAULT_STYLE, *, without_names: bool = False, walks_left_out: int = 0) -> bytes:
    """bundle.zip: README.txt, tidy_long.csv, walks_wide.csv, codebook.csv, read_in_R.R, read_in_SPSS.sps. Contains no clock time of the build, so two builds of the
    same walks are byte for byte the same."""
    walks = list(walks)
    variables = variables_for(walks)
    files = {
        FILE_README: readme_text(style, n_walks=len(walks), without_names=without_names, left_out_total=sum(w.left_out for w in walks), walks_left_out=walks_left_out,
                                 long_rows=long_row_count(walks, variables), wide_columns=len(wide_columns(variables))).encode("utf-8"),
        FILE_LONG: long_csv(walks, variables, style, without_names=without_names),
        FILE_WIDE: wide_csv(walks, variables, style, without_names=without_names),
        FILE_CODEBOOK: codebook_csv(variables, style),
        FILE_R: r_script(style).encode("utf-8"),
        FILE_SPSS: spss_syntax(style, variables).encode("utf-8"),
    }
    return build_zip([(n, files[n]) for n in BUNDLE_MEMBERS])


# ---------------------------------------------------------------------------------------------------------------------------------
# the values of one signal in one stretch (the descriptive table), and the parts for pooling
# ---------------------------------------------------------------------------------------------------------------------------------
def signal_values(track, t0_ms: float, t1_ms: float) -> tuple[list[float], int]:
    """(the values the Metrics tab uses for this signal in the stretch [t0, t1), how many steps or samples there are in it). The stretch is the one metrics.compute
    reports as its window (already cut to the recording). The rule is metrics._step_stats / metrics._line_stats, written out again: a STEP track (value i holds for
    [t_i, t_i + dt)) uses the finite values of the steps that overlap the stretch; a LINE track the finite samples with t0 <= t < t1. tests/test_stats_routes.py pins
    n and the mean against metrics.compute for stretches with partial steps."""
    t, v = track.t_ms, track.v
    if track.kind == "step" and track.dt_ms is not None and math.isfinite(track.dt_ms) and track.dt_ms > 0:
        dt = float(track.dt_ms)
        lo, hi = bisect.bisect_right(t, t0_ms - dt), bisect.bisect_left(t, t1_ms)
        values, expected = [], 0
        for i in range(lo, hi):
            if min(t[i] + dt, t1_ms) - max(t[i], t0_ms) <= 0:
                continue
            expected += 1
            if v[i] - v[i] == 0.0:
                values.append(float(v[i]))
        return values, expected
    lo, hi = bisect.bisect_left(t, t0_ms), bisect.bisect_left(t, t1_ms)
    chunk = v[lo:hi]
    return [float(x) for x in chunk if x - x == 0.0], hi - lo


def signal_row(track, window: dict, computed: dict | None) -> dict:
    """The descriptive row of one signal in one stretch. `computed` is the signal's row of metrics.compute for the same stretch (None: no row). n, mean, coverage,
    smallest, largest, first and last are carried over from it unchanged, so the table has ONE mean per signal and stretch (for a step track it is weighted by
    the overlap of each step with the stretch; sd, median and the quartiles count each step once). Only the spread statistics are worked out here, from the same
    values. If the count of those values were not the count of the Metrics tab, they are left empty rather than shown beside a different n."""
    out = {"id": track.id, "label": track.label, "unit": track.unit, "group": track.group, "source": track.source, "kind": track.kind,
           "n": 0, "missing": 0, "coverage": None, "mean": None, "sd": None, "median": None, "q1": None, "q3": None, "min": None, "max": None, "first": None, "last": None,
           "mean_weighted_by_time": track.kind == "step"}
    if computed is None:
        return out
    values, expected = signal_values(track, window["t0_ms"], window["t1_ms"])
    d = stats.describe(values, expected)
    n = computed.get("n", 0)
    out.update(n=n, missing=max(0, expected - n), coverage=computed.get("coverage_fraction"), mean=computed.get("mean"), min=computed.get("min"),
               max=computed.get("max"), first=computed.get("first"), last=computed.get("last"))
    if d["n"] == n and n > 0:
        out.update(sd=d["sd"], median=d["median"], q1=d["q1"], q3=d["q3"])
    return out


def signal_cells(row: dict, sig: Signal) -> dict:
    """variable name -> number for the twelve variables of a signal, from a signal_row."""
    return {final_name(sig.base, s): row.get(k) for s, k in (("mean", "mean"), ("sd", "sd"), ("median", "median"), ("q1", "q1"), ("q3", "q3"), ("min", "min"),
                                                             ("max", "max"), ("first", "first"), ("last", "last"), ("n", "n"), ("missing", "missing"), ("coverage", "coverage"))}


def _dig(obj, path):
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


# The one place that tells "the export has no such table / no such route" from "there is one, and nothing happened in this stretch". metrics.compute reports a count
# of 0 for both, but says so in its notes (and only there: a rate is None in a stretch under 5 seconds even when the table exists). A count of an absent table is
# written as an empty cell, as the codebook says; and it is never pooled as "no events".
TABLE_OF = {"fixation_count": "fixations", "fixations_per_min": "fixations", "fixation_mean_ms": "fixations", "saccade_count": "saccades",
            "blink_count": "blinks", "blinks_per_min": "blinks", "blink_mean_ms": "blinks"}
NO_ROUTE_NOTE_START = "This recording has no phone GPS route"


def table_absent(m: dict, kind: str) -> bool:
    """True when the metrics answer says that the export has no table of `kind` (fixations, saccades or blinks)."""
    needle = f"This recording has no table of {kind}"
    return any(isinstance(n, str) and n.startswith(needle) for n in (m.get("notes") or ()))


def route_absent(m: dict) -> bool:
    """True when the metrics answer says that the recording has no phone GPS route."""
    return any(isinstance(n, str) and n.startswith(NO_ROUTE_NOTE_START) for n in (m.get("notes") or ()))


def cell_value(m: dict, name: str):
    """The number of the fixed variable `name` in a metrics.compute answer, None when the table or the route behind it is absent."""
    kind = TABLE_OF.get(name)
    if (kind is not None and table_absent(m, kind)) or (name == "route_fixes" and route_absent(m)):
        return None
    return _dig(m, FIXED_PATHS[name])


def metric_cells(m: dict) -> dict:
    """variable name -> number for the fixed variables, from a metrics.compute answer (an empty cell for a count of events or fixes that do not exist)."""
    return {name: cell_value(m, name) for name in FIXED_PATHS}


def pool_part(name: str, kind: str, m: dict) -> dict:
    """The numbers of one stretch (a metrics.compute answer `m`) that stats.pool needs for the fixed variable `name` of pooling kind `kind`.
    Rates come from the COUNT and the minutes, never from the rate field (which is None in a stretch under 5 seconds even when the table exists). An export without
    that table has a count of 0 in metrics, which must not be pooled as "no events": cell_value gives None for it (the part is then marked missing), at any length
    of the stretch."""
    minutes = (_dig(m, ("window", "duration_s")) or 0.0) / 60.0
    if kind == "sum":
        return {"value": cell_value(m, name)}
    if kind == "rate":
        return {"count": cell_value(m, RATE_COUNT_NAME[name]), "minutes": minutes}
    if kind == "count_weighted_mean":
        return {"value": _dig(m, FIXED_PATHS[name]), "count": _dig(m, COUNT_OF[name])}
    if kind == "coverage_weighted_mean":
        if name == "route_coverage_fraction":
            return {"value": _dig(m, FIXED_PATHS[name]), "coverage": 1.0, "minutes": minutes}
        return {"value": _dig(m, FIXED_PATHS[name]), "coverage": _dig(m, ("route", "coverage_fraction")), "minutes": minutes}
    return {"value": _dig(m, FIXED_PATHS[name])}          # a kind that cannot be pooled: only meaningful for a walk that is one stretch


def compare_variables() -> list[dict]:
    """The fixed variables a comparison of walks may use, for the picker: name, label, unit, group, whether they can be pooled from several stretches."""
    return [{"name": n, "label": label, "unit": unit, "group": group, "poolable": stats.poolable(pool), "pooling": _pooling_text(pool), "definition": definition}
            for n, label, unit, group, _s, pool, definition, _m, _p, _src in FIXED]


def pool_kind(name: str) -> str | None:
    for f in FIXED:
        if f[0] == name:
            return f[5]
    return None
