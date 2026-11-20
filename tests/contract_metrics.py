"""Validators for the shapes of the segment-metrics feature (docs/FEATURES_SPEC.md section 1): the "metrics" JSON, the "gazemap" JSON and
segments.csv. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine). The expectations are written
out here on purpose (not imported from gazewake.api_metrics), so that a change of the real header is noticed by the tests.

    import contract, contract_metrics
    contract.assert_ok(contract_metrics.check_metrics(json))
"""
from __future__ import annotations

import csv
import io
import math
import re

ISO_LOCAL = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{3})?[+-]\d{2}:\d{2}$")
BAD_WORDS = ("nan", "undefined", "infinity", "null", "traceback")
SEGMENT_HEAD = ["segment_id", "segment", "kind", "lane", "note", "start_video_s", "end_video_s", "start_local", "end_local", "duration_s", "window_note"]
METRIC_HEAD = ["gaze_samples", "worn_fraction", "valid_fraction", "fixation_count", "fixations_per_min", "fixation_mean_ms", "fixation_median_ms",
               "saccade_count", "saccade_mean_amplitude_deg", "saccade_mean_peak_velocity_px_s", "blink_count", "blinks_per_min", "blink_mean_ms",
               "pupil_left_mm", "pupil_right_mm", "gaze_mean_x_px", "gaze_mean_y_px", "gaze_sd_x_px", "gaze_sd_y_px",
               "route_fixes", "route_coverage_fraction", "route_distance_m", "route_mean_speed_ms", "route_max_speed_ms"]
SIGNAL_SUFFIXES = ["mean", "min", "max", "first", "last", "coverage"]


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _numnull(x) -> bool:
    return x is None or _num(x)


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _fraction(x) -> bool:
    return x is None or (_num(x) and 0.0 <= x <= 1.0)


def _nonneg(x) -> bool:
    return x is None or (_num(x) and x >= 0)


def _keys(d, names, where, p: list[str]) -> bool:
    if not isinstance(d, dict) or list(d) != list(names):
        p.append(f"{where}: needs exactly the keys {list(names)}, got {list(d) if isinstance(d, dict) else type(d).__name__}")
        return False
    return True


def check_metrics(d) -> list[str]:
    """The JSON of api/rec/<rid>/metrics."""
    p: list[str] = []
    if not _keys(d, ["window", "eye", "route", "signals", "notes"], "metrics", p):
        return p
    w = d["window"]
    if _keys(w, ["t0_ms", "t1_ms", "duration_s", "start_local", "end_local"], "window", p):
        if not (_num(w["t0_ms"]) and _num(w["t1_ms"]) and w["t1_ms"] >= w["t0_ms"]):
            p.append("window: t0_ms and t1_ms must be numbers with t1_ms >= t0_ms")
        elif not (_num(w["duration_s"]) and abs(w["duration_s"] - (w["t1_ms"] - w["t0_ms"]) / 1000.0) < 1e-6):
            p.append("window.duration_s must be (t1_ms - t0_ms) / 1000")
        for k in ("start_local", "end_local"):
            if w[k] is not None and not (isinstance(w[k], str) and ISO_LOCAL.match(w[k])):
                p.append(f"window.{k} must be ISO 8601 with an offset or null: {w[k]!r}")
    e = d["eye"]
    if _keys(e, ["gaze_samples", "worn_fraction", "valid_fraction", "fixations", "saccades", "blinks", "pupil_mm", "gaze_px"], "eye", p):
        if not _count(e["gaze_samples"]):
            p.append("eye.gaze_samples must be a count")
        if not (_fraction(e["worn_fraction"]) and _fraction(e["valid_fraction"])):
            p.append("eye.worn_fraction and valid_fraction must be between 0 and 1 or null")
        if e["worn_fraction"] is not None and e["valid_fraction"] is not None and e["valid_fraction"] > e["worn_fraction"] + 1e-12:
            p.append("eye.valid_fraction cannot be larger than worn_fraction")
        if (e["gaze_samples"] == 0) != (e["worn_fraction"] is None):
            p.append("eye.worn_fraction must be null exactly when there are no gaze samples")
        for name, keys in (("fixations", ["count", "per_minute", "mean_duration_ms", "median_duration_ms"]),
                           ("saccades", ["count", "mean_amplitude_deg", "mean_peak_velocity_px_s"]),
                           ("blinks", ["count", "per_minute", "mean_duration_ms"])):
            if _keys(e[name], keys, f"eye.{name}", p):
                if not _count(e[name]["count"]):
                    p.append(f"eye.{name}.count must be a count")
                for k in keys[1:]:
                    if not _nonneg(e[name][k]):
                        p.append(f"eye.{name}.{k} must be a number >= 0 or null")
                if e[name]["count"] == 0 and any(e[name][k] is not None for k in keys if k not in ("count", "per_minute")):
                    p.append(f"eye.{name}: no events, so the averages must be null")
        if _keys(e["pupil_mm"], ["left", "right"], "eye.pupil_mm", p) and not all(_nonneg(v) for v in e["pupil_mm"].values()):
            p.append("eye.pupil_mm values must be numbers >= 0 or null")
        if _keys(e["gaze_px"], ["mean_x", "mean_y", "sd_x", "sd_y"], "eye.gaze_px", p):
            g = e["gaze_px"]
            if not all(_numnull(g[k]) for k in ("mean_x", "mean_y")) or not _nonneg(g["sd_x"]) or not _nonneg(g["sd_y"]):
                p.append("eye.gaze_px: means are numbers or null, deviations numbers >= 0 or null")
    r = d["route"]
    if _keys(r, ["fixes", "coverage_fraction", "distance_m", "mean_speed_ms", "max_speed_ms"], "route", p):
        if not _count(r["fixes"]):
            p.append("route.fixes must be a count")
        if not _fraction(r["coverage_fraction"]) or not all(_nonneg(r[k]) for k in ("distance_m", "mean_speed_ms", "max_speed_ms")):
            p.append("route: coverage between 0 and 1, distance and speeds >= 0 (or null)")
        if r["mean_speed_ms"] is not None and (r["max_speed_ms"] is None or r["max_speed_ms"] < r["mean_speed_ms"] - 1e-9):
            p.append("route.max_speed_ms cannot be below mean_speed_ms")
        if (r["distance_m"] is None) != (r["mean_speed_ms"] is None):
            p.append("route: distance_m and mean_speed_ms are both null or both numbers")
    if not isinstance(d["signals"], list):
        p.append("signals must be a list")
    else:
        seen = set()
        for i, s in enumerate(d["signals"]):
            if not _keys(s, ["id", "label", "unit", "group", "n", "coverage_fraction", "mean", "min", "max", "first", "last"], f"signals[{i}]", p):
                continue
            if not (isinstance(s["id"], str) and re.fullmatch(r"[a-z0-9_.-]+", s["id"]) and s["id"] not in seen):
                p.append(f"signals[{i}].id must be a unique track id")
            seen.add(s["id"])
            if not all(isinstance(s[k], str) for k in ("label", "unit", "group")):
                p.append(f"signals[{i}]: label, unit and group must be text")
            if not _count(s["n"]) or not _fraction(s["coverage_fraction"]):
                p.append(f"signals[{i}]: n must be a count, coverage between 0 and 1 or null")
            vals = [s[k] for k in ("mean", "min", "max", "first", "last")]
            if not all(_numnull(v) for v in vals):
                p.append(f"signals[{i}]: mean, min, max, first, last must be numbers or null")
            elif s["n"] == 0 and any(v is not None for v in vals):
                p.append(f"signals[{i}]: no values, so the statistics must be null")
            elif s["n"] > 0 and s["mean"] is not None:
                tol = 1e-9 * max(1.0, abs(s["min"]), abs(s["max"]))
                if not (s["min"] - tol <= s["mean"] <= s["max"] + tol and all(s["min"] <= s[k] <= s["max"] for k in ("first", "last"))):
                    p.append(f"signals[{i}]: min <= mean <= max and first, last within [min, max] must hold")
    if not (isinstance(d["notes"], list) and all(isinstance(n, str) and n for n in d["notes"])):
        p.append("notes must be a list of sentences")
    else:
        if len(set(d["notes"])) != len(d["notes"]):
            p.append("notes: the same sentence twice")
    low = repr([d["notes"], [(s.get("label"), s.get("unit")) for s in d["signals"] if isinstance(s, dict)]]).lower() if isinstance(d["signals"], list) else ""
    p += [f"text on screen contains {w!r}" for w in BAD_WORDS if re.search(rf"\b{w}\b", low)]
    return p


def check_gazemap(d) -> list[str]:
    """The JSON of api/rec/<rid>/gazemap."""
    p: list[str] = []
    if not _keys(d, ["width_px", "height_px", "bins", "n", "samples_total", "max", "counts", "fixations", "note"], "gazemap", p):
        return p
    if not (_num(d["width_px"]) and d["width_px"] > 0 and _num(d["height_px"]) and d["height_px"] > 0):
        p.append("width_px and height_px must be positive numbers")
    b = d["bins"]
    if not (isinstance(b, list) and len(b) == 2 and all(isinstance(v, int) and not isinstance(v, bool) and 4 <= v <= 128 for v in b)):
        return p + ["bins must be [nx, ny], each a whole number from 4 to 128"]
    nx, ny = b
    c = d["counts"]
    if not (isinstance(c, list) and len(c) == ny and all(isinstance(row, list) and len(row) == nx and all(_count(v) for v in row) for row in c)):
        return p + [f"counts must be {ny} rows of {nx} counts"]
    total = sum(sum(row) for row in c)
    if not _count(d["n"]) or d["n"] != total:
        p.append(f"n ({d['n']}) must be the sum of all counts ({total})")
    if not _count(d["samples_total"]) or d["samples_total"] < d["n"]:
        p.append(f"samples_total ({d['samples_total']}) must be a count of all gaze rows in the stretch, at least n ({d['n']})")
    if d["max"] != max(max(row) for row in c):
        p.append("max must be the largest count")
    f = d["fixations"]
    if not (isinstance(f, list) and len(f) <= 1500):
        p.append("fixations must be a list of at most 1500 dots")
    else:
        for i, dot in enumerate(f):
            if not (isinstance(dot, dict) and list(dot) == ["x", "y", "duration_ms"] and _num(dot["x"]) and _num(dot["y"]) and _nonneg(dot["duration_ms"])):
                p.append(f"fixations[{i}] must be {{x, y, duration_ms}} with finite numbers")
                break
    if not (isinstance(d["note"], str) and d["note"].strip()):
        p.append("note must be a sentence")
    elif any(re.search(rf"\b{w}\b", d["note"].lower()) for w in BAD_WORDS):
        p.append(f"note contains a word that must not be shown: {d['note']!r}")
    return p


def check_segments_csv(raw: bytes, track_ids: list[str]) -> list[str]:
    """The bytes of api/rec/<rid>/export/segments.csv for a recording with these signal tracks (rows are not judged here, only their shape)."""
    p: list[str] = []
    if not raw.startswith(b"\xef\xbb\xbf"):
        p.append("segments.csv must start with a UTF-8 byte-order mark")
    text = raw.decode("utf-8-sig")
    if "\n" in text.replace("\r\n", ""):
        p.append("segments.csv: line ends must be CRLF")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    expected = SEGMENT_HEAD + METRIC_HEAD + [f"{t}_{s}" for t in track_ids for s in SIGNAL_SUFFIXES]
    if not rows or rows[0] != expected:
        p.append(f"segments.csv: the header must be {len(expected)} columns starting {expected[:3]}; got {rows[0][:3] if rows else None} with {len(rows[0]) if rows else 0} columns")
        return p
    if len(rows) < 3:
        p.append("segments.csv: needs the rows 'recording' and 'walk' at least")
        return p
    if [r[0] for r in rows[1:3]] != ["recording", "walk"]:
        p.append("segments.csv: the first two rows must be recording and walk")
    for i, row in enumerate(rows[1:], 2):
        if len(row) != len(expected):
            p.append(f"segments.csv row {i}: {len(row)} cells, expected {len(expected)}")
            continue
        for j in range(len(SEGMENT_HEAD), len(expected)):
            if row[j] != "" and not re.fullmatch(r"-?\d+(\.\d+)?", row[j]):
                p.append(f"segments.csv row {i}, column {expected[j]}: {row[j]!r} is not a plain number")
                break
        if row[7] != "" and not ISO_LOCAL.match(row[7]):
            p.append(f"segments.csv row {i}: start_local {row[7]!r} is not ISO 8601 with an offset")
    return p
