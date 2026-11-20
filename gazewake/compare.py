"""Compare the walks: what the page `compare.html` and the file `api/compare.csv` need from ONE recording (docs/FEATURES_SPEC.md section 2).

    summarise(session) -> dict      the JSON of api/rec/<rid>/compare (shape below)
    comparison_csv(items, ...)      the file api/compare.csv, one row per recording

Pure functions on what a Session already holds, with no I/O and no shared state (so they are safe to call from several server threads). Three time bases
meet here and must not be mixed up:
  * the recording's own milliseconds since its start `t0` (Session.walk, the tracks, the arguments of metrics.compute),
  * absolute nanoseconds (Route.t_ns: subtract `session.neon.start_ns`),
  * the milliseconds SINCE THE WALK START that this module puts into the JSON, so that walks of different days lie on top of each other.
The window that is compared is the COUNTED WALK: the walk window (the phone GPS route, as shifted by the user) cut to the recording [0, length]. Every
number of the page and of the CSV (the walk's start and duration, the route, the signals, the metrics) belongs to that one window; a walk that reaches
past the recording says so in a note. A recording without a walk, or whose walk lies wholly outside the recording (a wrong time shift of the phone GPS),
uses its whole length and says so in a note. Its time origin is then the start of the recording. The user's hand-made time shifts (Alignment tab) are
applied through `session.effective_tracks() / effective_route() / effective_walk()` where the session has them, else the plain `tracks / route / walk`
are used.

JSON (every number may be null, never NaN):
  {"rid", "label", "duration_ms", "start_local", "walk": {"start_ms", "end_ms", "start_local"} | null,   the counted walk, in recording milliseconds
   "route": {"t_ms", "lat", "lon"} | null,          at most MAX_ROUTE_POINTS evenly thinned fixes inside the window, first and last kept
   "tracks": [{"id", "group", "label", "unit", "kind", "dt_ms", "t_ms", "v"}],   step tracks with a value, clipped to the window +- WINDOW_PAD_MS
   "metrics": <metrics.compute over the window> | null, "notes": [plain sentences]}
"""
from __future__ import annotations

import bisect
import csv
import io
import math

from . import timeutil

MAX_ROUTE_POINTS = 1500
WINDOW_PAD_MS = 120_000.0                                  # the minute tracks are kept this far before and after the walk
PARTIAL_BELOW = 0.9                                        # the database "covers only part of the walk" below this share
MAX_RECORDINGS = 40
NS = 1_000_000_000
CSV_FIXED_COLUMNS = ["label", "recording_start_local", "recording_duration_s", "walk_start_local", "walk_duration_s", "distance_m", "mean_speed_ms",
                     "fixations_per_min", "blinks_per_min"]

NOTE_NO_ROUTE = "This recording has no GPS route, so it is not drawn on the map."
NOTE_ROUTE_OUTSIDE = "The GPS route lies outside the part of the recording that is compared, so it is not drawn on the map."
NOTE_NO_WALK = "This recording has no walk window, so the whole recording is compared instead of the walk."
NOTE_WALK_OUTSIDE = "The walk lies outside the recording (check the time shift of the phone GPS in the Alignment tab), so the whole recording is used."
NOTE_WALK_CUT = "The walk reaches outside the recording; only the part inside the recording is counted."
ALIGNMENT_SENTENCE = "line up with the video only to about a minute"   # metrics' sentence about the sensor clocks: the page says it once for all walks, the CSV not on every row
NOTE_NO_VALUES = ("No wristband, air sensor or weather values were found for this walk. The recording may have been opened without the Urban Heat "
                  "database, or it may not be listed in it.")
NOTE_NO_METRICS = "The numbers for this walk (distance, speed, eye tracker rates and signal averages) could not be worked out, so they are shown as 'no data'."
NOTE_SHIFTED = "Your hand-made time shifts (Alignment tab) are applied to this walk."


# ---------------------------------------------------------------------------------------------------- small pure helpers
def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def thin_indices(n: int, limit: int = MAX_ROUTE_POINTS) -> list[int]:
    """The indices of at most `limit` of `n` items, evenly spread, always including the first and the last: i * (n - 1) // (limit - 1) for
    i = 0 .. limit - 1 (integer arithmetic; the step is more than 1, so the indices strictly increase). Up to `limit` items all of them are kept."""
    if limit < 2:
        raise ValueError("limit must be at least 2")
    if n <= limit:
        return list(range(max(n, 0)))
    return [i * (n - 1) // (limit - 1) for i in range(limit)]


def json_safe(obj, depth: int = 12):
    """A copy of `obj` that json can write with allow_nan=False: NaN and infinity become None, tuples and arrays become lists, keys become text, anything
    that is not a plain value (and anything nested deeper than `depth`) becomes None. The metrics dictionary comes from another module: it is not trusted."""
    if depth <= 0:
        return None
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): json_safe(v, depth - 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)) or hasattr(obj, "typecode"):             # list, tuple, array.array
        return [json_safe(v, depth - 1) for v in obj]
    return None


def _effective(session, name: str):
    """session.effective_<name>() where the session has it (the user's time shifts applied), else the plain attribute."""
    fn = getattr(session, f"effective_{name}", None)
    return fn() if callable(fn) else getattr(session, name, None)


def _local(start_ns: int, ms: float, tz: str) -> str | None:
    """ISO 8601 local time with the UTC offset, to the second, of `ms` after the recording start; None when it cannot be worked out."""
    try:
        ns = start_ns + round(ms * 1e6)
        return timeutil.local_text(ns - ns % NS, tz)
    except (ValueError, OverflowError, TypeError):
        return None


def _walk_window(walk, duration_ms: float) -> tuple[float, float, bool]:
    """(start_ms, end_ms, is_walk): the walk window as it is (it may reach outside the recording) when it has a usable start and end, else the whole
    recording."""
    if walk is not None:
        try:
            a, b = float(walk[0]), float(walk[1])
        except (TypeError, ValueError, IndexError):
            a = b = math.nan
        if math.isfinite(a) and math.isfinite(b) and b > a:
            return a, b, True
    return 0.0, duration_ms, False


def _cut_walk(walk, duration_ms: float) -> tuple[float, float] | None:
    """The walk cut to the recording [0, duration_ms]; None when it is unusable or nothing of it lies inside the recording."""
    a, b, is_walk = _walk_window(walk, duration_ms)
    if not is_walk:
        return None
    a, b = max(a, 0.0), min(b, duration_ms)
    return (a, b) if b > a else None


def _counted_window(session) -> tuple[float, float] | None:
    """(start_ms, end_ms) in recording milliseconds of the stretch that every number for "the walk" is worked out over: the effective walk (after the
    user's shifts) cut to the recording. None when there is no walk, or when the cut leaves nothing (the walk lies wholly outside the recording): the
    whole recording is used then. The same rule as metrics.walk_window; written out here so that this module needs nothing from metrics but compute()."""
    return _cut_walk(_effective(session, "walk"), session.neon.duration_ns / 1e6)


# ---------------------------------------------------------------------------------------------------- the route
def route_fixes(route, start_ns: int) -> list[tuple[float, float, float]]:
    """(t_ms since the recording start, lat, lon) of the usable fixes of a route: finite time and position, not (0, 0) (what a phone reports without a
    fix). A route object has absolute `t_ns` (urbanheat.Route) or, after the user's shifts, may carry `t_ms` already."""
    t_ms = getattr(route, "t_ms", None)
    times = t_ms if t_ms is not None else [(t - start_ns) / 1e6 for t in route.t_ns]
    out = []
    for t, la, lo in zip(times, route.lat, route.lon):
        if _finite(t) and _finite(la) and _finite(lo) and abs(la) <= 90 and abs(lo) <= 180 and not (la == 0 and lo == 0):
            out.append((float(t), float(la), float(lo)))
    return out


def route_part(fixes: list[tuple[float, float, float]], w0: float, w1: float, origin: float) -> dict | None:
    """The fixes inside [w0, w1] (both ends included), thinned to MAX_ROUTE_POINTS, with times since `origin`; None when no fix is inside."""
    inside = [f for f in fixes if w0 <= f[0] <= w1]
    if not inside:
        return None
    keep = [inside[i] for i in thin_indices(len(inside))]
    return {"t_ms": [f[0] - origin for f in keep], "lat": [f[1] for f in keep], "lon": [f[2] for f in keep]}


# ---------------------------------------------------------------------------------------------------- the minute tracks
def tracks_part(tracks, w0: float, w1: float, origin: float) -> list[dict]:
    """The step tracks (one value per step, such as per minute) clipped to the window +- WINDOW_PAD_MS. A step [t, t + dt) is kept when it overlaps
    [w0 - PAD, w1 + PAD) (a step that ends exactly at the lower edge or starts exactly at the upper edge is dropped). Times are since `origin`. A track
    with no finite value left after clipping is left out, and so is every restricted track (Track.restricted). Track times must be in time order (a Session sorts them)."""
    lo, hi = w0 - WINDOW_PAD_MS, w1 + WINDOW_PAD_MS
    out = []
    for t in tracks or []:
        if getattr(t, "restricted", False):                                   # personal derived data (the face plug-in's estimates) never goes into this page
            continue
        dt = t.dt_ms
        if t.kind != "step" or not _finite(dt) or dt <= 0:
            continue
        first = bisect.bisect_right(t.t_ms, lo - dt)                         # first step with t + dt > lo
        last = min(bisect.bisect_left(t.t_ms, hi), len(t.v))                 # first step with t >= hi (and never past the values)
        times = [t.t_ms[i] - origin for i in range(first, last)]
        values = [t.v[i] if _finite(t.v[i]) else None for i in range(first, last)]
        if any(v is not None for v in values):
            out.append({"id": t.id, "group": t.group, "label": t.label, "unit": t.unit, "kind": t.kind, "dt_ms": dt, "t_ms": times, "v": values})
    return out


def covered_fraction(tracks: list[dict], length_ms: float) -> float:
    """The share of [0, length_ms] (time since the origin) in which at least one of the clipped tracks has a value. 0 for an empty window."""
    if not length_ms > 0:
        return 0.0
    spans = sorted((max(0.0, s), min(length_ms, s + t["dt_ms"])) for t in tracks for s, v in zip(t["t_ms"], t["v"]) if v is not None)
    total, reach = 0.0, 0.0
    for a, b in spans:
        if b <= a:
            continue
        a = max(a, reach)
        if b > a:
            total += b - a
            reach = b
    return total / length_ms


# ---------------------------------------------------------------------------------------------------- the metrics (another module, may be missing or fail)
def _load_metrics():
    """The module gazewake.metrics, or None when it cannot be imported. A function of its own so that a test can replace it."""
    try:
        from . import metrics
    except Exception:                                                        # noqa: BLE001 - a broken module must not stop the comparison
        return None
    return metrics


def _metrics_part(session, w0: float, w1: float) -> dict | None:
    module = _load_metrics()
    if module is None:
        return None
    try:
        result = module.compute(session, w0, w1)
    except Exception:                                                        # noqa: BLE001 - one recording must not break the others
        return None
    result = json_safe(result)
    return result if isinstance(result, dict) else None


# ---------------------------------------------------------------------------------------------------- one recording
def summarise(session) -> dict:
    """The JSON of api/rec/<rid>/compare for one recording (see the module text)."""
    start_ns = session.neon.start_ns
    duration_ms = session.neon.duration_ns / 1e6
    tz = session.tz
    tracks = _effective(session, "tracks") or []
    route = _effective(session, "route")
    walk = _effective(session, "walk")
    counted = _cut_walk(walk, duration_ms)
    is_walk = counted is not None
    w0, w1 = counted if counted else (0.0, duration_ms)
    origin = w0                                                              # the counted walk's start; without one the window starts at 0 = the recording start
    notes: list[str] = []
    if not is_walk:
        notes.append(NOTE_WALK_OUTSIDE if _walk_window(walk, duration_ms)[2] else NOTE_NO_WALK)
    elif counted != _walk_window(walk, duration_ms)[:2]:
        notes.append(NOTE_WALK_CUT)                                          # metrics is given the cut window, so it can not say this itself
    restricted_sources = {getattr(t, "source", None) for t in tracks if getattr(t, "restricted", False)}      # a shift of a source that is not on this page does not change it
    if any(abs(v) > 0 for k, v in (getattr(session, "offsets_s", None) or {}).items() if k not in restricted_sources and _finite(v)):
        notes.append(NOTE_SHIFTED)

    drawn = None
    if route is None or not len(route.lat):
        notes.append(NOTE_NO_ROUTE)
    else:
        drawn = route_part(route_fixes(route, start_ns), w0, w1, origin)
        if drawn is None:
            notes.append(NOTE_ROUTE_OUTSIDE)

    clipped = tracks_part(tracks, w0, w1, origin)
    if not clipped:
        notes.append(NOTE_NO_VALUES)
    else:
        share = covered_fraction(clipped, w1 - w0)
        if share < PARTIAL_BELOW:
            notes.append(f"The database has signal values for only about {round(share * 100)} % of this walk. The rest is shown as missing.")

    metrics = _metrics_part(session, w0, w1)
    if metrics is None:
        notes.append(NOTE_NO_METRICS)
    return {
        "rid": session.rid, "label": session.label, "duration_ms": duration_ms, "start_local": _local(start_ns, 0.0, tz),
        "walk": {"start_ms": w0, "end_ms": w1, "start_local": _local(start_ns, w0, tz)} if is_walk else None,
        "route": drawn, "tracks": clipped, "metrics": metrics, "notes": notes,
    }


# ---------------------------------------------------------------------------------------------------- the CSV
def _cell(text) -> str:
    """A spreadsheet reads a text cell that starts with = + - @ (or a tab or carriage return) as a formula; a leading apostrophe keeps it text. Only for
    TEXT cells: a number such as -0.5 stays a number. (Written out again on purpose, as in session.py and annotations.py.)"""
    text = "" if text is None else str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _number(v) -> str:
    """A plain number with '.', no exponent for everyday sizes; an empty cell for no data."""
    if not _finite(v):
        return ""
    r = round(float(v), 6)
    if abs(r) >= 1e15:
        return repr(r)
    if r == int(r):
        return str(int(r))
    return f"{r:.6f}".rstrip("0").rstrip(".")                  # plain digits, never 1e-05


def _dig(d, *keys):
    for k in keys:
        d = d.get(k) if isinstance(d, dict) else None
    return d


def csv_note(summary: dict) -> str:
    """The text of the `note` column of one recording: the notes of the comparison, then the notes of its numbers, each sentence once. The sentence about
    the sensor clocks (it holds for every row) is left out; the page says it once for all walks."""
    notes = [n for n in summary.get("notes") or [] if isinstance(n, str) and n.strip()]
    from_metrics = _dig(summary, "metrics", "notes")
    notes += [n for n in from_metrics if isinstance(n, str) and n.strip() and ALIGNMENT_SENTENCE not in n] if isinstance(from_metrics, list) else []
    return " ".join(dict.fromkeys(notes))


def _signal_values(summary: dict) -> dict[str, tuple]:
    """signal id -> (mean, max) during the walk, from the metrics of a summary."""
    out = {}
    signals = _dig(summary, "metrics", "signals")
    for s in signals if isinstance(signals, list) else []:
        if isinstance(s, dict) and isinstance(s.get("id"), str):
            out.setdefault(s["id"], (s.get("mean"), s.get("max")))
    return out


def comparison_csv(items: list[tuple[str, dict | None, str]], left_out: int = 0) -> bytes:
    """The file api/compare.csv: one row per recording, UTF-8 with a byte-order mark, CRLF line ends, standard quoting.

    `items`: (label, summary or None, reason). A summary is the dict `summarise` returns; None means the recording could not be opened or worked out:
    the row then holds the label and the plain `reason` in the column `note`. After the fixed columns come `<signal id>_mean` and `<signal id>_max` for
    every signal that at least one recording has (in the order they first appear), then `note`. `left_out` > 0 adds a last row that says so."""
    signal_ids: list[str] = []
    per_item = []
    for label, summary, reason in items:
        values = _signal_values(summary) if summary else {}
        per_item.append(values)
        signal_ids += [i for i in values if i not in signal_ids]
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow([_cell(c) for c in CSV_FIXED_COLUMNS + [f"{i}_{k}" for i in signal_ids for k in ("mean", "max")] + ["note"]])
    blanks = [""] * (len(CSV_FIXED_COLUMNS) - 1 + 2 * len(signal_ids))
    for (label, summary, reason), values in zip(items, per_item):
        if summary is None:
            w.writerow([_cell(label)] + blanks + [_cell(reason)])
            continue
        walk = summary.get("walk")
        duration_s = summary["duration_ms"] / 1000.0 if _finite(summary.get("duration_ms")) else None
        row = [_cell(label), summary.get("start_local") or "", _number(duration_s),
               (walk or {}).get("start_local") or "", _number((walk["end_ms"] - walk["start_ms"]) / 1000.0) if walk else "",
               _number(_dig(summary, "metrics", "route", "distance_m")), _number(_dig(summary, "metrics", "route", "mean_speed_ms")),
               _number(_dig(summary, "metrics", "eye", "fixations", "per_minute")), _number(_dig(summary, "metrics", "eye", "blinks", "per_minute"))]
        for i in signal_ids:
            mean, top = values.get(i, (None, None))
            row += [_number(mean), _number(top)]
        w.writerow(row + [_cell(csv_note(summary))])
    if left_out > 0:
        w.writerow([_cell("Not included")] + blanks + [_cell(f"GazeWake compares at most {MAX_RECORDINGS} recordings. {left_out} more "
                                                              f"recording{'s were' if left_out != 1 else ' was'} left out.")])
    return ("\ufeff" + out.getvalue()).encode("utf-8")
