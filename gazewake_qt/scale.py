"""The numbers behind the timeline and the video view, free of Qt (so they are tested with the standard library alone): clean signal arrays, decimation to one
(min, max) pair per pixel column, nice time ticks, zoom and pan of the visible window, the letterboxed picture rectangle and time formatting.

Times are milliseconds since the first video frame, as everywhere in GazeWake. Decimation uses `bisect` and slices of `array('d')` (the min and max of a slice run
in C), so drawing minutes of 200 Hz data costs a few milliseconds per track; no numpy.
"""
from __future__ import annotations

import array
import bisect
import math

__all__ = ["TrackData", "gaze_speed", "column_minmax", "visible_points", "split_runs", "interval_range", "nice_step", "format_time", "zoom_about", "pan_view", "fit_rect",
           "MIN_SPAN_MS"]

MIN_SPAN_MS = 200.0                                    # the timeline cannot be zoomed in further than this
_STEPS_MS = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10_000, 15_000, 30_000, 60_000, 120_000, 300_000, 600_000, 900_000, 1_800_000, 3_600_000,
             7_200_000, 21_600_000)


class TrackData:
    """One signal for drawing: the samples without NaN (a NaN would poison min() and max()), the gap length that breaks a line, and a robust value range
    (1st to 99th percentile, so one spike does not flatten the rest). `t` and `v` are array('d') of equal length, sorted by time."""

    def __init__(self, track_id: str, label: str, unit: str, group: str, t_ms, v):
        keep = [i for i, x in enumerate(v) if x == x and abs(x) != math.inf]
        self.id, self.label, self.unit, self.group = track_id, label, unit, group
        self.t = array.array("d", (t_ms[i] for i in keep))
        self.v = array.array("d", (v[i] for i in keep))
        n = len(self.t)
        if n > 1:
            gaps = sorted(self.t[i + 1] - self.t[i] for i in range(0, n - 1, max(1, (n - 1) // 2000)))
            self.gap_ms = max(gaps[len(gaps) // 2] * 4.0, 1e-3)
        else:
            self.gap_ms = 1000.0
        if n:
            ordered = sorted(self.v)
            lo, hi = ordered[int((n - 1) * 0.01)], ordered[int((n - 1) * 0.99)]
            if hi - lo < 1e-12:
                lo, hi = ordered[0], ordered[-1]
            if hi - lo < 1e-12:
                lo, hi = lo - 0.5, hi + 0.5
            pad = (hi - lo) * 0.06
            self.lo, self.hi = lo - pad, hi + pad
        else:
            self.lo, self.hi = 0.0, 1.0

    @classmethod
    def from_track(cls, track) -> "TrackData":
        """From a `gazewake.session.Track` (t_ms and v)."""
        return cls(track.id, track.label, track.unit, track.group, track.t_ms, track.v)

    def __len__(self) -> int:
        return len(self.t)

    def value_at(self, ms: float):
        """The value of the latest sample not later than `ms` (None before the first sample or when the last sample is more than a gap older)."""
        i = bisect.bisect_right(self.t, ms) - 1
        if i < 0 or ms - self.t[i] > self.gap_ms:
            return None
        return self.v[i]


def gaze_speed(gaze) -> TrackData:
    """A derived signal from the gaze table: the speed of the gaze point in scene pixels per second between consecutive samples (NaN where a sample is empty,
    which `TrackData` drops). It makes the 200 Hz table visible as a track; it is computed here, not read from the export."""
    t, x, y = gaze.t_ms, gaze.x, gaze.y
    v = array.array("d", [math.nan]) * len(t)
    for i in range(1, len(t)):
        dt = t[i] - t[i - 1]
        if dt > 0 and x[i] == x[i] and x[i - 1] == x[i - 1] and y[i] == y[i] and y[i - 1] == y[i - 1]:
            v[i] = math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]) / dt * 1000.0
    return TrackData("derived_gaze_speed", "Gaze speed", "px/s", "Derived", t, v)


def column_minmax(t, v, v0: float, v1: float, ncols: int):
    """[(column, min, max), ...] for the columns of [v0, v1] split into `ncols` equal parts that hold at least one sample (empty columns are left out, which
    is what breaks the drawing at gaps). A sample at v1 belongs to the last column."""
    if ncols <= 0 or v1 <= v0:
        return []
    a, b = bisect.bisect_left(t, v0), bisect.bisect_right(t, v1)
    if b <= a:
        return []
    out, prev, span = [], a, v1 - v0
    for c in range(ncols):
        nxt = b if c == ncols - 1 else bisect.bisect_left(t, v0 + span * (c + 1) / ncols, prev, b)
        if nxt > prev:
            seg = v[prev:nxt]
            out.append((c, min(seg), max(seg)))
        prev = nxt
    return out


def visible_points(t, v, v0: float, v1: float):
    """The samples inside [v0, v1] plus one before and one after (so a line runs to the edge): (times, values) as lists."""
    a = max(0, bisect.bisect_left(t, v0) - 1)
    b = min(len(t), bisect.bisect_right(t, v1) + 1)
    return list(t[a:b]), list(v[a:b])


def split_runs(times, gap_ms: float):
    """Index ranges [(start, stop), ...] of consecutive samples that are not more than `gap_ms` apart."""
    runs, start = [], 0
    for i in range(1, len(times)):
        if times[i] - times[i - 1] > gap_ms:
            runs.append((start, i))
            start = i
    if times:
        runs.append((start, len(times)))
    return runs


def interval_range(t0_ms, t1_ms, v0: float, v1: float) -> tuple[int, int]:
    """Row range [a, b) of the intervals (sorted, not overlapping) that touch the window [v0, v1]."""
    a = bisect.bisect_left(t1_ms, v0)
    b = bisect.bisect_right(t0_ms, v1)
    return a, max(a, b)


def nice_step(span_ms: float, max_ticks: int) -> float:
    """The smallest 'round' tick step (1, 2, 5 ms ... seconds, minutes, hours) so that the window has at most `max_ticks` ticks."""
    max_ticks = max(1, int(max_ticks))
    for step in _STEPS_MS:
        if span_ms / step <= max_ticks:
            return float(step)
    return float(_STEPS_MS[-1])


def format_time(ms: float, decimals: int = 3) -> str:
    """'m:ss.mmm' (or 'h:mm:ss.mmm' from one hour); `decimals` 0..3 digits of a second. Negative times get a minus sign."""
    sign = "-" if ms < 0 else ""
    total = abs(ms)
    unit = 10 ** (3 - decimals)
    whole = int(total / unit + 0.5) * unit                        # round to the shown precision first, so 59.9996 s does not show as 0:59.999
    secs, frac = divmod(whole, 1000)
    mins, sec = divmod(int(secs), 60)
    hours, mins = divmod(mins, 60)
    tail = f".{int(frac) // unit:0{decimals}d}" if decimals else ""
    if hours:
        return f"{sign}{hours}:{mins:02d}:{sec:02d}{tail}"
    return f"{sign}{mins}:{sec:02d}{tail}"


def zoom_about(v0: float, v1: float, anchor: float, factor: float, lo: float, hi: float, min_span: float = MIN_SPAN_MS) -> tuple[float, float]:
    """The window [v0, v1] scaled by `factor` (< 1 zooms in) so that the time `anchor` stays under the same screen position; kept inside [lo, hi]."""
    full = max(hi - lo, 1e-9)
    span = max(min(min_span, full), min(full, (v1 - v0) * factor))
    frac = (anchor - v0) / max(v1 - v0, 1e-9)
    frac = max(0.0, min(1.0, frac))
    n0 = anchor - frac * span
    return pan_view(n0, n0 + span, 0.0, lo, hi)


def pan_view(v0: float, v1: float, delta: float, lo: float, hi: float) -> tuple[float, float]:
    """The window moved by `delta` ms and pushed back inside [lo, hi] (its length is kept)."""
    span = v1 - v0
    n0 = v0 + delta
    if n0 < lo:
        n0 = lo
    if n0 + span > hi:
        n0 = hi - span
    n0 = max(lo, n0)
    return n0, n0 + span


def fit_rect(avail_w: float, avail_h: float, content_w: float, content_h: float) -> tuple[float, float, float, float]:
    """(x, y, w, h) of the largest rectangle with the aspect of the content that fits in the available area, centred (the letterbox of the video)."""
    if avail_w <= 0 or avail_h <= 0 or content_w <= 0 or content_h <= 0:
        return 0.0, 0.0, 0.0, 0.0
    k = min(avail_w / content_w, avail_h / content_h)
    w, h = content_w * k, content_h * k
    return (avail_w - w) / 2.0, (avail_h - h) / 2.0, w, h
