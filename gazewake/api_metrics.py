"""The routes of the segment metrics (docs/FEATURES_SPEC.md section 1). Importing this module registers them (see routes.py) and tells the page that
the "metrics" feature exists.

    GET api/rec/<rid>/metrics?t0=<ms>&t1=<ms>               the numbers of one stretch (gazewake.metrics.compute)
    GET api/rec/<rid>/gazemap?t0=<ms>&t1=<ms>&bins=32x24   where the eyes went in one stretch (gazewake.metrics.gaze_density)
    GET api/rec/<rid>/export/segments.csv                   one flat row per segment: the whole recording, the walk, every saved annotation

t0 and t1 are milliseconds since the recording start. When they are left out the stretch is the counted walk (the walk cut to the recording, see
metrics.walk_window), or the whole recording when it has none (a single missing one is replaced by the matching end of that default). When the walk is
not counted as a whole, because it lies outside the recording (for example after a wrong time shift of the phone GPS) or only partly inside it, the
answer says so in a plain note. A stretch whose end is not after its start is answered with 400 and a plain sentence; one that reaches outside the
recording is cut to it (the answer says so). `bins` is `<columns>x<rows>`, each from 4 to 128.

segments.csv (UTF-8 with a byte-order mark, CRLF line ends, standard quoting; numbers with a point, an empty cell = no data; a TEXT cell that starts
with = + - @ or a tab / carriage return gets a leading apostrophe against spreadsheet formulas, a number is never changed). The header is the same for
every row:

  segment_id      recording | walk | annotation:<id>
  segment         "Whole recording", "The walk", or the annotation's label
  kind            recording | walk | annotation
  lane            the annotation's lane (empty for the other rows)
  note            the annotation's note (empty for the other rows)
  start_video_s, end_video_s     the stretch the numbers describe, seconds on the video clock (cut to the recording)
  start_local, end_local         the same, as local clock time in ISO 8601 with the UTC offset
  duration_s      length of that stretch in seconds
  window_note     what is special about the stretch: a mark without an end uses the 5 seconds after it; a stretch outside the recording is cut;
                  the recording has no walk; the walk lies (partly) outside the recording (the row then holds the counted part, or the whole
                  recording when nothing of the walk lies inside it, and the note says so)
  gaze_samples, worn_fraction, valid_fraction
  fixation_count, fixations_per_min, fixation_mean_ms, fixation_median_ms
  saccade_count, saccade_mean_amplitude_deg, saccade_mean_peak_velocity_px_s
  blink_count, blinks_per_min, blink_mean_ms
  pupil_left_mm, pupil_right_mm
  gaze_mean_x_px, gaze_mean_y_px, gaze_sd_x_px, gaze_sd_y_px     (sample standard deviation, n - 1)
  route_fixes, route_coverage_fraction, route_distance_m, route_mean_speed_ms, route_max_speed_ms
  then, for every signal track of the recording (its id from the viewer's list of signals, without the eye tracker's own pupil lines: their numbers
  are pupil_left_mm and pupil_right_mm), six columns:
  <id>_mean, <id>_min, <id>_max, <id>_first, <id>_last, <id>_coverage
The definitions of all numbers are in gazewake/metrics.py. The notes the page shows under the numbers are not part of the file.
"""
from __future__ import annotations

import csv
import io

from . import metrics, routes
from .neon import NeonError
from .routes import HttpError, Request, Response, route

routes.feature("metrics")

RID = r"(?P<rid>[0-9a-f]{16})"
LIMIT_MS = 1e10                                    # about 115 days: more than any recording (the annotation store uses the same bound)
FILE_NAME = "gazewake_segments.csv"
SEGMENT_COLUMNS = ["segment_id", "segment", "kind", "lane", "note", "start_video_s", "end_video_s", "start_local", "end_local", "duration_s", "window_note"]
# (column, path into the metrics JSON)
METRIC_COLUMNS = [
    ("gaze_samples", ("eye", "gaze_samples")), ("worn_fraction", ("eye", "worn_fraction")), ("valid_fraction", ("eye", "valid_fraction")),
    ("fixation_count", ("eye", "fixations", "count")), ("fixations_per_min", ("eye", "fixations", "per_minute")),
    ("fixation_mean_ms", ("eye", "fixations", "mean_duration_ms")), ("fixation_median_ms", ("eye", "fixations", "median_duration_ms")),
    ("saccade_count", ("eye", "saccades", "count")), ("saccade_mean_amplitude_deg", ("eye", "saccades", "mean_amplitude_deg")),
    ("saccade_mean_peak_velocity_px_s", ("eye", "saccades", "mean_peak_velocity_px_s")),
    ("blink_count", ("eye", "blinks", "count")), ("blinks_per_min", ("eye", "blinks", "per_minute")), ("blink_mean_ms", ("eye", "blinks", "mean_duration_ms")),
    ("pupil_left_mm", ("eye", "pupil_mm", "left")), ("pupil_right_mm", ("eye", "pupil_mm", "right")),
    ("gaze_mean_x_px", ("eye", "gaze_px", "mean_x")), ("gaze_mean_y_px", ("eye", "gaze_px", "mean_y")),
    ("gaze_sd_x_px", ("eye", "gaze_px", "sd_x")), ("gaze_sd_y_px", ("eye", "gaze_px", "sd_y")),
    ("route_fixes", ("route", "fixes")), ("route_coverage_fraction", ("route", "coverage_fraction")), ("route_distance_m", ("route", "distance_m")),
    ("route_mean_speed_ms", ("route", "mean_speed_ms")), ("route_max_speed_ms", ("route", "max_speed_ms")),
]
SIGNAL_COLUMNS = (("mean", "mean"), ("min", "min"), ("max", "max"), ("first", "first"), ("last", "last"), ("coverage", "coverage_fraction"))   # (suffix, key)

POINT_NOTE = metrics.SEGMENT_POINT_NOTE                  # the sentences and the list of stretches live in metrics.segment_windows (one source for every export)
CLIPPED_NOTE = metrics.SEGMENT_CLIPPED_NOTE
OUTSIDE_NOTE = metrics.SEGMENT_OUTSIDE_NOTE
NO_WALK_NOTE = metrics.SEGMENT_NO_WALK_NOTE


def _cell(text: str) -> str:
    """A spreadsheet reads a text cell that starts with = + - @ (or a tab / carriage return) as a formula; a leading apostrophe keeps it text
    (the same rule as annotations.csv, written out again on purpose: the files do not depend on each other)."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _number(x) -> str:
    """A number as plain text with a point and at most six decimals; no data (None) is an empty cell."""
    if x is None:
        return ""
    if isinstance(x, int):
        return str(x)
    text = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _seconds(ms) -> str:
    return "" if ms is None else f"{ms / 1000.0:.3f}"


def _stretch(req: Request, session) -> tuple[float, float, str | None]:
    """(start, end, the sentence about the walk or None). A missing t0 / t1 is the matching end of the default stretch (metrics.default_window: the counted
    walk, else the whole recording); the sentence (metrics.walk_note) is given only when such a default was used, and only if the walk is not counted
    as a whole."""
    first, last = metrics.default_window(session)
    defaulted = req.query.get("t0") in (None, "") or req.query.get("t1") in (None, "")
    return (req.num("t0", first, -LIMIT_MS, LIMIT_MS), req.num("t1", last, -LIMIT_MS, LIMIT_MS), metrics.walk_note(session) if defaulted else None)


@route("GET", r"api/rec/" + RID + r"/metrics")
def metrics_route(req: Request) -> Response:
    session = req.session()
    t0, t1, walk_note = _stretch(req, session)
    try:
        result = metrics.compute(session, t0, t1)
        if walk_note and walk_note not in result["notes"]:
            result["notes"].insert(0, walk_note)                 # first: it explains which stretch the numbers describe
        return Response.json(result)
    except ValueError as e:                                  # a stretch that ends before it starts: the message is a plain sentence
        raise HttpError(400, str(e)) from None
    except NeonError as e:
        raise HttpError(500, str(e)) from None


def _bins(req: Request) -> tuple[int, int]:
    raw = req.query.get("bins")
    if raw is None or raw == "":
        return 32, 24
    parts = raw.lower().split("x")
    lo, hi = metrics.BINS_MIN, metrics.BINS_MAX
    if len(parts) == 2 and all(p.isascii() and p.isdigit() and 1 <= len(p) <= 3 for p in parts) and all(lo <= int(p) <= hi for p in parts):
        return int(parts[0]), int(parts[1])
    raise HttpError(400, f"The grid must be written like 32x24, with {lo} to {hi} cells in each direction.")


@route("GET", r"api/rec/" + RID + r"/gazemap")
def gazemap_route(req: Request) -> Response:
    session = req.session()
    t0, t1, walk_note = _stretch(req, session)
    bins = _bins(req)
    try:
        result = metrics.gaze_density(session, t0, t1, bins)
        if walk_note:
            result["note"] = walk_note + " " + result["note"]
        return Response.json(result)
    except ValueError as e:
        raise HttpError(400, str(e)) from None
    except NeonError as e:
        raise HttpError(500, str(e)) from None


# ---------------------------------------------------------------------------------------------------------------------------------
# segments.csv
# ---------------------------------------------------------------------------------------------------------------------------------
def _dig(obj, path):
    for key in path:
        obj = obj[key]
    return obj


def _segment_rows(session, items: list[dict], track_ids: list[str]) -> list[list[str]]:
    """The rows of segments.csv (without the header): the recording, the walk, and the annotations in time order (the stretches come from metrics.segment_windows)."""
    rows = []
    for seg in metrics.segment_windows(session, items):
        head = [_cell(seg.segment_id), _cell(seg.label), seg.kind, _cell(seg.lane), _cell(seg.note)]
        if seg.cut is None:                                      # no stretch to count (no walk, or an empty recording): the row says so
            rows.append(head + [""] * 5 + [_cell(seg.window_note)] + [""] * (len(METRIC_COLUMNS) + len(SIGNAL_COLUMNS) * len(track_ids)))
            continue
        m = metrics.compute(session, *seg.window)
        w = m["window"]
        times = [_seconds(w["t0_ms"]), _seconds(w["t1_ms"]), w["start_local"] or "", w["end_local"] or "", _number(w["duration_s"])]
        by_id = {s["id"]: s for s in m["signals"]}
        cells = [_number(_dig(m, path)) for _, path in METRIC_COLUMNS]
        for tid in track_ids:
            stats = by_id.get(tid, {})
            cells += [_number(stats.get(key)) for _, key in SIGNAL_COLUMNS]
        rows.append(head + times + [_cell(seg.window_note)] + cells)
    return rows


def segments_header(track_ids: list[str]) -> list[str]:
    """The header of segments.csv for a recording with these signal tracks."""
    return SEGMENT_COLUMNS + [name for name, _ in METRIC_COLUMNS] + [_cell(f"{tid}_{suffix}") for tid in track_ids for suffix, _ in SIGNAL_COLUMNS]


@route("GET", r"api/rec/" + RID + r"/export/segments\.csv")
def segments_route(req: Request) -> Response:
    session = req.session()
    items = req.store().items()
    track_ids = [t.id for t in metrics.signal_tracks(session)]
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(segments_header(track_ids))
    try:
        writer.writerows(_segment_rows(session, items, track_ids))
    except NeonError as e:
        raise HttpError(500, str(e)) from None
    return Response.csv("﻿" + out.getvalue(), FILE_NAME)
