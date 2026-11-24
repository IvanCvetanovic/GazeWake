"""The numbers behind the map panel: pure functions, no Qt, no `gazewake` import, no file and no network access (except `find_sibling_gpx`, which only LISTS
two folders). Everything here can be tested without a display.

A walk's GPS route is a handful of fixes (time, latitude, longitude, speed, accuracy), about one per second. The map panel draws it WITHOUT map tiles, so what it
needs is only geometry:

    route = clean_route(t_ms, lat, lon, speed, hacc)        # fixes without a time or a usable position are dropped, the rest is put in time order
    proj = make_projection(route.lat, route.lon)            # equirectangular: x east and y north in metres, scaled by the cosine of the mean latitude
    xs, ys = project_route(route, proj)
    view = fit_view(xs, ys, width, height)                  # one uniform scale (pixels per metre) so that the whole route fits
    index = RouteIndex(xs, ys)                              # nearest fix to a point, found with bisect (not a scan of every fix)
    pos = position_at(route, t_ms)                          # where the walker is at a time: interpolated, or held and marked "stale" inside a gap

The rules follow the web viewer (gazewake/web/js/map.js, which stays the reference): fixes this far apart or more (GAP_MS = 5000 ms) are not joined and the marker
holds still ("stale"); a fix at exactly latitude 0, longitude 0 has no position (that is what a phone reports without a fix); the route is coloured in BINS = 48 steps
of one blue ramp; a click or hover within PICK_TOLERANCE_PX of the route counts as "on the route". The distance counts the great-circle (haversine) steps shorter than
GAP_MS, like gazewake/metrics.py.
"""
from __future__ import annotations

import array
import bisect
import functools
import math
import os
from dataclasses import dataclass

__all__ = ["GAP_MS", "PICK_TOLERANCE_PX", "BINS", "EARTH_RADIUS_M", "MAX_SCALE", "PALETTE", "RouteData", "CleanRoute", "Position", "Projection", "View", "Hit", "RouteIndex",
           "Run", "usable_fix", "clean_route", "position_at", "make_projection", "project_route", "fit_view", "min_scale_for", "scale_fraction", "bin_of", "ramp_colour",
           "bin_colours", "bin_colour", "format_value", "value_range", "segment_bins", "segment_runs", "casing_parts", "thin", "nice_length", "format_length",
           "scale_bar", "grid_step", "haversine_m", "route_length_m", "overlap_state", "status_text", "format_speed", "find_sibling_gpx", "MIN_SPAN_M"]

GAP_MS = 5000.0                              # fixes this far apart or more are not joined, and the marker is marked stale
PICK_TOLERANCE_PX = 14.0                     # a click or hover within this many pixels of the route counts as "on the route"
BINS = 48                                    # colour steps of a coloured route
EARTH_RADIUS_M = 6_371_008.8                 # the sphere of gazewake/metrics.py
MAX_SCALE = 20.0                             # pixels per metre at the closest zoom (one fix every 1.4 m is then 28 px apart)
MIN_SPAN_M = 20.0                            # a route that is smaller than this (one place, a standing still) is shown as if it were this big
MIN_SCALE_FACTOR = 16.0                      # the view may be zoomed out to this many times the whole-route fit

# The chart palette of the web viewer's map (map.js PALETTE): one blue ramp for magnitude (the dark ramp is flipped so that "more" is always more vivid), plus the
# marker colours. Colours as '#rrggbb'; a casing is (colour, alpha).
PALETTE = {
    "light": {"route": "#2a78d6", "faint": "#86b6ef", "casing": ("#0b0b0b", 0.28), "live": "#eb6834", "ring": "#fcfcfb", "stale": "#898781", "start": "#008300",
              "end": "#0b0b0b", "gap": "#898781", "novalue": "#898781", "hover": "#0b0b0b",
              "ramp": ("#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b")},
    "dark": {"route": "#3987e5", "faint": "#184f95", "casing": ("#f0efec", 0.30), "live": "#d95926", "ring": "#f0efec", "stale": "#898781", "start": "#199e70",
             "end": "#f0efec", "gap": "#898781", "novalue": "#898781", "hover": "#f0efec",
             "ramp": ("#184f95", "#1c5cab", "#256abf", "#2a78d6", "#3987e5", "#5598e7", "#6da7ec", "#86b6ef", "#9ec5f4", "#b7d3f6")},
}


# ------------------------------------------------------------------------------------------------------------------------------------------------ the data
@dataclass
class RouteData:
    """The route of a recording as the loader hands it over: times in milliseconds since the start of the recording (the clock of the video and the timeline), then
    latitude and longitude in degrees, speed in m/s and horizontal accuracy in metres (NaN where unknown). The arrays are the session's own (shared, never changed)."""
    t_ms: object
    lat: object
    lon: object
    speed_ms: object
    hacc_m: object

    @property
    def n(self) -> int:
        return len(self.t_ms)


@dataclass
class CleanRoute:
    """The usable fixes, in time order. `dropped`: how many fixes had no time or no usable position; `reordered`: the fixes were not in time order."""
    n: int
    t: object
    lat: object
    lon: object
    speed: object
    hacc: object
    dropped: int = 0
    reordered: bool = False


@dataclass(frozen=True)
class Position:
    """Where the walker is at a time. state: "live" (a real or interpolated position), "stale" (inside a hole of GAP_MS or more: held at the last fix before it),
    "before" (earlier than the first fix: the first fix) or "after" (later than the last fix: the last fix). `i`: the fix at or before the time (0 for "before")."""
    state: str
    lat: float
    lon: float
    i: int
    gap_ms: float = 0.0


def usable_fix(lat, lon) -> bool:
    """Finite, on the globe, and not exactly (0, 0) (what a phone reports without a fix; the same rule as gazewake/metrics.py usable_fix and the web map)."""
    try:
        return math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and (lat != 0.0 or lon != 0.0)
    except TypeError:
        return False


def _col(values, n: int, fill: float = math.nan):
    if values is None:
        return array.array("d", [fill]) * n
    return values


def clean_route(t_ms, lat, lon, speed=None, hacc=None) -> CleanRoute | None:
    """The usable part of a route: a fix without a finite time or a usable position is dropped; the rest is put in time order (stable: fixes of one time keep their
    order). None when nothing is left. A column that is missing is NaN. Nothing is copied when every fix is usable and already in order."""
    n = min(len(t_ms), len(lat), len(lon))
    speed, hacc = _col(speed, n), _col(hacc, n)
    keep = [i for i in range(n) if math.isfinite(t_ms[i]) and usable_fix(lat[i], lon[i])]
    if not keep:
        return None
    reordered = any(t_ms[keep[k]] < t_ms[keep[k - 1]] for k in range(1, len(keep)))
    if reordered:
        keep.sort(key=lambda i: (t_ms[i], i))
    dropped = n - len(keep)
    if not dropped and not reordered and len(speed) >= n and len(hacc) >= n:
        return CleanRoute(n, t_ms, lat, lon, speed, hacc)

    def pick(col):
        return array.array("d", (col[i] if i < len(col) and math.isfinite(col[i]) else math.nan for i in keep))
    return CleanRoute(len(keep), array.array("d", (t_ms[i] for i in keep)), array.array("d", (lat[i] for i in keep)), array.array("d", (lon[i] for i in keep)),
                      pick(speed), pick(hacc), dropped, reordered)


def position_at(route: CleanRoute, t: float, max_gap_ms: float = GAP_MS) -> Position:
    """The walker's place at time `t` (ms): linear interpolation between the two fixes around `t`, but only when they are less than `max_gap_ms` apart. Exactly at a
    fix the position is real even if the next one is far away."""
    n, ts = route.n, route.t
    if not (t >= ts[0]):                                              # also true for NaN
        return Position("before", route.lat[0], route.lon[0], 0)
    if t > ts[n - 1]:
        return Position("after", route.lat[n - 1], route.lon[n - 1], n - 1)
    i = bisect.bisect_right(ts, t, 0, n) - 1
    if i >= n - 1:
        return Position("live", route.lat[n - 1], route.lon[n - 1], n - 1)
    span = ts[i + 1] - ts[i]
    if span >= max_gap_ms and t > ts[i]:
        return Position("stale", route.lat[i], route.lon[i], i, span)
    f = (t - ts[i]) / span if span > 0 else 0.0
    lon = route.lon[i]
    if f:                                                              # (exactly at a fix the position is that fix, untouched)
        lon = route.lon[i] + f * _wrap(route.lon[i + 1] - route.lon[i])   # the short way round: a walk across the date line is one piece
        if not -180.0 <= lon <= 180.0:
            lon = _wrap(lon)
    return Position("live", route.lat[i] + f * (route.lat[i + 1] - route.lat[i]), lon, i)


# ------------------------------------------------------------------------------------------------------------------------------------------------ projection and view
def _wrap(deg: float) -> float:
    """A longitude difference in degrees, brought into -180 .. 180 (a route across the date line is one piece)."""
    return (deg + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class Projection:
    """Equirectangular: x (east) and y (north) in metres from (lat0, lon0); a degree of longitude is `cos(lat0)` times as long as a degree of latitude, so shapes
    and distances are right near the middle of the route (the error grows with the route's size; for a walk it is far below a pixel)."""
    lat0: float
    lon0: float
    m_per_deg_lat: float
    m_per_deg_lon: float

    def project(self, lat: float, lon: float) -> tuple[float, float]:
        return _wrap(lon - self.lon0) * self.m_per_deg_lon, (lat - self.lat0) * self.m_per_deg_lat

    def unproject(self, x: float, y: float) -> tuple[float, float]:
        return self.lat0 + y / self.m_per_deg_lat, self.lon0 + x / self.m_per_deg_lon


def make_projection(lat, lon) -> Projection:
    """The projection centred on the mean of the fixes (the mean latitude sets the scale of the longitude)."""
    n = len(lat)
    if n == 0:
        raise ValueError("a projection needs at least one position")
    lat0 = math.fsum(lat) / n
    lon0 = lon[0] + math.fsum(_wrap(v - lon[0]) for v in lon) / n
    per_deg = EARTH_RADIUS_M * math.pi / 180.0
    return Projection(lat0, _wrap(lon0), per_deg, per_deg * max(math.cos(math.radians(lat0)), 1e-6))


def project_route(route: CleanRoute, proj: Projection) -> tuple[array.array, array.array]:
    xs, ys = array.array("d", bytes(8 * route.n)), array.array("d", bytes(8 * route.n))
    for i in range(route.n):
        xs[i], ys[i] = proj.project(route.lat[i], route.lon[i])
    return xs, ys


@dataclass
class View:
    """What the panel shows: the world point (cx, cy) in metres is at the middle of a panel of width x height pixels, `scale` pixels per metre (the same both ways)."""
    cx: float
    cy: float
    scale: float
    width: float
    height: float

    def to_px(self, x: float, y: float) -> tuple[float, float]:
        return self.width / 2.0 + (x - self.cx) * self.scale, self.height / 2.0 - (y - self.cy) * self.scale

    def to_world(self, px: float, py: float) -> tuple[float, float]:
        return self.cx + (px - self.width / 2.0) / self.scale, self.cy - (py - self.height / 2.0) / self.scale

    def zoom_about(self, factor: float, px: float, py: float, lo: float, hi: float = MAX_SCALE) -> bool:
        """Zoom by `factor` so that the world point under (px, py) stays under it. The scale stays within lo .. hi. True when the view changed."""
        new = min(max(self.scale * factor, lo), hi)
        if new == self.scale:
            return False
        wx, wy = self.to_world(px, py)
        self.scale = new
        self.cx = wx - (px - self.width / 2.0) / new
        self.cy = wy + (py - self.height / 2.0) / new
        return True

    def pan_px(self, dx: float, dy: float) -> None:
        """Move the picture by (dx, dy) pixels (the content follows the pointer)."""
        self.cx -= dx / self.scale
        self.cy += dy / self.scale

    def world_rect(self) -> tuple[float, float, float, float]:
        """(x0, y0, x1, y1) of the world that is on screen (west, south, east, north)."""
        x0, y1 = self.to_world(0.0, 0.0)
        x1, y0 = self.to_world(self.width, self.height)
        return x0, y0, x1, y1

    def copy(self) -> "View":
        return View(self.cx, self.cy, self.scale, self.width, self.height)


def fit_view(xs, ys, width: float, height: float, margins=(30.0, 30.0, 30.0, 34.0), min_span: float = MIN_SPAN_M, max_scale: float = MAX_SCALE) -> View:
    """The view that shows every point with room round it (margins left, top, right, bottom in pixels; less in a panel too small for them). One uniform scale, the
    content centred in what the margins leave. A route that is one point, one place, or a perfectly straight north-south or east-west line is fitted as if each side
    were at least `min_span` metres, so nothing divides by zero; the scale never exceeds `max_scale`."""
    width, height = max(float(width), 1.0), max(float(height), 1.0)
    ml, mt, mr, mb = (min(m, 0.2 * (width if k % 2 == 0 else height)) for k, m in enumerate(margins))
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span_x, span_y = max(x1 - x0, min_span), max(y1 - y0, min_span)
    avail_w, avail_h = max(width - ml - mr, 1.0), max(height - mt - mb, 1.0)
    scale = min(avail_w / span_x, avail_h / span_y, max_scale)
    mid_px, mid_py = ml + avail_w / 2.0, mt + avail_h / 2.0                     # where the middle of the route goes
    return View((x0 + x1) / 2.0 - (mid_px - width / 2.0) / scale, (y0 + y1) / 2.0 + (mid_py - height / 2.0) / scale, scale, width, height)


def min_scale_for(fit_scale: float) -> float:
    """The smallest scale the view may be zoomed out to (a long route can still be put in a corner, but not lost)."""
    return fit_scale / MIN_SCALE_FACTOR


# ------------------------------------------------------------------------------------------------------------------------------------------------ nearest fix
def _seg_d2(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    len2 = dx * dx + dy * dy
    u = min(1.0, max(0.0, ((px - ax) * dx + (py - ay) * dy) / len2)) if len2 > 0 else 0.0
    qx, qy = ax + u * dx - px, ay + u * dy - py
    return qx * qx + qy * qy


@dataclass(frozen=True)
class Hit:
    index: int                # the fix nearest to the point
    fix_dist: float           # distance to that fix (metres)
    route_dist: float         # distance to the route line (the polyline through all fixes, holes included) (metres)
    segment: int              # the segment of the route line that is nearest: it joins fix `segment` and fix `segment` + 1 (the fix itself for a route of one fix)


class RouteIndex:
    """Nearest fix and nearest route line to a point, with bisect over sorted coordinates instead of a scan of every fix (a 24 hour route is 86,400 fixes and the
    hover asks on every mouse move). Built once for the projected route (x, y in metres). The sort runs along the longer side of the route.

    The segments are sorted by their smaller coordinate on that axis; a query looks only at those whose interval can reach the point (the longest segment bounds how
    far back that is), and the nearest fix is looked for in the window that the nearest segment's end points allow. Exact: `tests` compare it with a full scan."""

    def __init__(self, xs, ys):
        n = len(xs)
        self.n = n
        along_x = n < 2 or (max(xs) - min(xs)) >= (max(ys) - min(ys))
        self._u, self._v = (xs, ys) if along_x else (ys, xs)
        self._along_x = along_x
        u = self._u
        self._fix_order = sorted(range(n), key=u.__getitem__)
        self._fix_u = [u[i] for i in self._fix_order]
        self._seg_order = sorted(range(n - 1), key=lambda i: min(u[i], u[i + 1])) if n > 1 else []
        self._seg_lo = [min(u[i], u[i + 1]) for i in self._seg_order]
        self._seg_max = max((abs(u[i + 1] - u[i]) for i in range(n - 1)), default=0.0)

    def nearest(self, x: float, y: float, tol: float) -> Hit | None:
        """The nearest fix and route line to the point (x, y), or None when the route line is more than `tol` metres away."""
        if self.n == 0:
            return None
        qu, qv = (x, y) if self._along_x else (y, x)
        u, v = self._u, self._v
        best_d2, best_seg = math.inf, -1
        if self.n == 1:
            best_d2, best_seg = (u[0] - qu) ** 2 + (v[0] - qv) ** 2, 0
        else:
            a = bisect.bisect_left(self._seg_lo, qu - tol - self._seg_max)
            b = bisect.bisect_right(self._seg_lo, qu + tol)
            for k in range(a, b):
                i = self._seg_order[k]
                d2 = _seg_d2(qu, qv, u[i], v[i], u[i + 1], v[i + 1])
                if d2 < best_d2 or (d2 == best_d2 and i < best_seg):
                    best_d2, best_seg = d2, i
        if best_seg < 0 or best_d2 > tol * tol:
            return None
        i = best_seg
        ends = [i, i + 1] if self.n > 1 else [i]
        reach = math.sqrt(min((u[j] - qu) ** 2 + (v[j] - qv) ** 2 for j in ends))      # the nearest fix is at least this near: look only that far along the axis
        lo = bisect.bisect_left(self._fix_u, qu - reach)
        hi = bisect.bisect_right(self._fix_u, qu + reach)
        best_fix, best_f2 = -1, math.inf
        for k in range(lo, hi):
            j = self._fix_order[k]
            f2 = (u[j] - qu) ** 2 + (v[j] - qv) ** 2
            if f2 < best_f2 or (f2 == best_f2 and j < best_fix):
                best_fix, best_f2 = j, f2
        return Hit(best_fix, math.sqrt(best_f2), math.sqrt(best_d2), best_seg)


# ------------------------------------------------------------------------------------------------------------------------------------------------ colours
def _hex_rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def ramp_colour(dark: bool, u: float) -> str:
    """The colour of the blue ramp at position u (0 = lowest value, 1 = highest), by linear mixing between the ten steps of the palette."""
    ramp = PALETTE["dark" if dark else "light"]["ramp"]
    x = min(1.0, max(0.0, u)) * (len(ramp) - 1)
    i = min(len(ramp) - 2, int(math.floor(x)))
    a, b, f = _hex_rgb(ramp[i]), _hex_rgb(ramp[i + 1]), x - i
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(p + (q - p) * f))) for p, q in zip(a, b))


@functools.lru_cache(maxsize=4)
def bin_colours(dark: bool, bins: int = BINS) -> tuple:
    """The `bins` colours of the ramp: step 0 is exactly the first colour of the palette and the last step exactly the last."""
    return tuple(ramp_colour(dark, b / (bins - 1)) for b in range(bins))


def bin_colour(dark: bool, b: int, bins: int = BINS) -> str:
    """The colour of colour step `b`; step -1 (no value) is grey."""
    return PALETTE["dark" if dark else "light"]["novalue"] if b < 0 else bin_colours(dark, bins)[min(b, bins - 1)]


def scale_fraction(v: float, lo: float, hi: float) -> float:
    """Where v lies between lo and hi as 0..1 (clamped); NaN for a missing value; 0.5 when lo and hi are equal (nothing to compare)."""
    if not math.isfinite(v):
        return math.nan
    if not hi > lo:
        return 0.5
    return min(1.0, max(0.0, (v - lo) / (hi - lo)))


def bin_of(frac: float, bins: int = BINS) -> int:
    """The colour step 0 .. bins-1 of a fraction, -1 for NaN (no value)."""
    return -1 if frac != frac else min(bins - 1, int(math.floor(frac * bins)))


def value_range(values) -> tuple[float, float] | None:
    """(smallest, largest) of the finite values, or None when there are none."""
    good = [v for v in values if math.isfinite(v)]
    return (min(good), max(good)) if good else None


def format_value(v: float, lo: float, hi: float) -> str:
    """A number for the legend with as many decimals as the range needs to tell values apart (never '-0')."""
    rng = hi - lo
    d = (0 if abs(lo) >= 100 else 1) if not rng > 0 else 0 if rng >= 20 else 1 if rng >= 2 else 2 if rng >= 0.2 else 3
    s = f"{v:.{d}f}"
    return s[1:] if s.startswith("-0") and not s.strip("-0.") else s


def format_speed(v: float) -> str:
    """'1.3 m/s (4.7 km/h)'."""
    return f"{v:.1f} m/s ({v * 3.6:.1f} km/h)"


# ------------------------------------------------------------------------------------------------------------------------------------------------ how the route is drawn
def segment_bins(values, n: int, bins: int = BINS) -> list[int]:
    """The colour step of each of the n-1 segments (segment i joins fix i and fix i + 1 and takes the value at fix i, as the web map does); -1 where there is no
    value. When no fix has a value at all every segment is -1 (the whole route is grey)."""
    rng = value_range(values[:n])
    if rng is None:
        return [-1] * max(n - 1, 0)
    lo, hi = rng
    return [bin_of(scale_fraction(values[i], lo, hi), bins) for i in range(n - 1)]


@dataclass(frozen=True)
class Run:
    """A stretch of the route drawn in one style: fixes first .. last (both included). kind "gap" is a hole (dashed grey line, joins fixes GAP_MS or more apart),
    "line" a normal stretch with colour step `bin` (-1: one colour, or no value); `outside`: the stretch lies outside the recording in time (drawn faded)."""
    first: int
    last: int
    kind: str
    bin: int
    outside: bool


def segment_runs(route: CleanRoute, bins=None, t_lo: float = -math.inf, t_hi: float = math.inf, max_gap_ms: float = GAP_MS) -> list[Run]:
    """The route cut into runs of equal style, in order. `bins`: the colour step of each segment (segment_bins) or None for a plain route. A segment whose middle in
    time lies outside t_lo .. t_hi is `outside`. Consecutive segments of one style are one run, so a long route is a few polylines, not thousands of lines."""
    runs: list[Run] = []
    ts = route.t
    for i in range(route.n - 1):
        if ts[i + 1] - ts[i] >= max_gap_ms:
            key = ("gap", -1, False)
        else:
            mid = (ts[i] + ts[i + 1]) / 2.0
            key = ("line", bins[i] if bins is not None else -1, not (t_lo <= mid <= t_hi))
        if runs and (runs[-1].kind, runs[-1].bin, runs[-1].outside) == key:
            runs[-1] = Run(runs[-1].first, i + 1, *key)
        else:
            runs.append(Run(i, i + 1, *key))
    return runs


def casing_parts(route: CleanRoute, max_gap_ms: float = GAP_MS) -> list[tuple[int, int]]:
    """The stretches of the route without its holes, as (first fix, last fix): what the wide soft outline under the route follows."""
    parts: list[tuple[int, int]] = []
    start = None
    for i in range(route.n - 1):
        if route.t[i + 1] - route.t[i] >= max_gap_ms:
            if start is not None:
                parts.append((start, i))
                start = None
        elif start is None:
            start = i
    if start is not None:
        parts.append((start, route.n - 1))
    return parts


def thin(pxs, pys, first: int, last: int, min_dist: float = 0.6) -> list[int]:
    """The indexes first .. last to draw when points closer than `min_dist` pixels to the last one drawn are left out (the first and the last are always kept): a long
    route zoomed far out is thousands of points on a few pixels, and drawing each of them only costs time."""
    out = [first]
    lx, ly = pxs[first], pys[first]
    m2 = min_dist * min_dist
    for i in range(first + 1, last):
        dx, dy = pxs[i] - lx, pys[i] - ly
        if dx * dx + dy * dy >= m2:
            out.append(i)
            lx, ly = pxs[i], pys[i]
    if last != first:
        out.append(last)
    return out


# ------------------------------------------------------------------------------------------------------------------------------------------------ scale bar, grid, texts
_NICE = (1.0, 2.0, 5.0)


def nice_length(max_m: float) -> float:
    """The largest of 1, 2, 5 times a power of ten that is not more than max_m (0 for a max_m that is not positive)."""
    if not max_m > 0 or not math.isfinite(max_m):
        return 0.0
    e = math.floor(math.log10(max_m))
    best = 0.0
    for k in (e - 1, e):
        for m in _NICE:
            v = m * 10.0 ** k
            if v <= max_m * (1 + 1e-12) and v > best:
                best = v
    return best


def format_length(m: float) -> str:
    """'50 m', '1.5 km', '2 km'."""
    if m >= 1000.0:
        k = m / 1000.0
        return f"{k:.0f} km" if abs(k - round(k)) < 1e-9 else f"{k:.1f} km"
    return f"{m:.0f} m" if m >= 1 else f"{m:.2g} m"


def scale_bar(scale: float, max_px: float = 110.0) -> tuple[float, float]:
    """(metres, pixels) of the scale bar: the longest round length that fits into max_px."""
    m = nice_length(max_px / scale) if scale > 0 else 0.0
    return m, m * scale


def grid_step(scale: float, min_px: float = 64.0) -> float:
    """The smallest round spacing (1, 2, 5 x 10^k metres) of grid lines that are at least min_px pixels apart."""
    if not scale > 0:
        return 0.0
    want = min_px / scale
    e = math.floor(math.log10(want))
    for k in (e, e + 1):
        for m in _NICE:
            if m * 10.0 ** k >= want * (1 - 1e-12):
                return m * 10.0 ** k
    return 10.0 ** (e + 1)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def route_length_m(route: CleanRoute, hole_ms: float = GAP_MS) -> float:
    """The length of the route: the great-circle distances between fixes that are less than `hole_ms` apart (a hole is not counted: the same rule as the Metrics
    of the browser viewer, gazewake/metrics.py)."""
    total = 0.0
    for i in range(route.n - 1):
        if 0 < route.t[i + 1] - route.t[i] < hole_ms:
            total += haversine_m(route.lat[i], route.lon[i], route.lat[i + 1], route.lon[i + 1])
    return total


def overlap_state(first_ms: float, last_ms: float, duration_ms: float) -> str:
    """How the route's time span lies to the recording (0 .. duration_ms): "before" (it ends before the recording starts), "after" (it starts after the recording ends)
    or "overlap". The same test as gazewake/session.py uses for its note."""
    if last_ms < 0:
        return "before"
    if first_ms > duration_ms:
        return "after"
    return "overlap"


def status_text(route: CleanRoute) -> str:
    """The one-line status of the panel."""
    m = route_length_m(route)
    dist = f"{m / 1000.0:.1f} km" if m >= 100.0 else f"{m:.0f} m"
    return f"Route: {route.n:,} fixes, {dist}, the phone clock is assumed right to about 1 second"


# ------------------------------------------------------------------------------------------------------------------------------------------------ the study's folder layout
def find_sibling_gpx(zip_path) -> str | None:
    """The one GPS route file that lies next to a recording in the study's layout (`.../P01/eyetracker/<zip>` and `.../P01/gps/route_<date>_<time>.gpx`): the
    path of the only `*.gpx` file in the folder called `gps` that lies next to the zip's own folder; None when there is none, two or more, no such folder, or
    the folder cannot be listed. It only LISTS the two folders: it never opens a GPS file (the person has not agreed yet) and it does not follow links."""
    try:
        parent = os.path.dirname(os.path.dirname(os.path.abspath(os.fspath(zip_path))))
        if not parent or parent == os.path.dirname(parent):
            return None
        folder = None
        with os.scandir(parent) as it:
            for e in it:
                if e.name.lower() == "gps" and e.is_dir(follow_symlinks=False):
                    folder = e.path
                    break
        if folder is None:
            return None
        found: list[str] = []
        with os.scandir(folder) as it:
            for e in it:
                if e.name.lower().endswith(".gpx") and e.is_file(follow_symlinks=False):
                    found.append(e.path)
                    if len(found) > 1:
                        return None
        return found[0] if found else None
    except (OSError, ValueError, TypeError):
        return None
