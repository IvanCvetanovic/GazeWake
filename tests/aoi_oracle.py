"""An INDEPENDENT oracle for the area-of-interest numbers (gazewake/aoi.py). It imports nothing from gazewake (only the standard library), and shares no code
and no formula with the engine, so a mistake in one of them shows up as a difference between the two.

How it differs from the engine, on purpose:
* no index, no bisect, no bounding boxes, no presence runs: every gaze sample is looked at, and every shape is found by a linear scan over the keyframes;
* the shape is mixed as (1 - f) * a + f * b (the engine uses a + (b - a) * f);
* the point-in-polygon test sends its ray towards LARGER y (down the picture), the engine's goes towards larger x;
* time that is a TIME INTEGRAL (seconds in view, the first moment in view, the dwell) is also counted by DENSE 1 ms STEPPING over the stretch, which has an
  error of at most one tick per piece, and is compared with the exact value within that error;
* the dwell weights, the median gap, the cap, the visits and the time to the first fixation are written out again from the module text of aoi.py, in other
  words and with other loops.

The one place the two may honestly disagree is a gaze point (or a fixation centre) that lies ON the outline: the engine's rule and this oracle's rule give the
same answer for the sides of an axis-parallel rectangle but may differ on a slanted edge, and rounding decides the last digits. The oracle therefore reports
those samples as AMBIGUOUS (closer than EPS pixels to an edge) and the test accepts a difference of at most that many samples (their weights for the dwell); every
other number must agree exactly (counts) or to 1e-9 (the dwell).

    oracle(areas, samples, fixations, width, height, t0, t1) -> {"cap_ms", "n_all", "n_valid", "areas": [one dict per area]}

  areas       the dicts of the document ({"id", "label", "keyframes": [{"t_ms", "gap_after", "points": [[x, y], ...]}]})
  samples     [(t_ms, x, y, worn, blink), ...] ALL gaze samples in time order (x, y as the engine reads them: the float32 values of the gaze table)
  fixations   [(start_ms, end_ms, x, y, duration_ms), ...] in time order
  t0, t1      the stretch [t0, t1) ALREADY cut to the recording (the test does the cutting itself)
"""
from __future__ import annotations

import math

EPS = 1e-6                                   # a point closer than this to an edge is "ambiguous"
DT_FLOOR, DT_GAPS, DT_DEFAULT = 20.0, 4, 5.0


# ---------------------------------------------------------------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------------------------------------------------------------
def shape_at(keyframes, t):
    """The corners at time t, or None when the area is out of view then. Linear scan; a keyframe's own instant is in view even when it has gap_after."""
    for k in keyframes:
        if k["t_ms"] == t:
            return [(p[0], p[1]) for p in k["points"]]
    for a, b in zip(keyframes, keyframes[1:]):
        if a["t_ms"] < t < b["t_ms"]:
            if a.get("gap_after"):
                return None
            f = (t - a["t_ms"]) / (b["t_ms"] - a["t_ms"])
            return [((1.0 - f) * p[0] + f * q[0], (1.0 - f) * p[1] + f * q[1]) for p, q in zip(a["points"], b["points"])]
    return None


def inside(poly, px, py):
    """Even-odd with the ray going towards LARGER y: an edge is looked at when px lies in the half-open x range of the edge ((x1 > px) != (x2 > px)), and it is crossed
    when the edge, at x = px, lies below the point in the picture (py < yy). Points on the outline: the left and upper sides count, the right and lower do not."""
    c = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (x1 > px) != (x2 > px):
            yy = y1 + (y2 - y1) * (px - x1) / (x2 - x1)
            if py < yy:
                c = not c
    return c


def edge_distance(poly, px, py):
    """Distance from the point to the nearest edge of the outline (every edge as a closed segment)."""
    best = math.inf
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        L = dx * dx + dy * dy
        u = 0.0 if L == 0.0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L))
        best = min(best, math.hypot(px - (x1 + u * dx), py - (y1 + u * dy)))
    return best


def in_view_runs(keyframes):
    """[(first, last), ...] the closed spans in which the area is in view (own derivation: walk the keyframes and cut after every gap_after)."""
    runs, first = [], keyframes[0]["t_ms"]
    for k, nxt in zip(keyframes, keyframes[1:] + [None]):
        if nxt is None or k.get("gap_after"):
            runs.append((first, k["t_ms"]))
            if nxt is not None:
                first = nxt["t_ms"]
    return runs


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers
# ---------------------------------------------------------------------------------------------------------------------------------
def median(values):
    v = sorted(values)
    n = len(v)
    if n == 0:
        raise ValueError("no values")
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def weights(samples):
    """(weight of every sample, cap): the time to the NEXT sample of any kind, at most max(20 ms, 4 x the median gap); the last sample gets the median gap."""
    times = [s[0] for s in samples]
    gaps = [b - a for a, b in zip(times, times[1:])]
    nominal = median(gaps) if gaps else DT_DEFAULT
    cap = max(DT_FLOOR, DT_GAPS * nominal)
    out = [min(times[i + 1] - times[i], cap) if i + 1 < len(times) else min(nominal, cap) for i in range(len(times))]
    return out, cap


def is_valid(sample, width, height):
    t, x, y, worn, blink = sample
    return bool(worn) and not blink and math.isfinite(x) and math.isfinite(y) and 0 <= x < width and 0 <= y < height


def oracle_area(area, samples, wts, fixations, width, height, t0, t1):
    kfs = area["keyframes"]
    runs = in_view_runs(kfs)
    out = {"present_samples": 0, "hits": 0, "ambiguous": 0, "ambiguous_weight": 0.0, "dwell": 0.0, "hit_ids": [], "hit_groups": 0,
           "present_ms": 0.0, "present_ticks": 0, "n_runs": 0, "zero": None, "zero_tick": None, "first_run_ms": 0.0}
    # ---- samples: every one, in order
    prev_hit_chain = False
    for i, s in enumerate(samples):
        t, x, y = s[0], s[1], s[2]
        in_window = t0 <= t < t1
        hit = False
        if in_window and is_valid(s, width, height):
            poly = shape_at(kfs, t)
            if poly is not None:
                out["present_samples"] += 1
                hit = inside(poly, x, y)
                if edge_distance(poly, x, y) < EPS:
                    out["ambiguous"] += 1
                    out["ambiguous_weight"] += wts[i]
        if hit:
            out["hits"] += 1
            out["hit_ids"].append(i)
            out["dwell"] += wts[i]
            if not prev_hit_chain:
                out["hit_groups"] += 1                           # a new piece of the dwell (for the 1 ms stepping tolerance)
            prev_hit_chain = (i + 1 < len(samples)) and abs(wts[i] - (samples[i + 1][0] - t)) < 1e-12
        else:
            prev_hit_chain = False
    # ---- time in view: exact (own interval arithmetic) and by 1 ms stepping
    for a, b in runs:
        lo, hi = max(a, t0), min(b, t1)
        if b >= t0 and a < t1:
            out["n_runs"] += 1
            if out["zero"] is None:
                out["zero"] = lo
                out["first_run_ms"] = max(0.0, hi - lo)
            if hi > lo:
                out["present_ms"] += hi - lo
    k = 0
    while t0 + k < t1:
        tau = t0 + k
        if any(a <= tau <= b for a, b in runs):
            out["present_ticks"] += 1
            if out["zero_tick"] is None:
                out["zero_tick"] = tau
        k += 1
    # ---- dwell by 1 ms stepping: the tick belongs to the latest sample at or before it; it counts when that sample is a hit and the tick lies within its weight
    hit_set = set(out["hit_ids"])
    ticks, j, tau = 0, -1, t0
    last = t1 + (max(wts) if wts else 0.0)
    while tau < last:
        while j + 1 < len(samples) and samples[j + 1][0] <= tau:
            j += 1
        if j >= 0 and j in hit_set and tau - samples[j][0] < wts[j]:
            ticks += 1
        tau += 1.0
    out["dwell_ticks"] = ticks
    # ---- fixations: those that start in the stretch, in order
    seq, wp, total, first = [], 0, 0.0, None
    amb = 0
    for (start, end, x, y, dur) in fixations:
        if not (t0 <= start < t1) or not (math.isfinite(x) and math.isfinite(y)):
            continue
        mid = (start + end) / 2.0
        poly = shape_at(kfs, mid)
        in_pic = 0 <= x < width and 0 <= y < height
        is_in = False
        if poly is not None:
            if in_pic:
                wp += 1
            is_in = in_pic and inside(poly, x, y)
            if in_pic and edge_distance(poly, x, y) < EPS:
                amb += 1
        seq.append(is_in)
        if is_in:
            total += dur
            if first is None:
                first = start
    out.update({"fix_present": wp, "fix_in": sum(seq), "fix_total": total, "fix_first": first, "fix_ambiguous": amb,
                "visits": sum(1 for i, v in enumerate(seq) if v and (i == 0 or not seq[i - 1]))})
    return out


def oracle(areas, samples, fixations, width, height, t0, t1):
    wts, cap = weights(samples) if samples else ([], DT_FLOOR)
    n_all = sum(1 for s in samples if t0 <= s[0] < t1)
    n_valid = sum(1 for s in samples if t0 <= s[0] < t1 and is_valid(s, width, height))
    return {"cap_ms": cap, "n_all": n_all, "n_valid": n_valid,
            "areas": [oracle_area(a, samples, wts, fixations, width, height, t0, t1) for a in areas]}
