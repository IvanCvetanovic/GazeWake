"""Tests of the segment metrics (gazewake/metrics.py) and their routes (gazewake/api_metrics.py): hand-computed numbers on tiny made-up sessions,
numbers checked against the generator's own truth on synthetic exports, degenerate inputs, the routes through a real server, the CSV, and the speed
of a 5-minute window in a 2-hour recording. Synthetic data only.   Run:  python -I -B -X utf8 tests/test_metrics.py
"""
import array
import csv
import importlib
import io
import json
import math
import re
import statistics
import sys
import tempfile
import threading
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_metrics  # noqa: E402
import synthetic  # noqa: E402
from test_routes import Env  # noqa: E402
from gazewake import metrics, routes  # noqa: E402
from gazewake.neon import Gaze, Intervals  # noqa: E402
from gazewake.session import Session, Track  # noqa: E402
from gazewake.urbanheat import Route  # noqa: E402

NAN = math.nan
START_NS = 1_786_000_000 * 1_000_000_000          # synthetic-ok (a made-up start: 2026-08-06T07:06:40Z, a whole second)
U = metrics.EARTH_RADIUS_M * math.pi / 180 * 1e-5  # the length of 0.00001 degree of latitude along a meridian, in metres (1.1119508...)
JS_DIR = ROOT / "gazewake" / "web" / "js"


def arr(code, values):
    return array.array(code, values)


def gaze(t, x, y, worn, width=1600, height=1200):
    return Gaze(t_ms=arr("d", t), x=arr("f", x), y=arr("f", y), worn=arr("B", worn), width_px=width, height_px=height)


EXTRAS = {"fixations": ("x_px", "y_px", "duration_ms"), "saccades": ("amplitude_deg", "peak_velocity_px_s"), "blinks": ("duration_ms",)}


def intervals(kind, t0=(), dur=None, **cols):
    """An interval table: starts t0, lengths dur (which also fill the duration_ms column), further columns by name."""
    ends = [a + d for a, d in zip(t0, dur)] if dur is not None else list(t0)
    extra = {name: arr("d", cols.get(name, [])) for name in EXTRAS[kind]}
    if dur is not None and "duration_ms" in EXTRAS[kind]:
        extra["duration_ms"] = arr("d", dur)
    return Intervals(arr("d", t0), arr("d", ends), extra)


def make_session(*, duration_ms=60000.0, gz=None, fix=None, sac=None, blk=None, pupil=None, tracks=(), route=None, walk=None, tz="UTC", **more):
    tables = {"fixations": fix or intervals("fixations"), "saccades": sac or intervals("saccades"), "blinks": blk or intervals("blinks")}
    neon = types.SimpleNamespace(start_ns=START_NS, duration_ns=round(duration_ms * 1e6), recording_id="synthetic recording",
                                 gaze=lambda: gz or gaze([], [], [], []), intervals=lambda kind: tables[kind], pupil=lambda: pupil)
    return types.SimpleNamespace(neon=neon, tz=tz, tracks=list(tracks), route=route, walk=walk, **more)


def track(tid, t, v, kind="step", dt=10000.0, source="wristband", unit="bpm", label=None):
    return Track(id=tid, group="Group", label=label or tid, unit=unit, kind=kind, dt_ms=dt if kind == "step" else None, t_ms=arr("d", t), v=arr("d", v),
                 source=source, align="", description="")


LON = 0.25                                         # synthetic-ok (a made-up longitude: a fix at exactly (0, 0) is "no position", so the routes must not start there)


def route_ms(t, lat_units, lon=LON):
    """A route with times in ms; the latitude in units of 0.00001 degree (along a meridian, so the longitude does not change the distances)."""
    n = len(t)
    return types.SimpleNamespace(t_ms=arr("d", t), lat=arr("d", [u * 1e-5 for u in lat_units]), lon=arr("d", [lon] * n if not isinstance(lon, list) else lon),
                                 speed_ms=arr("d", [NAN] * n), hacc_m=arr("d", [NAN] * n))


def route_ns(t, lat_units):
    """The same route the way the database gives it: absolute nanoseconds."""
    r = route_ms(t, lat_units)
    return Route(t_ns=arr("q", [START_NS + round(ms * 1e6) for ms in t]), lat=r.lat, lon=r.lon, speed_ms=r.speed_ms, hacc_m=r.hacc_m)


def signal(m, tid):
    return next(s for s in m["signals"] if s["id"] == tid)


# ---------------------------------------------------------------------------------------------------------------------------------
# a tiny recording whose numbers can be worked out by hand
# ---------------------------------------------------------------------------------------------------------------------------------
# gaze, one sample per second at t = 0, 1000, ... 9000 ms:
#   i      0    1    2    3    4    5    6    7    8    9
#   x    100  200  300  NaN  999  500  700  800  900 1000
#   y     10   20   30  NaN   99   50   70   80   90  100
#   worn   1    1    1    1    0    1    1    1    1    1       (sample 3: the eye is closed, sample 4: the glasses are off)
HAND_GAZE = dict(t=[1000.0 * i for i in range(10)], x=[100, 200, 300, NAN, 999, 500, 700, 800, 900, 1000], y=[10, 20, 30, NAN, 99, 50, 70, 80, 90, 100],
                 worn=[1, 1, 1, 1, 0, 1, 1, 1, 1, 1])
# the window used for the eye numbers: A = [2000, 7000) = samples 2..6 (7000 is not inside)
WIN_A = (2000.0, 7000.0)


def hand_session(**more):
    return make_session(
        gz=gaze(**HAND_GAZE),
        # fixations start at 500, 2000, 3000, 6999, 7000, 9000 ms and last 100, 200, 300, 700, 1000, 50 ms
        fix=intervals("fixations", [500, 2000, 3000, 6999, 7000, 9000], [100, 200, 300, 700, 1000, 50],
                      x_px=[1, 2, 3, 4, 5, 6], y_px=[1, 2, 3, 4, 5, 6]),
        # saccades start at 1000, 2500, 6500, 8000 ms; amplitude 1, 2, 4, 8 degrees; peak velocity 100, 200, 400, 800 px/s
        sac=intervals("saccades", [1000, 2500, 6500, 8000], [10, 10, 10, 10], amplitude_deg=[1, 2, 4, 8], peak_velocity_px_s=[100, 200, 400, 800]),
        # blinks start at 4000 and 7000 ms and last 150 and 999 ms
        blk=intervals("blinks", [4000, 7000], [150, 999]),
        # 0.1 s steps (middle of the step): left / right pupil size in mm
        pupil=(arr("d", [2400, 3400, 4400, 5400, 6400, 7400]), arr("d", [3, 4, 5, 6, NAN, 100]), arr("d", [2, 2, 9, 4, 4, NAN])),
        **more)


class Eye(unittest.TestCase):
    """Window A = [2000, 7000): the numbers worked out on paper."""

    @classmethod
    def setUpClass(cls):
        cls.m = metrics.compute(hand_session(), *WIN_A)
        cls.eye = cls.m["eye"]

    def test_the_window(self):
        w = self.m["window"]
        self.assertEqual((w["t0_ms"], w["t1_ms"], w["duration_s"]), (2000.0, 7000.0, 5.0))
        self.assertEqual((w["start_local"], w["end_local"]), ("2026-08-06T07:06:42+00:00", "2026-08-06T07:06:47+00:00"))      # 07:06:40 + 2 s and + 7 s

    def test_gaze_samples_and_fractions(self):
        # samples 2..6 are in the window: 5. Worn: all but sample 4: 4 of 5 = 0.8. Worn AND with a position (not sample 3): samples 2, 5, 6 = 3 of 5 = 0.6.
        self.assertEqual(self.eye["gaze_samples"], 5)
        self.assertAlmostEqual(self.eye["worn_fraction"], 0.8)
        self.assertAlmostEqual(self.eye["valid_fraction"], 0.6)

    def test_gaze_position_statistics_use_worn_finite_samples_and_n_minus_one(self):
        # valid samples 2, 5, 6: x = 300, 500, 700: mean 500, deviations -200, 0, 200, squares 40000 + 0 + 40000 = 80000, divided by n - 1 = 2 -> 40000, sd = 200.
        # y = 30, 50, 70: mean 50, squares 400 + 0 + 400 = 800, / 2 = 400, sd = 20. (Sample 4, not worn, has x = 999: it must not count.)
        g = self.eye["gaze_px"]
        self.assertAlmostEqual(g["mean_x"], 500.0)
        self.assertAlmostEqual(g["mean_y"], 50.0)
        self.assertAlmostEqual(g["sd_x"], 200.0)
        self.assertAlmostEqual(g["sd_y"], 20.0)

    def test_fixations_belong_to_the_window_by_their_start(self):
        # starts 2000 (the window start counts), 3000, 6999 are inside; 500 is before, 7000 (the window end does not count) and 9000 are after.
        # durations 200, 300, 700: mean 1200 / 3 = 400, median 300. Rate: 3 in 5 s = 3 / (5/60 minute) = 36 per minute.
        f = self.eye["fixations"]
        self.assertEqual(f["count"], 3)
        self.assertAlmostEqual(f["per_minute"], 36.0)
        self.assertAlmostEqual(f["mean_duration_ms"], 400.0)
        self.assertAlmostEqual(f["median_duration_ms"], 300.0)

    def test_saccades(self):
        # starts 2500 and 6500 are inside: amplitudes 2 and 4 (mean 3), peak velocities 200 and 400 (mean 300)
        s = self.eye["saccades"]
        self.assertEqual(s["count"], 2)
        self.assertAlmostEqual(s["mean_amplitude_deg"], 3.0)
        self.assertAlmostEqual(s["mean_peak_velocity_px_s"], 300.0)

    def test_blinks(self):
        # only the blink starting at 4000 is inside (the one at 7000 starts at the window end): 1 in 5 s = 12 per minute, 150 ms long
        b = self.eye["blinks"]
        self.assertEqual(b["count"], 1)
        self.assertAlmostEqual(b["per_minute"], 12.0)
        self.assertAlmostEqual(b["mean_duration_ms"], 150.0)

    def test_pupil_counts_finite_steps_while_the_glasses_are_worn(self):
        # steps in the window: 2400, 3400, 4400, 5400, 6400 (7400 is after). The nearest gaze sample is 2000, 3000, 4000, 5000, 6000: the one at 4000 is
        # not worn, so the step 4400 is out. Left: 3, 4, 6 (6400 is NaN) -> 13 / 3. Right: 2, 2, 4, 4 -> 12 / 4 = 3.
        self.assertAlmostEqual(self.eye["pupil_mm"]["left"], 13 / 3)
        self.assertAlmostEqual(self.eye["pupil_mm"]["right"], 3.0)

    def test_a_pupil_step_exactly_between_two_gaze_samples_takes_the_earlier_one(self):
        s = hand_session()
        s.neon.pupil = lambda: (arr("d", [4500.0]), arr("d", [7.0]), arr("d", [8.0]))          # between 4000 (not worn) and 5000 (worn)
        m = metrics.compute(s, *WIN_A)
        self.assertIsNone(m["eye"]["pupil_mm"]["left"])
        s.neon.pupil = lambda: (arr("d", [5500.0]), arr("d", [7.0]), arr("d", [8.0]))          # between 5000 and 6000, both worn
        self.assertEqual(metrics.compute(s, *WIN_A)["eye"]["pupil_mm"]["left"], 7.0)

    def test_rates_need_a_window_of_five_seconds(self):
        m = metrics.compute(hand_session(), 2000.0, 6999.0)                    # 4.999 s
        self.assertIsNone(m["eye"]["fixations"]["per_minute"])
        self.assertIsNone(m["eye"]["blinks"]["per_minute"])
        self.assertEqual(m["eye"]["fixations"]["count"], 2)                    # starts 2000 and 3000; 6999 is the end and does not count
        self.assertTrue(any("shorter than 5 seconds" in n for n in m["notes"]))
        self.assertAlmostEqual(metrics.compute(hand_session(), 2000.0, 7000.0)["eye"]["fixations"]["per_minute"], 36.0)

    def test_notes_say_when_the_glasses_were_off(self):
        # 1 of 5 samples is not worn: about 20 %
        self.assertTrue(any("not worn for about 20 %" in n for n in self.m["notes"]), self.m["notes"])

    def test_one_sample_has_a_mean_but_no_spread(self):
        m = metrics.compute(hand_session(), 5000.0, 5500.0)                    # only sample 5 (x = 500)
        self.assertEqual(m["eye"]["gaze_samples"], 1)
        self.assertEqual(m["eye"]["gaze_px"]["mean_x"], 500.0)
        self.assertIsNone(m["eye"]["gaze_px"]["sd_x"])

    def test_a_window_without_gaze_has_zero_counts_and_empty_numbers(self):
        m = metrics.compute(hand_session(), 20000.0, 30000.0)
        e = m["eye"]
        self.assertEqual((e["gaze_samples"], e["worn_fraction"], e["valid_fraction"]), (0, None, None))
        self.assertEqual((e["fixations"]["count"], e["fixations"]["per_minute"], e["fixations"]["mean_duration_ms"]), (0, 0.0, None))      # 0 per minute is a real answer
        self.assertEqual(e["gaze_px"], {"mean_x": None, "mean_y": None, "sd_x": None, "sd_y": None})
        self.assertEqual(e["pupil_mm"], {"left": None, "right": None})
        self.assertTrue(any("no gaze samples" in n for n in m["notes"]))

    def test_a_recording_with_no_gaze_at_all_still_answers(self):
        m = metrics.compute(make_session(), 0.0, 10000.0)
        contract.assert_ok(contract_metrics.check_metrics(m))
        self.assertEqual(m["eye"]["gaze_samples"], 0)
        self.assertEqual(m["signals"], [])
        self.assertTrue(any("no table of fixations" in n for n in m["notes"]))
        self.assertTrue(any("no pupil" in n for n in m["notes"]))
        self.assertIsNone(m["eye"]["fixations"]["per_minute"])              # not 0 per minute: the export has no table at all
        self.assertEqual(m["route"]["coverage_fraction"], None)


class SignalsAndNotes(unittest.TestCase):
    def test_a_step_track_is_weighted_by_the_overlap_of_each_step(self):
        # steps of 10 s with values 1..6 starting at 0, 10, ... 50 s. Window [15000, 42000): step 2 (10-20 s) overlaps 5000 ms, steps 3 and 4 10000 ms
        # each, step 5 (40-50 s) 2000 ms. Mean = (2*5000 + 3*10000 + 4*10000 + 5*2000) / 27000 = 90000 / 27000 = 3.3333; the steps cover the whole window.
        s = make_session(tracks=[track("hr", [0, 10000, 20000, 30000, 40000, 50000], [1, 2, 3, 4, 5, 6])])
        r = signal(metrics.compute(s, 15000.0, 42000.0), "hr")
        self.assertEqual(r["n"], 4)
        self.assertAlmostEqual(r["mean"], 90000 / 27000)
        self.assertAlmostEqual(r["coverage_fraction"], 1.0)
        self.assertEqual((r["min"], r["max"], r["first"], r["last"]), (2.0, 5.0, 2.0, 5.0))
        self.assertEqual((r["label"], r["unit"], r["group"]), ("hr", "bpm", "Group"))

    def test_missing_steps_do_not_count_and_lower_the_coverage(self):
        # window [0, 30000): step 1 = 1 (10000 ms), step 2 is empty, step 3 = 3 (10000 ms): mean (1*10000 + 3*10000) / 20000 = 2; they cover 20000 of 30000 = 2/3
        s = make_session(tracks=[track("a", [0, 10000, 20000], [1, NAN, 3])])
        r = signal(metrics.compute(s, 0.0, 30000.0), "a")
        self.assertEqual(r["n"], 2)
        self.assertAlmostEqual(r["mean"], 2.0)
        self.assertAlmostEqual(r["coverage_fraction"], 20000 / 30000)
        self.assertEqual((r["first"], r["last"]), (1.0, 3.0))

    def test_a_track_that_ends_early_covers_only_part_of_the_window(self):
        s = make_session(tracks=[track("a", [0, 10000, 20000], [1, 2, 3])])        # covers 0 .. 30 s
        r = signal(metrics.compute(s, 0.0, 60000.0), "a")
        self.assertAlmostEqual(r["coverage_fraction"], 0.5)
        self.assertAlmostEqual(r["mean"], 2.0)

    def test_a_step_that_started_before_the_window_counts_for_its_part(self):
        s = make_session(tracks=[track("a", [0, 10000], [4, 8])])
        r = signal(metrics.compute(s, 5000.0, 12000.0), "a")                      # 5000 ms of step 1 (value 4) and 2000 ms of step 2 (value 8)
        self.assertAlmostEqual(r["mean"], (4 * 5000 + 8 * 2000) / 7000)
        s = make_session(tracks=[track("a", [0, 10000], [4, 8])])
        edge = signal(metrics.compute(s, 10000.0, 12000.0), "a")                  # the step that ENDS at the window start (10000) is not inside
        self.assertEqual((edge["n"], edge["mean"]), (1, 8.0))

    def test_a_window_without_values_gives_n_zero_and_empty_numbers(self):
        s = make_session(tracks=[track("a", [0, 10000], [4, 8]), track("b", [1000 * i for i in range(5)], [1, 2, 3, 4, 5], kind="line")])
        m = metrics.compute(s, 40000.0, 50000.0)
        for tid in ("a", "b"):
            r = signal(m, tid)
            self.assertEqual((r["n"], r["coverage_fraction"], r["mean"], r["min"], r["max"], r["first"], r["last"]), (0, 0.0, None, None, None, None, None))

    def test_a_line_track_uses_the_samples_inside_the_window(self):
        # one sample per second, values 5, 6, NaN, 8, 9, 10, 11...: window [2000, 5000) holds t = 2000 (NaN), 3000 (8), 4000 (9): mean 8.5, first 8, last 9.
        # Typical gap 1000 ms (median of 1000, 1000): 2 values * 1000 / 3000 = 2/3 of the window.
        s = make_session(tracks=[track("v", [1000 * i for i in range(10)], [5, 6, NAN, 8, 9, 10, 11, 12, 13, 14], kind="line", source="phone GPS", unit="m/s")])
        r = signal(metrics.compute(s, 2000.0, 5000.0), "v")
        self.assertEqual((r["n"], r["min"], r["max"], r["first"], r["last"]), (2, 8.0, 9.0, 8.0, 9.0))
        self.assertAlmostEqual(r["mean"], 8.5)
        self.assertAlmostEqual(r["coverage_fraction"], 2 / 3)

    def test_the_line_coverage_notices_a_hole_between_samples(self):
        # samples at 0, 1, 2 s and 6, 7, 8 s (a 4 s hole): window [0, 9000): gaps 1000, 1000, 4000, 1000, 1000 -> median 1000; 6 values * 1000 / 9000 = 2/3
        s = make_session(tracks=[track("v", [0, 1000, 2000, 6000, 7000, 8000], [1, 1, 1, 1, 1, 1], kind="line")])
        self.assertAlmostEqual(signal(metrics.compute(s, 0.0, 9000.0), "v")["coverage_fraction"], 6 / 9)

    def test_one_sample_has_no_known_coverage(self):
        s = make_session(tracks=[track("v", [1000, 2000, 3000], [1, 2, 3], kind="line")])
        r = signal(metrics.compute(s, 1500.0, 2500.0), "v")
        self.assertEqual((r["n"], r["mean"], r["coverage_fraction"]), (1, 2.0, None))

    def test_a_window_shorter_than_a_step_gets_a_note_in_the_words_of_the_step(self):
        s = make_session(tracks=[track("hr", [0, 60000], [70, 80], dt=60000.0), track("t", [0, 10000], [1, 2], dt=10000.0)], duration_ms=120000.0)
        notes = metrics.compute(s, 5000.0, 9000.0)["notes"]
        self.assertTrue(any("One value per minute: in a stretch this short, the number of such a signal describes the whole minute" in n for n in notes), notes)
        self.assertTrue(any("One value per 10 seconds" in n for n in notes), notes)
        long_notes = metrics.compute(s, 0.0, 110000.0)["notes"]
        self.assertFalse(any("One value per" in n for n in long_notes), long_notes)

    def test_the_alignment_note_comes_with_the_slow_clocks_only(self):
        slow = make_session(tracks=[track("hr", [0, 60000], [70, 80], dt=60000.0, source="wristband")], duration_ms=120000.0)
        self.assertTrue(any("about a minute (inferred)" in n for n in metrics.compute(slow, 0.0, 60000.0)["notes"]))
        exact = make_session(tracks=[track("p", [0, 100], [3, 3], kind="line", source="eye tracker")], duration_ms=120000.0)
        self.assertFalse(any("inferred" in n for n in metrics.compute(exact, 0.0, 60000.0)["notes"]))

    def test_huge_values_become_null_with_a_note_instead_of_infinity(self):
        # 1.7e308 + 1.7e308 does not fit into a float: the mean cannot be written down
        s = make_session(tracks=[track("big", [0, 1000], [1.7e308, 1.7e308], kind="line")])
        m = metrics.compute(s, 0.0, 2000.0)
        r = signal(m, "big")
        self.assertIsNone(r["mean"])
        self.assertEqual((r["min"], r["max"], r["n"]), (1.7e308, 1.7e308, 2))
        self.assertTrue(any("too large" in n for n in m["notes"]))
        json.dumps(m, allow_nan=False)
        # gaze positions near the largest float32 value: sums are fine in double precision, so the answer is a number
        s = make_session(gz=gaze([0.0, 1000.0, 2000.0], [3.0e38, 3.0e38, 3.0e38], [1.0, 2.0, 3.0], [1, 1, 1]))
        g = metrics.compute(s, 0.0, 3000.0)["eye"]["gaze_px"]
        self.assertAlmostEqual(g["mean_x"] / 3.0e38, 1.0, places=6)
        self.assertAlmostEqual(g["sd_y"], 1.0)                                # y = 1, 2, 3: mean 2, squares 1 + 0 + 1 = 2, / 2 = 1, sd = 1


class RouteMetrics(unittest.TestCase):
    T = [10000.0 + 1000.0 * k for k in range(11)]                              # eleven fixes, 10 s to 20 s
    L = [0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11]                                    # latitude in units of 0.00001 degree: step 4 -> 5 is twice as long

    def check_window(self, route):
        # Window [12500, 17500): fixes at 13000 .. 17000 are inside = 5. The steps (fix k -> k + 1) it touches, and the part of each inside:
        #   12000 -> 13000: half (500 of 1000 ms) of 1 unit = 0.5; 13000 -> 14000: 1; 14000 -> 15000: 2 units; 15000 -> 16000: 1; 16000 -> 17000: 1;
        #   17000 -> 18000: half of 1 unit = 0.5.   Total 0.5 + 1 + 2 + 1 + 1 + 0.5 = 6 units; 1 unit = U = 1.11195 m. The steps cover the whole 5000 ms.
        #   Mean speed = 6U / 5 s; the fastest single step is the 2-unit one in 1 s = 2U m/s.
        m = metrics.compute(make_session(route=route), 12500.0, 17500.0)
        r = m["route"]
        self.assertEqual(r["fixes"], 5)
        self.assertAlmostEqual(r["coverage_fraction"], 1.0)
        self.assertAlmostEqual(r["distance_m"], 6 * U, places=9)
        self.assertAlmostEqual(r["mean_speed_ms"], 6 * U / 5, places=9)
        self.assertAlmostEqual(r["max_speed_ms"], 2 * U, places=9)
        self.assertGreaterEqual(r["max_speed_ms"], r["mean_speed_ms"])
        return m

    def test_distance_with_interpolated_window_edges(self):
        m = self.check_window(route_ms(self.T, self.L))
        self.assertFalse(any("GPS route covers only" in n for n in m["notes"]))

    def test_a_route_in_absolute_nanoseconds_gives_the_same_numbers(self):
        self.check_window(route_ns(self.T, self.L))

    def test_the_numbers_of_two_halves_add_up_to_the_numbers_of_the_whole(self):
        s = make_session(route=route_ms(self.T, self.L))
        whole = metrics.compute(s, 11000.0, 19000.0)["route"]
        a = metrics.compute(s, 11000.0, 14400.0)["route"]
        b = metrics.compute(s, 14400.0, 19000.0)["route"]
        self.assertAlmostEqual(a["distance_m"] + b["distance_m"], whole["distance_m"], places=9)
        self.assertEqual(a["fixes"] + b["fixes"], whole["fixes"])

    def test_the_distance_is_the_great_circle_distance(self):
        # one degree of longitude on the equator is R * pi / 180 = 6371008.8 * 0.017453292519943295 = 111195.08023353292 m; across the 180-degree line
        # the two points are only 0.0002 degree apart
        s = make_session(route=route_ms([0.0, 1000.0], [0, 0], lon=[1.0, 2.0]))                  # (not [0, 1]: a fix at exactly (0, 0) is no position)
        self.assertAlmostEqual(metrics.compute(s, 0.0, 1000.0)["route"]["distance_m"], 111195.08023353292, places=6)
        s = make_session(route=route_ms([0.0, 1000.0], [0, 0], lon=[179.9999, -179.9999]))      # synthetic-ok (a made-up pair of points either side of the 180-degree line)
        self.assertAlmostEqual(metrics.compute(s, 0.0, 1000.0)["route"]["distance_m"], 0.0002 * 111195.08023353292, places=6)
        # a step of 10 m north: 10 / R in radians
        s = make_session(route=route_ms([0.0, 1000.0], [0, 0.0], lon=[LON, LON]))
        s.route.lat[1] = math.degrees(10 / metrics.EARTH_RADIUS_M)
        self.assertAlmostEqual(metrics.compute(s, 0.0, 1000.0)["route"]["distance_m"], 10.0, places=9)

    def test_a_hole_of_five_seconds_is_not_counted_but_four_point_nine_nine_nine_is(self):
        # fixes at 0, 1000, 6000, 10999, 12000 ms and latitude 0, 1, 2, 3, 4 units. Steps: 0 -> 1000 counts (1 unit, 1000 ms); 1000 -> 6000 is 5000 ms
        # long = a hole; 6000 -> 10999 is 4999 ms: counts; 10999 -> 12000 counts (1001 ms). Distance 3 units; they cover 1000 + 4999 + 1001 = 7000 ms of the
        # 12000 ms; mean speed = 3U / 7 s; the fastest step is the first (U in 1 s; the others are slower: U / 4.999 s and U / 1.001 s).
        s = make_session(route=route_ms([0.0, 1000.0, 6000.0, 10999.0, 12000.0], [0, 1, 2, 3, 4]))
        m = metrics.compute(s, 0.0, 12000.0)
        r = m["route"]
        self.assertAlmostEqual(r["distance_m"], 3 * U, places=9)
        self.assertAlmostEqual(r["coverage_fraction"], 7000 / 12000)
        self.assertAlmostEqual(r["mean_speed_ms"], 3 * U / 7, places=9)
        self.assertAlmostEqual(r["max_speed_ms"], U, places=9)
        self.assertTrue(any("covers only about 58 %" in n for n in m["notes"]), m["notes"])

    def test_one_fix_has_no_distance_and_no_speed(self):
        r = metrics.compute(make_session(route=route_ms([5000.0], [0])), 0.0, 10000.0)["route"]
        self.assertEqual((r["fixes"], r["coverage_fraction"], r["distance_m"], r["mean_speed_ms"], r["max_speed_ms"]), (1, 0.0, None, None, None))

    def test_a_window_outside_the_route(self):
        s = make_session(route=route_ms(self.T, self.L))
        for w in ((0.0, 5000.0), (30000.0, 40000.0)):
            r = metrics.compute(s, *w)["route"]
            self.assertEqual((r["fixes"], r["coverage_fraction"], r["distance_m"]), (0, 0.0, None))

    def test_a_window_that_starts_before_the_route_covers_only_the_route_part(self):
        # window [5000, 15000): the route starts at 10000, so 5 s of the window have none; steps 10000 -> 15000 are 0, 1, 2 (4 -> 6)... units: L[0..5] -> 1+1+1+1+2 = 6
        s = make_session(route=route_ms(self.T, self.L))
        r = metrics.compute(s, 5000.0, 15000.0)["route"]
        self.assertAlmostEqual(r["coverage_fraction"], 0.5)
        self.assertAlmostEqual(r["distance_m"], 6 * U, places=9)
        self.assertEqual(r["fixes"], 5)

    def test_no_route_in_the_recording(self):
        m = metrics.compute(make_session(), 0.0, 10000.0)
        self.assertEqual(m["route"], {"fixes": 0, "coverage_fraction": None, "distance_m": None, "mean_speed_ms": None, "max_speed_ms": None})
        self.assertTrue(any("no phone GPS route" in n for n in m["notes"]))

    def test_a_fix_without_a_position_is_a_hole(self):
        s = make_session(route=route_ms([0.0, 1000.0, 2000.0, 3000.0], [0, 1, 2, 3]))
        s.route.lat[1] = NAN                                                       # steps 0 -> 1 and 1 -> 2 cannot be measured; 2 -> 3 can
        r = metrics.compute(s, 0.0, 3000.0)["route"]
        self.assertAlmostEqual(r["distance_m"], U, places=9)
        self.assertAlmostEqual(r["coverage_fraction"], 1 / 3)

    def test_the_session_s_effective_data_win_over_the_plain_ones(self):
        plain = route_ms(self.T, self.L)
        shifted = route_ms([t + 100000.0 for t in self.T], self.L)               # the user moved the phone clock 100 s later
        s = make_session(route=plain, tracks=[track("old", [0], [1])], walk=(0.0, 1.0),
                         effective_route=lambda: shifted, effective_tracks=lambda: [track("new", [0], [1])], effective_walk=lambda: (100000.0, 110000.0))
        s.neon.duration_ns = round(200000.0 * 1e6)
        self.assertEqual(metrics.compute(s, 112500.0, 117500.0)["route"]["fixes"], 5)
        self.assertEqual([x["id"] for x in metrics.compute(s, 0.0, 1000.0)["signals"]], ["new"])
        self.assertEqual(metrics.default_window(s), (100000.0, 110000.0))


class Windows(unittest.TestCase):
    def test_bad_windows_raise_a_plain_value_error(self):
        s = hand_session()
        for a, b in ((5000.0, 2000.0), (3000.0, 3000.0)):
            with self.assertRaisesRegex(ValueError, "end of the stretch must come after its start"):
                metrics.compute(s, a, b)
            with self.assertRaisesRegex(ValueError, "end of the stretch must come after its start"):
                metrics.gaze_density(s, a, b)
        for a, b in ((NAN, 1.0), (0.0, NAN), (0.0, math.inf), (-math.inf, 0.0), ("0", 1.0), (None, 1.0), (True, 5.0)):
            with self.assertRaisesRegex(ValueError, "must be numbers"):
                metrics.compute(s, a, b)

    def test_a_window_that_reaches_outside_the_recording_is_cut_and_says_so(self):
        s = hand_session()                                                       # 60 s long
        m = metrics.compute(s, 55000.0, 70000.0)
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"], m["window"]["duration_s"]), (55000.0, 60000.0, 5.0))
        self.assertTrue(any("reaches outside the recording" in n for n in m["notes"]))
        m = metrics.compute(s, -5000.0, 3000.0)
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), (0.0, 3000.0))
        self.assertEqual(m["eye"]["gaze_samples"], 3)                            # samples at 0, 1000, 2000

    def test_a_window_completely_outside_gives_zero_counts_and_a_note(self):
        s = hand_session(route=route_ms(RouteMetrics.T, RouteMetrics.L), tracks=[track("a", [0, 10000], [1, 2])])
        for a, b in ((70000.0, 80000.0), (-9000.0, -1.0)):
            m = metrics.compute(s, a, b)
            contract.assert_ok(contract_metrics.check_metrics(m))
            self.assertEqual(m["window"]["duration_s"], 0.0)
            self.assertEqual((m["eye"]["gaze_samples"], m["eye"]["fixations"]["count"], m["route"]["fixes"]), (0, 0, 0))
            self.assertEqual(signal(m, "a")["n"], 0)
            self.assertTrue(any("outside the recording" in n for n in m["notes"]), m["notes"])
            json.dumps(m, allow_nan=False)

    def test_the_point_window(self):
        self.assertEqual(metrics.segment_window(4000, None), (4000.0, 9000.0, True))
        self.assertEqual(metrics.segment_window(4000, 4000), (4000.0, 9000.0, True))        # a mark of zero length is a point too
        self.assertEqual(metrics.segment_window(4000, 3000), (4000.0, 9000.0, True))
        self.assertEqual(metrics.segment_window(4000, NAN), (4000.0, 9000.0, True))
        self.assertEqual(metrics.segment_window(4000, 4001), (4000.0, 4001.0, False))
        with self.assertRaises(ValueError):
            metrics.segment_window(NAN, 5)

    def test_the_default_window(self):
        self.assertEqual(metrics.default_window(make_session(walk=(5000.0, 15000.0))), (5000.0, 15000.0))
        self.assertEqual(metrics.default_window(make_session(walk=(-5000.0, 15000.0))), (0.0, 15000.0))        # the COUNTED walk: cut to the recording (it was uncut before round 3)
        self.assertEqual(metrics.default_window(make_session(walk=(50000.0, 90000.0))), (50000.0, 60000.0))
        self.assertEqual(metrics.default_window(make_session()), (0.0, 60000.0))
        self.assertEqual(metrics.default_window(make_session(walk=(70000.0, 80000.0))), (0.0, 60000.0))        # a walk outside the recording is no use
        self.assertEqual(metrics.default_window(make_session(walk=(9.0, 9.0))), (0.0, 60000.0))

    def test_the_answer_is_always_valid_json_with_no_nan(self):
        s = hand_session(route=route_ms(RouteMetrics.T, RouteMetrics.L), tracks=[track("a", [0, 10000], [1, NAN]), track("b", [0, 1000], [NAN, NAN], kind="line")])
        for w in ((0.0, 60000.0), (2000.0, 7000.0), (5000.0, 5001.0), (59000.0, 99000.0)):
            m = metrics.compute(s, *w)
            contract.assert_ok(contract_metrics.check_metrics(m))
            json.dumps(m, allow_nan=False)

    def test_many_threads_get_the_same_answers(self):
        s = hand_session(route=route_ms(RouteMetrics.T, RouteMetrics.L), tracks=[track("a", [0, 10000, 20000], [1, 2, 3])])
        windows = [(1000.0 * i, 1000.0 * i + 4000.0 + i) for i in range(30)]
        expected = [metrics.compute(s, *w) for w in windows]
        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(lambda w: metrics.compute(s, *w), windows * 4))
        self.assertEqual(got, expected * 4)


class GazeMap(unittest.TestCase):
    # 1600 x 1200 picture, 4 x 4 cells of 400 x 300 pixels; samples (t, x, y, worn):
    #   0: (100, 100) cell column 0 row 0         1000: (500, 100) column 1 row 0          2000: (1599.5, 1199.5) column 3 row 3
    #   3000: (1600, 100) outside (x = width)     4000: (-1, 5) outside                    5000: no position: not counted anywhere
    #   6000: not worn                            7000: (100, 100) column 0 row 0          8000: (1000, 899) column 2 row 2
    #   9000: (399, 299) column 0 row 0
    SAMPLES = dict(t=[1000.0 * i for i in range(10)], x=[100, 500, 1599.5, 1600, -1, NAN, 300, 100, 1000, 399], y=[100, 100, 1199.5, 100, 5, NAN, 300, 100, 899, 299],
                   worn=[1, 1, 1, 1, 1, 1, 0, 1, 1, 1])

    def test_the_counts_land_in_the_right_cells(self):
        s = make_session(gz=gaze(**self.SAMPLES))
        d = metrics.gaze_density(s, 0.0, 10000.0, (4, 4))
        contract.assert_ok(contract_metrics.check_gazemap(d))
        expected = [[3, 1, 0, 0], [0, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        self.assertEqual(d["counts"], expected)
        self.assertEqual((d["n"], d["max"], d["bins"], d["width_px"], d["height_px"]), (6, 3, [4, 4], 1600, 1200))
        self.assertIn("Based on 6 gaze samples", d["note"])
        self.assertIn("2 further samples fell outside the camera picture", d["note"])

    def test_the_window_picks_the_samples(self):
        s = make_session(gz=gaze(**self.SAMPLES))
        d = metrics.gaze_density(s, 1000.0, 3000.0, (4, 4))                    # samples 1 and 2
        self.assertEqual(d["n"], 2)
        self.assertEqual((d["counts"][0][1], d["counts"][3][3]), (1, 1))

    def test_a_window_without_samples_or_usable_samples(self):
        s = make_session(gz=gaze(**self.SAMPLES))
        d = metrics.gaze_density(s, 20000.0, 30000.0, (8, 6))
        self.assertEqual((d["n"], d["max"], sum(map(sum, d["counts"])), len(d["counts"]), len(d["counts"][0])), (0, 0, 0, 6, 8))
        self.assertIn("no gaze samples", d["note"])
        d = metrics.gaze_density(s, 5000.0, 6001.0, (4, 4))                     # a sample without position and a sample that is not worn
        self.assertEqual(d["n"], 0)
        self.assertIn("could be placed", d["note"])
        d = metrics.gaze_density(s, 70000.0, 80000.0, (4, 4))
        self.assertIn("outside the recording", d["note"])
        contract.assert_ok(contract_metrics.check_gazemap(d))

    def test_the_grid_is_checked(self):
        s = make_session(gz=gaze(**self.SAMPLES))
        for bad in ((3, 4), (4, 129), (0, 0), (4.0, 4), "32x24", (32,), None, (True, 4)):
            with self.assertRaisesRegex(ValueError, "between 4 and 128"):
                metrics.gaze_density(s, 0.0, 10000.0, bad)
        self.assertEqual(metrics.gaze_density(s, 0.0, 10000.0, (4, 128))["bins"], [4, 128])
        self.assertEqual(metrics.gaze_density(s, 0.0, 10000.0, [128, 4])["bins"], [128, 4])

    def test_every_sample_is_in_exactly_one_cell_whatever_the_grid(self):
        n = 5000
        t = [5.0 * i for i in range(n)]
        x = [(i * 37) % 1600 + 0.25 for i in range(n)]
        y = [(i * 91) % 1200 + 0.75 for i in range(n)]
        s = make_session(gz=gaze(t, x, y, [1] * n), duration_ms=30000.0)
        for bins in ((4, 4), (7, 5), (32, 24), (128, 128)):
            d = metrics.gaze_density(s, 0.0, 30000.0, bins)
            self.assertEqual(d["n"], n)
            self.assertEqual(sum(map(sum, d["counts"])), n)
            contract.assert_ok(contract_metrics.check_gazemap(d))

    def test_fixation_dots_belong_to_the_window_and_skip_missing_positions(self):
        s = make_session(gz=gaze(**self.SAMPLES), fix=intervals("fixations", [1000, 2000, 3000, 4000], [100, 200, 300, 400], x_px=[10, 20, NAN, 40], y_px=[1, 2, 3, 4]))
        d = metrics.gaze_density(s, 0.0, 3500.0, (4, 4))
        self.assertEqual(d["fixations"], [{"x": 10.0, "y": 1.0, "duration_ms": 100.0}, {"x": 20.0, "y": 2.0, "duration_ms": 200.0}])

    def test_more_than_1500_fixations_are_thinned_evenly(self):
        # 3000 fixations in the window: dot j is fixation (j * 3000) // 1500 = 2j, so x = 0, 2, 4 ... 2998
        n = 3000
        s = make_session(gz=gaze([0.0], [1], [1], [1]), duration_ms=1e6,
                         fix=intervals("fixations", [100.0 * i for i in range(n)], [50.0] * n, x_px=[float(i) for i in range(n)], y_px=[1.0] * n))
        d = metrics.gaze_density(s, 0.0, 1e6, (4, 4))
        self.assertEqual(len(d["fixations"]), metrics.MAX_FIXATION_DOTS)
        self.assertEqual([dot["x"] for dot in d["fixations"]], [float(2 * j) for j in range(1500)])
        contract.assert_ok(contract_metrics.check_gazemap(d))
        exactly = make_session(gz=gaze([0.0], [1], [1], [1]), duration_ms=1e6,
                               fix=intervals("fixations", [100.0 * i for i in range(1500)], [50.0] * 1500, x_px=[float(i) for i in range(1500)], y_px=[1.0] * 1500))
        self.assertEqual(len(metrics.gaze_density(exactly, 0.0, 1e6, (4, 4))["fixations"]), 1500)


# ---------------------------------------------------------------------------------------------------------------------------------
# synthetic recordings (the generator's own arrays are the independent truth)
# ---------------------------------------------------------------------------------------------------------------------------------
def haversine(lat1, lon1, lat2, lon2):
    """The test's own great-circle distance (written independently of gazewake.metrics)."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371008.8 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        cls.db = synthetic.build_urban_heat_db(d / "u.sqlite", export=cls.exp)
        cls.gpx = d / "w.gpx"
        cls.gpx.write_bytes(synthetic.build_gpx(start_ns=cls.exp["start_ns"] + 30 * synthetic.NS - cls.exp["start_ns"] % synthetic.NS, seconds=60))
        cls.session = Session.open(str(d / "a.zip"), db_path=str(d / "u.sqlite"), tz="Europe/Vienna")
        cls.gpx_session = Session.open(str(d / "a.zip"), gpx_path=str(cls.gpx), tz="Europe/Vienna")
        cls.bare = Session.open(str(d / "a.zip"), tz="Europe/Vienna")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ms(self, ns):
        return (ns - self.exp["start_ns"]) / 1e6

    def truth_events(self, kind, t0, t1):
        return [e for e in self.exp[kind] if t0 <= self.ms(e["start_ns"]) < t1]

    def test_the_whole_recording_matches_what_the_generator_wrote(self):
        e = self.exp
        m = metrics.compute(self.session, 0.0, e["duration_ns"] / 1e6)
        contract.assert_ok(contract_metrics.check_metrics(m))
        eye = m["eye"]
        self.assertEqual(eye["gaze_samples"], e["n_gaze"])
        self.assertAlmostEqual(eye["worn_fraction"], sum(e["gaze_worn"]) / e["n_gaze"])
        usable = [i for i in range(e["n_gaze"]) if e["gaze_worn"][i] and not e["gaze_blink"][i] and e["gaze_x"][i] is not None]     # (a blink keeps a position in the export)
        self.assertTrue(any(e["gaze_worn"][i] and e["gaze_blink"][i] for i in range(e["n_gaze"])), "the generator makes blinks")
        self.assertAlmostEqual(eye["valid_fraction"], len(usable) / e["n_gaze"])
        xs = [e["gaze_x"][i] for i in usable]
        self.assertAlmostEqual(eye["gaze_px"]["mean_x"], statistics.fmean(xs), delta=0.01)
        self.assertAlmostEqual(eye["gaze_px"]["sd_x"], statistics.stdev(xs), delta=0.01)          # statistics.stdev divides by n - 1 as well
        self.assertEqual(eye["fixations"]["count"], len(e["fixations"]))
        self.assertAlmostEqual(eye["fixations"]["mean_duration_ms"], statistics.fmean(f["duration_ms"] for f in e["fixations"]), places=6)
        self.assertAlmostEqual(eye["fixations"]["median_duration_ms"], statistics.median(f["duration_ms"] for f in e["fixations"]), places=6)
        self.assertEqual(eye["saccades"]["count"], len(e["saccades"]))
        self.assertAlmostEqual(eye["saccades"]["mean_amplitude_deg"], statistics.fmean(s["amplitude_deg"] for s in e["saccades"]), places=6)
        self.assertAlmostEqual(eye["saccades"]["mean_peak_velocity_px_s"], statistics.fmean(s["peak_velocity_px_s"] for s in e["saccades"]), places=3)
        self.assertEqual(eye["blinks"]["count"], len(e["blinks"]))
        self.assertAlmostEqual(eye["blinks"]["per_minute"], len(e["blinks"]) / (e["duration_ns"] / 6e10))

    def test_a_window_inside_the_recording_counts_the_events_that_start_in_it(self):
        t0, t1 = 20000.0, 47000.0
        m = metrics.compute(self.session, t0, t1)
        eye = m["eye"]
        inside = [i for i, ns in enumerate(self.exp["gaze_ns"]) if t0 <= self.ms(ns) < t1]
        self.assertEqual(eye["gaze_samples"], len(inside))
        for kind, key in (("fixations", "fixations"), ("saccades", "saccades"), ("blinks", "blinks")):
            self.assertEqual(eye[key]["count"], len(self.truth_events(kind, t0, t1)), kind)
        durations = [f["duration_ms"] for f in self.truth_events("fixations", t0, t1)]
        self.assertAlmostEqual(eye["fixations"]["mean_duration_ms"], statistics.fmean(durations), places=6)
        # the pupil comes in 0.1 s steps, so it is compared with the plain mean of the samples, not exactly
        p = self.exp["pupil"]
        left = [p["left"][i] for i in inside if self.exp["gaze_worn"][i] and p["left"][i] is not None]
        self.assertAlmostEqual(eye["pupil_mm"]["left"], statistics.fmean(left), delta=0.02)

    def test_the_part_of_the_recording_where_the_glasses_were_off(self):
        e = self.exp
        off = [i for i, w in enumerate(e["gaze_worn"]) if not w]
        self.assertTrue(off, "the generator switches the glasses off for a second")
        t0, t1 = self.ms(e["gaze_ns"][off[0]]) - 1000.0, self.ms(e["gaze_ns"][off[-1]]) + 1000.0
        m = metrics.compute(self.session, t0, t1)
        self.assertLess(m["eye"]["worn_fraction"], 1.0)
        self.assertTrue(any("not worn" in n for n in m["notes"]))

    def test_the_route_of_the_walk_matches_an_independent_sum(self):
        s = self.session
        w0, w1 = s.walk
        m = metrics.compute(s, w0, w1)
        rows = self.db["route"]
        expected = covered = 0.0
        for a, b in zip(rows, rows[1:]):
            step = (b["t_ns"] - a["t_ns"]) / 1e6
            if step < 5000.0:                                                      # the generator leaves a hole of 6 s in the walk
                expected += haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                covered += step
        self.assertLess(covered, w1 - w0)
        r = m["route"]
        self.assertAlmostEqual(r["distance_m"], expected, places=6)
        self.assertAlmostEqual(r["coverage_fraction"], covered / (w1 - w0), places=9)
        self.assertAlmostEqual(r["mean_speed_ms"], expected / (covered / 1000.0), places=6)
        self.assertEqual(r["fixes"], len(rows) - 1)                               # the last fix lies exactly at the window end, and the end does not count
        self.assertTrue(any("GPS route covers only" in n for n in m["notes"]))

    def test_a_route_from_a_gpx_file_works_the_same_way(self):
        s = self.gpx_session
        self.assertIsNotNone(s.route)
        w0, w1 = s.walk
        pts = synthetic.gpx_points(start_ns=s.route.t_ns[0], seconds=60)
        expected = sum(haversine(a["lat"], a["lon"], b["lat"], b["lon"]) for a, b in zip(pts, pts[1:]))
        r = metrics.compute(s, w0, w1)["route"]
        self.assertAlmostEqual(r["distance_m"], expected, delta=0.01)                 # the file keeps seven decimals of the positions
        self.assertAlmostEqual(r["coverage_fraction"], 1.0)

    def test_a_step_signal_matches_an_independent_weighted_mean(self):
        s = self.session
        t0, t1 = 70000.0, 130000.0 - 30000.0
        col = "emp_skin_temp_c"
        values = self.db["values"][col]
        total = weighted = 0.0
        for ns, v in zip(self.db["minute_ns"], values):
            a = self.ms(ns)
            overlap = min(a + 60000.0, t1) - max(a, t0)
            if overlap > 0 and v is not None:
                total += overlap
                weighted += overlap * v
        r = signal(metrics.compute(s, t0, t1), col)
        self.assertGreater(total, 0)
        self.assertAlmostEqual(r["mean"], weighted / total, places=9)
        self.assertAlmostEqual(r["coverage_fraction"], total / (t1 - t0), places=9)

    def test_every_track_of_the_session_has_a_row_in_order_except_the_pupil_lines(self):
        m = metrics.compute(self.session, 0.0, 60000.0)
        ids = [t.id for t in self.session.tracks]
        self.assertIn("gaze_pupil_left_mm", ids)                                                  # the viewer has the pupil lines ...
        self.assertEqual([x["id"] for x in m["signals"]], [i for i in ids if not i.startswith("gaze_pupil_")])      # ... the table of numbers has them in eye.pupil_mm
        self.assertIn("gps_speed_1hz", [x["id"] for x in m["signals"]])
        self.assertIn("neon_pupil_left_mm", [x["id"] for x in m["signals"]])                      # (the per-minute database columns of the eye tracker stay)

    def test_a_recording_without_database_or_route(self):
        m = metrics.compute(self.bare, *metrics.default_window(self.bare))
        contract.assert_ok(contract_metrics.check_metrics(m))
        self.assertEqual(m["window"]["t0_ms"], 0.0)
        self.assertEqual(m["route"]["fixes"], 0)
        self.assertTrue(any("no phone GPS route" in n for n in m["notes"]))

    def test_local_times_carry_the_offset_of_the_time_zone(self):
        m = metrics.compute(self.session, 0.0, 10000.0)
        self.assertRegex(m["window"]["start_local"], r"^2026-08-06T09:06:40\.123\+02:00$")          # 07:06:40 UTC is 09:06:40 in Vienna in summer

    def test_gaze_density_of_a_synthetic_recording(self):
        d = metrics.gaze_density(self.session, 0.0, 60000.0)
        contract.assert_ok(contract_metrics.check_gazemap(d))
        usable = sum(1 for i in range(self.exp["n_gaze"]) if self.exp["gaze_worn"][i] and not self.exp["gaze_blink"][i] and self.exp["gaze_x"][i] is not None
                     and self.ms(self.exp["gaze_ns"][i]) < 60000.0)
        self.assertEqual(d["n"], usable)
        self.assertEqual(d["samples_total"], sum(1 for ns in self.exp["gaze_ns"] if self.ms(ns) < 60000.0))
        self.assertEqual(len(d["fixations"]), len(self.truth_events("fixations", 0.0, 60000.0)))
        self.assertEqual((d["width_px"], d["height_px"]), (1600, 1200))


# ---------------------------------------------------------------------------------------------------------------------------------
# the routes, through a real server
# ---------------------------------------------------------------------------------------------------------------------------------
class MetricsEnv(Env):
    """The test server of tests/test_routes.py, but its recordings are real Sessions of a synthetic export: the first has the database (and so a
    walk), the second has neither."""

    def __init__(self, zip_path, db_path, **kw):
        self._zip, self._db = zip_path, db_path
        super().__init__(**kw)

    def factory(self, entry):
        with self.lock:
            self.opens.append(entry.rid)
        first = entry.rid == self.entries[0].rid
        return Session.open(self._zip, db_path=self._db if first else None, tz="Europe/Vienna", label=entry.label, rid=entry.rid)


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()
        cls.api = importlib.import_module("gazewake.api_metrics")
        importlib.reload(cls.api)                                  # registers the routes in this snapshot (a second copy, if features.py has loaded them, is harmless)
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        cls.db = synthetic.build_urban_heat_db(d / "u.sqlite", export=cls.exp)
        cls.env = MetricsEnv(str(d / "a.zip"), str(d / "u.sqlite"), n=2)
        cls.rid, cls.bare_rid = cls.env.entries[0].rid, cls.env.entries[1].rid
        cls.session = cls.env.srv.registry.session(cls.rid)
        cls.bare = cls.env.srv.registry.session(cls.bare_rid)

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.tmp.cleanup()
        routes.FEATURES.discard("metrics")
        cls.snapshot.__exit__(None, None, None)

    def get(self, what, rid=None, **kw):
        return self.env.get(f"api/rec/{rid or self.rid}/{what}", **kw)

    def test_the_feature_is_announced(self):
        self.assertIn("metrics", self.env.get(f"api/rec/{self.rid}/session").json()["features"])

    def test_default_stretch_is_the_walk(self):
        r = self.get("metrics")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "application/json"))
        m = r.json()
        contract.assert_ok(contract_metrics.check_metrics(m))
        w0, w1 = self.session.walk
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), (w0, w1))
        self.assertEqual(m, json.loads(json.dumps(metrics.compute(self.session, w0, w1))))

    def test_without_a_walk_the_default_is_the_whole_recording(self):
        m = self.get("metrics", self.bare_rid).json()
        self.assertEqual(m["window"]["t0_ms"], 0.0)
        self.assertAlmostEqual(m["window"]["t1_ms"], self.exp["duration_ns"] / 1e6)

    def test_t0_and_t1_choose_the_stretch(self):
        m = self.get("metrics?t0=20000&t1=47000.5").json()
        contract.assert_ok(contract_metrics.check_metrics(m))
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), (20000.0, 47000.5))
        self.assertEqual(m, json.loads(json.dumps(metrics.compute(self.session, 20000.0, 47000.5))))
        only_start = self.get("metrics?t0=30000").json()
        self.assertEqual((only_start["window"]["t0_ms"], only_start["window"]["t1_ms"]), (30000.0, self.session.walk[1]))
        only_end = self.get("metrics?t1=40000").json()
        self.assertEqual((only_end["window"]["t0_ms"], only_end["window"]["t1_ms"]), (self.session.walk[0], 40000.0))

    def test_a_stretch_outside_the_recording_is_answered_not_refused(self):
        m = self.get("metrics?t0=900000&t1=950000").json()
        contract.assert_ok(contract_metrics.check_metrics(m))
        self.assertEqual(m["eye"]["gaze_samples"], 0)

    def test_bad_stretches_are_refused_with_a_plain_sentence(self):
        for q, text in (("t0=5000&t1=5000", "must come after"), ("t0=9000&t1=1000", "must come after"), ("t0=abc", "must be a number"), ("t1=nan", "must be a number"),
                        ("t0=inf", "must be a number"), ("t0=1e30", "must be a number"), ("t1=-1e30", "must be a number")):
            r = self.get("metrics?" + q)
            self.assertEqual(r.status, 400, q)
            self.assertIn(text, r.json()["error"], q)
            self.assertNotIn("Traceback", r.json()["error"])

    def test_head_unknown_recordings_and_other_methods(self):
        self.assertEqual(self.env.request("HEAD", f"api/rec/{self.rid}/metrics").status, 200)
        self.assertEqual(self.get("metrics", "0123456789abcdef").status, 404)      # synthetic-ok (a made-up recording id that the server does not know)
        self.assertEqual(self.get("metrics", host="evil.example").status, 403)
        r = self.env.request("PUT", f"api/rec/{self.rid}/metrics", body="{}", headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 405)

    def test_nothing_that_identifies_the_recording_is_sent(self):
        for what in ("metrics", "gazemap", "export/segments.csv"):
            body = self.get(what).body
            for secret in self.exp["secrets"] + [self.exp["path"], Path(self.exp["path"]).name]:
                self.assertNotIn(str(secret).encode(), body, (what, secret))

    def test_gazemap_defaults_and_grids(self):
        d = self.get("gazemap").json()
        contract.assert_ok(contract_metrics.check_gazemap(d))
        self.assertEqual(d["bins"], [32, 24])
        w0, w1 = self.session.walk
        self.assertEqual(d, json.loads(json.dumps(metrics.gaze_density(self.session, w0, w1, (32, 24)))))
        d = self.get("gazemap?t0=10000&t1=30000&bins=8x6").json()
        contract.assert_ok(contract_metrics.check_gazemap(d))
        self.assertEqual((d["bins"], len(d["counts"]), len(d["counts"][0])), ([8, 6], 6, 8))
        self.assertEqual(self.get("gazemap?bins=128X4").json()["bins"], [128, 4])

    def test_bad_grids_are_refused(self):
        for q in ("bins=3x24", "bins=32x129", "bins=0x0", "bins=32", "bins=axb", "bins=32x24x1", "bins=-4x8", "bins=4.5x8", "bins=1000x8", "bins=%EF%BC%94x8"):
            r = self.get("gazemap?" + q)
            self.assertEqual(r.status, 400, q)
            self.assertIn("32x24", r.json()["error"])
        self.assertEqual(self.get("gazemap?t0=5&t1=4").status, 400)
        self.assertEqual(self.get("gazemap?bins=").status, 200)                    # an empty value means "the default"

    # ---- segments.csv
    def annotate(self, items):
        r = self.env.put_annotations(None, items, rid=self.rid)
        self.assertEqual(r.status, 200, r.body)

    def table(self, rid=None):
        r = self.get("export/segments.csv", rid)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers["content-type"], "text/csv; charset=utf-8")
        self.assertEqual(r.headers["content-disposition"], 'attachment; filename="gazewake_segments.csv"')
        rows = list(csv.reader(io.StringIO(r.body.decode("utf-8-sig"), newline="")))
        return r, rows, [dict(zip(rows[0], row)) for row in rows[1:]]

    def test_the_table_without_annotations_has_the_recording_and_the_walk(self):
        self.annotate([])
        r, rows, recs = self.table()
        contract.assert_ok(contract_metrics.check_segments_csv(r.body, [t.id for t in metrics.signal_tracks(self.session)]))
        self.assertEqual([x["segment_id"] for x in recs], ["recording", "walk"])
        self.assertEqual([x["segment"] for x in recs], ["Whole recording", "The walk"])
        whole, walk = recs
        self.assertEqual(whole["start_video_s"], "0.000")
        self.assertEqual(int(whole["gaze_samples"]), self.exp["n_gaze"])
        self.assertEqual(whole["start_local"], "2026-08-06T09:06:40.123+02:00")
        w0, w1 = self.session.walk
        self.assertEqual(walk["start_video_s"], f"{w0 / 1000:.3f}")
        m = metrics.compute(self.session, w0, w1)
        self.assertEqual(int(walk["fixation_count"]), m["eye"]["fixations"]["count"])
        self.assertAlmostEqual(float(walk["route_distance_m"]), m["route"]["distance_m"], places=5)
        self.assertAlmostEqual(float(walk["emp_hr_bpm_mean"]), signal(m, "emp_hr_bpm")["mean"], places=5)
        self.assertEqual(walk["window_note"], "")

    def test_the_table_has_one_row_per_annotation_with_the_five_second_rule(self):
        self.annotate([
            {"id": "a1", "lane": "Annotation", "label": "crosses a square", "t0_ms": 20000.0, "t1_ms": 26000.0, "note": "made up"},
            {"id": "a2", "lane": "Annotation", "label": "looks at a thermometer", "t0_ms": 41000.0, "t1_ms": None, "note": ""},
            {"id": "a3", "lane": "Annotation", "label": "zero length", "t0_ms": 10000.0, "t1_ms": 10000.0, "note": ""},
            {"id": "a4", "lane": "Annotation", "label": "", "t0_ms": 110000.0, "t1_ms": 130000.0, "note": ""},
            {"id": "a5", "lane": "Annotation", "label": "after the end", "t0_ms": 500000.0, "t1_ms": 520000.0, "note": ""},
        ])
        r, rows, recs = self.table()
        contract.assert_ok(contract_metrics.check_segments_csv(r.body, [t.id for t in metrics.signal_tracks(self.session)]))
        self.assertEqual([x["segment_id"] for x in recs], ["recording", "walk", "annotation:a3", "annotation:a1", "annotation:a2", "annotation:a4", "annotation:a5"])
        by = {x["segment_id"]: x for x in recs}
        a1, a2, a3, a4, a5 = (by[f"annotation:a{i}"] for i in range(1, 6))
        self.assertEqual((a1["segment"], a1["kind"], a1["lane"], a1["note"], a1["window_note"]), ("crosses a square", "annotation", "Annotation", "made up", ""))
        self.assertEqual((a1["start_video_s"], a1["end_video_s"], a1["duration_s"]), ("20.000", "26.000", "6"))
        for point in (a2, a3):
            self.assertEqual(point["window_note"], "A mark without an end: the 5 seconds after it are used.")
            self.assertEqual(float(point["end_video_s"]) - float(point["start_video_s"]), 5.0)
            self.assertEqual(point["duration_s"], "5")
        self.assertEqual((a2["start_video_s"], a2["end_video_s"]), ("41.000", "46.000"))
        expected = metrics.compute(self.session, 20000.0, 26000.0)
        self.assertEqual(int(a1["gaze_samples"]), expected["eye"]["gaze_samples"])
        self.assertEqual(int(a1["fixation_count"]), expected["eye"]["fixations"]["count"])
        self.assertEqual(a4["segment"], "(no label)")
        self.assertIn("reaches outside the recording", a4["window_note"])
        self.assertEqual(a4["end_video_s"], f"{self.exp['duration_ns'] / 1e6 / 1000:.3f}")
        self.assertIn("lies outside the recording", a5["window_note"])
        self.assertEqual((a5["duration_s"], a5["gaze_samples"], a5["fixation_count"]), ("0", "0", "0"))
        self.annotate([])

    def test_text_cells_are_guarded_against_formulas_but_numbers_are_not(self):
        self.annotate([{"id": "=1+1", "lane": "+lane", "label": "=HYPERLINK(\"http://x\")", "t0_ms": -5000.0, "t1_ms": 3000.0, "note": "@note"},
                       {"id": "a2", "lane": "Annotation", "label": "-minus", "t0_ms": 1000.0, "t1_ms": 2000.0, "note": "\tTab"}])
        r, rows, recs = self.table()
        by = {x["segment_id"]: x for x in recs}
        formula = by["annotation:=1+1"]
        self.assertTrue(formula["segment"].startswith("'=HYPERLINK"), formula["segment"])
        self.assertEqual((formula["lane"], formula["note"]), ("'+lane", "'@note"))
        self.assertEqual(by["annotation:a2"]["segment"], "'-minus")
        self.assertEqual(by["annotation:a2"]["note"], "'\tTab")
        # the id cell starts with "annotation:", so it needs no apostrophe; the label, the lane and the note do
        self.assertEqual(formula["start_video_s"], "0.000")                    # -5 s is cut to the recording: a number that starts with 0, never an apostrophe
        for x in recs:
            for col, cell in x.items():
                if col not in ("segment_id", "segment", "lane", "note", "window_note", "kind", "start_local", "end_local"):
                    self.assertFalse(cell.startswith("'"), (col, cell))
        self.annotate([])

    def test_a_number_below_zero_stays_a_plain_number(self):
        self.assertEqual(self.api._number(-2.5), "-2.5")
        self.assertEqual(self.api._cell("-2.5"), "'-2.5")                           # the same text would be guarded: that is why numbers never go through _cell

    def test_number_formatting(self):
        n = self.api._number
        self.assertEqual([n(None), n(0), n(7), n(36.0), n(0.1234567), n(-0.0000001), n(1e-7), n(12345678.9), n(2.50), n(-0.0), n(1e20)],
                         ["", "0", "7", "36", "0.123457", "0", "0", "12345678.9", "2.5", "0", "100000000000000000000"])

    def test_without_a_walk_the_walk_row_is_blank_and_says_why(self):
        r, rows, recs = self.table(self.bare_rid)
        contract.assert_ok(contract_metrics.check_segments_csv(r.body, [t.id for t in metrics.signal_tracks(self.bare)]))
        walk = recs[1]
        self.assertEqual(walk["segment_id"], "walk")
        self.assertIn("has no walk", walk["window_note"])
        self.assertTrue(all(v == "" for k, v in walk.items() if k not in ("segment_id", "segment", "kind", "window_note")), walk)
        self.assertEqual(int(recs[0]["gaze_samples"]), self.exp["n_gaze"])
        self.assertEqual(recs[0]["route_distance_m"], "")

    def test_the_header_is_the_same_for_every_row_and_the_file_is_excel_friendly(self):
        r, rows, recs = self.table()
        self.assertTrue(r.body.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", r.body.replace(b"\r\n", b""))
        self.assertEqual({len(row) for row in rows}, {len(rows[0])})
        shown = metrics.signal_tracks(self.session)
        self.assertEqual(len(rows[0]), 11 + 24 + 6 * len(shown))
        self.assertEqual(len(shown), len(self.session.tracks) - 2)                            # (the two pupil lines of the eye tracker have no columns)
        self.assertFalse(any(name.startswith("gaze_pupil_") for name in rows[0]))
        self.assertEqual(rows[0][11:14], ["gaze_samples", "worn_fraction", "valid_fraction"])
        self.assertEqual(rows[0][-6:], [f"{shown[-1].id}_{s}" for s in ("mean", "min", "max", "first", "last", "coverage")])

    def test_many_annotations_do_not_take_long(self):
        items = [{"id": f"n{i}", "lane": "Annotation", "label": f"mark {i}", "t0_ms": 500.0 * i, "t1_ms": 500.0 * i + 4000.0, "note": ""} for i in range(200)]
        self.annotate(items)
        started = time.perf_counter()
        r, rows, recs = self.table()
        took = time.perf_counter() - started
        self.assertEqual(len(recs), 202)
        self.assertLess(took, 20.0)
        self.annotate([])


# ---------------------------------------------------------------------------------------------------------------------------------
# the page's texts and constants stay in step with this code
# ---------------------------------------------------------------------------------------------------------------------------------
class PageAgreement(unittest.TestCase):
    def test_the_how_computed_sentences_are_the_same_in_the_page(self):
        text = (JS_DIR / "segments.js").read_text(encoding="utf-8")
        found = re.search(r"export const HOW = (\{.*?\n\});", text, re.S)
        self.assertIsNotNone(found, "js/segments.js must export HOW as a plain object of double-quoted strings")
        self.assertEqual(json.loads(found.group(1)), metrics.HOW_COMPUTED)

    def test_the_five_second_window_of_a_point_is_the_same_in_the_page(self):
        text = (JS_DIR / "segments.js").read_text(encoding="utf-8")
        found = re.search(r"export const POINT_WINDOW_MS = (\d+);", text)
        self.assertIsNotNone(found)
        self.assertEqual(float(found.group(1)), metrics.POINT_WINDOW_MS)

    def test_the_point_note_is_the_same_in_the_page(self):
        text = (JS_DIR / "segments.js").read_text(encoding="utf-8")
        found = re.search(r'export const POINT_NOTE = "([^"]+)";', text)
        self.assertIsNotNone(found)
        self.assertEqual(found.group(1), importlib.import_module("gazewake.api_metrics").POINT_NOTE)


# ---------------------------------------------------------------------------------------------------------------------------------
# speed
# ---------------------------------------------------------------------------------------------------------------------------------
class Speed(unittest.TestCase):
    def test_a_five_minute_window_of_a_two_hour_recording_is_quick(self):
        hours2 = 7200.0 * 1000.0
        n = int(hours2 / 5.0)                                                    # 200 Hz for two hours: 1.44 million gaze samples
        t = array.array("d", (5.0 * i for i in range(n)))
        x = array.array("f", ((i * 37) % 1600 for i in range(n)))
        y = array.array("f", ((i * 91) % 1200 for i in range(n)))
        g = Gaze(t_ms=t, x=x, y=y, worn=array.array("B", [1]) * n, width_px=1600, height_px=1200)
        starts = [300.0 * i for i in range(int(hours2 / 300.0))]                  # a fixation every 0.3 s
        fix = intervals("fixations", starts, [200.0] * len(starts), x_px=[800.0] * len(starts), y_px=[600.0] * len(starts))
        pupil_t = array.array("d", (50.0 + 100.0 * i for i in range(int(hours2 / 100.0))))
        pupil = (pupil_t, array.array("d", [3.0]) * len(pupil_t), array.array("d", [3.1]) * len(pupil_t))
        fixes = 7200
        tracks = [track(f"minute_{k}", [60000.0 * i for i in range(120)], [float(i + k) for i in range(120)], dt=60000.0) for k in range(25)]
        tracks.append(track("pupil", list(pupil_t), list(pupil[1]), kind="line", source="eye tracker", unit="mm"))
        s = make_session(duration_ms=hours2, gz=g, fix=fix, pupil=pupil, tracks=tracks, route=route_ns([1000.0 * i for i in range(fixes)], [i % 9 for i in range(fixes)]))
        metrics.compute(s, 0.0, 1000.0)                                          # the first call (nothing is cached, but the interpreter warms up)
        runs = []
        for k in range(7):
            started = time.perf_counter()
            m = metrics.compute(s, 3_600_000.0 + 1000.0 * k, 3_900_000.0 + 1000.0 * k)
            runs.append(time.perf_counter() - started)
        self.assertEqual(m["eye"]["gaze_samples"], 60000)
        median = statistics.median(runs)
        print(f"\n  5-minute window of a 2-hour recording: median {median * 1000:.1f} ms, slowest {max(runs) * 1000:.1f} ms of {len(runs)} runs", flush=True)
        self.assertLess(median, 0.5, "the aim is well under 100 ms; the bound is loose because other programs may be running")
        started = time.perf_counter()
        d = metrics.gaze_density(s, 3_600_000.0, 3_900_000.0)
        print(f"  gaze map of the same window: {(time.perf_counter() - started) * 1000:.1f} ms", flush=True)
        self.assertEqual(d["n"], 60000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
