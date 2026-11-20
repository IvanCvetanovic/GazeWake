"""Segment metrics: numbers for one stretch of a walk, and where the eyes went in it (docs/FEATURES_SPEC.md section 1).

    compute(session, t0_ms, t1_ms)                    -> dict   the "metrics" JSON (eye movement, route, signals, notes)
    gaze_density(session, t0_ms, t1_ms, bins=(32, 24)) -> dict   the "gazemap" JSON (a grid of counts, fixation dots, a note)

Both are pure functions of the arrays a Session already holds (no file, no network, no cache, nothing that changes between calls), so any number
of threads may call them at the same time. A window is found with bisect on the sorted time arrays; only the samples inside the window are
looked at, so a 5-minute window of a 2-hour recording costs the same as in a short one.

Where the numbers come from. The tracks, the route and the walk are taken from `session.effective_tracks()`, `effective_route()` and
`effective_walk()` (the data after the user's alignment shifts) and, until a session has those, from `session.tracks`, `route` and `walk`.
A route may carry its times as `t_ms` (milliseconds since the recording start) or as `t_ns` (absolute nanoseconds, as the study database
and the GPX reader give them); both work. A RESTRICTED track (Track.restricted: the estimates of the optional face plug-in) is never part of the numbers or of
any table built from them. Gaze, fixations, saccades, blinks and pupil sizes come from `session.neon` (gaze(), intervals(kind),
pupil()). All times are milliseconds since the start of the recording (docs/INTERFACES.md section 0).

The definitions, in plain words (the page shows the same sentences, see HOW_COMPUTED):

* The window. [t0, t1) in milliseconds since the recording start, cut to the recording: a stretch that reaches outside it counts only the part
  inside (and a note says so). The end must be after the start, otherwise the call raises ValueError with a plain sentence. A stretch that
  lies completely outside the recording gives counts of 0 and empty numbers (null) and a note.
* Events. A fixation, saccade or blink belongs to the window when its START lies inside [t0, t1). Rates ("per minute") divide the count by the
  length of the window in minutes; they are null for a window shorter than 5 seconds, and null when the export has no table of that event at all.
* The walk. `session.walk` (the raw walk window, from the phone GPS route and possibly shifted by the user) may start before or end after the
  recording, or lie wholly outside it. Every number shown for "the walk" is computed over the COUNTED walk: `walk_window(session)`, the walk cut to
  [0, recording length]. When that cut window is empty (the walk lies wholly outside the recording, for example after a wrong time shift of the
  phone GPS, or it is a single moment) there is no counted walk: `default_window` then falls back to the whole recording and the routes say so in a
  plain note (`walk_note`). `compute()` itself always describes the window it is given.
* Gaze samples. `gaze_samples` is the number of gaze rows in the window. `worn_fraction` is the share of them with the glasses on;
  `valid_fraction` the share that are worn AND have a finite position AND do not lie in a blink. The real exports keep a (meaningless) gaze position
  and pupil size during a blink, so the 'blink id' column of the gaze table (Gaze.blink) marks those samples and they are left out of
  `valid_fraction`, of the gaze position statistics, of the heat map and of the pupil mean; a table without that column has no blink samples to
  leave out. Pupil sizes and the gaze position statistics use only worn, not blinking samples with finite values. The pupil comes in steps of 0.1 s
  (the mean of the samples of each step); a step counts when its value is finite and the gaze sample nearest to it is worn and not in a blink.
  Every "spread" is the SAMPLE standard deviation (divide by n - 1); it needs at least 2 samples.
* Route. Distance adds up the great-circle (haversine) distances between consecutive one-second GPS fixes, on a sphere of radius 6,371,008.8 m
  (the mean radius of the Earth). The part of a step that lies inside the window counts in proportion to its time (the window edges are interpolated).
  A step across a hole of 5 seconds or more (the next fix comes 5 s or later), or across a fix without a position, is not counted and lowers
  `coverage_fraction`, the share of the window that counted steps cover. A fix has no position when its latitude or longitude is missing, not a
  number or outside the globe, or when it is exactly (0, 0), which is what a phone reports without a fix. `mean_speed_ms` is the distance divided by
  the time the counted steps cover; `max_speed_ms` is the fastest counted step (distance / time of that one step), so it is never below the mean.
  GPS noise can make the distance too long, as well as the top speed too high. `distance_m` and both speeds are null when no step was counted.
  `fixes` is the number of fixes inside the window.
* Signals. A STEP track (one value for a stretch of time, for example one per minute) is averaged with every value weighted by the part of its step
  that lies inside the window; `coverage_fraction` is the part of the window those steps cover, `first` / `last` the first / last value of a step
  that overlaps the window. A LINE track (many samples) uses the samples inside the window: `mean`, `min`, `max`, `first` and `last` (by time);
  `coverage_fraction` is the number of samples with a value times the typical time between samples (the median of the gaps between the samples in
  the window, empty samples included), as a share of the window; it is null when there is only one sample. Values that are missing do not count.
  `n` is the number of values used. The eye tracker's own pupil lines (ids starting `gaze_pupil_`) get no row: their filtered numbers are `eye.pupil_mm`.
* Gaze map. Every worn sample with a finite position inside the camera picture is counted in the cell of a grid over the picture (row 0 is the top
  of the picture, a sample exactly on the right or bottom edge is outside); a sample in a blink is left out. `samples_total` is the number of all gaze
  rows in the window, `n` the number placed in the grid. The fixation dots are the fixations that START in the window, at most 1500, thinned evenly
  when there are more.
* Nothing returned is ever NaN or infinite (a number that cannot be written down is null, and a note says so).
* The list of stretches. `segment_windows(session, items)` names every stretch that segments.csv describes, in the order of its rows: the whole recording,
  the walk (the counted walk; the whole recording with a sentence when the walk lies outside it; no window when the recording has no walk) and one per
  saved annotation (by start, then id; a mark without an end gets the 5 seconds after it), each with the part of it that lies inside the recording and the
  plain sentence about what is special about it. Other exports that need the same stretches (for example one row per area and stretch) take them from here.
"""
from __future__ import annotations

import bisect
import itertools
import math
import statistics
from operator import mul
from typing import NamedTuple

from . import timeutil

__all__ = ["compute", "gaze_density", "segment_window", "default_window", "walk_window", "walk_note", "signal_tracks", "usable_fix", "recording_ms", "local_iso", "HOW_COMPUTED",
           "POINT_WINDOW_MS", "MIN_RATE_WINDOW_MS", "HOLE_MS", "EARTH_RADIUS_M", "MAX_FIXATION_DOTS", "BINS_MIN", "BINS_MAX", "WALK_OUTSIDE_NOTE", "WALK_POINT_NOTE",
           "WALK_CLIPPED_NOTE", "GPS_NOISE_NOTE", "segment_windows", "SegmentWindow", "SEGMENT_POINT_NOTE", "SEGMENT_CLIPPED_NOTE", "SEGMENT_OUTSIDE_NOTE",
           "SEGMENT_NO_WALK_NOTE"]

EARTH_RADIUS_M = 6_371_008.8            # mean radius of the Earth in metres (IUGG)
HOLE_MS = 5000.0                        # a GPS step this long (or longer) is a hole and is not counted
MIN_RATE_WINDOW_MS = 5000.0             # per-minute rates are not given for a shorter window
POINT_WINDOW_MS = 5000.0                # the window of a point annotation (a mark without an end): [t0, t0 + 5 s)
MAX_FIXATION_DOTS = 1500
BINS_MIN, BINS_MAX = 4, 128
ALIGN_SOURCES = ("wristband", "air sensor", "weather station")        # tracks whose clocks are known only to about a minute
EYE_PUPIL_PREFIX = "gaze_pupil_"                                      # the eye tracker's own pupil lines (session.py): their numbers are eye.pupil_mm, not signal rows
EYE_SOURCE = "eye tracker"

# The sentences about the walk (the walk rule, see the module text); api_metrics.py and the comparison use the same words.
WALK_OUTSIDE_NOTE = "The walk lies outside the recording (check the time shift of the phone GPS in the Alignment tab), so the whole recording is used."
WALK_POINT_NOTE = "The phone GPS route holds only one position, so there is no walk to count and the whole recording is used."
WALK_CLIPPED_NOTE = "The walk reaches outside the recording; only the part inside the recording is counted."
GPS_NOISE_NOTE = "GPS noise can make the distance too long, as well as the top speed too high."

# The short "how this is computed" sentence of each group of numbers. The page (js/segments.js, used by both tabs) shows the same sentences; a test
# compares the two so that they cannot drift apart.
HOW_COMPUTED = {
    "eye": ("Fixations, saccades and blinks are counted when they start inside the stretch; a rate divides the count by the length of the stretch "
            "in minutes (not given below 5 seconds). Pupil size and gaze position use only the moments when the glasses were worn, the eyes were "
            "found and no blink was going on (the export still lists a gaze position and a pupil size during a blink, but they mean nothing); "
            "the spread is the sample standard deviation (divided by n - 1)."),
    "route": ("Distance adds up the straight-line distances between GPS points one second apart (on a sphere of radius 6371 km); the part of a step "
              "inside the stretch counts in proportion to its time. Gaps of 5 seconds or more, and points without a position (a phone without a fix "
              "reports 0, 0), are not counted and lower the coverage. Mean speed is the distance divided by the time covered; top speed is the "
              "fastest single step. GPS noise can make the distance too long, as well as the top speed too high."),
    "signals": ("A signal with one value per step (for example per minute) is averaged with each value weighted by how much of its step lies inside "
                "the stretch; coverage is the part of the stretch the values cover. A signal with many samples uses the samples inside the stretch. "
                "First and last are the values at the start and at the end. The pupil lines of the eye tracker are not listed here: the pupil size "
                "under eye movement is their mean for the moments the glasses were worn and no blink was going on."),
    "gaze": ("Each cell counts the gaze samples that fell on that part of the camera picture while the glasses were worn, the eyes were found and "
             "no blink was going on; a sample outside the picture is left out. The dots are the fixations that start inside the stretch."),
}

_TOO_BIG = "A value was too large to add up, so one number is left out."


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def _finite(x) -> bool:
    return x - x == 0.0                  # False for NaN and +-infinity, without a function call


def _num(x):
    """x as a float, or None when it is missing, NaN or infinite (JSON has no such number)."""
    return float(x) if x is not None and math.isfinite(x) else None


def _mean(values: list) -> float | None:
    """The mean; None when there is nothing to average; NaN when the sum is too large for a float (compute() turns that into null and a note)."""
    if not values:
        return None
    try:
        return math.fsum(values) / len(values)
    except OverflowError:
        return math.nan


def _mean_sd(values: list) -> tuple[float | None, float | None]:
    """(mean, sample standard deviation with n - 1); the deviation needs two values. Too large to add up: NaN (see _mean)."""
    n = len(values)
    if n == 0:
        return None, None
    try:
        m = math.fsum(values) / n
        if n < 2:
            return m, None
        d = [v - m for v in values]                              # (map(mul, ...) runs in C: a third faster than a generator of squares)
        return m, math.sqrt(math.fsum(map(mul, d, d)) / (n - 1))
    except OverflowError:
        return math.nan, math.nan


def _check_window(t0_ms, t1_ms) -> tuple[float, float]:
    for v in (t0_ms, t1_ms):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("The start and the end of the stretch must be numbers.")
    if t1_ms <= t0_ms:
        raise ValueError("The end of the stretch must come after its start.")
    return float(t0_ms), float(t1_ms)


def segment_window(t0_ms, t1_ms) -> tuple[float, float, bool]:
    """(start, end, is_point) of a saved annotation or a selection: a mark without an end (t1 null, or not after t0) is a POINT and gets the window
    [t0, t0 + 5 s). Raises ValueError for a start that is not a number."""
    if isinstance(t0_ms, bool) or not isinstance(t0_ms, (int, float)) or not math.isfinite(t0_ms):
        raise ValueError("The start of the stretch must be a number.")
    t0 = float(t0_ms)
    if t1_ms is None or isinstance(t1_ms, bool) or not isinstance(t1_ms, (int, float)) or not math.isfinite(t1_ms) or t1_ms <= t0:
        return t0, t0 + POINT_WINDOW_MS, True
    return t0, float(t1_ms), False


def _first(session, effective: str, plain: str, default=None):
    """session.<effective>() when the session has it, else session.<plain> (until the alignment feature exists)."""
    fn = getattr(session, effective, None)
    return fn() if callable(fn) else getattr(session, plain, default)


def recording_ms(session) -> float:
    """Length of the recording in milliseconds."""
    return session.neon.duration_ns / 1e6


def _raw_walk(session) -> tuple[float, float] | None:
    """The walk of the session after the user's alignment shifts, as two finite numbers; None when there is none (or it cannot be read)."""
    walk = _first(session, "effective_walk", "walk")
    if walk is None:
        return None
    try:
        a, b = float(walk[0]), float(walk[1])
    except (TypeError, ValueError, IndexError):
        return None
    return (a, b) if math.isfinite(a) and math.isfinite(b) else None


def walk_window(session) -> tuple[float, float] | None:
    """The COUNTED walk: the effective walk (after the user's alignment shifts) cut to [0, recording length]. None when the session has no walk, or when
    the cut window is empty (the walk lies wholly outside the recording, or it is a single moment). Every number shown for "the walk" belongs to this window."""
    walk = _raw_walk(session)
    if walk is None:
        return None
    a, b = max(walk[0], 0.0), min(walk[1], recording_ms(session))
    return (a, b) if b > a else None


def default_window(session) -> tuple[float, float]:
    """The stretch to describe when none is asked for: the counted walk, else the whole recording (see walk_window and walk_note)."""
    return walk_window(session) or (0.0, recording_ms(session))


def walk_note(session) -> str | None:
    """A plain sentence when the counted walk is not the whole walk of the session: the whole recording is used because the walk lies outside it or is a
    single moment, or only the part of the walk inside the recording is counted. None when there is no walk, or all of it lies inside the recording."""
    walk = _raw_walk(session)
    if walk is None:
        return None
    counted = walk_window(session)
    if counted is None:
        return WALK_OUTSIDE_NOTE if walk[1] > walk[0] else WALK_POINT_NOTE
    return WALK_CLIPPED_NOTE if counted[0] > walk[0] or counted[1] < walk[1] else None


def is_eye_pupil_line(track) -> bool:
    """True for the eye tracker's own pupil lines (session.py makes them): they get no row in the signals table, their numbers are eye.pupil_mm."""
    return str(getattr(track, "id", "")).startswith(EYE_PUPIL_PREFIX) and getattr(track, "source", None) == EYE_SOURCE


def is_restricted(track) -> bool:
    """True for a track that must not leave the program in any table (Track.restricted: the estimates of the optional face plug-in). Read with getattr:
    a hand-made track object, or one from older code, has no such field and is not restricted."""
    return bool(getattr(track, "restricted", False))


def signal_tracks(session) -> list:
    """The tracks that get a row in the signals table of compute() and columns in segments.csv (and in every export built on them: the statistics and
    tidy files): every track of the session (after the user's shifts) except the eye tracker's own pupil lines and every RESTRICTED track."""
    return [tr for tr in (_first(session, "effective_tracks", "tracks", []) or []) if not is_eye_pupil_line(tr) and not is_restricted(tr)]


def local_iso(session, ms: float) -> str | None:
    """The clock time of `ms` since the recording start as ISO 8601 with the UTC offset (None when the time zone rules are not available)."""
    try:
        return timeutil.local_text(int(session.neon.start_ns) + round(ms * 1e6), session.tz)
    except (ValueError, OverflowError, OSError, AttributeError, TypeError):
        return None


def _about(x: float) -> str:
    """A share between 0 and 1 for a sentence: 'about 20 %', or 'less than 1 %' for a share that would round to 0."""
    return "less than 1 %" if 0 < x < 0.005 else f"about {round(100 * x)} %"


def usable_fix(lat, lon) -> bool:
    """A GPS fix has a position when both numbers are finite and on the globe, and it is not exactly (0, 0): that is what a phone reports without a fix,
    and it would add a step of 10,000 km to a walk. (The same rule as the loaders in urbanheat.py and gpx.py and the map.)"""
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and (lat != 0.0 or lon != 0.0)


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


class _Window:
    """The stretch the numbers describe: the asked-for one cut to the recording. `outside` = nothing of it lies inside the recording."""

    def __init__(self, session, t0_ms, t1_ms):
        a, b = _check_window(t0_ms, t1_ms)
        length = recording_ms(session)
        self.t0, self.t1 = max(a, 0.0), min(b, length)
        self.outside = self.t1 <= self.t0
        if self.outside:                                      # keep the window well formed: empty, at the nearest end of the recording
            self.t0 = self.t1 = min(max(a, 0.0), length)
        self.clipped = not self.outside and (self.t0 > a or self.t1 < b)
        self.ms = self.t1 - self.t0


# ---------------------------------------------------------------------------------------------------------------------------------
# eye movement
# ---------------------------------------------------------------------------------------------------------------------------------
def _events(neon, kind: str, win: _Window, notes: list[str]):
    """(the interval table, first row, end row, count, per minute) of the fixations / saccades / blinks that START in the window."""
    iv = neon.intervals(kind)
    t0 = iv.t0_ms
    lo, hi = bisect.bisect_left(t0, win.t0), bisect.bisect_left(t0, win.t1)
    count = hi - lo
    if len(t0) == 0:
        notes.append(f"This recording has no table of {kind}, so none are counted.")
    per_minute = count / (win.ms / 60000.0) if len(t0) and win.ms >= MIN_RATE_WINDOW_MS else None
    return iv, lo, hi, count, per_minute


def _column(iv, name: str, lo: int, hi: int) -> list[float]:
    """The finite values of an extra column of an interval table for rows lo..hi; a missing duration column is the length of the interval."""
    col = iv.extra.get(name)
    if col is None:
        if name != "duration_ms":
            return []
        return [b - a for a, b in zip(iv.t0_ms[lo:hi], iv.t1_ms[lo:hi]) if _finite(b - a)]
    return [v for v in col[lo:hi] if _finite(v)]


def _eye(session, win: _Window, notes: list[str]) -> dict:
    neon = session.neon
    g = neon.gaze()
    i0, i1 = bisect.bisect_left(g.t_ms, win.t0), bisect.bisect_left(g.t_ms, win.t1)
    n = i1 - i0
    xs, ys, ws = g.x[i0:i1], g.y[i0:i1], g.worn[i0:i1]
    blink = getattr(g, "blink", None)
    bs = blink[i0:i1] if blink is not None else itertools.repeat(0)        # (the export may have no 'blink id' column: then there is nothing to leave out)
    worn = n - ws.count(0)
    vx: list[float] = []
    vy: list[float] = []
    for x, y, w, b in zip(xs, ys, ws, bs):
        if w and not b and x - x == 0.0 and y - y == 0.0:                   # the glasses on, no blink (the position of a blink means nothing), a position
            vx.append(x)
            vy.append(y)
    if n == 0:
        notes.append("There are no gaze samples in this stretch.")
    elif worn < n:
        notes.append(f"The eye tracker was not worn for {_about(1 - worn / n)} of this stretch, so those moments are left out of the eye numbers.")

    fix, f0, f1, fcount, frate = _events(neon, "fixations", win, notes)
    sac, s0, s1, scount, _ = _events(neon, "saccades", win, notes)
    blk, b0, b1, bcount, brate = _events(neon, "blinks", win, notes)
    fdur = _column(fix, "duration_ms", f0, f1)
    bdur = _column(blk, "duration_ms", b0, b1)
    mean_x, sd_x = _mean_sd(vx)
    mean_y, sd_y = _mean_sd(vy)
    pupil_l, pupil_r = _pupil(neon, g, win, notes)
    out = {
        "gaze_samples": n,
        "worn_fraction": worn / n if n else None,
        "valid_fraction": len(vx) / n if n else None,
        "fixations": {"count": fcount, "per_minute": frate, "mean_duration_ms": _mean(fdur), "median_duration_ms": statistics.median(fdur) if fdur else None},
        "saccades": {"count": scount, "mean_amplitude_deg": _mean(_column(sac, "amplitude_deg", s0, s1)),
                     "mean_peak_velocity_px_s": _mean(_column(sac, "peak_velocity_px_s", s0, s1))},
        "blinks": {"count": bcount, "per_minute": brate, "mean_duration_ms": _mean(bdur)},
        "pupil_mm": {"left": pupil_l, "right": pupil_r},
        "gaze_px": {"mean_x": mean_x, "mean_y": mean_y, "sd_x": sd_x, "sd_y": sd_y},
    }
    return out


def _pupil(neon, gaze, win: _Window, notes: list[str]) -> tuple[float | None, float | None]:
    """Mean pupil size of the left and right eye over the 0.1 s steps inside the window that have a value while the glasses were worn and no blink was going on
    (judged by the gaze sample nearest to the step)."""
    p = neon.pupil()
    if p is None:
        notes.append("This export has no pupil sizes.")
        return None, None
    t, left, right = p
    lo, hi = bisect.bisect_left(t, win.t0), bisect.bisect_left(t, win.t1)
    gt, gw, ng = gaze.t_ms, gaze.worn, len(gaze.t_ms)
    gb = getattr(gaze, "blink", None)
    ls: list[float] = []
    rs: list[float] = []
    j = bisect.bisect_left(gt, t[lo]) if lo < hi and ng else 0
    for k in range(lo, hi):
        tm = t[k]
        while j < ng and gt[j] < tm:
            j += 1
        if ng:                                                  # the nearest gaze sample, before or after the step
            near = j if j < ng and (j == 0 or gt[j] - tm < tm - gt[j - 1]) else j - 1
            if not gw[near] or (gb is not None and gb[near]):
                continue
        if _finite(left[k]):
            ls.append(left[k])
        if _finite(right[k]):
            rs.append(right[k])
    return _mean(ls), _mean(rs)


# ---------------------------------------------------------------------------------------------------------------------------------
# route
# ---------------------------------------------------------------------------------------------------------------------------------
class _RouteTimes:
    """The fix times of a route in milliseconds since the recording start, whether the route stores them as t_ms or as absolute t_ns."""

    def __init__(self, route, start_ns: int):
        self.lat, self.lon = route.lat, route.lon
        t_ms = getattr(route, "t_ms", None)
        if t_ms is not None:
            self._t, self._key = t_ms, None
        else:
            self._t = route.t_ns
            self._key = lambda ns: (ns - start_ns) / 1e6
        self.n = min(len(self._t), len(self.lat), len(self.lon))

    def at(self, i: int) -> float:
        return self._t[i] if self._key is None else self._key(self._t[i])

    def left(self, ms: float) -> int:
        """Index of the first fix at or after `ms`."""
        return bisect.bisect_left(self._t, ms) if self._key is None else bisect.bisect_left(self._t, ms, hi=self.n, key=self._key)

    def right(self, ms: float) -> int:
        """Index of the first fix after `ms`."""
        return bisect.bisect_right(self._t, ms) if self._key is None else bisect.bisect_right(self._t, ms, hi=self.n, key=self._key)


def _route(session, win: _Window, notes: list[str]) -> dict:
    route = _first(session, "effective_route", "route")
    if route is None or len(route.lat) == 0:
        notes.append("This recording has no phone GPS route, so there is no distance or speed.")
        return {"fixes": 0, "coverage_fraction": None, "distance_m": None, "mean_speed_ms": None, "max_speed_ms": None}
    r = _RouteTimes(route, session.neon.start_ns)
    fixes = r.left(win.t1) - r.left(win.t0)
    distance = covered = 0.0
    fastest = None
    counted = 0
    i = max(r.right(win.t0) - 1, 0)                             # the step i joins fix i and fix i + 1
    while i + 1 < r.n:
        ta, tb = r.at(i), r.at(i + 1)
        if ta >= win.t1:
            break
        overlap = min(tb, win.t1) - max(ta, win.t0)
        step = tb - ta
        if overlap > 0 and 0 < step < HOLE_MS and usable_fix(r.lat[i], r.lon[i]) and usable_fix(r.lat[i + 1], r.lon[i + 1]):
            d = _haversine_m(r.lat[i], r.lon[i], r.lat[i + 1], r.lon[i + 1])
            distance += d * (overlap / step)
            covered += overlap
            counted += 1
            speed = d / (step / 1000.0)
            fastest = speed if fastest is None or speed > fastest else fastest
        i += 1
    coverage = min(1.0, covered / win.ms) if win.ms > 0 else None
    if coverage is not None and coverage < 0.99 and not win.outside:
        if coverage == 0.0:
            notes.append("The phone GPS route has no usable position in this stretch, so there is no distance or speed.")
        else:
            share = "less than 1 %" if coverage < 0.005 else f"only {_about(coverage)}"
            notes.append(f"The phone GPS route covers {share} of this stretch (the rest has no GPS position, or lies in gaps of 5 seconds or more), "
                         "so the distance may be too short.")
    if counted:
        notes.append(GPS_NOISE_NOTE)
    return {"fixes": fixes, "coverage_fraction": coverage,
            "distance_m": distance if counted else None,
            "mean_speed_ms": distance / (covered / 1000.0) if counted else None,
            "max_speed_ms": fastest}


# ---------------------------------------------------------------------------------------------------------------------------------
# signals
# ---------------------------------------------------------------------------------------------------------------------------------
_EMPTY_STATS = {"n": 0, "coverage_fraction": 0.0, "mean": None, "min": None, "max": None, "first": None, "last": None}


def _step_stats(t, v, dt: float, win: _Window) -> dict:
    """A step track: value i holds for [t[i], t[i] + dt). Mean weighted by the overlap of each step with the window."""
    lo, hi = bisect.bisect_right(t, win.t0 - dt), bisect.bisect_left(t, win.t1)
    weights: list[float] = []
    values: list[float] = []
    for i in range(lo, hi):
        x = v[i]
        if x - x != 0.0:                                        # missing (NaN) or infinite: the step has no value
            continue
        o = min(t[i] + dt, win.t1) - max(t[i], win.t0)
        if o > 0:
            weights.append(o)
            values.append(x)
    if not values:
        return dict(_EMPTY_STATS)
    try:
        mean = math.fsum(w * x for w, x in zip(weights, values)) / math.fsum(weights)
    except OverflowError:
        mean = math.nan
    return {"n": len(values), "coverage_fraction": min(1.0, math.fsum(weights) / win.ms) if win.ms > 0 else None,
            "mean": mean, "min": min(values), "max": max(values), "first": values[0], "last": values[-1]}


def _line_stats(t, v, win: _Window) -> dict:
    """A line track: the samples inside the window."""
    lo, hi = bisect.bisect_left(t, win.t0), bisect.bisect_left(t, win.t1)
    values = [x for x in v[lo:hi] if x - x == 0.0]
    if not values:
        return dict(_EMPTY_STATS)
    gaps = [b - a for a, b in zip(t[lo:hi], t[lo + 1:hi])]
    typical = statistics.median(gaps) if gaps else None
    coverage = None if typical is None or win.ms <= 0 else min(1.0, len(values) * typical / win.ms)
    return {"n": len(values), "coverage_fraction": coverage, "mean": _mean(values), "min": min(values), "max": max(values),
            "first": values[0], "last": values[-1]}


def _step_word(dt_ms: float) -> str:
    """'minute' for 60000, 'hour' for 3600000, else 'N seconds' (the name of one step in a sentence)."""
    if dt_ms == 60000.0:
        return "minute"
    if dt_ms == 3600000.0:
        return "hour"
    seconds = dt_ms / 1000.0
    return f"{seconds:g} second" + ("" if seconds == 1 else "s")


def _signals(session, win: _Window, notes: list[str]) -> list[dict]:
    out = []
    short_steps: set[float] = set()                             # the step lengths of the signals whose steps are longer than the window
    aligned_loosely = False
    for tr in signal_tracks(session):
        step = tr.kind == "step" and tr.dt_ms is not None and math.isfinite(tr.dt_ms) and tr.dt_ms > 0
        stats = _step_stats(tr.t_ms, tr.v, float(tr.dt_ms), win) if step else _line_stats(tr.t_ms, tr.v, win)
        if stats["n"]:
            if step and not win.outside and win.ms < tr.dt_ms:
                short_steps.add(float(tr.dt_ms))
            aligned_loosely = aligned_loosely or tr.source in ALIGN_SOURCES
        out.append({"id": tr.id, "label": tr.label, "unit": tr.unit, "group": tr.group, **stats})
    for dt in sorted(short_steps):
        word = _step_word(dt)
        notes.append(f"One value per {word}: in a stretch this short, the number of such a signal describes the whole {word}, not only the stretch.")
    if aligned_loosely:
        notes.append("Wristband, air sensor and weather values line up with the video only to about a minute (inferred), so they cannot say what "
                     "happened second by second.")
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the two public functions
# ---------------------------------------------------------------------------------------------------------------------------------
def _clean(obj, dropped: list):
    """The same structure with every NaN / infinite float replaced by None (`dropped` collects a marker for each)."""
    if isinstance(obj, float) and not math.isfinite(obj):
        dropped.append(1)
        return None
    if isinstance(obj, dict):
        return {k: _clean(v, dropped) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean(v, dropped) for v in obj]
    return obj


def _window_notes(win: _Window, notes: list[str]) -> None:
    if win.outside:
        notes.append("This stretch lies outside the recording, so there is nothing to count.")
    elif win.clipped:
        notes.append("This stretch reaches outside the recording; only the part inside the recording is counted.")
    if not win.outside and win.ms < MIN_RATE_WINDOW_MS:
        notes.append("This stretch is shorter than 5 seconds, so no rates per minute are given.")


def compute(session, t0_ms: float, t1_ms: float) -> dict:
    """The "metrics" JSON for the stretch [t0_ms, t1_ms) (docs/FEATURES_SPEC.md section 1; the definitions are in the module text above).
    Raises ValueError (a plain sentence) when a time is not a number or the end is not after the start."""
    win = _Window(session, t0_ms, t1_ms)
    notes: list[str] = []
    _window_notes(win, notes)
    result = {
        "window": {"t0_ms": win.t0, "t1_ms": win.t1, "duration_s": win.ms / 1000.0, "start_local": local_iso(session, win.t0), "end_local": local_iso(session, win.t1)},
        "eye": _eye(session, win, notes),
        "route": _route(session, win, notes),
        "signals": _signals(session, win, notes),
        "notes": notes,
    }
    dropped: list = []
    result = _clean(result, dropped)
    if dropped:
        result["notes"].append(_TOO_BIG)
    result["notes"] = list(dict.fromkeys(result["notes"]))      # the same sentence twice is said once
    return result


def _bins(bins) -> tuple[int, int]:
    ok = isinstance(bins, (tuple, list)) and len(bins) == 2 and all(isinstance(b, int) and not isinstance(b, bool) and BINS_MIN <= b <= BINS_MAX for b in bins)
    if not ok:
        raise ValueError(f"The grid must have between {BINS_MIN} and {BINS_MAX} cells in each direction.")
    return int(bins[0]), int(bins[1])


def gaze_density(session, t0_ms: float, t1_ms: float, bins=(32, 24)) -> dict:
    """The "gazemap" JSON: counts of the worn gaze samples with a finite position inside the camera picture, in a grid of bins = (nx, ny) cells
    (each between 4 and 128), for the stretch [t0_ms, t1_ms) cut to the recording. Raises ValueError (a plain sentence) for a bad window or grid."""
    nx, ny = _bins(bins)
    win = _Window(session, t0_ms, t1_ms)
    neon = session.neon
    g = neon.gaze()
    width, height = g.width_px, g.height_px
    i0, i1 = bisect.bisect_left(g.t_ms, win.t0), bisect.bisect_left(g.t_ms, win.t1)
    counts = [[0] * nx for _ in range(ny)]
    sx, sy = nx / width, ny / height
    placed = outside = blinking = 0
    blink = getattr(g, "blink", None)
    bs = blink[i0:i1] if blink is not None else itertools.repeat(0)
    for x, y, w, b in zip(g.x[i0:i1], g.y[i0:i1], g.worn[i0:i1], bs):
        if not w:
            continue
        if b:                                                     # a blink: the position it lists means nothing
            blinking += 1
            continue
        if 0 <= x < width and 0 <= y < height:                    # NaN and infinity fail this test
            counts[min(ny - 1, int(y * sy))][min(nx - 1, int(x * sx))] += 1
            placed += 1
        elif x - x == 0.0 and y - y == 0.0:
            outside += 1
    fix = neon.intervals("fixations")
    lo, hi = bisect.bisect_left(fix.t0_ms, win.t0), bisect.bisect_left(fix.t0_ms, win.t1)
    pick = range(lo, hi) if hi - lo <= MAX_FIXATION_DOTS else [lo + (j * (hi - lo)) // MAX_FIXATION_DOTS for j in range(MAX_FIXATION_DOTS)]
    xs, ys, durs = fix.extra.get("x_px"), fix.extra.get("y_px"), fix.extra.get("duration_ms")
    dots = []
    if xs is not None and ys is not None:
        for i in pick:
            if _finite(xs[i]) and _finite(ys[i]):
                d = durs[i] if durs is not None else fix.t1_ms[i] - fix.t0_ms[i]
                dots.append({"x": float(xs[i]), "y": float(ys[i]), "duration_ms": _num(d)})
    if win.outside:
        note = "This stretch lies outside the recording, so there is nothing to show."
    elif i1 == i0:
        note = "There are no gaze samples in this stretch."
    elif placed == 0:
        note = "No gaze sample in this stretch could be placed on the picture (the glasses were off, the eyes were not found, or a blink was going on)."
    else:
        note = f"Based on {placed} gaze sample{'s' if placed != 1 else ''} (glasses worn, eyes found)."
        if blinking:
            note += f" {blinking} further sample{'s' if blinking != 1 else ''} taken during blinks {'are' if blinking != 1 else 'is'} left out."
        if outside:
            note += f" {outside} further sample{'s' if outside != 1 else ''} fell outside the camera picture and {'are' if outside != 1 else 'is'} left out."
    return {"width_px": width, "height_px": height, "bins": [nx, ny], "n": placed, "samples_total": i1 - i0, "max": max((max(row) for row in counts), default=0),
            "counts": counts, "fixations": dots, "note": note}


# ---------------------------------------------------------------------------------------------------------------------------------
# the list of stretches (segments.csv and every other export that needs the same stretches)
# ---------------------------------------------------------------------------------------------------------------------------------
# The sentences of the "window note" of a row. api_metrics.py writes segments.csv from this list (its POINT_NOTE ... NO_WALK_NOTE are these constants).
SEGMENT_POINT_NOTE = "A mark without an end: the 5 seconds after it are used."
SEGMENT_CLIPPED_NOTE = "The stretch reaches outside the recording; only the part inside is counted."
SEGMENT_OUTSIDE_NOTE = "The stretch lies outside the recording, so there is nothing to count."
SEGMENT_NO_WALK_NOTE = "This recording has no walk (no phone GPS route), so there are no numbers for it."


class SegmentWindow(NamedTuple):
    """One stretch of the list made by `segment_windows`. Text fields are plain (no guard against spreadsheet formulas: that belongs to the file).

    segment_id    "recording", "walk" or "annotation:<id>"
    label         "Whole recording", "The walk", or the annotation's label ("(no label)" when it has none)
    kind          "recording", "walk" or "annotation"
    lane, note    the annotation's lane and note (empty for the other kinds, and for an annotation that has none)
    window        (start, end) in milliseconds since the recording start as asked for, NOT cut to the recording (a point is already widened to 5 seconds);
                  None when there is no stretch at all (a recording without a walk)
    cut           the part of `window` that lies inside the recording, the same two numbers `compute` reports as its window; an empty stretch
                  (start == end, at the nearest end of the recording) when nothing of it lies inside; None when `window` is None or empty
    point         True for a mark without an end
    window_note   what is special about the stretch, in one plain sentence or several (empty when nothing is); for the walk it is `walk_note`
    """
    segment_id: str
    label: str
    kind: str
    lane: str
    note: str
    window: tuple[float, float] | None
    cut: tuple[float, float] | None
    point: bool
    window_note: str


def _segment_note(win: _Window, point: bool) -> str:
    notes = [SEGMENT_POINT_NOTE] if point else []
    if win.outside:
        notes.append(SEGMENT_OUTSIDE_NOTE)
    elif win.clipped:
        notes.append(SEGMENT_CLIPPED_NOTE)
    return " ".join(notes)


def segment_windows(session, items) -> list[SegmentWindow]:
    """Every stretch that segments.csv describes, in the order of its rows (see the module text): the whole recording, the walk, and one per annotation in
    `items` (the dicts of the annotation store) by start, then id. A new list every call; `items` is not changed. Raises ValueError for an annotation whose
    start is not a number. The walk is the counted walk (`walk_window`); when it lies outside the recording (or is a single moment) the stretch is the whole
    recording and the window note says why; a recording without a walk has `window` None. An empty stretch (a recording of length 0) has `cut` None and the
    "no walk" sentence, as in 0.4.0."""
    length = recording_ms(session)
    counted, note = walk_window(session), walk_note(session)
    if counted is None and note is not None:
        counted = (0.0, length)
    raw = [("recording", "Whole recording", "recording", "", "", (0.0, length), False),
           ("walk", "The walk", "walk", "", "", counted, False)]
    for a in sorted(items, key=lambda it: (it["t0_ms"], it["id"])):
        t0, t1, point = segment_window(a["t0_ms"], a.get("t1_ms"))
        raw.append((f"annotation:{a['id']}", a.get("label") or "(no label)", "annotation", a.get("lane", ""), a.get("note", ""), (t0, t1), point))
    out = []
    for segment_id, label, kind, lane, text, window, point in raw:
        if window is None or window[1] <= window[0]:
            out.append(SegmentWindow(segment_id, label, kind, lane, text, window, None, point, SEGMENT_NO_WALK_NOTE))
            continue
        win = _Window(session, *window)
        out.append(SegmentWindow(segment_id, label, kind, lane, text, window, (win.t0, win.t1), point, (note or "") if kind == "walk" else _segment_note(win, point)))
    return out
