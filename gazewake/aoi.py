"""Areas of interest: hand-keyframed polygons on the scene-camera picture, and the numbers about the gaze inside them (docs/FEATURES_SPEC.md, AOI).

A PURE module: no file, no network, no server, no global that caches anything between calls or between sessions. Every function works on the arrays a
Session already holds (the same arrays gazewake/metrics.py reads) and on the areas it is handed. Any number of threads may call it at the same time. The
caller keeps the expensive pieces: ONE valid-sample index per session (`build_index`, immutable, so it can be built once under a lock and shared) and the
compiled areas of one saved document (`compile_areas`).

    build_index(session)                              -> ValidIndex     built once per session (about a second for a two-hour recording)
    compile_areas(list_of_area_dicts)                 -> tuple[Area]    ValueError (a plain sentence) for a shape the engine cannot compute with
    compute(session, areas, t0_ms, t1_ms, index=None) -> dict           the numbers of every area for one stretch (the "aoi metrics" JSON)
    heat_map(session, area, t0_ms, t1_ms, bins, index=None) -> dict     where the gaze points inside ONE area fell on the picture (picture frame only)
    refusal(index, areas, t0_ms, t1_ms)               -> str | None     a plain sentence when the stretch is too big to compute, else None
    work_estimate(index, areas, t0_ms, t1_ms)         -> int            the number the refusal is based on (bisect only, no scanning)
    presence_samples(index, area, t0_ms, t1_ms)       -> int            the valid samples that fall when ONE area is in view (work = this x corner_weight(area))
    clip_window(duration_ms, t0_ms, t1_ms)            -> Window         the stretch cut to the recording, exactly as metrics.compute cuts it
    shape_at(area, t_ms) / contains(area, t_ms, x, y) / present_at(area, t_ms) / presence_runs(area) / point_in_polygon(points, x, y)
    area_note(area, present_s, valid_samples_present) -> str | None     the plain sentence for an area whose zeros must not be read as "nothing happened" (not in view, ...)
    display_name(label) -> str                        the label, or "(no label)" when it is empty or holds nothing a person can see
    DEFINITIONS, AREA_FIELDS, HOW_COMPUTED, CLOUD_NAMES, BLINK_NOTE, TOO_BIG_NOTE, MAX_PRESENCE_SAMPLES, TooMuchWork, and the document limits (MAX_AREAS ...)

THE CLOCK. Every time is milliseconds since the recording start t0 (neon.start_ns: info.json start_time, or the first video frame when the two differ by more
than a millisecond; docs/INTERFACES.md section 0). A keyframe's `t_ms` is the time stamp of the video frame that was SHOWING when the shape was set, on the
same clock as `Gaze.t_ms` (= (timestamp_ns - start_ns) / 1e6), the video frame stamps (`world_ms`) and the fixation times. The user's Alignment shifts never move
a keyframe: video, gaze and fixations are one clock, only the phone's GPS and the wristband are shifted.

THE DOCUMENT (the saved file aoi_<key>.json holds it; the store checks ids, labels, byte sizes, coordinate ranges and unknown fields, the engine checks only what
its arithmetic needs: finite numbers, 3 to 24 corner points, the same number of points in every keyframe of an area, strictly increasing `t_ms`):
    {"version": 1, "revision": n, "scene_px": [W, H],
     "areas": [{"id": "a1b2c3", "label": "Shop window", "keyframes": [{"t_ms": 1500.0, "gap_after": false, "points": [[x, y], ...]}, ...]}, ...]}
Coordinates are pixels of the scene-camera picture ((0, 0) = top left, y grows downward, the same pixels as the gaze samples). Limits (aoi_store.py keeps equal copies of
them, because the store must not import the engine; tests/test_aoi_store.py pins the two together): MAX_AREAS = 30, MIN_POINTS..MAX_POINTS = 3..24 points per shape, compact JSON at most MAX_DOCUMENT_BYTES = 900,000 bytes (byte-based: there is no
cap on the number of keyframes), a label at most LABEL_MAX_CHARS = 60 characters without control characters, an id matching ID_PATTERN, points rounded to 0.1 px,
`t_ms` to 0.001 ms, coordinates within [-W, 2W] x [-H, 2H] (an area may reach outside the picture; a hit still needs the gaze sample inside the picture).

THE SHAPE AT A TIME. By TIMESTAMP, never by frame index (the frame rate is not constant): between two neighbouring keyframes every corner moves in a straight
line, p(t) = a + (b - a) * f with f = (t - t_a) / (t_b - t_a). A sample exactly at a keyframe time gets exactly that keyframe's corners, and two keyframes with
identical corners give a shape that does not change by a single bit (so "same shape for the whole stretch" is exactly static).

PRESENCE ("in view"). An area exists only from its first to its last keyframe (closed interval, no extrapolation, no hold): before the first keyframe and after
the last one it is absent. A keyframe with gap_after = true means: the area is out of view from the instant after that keyframe until the next keyframe (no
interpolation across the gap); the keyframe's own instant still counts as in view. So an area has one or more RUNS [first, last] of consecutive keyframes
(`presence_runs`); a run of one keyframe is in view at that single instant. gap_after on the LAST keyframe has no effect. `present_s` is the total length of the
runs inside the stretch.

POINT IN A SHAPE (even-odd rule; concave and self-intersecting shapes work, a self-intersecting one is read by the even-odd rule, so an overlapped part is
outside and the pinch point itself follows the same edge rule). A ray runs from the point towards +x. An edge whose ends are (x1, y1), (x2, y2) with y1 < y2 is
crossed when y1 <= y < y2 and x < x1 + (x2 - x1) * (y - y1) / (y2 - y1); the point is inside when the number of crossed edges is odd. Horizontal edges are never
crossed. Every edge is evaluated from its lower end (smaller y), whatever the order of the corners, so two shapes that share an edge compute the very same number
for it. What this means for points exactly ON the outline: the side of the shape that has the interior to its RIGHT (and the upper edge, smaller y) counts, the
side with the interior to its left (and the lower edge, larger y) does not. For a rectangle: x0 <= x < x1 and y0 <= y < y1; the corner (x0, y0) is inside, the other
three corners are outside. For ANY shape this rule gives: a point on an edge that two IDENTICAL static neighbours share is counted by exactly one of them (the one
on the right-hand side of that edge, or the lower one when the edge is horizontal), so adjacent areas that tile a surface never count one gaze point twice and
never lose one. A shape with no area (all corners on one line, or on one point) contains nothing. Moving neighbours are interpolated separately, so a point on the
edge between two MOVING areas may be counted by neither or by both (floating-point rounding); areas that overlap each count a point that lies inside both.

VALID SAMPLE (exactly as metrics.gaze_density counts a sample onto the gaze map): the glasses are worn (worn != 0), the sample is not in a blink (a table without a
blink column has none), x and y are finite, and 0 <= x < width_px and 0 <= y < height_px. A sample in a blink is never counted, even when its (meaningless) position
lies inside the outline; the browser cannot see the blink flag, so every hit test happens here, on the server.

THE STRETCH (window). [t0, t1) in ms since the recording start, cut to the recording exactly as metrics.compute cuts it (`clip_window`; a stretch outside the
recording counts nothing and says so). A gaze sample belongs to the stretch when t0 <= t < t1; a fixation, when it STARTS in the stretch.

PER AREA AND STRETCH (the names of AREA_FIELDS; DEFINITIONS holds one line for each):
* present_s                   seconds in view inside the stretch.
* valid_samples_present       valid samples of the stretch that fall at a moment when the area is in view.
* hit_samples                 of those, the samples whose position lies inside the shape AT THE SAMPLE'S OWN TIME.
* share_of_view_in_area      hit_samples / valid_samples_present (None when there is no such sample): of the samples that fall while the area is in view, the share
                              whose gaze point is inside it. (Not called "hit rate": in the Pupil Cloud documentation that is a share across several recordings.)
* gaze_share_fraction         hit_samples / all valid samples of the stretch (None when there is none), in view or not.
* dwell_ms                    the sum over the hit samples of their WEIGHT. The weight of a sample is the time to the NEXT sample of the whole recording (any
                              sample, valid or not), at most CAP = max(20 ms, 4 x the median gap between consecutive samples of the whole recording), so a hole in
                              the data (the tracker was off for a second) is not counted as time on the area. The last sample of the recording has no next sample
                              and gets the median gap. A weight belongs to the SAMPLE, not to the stretch, so the dwell of two adjacent stretches adds up to the
                              dwell of both together (the weight of a stretch's last sample may reach up to CAP into the next stretch). A recording with fewer than
                              2 samples has no gap: the median is taken as DEFAULT_PERIOD_MS (5 ms, the 200 Hz of the Neon).
* total_fixations             fixations that START in the stretch, whose centre lies inside the picture, and that are IN: the area is in view at the fixation's
                              MIDPOINT (start + end) / 2 and the centre lies inside the shape at that instant. (The camera moves with the head, so a long fixation on
                              a moving thing may be only partly inside the area; each fixation is tested once, at its middle.)
* total_fixation_duration_ms  the sum of the durations of the IN fixations (the whole fixation counts, even the part after the stretch ends). None, with the
                              sentence TOO_BIG_NOTE in `notes`, when the durations are so large (a damaged table) that no number can hold the sum.
* average_fixation_duration_ms  that sum divided by total_fixations (None when there is none, or when the sum is None).
* fixations_while_present     fixations that start in the stretch with the centre inside the picture and whose midpoint falls when the area is in view.
* time_to_first_fixation_ms   TTFF = (start of the FIRST IN fixation, by start time) - ttff_zero_ms, never below 0 (an IN fixation that began before the area came
                              into view gives 0); None when there is no IN fixation.
* ttff_zero_ms                "TTFF zero": the later of the start of the stretch and the first moment the area is in view inside the stretch (ms since the
                              recording start); None when the area is never in view in the stretch. A walk has no stimulus onset, so this is NOT the zero of a
                              Pupil Cloud report (which counts from the start of the recording's stimulus).
* visits, revisits            take the fixations that start in the stretch in time order. A fixation with no finite centre is skipped (it neither counts nor
                              ends a visit). Every other fixation is either IN or not (a fixation elsewhere, outside the picture, or at a moment when the area is out
                              of view, is not IN). A VISIT is a maximal run of consecutive IN fixations; visits = their number; revisits = max(0, visits - 1) (a
                              return after at least one fixation elsewhere). A blink is not a fixation, so it does not end a visit. There is no time limit: a
                              long stretch with the glasses off between two IN fixations does not end a visit (a documented limit).
Nothing returned is ever NaN or infinite.

PERFORMANCE (pure Python). `build_index` makes, once per session, compact arrays of the VALID samples only (time, x, y, weight) with `bisect`-friendly sorted
times. `compute` loops only over each area's presence runs that meet the stretch (found by bisect on the run bounds, so thousands of gaps cost no more than none): bisect finds the samples of each run and of each pair of neighbouring keyframes; a sample is
rejected with four comparisons against the bounding box of the pair's corners (the interpolated shape always lies inside it) before anything is interpolated;
a pair of identical keyframes uses its corners as they are; only the survivors are interpolated and ray-tested. Fixations are tested one by one (thousands).
A request is refused BEFORE any scanning when the WORK exceeds MAX_PRESENCE_SAMPLES: the sum, over the areas, of the valid samples that fall in the area's presence
runs inside the stretch, each area's count multiplied by a weight for its corners (1 for up to 8 corners, 2 for up to 16, 3 for up to 24: a shape with many corners costs
more per sample). `refusal` gives the plain sentence, `compute` raises TooMuchWork; both cost a few bisects per area. The comment at MAX_PRESENCE_SAMPLES and
tests/test_aoi.py hold the measurements the number rests on.

NAMES. The columns are GazeWake's OWN names (above), so that a file is not mistaken for a Pupil Cloud aoi_metrics.csv. Where a name has a rough counterpart in
the Cloud documentation it is listed in CLOUD_NAMES (read from the documentation, not from a file; the definitions differ: TTFF zero, the fixation midpoint rule,
the capped sample weights and the single-recording share_of_view_in_area are GazeWake's own; the share is NOT named "hit rate" on purpose, because in the
Pupil documentation that word means a share across several participants). The left column holds the NAME OF THE CSV COLUMN (api_aoi.AREA_COLUMNS; the key of the
metrics JSON is `label`, the CSV column is `area_label`; tests/test_aoi.py (Wording) pins that every key here is a column of the file):
    GazeWake (CSV column)            Pupil Cloud (aoi_metrics.csv, as documented)
    area_label                       aoi label
    total_fixations                  total fixations
    total_fixation_duration_ms       total fixation duration [ms]
    average_fixation_duration_ms     average fixation duration [ms]
    time_to_first_fixation_ms        time to first fixation [ms]
    everything else                  no counterpart
"""
from __future__ import annotations

import array
import bisect
import itertools
import math
import statistics
import unicodedata
from dataclasses import dataclass
from typing import NamedTuple

from . import metrics as _metrics

__all__ = ["build_index", "compile_area", "compile_areas", "compute", "heat_map", "refusal", "work_estimate", "presence_samples", "clip_window", "shape_at", "area_note", "display_name",
           "contains", "present_at", "presence_runs", "point_in_polygon", "Area", "ValidIndex", "Window", "TooMuchWork", "DEFINITIONS", "AREA_FIELDS",
           "HOW_COMPUTED", "CLOUD_NAMES", "corner_weight", "BLINK_NOTE", "FIXATION_NOTE", "TOO_BIG_NOTE", "MAX_PRESENCE_SAMPLES", "MAX_AREAS", "MIN_POINTS", "MAX_POINTS", "MAX_DOCUMENT_BYTES",
           "LABEL_MAX_CHARS", "ID_PATTERN", "DWELL_CAP_FLOOR_MS", "DWELL_CAP_GAPS", "DEFAULT_PERIOD_MS", "MAX_FIXATION_DOTS", "coordinate_limits"]

# ---- the limits of a document (aoi_store.py keeps equal copies, pinned by tests/test_aoi_store.py; the engine itself needs only MIN_POINTS and MAX_POINTS)
MAX_AREAS = 30
MIN_POINTS, MAX_POINTS = 3, 24
MAX_DOCUMENT_BYTES = 900_000                  # compact JSON; the request body limit of the server is 1,000,000 bytes
LABEL_MAX_CHARS = 60
ID_PATTERN = r"[a-z0-9]{4,12}"                # made by the page; never shaped like a UUID (use re.fullmatch)
_COORD_ABS_MAX = 1e7                          # the engine refuses anything bigger (the store allows only [-W, 2W] x [-H, 2H]); keeps every product far from overflow

# ---- dwell
DWELL_CAP_FLOOR_MS = 20.0
DWELL_CAP_GAPS = 4                            # the cap is max(DWELL_CAP_FLOOR_MS, DWELL_CAP_GAPS x the median gap)
DEFAULT_PERIOD_MS = 5.0                       # the median gap of a recording with fewer than two samples (200 Hz)

# ---- the cost cap. WORK = the sum over the areas of (the valid samples that fall in the area's presence runs inside the stretch) x (a weight for the number of
# corners: 1 for 3 to 8 corners, 2 for 9 to 16, 3 for 17 to 24). Measured on the dev PC (Python 3.14 / 3.11, 1.44 million valid samples = 2 hours at 200 Hz, one area
# present the whole time, tests/test_aoi.py repeats the numbers): rejected by the bounding box 0.05 / 0.04 us per sample; a static quad that covers the picture 0.30 /
# 0.22 us; a static 24-gon 1.0 / 0.6 us; a MOVING quad that covers the picture (every sample interpolated and ray-tested) 2.1 / 2.6 us; a MOVING 24-gon covering the
# picture (the worst case) 7.4 / 7.7 us. So 6,000,000 units cost at most about 16 seconds in the worst case (moving quads: 6.0M x 2.6 us; 24-gons: 2.0M samples x
# 7.7 us) and a second or two for the usual static or small shapes.
MAX_PRESENCE_SAMPLES = 6_000_000

MAX_FIXATION_DOTS = _metrics.MAX_FIXATION_DOTS

TOO_BIG_NOTE = "A value was too large to add up, so one number is left out."          # (the sentence of metrics.compute for the same case)
BLINK_NOTE = "Samples taken during blinks are not counted, even when the yellow dot is inside the outline."
FIXATION_NOTE = ("The camera moves with the head, so a long fixation on a moving object may be only partly inside the area; "
                 "each fixation is tested once, at its middle.")
_OUTSIDE_NOTE = "This stretch lies outside the recording, so there is nothing to count."            # (the sentences of metrics.compute for the same two cases)
_CLIPPED_NOTE = "This stretch reaches outside the recording; only the part inside the recording is counted."

# The fields of one area's block of numbers in compute()'s answer, in the order of the answer (after id, label, source and keyframes).
AREA_FIELDS = ("present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms", "fixations_while_present", "total_fixations",
               "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits")

# One line for each field (the CSV header notes and the docs show these). Written as plain statements; the three that cannot be read without a rule say which one.
DEFINITIONS = {
    "keyframes": "How many keyframes (drawn shapes at a moment of the video) the area has.",
    "present_s": "Seconds of the stretch in which the area is in view: from its first to its last keyframe, but not across a gap where it leaves the picture.",
    "valid_samples_present": ("Gaze samples of the stretch that count (glasses worn, eyes found, no blink, position inside the picture) and fall at a moment when "
                              "the area is in view."),
    "hit_samples": "Of those samples, the ones whose gaze point is inside the area's outline at that very moment.",
    "share_of_view_in_area": "hit_samples divided by valid_samples_present; empty when the area is never in view in the stretch.",
    "gaze_share_fraction": "hit_samples divided by all counted gaze samples of the stretch, whether the area is in view or not; empty when none counts.",
    "dwell_ms": ("Milliseconds the gaze points inside the area stand for: every such sample counts the time to the next gaze sample, at most the larger of 20 ms and "
                 "4 times the typical gap between samples, so a hole in the data is not counted."),
    "fixations_while_present": ("Fixations that start in the stretch, with the centre inside the picture, whose middle falls at a moment when the area is in view."),
    "total_fixations": ("Fixations that start in the stretch and are inside the area: the area is in view at the middle of the fixation and its centre is inside "
                        "the outline at that moment."),
    "total_fixation_duration_ms": "Sum of the durations of those fixations (each counts in full, even the part after the stretch ends).",
    "average_fixation_duration_ms": "total_fixation_duration_ms divided by total_fixations; empty when there is none.",
    "time_to_first_fixation_ms": ("Milliseconds from ttff_zero_ms to the start of the first such fixation; 0 when that fixation began before the zero moment; "
                                  "empty when there is none."),
    "ttff_zero_ms": ("The zero moment for the previous field: the later of the start of the stretch and the first moment the area is in view inside it "
                     "(milliseconds since the recording start); empty when the area is never in view in the stretch."),
    "visits": ("Number of runs of consecutive such fixations; a fixation elsewhere, or at a moment when the area is out of view, ends a run; a blink does not; "
               "a fixation without a position is skipped."),
    "revisits": "visits minus 1, but not below 0: how often the gaze came back to the area after at least one fixation elsewhere.",
}
# (keyed by the name of the CSV column of api_aoi.AREA_COLUMNS: the JSON key `label` is the column `area_label`)
CLOUD_NAMES = {"area_label": "aoi label", "total_fixations": "total fixations", "total_fixation_duration_ms": "total fixation duration [ms]",
               "average_fixation_duration_ms": "average fixation duration [ms]", "time_to_first_fixation_ms": "time to first fixation [ms]"}

# The short "how this is computed" sentences of the numbers (the page shows them under the table, like metrics.HOW_COMPUTED).
HOW_COMPUTED = {
    "hits": ("A gaze sample counts when the glasses were worn, the eyes were found, no blink was going on and the point lay inside the camera picture; it is "
             "inside the area when its gaze point lay inside the outline as the outline stood at that moment (the outline moves in a straight line between "
             "two keyframes). The area counts only between its first and its last keyframe."),
    "dwell": ("Each counted gaze sample stands for the time up to the next gaze sample, but never for more than the larger of 20 ms and 4 times the typical gap "
              "between samples, so a hole in the data is not counted as time on the area."),
    "fixations": ("A fixation counts when it starts inside the stretch; it is tested once, at its middle. Time to first fixation counts from the later of the start "
                  "of the stretch and the first moment the area is in view. A visit is a run of such fixations in a row; a fixation elsewhere ends it."),
}


class TooMuchWork(ValueError):
    """The request would test more gaze samples than MAX_PRESENCE_SAMPLES; str(error) is a plain sentence (the route answers 400 with it)."""


# ---------------------------------------------------------------------------------------------------------------------------------
# the compiled area
# ---------------------------------------------------------------------------------------------------------------------------------
class Area:
    """One area, checked and prepared for fast tests. Treat it as immutable (it is built once from a saved document and then only read).

    id, label, source   as in the document; source is "drawn" (a later stage may add "imported")
    t, gap              tuples: the keyframe times (strictly increasing floats) and their gap_after flags
    xs, ys              tuples with, for every keyframe, the tuple of the corners' x and y values
    runs                tuple of (first keyframe, last keyframe) index pairs: the spans in which the area is in view
    run_start, run_end  tuples with the first and the last time of every run (both rise strictly from one run to the next: the runs never touch), so that the runs
                        that meet a stretch are found by bisect and a recording with thousands of gaps costs no more than one without
    instant             True when every run is a single keyframe: the area is in view only at single instants, so for 0 seconds
    static              tuple, one flag per pair of neighbouring keyframes: both have identical corners
    kminx ... kmaxy     tuples with the bounding box of every keyframe
    """
    __slots__ = ("id", "label", "source", "t", "gap", "xs", "ys", "n_points", "runs", "run_start", "run_end", "instant", "static", "kminx", "kmaxx", "kminy", "kmaxy")

    def __init__(self, id, label, source, t, gap, xs, ys):
        self.id, self.label, self.source = id, label, source
        self.t, self.gap, self.xs, self.ys = t, gap, xs, ys
        self.n_points = len(xs[0])
        n = len(t)
        runs, start = [], 0
        for i in range(n):
            if i == n - 1 or gap[i]:
                runs.append((start, i))
                start = i + 1
        self.runs = tuple(runs)
        self.run_start, self.run_end = tuple(t[a] for a, _ in runs), tuple(t[b] for _, b in runs)
        self.instant = all(a == b for a, b in runs)
        self.static = tuple(xs[i] == xs[i + 1] and ys[i] == ys[i + 1] for i in range(n - 1))
        self.kminx, self.kmaxx = tuple(min(c) for c in xs), tuple(max(c) for c in xs)
        self.kminy, self.kmaxy = tuple(min(c) for c in ys), tuple(max(c) for c in ys)

    @property
    def keyframes(self) -> int:
        return len(self.t)

    def __repr__(self):
        return f"<Area {self.id!r} {self.label!r}: {len(self.t)} keyframes, {self.n_points} corners>"


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def compile_area(raw, source: str = "drawn") -> Area:
    """The Area for one dict of the document ({"id", "label", "keyframes": [{"t_ms", "gap_after", "points"}]}); an Area is handed back unchanged. Raises ValueError
    (a plain sentence) for what the arithmetic cannot take: no keyframe, a time or a coordinate that is not a finite number (or is absurdly large), times that do
    not increase, fewer than 3 or more than 24 corners, a different number of corners in two keyframes, gap_after that is not true or false."""
    if isinstance(raw, Area):
        return raw
    if not isinstance(raw, dict):
        raise ValueError("An area must have an id, a label and keyframes.")
    aid, label = raw.get("id"), raw.get("label", "")
    if not isinstance(aid, str) or not aid:
        raise ValueError("Every area needs an id.")
    if not isinstance(label, str):
        raise ValueError("The label of an area must be text.")
    name = display_name(label)
    kfs = raw.get("keyframes")
    if not isinstance(kfs, (list, tuple)) or not kfs:
        raise ValueError(f"The area '{name}' needs at least one keyframe.")
    t, gap, xs, ys = [], [], [], []
    for kf in kfs:
        if not isinstance(kf, dict):
            raise ValueError(f"A keyframe of the area '{name}' is not a keyframe.")
        tm = kf.get("t_ms")
        if not _is_number(tm) or abs(tm) > 1e12:
            raise ValueError(f"A keyframe of the area '{name}' has no valid time.")
        if t and not tm > t[-1]:
            raise ValueError(f"The keyframes of the area '{name}' must be in time order, each one later than the one before.")
        g = kf.get("gap_after", False)
        if not isinstance(g, bool):
            raise ValueError(f"The 'leaves the picture' mark of a keyframe of the area '{name}' must be true or false.")
        pts = kf.get("points")
        if not isinstance(pts, (list, tuple)) or not MIN_POINTS <= len(pts) <= MAX_POINTS:
            raise ValueError(f"Every shape of the area '{name}' needs between {MIN_POINTS} and {MAX_POINTS} corner points.")
        if xs and len(pts) != len(xs[0]):
            raise ValueError(f"All keyframes of the area '{name}' must have the same number of corner points.")
        px, py = [], []
        for p in pts:
            if not isinstance(p, (list, tuple)) or len(p) != 2 or not _is_number(p[0]) or not _is_number(p[1]) or abs(p[0]) > _COORD_ABS_MAX or abs(p[1]) > _COORD_ABS_MAX:
                raise ValueError(f"A corner point of the area '{name}' is not a pair of ordinary numbers.")
            px.append(float(p[0]))
            py.append(float(p[1]))
        t.append(float(tm))
        gap.append(g)
        xs.append(tuple(px))
        ys.append(tuple(py))
    return Area(aid, label, source, tuple(t), tuple(gap), tuple(xs), tuple(ys))


def compile_areas(areas) -> tuple[Area, ...]:
    """The tuple of Areas for a list of area dicts (Areas pass through). ValueError as in compile_area."""
    if isinstance(areas, Area):
        return (areas,)
    return tuple(compile_area(a) for a in areas)


def coordinate_limits(width_px, height_px) -> tuple[float, float, float, float]:
    """(x_min, x_max, y_min, y_max) that the store allows for the corner points of a picture of this size: [-W, 2W] x [-H, 2H]."""
    return -float(width_px), 2.0 * width_px, -float(height_px), 2.0 * height_px


# ---------------------------------------------------------------------------------------------------------------------------------
# geometry: the shape at a time, presence, and the point-in-polygon rule
# ---------------------------------------------------------------------------------------------------------------------------------
def _pip(xs, ys, px, py) -> bool:
    """The even-odd test of the module text for corner lists xs, ys (the general form; the scan of a static pair of keyframes runs the same arithmetic over the
    precomputed edges of _edges, inside _hits_static: tests/test_aoi.py compares the two bit for bit)."""
    inside = False
    bx, by = xs[-1], ys[-1]
    for x, y in zip(xs, ys):
        if (y > py) != (by > py):
            if by < y:
                x1, y1, dx, dy = bx, by, x - bx, y - by
            else:
                x1, y1, dx, dy = x, y, bx - x, by - y
            if px < x1 + dx * (py - y1) / dy:
                inside = not inside
        bx, by = x, y
    return inside


def _edges(xs, ys) -> list:
    """The crossable edges of a static shape as (y_low, y_high, x_at_low, dx, dy), lower end first; horizontal edges are left out (they are never crossed)."""
    out = []
    bx, by = xs[-1], ys[-1]
    for x, y in zip(xs, ys):
        if y != by:
            if by < y:
                out.append((by, y, bx, x - bx, y - by))
            else:
                out.append((y, by, x, bx - x, by - y))
        bx, by = x, y
    return out


def point_in_polygon(points, x, y) -> bool:
    """Whether (x, y) is inside the polygon with the corner list `points` [(x, y), ...] by the rule of the module text (ValueError for fewer than 3 corners)."""
    if len(points) < 3:
        raise ValueError("A shape needs at least 3 corner points.")
    return _pip([float(p[0]) for p in points], [float(p[1]) for p in points], x, y)


def _locate(area: Area, t):
    """(i, f): the shape at time t is keyframe i (f == 0.0) or the mix of keyframe i and i + 1 (0 < f < 1); None when the area is out of view at t."""
    if not t - t == 0.0:                                       # NaN and infinity: never in view
        return None
    ts = area.t
    i = bisect.bisect_right(ts, t) - 1
    if i < 0:
        return None
    if ts[i] == t:
        return i, 0.0
    if i == len(ts) - 1 or area.gap[i]:
        return None
    return i, (t - ts[i]) / (ts[i + 1] - ts[i])


def _shape(area: Area, loc):
    i, f = loc
    if f == 0.0:
        return area.xs[i], area.ys[i]
    return ([a + (b - a) * f for a, b in zip(area.xs[i], area.xs[i + 1])], [a + (b - a) * f for a, b in zip(area.ys[i], area.ys[i + 1])])


def shape_at(area, t_ms) -> list[tuple[float, float]] | None:
    """The corner points [(x, y), ...] of the area at time t_ms, or None when it is out of view then."""
    area = compile_area(area)
    loc = _locate(area, t_ms)
    if loc is None:
        return None
    xs, ys = _shape(area, loc)
    return list(zip(xs, ys))


def present_at(area, t_ms) -> bool:
    """Whether the area is in view at time t_ms."""
    return _locate(compile_area(area), t_ms) is not None


def contains(area, t_ms, x, y) -> bool:
    """Whether the area is in view at t_ms AND (x, y) lies inside its shape at that moment (the rule of the module text; the picture is not consulted)."""
    area = compile_area(area)
    loc = _locate(area, t_ms)
    if loc is None or not (x - x == 0.0 and y - y == 0.0):
        return False
    xs, ys = _shape(area, loc)
    return _pip(xs, ys, x, y)


def presence_runs(area) -> list[tuple[float, float]]:
    """[(first time, last time), ...]: the spans, in order, in which the area is in view (closed intervals)."""
    area = compile_area(area)
    return [(area.t[a], area.t[b]) for a, b in area.runs]


# ---------------------------------------------------------------------------------------------------------------------------------
# the stretch
# ---------------------------------------------------------------------------------------------------------------------------------
class Window(NamedTuple):
    """The stretch the numbers describe: the asked-for one cut to the recording. `outside`: nothing of it lies inside the recording (t0 == t1 then, at the nearest
    end). `clipped`: part of it was cut off."""
    t0: float
    t1: float
    ms: float
    outside: bool
    clipped: bool


def clip_window(duration_ms: float, t0_ms, t1_ms) -> Window:
    """[t0, t1) cut to [0, duration_ms], exactly as metrics.compute does. Raises ValueError (a plain sentence) when a time is not a number or the end is not after
    the start."""
    for v in (t0_ms, t1_ms):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("The start and the end of the stretch must be numbers.")
    if t1_ms <= t0_ms:
        raise ValueError("The end of the stretch must come after its start.")
    a, b = float(t0_ms), float(t1_ms)
    length = float(duration_ms)
    t0, t1 = max(a, 0.0), min(b, length)
    outside = t1 <= t0
    if outside:
        t0 = t1 = min(max(a, 0.0), length)
    return Window(t0, t1, t1 - t0, outside, not outside and (t0 > a or t1 < b))


# ---------------------------------------------------------------------------------------------------------------------------------
# the valid-sample index
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True, eq=False)
class ValidIndex:
    """Everything the engine needs from a session, built ONCE (`build_index`) and never changed: share it between requests and threads. It is compared and hashed by
    IDENTITY (eq=False: the arrays are millions of numbers long), so it can be a dictionary value or a cache key's owner but two builds are two different keys.

    vt, vx, vy, vw   arrays of the VALID samples only, in time order: time (ms), x, y (float32 as in the gaze table), weight (ms, see the module text)
    gaze_t           the time array of ALL gaze samples (the session's own array, not copied; used to count the samples of a stretch)
    n_samples        number of all gaze samples; len(vt) is the number of valid ones
    width_px, height_px   the camera picture
    cap_ms, nominal_ms    the dwell cap and the median gap it comes from
    duration_ms      length of the recording
    fix_t0, fix_t1, fix_x, fix_y, fix_dur   the fixation table (the session's arrays; fix_x / fix_y / fix_dur are None when the export lacks the column)
    """
    vt: array.array
    vx: array.array
    vy: array.array
    vw: array.array
    gaze_t: array.array
    n_samples: int
    width_px: int
    height_px: int
    cap_ms: float
    nominal_ms: float
    duration_ms: float
    fix_t0: array.array
    fix_t1: array.array
    fix_x: array.array | None
    fix_y: array.array | None
    fix_dur: array.array | None


def build_index(session) -> ValidIndex:
    """Scan the gaze table once and keep the valid samples with their weights (module text). About a second for two hours at 200 Hz; the caller caches the result
    for the session (build it under a lock so that two requests do not both pay). Reads session.neon.gaze() and .intervals("fixations") and the recording length."""
    neon = session.neon
    g = neon.gaze()
    gt = g.t_ms
    n = len(gt)
    width, height = g.width_px, g.height_px
    if n >= 2:
        nominal = float(statistics.median([b - a for a, b in zip(gt, itertools.islice(gt, 1, None))]))
    else:
        nominal = DEFAULT_PERIOD_MS
    cap = max(DWELL_CAP_FLOOR_MS, DWELL_CAP_GAPS * nominal)
    last_weight = min(nominal, cap)
    blink = getattr(g, "blink", None)
    vt, vx, vy, vw = array.array("d"), array.array("f"), array.array("f"), array.array("d")
    add_t, add_x, add_y, add_w = vt.append, vx.append, vy.append, vw.append
    following = itertools.chain(itertools.islice(gt, 1, None), (None,))
    for t, x, y, worn, b, nxt in zip(gt, g.x, g.y, g.worn, blink if blink is not None else itertools.repeat(0), following):
        if worn and not b and 0 <= x < width and 0 <= y < height:                   # (NaN and infinity fail the comparisons, as in metrics.gaze_density)
            add_t(t)
            add_x(x)
            add_y(y)
            add_w(last_weight if nxt is None else min(nxt - t, cap))
    fix = neon.intervals("fixations")
    return ValidIndex(vt, vx, vy, vw, gt, n, width, height, cap, nominal, float(_metrics.recording_ms(session)), fix.t0_ms, fix.t1_ms,
                      fix.extra.get("x_px"), fix.extra.get("y_px"), fix.extra.get("duration_ms"))


# ---------------------------------------------------------------------------------------------------------------------------------
# the scan: which valid samples lie inside an area
# ---------------------------------------------------------------------------------------------------------------------------------
def _runs_in(area: Area, t0: float, t1: float) -> range:
    """The positions (in area.runs) of the runs that meet [t0, t1): those with last time >= t0 and first time < t1 (a run is closed, the stretch half open). Bisect
    only, so the cost does not grow with the number of gaps the area has."""
    return range(bisect.bisect_left(area.run_end, t0), bisect.bisect_left(area.run_start, t1))


def _run_range(index: ValidIndex, area: Area, ka: int, kb: int, t0: float, t1: float):
    """(lo, hi): the valid samples [lo, hi) that fall in the run ka..kb of the area inside [t0, t1); None when there are none. Bisect only."""
    ta, tb = area.t[ka], area.t[kb]
    if tb < t0 or ta >= t1:
        return None
    vt = index.vt
    lo = bisect.bisect_left(vt, ta if ta > t0 else t0)
    hi = min(bisect.bisect_right(vt, tb), bisect.bisect_left(vt, t1))
    return (lo, hi) if hi > lo else None


def presence_samples(index: ValidIndex, area, t0_ms: float, t1_ms: float) -> int:
    """How many valid samples fall at moments when the area is in view inside the stretch (the stretch is cut to the recording first). Bisect only: cheap."""
    area = compile_area(area)
    win = clip_window(index.duration_ms, t0_ms, t1_ms)
    return _presence_samples(index, area, win.t0, win.t1)


def _presence_samples(index, area, t0, t1) -> int:
    n = 0
    runs = area.runs
    for i in _runs_in(area, t0, t1):
        r = _run_range(index, area, *runs[i], t0, t1)
        if r:
            n += r[1] - r[0]
    return n


def corner_weight(area) -> int:
    """The factor of the cost estimate for the number of corners: 1 for 3 to 8, 2 for 9 to 16, 3 for 17 to 24."""
    return 1 + (compile_area(area).n_points - 1) // 8


def _work(index, area, t0, t1) -> int:
    return _presence_samples(index, area, t0, t1) * (1 + (area.n_points - 1) // 8)


def work_estimate(index: ValidIndex, areas, t0_ms: float, t1_ms: float) -> int:
    """The WORK of testing these areas in the stretch (the stretch is cut to the recording first): the number MAX_PRESENCE_SAMPLES limits. Bisect only: cheap. For
    one area, work_estimate(index, [area], ...) = presence_samples(...) x corner_weight(area); a CSV with many rows can add these up across its rows."""
    win = clip_window(index.duration_ms, t0_ms, t1_ms)
    return sum(_work(index, a, win.t0, win.t1) for a in compile_areas(areas))


def _too_big_sentence(work: int, cap: int) -> str:
    return (f"This stretch is too long for the areas drawn: roughly {work:,} gaze-sample tests would be needed and the limit is {cap:,}. "
            "Choose a shorter stretch or use fewer areas.")


def refusal(index: ValidIndex, areas, t0_ms: float, t1_ms: float, cap: int | None = None) -> str | None:
    """A plain sentence when work_estimate exceeds the cap (MAX_PRESENCE_SAMPLES unless `cap` is given), else None. Costs a few bisects per area."""
    cap = MAX_PRESENCE_SAMPLES if cap is None else cap
    work = work_estimate(index, areas, t0_ms, t1_ms)
    return _too_big_sentence(work, cap) if work > cap else None


def _hits_static(edges, box, vx, vy, a, b, add):
    x0, x1, y0, y1 = box
    for j, x, y in zip(range(a, b), vx[a:b], vy[a:b]):
        if x < x0 or x > x1 or y < y0 or y > y1:
            continue
        inside = False
        for ey1, ey2, ex1, edx, edy in edges:
            if ey1 <= y < ey2 and x < ex1 + edx * (y - ey1) / edy:
                inside = not inside
        if inside:
            add(j)


def _hits_moving(area: Area, s: int, vt, vx, vy, a, b, add):
    """Samples a..b-1 lie in [t_s, t_s+1) of the pair of keyframes s, s + 1 (identical corners are handled by _hits_static)."""
    X0, X1, Y0, Y1 = area.xs[s], area.xs[s + 1], area.ys[s], area.ys[s + 1]
    dX = [q - p for p, q in zip(X0, X1)]
    dY = [q - p for p, q in zip(Y0, Y1)]
    t_a = area.t[s]
    span = area.t[s + 1] - t_a
    bx0, bx1 = min(area.kminx[s], area.kminx[s + 1]), max(area.kmaxx[s], area.kmaxx[s + 1])
    by0, by1 = min(area.kminy[s], area.kminy[s + 1]), max(area.kmaxy[s], area.kmaxy[s + 1])
    for j, x, y in zip(range(a, b), vx[a:b], vy[a:b]):
        if x < bx0 or x > bx1 or y < by0 or y > by1:
            continue
        f = (vt[j] - t_a) / span
        if _pip([p + d * f for p, d in zip(X0, dX)], [p + d * f for p, d in zip(Y0, dY)], x, y):
            add(j)


def _scan(index: ValidIndex, area: Area, t0: float, t1: float):
    """(valid samples in view, array of the indices (into index.vt ...) of the hits) for one area in [t0, t1) (already cut to the recording)."""
    vt, vx, vy = index.vt, index.vx, index.vy
    T = area.t
    hits = array.array("I")
    add = hits.append
    present = 0
    for i in _runs_in(area, t0, t1):
        ka, kb = area.runs[i]
        r = _run_range(index, area, ka, kb, t0, t1)
        if r is None:
            continue
        lo, hi = r
        present += hi - lo
        s = bisect.bisect_right(T, vt[lo], ka, kb + 1) - 1             # the pair of keyframes that holds the first sample
        a = lo
        while s < kb and a < hi:                                        # half-open pairs [t_s, t_s+1): a sample on a keyframe belongs to the pair that starts there
            b = bisect.bisect_left(vt, T[s + 1], a, hi)
            if b > a:
                if area.static[s]:
                    _hits_static(_edges(area.xs[s], area.ys[s]), (area.kminx[s], area.kmaxx[s], area.kminy[s], area.kmaxy[s]), vx, vy, a, b, add)
                else:
                    _hits_moving(area, s, vt, vx, vy, a, b, add)
            a = b
            s += 1
        if s == kb and a < hi:                                          # the samples exactly on the run's last keyframe (the run is closed): that keyframe's shape
            _hits_static(_edges(area.xs[kb], area.ys[kb]), (area.kminx[kb], area.kmaxx[kb], area.kminy[kb], area.kmaxy[kb]), vx, vy, a, hi, add)
    return present, hits


# ---------------------------------------------------------------------------------------------------------------------------------
# fixations
# ---------------------------------------------------------------------------------------------------------------------------------
def _window_fixations(index: ValidIndex, win: Window):
    """(number of fixations that start in the stretch, [(start, midpoint, x, y, duration, centre_inside_picture), ...] for those with a finite centre)."""
    t0 = index.fix_t0
    lo, hi = bisect.bisect_left(t0, win.t0), bisect.bisect_left(t0, win.t1)
    fx, fy, fd = index.fix_x, index.fix_y, index.fix_dur
    out = []
    if fx is not None and fy is not None:
        w, h = index.width_px, index.height_px
        for i in range(lo, hi):
            x, y = fx[i], fy[i]
            if not (x - x == 0.0 and y - y == 0.0):
                continue                                                 # no finite centre: skipped (it neither counts nor ends a visit)
            start, end = t0[i], index.fix_t1[i]
            d = fd[i] if fd is not None else end - start
            if not d - d == 0.0:
                d = end - start
            out.append((start, (start + end) / 2.0, x, y, d, 0 <= x < w and 0 <= y < h))
    return hi - lo, out


def _fixation_numbers(area: Area, fixes) -> dict:
    present = n_in = visits = 0
    total = 0.0
    first = None
    prev_in = False
    for start, mid, x, y, dur, inpic in fixes:
        loc = _locate(area, mid)
        inside = False
        if loc is not None:
            if inpic:
                present += 1
                xs, ys = _shape(area, loc)
                inside = _pip(xs, ys, x, y)
        if inside:
            n_in += 1
            total += dur
            if first is None:
                first = start
            if not prev_in:
                visits += 1
        prev_in = inside
    too_big = not total - total == 0.0                                  # a sum of huge (damaged) durations that no float can hold: both numbers are left out
    return {"fixations_while_present": present, "total_fixations": n_in, "total_fixation_duration_ms": None if too_big else total,
            "average_fixation_duration_ms": total / n_in if n_in and not too_big else None, "too_big": too_big,
            "first_start": first, "visits": visits, "revisits": max(0, visits - 1)}


def _presence_in_window(area: Area, t0: float, t1: float) -> tuple[float, float | None]:
    """(milliseconds in view inside [t0, t1], the first moment in view inside it or None)."""
    total, zero = 0.0, None
    for i in _runs_in(area, t0, t1):
        ta, tb = area.run_start[i], area.run_end[i]
        s, e = max(ta, t0), min(tb, t1)
        if zero is None:
            zero = s
        if e > s:
            total += e - s
    return total, zero


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers
# ---------------------------------------------------------------------------------------------------------------------------------
def display_name(label) -> str:
    """How a sentence calls an area: its label, or "(no label)" when the label is empty or holds nothing a person can see (spaces, zero-width characters)."""
    return label if isinstance(label, str) and any(not (c.isspace() or unicodedata.category(c) in ("Cf", "Cc")) for c in label) else "(no label)"


def area_note(area, present_s: float, valid_samples_present: int) -> str | None:
    """The plain sentence for an area whose numbers would otherwise be read as "the gaze never came near it" (None when there is nothing to add): the area is
    defined at one moment only; it is not in view in the stretch; it is in view but no counted gaze sample falls into that time. `present_s` and
    `valid_samples_present` are the area's own numbers for the stretch (compute()'s block). For a stretch that lies outside the recording compute() gives no such
    sentence (its single sentence says so), and neither should a caller."""
    area = compile_area(area)
    name = display_name(area.label)
    if area.instant:
        if valid_samples_present == 0:
            return (f"The area '{name}' is defined at one moment only, so it is in view for 0 seconds and normally no gaze sample falls into it; "
                    "add a second keyframe or use 'Same shape for the whole stretch'.")
        return (f"The area '{name}' is defined at one moment only, so it is in view for 0 seconds; only a gaze sample that falls on exactly that moment is counted inside it. "
                "Add a second keyframe or use 'Same shape for the whole stretch'.")
    if present_s == 0.0 and valid_samples_present == 0:
        return f"The area '{name}' is not in view in this stretch."
    if valid_samples_present == 0:
        return f"The area '{name}' is in view in this stretch, but no counted gaze sample falls into that time."
    return None


def compute(session, areas, t0_ms: float, t1_ms: float, index: ValidIndex | None = None, *, max_work: int | None = None) -> dict:
    """The numbers of every area for the stretch [t0_ms, t1_ms) (module text). `areas`: the document's list of area dicts, or compiled Areas. `index`: the session's
    ValidIndex (built here when omitted: pass the cached one). Returns

        {"window": {"t0_ms", "t1_ms", "duration_s", "start_local", "end_local"}      the stretch cut to the recording: equal to metrics.compute(...)["window"]
         "scene_px": [W, H],
         "gaze": {"samples": all gaze samples in the stretch, "valid": the valid ones},
         "fixations_in_window": fixations that start in the stretch,
         "areas": [{"id", "label", "source", "keyframes"} + AREA_FIELDS ...]        one block per area, in the order given; a number that is not defined is None
         "notes": [plain sentences]}

    Raises ValueError (a plain sentence) for a bad stretch or a shape the engine cannot use, and TooMuchWork (a ValueError) when the work estimate is over `max_work`
    (MAX_PRESENCE_SAMPLES by default), before any sample is tested."""
    areas = compile_areas(areas)
    index = build_index(session) if index is None else index
    win = clip_window(index.duration_ms, t0_ms, t1_ms)
    cap = MAX_PRESENCE_SAMPLES if max_work is None else max_work
    work = sum(_work(index, a, win.t0, win.t1) for a in areas)
    if work > cap:
        raise TooMuchWork(_too_big_sentence(work, cap))
    vt = index.vt
    notes: list[str] = []
    if win.outside:
        notes.append(_OUTSIDE_NOTE)
    elif win.clipped:
        notes.append(_CLIPPED_NOTE)
    n_all = bisect.bisect_left(index.gaze_t, win.t1) - bisect.bisect_left(index.gaze_t, win.t0)
    v_lo, v_hi = bisect.bisect_left(vt, win.t0), bisect.bisect_left(vt, win.t1)
    n_valid = v_hi - v_lo
    if not win.outside:
        if n_all == 0:
            notes.append("There are no gaze samples in this stretch.")
        elif n_valid == 0:
            notes.append("No gaze sample in this stretch could be placed on the picture (the glasses were off, the eyes were not found, or a blink was going on), "
                         "so no gaze point can be counted inside an area.")
    n_fix, fixes = _window_fixations(index, win)
    vw = index.vw
    out_areas = []
    any_fixation = too_big = False
    for area in areas:
        present, hits = _scan(index, area, win.t0, win.t1) if not win.outside else (0, array.array("I"))
        present_ms, zero = _presence_in_window(area, win.t0, win.t1) if not win.outside else (0.0, None)
        fx = _fixation_numbers(area, fixes) if not win.outside else _fixation_numbers(area, [])
        any_fixation = any_fixation or fx["fixations_while_present"] > 0
        too_big = too_big or fx["too_big"]
        first = fx["first_start"]
        n_hit = len(hits)
        out_areas.append({
            "id": area.id, "label": area.label, "source": area.source, "keyframes": len(area.t),
            "present_s": present_ms / 1000.0, "valid_samples_present": present, "hit_samples": n_hit,
            "share_of_view_in_area": n_hit / present if present else None,
            "gaze_share_fraction": n_hit / n_valid if n_valid else None,
            "dwell_ms": math.fsum(vw[j] for j in hits),
            "fixations_while_present": fx["fixations_while_present"], "total_fixations": fx["total_fixations"],
            "total_fixation_duration_ms": fx["total_fixation_duration_ms"], "average_fixation_duration_ms": fx["average_fixation_duration_ms"],
            "time_to_first_fixation_ms": max(0.0, first - zero) if first is not None and zero is not None else None,
            "ttff_zero_ms": zero, "visits": fx["visits"], "revisits": fx["revisits"],
        })
        note = area_note(area, present_ms / 1000.0, present) if not win.outside else None
        if note:
            notes.append(note)
    if any_fixation:
        notes.append(FIXATION_NOTE)
    if too_big:
        notes.append(TOO_BIG_NOTE)
    return {"window": {"t0_ms": win.t0, "t1_ms": win.t1, "duration_s": win.ms / 1000.0, "start_local": _metrics.local_iso(session, win.t0),
                       "end_local": _metrics.local_iso(session, win.t1)},
            "scene_px": [index.width_px, index.height_px], "gaze": {"samples": n_all, "valid": n_valid}, "fixations_in_window": n_fix,
            "areas": out_areas, "notes": list(dict.fromkeys(notes))}


# ---------------------------------------------------------------------------------------------------------------------------------
# the heat map of one area (picture frame)
# ---------------------------------------------------------------------------------------------------------------------------------
def _bins(bins) -> tuple[int, int]:
    ok = isinstance(bins, (tuple, list)) and len(bins) == 2 and all(isinstance(b, int) and not isinstance(b, bool) and _metrics.BINS_MIN <= b <= _metrics.BINS_MAX for b in bins)
    if not ok:
        raise ValueError(f"The grid must have between {_metrics.BINS_MIN} and {_metrics.BINS_MAX} cells in each direction.")
    return int(bins[0]), int(bins[1])


def heat_map(session, area, t0_ms: float, t1_ms: float, bins=(32, 24), index: ValidIndex | None = None, *, max_work: int | None = None) -> dict:
    """Where the gaze points that were inside ONE area fell on the camera picture, for the stretch [t0_ms, t1_ms) (cut to the recording). The grid is the one of
    metrics.gaze_density: bins = (nx, ny) cells (each 4 to 128) over the whole picture, row 0 = the top, a sample on the right or bottom edge is outside (valid
    samples never are). Returns the keys of the gaze map:

        {"width_px", "height_px", "bins": [nx, ny], "n": hit samples placed (= the area's hit_samples), "samples_total": all gaze rows in the stretch, "max": the
         largest cell, "counts": [[...] ny rows of nx], "fixations": [{"x", "y", "duration_ms"}, ...] the IN fixations (at most MAX_FIXATION_DOTS, thinned evenly),
         "note": one plain sentence}

    Raises ValueError for a bad grid or stretch or shape, TooMuchWork when the area's work estimate is over `max_work` (MAX_PRESENCE_SAMPLES)."""
    nx, ny = _bins(bins)
    area = compile_area(area)
    index = build_index(session) if index is None else index
    win = clip_window(index.duration_ms, t0_ms, t1_ms)
    cap = MAX_PRESENCE_SAMPLES if max_work is None else max_work
    work = _work(index, area, win.t0, win.t1)
    if work > cap:
        raise TooMuchWork(_too_big_sentence(work, cap))
    width, height = index.width_px, index.height_px
    counts = [[0] * nx for _ in range(ny)]
    hits = _scan(index, area, win.t0, win.t1)[1] if not win.outside else array.array("I")
    sx, sy = nx / width, ny / height
    vx, vy = index.vx, index.vy
    for j in hits:
        counts[min(ny - 1, int(vy[j] * sy))][min(nx - 1, int(vx[j] * sx))] += 1
    _, fixes = _window_fixations(index, win)
    dots = []
    if not win.outside:
        for start, mid, x, y, dur, inpic in fixes:
            if inpic:
                loc = _locate(area, mid)
                if loc is not None and _pip(*_shape(area, loc), x, y):
                    dots.append({"x": float(x), "y": float(y), "duration_ms": float(dur)})
    if len(dots) > MAX_FIXATION_DOTS:
        dots = [dots[(k * len(dots)) // MAX_FIXATION_DOTS] for k in range(MAX_FIXATION_DOTS)]
    n_all = bisect.bisect_left(index.gaze_t, win.t1) - bisect.bisect_left(index.gaze_t, win.t0)
    n = len(hits)
    if win.outside:
        note = "This stretch lies outside the recording, so there is nothing to show."
    elif n_all == 0:
        note = "There are no gaze samples in this stretch."
    elif n == 0:
        note = "No gaze point that counts lay inside this area in this stretch (the area may be out of view, or the glasses were off, or a blink was going on)."
    else:
        note = f"Based on {n} gaze sample{'s' if n != 1 else ''} inside the area (glasses worn, eyes found, no blink)."
    return {"width_px": width, "height_px": height, "bins": [nx, ny], "n": n, "samples_total": n_all, "max": max((max(row) for row in counts), default=0),
            "counts": counts, "fixations": dots, "note": note}
