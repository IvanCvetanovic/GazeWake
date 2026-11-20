"""Validators for the shapes of the comparison page (docs/FEATURES_SPEC.md section 2): the JSON of api/rec/<rid>/compare and the file api/compare.csv.
Pure functions, standard library only. Each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises on them.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re

HEX16 = re.compile(r"^[0-9a-f]{16}$")
ID_RE = re.compile(r"^[a-z0-9_.-]+$")
LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"[A-Za-z]:[\\/]|\\\\|/Users/|\.zip\b|\.sqlite\b|\.gpx\b", re.IGNORECASE)
FIXED_COLUMNS = ["label", "recording_start_local", "recording_duration_s", "walk_start_local", "walk_duration_s", "distance_m", "mean_speed_ms",
                 "fixations_per_min", "blinks_per_min"]
MAX_ROUTE_POINTS = 1500


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _numnull(x) -> bool:
    return x is None or _num(x)


def _strings(obj):
    """Every string inside a JSON value (keys included)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _numbers_ok(obj) -> bool:
    if isinstance(obj, float):
        return math.isfinite(obj)
    if isinstance(obj, dict):
        return all(_numbers_ok(v) for v in obj.values())
    if isinstance(obj, list):
        return all(_numbers_ok(v) for v in obj)
    return True


def check_summary(d) -> list[str]:
    """api/rec/<rid>/compare."""
    need = {"rid", "label", "duration_ms", "start_local", "walk", "route", "tracks", "metrics", "notes"}
    if not isinstance(d, dict) or not need <= set(d):
        return [f"compare: missing keys {sorted(need - set(d)) if isinstance(d, dict) else 'not an object'}"]
    p: list[str] = []
    if not HEX16.match(str(d["rid"])):
        p.append("compare.rid must be 16 lowercase hex characters")
    if not (isinstance(d["label"], str) and d["label"]):
        p.append("compare.label must be a non-empty text")
    if not (_num(d["duration_ms"]) and d["duration_ms"] >= 0):
        p.append("compare.duration_ms must be a number >= 0")
    if not (d["start_local"] is None or (isinstance(d["start_local"], str) and LOCAL_RE.match(d["start_local"]))):
        p.append("compare.start_local must be null or an ISO 8601 local time with the UTC offset")
    walk = d["walk"]
    if walk is not None:
        if not (isinstance(walk, dict) and _num(walk.get("start_ms")) and _num(walk.get("end_ms")) and walk["end_ms"] > walk["start_ms"]):
            p.append("compare.walk must be null or {start_ms, end_ms} with end > start")
        elif not (walk.get("start_local") is None or (isinstance(walk["start_local"], str) and LOCAL_RE.match(walk["start_local"]))):
            p.append("compare.walk.start_local must be null or an ISO 8601 local time with the UTC offset")
        elif _num(d["duration_ms"]) and not (-1e-6 <= walk["start_ms"] and walk["end_ms"] <= d["duration_ms"] + 1e-6):
            p.append("compare.walk is the COUNTED walk: it must lie inside the recording, 0 .. duration_ms (the walk cut to the recording)")
    p += _check_route(d["route"])
    p += _check_tracks(d["tracks"])
    m = d["metrics"]
    if m is not None and not isinstance(m, dict):
        p.append("compare.metrics must be null or an object")
    if not (isinstance(d["notes"], list) and all(isinstance(n, str) and n for n in d["notes"])):
        p.append("compare.notes must be a list of non-empty texts")
    if not _numbers_ok(d):
        p.append("compare: a number is not finite (NaN or infinity cannot be sent as JSON)")
    try:
        json.dumps(d, allow_nan=False)
    except (TypeError, ValueError):
        p.append("compare: cannot be written as JSON")
    for s in _strings(d):
        if UUID_RE.search(s) or PATH_RE.search(s):
            p.append(f"compare: a text looks like an id or a file path: {s[:60]!r}")
            break
    return p


def _check_route(r) -> list[str]:
    if r is None:
        return []
    if not (isinstance(r, dict) and set(r) == {"t_ms", "lat", "lon"} and all(isinstance(r[k], list) for k in r)):
        return ["compare.route must be null or {t_ms, lat, lon} lists"]
    n = len(r["t_ms"])
    p: list[str] = []
    if not (n == len(r["lat"]) == len(r["lon"]) and 1 <= n <= MAX_ROUTE_POINTS):
        p.append(f"compare.route needs 1..{MAX_ROUTE_POINTS} points and equal lengths")
    if not all(_num(x) for x in r["t_ms"]) or any(b < a for a, b in zip(r["t_ms"], r["t_ms"][1:])):
        p.append("compare.route.t_ms must be finite numbers in time order")
    if not all(_num(x) and -90 <= x <= 90 for x in r["lat"]) or not all(_num(x) and -180 <= x <= 180 for x in r["lon"]):
        p.append("compare.route.lat / lon must be finite coordinates")
    return p


def _check_tracks(tracks) -> list[str]:
    if not isinstance(tracks, list):
        return ["compare.tracks must be a list"]
    p: list[str] = []
    seen = set()
    for i, t in enumerate(tracks):
        where = f"compare.tracks[{i}]"
        if not (isinstance(t, dict) and set(t) == {"id", "group", "label", "unit", "kind", "dt_ms", "t_ms", "v"}):
            p.append(f"{where}: needs exactly id, group, label, unit, kind, dt_ms, t_ms, v")
            continue
        if not (isinstance(t["id"], str) and ID_RE.match(t["id"])) or t["id"] in seen:
            p.append(f"{where}: id must be unique and [a-z0-9_.-]+")
        seen.add(t["id"])
        if not all(isinstance(t[k], str) for k in ("group", "label", "unit")):
            p.append(f"{where}: group, label and unit must be texts")
        if t["kind"] != "step" or not (_num(t["dt_ms"]) and t["dt_ms"] > 0):
            p.append(f"{where}: only step tracks with dt_ms > 0 belong here")
        if not (isinstance(t["t_ms"], list) and isinstance(t["v"], list) and len(t["t_ms"]) == len(t["v"]) and t["t_ms"]):
            p.append(f"{where}: t_ms and v must be lists of equal, non-zero length")
            continue
        if not all(_num(x) for x in t["t_ms"]) or any(b <= a for a, b in zip(t["t_ms"], t["t_ms"][1:])):
            p.append(f"{where}: t_ms must be finite numbers, strictly increasing")
        if not all(_numnull(x) for x in t["v"]) or not any(x is not None for x in t["v"]):
            p.append(f"{where}: v must be numbers or null, with at least one number")
    return p


def check_csv(data: bytes, signal_ids: list[str] | None = None) -> list[str]:
    """api/compare.csv. `signal_ids`, when given, are the signals whose `<id>_mean` and `<id>_max` columns must follow the fixed columns, in this order."""
    p: list[str] = []
    if not data.startswith(b"\xef\xbb\xbf"):
        return ["compare.csv: no UTF-8 byte-order mark"]
    text = data[3:].decode("utf-8")
    if "\n" in text.replace("\r\n", ""):
        p.append("compare.csv: line ends must be CRLF")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows:
        return p + ["compare.csv: no header row"]
    head = rows[0]
    if head[:len(FIXED_COLUMNS)] != FIXED_COLUMNS or head[-1] != "note":
        p.append("compare.csv: header must start with the fixed columns and end with 'note'")
    middle = head[len(FIXED_COLUMNS):-1]
    if len(middle) % 2 or any(not (c.endswith("_mean") if i % 2 == 0 else c.endswith("_max")) for i, c in enumerate(middle)):
        p.append("compare.csv: signal columns must come as <id>_mean, <id>_max pairs")
    if signal_ids is not None and middle != [f"{i}_{k}" for i in signal_ids for k in ("mean", "max")]:
        p.append(f"compare.csv: signal columns {middle} are not the expected {signal_ids}")
    formula = ("=", "+", "-", "@", "\t", "\r")
    for n, row in enumerate(rows):
        if len(row) != len(head):
            p.append(f"compare.csv row {n}: {len(row)} cells, the header has {len(head)}")
            continue
        for name, cell in zip(head, row):
            if n == 0 or _is_text_column(name):
                if cell[:1] in formula:
                    p.append(f"compare.csv row {n}, {name}: a text cell starts with a formula character: {cell[:30]!r}")
            elif cell and not _plain_number(cell):
                p.append(f"compare.csv row {n}, {name}: '{cell[:30]}' is not a plain number")
    return p


def _is_text_column(name: str) -> bool:
    return name in ("label", "recording_start_local", "walk_start_local", "note")


def _plain_number(cell: str) -> bool:
    return bool(re.fullmatch(r"-?\d+(\.\d+)?([eE][+-]?\d+)?", cell))
