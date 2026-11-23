"""The numbers behind the timeline and the video view, free of Qt (so they are tested with the standard library alone): clean signal arrays, decimation to one
(min, max) pair per pixel column, nice time ticks, zoom and pan of the visible window, the letterboxed picture rectangle and time formatting.

Times are milliseconds since the first video frame, as everywhere in GazeWake. A signal is drawn from its `Pyramid`: bins of a fixed width on an absolute time grid
(width 2**e ms), with the minimum, maximum, sum and count of the samples in each bin and the same for bins of twice, four times ... the width, all built once with
`bisect` and slices of `array('d')` (the min, max and sum of a slice run in C). A redraw reads at most one bin per pixel column of a track (`Pyramid.columns`), however
long the recording is; no numpy.
"""
from __future__ import annotations

import array
import bisect
import itertools
import math
import operator

__all__ = ["TrackData", "Pyramid", "Columns", "gaze_speed", "column_minmax", "visible_points", "split_runs", "interval_range", "nice_step", "format_time", "zoom_about",
           "pan_view", "fit_rect", "MIN_SPAN_MS", "break_runs"]

CHECK_EVERY = 20_000                                   # rows between two looks at a cancel check in the long loops (the check is a function the caller gives)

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
        if any(b < a for a, b in zip(self.t, itertools.islice(self.t, 1, None))):             # every lookup below is a bisect: the samples must be in time order
            order = sorted(range(len(self.t)), key=self.t.__getitem__)
            self.t, self.v = array.array("d", (self.t[i] for i in order)), array.array("d", (self.v[i] for i in order))
        self._pyramid: Pyramid | None = None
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

    @property
    def pyramid(self) -> "Pyramid":
        """The bins the timeline draws from. The loader builds it on its worker thread (`build_pyramid`); one that is asked for before that is built here, once."""
        if self._pyramid is None:
            self._pyramid = Pyramid(self.t, self.v, gap_ms=self.gap_ms)
        return self._pyramid

    def build_pyramid(self, check=None) -> "Pyramid":
        """(Re)build the pyramid. `check` is called every few thousand rows and may raise to stop the work (the loader's cancel)."""
        self._pyramid = Pyramid(self.t, self.v, gap_ms=self.gap_ms, check=check)
        return self._pyramid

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


class _Level:
    """One level of a pyramid: bins of `w` ms on the absolute grid (bin k holds the samples with k*w <= t < (k+1)*w), from bin `k0` on, one entry per bin
    (an empty bin has count 0, min +inf, max -inf, sum 0, so that two bins merge by min, max and addition alone)."""
    __slots__ = ("w", "k0", "mn", "mx", "sm", "cnt")

    def __init__(self, w: float, k0: int, mn, mx, sm, cnt):
        self.w, self.k0, self.mn, self.mx, self.sm, self.cnt = w, k0, mn, mx, sm, cnt

    def __len__(self) -> int:
        return len(self.cnt)


class Columns:
    """What one redraw of one signal reads from its pyramid: the level used, its bin width, the bin range of the window and the non-empty bins in it as
    `entries` = [(bin number, min, max, mean, count), ...] in time order. `touched` is how many bins were read: never more than the columns asked for."""
    __slots__ = ("level", "width_ms", "k_lo", "k_hi", "entries", "touched")

    def __init__(self, level: int, width_ms: float, k_lo: int, k_hi: int, entries: list, touched: int):
        self.level, self.width_ms, self.k_lo, self.k_hi, self.entries, self.touched = level, width_ms, k_lo, k_hi, entries, touched


MAX_LEVELS = 60
MAX_BASE_BINS = 4_000_000                           # the finest level never has more bins than this (a very long, sparse signal gets wider bins)


def _base_width(t) -> float:
    """The width (a power of two, in ms) of the finest bins: the smallest one that is at least twice the typical spacing of the samples, so that a bin holds two or
    more samples (a finer pyramid would cost more memory than the samples and would not be used: a window with so few samples per pixel is drawn from the samples)."""
    n = len(t)
    if n < 2:
        return 1.0
    step = max(1, (n - 1) // 2000)
    gaps = sorted(t[i + 1] - t[i] for i in range(0, n - 1, step) if t[i + 1] > t[i])
    spacing = gaps[len(gaps) // 2] if gaps else 1.0
    e = math.ceil(math.log2(max(2.0 * spacing, 1e-6)))
    span = max(t[-1] - t[0], 1e-6)
    while span / 2.0 ** e > MAX_BASE_BINS:
        e += 1
    return 2.0 ** max(e, -10)


class Pyramid:
    """The min, max, mean and count of a signal in bins of fixed width on an ABSOLUTE time grid, at widths w0, 2*w0, 4*w0 ... (`w0` is a power of two, in ms).

    Bin k of a level of width w holds the samples with k*w <= t < (k+1)*w; a bin without samples is a gap. Because the grid is absolute (not relative to the window),
    the entry of a bin does not change when the window moves, a window is covered by whole bins, and a bin of one level is exactly the merge of two bins of the level
    below. `columns(v0, v1, ncols)` picks the finest level for which the window needs at most `ncols` bins, so a redraw reads at most one entry per pixel column,
    however many samples the window holds. Built once (`Pyramid(t, v)`): one pass over the samples for the finest level, then pairwise merges (min and max are
    exact, sums and counts add up); `check()` (optional) is called every CHECK_EVERY bins and may raise to stop. The samples must be finite and sorted by time.
    """

    def __init__(self, t, v, *, w0: float | None = None, gap_ms: float | None = None, check=None):
        self.n = len(t)
        self.gap_ms = gap_ms
        self.levels: list[_Level] = []
        if self.n == 0:
            self.w0 = 1.0
            return
        if w0 is None:
            w0 = _base_width(t)
        if math.frexp(w0)[0] != 0.5:
            raise ValueError("the bin width must be a power of two (so that bin edges are exact)")
        self.w0 = float(w0)
        self.levels.append(self._finest(t, v, self.w0, check))
        while len(self.levels[-1]) > 2 and len(self.levels) < MAX_LEVELS:         # the grid has a boundary at time 0: a signal that crosses it keeps two bins at the top
            self.levels.append(self._merged(self.levels[-1]))

    @staticmethod
    def _finest(t, v, w: float, check) -> _Level:
        n = len(t)
        k_first, k_last = math.floor(t[0] / w), math.floor(t[-1] / w)
        nb = k_last - k_first + 1
        mn, mx = array.array("d", [math.inf]) * nb, array.array("d", [-math.inf]) * nb
        sm, cnt = array.array("d", [0.0]) * nb, array.array("I", [0]) * nb
        i, floor, bisect_left = 0, math.floor, bisect.bisect_left
        done = 0
        while i < n:
            k = floor(t[i] / w)
            j = bisect_left(t, (k + 1) * w, i)
            seg = v[i:j]
            b = k - k_first
            mn[b], mx[b], sm[b], cnt[b] = min(seg), max(seg), sum(seg), j - i
            i = j
            done += 1
            if check is not None and done % CHECK_EVERY == 0:
                check()
        return _Level(w, k_first, mn, mx, sm, cnt)

    @staticmethod
    def _merged(low: _Level) -> _Level:
        """The next level: bin k of the new level is bins 2k and 2k+1 of `low`."""
        k0, mn, mx, sm, cnt = low.k0, low.mn, low.mx, low.sm, low.cnt
        if k0 & 1:                                                       # the first parent has only its second child
            mn, mx, sm, cnt = (array.array("d", [math.inf]) + mn, array.array("d", [-math.inf]) + mx, array.array("d", [0.0]) + sm, array.array("I", [0]) + cnt)
        if len(cnt) & 1:
            mn, mx, sm, cnt = (mn + array.array("d", [math.inf]), mx + array.array("d", [-math.inf]), sm + array.array("d", [0.0]), cnt + array.array("I", [0]))
        return _Level(low.w * 2.0, k0 >> 1, array.array("d", map(min, mn[0::2], mn[1::2])), array.array("d", map(max, mx[0::2], mx[1::2])),
                      array.array("d", map(operator.add, sm[0::2], sm[1::2])), array.array("I", map(operator.add, cnt[0::2], cnt[1::2])))

    def __len__(self) -> int:
        return self.n

    @property
    def nbytes(self) -> int:
        """The memory of the bins (28 bytes each)."""
        return sum(len(L) * 28 for L in self.levels)

    def level_for(self, v0: float, v1: float, ncols: int) -> int:
        """The finest level for which the window [v0, v1] touches at most `ncols` bins (the coarsest when even that needs more)."""
        for j, L in enumerate(self.levels):
            if math.floor(v1 / L.w) - math.floor(v0 / L.w) + 1 <= ncols:
                return j
        return len(self.levels) - 1

    def columns(self, v0: float, v1: float, ncols: int) -> Columns:
        """The non-empty bins of the window [v0, v1] at the level that needs at most `ncols` bins. Reads only bins that exist (the signal's own time range)."""
        if not self.levels or v1 < v0 or ncols <= 0:
            return Columns(0, self.w0, 0, -1, [], 0)
        j = self.level_for(v0, v1, ncols)
        L = self.levels[j]
        w = L.w
        k_lo, k_hi = max(math.floor(v0 / w), L.k0), min(math.floor(v1 / w), L.k0 + len(L) - 1)
        if k_hi < k_lo:
            return Columns(j, w, k_lo, k_hi, [], 0)
        a, b = k_lo - L.k0, k_hi - L.k0 + 1
        cnt, mn, mx, sm = L.cnt[a:b], L.mn[a:b], L.mx[a:b], L.sm[a:b]
        entries = [(k_lo + i, mn[i], mx[i], sm[i] / c, c) for i, c in enumerate(cnt) if c]
        return Columns(j, w, k_lo, k_hi, entries, b - a)

    def bin_stats(self, level: int, k: int):
        """(min, max, mean, count) of bin `k` of a level; None when the bin is empty or outside the signal. For tests and tool tips."""
        L = self.levels[level]
        i = k - L.k0
        if i < 0 or i >= len(L) or not L.cnt[i]:
            return None
        return L.mn[i], L.mx[i], L.sm[i] / L.cnt[i], L.cnt[i]


def break_runs(entries, width_ms: float, gap_ms: float):
    """Split the non-empty bins of a `Columns` into runs that are drawn as one piece: two neighbours are joined unless the empty bins between them add up to
    `gap_ms` or more (a real gap in the samples stays a gap, a single empty bin of a grid that is finer than the spacing does not cut a line)."""
    runs: list[list] = []
    for e in entries:
        if runs and (e[0] - runs[-1][-1][0] - 1) * width_ms < gap_ms:
            runs[-1].append(e)
        else:
            runs.append([e])
    return runs


def gaze_speed(gaze, check=None) -> TrackData:
    """A derived signal from the gaze table: the speed of the gaze point in scene pixels per second between consecutive samples (NaN where a sample is empty,
    which `TrackData` drops). It makes the 200 Hz table visible as a track; it is computed here, not read from the export. `check` (optional) is called every
    CHECK_EVERY rows and may raise to stop the work."""
    t, x, y = gaze.t_ms, gaze.x, gaze.y
    v = array.array("d", [math.nan]) * len(t)
    for i in range(1, len(t)):
        if check is not None and i % CHECK_EVERY == 0:
            check()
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
