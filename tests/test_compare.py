"""Tests of the comparison feature: gazewake/compare.py (pure functions, hand-computed expectations), gazewake/api_compare.py (a real server with fake
recordings, one of which cannot be opened) and the page file web/compare.html. Synthetic data only; the numbers of gazewake.metrics are NOT assumed
anywhere: every test that needs them replaces compare._load_metrics by a stub that returns literal values.
Run:  python -I -B -X utf8 tests/test_compare.py"""
import array
import csv
import importlib
import importlib.util
import io
import json
import math
import re
import secrets
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract_compare as cc  # noqa: E402
import synthetic  # noqa: E402
from test_routes import Env  # noqa: E402
from gazewake import api_compare, compare, routes, timeutil  # noqa: E402
from gazewake.session import Session, Track  # noqa: E402
from gazewake.urbanheat import Route  # noqa: E402

NS = 1_000_000_000
START_NS = 1_786_000_000_123_456_789        # synthetic-ok (a made-up recording start, with a sub-second part)
START_LOCAL = "2026-08-06T09:06:40+02:00"   # 1,786,000,000 s = 07:06:40 UTC, and Vienna is UTC+2 in August (worked out by hand, not by timeutil)
LAT0, LON0 = 47.0123, 8.7654                # synthetic-ok (a made-up place)
BOM = b"\xef\xbb\xbf"
WEB = ROOT / "gazewake" / "web"


# ---------------------------------------------------------------------------------------------------- fake recordings
class WalkSession:
    """The parts of a Session that gazewake.compare reads (and nothing else): rid, label, tz, neon.start_ns / duration_ns, tracks, route, walk."""

    def __init__(self, rid, label, *, start_ns=START_NS, duration_ms=600_000.0, tracks=(), route=None, walk=None, offsets_s=None, tz="Europe/Vienna"):
        self.rid, self.label, self.tz = rid, label, tz
        self.neon = types.SimpleNamespace(start_ns=start_ns, duration_ns=round(duration_ms * 1e6))
        self.tracks, self.route, self.walk = list(tracks), route, walk
        if offsets_s is not None:
            self.offsets_s = offsets_s


def make_route(start_ns, times_ms, lat0=LAT0, lon0=LON0):
    """A route with one fix at each recording time in `times_ms`; fix k lies at (lat0 + k * 0.00001, lon0 + k * 0.00002)."""
    r = Route(array.array("q"), array.array("d"), array.array("d"), array.array("d"), array.array("d"))
    for k, t in enumerate(times_ms):
        r.t_ns.append(start_ns + round(t * 1e6))
        r.lat.append(lat0 + 1e-5 * k)
        r.lon.append(lon0 + 2e-5 * k)
        r.speed_ms.append(1.2)
        r.hacc_m.append(5.0)
    return r


def make_step_track(tid, label, values, *, first_ms=-120_000.0, dt_ms=60_000.0, unit="degC", group="Air sensor (Atmotube)", kind="step"):
    """A track whose step k starts at first_ms + k * dt_ms (60 s apart when dt_ms is None); None in `values` means no value."""
    n, spacing = len(values), dt_ms or 60_000.0
    return Track(id=tid, group=group, label=label, unit=unit, kind=kind, dt_ms=dt_ms, t_ms=array.array("d", (first_ms + k * spacing for k in range(n))),
                 v=array.array("d", (math.nan if v is None else v for v in values)), source="air sensor", align="inferred", description="")


def standard_walk(rid=None, label="P01 - mock walk", **kw):
    """600 s recording; the walk is recording time 60 s .. 360 s (301 fixes, one per second); minute steps from -120 s to 660 s (14 of them):
    air temperature 20 + k, the warm-up flag 1 for the first two steps, heart rate 70 + 2 k."""
    times = [60_000.0 + 1000.0 * k for k in range(301)]
    tracks = [make_step_track("atmo_temp_c", "Air temperature", [20.0 + k for k in range(14)]),
              make_step_track("atmo_warmup", "Warmup", [1.0 if k < 2 else 0.0 for k in range(14)], unit=""),
              make_step_track("emp_hr_bpm", "Heart rate", [70.0 + 2 * k for k in range(14)], unit="bpm", group="Wristband (Empatica)")]
    args = dict(tracks=tracks, route=make_route(START_NS, times), walk=(60_000.0, 360_000.0))
    args.update(kw)
    return WalkSession(rid or secrets.token_hex(8), label, **args)


def stub_metrics(result=None, error=None, delay=0.0):
    """A stand-in for the module gazewake.metrics: compute() records its calls and returns `result` (a dict, or a function of the session) or raises `error`."""
    state = types.SimpleNamespace(calls=[], now=0, most=0, lock=threading.Lock())

    def compute(session, t0, t1):
        with state.lock:
            state.calls.append((session.label, t0, t1))
            state.now += 1
            state.most = max(state.most, state.now)
        try:
            if delay:
                time.sleep(delay)
            if error:
                raise error
            return result(session) if callable(result) else result
        finally:
            with state.lock:
                state.now -= 1
    state.compute = compute
    return state


def metrics_for(label_to_result):
    return lambda session: label_to_result[session.label]


def patched(stub):
    """compare._load_metrics replaced: the stub (or None = the module is missing)."""
    return mock.patch.object(compare, "_load_metrics", lambda: stub)


SIGNALS = [{"id": "atmo_temp_c", "label": "Air temperature", "unit": "degC", "group": "Air sensor (Atmotube)", "n": 5, "mean": 25.0, "min": 22.0, "max": 29.0},
           {"id": "emp_hr_bpm", "label": "Heart rate", "unit": "bpm", "group": "Wristband (Empatica)", "n": 5, "mean": 80.0, "min": 74.0, "max": 95.0}]
METRICS = {"window": {"duration_s": 300.0}, "eye": {"fixations": {"count": 152, "per_minute": 30.5}, "blinks": {"count": 61, "per_minute": 12.25}},
           "route": {"fixes": 301, "distance_m": 351.5, "mean_speed_ms": 1.1}, "signals": SIGNALS, "notes": []}


# ---------------------------------------------------------------------------------------------------- thin_indices
class ThinIndices(unittest.TestCase):
    def test_hand_computed_examples(self):
        # n = 10, limit 4: i * 9 // 3 = 0, 3, 6, 9
        self.assertEqual(compare.thin_indices(10, 4), [0, 3, 6, 9])
        # n = 11, limit 3: i * 10 // 2 = 0, 5, 10
        self.assertEqual(compare.thin_indices(11, 3), [0, 5, 10])
        # n = 5, limit 2: only the first and the last
        self.assertEqual(compare.thin_indices(5, 2), [0, 4])

    def test_default_limit_keeps_ends_and_order(self):
        # n = 3000, limit 1500: i * 2999 // 1499 -> 0, 2 (2999 // 1499), 4 (5998 // 1499 = 4.001), ..., 2999
        idx = compare.thin_indices(3000)
        self.assertEqual((len(idx), idx[0], idx[1], idx[2], idx[-1]), (1500, 0, 2, 4, 2999))
        self.assertTrue(all(b > a for a, b in zip(idx, idx[1:])))

    def test_one_more_than_the_limit_still_strictly_increases(self):
        idx = compare.thin_indices(1501)                     # step 1500 / 1499 is just above 1: no index may repeat
        self.assertEqual((len(idx), idx[0], idx[-1]), (1500, 0, 1500))
        self.assertEqual(len(set(idx)), 1500)

    def test_few_items_are_all_kept_and_degenerate_sizes_are_fine(self):
        self.assertEqual(compare.thin_indices(1500), list(range(1500)))
        self.assertEqual(compare.thin_indices(1), [0])
        self.assertEqual(compare.thin_indices(0), [])
        self.assertEqual(compare.thin_indices(-5), [])
        with self.assertRaises(ValueError):
            compare.thin_indices(10, 1)

    def test_a_huge_route_is_thinned_without_trouble(self):
        idx = compare.thin_indices(10 ** 7)
        self.assertEqual((len(idx), idx[0], idx[-1]), (1500, 0, 10 ** 7 - 1))


# ---------------------------------------------------------------------------------------------------- json_safe
class JsonSafe(unittest.TestCase):
    def test_non_finite_numbers_become_null_everywhere(self):
        out = compare.json_safe({"a": math.nan, "b": [1.5, math.inf, -math.inf, {"c": math.nan}], "d": (1, 2), "e": array.array("d", [1.0, math.nan])})
        self.assertEqual(out, {"a": None, "b": [1.5, None, None, {"c": None}], "d": [1, 2], "e": [1.0, None]})
        json.dumps(out, allow_nan=False)

    def test_plain_values_pass_unchanged_and_odd_things_become_null(self):
        self.assertEqual(compare.json_safe({"s": "text", "i": 3, "b": True, "n": None, 5: "five"}), {"s": "text", "i": 3, "b": True, "n": None, "5": "five"})
        self.assertIsNone(compare.json_safe(object()))
        self.assertIsNone(compare.json_safe({1, 2}))

    def test_nesting_deeper_than_the_limit_is_cut(self):
        deep = cur = []
        for _ in range(50):
            nxt = []
            cur.append(nxt)
            cur = nxt
        out = compare.json_safe(deep)
        json.dumps(out)
        depth = 0
        while isinstance(out, list) and out:
            out, depth = out[0], depth + 1
        self.assertLessEqual(depth, 12)


# ---------------------------------------------------------------------------------------------------- window, route, tracks
class WalkWindow(unittest.TestCase):
    def test_a_usable_walk_is_read_as_it_is_and_anything_else_means_the_whole_recording(self):
        # (_walk_window only reads the walk; the window that is COUNTED is _cut_walk / _counted_window, tested below and in test_round3_sync.py)
        self.assertEqual(compare._walk_window((60_000.0, 360_000.0), 600_000.0), (60_000.0, 360_000.0, True))
        self.assertEqual(compare._walk_window((-30_000, 270_000), 600_000.0), (-30_000.0, 270_000.0, True))      # may start before the recording
        for bad in (None, (5.0, 5.0), (9.0, 1.0), (math.nan, 3.0), (1.0, math.inf), "ab", (1.0,), (None, None)):
            with self.subTest(bad=bad):
                self.assertEqual(compare._walk_window(bad, 600_000.0), (0.0, 600_000.0, False))

    def test_the_counted_walk_is_the_walk_cut_to_the_recording(self):
        cut = compare._cut_walk
        self.assertEqual(cut((60_000.0, 360_000.0), 600_000.0), (60_000.0, 360_000.0))                          # inside: unchanged
        self.assertEqual(cut((-30_000, 270_000), 600_000.0), (0.0, 270_000.0))                                   # starts before the recording
        self.assertEqual(cut((500_000.0, 700_000.0), 600_000.0), (500_000.0, 600_000.0))                         # ends after it
        self.assertEqual(cut((-10.0, 700_000.0), 600_000.0), (0.0, 600_000.0))
        for outside in ((600_000.0, 700_000.0), (700_000.0, 800_000.0), (-500.0, 0.0), (-9e9, -8e9)):           # nothing of it inside (ends touching the edge count as outside)
            with self.subTest(outside=outside):
                self.assertIsNone(cut(outside, 600_000.0))
        for bad in (None, (5.0, 5.0), (9.0, 1.0), (math.nan, 3.0), (1.0, math.inf), "ab", (1.0,), (None, None)):
            with self.subTest(bad=bad):
                self.assertIsNone(cut(bad, 600_000.0))

    def test_the_counted_window_of_a_session_uses_the_shifted_walk_and_the_recording_length(self):
        s = WalkSession("0123456789abcdef", "W", duration_ms=600_000.0, walk=(60_000.0, 360_000.0))        # synthetic-ok
        self.assertEqual(compare._counted_window(s), (60_000.0, 360_000.0))
        s.effective_walk = lambda: (-5_000.0, 90_000.0)                                                       # the user's shift of the phone GPS moved it
        self.assertEqual(compare._counted_window(s), (0.0, 90_000.0))
        s.effective_walk = lambda: (3_600_000.0, 3_900_000.0)
        self.assertIsNone(compare._counted_window(s))


class RouteFixes(unittest.TestCase):
    def test_absolute_times_become_recording_milliseconds(self):
        # the fix at start + 12.5 s is at 12500 ms; the one 3 s before the start is at -3000 ms
        r = Route(array.array("q", [START_NS + 12_500_000_000, START_NS - 3_000_000_000]), array.array("d", [47.5, 47.6]), array.array("d", [8.5, 8.6]),
                  array.array("d", [1.0, 1.0]), array.array("d", [2.0, 2.0]))
        self.assertEqual(compare.route_fixes(r, START_NS), [(12500.0, 47.5, 8.5), (-3000.0, 47.6, 8.6)])

    def test_a_route_that_already_has_milliseconds_is_used_as_it_is(self):
        r = types.SimpleNamespace(t_ms=[100.0, 200.0], lat=[47.5, 47.6], lon=[8.5, 8.6])
        self.assertEqual(compare.route_fixes(r, START_NS), [(100.0, 47.5, 8.5), (200.0, 47.6, 8.6)])

    def test_fixes_without_a_usable_time_or_position_are_dropped(self):
        r = types.SimpleNamespace(t_ms=[1.0, math.nan, 3.0, 4.0, 5.0, 6.0, 7.0], lat=[47.0, 47.0, math.nan, 0.0, 91.0, 47.0, -47.0],
                                  lon=[8.0, 8.0, 8.0, 0.0, 8.0, 181.0, -8.0])
        # kept: 1 (fine) and 7 (negative coordinates are fine); the NaN time, NaN lat, (0, 0), lat 91 and lon 181 are dropped
        self.assertEqual(compare.route_fixes(r, START_NS), [(1.0, 47.0, 8.0), (7.0, -47.0, -8.0)])
        self.assertEqual(compare.route_fixes(types.SimpleNamespace(t_ms=[], lat=[], lon=[]), START_NS), [])


class RoutePart(unittest.TestCase):
    FIXES = [(float(t), 47.0 + t / 1e4, 8.0 + t / 1e4) for t in range(0, 100_001, 1000)]       # 101 fixes, one per second

    def test_window_ends_are_included_and_times_are_since_the_origin(self):
        part = compare.route_part(self.FIXES, 10_000.0, 20_000.0, 10_000.0)
        self.assertEqual(part["t_ms"], [float(k * 1000) for k in range(11)])                    # fixes 10 s .. 20 s -> 0 .. 10 s since the walk start
        self.assertEqual((part["lat"][0], part["lat"][-1]), (47.0 + 1.0, 47.0 + 2.0))
        self.assertEqual((part["lon"][0], part["lon"][-1]), (8.0 + 1.0, 8.0 + 2.0))

    def test_nothing_inside_the_window_gives_none(self):
        self.assertIsNone(compare.route_part(self.FIXES, 200_000.0, 300_000.0, 200_000.0))      # after the data
        self.assertIsNone(compare.route_part(self.FIXES, -50_000.0, -1.0, -50_000.0))           # before the data
        self.assertIsNone(compare.route_part([], 0.0, 10.0, 0.0))
        self.assertIsNone(compare.route_part(self.FIXES, 20_000.0, 10_000.0, 20_000.0))         # a reversed window contains nothing

    def test_one_fix_is_one_point(self):
        part = compare.route_part([(5000.0, 47.0, 8.0)], 0.0, 10_000.0, 2000.0)
        self.assertEqual(part, {"t_ms": [3000.0], "lat": [47.0], "lon": [8.0]})

    def test_a_long_route_is_thinned_evenly_and_keeps_its_ends(self):
        fixes = [(float(k), 47.0 + k * 1e-6, 8.0) for k in range(3000)]
        part = compare.route_part(fixes, 0.0, 3000.0, 0.0)
        self.assertEqual(len(part["t_ms"]), 1500)
        self.assertEqual((part["t_ms"][0], part["t_ms"][1], part["t_ms"][2], part["t_ms"][-1]), (0.0, 2.0, 4.0, 2999.0))
        self.assertTrue(all(b > a for a, b in zip(part["t_ms"], part["t_ms"][1:])))


class TracksPart(unittest.TestCase):
    # a walk 100 s .. 400 s: the window is -20 s .. 520 s. Steps of 60 s start at -300 s, -240 s, ... (values 0, 1, 2, ...)
    def clip(self):
        track = make_step_track("t", "T", list(range(15)), first_ms=-300_000.0)
        return compare.tracks_part([track], 100_000.0, 400_000.0, 100_000.0)[0]

    def test_steps_that_overlap_the_padded_window_are_kept(self):
        out = self.clip()
        # step k covers [-300 + 60 k, -240 + 60 k) s. It must end after -20 s (60 k - 240 > -20 -> k >= 4: ends at 0) and start before 520 s (60 k - 300 < 520 -> k <= 13).
        self.assertEqual(out["v"], [float(k) for k in range(4, 14)])
        # the first kept step starts at -60 s, i.e. -160 s since the walk start (the origin is 100 s)
        # the last kept step (k = 13) starts at 480 s, i.e. 380 s since the walk start
        self.assertEqual((out["t_ms"][0], out["t_ms"][-1]), (-160_000.0, 380_000.0))
        self.assertEqual((out["id"], out["kind"], out["dt_ms"], out["unit"]), ("t", "step", 60_000.0, "degC"))

    def test_the_edges_are_half_open(self):
        # window [lo, hi) = [-20 s, 520 s): a step ending exactly at lo or starting exactly at hi is dropped, one millisecond more is kept
        for first, kept in ((-80_000.0, False), (-79_999.0, True)):
            track = make_step_track("t", "T", [5.0], first_ms=first)
            self.assertEqual(bool(compare.tracks_part([track], 100_000.0, 400_000.0, 0.0)), kept, first)
        for first, kept in ((520_000.0, False), (519_999.0, True)):
            track = make_step_track("t", "T", [5.0], first_ms=first)
            self.assertEqual(bool(compare.tracks_part([track], 100_000.0, 400_000.0, 0.0)), kept, first)

    def test_missing_values_become_null_and_empty_or_foreign_tracks_are_left_out(self):
        holes = make_step_track("holes", "H", [None, 4.0, None], first_ms=100_000.0)
        empty = make_step_track("empty", "E", [None, None, None], first_ms=100_000.0)
        line = make_step_track("line", "L", [1.0, 2.0], first_ms=100_000.0, kind="line")
        no_dt = make_step_track("nodt", "N", [1.0], first_ms=100_000.0, dt_ms=None)
        zero_dt = make_step_track("zerodt", "Z", [1.0], first_ms=100_000.0, dt_ms=0.0)
        out = compare.tracks_part([holes, empty, line, no_dt, zero_dt], 100_000.0, 400_000.0, 100_000.0)
        self.assertEqual([t["id"] for t in out], ["holes"])
        self.assertEqual((out[0]["t_ms"], out[0]["v"]), ([0.0, 60_000.0, 120_000.0], [None, 4.0, None]))

    def test_a_track_whose_only_values_lie_outside_the_clip_is_left_out(self):
        far = make_step_track("far", "F", [7.0], first_ms=5_000_000.0)
        self.assertEqual(compare.tracks_part([far], 100_000.0, 400_000.0, 0.0), [])
        self.assertEqual(compare.tracks_part([], 0.0, 1.0, 0.0), [])
        self.assertEqual(compare.tracks_part(None, 0.0, 1.0, 0.0), [])

    def test_a_walk_window_outside_all_the_data_leaves_nothing(self):
        track = make_step_track("t", "T", [1.0, 2.0, 3.0], first_ms=0.0)                       # covers 0 .. 180 s
        self.assertEqual(compare.tracks_part([track], 1_000_000.0, 1_100_000.0, 1_000_000.0), [])
        self.assertEqual(compare.tracks_part([track], -1_100_000.0, -1_000_000.0, -1_100_000.0), [])

    def test_values_shorter_than_times_never_read_past_the_end(self):
        track = make_step_track("t", "T", [1.0, 2.0, 3.0], first_ms=0.0)
        track.v = track.v[:2]
        self.assertEqual(compare.tracks_part([track], 0.0, 300_000.0, 0.0)[0]["v"], [1.0, 2.0])


class CoveredFraction(unittest.TestCase):
    def test_union_of_steps_clipped_to_the_walk(self):
        a = {"dt_ms": 60_000.0, "t_ms": [-60_000.0, 0.0, 60_000.0], "v": [1.0, 2.0, None]}      # values cover [-60, 0) and [0, 60) s; the None step does not count
        b = {"dt_ms": 60_000.0, "t_ms": [30_000.0, 90_000.0], "v": [3.0, 4.0]}                   # covers [30, 90) and [90, 150) s
        # walk 0 .. 300 s: the union is [-60, 150) s; inside the walk that is [0, 150) = 150 s of 300 s -> 0.5
        self.assertEqual(compare.covered_fraction([a, b], 300_000.0), 0.5)

    def test_degenerate_inputs(self):
        self.assertEqual(compare.covered_fraction([], 300_000.0), 0.0)
        self.assertEqual(compare.covered_fraction([{"dt_ms": 60_000.0, "t_ms": [0.0], "v": [1.0]}], 0.0), 0.0)
        self.assertEqual(compare.covered_fraction([{"dt_ms": 60_000.0, "t_ms": [0.0], "v": [1.0]}], -5.0), 0.0)
        self.assertEqual(compare.covered_fraction([{"dt_ms": 60_000.0, "t_ms": [0.0], "v": [1.0]}], 30_000.0), 1.0)    # a step wider than the walk covers all of it


# ---------------------------------------------------------------------------------------------------- summarise
class Summarise(unittest.TestCase):
    def summary(self, session=None, metrics=METRICS, **kw):
        with patched(stub_metrics(metrics)):
            return compare.summarise(session or standard_walk(**kw))

    def test_the_standard_walk(self):
        s = self.summary(rid="0123456789abcdef")           # synthetic-ok
        cc_problems = cc.check_summary(s)
        self.assertEqual(cc_problems, [])
        self.assertEqual((s["rid"], s["label"], s["duration_ms"]), ("0123456789abcdef", "P01 - mock walk", 600_000.0))           # synthetic-ok
        self.assertEqual(s["start_local"], START_LOCAL)
        self.assertEqual(s["walk"], {"start_ms": 60_000.0, "end_ms": 360_000.0, "start_local": "2026-08-06T09:07:40+02:00"})    # 60 s later, to the second
        # the route: 301 fixes, since the walk start 0 .. 300 s, fix k at (LAT0 + k * 1e-5, LON0 + k * 2e-5)
        r = s["route"]
        self.assertEqual((len(r["t_ms"]), r["t_ms"][0], r["t_ms"][1], r["t_ms"][-1]), (301, 0.0, 1000.0, 300_000.0))
        self.assertAlmostEqual(r["lat"][300], LAT0 + 300e-5, places=9)
        self.assertAlmostEqual(r["lon"][300], LON0 + 600e-5, places=9)
        # the tracks: steps start at -120 s + 60 s * k; the window is 60 s .. 360 s +- 120 s = -60 s .. 480 s -> k = 1 .. 9 (k = 0 ends exactly at -60 s,
        # k = 10 starts exactly at 480 s); since the walk start (60 s) they begin at -120 s
        temp = next(t for t in s["tracks"] if t["id"] == "atmo_temp_c")
        self.assertEqual(temp["v"], [21.0 + i for i in range(9)])
        self.assertEqual(temp["t_ms"], [-120_000.0 + 60_000.0 * i for i in range(9)])
        self.assertEqual([t["id"] for t in s["tracks"]], ["atmo_temp_c", "atmo_warmup", "emp_hr_bpm"])
        self.assertEqual(s["metrics"], METRICS)
        self.assertEqual(s["notes"], [])

    def test_metrics_are_asked_for_the_counted_walk_in_recording_milliseconds(self):
        # the page and the CSV show the counted walk (the walk cut to the recording); metrics is asked for exactly that stretch, never for the uncut walk
        stub = stub_metrics(METRICS)
        with patched(stub):
            compare.summarise(standard_walk())
            compare.summarise(standard_walk(walk=(-30_000.0, 270_000.0), route=make_route(START_NS, [-30_000.0 + 1000.0 * k for k in range(301)])))
            compare.summarise(standard_walk(walk=None))
        self.assertEqual(stub.calls, [("P01 - mock walk", 60_000.0, 360_000.0), ("P01 - mock walk", 0.0, 270_000.0), ("P01 - mock walk", 0.0, 600_000.0)])

    def test_a_walk_that_starts_before_the_recording_is_counted_from_the_recording_start(self):
        # the fixes lie at -30 s .. 270 s; the counted walk is 0 .. 270 s, so the origin is the recording start and the fixes inside are 0 .. 270 s
        s = self.summary(walk=(-30_000.0, 270_000.0), route=make_route(START_NS, [-30_000.0 + 1000.0 * k for k in range(301)]))
        self.assertEqual(cc.check_summary(s), [])
        self.assertEqual(s["walk"], {"start_ms": 0.0, "end_ms": 270_000.0, "start_local": START_LOCAL})            # the recording start (09:06:40), not 30 s before it
        self.assertEqual((s["route"]["t_ms"][0], s["route"]["t_ms"][-1], len(s["route"]["t_ms"])), (0.0, 270_000.0, 271))
        temp = next(t for t in s["tracks"] if t["id"] == "atmo_temp_c")
        # window -120 s .. 390 s; steps start at -120 s + 60 s k: k = 0 (start -120 s) .. k = 8 (start 360 s); the origin is 0, so the times are unchanged
        self.assertEqual((temp["v"][0], temp["v"][-1], temp["t_ms"][0], temp["t_ms"][-1]), (20.0, 28.0, -120_000.0, 360_000.0))
        self.assertEqual(s["notes"], [compare.NOTE_WALK_CUT])

    def test_effective_accessors_win_over_the_plain_attributes(self):
        shifted_route = make_route(START_NS, [100_000.0 + 1000.0 * k for k in range(11)], lat0=LAT0 + 1.0)
        shifted_track = make_step_track("shifted", "Shifted", [3.0, 4.0, 5.0], first_ms=100_000.0)
        s = standard_walk()
        s.effective_tracks = lambda: [shifted_track]
        s.effective_route = lambda: shifted_route
        s.effective_walk = lambda: (100_000.0, 110_000.0)
        out = self.summary(s)
        self.assertEqual([t["id"] for t in out["tracks"]], ["shifted"])
        self.assertAlmostEqual(out["route"]["lat"][0], LAT0 + 1.0, places=9)
        self.assertEqual((out["walk"]["start_ms"], out["walk"]["end_ms"]), (100_000.0, 110_000.0))
        self.assertEqual(out["route"]["t_ms"], [1000.0 * k for k in range(11)])

    def test_shifts_the_user_made_are_mentioned(self):
        self.assertIn(compare.NOTE_SHIFTED, self.summary(standard_walk(offsets_s={"air sensor": 60.0}))["notes"])
        self.assertNotIn(compare.NOTE_SHIFTED, self.summary(standard_walk(offsets_s={"air sensor": 0.0}))["notes"])
        self.assertNotIn(compare.NOTE_SHIFTED, self.summary(standard_walk(offsets_s={}))["notes"])

    def test_no_walk_window_uses_the_whole_recording_and_says_so(self):
        s = self.summary(walk=None)
        self.assertEqual(cc.check_summary(s), [])
        self.assertIsNone(s["walk"])
        self.assertEqual(s["notes"][0], compare.NOTE_NO_WALK)
        # the origin is the recording start: the fixes (recording time 60 s .. 360 s) keep those times
        self.assertEqual((s["route"]["t_ms"][0], s["route"]["t_ms"][-1]), (60_000.0, 360_000.0))
        # the window is 0 .. 600 s +- 120 s: steps k = 0 .. 12 (the step at 540 s still starts before 720 s; k = 13 starts at 660 s, also before 720 s)
        temp = next(t for t in s["tracks"] if t["id"] == "atmo_temp_c")
        self.assertEqual(temp["t_ms"][0], -120_000.0)
        self.assertEqual(len(temp["v"]), 14)

    def test_no_route(self):
        s = self.summary(route=None)
        self.assertIsNone(s["route"])
        self.assertIn(compare.NOTE_NO_ROUTE, s["notes"])
        empty = Route(array.array("q"), array.array("d"), array.array("d"), array.array("d"), array.array("d"))
        self.assertIn(compare.NOTE_NO_ROUTE, self.summary(route=empty)["notes"])
        self.assertEqual(cc.check_summary(s), [])

    def test_a_route_outside_the_walk_is_not_drawn_and_says_so(self):
        far = make_route(START_NS, [5_000_000.0 + 1000.0 * k for k in range(10)])
        s = self.summary(route=far)
        self.assertIsNone(s["route"])
        self.assertIn(compare.NOTE_ROUTE_OUTSIDE, s["notes"])

    def test_a_single_fix_route(self):
        s = self.summary(route=make_route(START_NS, [100_000.0]))
        self.assertEqual(s["route"], {"t_ms": [40_000.0], "lat": [LAT0], "lon": [LON0]})        # 100 s - 60 s walk start
        self.assertEqual(cc.check_summary(s), [])

    def test_a_long_route_is_thinned_to_1500_points(self):
        times = [60_000.0 + 100.0 * k for k in range(3000)]                                      # 10 Hz for 300 s
        s = self.summary(route=make_route(START_NS, times), walk=(60_000.0, 360_000.0))
        self.assertEqual(len(s["route"]["t_ms"]), 1500)
        self.assertEqual((s["route"]["t_ms"][0], s["route"]["t_ms"][-1]), (0.0, 299_900.0))
        self.assertEqual(cc.check_summary(s), [])

    def test_no_database_values(self):
        s = self.summary(tracks=[])
        self.assertEqual(s["tracks"], [])
        self.assertIn(compare.NOTE_NO_VALUES, s["notes"])
        # a database whose values all lie far from the walk is the same case
        far = make_step_track("t", "T", [1.0, 2.0], first_ms=9_000_000.0)
        self.assertIn(compare.NOTE_NO_VALUES, self.summary(tracks=[far])["notes"])

    def test_a_recording_only_partly_in_the_database_says_so(self):
        # the walk is 60 s .. 360 s (300 s); the one track has two steps, at 60 s and 120 s, each 60 s wide -> [60, 180) s = 120 s of 300 s -> 40 %
        part = make_step_track("t", "T", [1.0, 2.0], first_ms=60_000.0)
        s = self.summary(tracks=[part])
        self.assertIn("The database has signal values for only about 40 % of this walk. The rest is shown as missing.", s["notes"])
        # full coverage: no such note; exactly 90 % (270 s of 300 s) is not "partly"
        ninety = make_step_track("t", "T", [1.0] * 5, first_ms=60_000.0, dt_ms=54_000.0)
        self.assertFalse([n for n in self.summary(tracks=[ninety])["notes"] if "only about" in n])
        self.assertFalse([n for n in self.summary()["notes"] if "only about" in n])

    def test_metrics_missing_failing_or_wrong_give_a_plain_note_not_an_error(self):
        for name, stub in (("module missing", None), ("compute raises", stub_metrics(error=RuntimeError("boom"))), ("returns nothing", stub_metrics(None)),
                           ("returns a list", stub_metrics([1, 2]))):
            with self.subTest(name), patched(stub):
                s = compare.summarise(standard_walk())
                self.assertIsNone(s["metrics"])
                self.assertIn(compare.NOTE_NO_METRICS, s["notes"])
                self.assertEqual(cc.check_summary(s), [])
                self.assertIsNotNone(s["route"])                                                 # everything else still works

    def test_the_loader_gives_none_for_a_module_that_cannot_be_imported(self):
        package = sys.modules["gazewake"]
        saved = package.__dict__.pop("metrics", None)                       # `from . import metrics` would find the attribute before it looks at sys.modules
        try:
            with mock.patch.dict(sys.modules, {"gazewake.metrics": None}):       # None in sys.modules makes the import fail
                self.assertIsNone(compare._load_metrics())
        finally:
            if saved is not None:
                package.metrics = saved

    @unittest.skipUnless(importlib.util.find_spec("gazewake.metrics"), "gazewake/metrics.py is not installed")
    def test_the_loader_finds_the_metrics_module_when_it_is_installed(self):
        self.assertTrue(callable(getattr(compare._load_metrics(), "compute", None)))

    def test_nan_in_the_metrics_never_reaches_the_json(self):
        dirty = {"route": {"distance_m": math.nan, "mean_speed_ms": 1.5}, "signals": [{"id": "x", "mean": math.inf, "max": 2.0}], "notes": ["fine"]}
        s = self.summary(metrics=dirty)
        self.assertEqual(s["metrics"], {"route": {"distance_m": None, "mean_speed_ms": 1.5}, "signals": [{"id": "x", "mean": None, "max": 2.0}], "notes": ["fine"]})
        json.dumps(s, allow_nan=False)

    def test_nan_in_the_route_or_the_signals_never_reaches_the_json(self):
        route = make_route(START_NS, [60_000.0 + 1000.0 * k for k in range(5)])
        route.lat[2] = math.nan
        s = self.summary(route=route, tracks=[make_step_track("t", "T", [math.nan, 1.0, math.inf, 2.0], first_ms=60_000.0)], walk=(60_000.0, 64_000.0))
        self.assertEqual(len(s["route"]["t_ms"]), 4)                                             # the NaN fix is skipped
        self.assertEqual(s["tracks"][0]["v"], [None, 1.0, None])                                 # NaN and infinity are "no value"; the step at 240 s is past 64 s + 120 s
        json.dumps(s, allow_nan=False)
        self.assertEqual(cc.check_summary(s), [])

    def test_an_unconvertible_time_is_null_not_an_error(self):
        s = self.summary(standard_walk(start_ns=10 ** 30))                                       # far beyond any calendar
        self.assertIsNone(s["start_local"])


# ---------------------------------------------------------------------------------------------------- a real Session
class RealSession(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw compare ü ")
        d = Path(cls.tmp.name)
        cls.export = synthetic.build_export_zip(d / "export.zip", seconds=300)
        cls.db = synthetic.build_urban_heat_db(d / "urban heat.sqlite", export=cls.export)
        cls.session = Session.open(d / "export.zip", db_path=d / "urban heat.sqlite")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_shapes_and_values_of_a_real_session(self):
        s = compare.summarise(self.session)
        self.assertEqual(cc.check_summary(s), [])
        self.assertEqual(s["rid"], self.session.rid)
        walk = self.session.walk
        self.assertEqual((s["walk"]["start_ms"], s["walk"]["end_ms"]), walk)
        # the route: the first fix is the walk start, the last is the walk end, positions are those written into the database
        fixes = self.db["route"]
        self.assertEqual(len(s["route"]["t_ms"]), len(fixes))
        self.assertEqual(s["route"]["t_ms"][0], 0.0)
        self.assertAlmostEqual(s["route"]["t_ms"][-1], (self.db["walk_last_ns"] - self.db["walk_first_ns"]) / 1e6, places=3)
        self.assertEqual((s["route"]["lat"][0], s["route"]["lon"][-1]), (fixes[0]["lat"], fixes[-1]["lon"]))
        # a minute track: every clipped step is the database value of its minute (worked out here from the database's own grid)
        temp = next(t for t in s["tracks"] if t["id"] == "atmo_temp_c")
        index = {ns: i for i, ns in enumerate(self.db["minute_ns"])}
        checked = 0
        for t_rel, v in zip(temp["t_ms"], temp["v"]):
            minute_ns = self.export["start_ns"] + round((t_rel + walk[0]) * 1e6)
            want = self.db["values"]["atmo_temp_c"][index[minute_ns]]
            self.assertEqual(v, want)
            checked += 1
        self.assertGreaterEqual(checked, 5)
        # metrics: whatever module is installed, the comparison either has its dictionary or says plainly that it has not
        self.assertTrue(s["metrics"] is None and compare.NOTE_NO_METRICS in s["notes"] or isinstance(s["metrics"], dict))
        self.assertEqual(s["start_local"], timeutil.local_text(self.export["start_ns"] - self.export["start_ns"] % NS, "Europe/Vienna"))


# ---------------------------------------------------------------------------------------------------- the CSV text
def parse_csv(data):
    return list(csv.reader(io.StringIO(data[3:].decode("utf-8"), newline="")))


class ComparisonCsv(unittest.TestCase):
    def summary(self, label, **kw):
        with patched(stub_metrics(kw.pop("metrics", METRICS))):
            return compare.summarise(standard_walk(label=label, **kw))

    def test_rows_columns_and_numbers(self):
        other = {"route": {"distance_m": 400.0, "mean_speed_ms": 1.3}, "eye": {}, "signals": [{"id": "atmo_rh_pct", "mean": 40.25, "max": 45.0}]}
        items = [("P01", self.summary("P01"), ""), ("P02", None, "This zip file is damaged."), ("P03", self.summary("P03", metrics=other), "")]
        data = compare.comparison_csv(items)
        self.assertEqual(cc.check_csv(data, ["atmo_temp_c", "emp_hr_bpm", "atmo_rh_pct"]), [])
        rows = parse_csv(data)
        self.assertEqual(rows[0], cc.FIXED_COLUMNS + ["atmo_temp_c_mean", "atmo_temp_c_max", "emp_hr_bpm_mean", "emp_hr_bpm_max", "atmo_rh_pct_mean", "atmo_rh_pct_max", "note"])
        # P01: 600 s recording, walk 300 s, 351.5 m, 1.1 m/s, 30.5 fixations and 12.25 blinks per minute, signals as in METRICS, no notes
        self.assertEqual(rows[1], ["P01", START_LOCAL, "600", "2026-08-06T09:07:40+02:00", "300", "351.5", "1.1", "30.5", "12.25", "25", "29", "80", "95", "", "", ""])
        # P02 could not be opened: only the label and the reason
        self.assertEqual(rows[2], ["P02"] + [""] * 14 + ["This zip file is damaged."])
        # P03 has no fixation / blink numbers and only one of the signals
        self.assertEqual(rows[3], ["P03", START_LOCAL, "600", "2026-08-06T09:07:40+02:00", "300", "400", "1.3", "", "", "", "", "", "", "40.25", "45", ""])
        self.assertEqual(len(rows), 4)

    def test_bytes_bom_and_crlf(self):
        data = compare.comparison_csv([("P01", self.summary("P01"), "")])
        self.assertTrue(data.startswith(BOM))
        self.assertEqual(data.count(b"\r\n"), 2)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_text_cells_are_guarded_against_formulas_but_numbers_are_not(self):
        s = self.summary("=1+1", metrics={"route": {"distance_m": -0.5, "mean_speed_ms": 1.0}, "signals": [{"id": "-x", "mean": -2.5, "max": -1.0}]})
        s["notes"] = ["@note"]
        items = [("=1+1", s, ""), ("+evil", None, "-reason"), ("\tTab", None, "\rCR"), ("fine", None, "")]
        data = compare.comparison_csv(items)
        self.assertEqual(cc.check_csv(data), [])
        rows = parse_csv(data)
        self.assertEqual(rows[0][9], "'-x_mean")                                    # a header cell is text too
        self.assertEqual([r[0] for r in rows[1:]], ["'=1+1", "'+evil", "'\tTab", "fine"])
        self.assertEqual((rows[1][5], rows[1][9], rows[1][10], rows[1][-1]), ("-0.5", "-2.5", "-1", "'@note"))
        self.assertEqual((rows[2][-1], rows[3][-1]), ("'-reason", "'\rCR"))

    def test_commas_quotes_and_umlauts_survive(self):
        data = compare.comparison_csv([('He said "hi", then left', None, "Daten fehlen: \u00fcberall")])
        self.assertEqual(parse_csv(data)[1][0], 'He said "hi", then left')
        self.assertEqual(parse_csv(data)[1][-1], "Daten fehlen: \u00fcberall")

    def test_no_recordings_and_the_cap_note(self):
        rows = parse_csv(compare.comparison_csv([]))
        self.assertEqual(rows, [cc.FIXED_COLUMNS + ["note"]])
        rows = parse_csv(compare.comparison_csv([("P01", None, "x")], left_out=3))
        self.assertEqual(rows[2][0], "Not included")
        self.assertEqual(rows[2][-1], "GazeWake compares at most 40 recordings. 3 more recordings were left out.")
        self.assertTrue(parse_csv(compare.comparison_csv([("P01", None, "x")], left_out=1))[2][-1].endswith("1 more recording was left out."))
        self.assertEqual(len(parse_csv(compare.comparison_csv([("P01", None, "x")], left_out=0))), 2)

    def test_a_summary_without_metrics_or_walk_gives_empty_cells(self):
        with patched(None):
            s = compare.summarise(standard_walk(walk=None))
        rows = parse_csv(compare.comparison_csv([("P01", s, "")]))
        self.assertEqual(rows[1][:9], ["P01", START_LOCAL, "600", "", "", "", "", "", ""])
        self.assertIn("no walk window", rows[1][-1])
        self.assertIn("could not be worked out", rows[1][-1])

    def test_odd_numbers_are_written_plainly(self):
        n = compare._number
        self.assertEqual((n(3.0), n(2.5), n(-0.0), n(0.1 + 0.2), n(1e20), n(None), n(math.nan), n(math.inf), n("x"), n(True)), ("3", "2.5", "0", "0.3", "1e+20", "", "", "", "", ""))


# ---------------------------------------------------------------------------------------------------- the server
class CompareEnv(Env):
    """test_routes.Env with sessions that have what the comparison reads. `builders[i](entry)` makes recording i; `broken` are indexes that cannot be opened.
    Counts how many openings overlap (`most_open`)."""

    def __init__(self, n, builders, broken=(), open_delay=0.0, **kw):
        self.builders, self.broken, self.now_open, self.most_open = builders, set(broken), 0, 0
        super().__init__(n=n, selftest=kw.pop("selftest", False), open_delay=open_delay)

    def factory(self, entry):
        with self.lock:
            self.opens.append(entry.rid)
            self.now_open += 1
            self.most_open = max(self.most_open, self.now_open)
        try:
            if self.open_delay:
                time.sleep(self.open_delay)
            index = [e.rid for e in self.entries].index(entry.rid)
            if index in self.broken:
                raise zipfile.BadZipFile("C:/secret/place/walk.zip is not a zip file")                # the text must never reach the browser
            return self.builders[index % len(self.builders)](entry)
        finally:
            with self.lock:
                self.now_open -= 1


def builder_normal(entry):
    return standard_walk(rid=entry.rid, label=entry.label)


def builder_without_database(entry):
    return standard_walk(rid=entry.rid, label=entry.label, tracks=[])


LABELS = {"P01 - mock walk": METRICS,
          "P03 - mock walk": {"route": {"distance_m": 400.0, "mean_speed_ms": 1.3}, "eye": {"fixations": {"per_minute": None}}, "signals": []}}


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.had_feature = "compare" in routes.FEATURES
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()
        importlib.reload(api_compare)                                  # registers the routes in the snapshot, whether or not features.py already imported it
        cls.stub = stub_metrics(metrics_for(LABELS), delay=0.02)
        cls.patch = patched(cls.stub)
        cls.patch.start()
        cls.env = CompareEnv(3, [builder_normal, builder_normal, builder_without_database], broken=(1,), open_delay=0.02)
        cls.rids = [e.rid for e in cls.env.entries]

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.patch.stop()
        cls.snapshot.__exit__(None, None, None)
        if not cls.had_feature:
            routes.FEATURES.discard("compare")

    def test_the_feature_is_announced(self):
        self.assertIn("compare", routes.FEATURES)
        env = Env(n=1)                                                 # the viewer's own session route lists it (that is what shows the link in the side panel)
        try:
            self.assertIn("compare", env.get(f"api/rec/{env.rid}/session").json()["features"])
        finally:
            env.close()

    def test_one_recording_follows_the_contract_and_leaks_nothing(self):
        r = self.env.get(f"api/rec/{self.rids[0]}/compare")
        self.assertEqual((r.status, r.headers["content-type"], r.headers["cache-control"]), (200, "application/json", "no-store"))
        d = r.json()
        self.assertEqual(cc.check_summary(d), [])
        self.assertEqual((d["rid"], d["label"]), (self.rids[0], "P01 - mock walk"))
        self.assertEqual(d["metrics"], METRICS)
        self.assertEqual(len(d["route"]["t_ms"]), 301)
        for secret in (b"secret", b"walk.zip", b"not-a-real-id"):
            self.assertNotIn(secret, r.body)

    def test_head_works_and_an_unknown_recording_is_404(self):
        g, h = self.env.get(f"api/rec/{self.rids[0]}/compare"), self.env.request("HEAD", f"api/rec/{self.rids[0]}/compare")
        self.assertEqual((h.status, h.body, h.headers["content-length"]), (200, b"", str(len(g.body))))
        r = self.env.get("api/rec/0123456789abcdef/compare")                      # synthetic-ok
        self.assertEqual((r.status, "error" in r.json()), (404, True))

    def test_a_recording_that_cannot_be_opened_answers_with_a_plain_sentence(self):
        r = self.env.get(f"api/rec/{self.rids[1]}/compare")
        self.assertEqual((r.status, r.json()), (500, {"error": "This zip file is damaged."}))
        self.assertNotIn(b"secret", r.body)

    def test_a_recording_that_cannot_be_summarised_answers_with_a_plain_sentence_and_the_server_goes_on(self):
        with mock.patch.object(compare, "summarise", side_effect=RuntimeError("C:/secret/x")), mock.patch.object(api_compare, "_report") as report:
            r = self.env.get(f"api/rec/{self.rids[0]}/compare")
        self.assertEqual((r.status, r.json()), (500, {"error": api_compare.FAILED}))
        self.assertNotIn(b"secret", r.body)
        report.assert_called_once()
        self.assertEqual(self.env.get(f"api/rec/{self.rids[0]}/compare").status, 200)

    def test_the_csv_has_one_row_per_recording_in_library_order(self):
        r = self.env.get("api/compare.csv")
        self.assertEqual((r.status, r.headers["content-type"], r.headers["content-disposition"]), (200, "text/csv; charset=utf-8", 'attachment; filename="gazewake_comparison.csv"'))
        self.assertEqual(cc.check_csv(r.body, ["atmo_temp_c", "emp_hr_bpm"]), [])
        rows = parse_csv(r.body)
        self.assertEqual([row[0] for row in rows[1:]], ["P01 - mock walk", "P02 - mock walk", "P03 - mock walk"])
        # P01 as in METRICS; P02 failed (plain reason, no path); P03 has no database values and a few metrics
        self.assertEqual(rows[1][2:], ["600", "2026-08-06T09:07:40+02:00", "300", "351.5", "1.1", "30.5", "12.25", "25", "29", "80", "95", ""])
        self.assertEqual(rows[2][1:], [""] * 12 + ["This zip file is damaged."])
        self.assertEqual(rows[3][2:], ["600", "2026-08-06T09:07:40+02:00", "300", "400", "1.3", "", "", "", "", "", "", compare.NOTE_NO_VALUES])
        self.assertNotIn(b"secret", r.body)
        self.assertEqual(self.env.request("HEAD", "api/compare.csv").status, 200)

    def test_the_csv_numbers_are_those_of_the_page_data(self):
        page = self.env.get(f"api/rec/{self.rids[0]}/compare").json()
        row = parse_csv(self.env.get("api/compare.csv").body)[1]
        self.assertEqual(float(row[5]), page["metrics"]["route"]["distance_m"])
        self.assertEqual(float(row[4]), (page["walk"]["end_ms"] - page["walk"]["start_ms"]) / 1000.0)

    def test_the_csv_opens_and_works_out_the_recordings_one_after_the_other(self):
        env = CompareEnv(4, [builder_normal], broken=(), open_delay=0.05)
        stub = stub_metrics(metrics_for({"P01 - mock walk": METRICS, "P02 - mock walk": METRICS, "P03 - mock walk": METRICS, "P04 - mock walk": METRICS}), delay=0.03)
        try:
            with patched(stub):
                r = env.get("api/compare.csv")
            self.assertEqual(r.status, 200)
            self.assertEqual((len(env.opens), env.most_open, stub.most), (4, 1, 1))
            self.assertEqual([c[0] for c in stub.calls], [f"P0{i} - mock walk" for i in (1, 2, 3, 4)])
        finally:
            env.close()

    def test_more_than_40_recordings_are_cut_with_a_plain_note(self):
        env = CompareEnv(43, [builder_normal])
        try:
            with patched(stub_metrics(METRICS)):
                rows = parse_csv(env.get("api/compare.csv").body)
            self.assertEqual(len(rows), 1 + 40 + 1)
            self.assertEqual(rows[-1][0], "Not included")
            self.assertEqual(rows[-1][-1], "GazeWake compares at most 40 recordings. 3 more recordings were left out.")
            self.assertEqual(len(env.opens), 40)                                     # the rest were not even opened
        finally:
            env.close()

    def test_a_failure_inside_one_recording_is_a_row_not_an_error(self):
        def sometimes(summary_session):
            raise RuntimeError("C:/secret/boom")
        env = CompareEnv(2, [builder_normal])
        try:
            real = compare.summarise
            with mock.patch.object(compare, "summarise", lambda s: real(s) if s.label.startswith("P01") else sometimes(s)), mock.patch.object(api_compare, "_report"):
                rows = parse_csv(env.get("api/compare.csv").body)
            self.assertEqual((rows[1][0], rows[1][-1]), ("P01 - mock walk", ""))
            self.assertEqual((rows[2][0], rows[2][-1]), ("P02 - mock walk", api_compare.FAILED))
        finally:
            env.close()

    def test_the_page_is_served_with_the_app_page_headers(self):
        r = self.env.get("compare")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body, (WEB / "compare.html").read_bytes())
        self.assertEqual(r.headers["referrer-policy"], "origin")
        self.assertIn("script-src 'self'", r.headers["content-security-policy"])
        self.assertEqual(self.env.get("static/compare.html").status, 404)            # one address only
        for name in ("css/compare.css", "js/compare.js"):
            self.assertEqual(self.env.get(f"static/{name}").status, 200, name)


# ---------------------------------------------------------------------------------------------------- the page files
class PageFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "compare.html").read_text(encoding="utf-8")
        cls.js = (WEB / "js" / "compare.js").read_text(encoding="utf-8")
        cls.css = (WEB / "css" / "compare.css").read_text(encoding="utf-8")

    def test_the_html_is_a_standalone_page_with_no_inline_code(self):
        h = self.html
        self.assertTrue(h.lstrip().lower().startswith("<!doctype html>"))
        self.assertRegex(h, r'<html lang="en">')
        self.assertRegex(h, r'<meta name="referrer" content="origin">')
        self.assertNotRegex(h, r"<style\b")
        self.assertNotRegex(h, r"\sstyle\s*=")
        self.assertNotRegex(h, r"\son[a-z]+\s*=")
        scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", h, re.S | re.I)
        self.assertEqual(len(scripts), 1)
        self.assertRegex(scripts[0][0], r'type="module"')
        self.assertRegex(scripts[0][0], r'src="static/js/compare\.js"')
        self.assertEqual(scripts[0][1].strip(), "")
        for href in re.findall(r'<link[^>]+href="([^"]+)"', h):
            if href == "data:,":                                                    # the empty icon: the browser does not ask for /favicon.ico
                continue
            self.assertTrue(href.startswith("static/"), href)                       # relative to /t/<token>/, never ../
        self.assertNotIn("static/js/main.js", h)                                    # it does not use the viewer's shell
        self.assertRegex(h, r'class="skip-link"')
        self.assertRegex(h, r"<h1\b")

    def test_the_script_does_not_build_html_from_data(self):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(bad, self.js, bad)

    def test_the_stylesheet_uses_variables_for_light_dark_and_forced_colours(self):
        self.assertIn("prefers-color-scheme: dark", self.css)
        self.assertIn('[data-theme="dark"]', self.css)
        self.assertIn("forced-colors: active", self.css)
        self.assertNotRegex(self.css, r"url\(\s*['\"]?https?:")                       # nothing from the internet

    def test_the_texts_copied_from_the_viewers_map_are_still_the_same(self):
        map_js = (WEB / "js" / "map.js").read_text(encoding="utf-8")
        for name in ("ATTRIBUTION", "TILE_LABEL", "TILE_FAILED"):
            line = re.search(rf"^const {name} = (.+);$", map_js, re.M).group(1)
            self.assertIn(f"const {name} = {line};", self.js, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
