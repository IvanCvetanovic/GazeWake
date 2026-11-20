"""Tests of the area-of-interest engine (gazewake/aoi.py): hand-computed geometry and numbers, an independent oracle on seeded random cases
(tests/aoi_oracle.py, which imports nothing from gazewake), a synthetic export with a closed-form gaze path, the wording, and the speed and size limits on a
two-hour recording. Synthetic data only.   Run:  python -I -B -X utf8 tests/test_aoi.py

How the numbers are checked (so that a test can fail):
* the geometry and the tiny sessions carry their arithmetic in comments; every expected value is worked out on paper, not by the code under test;
* the oracle agrees EXACTLY on counts (valid samples while in view, hits, fixations, visits), to 1e-9 ms on the dwell and the time to the first fixation, and to
  one tick per piece on the quantities it also counts by dense 1 ms stepping (time in view, the first moment in view, the dwell). The only slack is a gaze point
  that lies within 1e-6 px of an outline: the oracle reports such samples as ambiguous and a difference of at most that many hits is accepted (the test also
  checks that they are rare, so that the slack cannot hide a real difference);
* gaze values are float32 in the gaze table, so every hand vector uses whole numbers or halves, and the random cases hand the oracle the float32 values read back.
"""
import array
import collections
import copy
import math
import random
import re
import statistics
import struct
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import aoi_oracle  # noqa: E402
import contract  # noqa: E402
import contract_aoi  # noqa: E402
import synthetic  # noqa: E402
from gazewake import aoi, metrics  # noqa: E402
from gazewake.session import Session  # noqa: E402

START_NS = 1_786_000_000 * 1_000_000_000          # synthetic-ok (a made-up start: a whole second)
NAN = math.nan
GW = GH = 1000                                     # the picture of the geometry vectors


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers: made-up sessions (duck-typed like tests/test_metrics.py), areas and shapes
# ---------------------------------------------------------------------------------------------------------------------------------
def gaze_table(rows, width=640, height=480, with_blink=True):
    """rows: (t_ms, x, y, worn, blink). The arrays are the types of the real table (float32 positions)."""
    g = types.SimpleNamespace(t_ms=array.array("d", [r[0] for r in rows]), x=array.array("f", [r[1] for r in rows]), y=array.array("f", [r[2] for r in rows]),
                              worn=array.array("B", [r[3] for r in rows]), width_px=width, height_px=height)
    if with_blink:
        g.blink = array.array("B", [r[4] for r in rows])
    return g


def interval_table(rows, names):
    cols = {n: array.array("d", [r[2 + k] for r in rows]) for k, n in enumerate(names)}
    return types.SimpleNamespace(t0_ms=array.array("d", [r[0] for r in rows]), t1_ms=array.array("d", [r[1] for r in rows]), extra=cols)


def fix_table(fixations):
    """fixations: (start, end, x, y, duration)."""
    return interval_table(fixations, ("x_px", "y_px", "duration_ms"))


def make_session(gz, fixations=(), duration_ms=1000.0, blinks=()):
    tables = {"fixations": fix_table(fixations), "saccades": interval_table([], ("amplitude_deg", "peak_velocity_px_s")),
              "blinks": interval_table([(a, b, b - a) for a, b in blinks], ("duration_ms",))}
    neon = types.SimpleNamespace(start_ns=START_NS, duration_ns=round(duration_ms * 1e6), gaze=lambda: gz, intervals=lambda kind: tables[kind], pupil=lambda: None)
    return types.SimpleNamespace(neon=neon, tz="UTC", tracks=[], route=None, walk=None)


def S(x0, y0, x1, y1):
    """The rectangle x0 <= x < x1, y0 <= y < y1 as corner points."""
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def area(aid, keyframes, label=None):
    """keyframes: [(t_ms, points)] or [(t_ms, points, gap_after)]."""
    return {"id": aid, "label": label or aid.upper(),
            "keyframes": [{"t_ms": float(k[0]), "gap_after": bool(k[2]) if len(k) > 2 else False, "points": copy.deepcopy(k[1])} for k in keyframes]}


def still(aid, points, t0=0.0, t1=100000.0, label=None):
    """The same shape from t0 to t1 ('Same shape for the whole stretch')."""
    return area(aid, [(t0, points), (t1, points)], label)


def hit(area_dict, x, y, t=500.0):
    """Whether a gaze sample at (x, y) at time t is counted inside the area, through the engine's scan (compute on a one-sample session)."""
    gz = gaze_table([(t, x, y, 1, 0)], GW, GH)
    r = aoi.compute(make_session(gz, duration_ms=100000.0), [area_dict], 0.0, 100000.0)
    return r["areas"][0]["hit_samples"] == 1


def both(test, area_dict, x, y, expected, t=500.0):
    """The same answer from the scan (compute) and from the public per-point function (contains)."""
    test.assertEqual(hit(area_dict, x, y, t), expected, f"scan: ({x}, {y}) at {t} ms in {area_dict['id']}")
    test.assertEqual(aoi.contains(area_dict, t, x, y), expected, f"contains: ({x}, {y}) at {t} ms in {area_dict['id']}")


def uniform_rows(times, x=50.0, y=50.0, worn=1, blink=0):
    return [(t, x, y, worn, blink) for t in times]


# ---------------------------------------------------------------------------------------------------------------------------------
# 1. geometry, worked out on paper
# ---------------------------------------------------------------------------------------------------------------------------------
class Geometry(unittest.TestCase):
    def setUp(self):
        # K0 (t = 0): x 0..100, K1 (t = 1000): x 200..300, K2 (t = 3000): x 0..100 again. All y 0..100.
        self.turn = area("turn", [(0, S(0, 0, 100, 100)), (1000, S(200, 0, 300, 100)), (3000, S(0, 0, 100, 100))])

    def test_the_midpoint_of_two_keyframes(self):
        a = area("mid", [(0, S(0, 0, 100, 100)), (1000, S(200, 0, 300, 100))])
        # t = 500: f = 500 / 1000 = 0.5. Corner 0: x = 0 + 0.5 * (200 - 0) = 100, y = 0. Corner 1: x = 100 + 0.5 * (300 - 100) = 200. Corners 2 and 3 likewise.
        self.assertEqual(aoi.shape_at(a, 500.0), [(100.0, 0.0), (200.0, 0.0), (200.0, 100.0), (100.0, 100.0)])
        # t = 250: f = 0.25: x0 = 0 + 0.25 * 200 = 50, x1 = 100 + 0.25 * 200 = 150
        self.assertEqual(aoi.shape_at(a, 250.0), [(50.0, 0.0), (150.0, 0.0), (150.0, 100.0), (50.0, 100.0)])
        # a corner that moves in y too: y 0 -> 40 at the top corners: t = 500 gives y = 20
        b = area("tilt", [(0, [[0, 0], [100, 0], [100, 100], [0, 100]]), (1000, [[0, 40], [100, 40], [100, 100], [0, 100]])])
        self.assertEqual(aoi.shape_at(b, 500.0)[:2], [(0.0, 20.0), (100.0, 20.0)])
        # the rectangle at t = 500 covers 100 <= x < 200: left edge inclusive, right edge exclusive
        for x, expected in ((99.0, False), (100.0, True), (150.0, True), (199.0, True), (200.0, False)):
            both(self, a, x, 50.0, expected)

    def test_by_timestamp_not_by_frame_number(self):
        # three keyframes unevenly spaced: 0, 100 and 1100 ms. At t = 600 the mix is (600 - 100) / 1000 = 0.5 of the way from K1 to K2, not "the middle frame".
        a = area("uneven", [(0, S(0, 0, 100, 100)), (100, S(100, 0, 200, 100)), (1100, S(300, 0, 400, 100))])
        # K1 x0 = 100, K2 x0 = 300: 100 + 0.5 * 200 = 200
        self.assertEqual(aoi.shape_at(a, 600.0)[0], (200.0, 0.0))
        # and at t = 50: f = 0.5 between K0 and K1: x0 = 0 + 0.5 * 100 = 50
        self.assertEqual(aoi.shape_at(a, 50.0)[0], (50.0, 0.0))

    def test_three_keyframes_with_a_turn(self):
        a = self.turn
        # t = 500: between K0 and K1, f = 0.5: x 100..200
        self.assertEqual(aoi.shape_at(a, 500.0)[0:2], [(100.0, 0.0), (200.0, 0.0)])
        # t = 1000 is K1 itself: x 200..300
        self.assertEqual(aoi.shape_at(a, 1000.0)[0:2], [(200.0, 0.0), (300.0, 0.0)])
        # t = 2000: between K1 and K2, f = (2000 - 1000) / (3000 - 1000) = 0.5: x0 = 200 + 0.5 * (0 - 200) = 100, x1 = 300 + 0.5 * (100 - 300) = 200
        self.assertEqual(aoi.shape_at(a, 2000.0)[0:2], [(100.0, 0.0), (200.0, 0.0)])
        # t = 2500: f = 0.75: x0 = 200 - 150 = 50, x1 = 300 - 150 = 150
        self.assertEqual(aoi.shape_at(a, 2500.0)[0:2], [(50.0, 0.0), (150.0, 0.0)])
        # (150, 50) is inside at t = 500 and t = 2000 (the straight line K0 -> K2 would have kept the shape at x 0..100 and missed it), outside at t = 2500
        both(self, a, 150.0, 50.0, True, t=500.0)
        both(self, a, 150.0, 50.0, True, t=2000.0)
        both(self, a, 150.0, 50.0, False, t=2500.0)
        both(self, a, 149.0, 50.0, True, t=2500.0)
        both(self, a, 250.0, 50.0, True, t=1000.0)
        both(self, a, 50.0, 50.0, False, t=1000.0)

    def test_before_the_first_and_after_the_last_keyframe_the_area_is_absent(self):
        a = self.turn
        for t, expected in ((-1000.0, False), (-0.001, False), (0.0, True), (0.001, True), (2999.999, True), (3000.0, True), (3000.001, False), (9000.0, False)):
            self.assertEqual(aoi.present_at(a, t), expected, t)
            # (50, 50) is inside the shape at every instant the area is in view, so contains() must say exactly what present_at() says. Worked out for the two instants next
            # to the ends: t = 0.001: f = 0.001 / 1000 = 1e-6, x runs from 0 + 1e-6 * 200 = 0.0002 to 100.0002; t = 2999.999 (between K1 at 1000, x 200..300, and K2 at 3000,
            # x 0..100): f = 1999.999 / 2000 = 0.9999995, x0 = 200 - 0.9999995 * 200 = 0.0001, x1 = 300 - 0.9999995 * 200 = 100.0001; y is 0..100 throughout.
            self.assertEqual(aoi.contains(a, t, 50.0, 50.0), expected, t)
        # (50, 50) is inside the shape at the first and at the last keyframe (x 0..100): found by the scan too, at those two instants, and not an instant later
        both(self, a, 50.0, 50.0, True, t=0.0)
        both(self, a, 50.0, 50.0, True, t=3000.0)
        both(self, a, 50.0, 50.0, False, t=3000.001)
        self.assertIsNone(aoi.shape_at(a, -0.001))
        self.assertIsNone(aoi.shape_at(a, 3000.001))
        self.assertEqual(aoi.shape_at(a, 3000.0)[0], (0.0, 0.0))                 # the last keyframe itself, exactly
        self.assertEqual(aoi.presence_runs(a), [(0.0, 3000.0)])
        self.assertFalse(aoi.contains(a, NAN, 50.0, 50.0))                       # a time that is not a number is never in view
        self.assertFalse(aoi.contains(a, math.inf, 50.0, 50.0))

    def test_gap_after_splits_the_presence_without_interpolating_across_the_gap(self):
        sq = S(0, 0, 100, 100)
        a = area("gap", [(0, sq, True), (1000, S(200, 0, 300, 100)), (2000, S(200, 0, 300, 100))])
        # runs: K0 alone [0, 0] (it carries gap_after), then K1..K2 [1000, 2000]
        self.assertEqual(aoi.presence_runs(a), [(0.0, 0.0), (1000.0, 2000.0)])
        for t, expected in ((0.0, True), (0.001, False), (500.0, False), (999.999, False), (1000.0, True), (1500.0, True), (2000.0, True), (2000.001, False)):
            self.assertEqual(aoi.present_at(a, t), expected, t)
        # the keyframe's own instant has K0's shape, not a mix: at t = 0 (50, 50) is inside, at t = 1000 it is not
        self.assertTrue(aoi.contains(a, 0.0, 50.0, 50.0))
        self.assertFalse(aoi.contains(a, 1000.0, 50.0, 50.0))
        self.assertTrue(aoi.contains(a, 1000.0, 250.0, 50.0))
        # two gap flags in a row make a run of one keyframe each; gap_after on the LAST keyframe changes nothing
        b = area("gaps", [(0, sq, True), (100, sq, True), (200, sq, False), (300, sq, True)])
        self.assertEqual(aoi.presence_runs(b), [(0.0, 0.0), (100.0, 100.0), (200.0, 300.0)])
        self.assertEqual(aoi.presence_runs(area("one", [(5, sq)])), [(5.0, 5.0)])

    def test_two_neighbours_that_share_an_edge_count_a_point_on_it_exactly_once(self):
        A, B = still("a", S(0, 0, 100, 100)), still("b", S(100, 0, 200, 100))
        # the point (100, 50) lies on the right edge of A and the left edge of B: only B (left edge inclusive, right edge exclusive)
        for y in (0.0, 25.0, 50.0, 99.0):
            both(self, A, 100.0, y, False)
            both(self, B, 100.0, y, True)
        # A and B keyframed at DIFFERENT times (B has a middle keyframe): the shared edge is still counted exactly once, at every time, for static shapes
        B3 = area("b3", [(0, S(100, 0, 200, 100)), (500, S(100, 0, 200, 100)), (1000, S(100, 0, 200, 100))])
        A2 = area("a2", [(0, S(0, 0, 100, 100)), (1000, S(0, 0, 100, 100))])
        for t in (0.0, 123.456, 250.0, 500.0, 777.7, 1000.0):
            both(self, A2, 100.0, 50.0, False, t=t)
            both(self, B3, 100.0, 50.0, True, t=t)
        # four squares around the corner (100, 100): the point belongs to exactly one, the lower right one (x0 and y0 inclusive)
        cells = {"tl": S(0, 0, 100, 100), "tr": S(100, 0, 200, 100), "bl": S(0, 100, 100, 200), "br": S(100, 100, 200, 200)}
        owners = [name for name, pts in cells.items() if hit(still(name, pts), 100.0, 100.0)]
        self.assertEqual(owners, ["br"])
        # two triangles that share the diagonal of a square: every point on the diagonal belongs to exactly one of them
        T1 = still("t1", [[0, 0], [100, 0], [100, 100]])
        T2 = still("t2", [[0, 0], [100, 100], [0, 100]])
        for d in (0.0, 1.0, 30.0, 50.0, 70.0, 99.0):
            owners = [n for n, a in (("t1", T1), ("t2", T2)) if hit(a, d, d)]
            self.assertEqual(len(owners), 1, (d, owners))
        # worked out for (50, 50) in T1 = (0,0) (100,0) (100,100): the edge (100,0)-(100,100) is crossed (y 0 <= 50 < 100, x = 100 > 50), the diagonal (0,0)-(100,100)
        # gives x = 0 + 100 * 50 / 100 = 50 and 50 < 50 is false, so one crossing: inside. In T2 only the diagonal and the left edge (x = 0) are met: none is crossed.
        self.assertTrue(hit(T1, 50.0, 50.0))
        self.assertFalse(hit(T2, 50.0, 50.0))

    def test_a_point_on_a_vertex_or_an_edge_follows_the_half_open_rule(self):
        sq = still("sq", S(0, 0, 100, 100))
        # rectangle 0 <= x < 100, 0 <= y < 100: the corner (0, 0) is inside, the other three corners are outside; left and upper edge inside, right and lower outside
        cases = {(0, 0): True, (100, 0): False, (100, 100): False, (0, 100): False, (50, 0): True, (50, 100): False, (0, 50): True, (100, 50): False,
                 (99.5, 99.5): True, (-0.5, 50): False}
        for (x, y), expected in cases.items():
            both(self, sq, float(x), float(y), expected)

    def test_a_shape_without_area_contains_nothing_and_does_not_crash(self):
        flat = [still("h", [[0, 0], [50, 0], [100, 0]]), still("v", [[0, 0], [0, 50], [0, 100]]), still("d", [[0, 0], [50, 50], [100, 100]]),
                still("p", [[5, 5], [5, 5], [5, 5]]), still("t", [[0, 0], [0, 0], [100, 100]])]
        for a in flat:
            for x, y in ((50.0, 0.0), (50.0, 50.0), (30.0, 30.0), (20.0, 30.0), (0.0, 50.0), (5.0, 5.0), (75.0, 75.0), (100.0, 100.0), (60.0, 10.0)):
                both(self, a, x, y, False)
        # ... also while it moves from a flat shape to a real one: at t = 500 the shape is x 0..50, y 0..50 (a mix of the flat line y = 0 and the square)
        grow = area("grow", [(0, [[0, 0], [100, 0], [100, 0], [0, 0]]), (1000, S(0, 0, 100, 100))])
        self.assertEqual(aoi.shape_at(grow, 500.0), [(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)])
        both(self, grow, 50.0, 25.0, True)
        both(self, grow, 50.0, 75.0, False)

    def test_a_concave_shape(self):
        # an L: the bar x 0..40 over the whole height 0..100, and the arm 40..100 x 0..40
        L = still("L", [[0, 0], [100, 0], [100, 40], [40, 40], [40, 100], [0, 100]])
        cases = {(20, 70): True, (70, 70): False, (70, 20): True, (50, 40): False,           # (50, 40) is on the lower edge of the arm: outside
                 (20, 40): True, (40, 70): False,                                          # (40, 70) is on the right edge of the bar: outside
                 (39.5, 70): True, (100, 20): False, (99.5, 20): True, (70, 39.5): True, (70, 99): False}
        for (x, y), expected in cases.items():
            both(self, L, float(x), float(y), expected)
        # a U: two arms x 0..30 and 70..100 down to y 70, a base y 70..100
        U = still("U", [[0, 0], [30, 0], [30, 70], [70, 70], [70, 0], [100, 0], [100, 100], [0, 100]])
        for (x, y), expected in {(10, 30): True, (90, 30): True, (50, 30): False, (50, 85): True, (50, 69.5): False, (50, 70): True}.items():
            both(self, U, float(x), float(y), expected)

    def test_a_self_intersecting_shape_is_read_by_the_even_odd_rule(self):
        bow = still("bow", [[0, 0], [100, 100], [100, 0], [0, 100]])               # the two diagonals cross at (50, 50): two triangles, left and right
        # (10, 50): ray to the right meets the diagonal (x = 50), the right edge (x = 100) and the other diagonal (x = 50): 3 crossings, inside.
        # (50, 10): the first diagonal is at x = 10 (behind), the right edge counts, the second diagonal is at x = 90: 2 crossings, outside.
        for (x, y), expected in {(10, 50): True, (90, 50): True, (50, 10): False, (50, 90): False}.items():
            both(self, bow, float(x), float(y), expected)
        # a five-pointed star drawn in one stroke (every second corner): the points of the star are inside, the pentagon in the middle is crossed twice: outside
        cx, cy, r = 500.0, 500.0, 300.0
        corner = [[cx + r * math.sin(2 * math.pi * k / 5), cy - r * math.cos(2 * math.pi * k / 5)] for k in range(5)]
        star = still("star", [corner[0], corner[2], corner[4], corner[1], corner[3]])
        both(self, star, cx, cy, False)                                                # the middle
        both(self, star, cx, cy - 0.9 * r, True)                                       # near the top point
        both(self, star, cx + 0.9 * r * math.sin(2 * math.pi * 2 / 5), cy - 0.9 * r * math.cos(2 * math.pi * 2 / 5), True)   # near another point

    def test_the_scan_paths_equal_the_point_function_on_a_grid_of_exact_points(self):
        # whole-number corners and half-number points are exact in float32, so the gaze-table path (the scan) can be compared with the point function; the grid is
        # small so that points fall exactly on corners and edges and horizontal edges are common. Static path: the same shape twice. Moving path: two keyframes
        # shifted by (-3, -2) and (+3, +2), so that at t = 500 the mix is the polygon itself.
        rnd = random.Random(7)
        for _ in range(120):
            n = rnd.randint(3, 8)
            pts = [[float(rnd.randint(0, 12)), float(rnd.randint(0, 12))] for _ in range(n)]
            static = still("st", pts)
            moving_ = area("mv", [(0, [[x - 3, y - 2] for x, y in pts]), (1000, [[x + 3, y + 2] for x, y in pts])])
            self.assertEqual(aoi.shape_at(moving_, 500.0), [(x, y) for x, y in pts])
            for _ in range(25):
                px, py = rnd.randint(0, 26) / 2.0, rnd.randint(0, 26) / 2.0
                expected = aoi.point_in_polygon(pts, px, py)
                self.assertEqual(hit(static, px, py), expected, (pts, px, py))
                self.assertEqual(hit(moving_, px, py, t=500.0), expected, (pts, px, py))
                self.assertEqual(aoi.contains(moving_, 500.0, px, py), expected, (pts, px, py))
        with self.assertRaises(ValueError):
            aoi.point_in_polygon([(0, 0), (1, 1)], 0, 0)

    def test_the_inline_scan_kernels_equal_the_point_function_bit_for_bit_even_on_the_outline(self):
        # float64 positions (no float32 rounding), among them points exactly ON an edge by the rule's own formula x = x1 + dx * (y - y1) / dy (lower end first) and
        # their neighbours one step (one ulp) to each side. The scan (static pairs: _hits_static; moving pairs: _hits_moving; the runs and the closing keyframe) must give
        # the same hits as contains() for every point.
        rnd = random.Random(9)
        checked = on_edge = 0
        for case in range(80):
            n = rnd.randint(3, 9)
            kts = sorted({round(rnd.uniform(0.0, 1000.0), 1) for _ in range(rnd.randint(1, 5))})
            pts = [[round(rnd.uniform(0, 100), 1), round(rnd.uniform(0, 100), 1)] for _ in range(n)]
            kfs = []
            for k in kts:
                if kfs and rnd.random() < 0.7:
                    pts = [[round(p[0] + rnd.uniform(-20, 20), 1), round(p[1] + rnd.uniform(-20, 20), 1)] for p in pts]
                kfs.append({"t_ms": k, "gap_after": rnd.random() < 0.2, "points": copy.deepcopy(pts)})
            a = aoi.compile_area({"id": "k", "label": "k", "keyframes": kfs})
            times = sorted([k for k in kts] + [round(rnd.uniform(-50.0, 1050.0), 3) for _ in range(150)])
            vt, vx, vy = array.array("d"), array.array("d"), array.array("d")
            for t in times:
                shape = aoi.shape_at(a, t)
                x, y = rnd.uniform(-10, 110), rnd.uniform(-10, 110)
                if shape and rnd.random() < 0.8:
                    i = rnd.randrange(len(shape))
                    (x1, y1), (x2, y2) = shape[i], shape[(i + 1) % len(shape)]
                    if rnd.random() < 0.3:
                        x, y = x1, y1                                                      # a corner
                    elif y1 != y2:
                        (x1, y1), (x2, y2) = ((x1, y1), (x2, y2)) if y1 < y2 else ((x2, y2), (x1, y1))
                        y = y1 + rnd.random() * (y2 - y1)
                        x = x1 + (x2 - x1) * (y - y1) / (y2 - y1)                           # the rule's own number for this edge
                        x = rnd.choice([x, math.nextafter(x, -math.inf), math.nextafter(x, math.inf)])
                        on_edge += 1
                vt.append(t)
                vx.append(x)
                vy.append(y)
            index = types.SimpleNamespace(vt=vt, vx=vx, vy=vy, duration_ms=1e6)
            _, hits = aoi._scan(index, a, -100.0, 2000.0)
            want = [j for j in range(len(vt)) if aoi.contains(a, vt[j], vx[j], vy[j])]
            self.assertEqual(list(hits), want, f"case {case}")
            checked += len(vt)
        self.assertGreater(on_edge, 1000)
        self.assertGreater(checked, 10000)

    def test_neighbours_that_share_a_slanted_edge_never_count_a_point_twice_or_lose_it(self):
        # triangle A runs along the edge P -> Q, triangle B along Q -> P (the other way round), on opposite sides of it. A point exactly on the edge, or one ulp to
        # either side, lies in exactly one of them: both compute the number x = x_low + dx * (y - y_low) / dy from the LOWER end of the edge.
        rnd = random.Random(10)
        trials = 0
        for _ in range(600):
            P = (round(rnd.uniform(0, 50), 1), round(rnd.uniform(0, 50), 1))
            Q = (round(rnd.uniform(50, 100), 1), round(rnd.uniform(50, 100), 1))
            mid = ((P[0] + Q[0]) / 2, (P[1] + Q[1]) / 2)
            length = math.hypot(Q[0] - P[0], Q[1] - P[1])
            nx, ny = -(Q[1] - P[1]) / length, (Q[0] - P[0]) / length
            R1, R2 = (mid[0] + 40 * nx, mid[1] + 40 * ny), (mid[0] - 40 * nx, mid[1] - 40 * ny)
            A, B = [P, Q, R1], [Q, P, R2]
            (x1, y1), (x2, y2) = (P, Q) if P[1] < Q[1] else (Q, P)
            y = y1 + rnd.uniform(0.1, 0.9) * (y2 - y1)
            x = x1 + (x2 - x1) * (y - y1) / (y2 - y1)
            for px in (x, math.nextafter(x, -math.inf), math.nextafter(x, math.inf)):
                in_a, in_b = aoi.point_in_polygon(A, px, y), aoi.point_in_polygon(B, px, y)
                self.assertNotEqual(in_a, in_b, (P, Q, px, y))
                trials += 1
        self.assertEqual(trials, 1800)

    def test_the_corner_order_does_not_matter_for_a_rectangle(self):
        # clockwise and counter-clockwise give the same area (the edge rule looks at each edge from its lower end)
        cw = still("cw", [[0, 0], [100, 0], [100, 100], [0, 100]])
        ccw = still("ccw", [[0, 0], [0, 100], [100, 100], [100, 0]])
        for x, y in ((0, 0), (100, 0), (50, 100), (0, 50), (100, 50), (50, 50), (150, 50)):
            self.assertEqual(hit(cw, float(x), float(y)), hit(ccw, float(x), float(y)), (x, y))


# ---------------------------------------------------------------------------------------------------------------------------------
# 2. numbers on tiny sessions, worked out on paper
# ---------------------------------------------------------------------------------------------------------------------------------
class TinySessions(unittest.TestCase):
    # ten samples 10 ms apart (t = 0 .. 90), a hole of 410 ms, four more (t = 500, 510, 520, 530). The picture is 640 x 480, the recording lasts 1000 ms.
    # Every sample is at (50, 50), inside the area S(-50, -50, 200, 200), except:
    #   sample 3 (t = 30)  is in a blink (its position is inside the area, but it must not count)
    #   sample 5 (t = 50)  was taken with the glasses off
    #   sample 7 (t = 70)  lies at x = -5: inside the area, outside the picture
    TIMES = [10.0 * i for i in range(10)] + [500.0, 510.0, 520.0, 530.0]

    def rows(self):
        rows = uniform_rows(self.TIMES)
        rows[3] = (30.0, 50.0, 50.0, 1, 1)
        rows[5] = (50.0, 50.0, 50.0, 0, 0)
        rows[7] = (70.0, -5.0, 50.0, 1, 0)
        return rows

    def session(self, **kw):
        return make_session(gaze_table(self.rows()), duration_ms=1000.0, **kw)

    def test_which_samples_count_and_the_dwell_with_the_cap(self):
        s = self.session()
        a = still("A", S(-50, -50, 200, 200), 0.0, 1000.0)
        r = aoi.compute(s, [a], 0.0, 1000.0)["areas"][0]
        self.assertEqual(aoi.compute(s, [a], 0.0, 1000.0)["gaze"], {"samples": 14, "valid": 11})      # 14 - blink - glasses off - outside the picture
        self.assertEqual((r["valid_samples_present"], r["hit_samples"], r["share_of_view_in_area"], r["gaze_share_fraction"]), (11, 11, 1.0, 1.0))
        # gaps: nine of 10 ms, one of 410 ms (t = 90 -> 500), three of 10 ms: 13 gaps, sorted the 7th is 10 -> median 10 -> cap = max(20, 4 * 10) = 40 ms.
        # weights of the 11 valid samples (t = 0, 10, 20, 40, 60, 80, 90, 500, 510, 520, 530):
        #   0, 10, 20, 40, 60, 80 -> 10 each = 60;  90 -> min(410, 40) = 40;  500, 510, 520 -> 10 each = 30;  530 is the last sample -> the median gap 10.  Sum = 140
        self.assertAlmostEqual(r["dwell_ms"], 140.0, places=9)
        index = aoi.build_index(s)
        self.assertEqual(index.cap_ms, 40.0)
        self.assertEqual(index.nominal_ms, 10.0)

    def test_adjacent_stretches_add_up(self):
        s = self.session()
        a = still("A", S(-50, -50, 200, 200), 0.0, 1000.0)
        whole, left, right = (aoi.compute(s, [a], t0, t1)["areas"][0] for t0, t1 in ((0.0, 1000.0), (0.0, 300.0), (300.0, 1000.0)))
        # [0, 300): valid t = 0 10 20 40 60 80 90 -> 6 * 10 + 40 = 100 (the weight of t = 90 is the same whichever stretch it is in); [300, 1000): 10 + 10 + 10 + 10 = 40
        self.assertAlmostEqual(left["dwell_ms"], 100.0, places=9)
        self.assertAlmostEqual(right["dwell_ms"], 40.0, places=9)
        self.assertAlmostEqual(left["dwell_ms"] + right["dwell_ms"], whole["dwell_ms"], places=9)
        self.assertEqual(left["hit_samples"] + right["hit_samples"], whole["hit_samples"])
        self.assertEqual(left["valid_samples_present"] + right["valid_samples_present"], whole["valid_samples_present"])

    def test_the_cap_follows_the_sample_rate_of_the_recording(self):
        # 50 ms between samples (20 Hz): t = 0 .. 450 (10 samples), a hole to 1450, then 1450, 1500, 1550. gaps: nine of 50, one of 1000, two of 50: median 50.
        # cap = max(20, 4 * 50) = 200. weights: nine * 50 = 450, the sample before the hole min(1000, 200) = 200, 1450 -> 50, 1500 -> 50, 1550 (last) -> 50: 800.
        # (a fixed cap of 20 ms would give 20 per sample: 13 * 20 = 260 - the reason for the 4 x median rule)
        times = [50.0 * i for i in range(10)] + [1450.0, 1500.0, 1550.0]
        s = make_session(gaze_table(uniform_rows(times)), duration_ms=2000.0)
        r = aoi.compute(s, [still("A", S(0, 0, 200, 200), 0.0, 2000.0)], 0.0, 2000.0)["areas"][0]
        self.assertAlmostEqual(r["dwell_ms"], 800.0, places=9)
        self.assertEqual(aoi.build_index(s).cap_ms, 200.0)

    def test_no_areas_is_an_answer_too(self):
        res = aoi.compute(self.session(), [], 0.0, 1000.0)
        self.assertEqual((res["areas"], res["gaze"], res["notes"]), ([], {"samples": 14, "valid": 11}, []))
        self.assertEqual(aoi.work_estimate(aoi.build_index(self.session()), [], 0.0, 1000.0), 0)

    def test_a_recording_with_one_sample_has_no_gap_to_take_a_median_of(self):
        s = make_session(gaze_table(uniform_rows([100.0])), duration_ms=1000.0)
        index = aoi.build_index(s)
        self.assertEqual((index.nominal_ms, index.cap_ms), (5.0, 20.0))               # DEFAULT_PERIOD_MS, and the floor of the cap
        r = aoi.compute(s, [still("A", S(0, 0, 200, 200), 0.0, 1000.0)], 0.0, 1000.0, index)["areas"][0]
        self.assertAlmostEqual(r["dwell_ms"], 5.0, places=9)
        empty = make_session(gaze_table([]), duration_ms=1000.0)
        res = aoi.compute(empty, [still("A", S(0, 0, 200, 200), 0.0, 1000.0)], 0.0, 1000.0)
        self.assertEqual(res["gaze"], {"samples": 0, "valid": 0})
        self.assertIn("There are no gaze samples in this stretch.", res["notes"])
        self.assertIsNone(res["areas"][0]["share_of_view_in_area"])
        self.assertIsNone(res["areas"][0]["gaze_share_fraction"])

    def test_the_area_counts_only_while_it_is_in_view(self):
        # samples at t = 0, 100 .. 500 (6 samples, all at (50, 50), all valid); the area is in view from 100 to 300 (closed): t = 100, 200, 300 -> 3 samples
        s = make_session(gaze_table(uniform_rows([100.0 * i for i in range(6)])), duration_ms=600.0)
        r = aoi.compute(s, [still("A", S(0, 0, 100, 100), 100.0, 300.0)], 0.0, 600.0)["areas"][0]
        self.assertEqual((r["valid_samples_present"], r["hit_samples"], r["share_of_view_in_area"], r["gaze_share_fraction"]), (3, 3, 1.0, 0.5))
        self.assertAlmostEqual(r["present_s"], 0.2, places=12)                         # 300 - 100 = 200 ms
        self.assertEqual(r["ttff_zero_ms"], 100.0)

    def test_the_hit_needs_the_outline_at_the_samples_own_time(self):
        # the area moves from x 0..100 (t = 0) to x 200..300 (t = 1000). Samples at (150, 50): in at t = 500 (x 100..200), out at t = 0 (x 0..100) and t = 1000 (200..300).
        rows = [(0.0, 150.0, 50.0, 1, 0), (500.0, 150.0, 50.0, 1, 0), (1000.0, 150.0, 50.0, 1, 0), (900.0, 150.0, 50.0, 1, 0)]
        rows.sort()
        s = make_session(gaze_table(rows), duration_ms=2000.0)
        a = area("M", [(0, S(0, 0, 100, 100)), (1000, S(200, 0, 300, 100))])
        r = aoi.compute(s, [a], 0.0, 2000.0)["areas"][0]
        # t = 900: x 180..280 -> 150 is outside. So exactly one hit (t = 500) of four samples in view
        self.assertEqual((r["valid_samples_present"], r["hit_samples"]), (4, 1))

    def test_a_sample_on_a_keyframe_time_a_run_end_and_a_window_edge(self):
        # run 1: K0 (t = 100, gap_after, x 0..100); run 2: K1 (t = 200, x 200..300) .. K2 (t = 300, x 200..300). Samples (all at y 50):
        #   t = 100 at x 50  -> K0's shape, in. t = 150 at x 50 -> in the gap, absent. t = 200 at x 250 -> K1's shape (not a mix with K0): in.
        #   t = 300 at x 250 -> the last keyframe of run 2 (closed end): in.  t = 301 at x 250 -> after the last keyframe: absent.
        a = area("E", [(100, S(0, 0, 100, 100), True), (200, S(200, 0, 300, 100)), (300, S(200, 0, 300, 100))])
        rows = [(100.0, 50.0, 50.0, 1, 0), (150.0, 50.0, 50.0, 1, 0), (200.0, 250.0, 50.0, 1, 0), (300.0, 250.0, 50.0, 1, 0), (301.0, 250.0, 50.0, 1, 0)]
        s = make_session(gaze_table(rows), duration_ms=1000.0)
        r = aoi.compute(s, [a], 0.0, 1000.0)["areas"][0]
        self.assertEqual((r["valid_samples_present"], r["hit_samples"]), (3, 3))
        # the window [200, 300) holds t = 200 only (t = 300 is outside a half-open window even though the run is closed there)
        self.assertEqual(aoi.compute(s, [a], 200.0, 300.0)["areas"][0]["hit_samples"], 1)
        # the window [300, 400) starts exactly at the run's last instant: that sample counts; and the window [0, 100) ends where run 1 starts: nothing
        self.assertEqual(aoi.compute(s, [a], 300.0, 400.0)["areas"][0]["hit_samples"], 1)
        self.assertEqual(aoi.compute(s, [a], 0.0, 100.0)["areas"][0]["valid_samples_present"], 0)
        # ... and the time in view agrees with the samples: [300, 400) meets run 2 in its last instant only (0 seconds, first moment in view = 300, the later of the
        # window start 300 and the run's start 200 clipped by the window), [0, 100) does not meet run 1 at all (it starts at 100, the window is half open): no moment
        at_end = aoi.compute(s, [a], 300.0, 400.0)["areas"][0]
        self.assertEqual((at_end["present_s"], at_end["ttff_zero_ms"], at_end["valid_samples_present"]), (0.0, 300.0, 1))
        before = aoi.compute(s, [a], 0.0, 100.0)["areas"][0]
        self.assertEqual((before["present_s"], before["ttff_zero_ms"]), (0.0, None))
        after = aoi.compute(s, [a], 300.001, 400.0)["areas"][0]                           # one thousandth of a millisecond past the last instant: nothing
        self.assertEqual((after["present_s"], after["ttff_zero_ms"], after["valid_samples_present"]), (0.0, None, 0))
        self.assertEqual(aoi.compute(s, [a], 0.0, 100.001)["areas"][0]["hit_samples"], 1)

    def test_one_keyframe_alone_is_in_view_at_one_instant_and_says_so(self):
        rows = [(100.0, 50.0, 50.0, 1, 0), (200.0, 50.0, 50.0, 1, 0)]
        s = make_session(gaze_table(rows), duration_ms=1000.0)
        res = aoi.compute(s, [area("one", [(100, S(0, 0, 100, 100))], label="Sign")], 0.0, 1000.0)
        r = res["areas"][0]
        self.assertEqual((r["keyframes"], r["present_s"], r["valid_samples_present"], r["hit_samples"]), (1, 0.0, 1, 1))          # the sample at t = 100 exactly
        self.assertTrue(any("'Sign' is defined at one moment only" in n for n in res["notes"]), res["notes"])
        # the sample at t = 100 falls on that very moment and IS counted: the note must not say that no sample is counted inside it
        note = next(n for n in res["notes"] if "'Sign' is defined at one moment only" in n)
        self.assertIn("only a gaze sample that falls on exactly that moment is counted", note)
        self.assertNotIn("no gaze sample", note)
        # with no sample on that moment (the stretch holds the second sample only) the note says what is normally the case, hedged
        res = aoi.compute(s, [area("one", [(150, S(0, 0, 100, 100))], label="Sign")], 0.0, 1000.0)
        self.assertEqual(res["areas"][0]["valid_samples_present"], 0)
        note = next(n for n in res["notes"] if "'Sign' is defined at one moment only" in n)
        self.assertIn("normally no gaze sample falls into it", note)
        self.assertNotIn("exactly that moment", note)

    def test_area_note_is_public_and_says_why_zeros_are_not_nothing(self):
        one = area("one", [(100, S(0, 0, 100, 100))], label="Sign")
        far = still("far", S(0, 0, 100, 100), 2000.0, 3000.0, label="Wall")
        near = still("near", S(0, 0, 100, 100), 0.0, 1000.0)                               # label "NEAR" (the default is the id in capitals)
        self.assertIn("defined at one moment only", aoi.area_note(one, 0.0, 0))
        self.assertIn("exactly that moment", aoi.area_note(one, 0.0, 1))
        self.assertEqual(aoi.area_note(far, 0.0, 0), "The area 'Wall' is not in view in this stretch.")
        self.assertEqual(aoi.area_note(near, 0.5, 0), "The area 'NEAR' is in view in this stretch, but no counted gaze sample falls into that time.")
        self.assertIsNone(aoi.area_note(near, 0.5, 7))
        self.assertIsNone(aoi.area_note(far, 0.2, 7))
        blank = area("blank", [(100, S(0, 0, 100, 100))], label="\u200b ")
        self.assertIn("The area '(no label)' is defined at one moment only", aoi.area_note(blank, 0.0, 0))
        for label, shown in (("", "(no label)"), ("  ", "(no label)"), ("\u200b", "(no label)"), ("\u200d\u200c", "(no label)"), ("Door", "Door"), ("a\u200b", "a\u200b")):
            self.assertEqual(aoi.display_name(label), shown, repr(label))
        self.assertEqual(aoi.display_name(None), "(no label)")

    def test_samples_and_areas_that_do_not_meet(self):
        s = self.session()
        res = aoi.compute(s, [still("far", S(300, 300, 400, 400), 0.0, 1000.0), still("gone", S(0, 0, 100, 100), 2000.0, 3000.0)], 0.0, 1000.0)
        far, gone = res["areas"]
        self.assertEqual((far["valid_samples_present"], far["hit_samples"], far["share_of_view_in_area"], far["dwell_ms"]), (11, 0, 0.0, 0.0))
        self.assertEqual((gone["valid_samples_present"], gone["hit_samples"], gone["share_of_view_in_area"], gone["present_s"], gone["ttff_zero_ms"]), (0, 0, None, 0.0, None))
        self.assertTrue(any("'GONE' is not in view in this stretch" in n for n in res["notes"]))

    def test_overlapping_areas_each_count_the_sample(self):
        rows = [(100.0, 75.0, 75.0, 1, 0), (200.0, 25.0, 25.0, 1, 0), (300.0, 125.0, 125.0, 1, 0), (400.0, 300.0, 300.0, 1, 0)]
        s = make_session(gaze_table(rows), duration_ms=1000.0)
        o1, o2 = still("o1", S(0, 0, 100, 100), 0.0, 1000.0), still("o2", S(50, 50, 150, 150), 0.0, 1000.0)
        r1, r2 = aoi.compute(s, [o1, o2], 0.0, 1000.0)["areas"]
        # (75, 75) is in both; (25, 25) only in o1; (125, 125) only in o2; (300, 300) in none -> 2 and 2, 4 hits for 3 samples that hit something
        self.assertEqual((r1["hit_samples"], r2["hit_samples"]), (2, 2))
        self.assertEqual((r1["valid_samples_present"], r1["gaze_share_fraction"]), (4, 0.5))

    def test_the_stretch_is_cut_to_the_recording(self):
        s = self.session()
        a = still("A", S(-50, -50, 200, 200), 0.0, 5000.0)
        res = aoi.compute(s, [a], 800.0, 5000.0)                                       # the recording ends at 1000 ms
        self.assertEqual((res["window"]["t0_ms"], res["window"]["t1_ms"]), (800.0, 1000.0))
        self.assertIn("This stretch reaches outside the recording; only the part inside the recording is counted.", res["notes"])
        self.assertEqual(res["gaze"], {"samples": 0, "valid": 0})
        out = aoi.compute(s, [a], 2000.0, 3000.0)
        self.assertEqual((out["window"]["t0_ms"], out["window"]["t1_ms"], out["window"]["duration_s"]), (1000.0, 1000.0, 0.0))
        self.assertIn("This stretch lies outside the recording, so there is nothing to count.", out["notes"])
        # a stretch that starts exactly where the recording ends (1000 ms), or ends exactly where it starts (0 ms), holds nothing of it: "outside", not "reaches outside"
        outside = "This stretch lies outside the recording, so there is nothing to count."
        reaches = "This stretch reaches outside the recording; only the part inside the recording is counted."
        for t0, t1 in ((1000.0, 2000.0), (-1000.0, 0.0)):
            res = aoi.compute(s, [a], t0, t1)
            self.assertEqual(((res["window"]["t0_ms"] == res["window"]["t1_ms"]), outside in res["notes"], reaches in res["notes"]), (True, True, False), (t0, t1))
            self.assertEqual(aoi.clip_window(1000.0, t0, t1).outside, True, (t0, t1))
        self.assertEqual(aoi.clip_window(1000.0, 999.0, 2000.0).outside, False)
        r = out["areas"][0]
        self.assertEqual((r["valid_samples_present"], r["hit_samples"], r["dwell_ms"], r["present_s"], r["ttff_zero_ms"], r["share_of_view_in_area"]), (0, 0, 0.0, 0.0, None, None))
        with self.assertRaises(ValueError):
            aoi.compute(s, [a], 500.0, 500.0)
        with self.assertRaises(ValueError):
            aoi.compute(s, [a], NAN, 500.0)
        with self.assertRaises(ValueError):
            aoi.compute(s, [a], True, 500.0)

    def test_a_sample_on_the_right_or_lower_edge_of_the_picture_is_outside_it(self):
        # the picture is 640 x 480: 0 <= x < 640 and 0 <= y < 480 (as in the gaze map). Valid: (639.5, 479.5) and (0, 0); not valid: x = 640, y = 480, x = -0.5, y = NaN
        rows = [(10.0, 639.5, 479.5, 1, 0), (20.0, 640.0, 100.0, 1, 0), (30.0, 100.0, 480.0, 1, 0), (40.0, 0.0, 0.0, 1, 0), (50.0, -0.5, 10.0, 1, 0), (60.0, 100.0, NAN, 1, 0)]
        s = make_session(gaze_table(rows), duration_ms=1000.0)
        res = aoi.compute(s, [still("all", S(-100, -100, 1000, 1000), 0.0, 1000.0)], 0.0, 1000.0)
        self.assertEqual((res["gaze"]["valid"], res["areas"][0]["hit_samples"]), (2, 2))
        self.assertEqual(metrics.gaze_density(s, 0.0, 1000.0)["n"], 2)

    def test_the_work_estimate_weighs_the_corners(self):
        # 11 valid samples are in view of an area that is in view the whole time. A shape with up to 8 corners weighs 1, up to 16 weighs 2, up to 24 weighs 3.
        s = self.session()
        idx = aoi.build_index(s)
        quad = still("q", S(0, 0, 100, 100), 0.0, 1000.0)
        gon = still("g", [[round(320 + 100 * math.cos(2 * math.pi * k / 24), 1), round(240 + 100 * math.sin(2 * math.pi * k / 24), 1)] for k in range(24)], 0.0, 1000.0)
        self.assertEqual((aoi.presence_samples(idx, quad, 0.0, 1000.0), aoi.presence_samples(idx, gon, 0.0, 1000.0)), (11, 11))
        self.assertEqual(aoi.work_estimate(idx, [quad], 0.0, 1000.0), 11)
        self.assertEqual(aoi.work_estimate(idx, [gon], 0.0, 1000.0), 33)
        self.assertEqual(aoi.work_estimate(idx, [quad, gon], 0.0, 1000.0), 44)
        self.assertIsNone(aoi.refusal(idx, [quad, gon], 0.0, 1000.0, cap=44))
        self.assertEqual(aoi.refusal(idx, [quad, gon], 0.0, 1000.0, cap=43), aoi._too_big_sentence(44, 43))
        with self.assertRaises(aoi.TooMuchWork):
            aoi.compute(s, [quad, gon], 0.0, 1000.0, idx, max_work=43)
        self.assertEqual(aoi.compute(s, [quad, gon], 0.0, 1000.0, idx, max_work=44)["areas"][1]["valid_samples_present"], 11)

    def test_without_a_blink_column_there_is_nothing_to_leave_out(self):
        rows = self.rows()
        s = make_session(gaze_table(rows, with_blink=False), duration_ms=1000.0)
        res = aoi.compute(s, [still("A", S(-50, -50, 200, 200), 0.0, 1000.0)], 0.0, 1000.0)
        self.assertEqual(res["gaze"]["valid"], 12)                                      # 14 - glasses off - outside the picture; the former blink sample counts now
        self.assertFalse(hasattr(s.neon.gaze(), "blink"))

    def test_the_window_block_equals_the_one_of_metrics_compute(self):
        s = self.session()
        a = still("A", S(0, 0, 100, 100), 0.0, 1000.0)
        for t0, t1 in ((0.0, 1000.0), (100.0, 400.0), (-500.0, 300.0), (800.0, 9000.0), (1500.0, 2500.0), (-900.0, -100.0), (0.5, 0.75), (999.0, 1000.0)):
            self.assertEqual(aoi.compute(s, [a], t0, t1)["window"], metrics.compute(s, t0, t1)["window"], (t0, t1))
        for bad in ((5.0, 5.0), (9.0, 3.0), (NAN, 3.0), (0.0, math.inf), (True, 3.0), ("1", 3.0)):
            with self.assertRaises(ValueError) as mine:
                aoi.compute(s, [a], *bad)
            with self.assertRaises(ValueError) as theirs:
                metrics.compute(s, *bad)
            self.assertEqual(str(mine.exception), str(theirs.exception), bad)

    def test_counts_of_the_stretch_agree_with_the_gaze_map(self):
        s = self.session()
        full = still("full", S(-1000, -1000, 5000, 5000), 0.0, 1000.0)
        for t0, t1 in ((0.0, 1000.0), (0.0, 300.0), (40.0, 520.0)):
            res = aoi.compute(s, [full], t0, t1)
            gm = metrics.gaze_density(s, t0, t1)
            self.assertEqual(res["gaze"]["valid"], gm["n"], (t0, t1))
            self.assertEqual(res["gaze"]["samples"], gm["samples_total"], (t0, t1))
            self.assertEqual(res["areas"][0]["hit_samples"], gm["n"], (t0, t1))
            hm = aoi.heat_map(s, full, t0, t1, (32, 24))
            for key in ("n", "samples_total", "max", "counts", "width_px", "height_px", "bins"):
                self.assertEqual(hm[key], gm[key], key)


class Fixations(unittest.TestCase):
    """Fixations are tested at their midpoint; visits, revisits and the time to the first fixation. The picture is 640 x 480; the area R is x 100..200, y 100..200."""
    R = S(100, 100, 200, 200)
    GAZE = gaze_table(uniform_rows([0.0, 1000.0, 2000.0]))

    def sess(self, fixations, blinks=()):
        return make_session(self.GAZE, fixations, duration_ms=3000.0, blinks=blinks)

    def one(self, areas, fixations, t0=0.0, t1=2000.0, blinks=()):
        return aoi.compute(self.sess(fixations, blinks), areas, t0, t1)

    FIX = [(0.0, 100.0, 150.0, 150.0, 100.0),         # F1  in
           (200.0, 300.0, 150.0, 150.0, 100.0),       # F2  in
           (400.0, 500.0, 150.0, 150.0, 100.0),       # F3  in R; at its middle (450) the area G is out of view
           (600.0, 700.0, 150.0, 150.0, 100.0),       # F4  in
           (800.0, 900.0, NAN, NAN, 100.0),           # F5  no position: skipped
           (1000.0, 1100.0, 150.0, 150.0, 100.0)]     # F6  in

    def test_visits_and_revisits(self):
        res = self.one([still("R", self.R, 0.0, 5000.0)], self.FIX)
        r = res["areas"][0]
        # F1 F2 F3 F4 (F5 skipped, it does not split) F6 are all in: one visit, no revisit; the total is 5 * 100 ms
        self.assertEqual((res["fixations_in_window"], r["fixations_while_present"], r["total_fixations"], r["visits"], r["revisits"]), (6, 5, 5, 1, 0))
        self.assertAlmostEqual(r["total_fixation_duration_ms"], 500.0, places=9)
        self.assertAlmostEqual(r["average_fixation_duration_ms"], 100.0, places=9)
        # a fixation elsewhere in the middle: F3 moved to (50, 50): F1 F2 | F3 out | F4 F6 -> 2 visits, 1 revisit
        moved = list(self.FIX)
        moved[2] = (400.0, 500.0, 50.0, 50.0, 100.0)
        r = self.one([still("R", self.R, 0.0, 5000.0)], moved)["areas"][0]
        self.assertEqual((r["total_fixations"], r["fixations_while_present"], r["visits"], r["revisits"]), (4, 5, 2, 1))
        # the same area, but a window that starts after F1: F2 | F3 out | F4 F6 (F5 skipped) -> 2 visits; F1 started before the stretch and does not count at all
        res = self.one([still("R", self.R, 0.0, 5000.0)], moved, t0=150.0)
        self.assertEqual((res["fixations_in_window"], res["areas"][0]["total_fixations"], res["areas"][0]["visits"]), (5, 3, 2))

    def test_a_fixation_belongs_to_the_stretch_it_starts_in_and_two_stretches_add_up(self):
        R5 = still("R", self.R, 0.0, 5000.0)
        # [0, 1000): F1 .. F5 start in it (F6 starts at 1000, the end is not inside): 5 fixations; F1 F2 F3 F4 are in (F5 has no position)
        r = self.one([R5], self.FIX, t1=1000.0)
        self.assertEqual((r["fixations_in_window"], r["areas"][0]["total_fixations"], r["areas"][0]["fixations_while_present"]), (5, 4, 4))
        whole = self.one([R5], self.FIX)["areas"][0]
        left, right = (self.one([R5], self.FIX, t0=a, t1=b)["areas"][0] for a, b in ((0.0, 500.0), (500.0, 2000.0)))
        for key in ("total_fixations", "fixations_while_present"):
            self.assertEqual(left[key] + right[key], whole[key], key)
        self.assertAlmostEqual(left["total_fixation_duration_ms"] + right["total_fixation_duration_ms"], whole["total_fixation_duration_ms"], places=9)
        # F1 F2 F3 are in [0, 500), F4 F6 in [500, 2000): the visits are counted per stretch (1 + 1), the whole stretch has one visit
        self.assertEqual((left["visits"], right["visits"], whole["visits"]), (1, 1, 1))

    def test_an_area_that_is_out_of_view_ends_a_visit(self):
        # G is in view from 0 to 350 and from 550 on: at the middle of F3 (450) it is out of view although F3's centre is where the shape would be
        g = area("G", [(0, self.R), (350, self.R, True), (550, self.R), (5000, self.R)])
        r = self.one([g], self.FIX)["areas"][0]
        self.assertEqual((r["fixations_while_present"], r["total_fixations"], r["visits"], r["revisits"]), (4, 4, 2, 1))     # F1 F2 | F4 F6
        self.assertAlmostEqual(r["present_s"], 2.0 - 0.2, places=9)                    # 0..350 and 550..2000 inside [0, 2000): 350 + 1450 = 1800 ms

    def test_a_blink_and_a_fixation_without_a_position_do_not_end_a_visit(self):
        r = self.one([still("R", self.R, 0.0, 5000.0)], self.FIX, blinks=[(120.0, 180.0), (310.0, 390.0)])["areas"][0]
        self.assertEqual((r["visits"], r["revisits"]), (1, 0))

    def test_a_fixation_outside_the_picture_is_not_in_and_ends_a_visit(self):
        # a fixation at x = -30 (finite, outside the picture) between two fixations in an area that reaches outside the picture
        wide = still("W", S(-100, 100, 200, 200), 0.0, 5000.0)
        fixes = [(0.0, 100.0, 150.0, 150.0, 100.0), (200.0, 300.0, -30.0, 150.0, 100.0), (400.0, 500.0, 150.0, 150.0, 100.0)]
        r = self.one([wide], fixes)["areas"][0]
        self.assertEqual((r["total_fixations"], r["fixations_while_present"], r["visits"], r["revisits"]), (2, 2, 2, 1))

    def test_a_fixation_centre_on_the_edge_of_the_picture_follows_the_rule_of_the_samples(self):
        # the picture is 640 x 480; a centre counts when 0 <= x < 640 and 0 <= y < 480 (a centre ON the right or lower edge is outside, as for a gaze sample). The area
        # reaches well outside the picture (x -100..700, y -100..500), so every centre below lies inside the outline and only the picture rule separates them.
        wide = still("W", S(-100, -100, 700, 500), 0.0, 5000.0)
        fixes = [(0.0, 50.0, 0.0, 100.0, 50.0),             # x = 0: the left edge is inside the picture                      -> IN
                 (100.0, 150.0, 640.0, 100.0, 50.0),        # x = 640 = the width: outside the picture                       -> not in
                 (200.0, 250.0, 100.0, 480.0, 50.0),        # y = 480 = the height: outside                                    -> not in
                 (300.0, 350.0, -0.5, 100.0, 50.0),         # half a pixel left of the picture                                -> not in
                 (400.0, 450.0, 100.0, -0.5, 50.0),         # half a pixel above it                                           -> not in
                 (500.0, 550.0, 639.5, 479.5, 50.0)]        # the last pixel of the picture                                  -> IN
        res = self.one([wide], fixes)
        r = res["areas"][0]
        # 6 fixations start in the stretch; 2 have their centre in the picture (and the area is in view for all); both are inside the outline: IN. Between them four
        # fixations that are not IN, so there are two visits and one revisit. Total duration 2 * 50 = 100, average 50, first start 0, zero 0.
        self.assertEqual((res["fixations_in_window"], r["fixations_while_present"], r["total_fixations"], r["visits"], r["revisits"]), (6, 2, 2, 2, 1))
        self.assertAlmostEqual(r["total_fixation_duration_ms"], 100.0, places=9)
        self.assertAlmostEqual(r["average_fixation_duration_ms"], 50.0, places=9)
        self.assertEqual((r["ttff_zero_ms"], r["time_to_first_fixation_ms"]), (0.0, 0.0))
        # the dots of the heat map are the same fixations: none outside the picture, as many as total_fixations
        dots = aoi.heat_map(self.sess(fixes), wide, 0.0, 2000.0)["fixations"]
        self.assertEqual([(d["x"], d["y"]) for d in dots], [(0.0, 100.0), (639.5, 479.5)])
        self.assertEqual(len(dots), r["total_fixations"])

    def test_durations_too_large_to_add_up_leave_the_total_and_the_average_empty_with_a_sentence(self):
        # a damaged table: two IN fixations of 1e308 ms each (finite, so the table keeps them); their sum does not fit in a float. Nothing returned may be infinite.
        big = [(0.0, 100.0, 150.0, 150.0, 1e308), (200.0, 300.0, 150.0, 150.0, 1e308)]
        res = self.one([still("R", self.R, 0.0, 5000.0)], big)
        r = res["areas"][0]
        self.assertEqual((r["total_fixations"], r["visits"]), (2, 1))
        self.assertIsNone(r["total_fixation_duration_ms"])
        self.assertIsNone(r["average_fixation_duration_ms"])
        self.assertIn("A value was too large to add up, so one number is left out.", res["notes"])
        import json
        json.dumps(res, allow_nan=False)                                                   # raises for a NaN or an infinity
        # one such fixation alone fits (1e308 < 1.8e308): its own numbers are there, and there is no sentence
        res = self.one([still("R", self.R, 0.0, 5000.0)], big[:1])
        self.assertEqual((res["areas"][0]["total_fixation_duration_ms"], res["areas"][0]["average_fixation_duration_ms"]), (1e308, 1e308))
        self.assertNotIn("A value was too large to add up, so one number is left out.", res["notes"])

    def test_nothing_in_the_area(self):
        r = self.one([still("H", S(300, 300, 400, 400), 0.0, 5000.0)], self.FIX)["areas"][0]
        self.assertEqual((r["fixations_while_present"], r["total_fixations"], r["visits"], r["revisits"], r["total_fixation_duration_ms"]), (5, 0, 0, 0, 0.0))
        self.assertIsNone(r["average_fixation_duration_ms"])
        self.assertIsNone(r["time_to_first_fixation_ms"])
        self.assertEqual(r["ttff_zero_ms"], 0.0)

    def test_time_to_first_fixation_and_its_zero(self):
        R5 = still("R", self.R, 0.0, 5000.0)
        # whole stretch: the area is in view from 0, the stretch starts at 0, the first fixation in it starts at 0 -> 0
        r = self.one([R5], self.FIX)["areas"][0]
        self.assertEqual((r["ttff_zero_ms"], r["time_to_first_fixation_ms"]), (0.0, 0.0))
        # the stretch starts at 150: zero = 150; F1 started before the stretch (not counted); the first fixation in the stretch is F2 at 200 -> 50
        r = self.one([R5], self.FIX, t0=150.0)["areas"][0]
        self.assertEqual((r["ttff_zero_ms"], r["time_to_first_fixation_ms"]), (150.0, 50.0))
        # the area comes into view at 450: zero = 450 (the later of the stretch start 0 and the first moment in view). F4 (start 600) is the first fixation at a
        # moment when it is in view (middle 650): 600 - 450 = 150
        late = area("late", [(450, self.R), (5000, self.R)])
        without_f3 = self.FIX[:2] + self.FIX[3:]
        r = self.one([late], without_f3)["areas"][0]
        self.assertEqual((r["ttff_zero_ms"], r["time_to_first_fixation_ms"], r["total_fixations"]), (450.0, 150.0, 2))        # F4 and F6; F1, F2 came before
        # with F3 = (400..500) back in: its middle 450 is the first instant of the area (closed: in view), the centre is inside -> F3 is the first IN fixation, its start
        # 400 is before the zero 450, so 400 - 450 = -50 is given as 0 (see also the next test)
        r = self.one([late], self.FIX)["areas"][0]
        self.assertEqual((r["ttff_zero_ms"], r["time_to_first_fixation_ms"], r["total_fixations"]), (450.0, 0.0, 3))

    def test_a_fixation_that_began_before_the_area_appeared_gives_zero_not_a_negative_time(self):
        late = area("late", [(450, self.R), (5000, self.R)])
        fixes = [(400.0, 600.0, 150.0, 150.0, 200.0), (800.0, 900.0, 150.0, 150.0, 100.0)]
        # the first fixation starts at 400, its middle (500) is after the area came into view (450): in. 400 - 450 = -50 -> 0.
        r = self.one([late], fixes)["areas"][0]
        self.assertEqual((r["total_fixations"], r["ttff_zero_ms"], r["time_to_first_fixation_ms"]), (2, 450.0, 0.0))
        # only the second one: 800 - 450 = 350
        r = self.one([late], fixes[1:])["areas"][0]
        self.assertEqual((r["total_fixations"], r["time_to_first_fixation_ms"]), (1, 350.0))

    def test_the_fixation_is_tested_at_its_middle_not_at_its_start_or_end(self):
        # the area moves from x 0..100 (t = 0) to x 200..300 (t = 1000): at t = 500 it covers x 100..200, at t = 400 x 80..180, at t = 600 x 120..220.
        # all four fixations have their middle at 500 ms:
        #   (400 .. 600, x = 190): out at the start (80..180), in at the middle and at the end -> IN
        #   (410 .. 590, x = 110): in at the start and the middle, out at the end (120..220) -> IN
        #   (420 .. 580, x = 90):  in at the start (80..180) but out at the middle (100..200) -> NOT in
        #   (430 .. 570, x = 210): out at the middle, in at the end (120..220) -> NOT in
        m = area("M", [(0, S(0, 0, 100, 100)), (1000, S(200, 0, 300, 100))])
        fixes = [(400.0, 600.0, 190.0, 50.0, 200.0), (410.0, 590.0, 110.0, 50.0, 180.0), (420.0, 580.0, 90.0, 50.0, 160.0), (430.0, 570.0, 210.0, 50.0, 140.0)]
        r = self.one([m], fixes)["areas"][0]
        self.assertEqual((r["fixations_while_present"], r["total_fixations"], r["visits"]), (4, 2, 1))
        self.assertAlmostEqual(r["total_fixation_duration_ms"], 380.0, places=9)
        self.assertAlmostEqual(r["average_fixation_duration_ms"], 190.0, places=9)
        # a stretch that starts after these fixations began counts none of them
        self.assertEqual(self.one([m], fixes, t0=450.0)["areas"][0]["total_fixations"], 0)

    def test_overlapping_areas_both_count_a_fixation(self):
        a, b = still("a", S(100, 100, 200, 200), 0.0, 5000.0), still("b", S(150, 150, 250, 250), 0.0, 5000.0)
        res = self.one([a, b], [(0.0, 100.0, 175.0, 175.0, 100.0)])
        self.assertEqual([r["total_fixations"] for r in res["areas"]], [1, 1])

    def test_the_heat_map_lists_the_fixations_that_are_in(self):
        hm = aoi.heat_map(self.sess(self.FIX), still("R", self.R, 0.0, 5000.0), 0.0, 2000.0)
        # F1 F2 F3 F4 F6 are in (F5 has no position); the dots keep the fixation's own centre and duration
        self.assertEqual(hm["fixations"], [{"x": 150.0, "y": 150.0, "duration_ms": 100.0}] * 5)
        moved = list(self.FIX)
        moved[2] = (400.0, 500.0, 50.0, 50.0, 100.0)
        hm = aoi.heat_map(self.sess(moved), still("R", self.R, 0.0, 5000.0), 0.0, 2000.0)
        self.assertEqual(len(hm["fixations"]), 4)
        # more than MAX_FIXATION_DOTS in fixations: thinned evenly. 3000 fixations in a row, the k-th lasting k + 1 ms: the kept ones are numbers 0, 2, 4 ... (k * 3000 // 1500)
        many = [(10.0 * k, 10.0 * k + 5.0, 150.0, 150.0, k + 1.0) for k in range(3000)]
        s = make_session(self.GAZE, many, duration_ms=40000.0)
        hm = aoi.heat_map(s, still("R", self.R, 0.0, 40000.0), 0.0, 40000.0)
        self.assertEqual(len(hm["fixations"]), aoi.MAX_FIXATION_DOTS)
        self.assertEqual([d["duration_ms"] for d in hm["fixations"][:3]], [1.0, 3.0, 5.0])
        self.assertEqual(hm["fixations"][-1]["duration_ms"], 2999.0)
        self.assertEqual(aoi.compute(s, [still("R", self.R, 0.0, 40000.0)], 0.0, 40000.0)["areas"][0]["total_fixations"], 3000)

    def test_a_table_without_positions_counts_nothing(self):
        s = self.sess(self.FIX)
        s.neon.intervals = lambda kind: types.SimpleNamespace(t0_ms=array.array("d", [0.0, 200.0]), t1_ms=array.array("d", [100.0, 300.0]), extra={}) if kind == "fixations" \
            else interval_table([], ("duration_ms",) if kind == "blinks" else ("amplitude_deg", "peak_velocity_px_s"))
        res = aoi.compute(s, [still("R", self.R, 0.0, 5000.0)], 0.0, 2000.0)
        self.assertEqual((res["fixations_in_window"], res["areas"][0]["total_fixations"], res["areas"][0]["fixations_while_present"]), (2, 0, 0))


class Compile(unittest.TestCase):
    def kf(self, t=0.0, points=None, **more):
        return {"t_ms": t, "gap_after": False, "points": points if points is not None else S(0, 0, 10, 10), **more}

    def doc(self, keyframes, **more):
        return {"id": "ab12", "label": "Door", "keyframes": keyframes, **more}

    def bad(self, raw, needle):
        with self.assertRaises(ValueError) as cm:
            aoi.compile_area(raw)
        self.assertIn(needle, str(cm.exception))

    def test_what_the_arithmetic_needs_is_checked_with_a_plain_sentence(self):
        self.bad(self.doc([]), "needs at least one keyframe")
        self.bad({"label": "x", "keyframes": [self.kf()]}, "needs an id")
        self.bad(self.doc([self.kf(t=NAN)]), "no valid time")
        self.bad(self.doc([self.kf(t=True)]), "no valid time")
        self.bad(self.doc([self.kf(t=math.inf)]), "no valid time")
        self.bad(self.doc([self.kf(t=1.0), self.kf(t=1.0)]), "in time order")
        self.bad(self.doc([self.kf(t=2.0), self.kf(t=1.0)]), "in time order")
        self.bad(self.doc([self.kf(points=[[0, 0], [1, 1]])]), "between 3 and 24 corner points")
        self.bad(self.doc([self.kf(points=[[i, i * i] for i in range(25)])]), "between 3 and 24 corner points")
        self.bad(self.doc([self.kf(), self.kf(t=1.0, points=[[0, 0], [1, 0], [1, 1], [0, 1], [5, 5]])]), "same number of corner points")
        self.bad(self.doc([self.kf(points=[[0, 0], [1, NAN], [1, 1]])]), "not a pair of ordinary numbers")
        self.bad(self.doc([self.kf(points=[[0, 0], [1, True], [1, 1]])]), "not a pair of ordinary numbers")
        self.bad(self.doc([self.kf(points=[[0, 0], [1, 1e9], [1, 1]])]), "not a pair of ordinary numbers")
        self.bad(self.doc([self.kf(points=[[0, 0], [1, 1, 1], [1, 1]])]), "not a pair of ordinary numbers")
        self.bad(self.doc([self.kf(gap_after="no")]), "true or false")
        self.bad("area", "must have an id")
        self.bad(self.doc([self.kf()], label=5), "must be text")

    def test_the_edge_of_what_is_allowed_compiles(self):
        a = aoi.compile_area(self.doc([self.kf(points=[[i, i % 3] for i in range(24)]), self.kf(t=1e-3, points=[[i, 0] for i in range(24)])]))
        self.assertEqual((a.keyframes, a.n_points), (2, 24))
        self.assertIs(aoi.compile_area(a), a)
        self.assertEqual(aoi.compile_areas([a, self.doc([self.kf()])])[0], a)
        raw = self.doc([{"t_ms": 5, "points": S(0, 0, 1, 1)}])                              # gap_after left out = false; ints are fine
        self.assertEqual(aoi.compile_area(raw).gap, (False,))
        self.assertEqual(aoi.corner_weight(a), 3)
        self.assertEqual([aoi.corner_weight(self.doc([self.kf(points=[[i, i * i % 7] for i in range(n)])])) for n in (3, 8, 9, 16, 17, 24)], [1, 1, 2, 2, 3, 3])

    def test_the_document_limits_are_the_ones_of_the_plan(self):
        self.assertEqual((aoi.MAX_AREAS, aoi.MIN_POINTS, aoi.MAX_POINTS, aoi.MAX_DOCUMENT_BYTES, aoi.LABEL_MAX_CHARS), (30, 3, 24, 900_000, 60))
        self.assertEqual(aoi.coordinate_limits(640, 480), (-640.0, 1280.0, -480.0, 960.0))

    def test_the_input_is_not_changed(self):
        raw = self.doc([self.kf(), self.kf(t=5.0)])
        before = copy.deepcopy(raw)
        a = aoi.compile_area(raw)
        raw["keyframes"][0]["points"][0][0] = 99.0
        self.assertEqual(a.xs[0][0], 0.0)                                                   # the compiled area owns its numbers
        self.assertNotEqual(raw, before)


# ---------------------------------------------------------------------------------------------------------------------------------
# 3. the independent oracle on seeded random cases
# ---------------------------------------------------------------------------------------------------------------------------------
def f32(v):
    return array.array("f", [v])[0]


def random_shape(rnd, W, H, n):
    cx, cy = rnd.uniform(0.15 * W, 0.85 * W), rnd.uniform(0.15 * H, 0.85 * H)
    r = rnd.uniform(0.07, 0.3) * min(W, H)
    angles = sorted(rnd.uniform(0, 2 * math.pi) for _ in range(n))
    pts = [[cx + r * rnd.uniform(0.5, 1.2) * math.cos(a), cy + r * rnd.uniform(0.5, 1.2) * math.sin(a)] for a in angles]
    if rnd.random() < 0.2:
        rnd.shuffle(pts)                                                                    # a self-intersecting shape
    return pts


def clamp_round(pts, W, H):
    return [[round(min(max(p[0], -W), 2 * W), 1), round(min(max(p[1], -H), 2 * H), 1)] for p in pts]


def drift(rnd, pts, W, H):
    dx, dy = rnd.uniform(-0.15 * W, 0.15 * W), rnd.uniform(-0.15 * H, 0.15 * H)
    return [[p[0] + dx + rnd.uniform(-0.03, 0.03) * W, p[1] + dy + rnd.uniform(-0.03, 0.03) * H] for p in pts]


def make_case(seed):
    """(areas, rows, fixations, W, H, duration_ms, (t0, t1) as asked for): rows = (t, x, y, worn, blink) with float32 positions."""
    rnd = random.Random(seed)
    W, H = rnd.choice([(640, 480), (1600, 1200)])
    period = rnd.choice([5.0, 10.0])
    duration = round(rnd.uniform(4000.0, 7000.0), 3)                                       # whole nanoseconds, as the recording length of a session is
    times, t = [], rnd.uniform(0.0, period)
    while t < duration:
        times.append(round(t, 3))
        t += period * rnd.uniform(0.9, 1.1) + (rnd.uniform(60.0, 500.0) if rnd.random() < 0.003 else 0.0)        # now and then a hole in the data
    areas = []
    for a in range(rnd.randint(1, 3)):
        n = rnd.randint(3, 8)
        kts = {round(rnd.uniform(-0.2 * duration, 1.2 * duration), 3) for _ in range(rnd.randint(1, 6))}
        kts = sorted(rnd.choice(times) if rnd.random() < 0.3 else k for k in kts)                       # some keyframes exactly at a sample time
        pts = clamp_round(random_shape(rnd, W, H, n), W, H)
        kfs = []
        for k in kts:
            if kfs and rnd.random() >= 0.25:
                pts = clamp_round(drift(rnd, pts, W, H), W, H)                                          # (else: the same shape again: a static pair)
            kfs.append({"t_ms": k, "gap_after": rnd.random() < 0.25, "points": copy.deepcopy(pts)})
        areas.append({"id": f"ar{a}x", "label": f"Area {a}", "keyframes": kfs})

    def centre_of(t):
        a = rnd.choice(areas)
        poly = aoi_oracle.shape_at(a["keyframes"], t)
        return (sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)) if poly else None

    rows, anchor, left, worn_left, blink_left, off_worn = [], (W / 2, H / 2), 0, 0, 0, False
    for t in times:
        if left <= 0:
            left = rnd.randint(30, 120)
            anchor = (centre_of(t) if rnd.random() < 0.6 else None) or (rnd.uniform(0, W), rnd.uniform(0, H))
        left -= 1
        x, y = anchor[0] + rnd.gauss(0, 0.04 * min(W, H)), anchor[1] + rnd.gauss(0, 0.04 * min(W, H))
        u = rnd.random()
        if u < 0.05:                                                                            # right at an outline: a corner or a point on an edge, nudged by 0, 0.25, 1 or 3 px
            a = rnd.choice(areas)
            poly = aoi_oracle.shape_at(a["keyframes"], t)
            if poly:
                i = rnd.randrange(len(poly))
                (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
                s = rnd.choice([0.0, 1.0, rnd.random()])
                x, y = x1 + s * (x2 - x1), y1 + s * (y2 - y1)
                nx, ny = rnd.choice([(1, 0), (0, 1), (-1, 0), (0, -1)])
                off = rnd.choice([0.0, 0.25, 1.0, 3.0])
                x, y = x + nx * off, y + ny * off
        elif u < 0.07:
            x = -rnd.uniform(1.0, 40.0) if rnd.random() < 0.5 else W + rnd.uniform(0.0, 40.0)           # outside the picture
        elif u < 0.073:
            x = NAN
        if worn_left <= 0 and rnd.random() < 0.002:
            worn_left, off_worn = rnd.randint(20, 100), True
        if blink_left <= 0 and rnd.random() < 0.006:
            blink_left = rnd.randint(15, 40)
        worn = 0 if worn_left > 0 else 1
        blink = 1 if blink_left > 0 else 0
        worn_left -= 1
        blink_left -= 1
        rows.append((t, f32(x), f32(y), worn, blink))
    fixations, s = [], rnd.uniform(-200.0, 300.0)
    while s < duration:
        d = rnd.uniform(100.0, 400.0)
        c = centre_of(s + d / 2) if rnd.random() < 0.6 else None
        cx, cy = c or (rnd.uniform(0, W), rnd.uniform(0, H))
        v = rnd.random()
        if v < 0.05:
            cx = cy = NAN
        elif v < 0.1:
            cx = -rnd.uniform(1.0, 30.0)
        fixations.append((round(s, 3), round(s + d, 3), cx, cy, round(d, 3)))
        s += d + rnd.uniform(20.0, 200.0)
    while True:
        t0 = rnd.uniform(-500.0, 0.6 * duration)
        t1 = t0 + rnd.uniform(500.0, duration)
        if min(t1, duration) - max(t0, 0.0) > 100.0:
            break
    return areas, rows, [f for f in fixations if f[0] >= 0.0], W, H, duration, (t0, t1)


class OracleAgreement(unittest.TestCase):
    CASES = 200

    def test_the_engine_agrees_with_the_independent_oracle_on_200_random_cases(self):
        totals = {"present": 0, "hits": 0, "ambiguous": 0, "fix_in": 0, "visits": 0, "cases_with_fix_ambiguity": 0, "ttff": 0, "heat": 0, "areas": 0}
        for seed in range(self.CASES):
            areas, rows, fixations, W, H, duration, (t0, t1) = make_case(seed)
            gz = gaze_table(rows, W, H)
            sess = make_session(gz, fixations, duration_ms=duration)
            read_back = [(t, x, y, w, b) for t, x, y, w, b in zip(gz.t_ms, gz.x, gz.y, gz.worn, gz.blink)]       # the float32 values the engine reads
            c0, c1 = max(t0, 0.0), min(t1, duration)                                                           # the oracle cuts the stretch itself
            orc = aoi_oracle.oracle(areas, read_back, fixations, W, H, c0, c1)
            index = aoi.build_index(sess)
            res = aoi.compute(sess, areas, t0, t1, index)
            where = f"seed {seed}"
            self.assertAlmostEqual(index.cap_ms, orc["cap_ms"], places=9, msg=where)
            self.assertEqual((res["window"]["t0_ms"], res["window"]["t1_ms"]), (c0, c1), where)
            self.assertEqual((res["gaze"]["samples"], res["gaze"]["valid"]), (orc["n_all"], orc["n_valid"]), where)
            self.assertEqual(res["fixations_in_window"], sum(1 for f in fixations if c0 <= f[0] < c1), where)
            for k, (a, got, o) in enumerate(zip(areas, res["areas"], orc["areas"])):
                w = f"{where} area {k}"
                totals["areas"] += 1
                # counts that need no slack
                self.assertEqual(got["valid_samples_present"], o["present_samples"], w)
                self.assertAlmostEqual(got["present_s"] * 1000.0, o["present_ms"], places=6, msg=w)
                self.assertLessEqual(abs(o["present_ticks"] - o["present_ms"]), o["n_runs"] + 1e-6, w)          # the 1 ms stepping agrees with the exact time to one tick per run
                self.assertEqual(got["ttff_zero_ms"] is None, o["zero"] is None, w)
                if o["zero"] is not None:
                    self.assertAlmostEqual(got["ttff_zero_ms"], o["zero"], places=9, msg=w)
                    if o["first_run_ms"] >= 1.0:                                                       # the first piece in view holds a tick: the 1 ms stepping finds its start to a tick
                        self.assertTrue(0.0 <= o["zero_tick"] - o["zero"] < 1.0 + 1e-9, (w, o["zero"], o["zero_tick"]))
                # hits: exact unless a sample lies within 1e-6 px of the outline (reported by the oracle)
                self.assertLessEqual(abs(got["hit_samples"] - o["hits"]), o["ambiguous"], w)
                self.assertAlmostEqual(got["dwell_ms"], o["dwell"], delta=o["ambiguous_weight"] + 1e-6, msg=w)
                self.assertLessEqual(abs(o["dwell_ticks"] - o["dwell"]), o["hit_groups"] + o["ambiguous_weight"] + 1e-6, w)     # the weights are what 1 ms stepping integrates
                self.assertEqual(got["share_of_view_in_area"], got["hit_samples"] / got["valid_samples_present"] if got["valid_samples_present"] else None, w)
                self.assertEqual(got["gaze_share_fraction"], got["hit_samples"] / orc["n_valid"] if orc["n_valid"] else None, w)
                totals["present"] += o["present_samples"]
                totals["hits"] += o["hits"]
                totals["ambiguous"] += o["ambiguous"]
                # fixations
                if o["fix_ambiguous"]:
                    totals["cases_with_fix_ambiguity"] += 1
                else:
                    self.assertEqual(got["fixations_while_present"], o["fix_present"], w)
                    self.assertEqual(got["total_fixations"], o["fix_in"], w)
                    self.assertAlmostEqual(got["total_fixation_duration_ms"], o["fix_total"], places=9, msg=w)
                    self.assertEqual(got["visits"], o["visits"], w)
                    self.assertEqual(got["revisits"], max(0, o["visits"] - 1), w)
                    self.assertEqual(got["time_to_first_fixation_ms"] is None, o["fix_first"] is None or o["zero"] is None, w)
                    if got["time_to_first_fixation_ms"] is not None:
                        self.assertAlmostEqual(got["time_to_first_fixation_ms"], max(0.0, o["fix_first"] - o["zero"]), places=9, msg=w)
                        totals["ttff"] += 1
                    self.assertEqual(got["average_fixation_duration_ms"] is None, o["fix_in"] == 0, w)
                    totals["fix_in"] += o["fix_in"]
                    totals["visits"] += o["visits"]
                # the scan and the per-point function give the same answer for every valid sample of the stretch (the hot path against the public one)
                if seed % 4 == 0:
                    ca = aoi.compile_area(a)
                    brute = sum(1 for (t, x, y, wn, bl) in read_back if c0 <= t < c1 and aoi_oracle.is_valid((t, x, y, wn, bl), W, H) and aoi.contains(ca, t, x, y))
                    self.assertEqual(brute, got["hit_samples"], w)
                    # the heat map of the area: the same hits, binned the way metrics.gaze_density bins
                    hm = aoi.heat_map(sess, a, t0, t1, (16, 12), index)
                    self.assertEqual(hm["n"], got["hit_samples"], w)
                    self.assertEqual(sum(map(sum, hm["counts"])), got["hit_samples"], w)
                    if not o["ambiguous"]:
                        grid = [[0] * 16 for _ in range(12)]
                        for i in o["hit_ids"]:
                            grid[min(11, int(read_back[i][2] * 12 / H))][min(15, int(read_back[i][1] * 16 / W))] += 1
                        self.assertEqual(hm["counts"], grid, w)
                        totals["heat"] += 1
        # the slack must not be able to hide anything: boundary samples are rare, and the cases are not trivial
        self.assertLess(totals["ambiguous"], 0.01 * totals["present"] + 5, totals)
        self.assertGreater(totals["hits"], 3000, totals)
        self.assertGreater(totals["fix_in"], 150, totals)
        self.assertGreater(totals["visits"], 100, totals)
        self.assertGreater(totals["ttff"], 100, totals)
        self.assertGreater(totals["heat"], 50, totals)
        self.assertLess(totals["cases_with_fix_ambiguity"], 0.05 * totals["areas"] + 1, totals)
        print(f"\n  oracle: {totals}", flush=True)

    def test_the_cases_are_deterministic_and_contain_what_they_should(self):
        a1, r1, f1, *_ = make_case(11)
        a2, r2, f2, *_ = make_case(11)
        self.assertEqual(repr((a1, r1, f1)), repr((a2, r2, f2)))                            # (repr: the fixations hold NaN, and NaN != NaN)
        # across the seeds: blink samples, glasses off, positions outside the picture, a keyframe exactly at a sample time and gaps are all present
        kinds = {"blink": 0, "off": 0, "outside": 0, "nan": 0, "on_sample_time": 0, "gap": 0, "static_pair": 0, "hole": 0}
        for seed in range(0, 200, 5):
            areas, rows, fixations, W, H, duration, _ = make_case(seed)
            kinds["blink"] += any(r[4] for r in rows)
            kinds["off"] += any(not r[3] for r in rows)
            kinds["outside"] += any(not math.isnan(r[1]) and not 0 <= r[1] < W for r in rows)
            kinds["nan"] += any(math.isnan(r[1]) for r in rows)
            times = {r[0] for r in rows}
            kinds["on_sample_time"] += any(k["t_ms"] in times for a in areas for k in a["keyframes"])
            kinds["gap"] += any(k["gap_after"] for a in areas for k in a["keyframes"][:-1])
            kinds["static_pair"] += any(x["points"] == y["points"] for a in areas for x, y in zip(a["keyframes"], a["keyframes"][1:]))
            gaps = [b[0] - a[0] for a, b in zip(rows, rows[1:])]
            kinds["hole"] += max(gaps) > 50.0
        for name, n in kinds.items():
            self.assertGreaterEqual(n, 5, (name, kinds))


# ---------------------------------------------------------------------------------------------------------------------------------
# 4. a synthetic export with a closed-form gaze path
# ---------------------------------------------------------------------------------------------------------------------------------
class SyntheticExport(unittest.TestCase):
    """build_export_zip with the gaze table REPLACED by rows from a closed-form path (the circle of tools/make_synthetic_video.py). Every expectation is worked out
    from the replacement rows; the generator's own truth for the gaze (gaze_x, gaze_y) is not used, because it no longer describes the file. The fixations table is
    the generator's and untouched, so its truth (exp['fixations']) still describes it."""

    @classmethod
    def setUpClass(cls):
        cls.old_scene = synthetic.SCENE_SIZE
        synthetic.SCENE_SIZE = (640, 480)                                  # (where the generator puts its fixations; the picture the session reports comes from the video index)
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        # a video with a readable index of 640 x 480 (30 frames a second for 40 seconds): without one the session falls back to 1600 x 1200
        cls.exp = synthetic.build_export_zip(d / "base.zip", seconds=40, deflate=False, blink_cells="keep", video_bytes=tiny_mp4(40 * 30, 640, 480, 30))
        probe = Session.open(str(d / "base.zip"), tz="UTC")
        g = probe.neon.gaze()
        cls.W, cls.H = g.width_px, g.height_px
        assert (cls.W, cls.H) == (640, 480), (cls.W, cls.H)                # exit criterion 3: the picture really is 640 x 480, end to end
        e = cls.exp
        cls.t_ms = [(ns - e["start_ns"]) / 1e6 for ns in e["gaze_ns"]]
        cls.worn = list(e["gaze_worn"])
        cls.blink = [1 if b else 0 for b in e["gaze_blink"]]
        cls.rows = []                                                       # (ns, x, y, worn, blink) as written
        for i, ns in enumerate(e["gaze_ns"]):
            ts = cls.t_ms[i] / 1000.0
            if cls.blink[i]:
                x, y = 0.5 * cls.W + i % 7, 0.97 * cls.H - i % 5            # where the generator puts the (meaningless) position of a blink sample
            else:
                x, y = cls.W * (0.15 + 0.7 * ((ts / 6.0) % 1.0)), cls.H * 0.4 + 40.0 * math.sin(3.0 * ts)
            cls.rows.append((ns, round(x, 3), round(y, 3), cls.worn[i], cls.blink[i]))
        header = ",".join(synthetic.GAZE_HEADER)
        lines = [header]
        for i, (ns, x, y, w, b) in enumerate(cls.rows):
            lines.append(f"sect,rec,{ns},{x},{y},{x - 3:.3f},{y:.3f},{x + 3:.3f},{y:.3f},{w},,{b or ''},0.000,0.000")
        cls.gaze_csv = ("\n".join(lines) + "\n").encode("utf-8")
        synthetic.replace_member(d / "base.zip", d / "path.zip", "gaze.csv", cls.gaze_csv)
        nocol = [line.split(",") for line in cls.gaze_csv.decode("utf-8").splitlines()]
        k = nocol[0].index("blink id")
        synthetic.replace_member(d / "base.zip", d / "nocol.zip", "gaze.csv",
                                 ("\n".join(",".join(c for j, c in enumerate(r) if j != k) for r in nocol) + "\n").encode("utf-8"))
        cls.session = Session.open(str(d / "path.zip"), tz="UTC")
        cls.nocol = Session.open(str(d / "nocol.zip"), tz="UTC")
        cls.duration = metrics.recording_ms(cls.session)
        cls.index = aoi.build_index(cls.session)

    @classmethod
    def tearDownClass(cls):
        synthetic.SCENE_SIZE = cls.old_scene
        cls.tmp.cleanup()

    def f32_rows(self):
        return [(self.t_ms[i], f32(r[1]), f32(r[2]), r[3], r[4]) for i, r in enumerate(self.rows)]

    def expected_weights(self):
        """Each sample's weight from the replacement rows: the time to the next sample, at most max(20, 4 x median gap); the last sample the median gap."""
        gaps = [b - a for a, b in zip(self.t_ms, self.t_ms[1:])]
        med = statistics.median(gaps)
        cap = max(20.0, 4.0 * med)
        return [min(self.t_ms[i + 1] - self.t_ms[i], cap) if i + 1 < len(self.t_ms) else min(med, cap) for i in range(len(self.t_ms))]

    def test_the_replacement_has_what_the_tests_below_need(self):
        self.assertEqual((self.session.neon.gaze().width_px, self.session.neon.gaze().height_px), (640, 480))
        self.assertEqual(self.index.width_px, 640)
        self.assertEqual(aoi.compute(self.session, [], 0.0, 1000.0, self.index)["scene_px"], [640, 480])
        self.assertGreater(sum(self.blink), 40)                                           # blink samples exist
        self.assertGreater(sum(1 for w in self.worn if not w), 150)                       # the generator's second without the glasses (200 samples)
        self.assertEqual(len(self.session.neon.gaze().t_ms), len(self.rows))
        self.assertEqual(list(self.session.neon.gaze().blink), self.blink)

    def test_an_area_on_the_path_a_shifted_one_and_the_moving_one(self):
        W, H, T = self.W, self.H, self.duration
        rows = self.f32_rows()
        wts = self.expected_weights()
        valid = [i for i, r in enumerate(rows) if r[3] and not r[4] and 0 <= r[1] < W and 0 <= r[2] < H]
        # a rectangle around the whole path (x 0.1 W .. 0.9 W, y 0.4 H - 60 .. + 60) for the whole recording
        on_path = still("on_path", S(0.1 * W, 0.4 * H - 60, 0.9 * W, 0.4 * H + 60), 0.0, T)
        # the same rectangle moved down by 0.3 H: nowhere near the path
        away = still("away", S(0.1 * W, 0.7 * H - 60, 0.9 * W, 0.7 * H + 60), 0.0, T)
        # a box of +-50 x +-70 that rides on the path: the path is x = W (0.15 + 0.7 t / 6 s) for t in 0 .. 6 s (then it starts again), so two keyframes 0 and 6000 ms
        cx0, cx1, cy = 0.15 * W, 0.85 * W, 0.4 * H
        riding = area("riding", [(0.0, S(cx0 - 50, cy - 70, cx0 + 50, cy + 70)), (6000.0, S(cx1 - 50, cy - 70, cx1 + 50, cy + 70))])
        res = aoi.compute(self.session, [on_path, away, riding], 0.0, T, self.index)
        r_on, r_away, r_ride = res["areas"]
        self.assertEqual(r_on["hit_samples"], len(valid))                                  # every valid sample is on the path; hit rate 1
        self.assertEqual((r_on["valid_samples_present"], r_on["share_of_view_in_area"]), (len(valid), 1.0))
        self.assertAlmostEqual(r_on["dwell_ms"], sum(wts[i] for i in valid), places=6)
        self.assertEqual((r_away["hit_samples"], r_away["dwell_ms"], r_away["share_of_view_in_area"]), (0, 0.0, 0.0))
        # the riding box: the valid samples with 0 <= t <= 6000 ms (the run is closed at 6000), nothing after
        ride_expected = [i for i in valid if 0.0 <= self.t_ms[i] <= 6000.0]
        self.assertGreater(len(ride_expected), 500)
        self.assertEqual(r_ride["hit_samples"], len(ride_expected))
        self.assertEqual(r_ride["valid_samples_present"], len(ride_expected))
        self.assertAlmostEqual(r_ride["present_s"], 6.0, places=9)
        self.assertAlmostEqual(r_ride["dwell_ms"], sum(wts[i] for i in ride_expected), places=6)
        # the same box standing still in the middle of the path (x = 0.5 W, which the path passes at 3 s: the first 6 s period) catches only the short time the path
        # needs to cross it: fewer than half of what the box that rides along catches. (The path moves 0.7 W in 6 s, so the 100 px box is crossed in 100 / (0.7 W / 6 s)
        # = 1.34 s on a 640 px picture, 22 % of the 6 s; on the 1600 px picture it was 0.54 s, 9 %.)
        cxm = 0.5 * W
        still_box = still("still_box", S(cxm - 50, cy - 70, cxm + 50, cy + 70), 0.0, 6000.0)
        r_still = aoi.compute(self.session, [still_box], 0.0, T, self.index)["areas"][0]
        in_box = [i for i in ride_expected if cxm - 50 <= rows[i][1] < cxm + 50 and cy - 70 <= rows[i][2] < cy + 70]
        self.assertEqual(r_still["hit_samples"], len(in_box))
        self.assertGreater(r_still["hit_samples"], 0)
        self.assertLess(r_still["hit_samples"], r_ride["hit_samples"] // 2)

    def test_blink_samples_inside_the_outline_give_exactly_zero_hits(self):
        W, H, T = self.W, self.H, self.duration
        rows = self.f32_rows()
        # the area around where the generator puts the position of a blink sample: x 0.5 W .. 0.5 W + 6, y 0.97 H - 4 .. 0.97 H
        box = still("blink_spot", S(0.5 * W - 5, 0.97 * H - 10, 0.5 * W + 10, 0.97 * H + 5), 0.0, T)
        inside_blink = [i for i, r in enumerate(rows) if r[4] and box["keyframes"][0]["points"][0][0] <= r[1] < box["keyframes"][0]["points"][1][0]
                        and box["keyframes"][0]["points"][0][1] <= r[2] < box["keyframes"][0]["points"][2][1]]
        self.assertGreater(len(inside_blink), 40)                                         # the blink samples really lie inside the outline ...
        res = aoi.compute(self.session, [box], 0.0, T, self.index)
        r = res["areas"][0]
        self.assertEqual((r["hit_samples"], r["dwell_ms"]), (0, 0.0))                     # ... and none counts
        self.assertEqual(r["valid_samples_present"] > 0, True)
        hm = aoi.heat_map(self.session, box, 0.0, T, (16, 12), self.index)
        self.assertEqual((hm["n"], hm["max"]), (0, 0))
        # the same export without a blink column: the blink samples (worn, finite, inside the picture) are ordinary samples and now they hit
        worn_blinks = [i for i in inside_blink if rows[i][3]]
        idx2 = aoi.build_index(self.nocol)
        self.assertIsNone(getattr(self.nocol.neon.gaze(), "blink", None))
        r2 = aoi.compute(self.nocol, [box], 0.0, T, idx2)["areas"][0]
        self.assertEqual(r2["hit_samples"], len(worn_blinks))
        self.assertGreater(r2["hit_samples"], 0)

    def test_the_whole_picture_excludes_the_glasses_off_stretch_and_the_blinks(self):
        W, H, T = self.W, self.H, self.duration
        rows = self.f32_rows()
        wts = self.expected_weights()
        full = still("full", S(-10, -10, W + 10, H + 10), 0.0, T)
        res = aoi.compute(self.session, [full], 0.0, T, self.index)
        valid = [i for i, r in enumerate(rows) if r[3] and not r[4] and 0 <= r[1] < W and 0 <= r[2] < H]
        n_off = sum(1 for r in rows if not r[3])
        self.assertGreater(n_off, 150)
        self.assertEqual(res["gaze"], {"samples": len(rows), "valid": len(valid)})
        self.assertLess(len(valid), len(rows) - n_off + 1)
        r = res["areas"][0]
        self.assertEqual(r["hit_samples"], len(valid))
        self.assertAlmostEqual(r["dwell_ms"], sum(wts[i] for i in valid), places=6)
        # none of the glasses-off samples and none of the blink samples is among them: the count is smaller than "worn" by at least the number of blink samples that are worn
        worn_blink = sum(1 for r_ in rows if r_[3] and r_[4])
        self.assertEqual(len(valid), sum(1 for r_ in rows if r_[3]) - worn_blink)
        # the stretch of the glasses off: a window that holds only it has no valid sample at all
        off = [i for i, r_ in enumerate(rows) if not r_[3]]
        res2 = aoi.compute(self.session, [full], self.t_ms[off[0]], self.t_ms[off[-1]] + 0.001, self.index)
        self.assertEqual(res2["gaze"]["valid"], 0)
        self.assertEqual(res2["areas"][0]["hit_samples"], 0)
        self.assertTrue(any("No gaze sample in this stretch could be placed on the picture" in n for n in res2["notes"]), res2["notes"])

    def test_the_window_block_and_the_counts_equal_those_of_metrics(self):
        full = still("full", S(-10, -10, self.W + 10, self.H + 10), 0.0, self.duration)
        T = self.duration
        for t0, t1 in ((0.0, T), (5000.0, 12000.5), (-100.0, 3000.0), (T - 1000.0, T + 5000.0), (T + 10.0, T + 100.0), (12345.678, 23456.789)):
            mine = aoi.compute(self.session, [full], t0, t1, self.index)
            theirs = metrics.compute(self.session, t0, t1)
            self.assertEqual(mine["window"], theirs["window"], (t0, t1))
            self.assertEqual(mine["gaze"]["samples"], theirs["eye"]["gaze_samples"], (t0, t1))
            self.assertEqual(mine["fixations_in_window"], theirs["eye"]["fixations"]["count"], (t0, t1))
            gm = metrics.gaze_density(self.session, t0, t1)
            self.assertEqual(mine["gaze"]["valid"], gm["n"], (t0, t1))
            self.assertEqual(mine["areas"][0]["hit_samples"], gm["n"], (t0, t1))

    def test_the_heat_map_of_the_whole_picture_is_the_gaze_map(self):
        T = self.duration
        full = still("full", S(-10, -10, self.W + 10, self.H + 10), 0.0, T)
        for bins in ((32, 24), (4, 4), (128, 128), (7, 90)):
            hm = aoi.heat_map(self.session, full, 3000.0, 30000.0, bins, self.index)
            gm = metrics.gaze_density(self.session, 3000.0, 30000.0, bins)
            for key in ("width_px", "height_px", "bins", "n", "samples_total", "max", "counts"):
                self.assertEqual(hm[key], gm[key], (bins, key))
        for bad in ((3, 24), (32, 129), (32,), "32x24", (32.0, 24), (True, 24)):
            with self.assertRaises(ValueError):
                aoi.heat_map(self.session, full, 0.0, T, bad, self.index)

    def test_fixations_of_the_generators_table_are_tested_at_their_middle(self):
        e = self.exp
        W, H, T = self.W, self.H, self.duration
        fixes = [(f["start_ns"] - e["start_ns"]) / 1e6 for f in e["fixations"]]
        ends = [(f["end_ns"] - e["start_ns"]) / 1e6 for f in e["fixations"]]
        # a box around the centre of the 10th fixation, in view for the whole recording
        f10 = e["fixations"][9]
        box = still("f10", S(f10["x_px"] - 20, f10["y_px"] - 20, f10["x_px"] + 20, f10["y_px"] + 20), 0.0, T)
        res = aoi.compute(self.session, [box], 0.0, T, self.index)
        r = res["areas"][0]
        expected = [k for k, f in enumerate(e["fixations"]) if f10["x_px"] - 20 <= f["x_px"] < f10["x_px"] + 20 and f10["y_px"] - 20 <= f["y_px"] < f10["y_px"] + 20]
        self.assertIn(9, expected)
        self.assertEqual(r["total_fixations"], len(expected))
        self.assertAlmostEqual(r["total_fixation_duration_ms"], sum(e["fixations"][k]["duration_ms"] for k in expected), places=3)
        self.assertEqual(r["time_to_first_fixation_ms"], max(0.0, fixes[expected[0]] - 0.0))
        self.assertEqual(res["fixations_in_window"], len(e["fixations"]))
        self.assertEqual(r["fixations_while_present"], len(e["fixations"]))               # every fixation of the generator lies inside the picture
        self.assertTrue(all(ends[k] > fixes[k] for k in range(len(fixes))))


# ---------------------------------------------------------------------------------------------------------------------------------
# 5. speed and size on a two-hour recording
# ---------------------------------------------------------------------------------------------------------------------------------
def box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def tiny_mp4(frames: int, width: int, height: int, fps: int) -> bytes:
    """A made-up MP4 with only the boxes mp4probe reads (index before data): one video track of `frames` frames of width x height. The session takes the size of the
    picture from this index (neon.NeonExport.video_info); random bytes in place of a video give the 1600 x 1200 default. (The same builder as tests/test_server.py.)"""
    ts, dur = 1000, frames * 1000 // fps
    mvhd = box(b"mvhd", struct.pack(">IIIII", 0, 0, 0, ts, dur) + bytes(80))
    tkhd = box(b"tkhd", struct.pack(">I", 0) + bytes(72) + struct.pack(">II", width << 16, height << 16))
    mdhd = box(b"mdhd", struct.pack(">IIIII", 0, 0, 0, ts, dur) + bytes(4))
    hdlr = box(b"hdlr", struct.pack(">I", 0) + bytes(4) + b"vide" + bytes(12) + b"video\0")
    stsd = box(b"stsd", struct.pack(">II", 0, 1) + box(b"avc1", bytes(78)))
    stts = box(b"stts", struct.pack(">IIII", 0, 1, frames, ts // fps))
    minf = box(b"minf", box(b"stbl", stsd + stts))
    moov = box(b"moov", mvhd + box(b"trak", tkhd + box(b"mdia", mdhd + hdlr + minf)))
    return box(b"ftyp", b"isom" + bytes(4) + b"isomavc1") + moov + box(b"mdat", bytes(1000))


def two_hour_session():
    """200 Hz for two hours: 1.44 million samples, all valid, spread over the whole picture (so a big shape is hit by many and nothing is rejected cheaply)."""
    rnd = random.Random(5)
    n, T = 1_440_000, 7_200_000.0
    t = array.array("d", (5.0 * i for i in range(n)))
    x = array.array("f", (rnd.uniform(0.0, 1599.0) for _ in range(n)))
    y = array.array("f", (rnd.uniform(0.0, 1199.0) for _ in range(n)))
    g = types.SimpleNamespace(t_ms=t, x=x, y=y, worn=array.array("B", [1]) * n, width_px=1600, height_px=1200)
    starts = [300.0 * i for i in range(int(T / 300.0))]
    fix = [(s, s + 200.0, 800.0 + 300.0 * math.sin(s), 600.0 + 200.0 * math.cos(s), 200.0) for s in starts]       # a fixation every 0.3 s
    return make_session(g, fix, duration_ms=T)


def polygon(cx, cy, r, k, jitter, seed):
    rnd = random.Random(seed)
    return [[round(cx + r * math.cos(2 * math.pi * i / k) * (1 + jitter * rnd.uniform(-1, 1)), 1), round(cy + r * math.sin(2 * math.pi * i / k) * (1 + jitter * rnd.uniform(-1, 1)), 1)]
            for i in range(k)]


def moving(aid, k, nkf, cx, cy, r, jitter, T=7_200_000.0):
    """An area with nkf keyframes spread over the whole recording; the centre wanders by +-30 px."""
    return area(aid, [(i * T / (nkf - 1), polygon(cx + 30 * math.sin(i), cy + 30 * math.cos(i), r, k, jitter, i)) for i in range(nkf)])


class CountingList(list):
    """A list that counts how often it is walked through (the edge list of a static shape: one walk per sample that reaches the ray test)."""
    walks = 0

    def __iter__(self):
        type(self).walks += 1
        return super().__iter__()


class WorkCounts(unittest.TestCase):
    """What the timing ceilings of Speed cannot see: a loss of the bounding-box rejection, of the static fast path or of the bisect over the runs makes the hot
    path a constant factor slower, far below a ceiling that is 10 to 20 times the dev PC. These tests COUNT the work instead of timing it, so they do not depend
    on the PC: the ray tests that are run, and the runs that are looked at.

    The session: a grid of 40 x 30 = 1,200 samples on a 640 x 480 picture, x = 8 + 16 i (8 .. 632), y = 8 + 16 j (8 .. 472), 1 ms apart, all valid."""

    @classmethod
    def setUpClass(cls):
        rows = [(float(40 * j + i), 8.0 + 16.0 * i, 8.0 + 16.0 * j, 1, 0) for j in range(30) for i in range(40)]
        cls.session = make_session(gaze_table(rows), duration_ms=2000.0)
        cls.index = aoi.build_index(cls.session)

    def test_a_small_static_quad_walks_the_edges_for_the_samples_inside_its_box_only(self):
        quad = still("q", S(100, 100, 200, 200), 0.0, 2000.0)
        # the box test is inclusive: 100 <= x <= 200 holds for x = 104, 120, .. 200 (i = 6 .. 12: 7 columns), the same for y: 7 x 7 = 49 samples reach the ray test.
        # Inside the outline (x < 200, y < 200): i, j = 6 .. 11: 6 x 6 = 36 hits.
        counted = []

        def edges(xs, ys):
            out = CountingList(real_edges(xs, ys))
            counted.append(out)
            return out
        real_edges = aoi._edges
        CountingList.walks = 0
        with mock.patch.object(aoi, "_edges", edges), mock.patch.object(aoi, "_pip", side_effect=AssertionError("a static pair must not use the general test")):
            res = aoi.compute(self.session, [quad], 0.0, 2000.0, self.index)
        self.assertEqual(res["areas"][0]["hit_samples"], 36)
        self.assertEqual(CountingList.walks, 49)                                           # not 1,200: nothing outside the box is looked at again
        self.assertEqual(len(counted), 1)                                                   # the edges of the one pair are made once (no sample falls on the last keyframe)
        # a quad whose box holds no sample at all: not one walk
        CountingList.walks = 0
        empty = still("e", S(101, 101, 103, 103), 0.0, 2000.0)                              # no x = 8 + 16 i lies in 101 .. 103
        with mock.patch.object(aoi, "_edges", edges):
            self.assertEqual(aoi.compute(self.session, [empty], 0.0, 2000.0, self.index)["areas"][0]["hit_samples"], 0)
        self.assertEqual(CountingList.walks, 0)

    def test_a_moving_quad_tests_the_samples_inside_the_box_of_its_two_shapes_only(self):
        # the quad moves from x 100..200 to x 200..300 (y 100..200 throughout); the box of the pair is x 100..300, y 100..200: x = 104 .. 296 (i = 6 .. 18: 13 columns)
        # and y = 104 .. 200 (j = 6 .. 12: 7 rows) = 91 samples reach the interpolation and the ray test.
        moving_quad = area("m", [(0, S(100, 100, 200, 200)), (2000, S(200, 100, 300, 200))])
        calls = []
        real = aoi._pip

        def spy(xs, ys, x, y):
            calls.append(1)
            return real(xs, ys, x, y)
        with mock.patch.object(aoi, "_pip", spy):
            res = aoi.compute(self.session, [moving_quad], 0.0, 2000.0, self.index)
        self.assertEqual(len(calls), 91)
        self.assertGreater(res["areas"][0]["hit_samples"], 0)
        # the same quad standing still needs no interpolation and no general test at all (checked above); here the two keyframes differ, so the general test is used
        calls.clear()
        with mock.patch.object(aoi, "_pip", spy):
            aoi.contains(moving_quad, 500.0, 150.0, 150.0)
        self.assertEqual(len(calls), 1)

    def test_the_cost_of_a_stretch_does_not_grow_with_the_number_of_gaps_elsewhere(self):
        # 10,000 keyframes every 10 ms, each one leaving the picture after it: 10,000 runs of one instant each. The gaze: a sample every 5 ms (t = 0 .. 99,995), all
        # valid, at (50, 50), inside the shape.
        keyframes = [(10.0 * k, S(0, 0, 100, 100), True) for k in range(10_000)]
        flickering = area("f", keyframes, label="Flicker")
        rows = [(5.0 * i, 50.0, 50.0, 1, 0) for i in range(20_000)]
        session = make_session(gaze_table(rows), duration_ms=100_000.0)
        index = aoi.build_index(session)
        compiled = aoi.compile_area(flickering)
        self.assertEqual((len(compiled.runs), compiled.instant), (10_000, True))
        real = aoi._run_range
        calls = []

        def spy(*args):
            calls.append(1)
            return real(*args)
        # the stretch [50,000, 51,000) meets the runs at 50,000, 50,010 .. 50,990 (the end is half open): 100 runs, not 10,000
        with mock.patch.object(aoi, "_run_range", spy):
            self.assertEqual(aoi.work_estimate(index, [compiled], 50_000.0, 51_000.0), 100 * 1)
            self.assertEqual(len(calls), 100)
            calls.clear()
            self.assertEqual(aoi.presence_samples(index, compiled, 50_000.0, 51_000.0), 100)          # the samples at t = 50,000, 50,010 .. 50,990 (every second sample)
            self.assertEqual(len(calls), 100)
            calls.clear()
            res = aoi.compute(session, [compiled], 50_000.0, 51_000.0, index)
            self.assertEqual(len(calls), 200)                                               # the estimate (100) and the scan (100)
            calls.clear()
            self.assertEqual(aoi.work_estimate(index, [compiled], 50_001.0, 50_009.0), 0)           # between two runs: none is looked at
            self.assertEqual(len(calls), 0)
        r = res["areas"][0]
        # 100 samples fall on an instant of the area (t = 50,000, 50,010, ...), each inside the shape; the area is in view for 0 seconds, the first moment is 50,000
        self.assertEqual((r["valid_samples_present"], r["hit_samples"], r["present_s"], r["ttff_zero_ms"]), (100, 100, 0.0, 50_000.0))
        self.assertEqual(r["share_of_view_in_area"], 1.0)
        self.assertAlmostEqual(r["dwell_ms"], 100 * 5.0, places=9)                         # each of the 100 samples stands for the 5 ms to the next sample


class Speed(unittest.TestCase):
    """The measurements below are from the dev PC (Windows 11, Python 3.14.7 and 3.11.9; 1.44 million valid samples = two hours at 200 Hz):
        build_index                                                               0.7 s   (median gap 0.25 s, the validity loop 0.4 s)
        one area in view for the whole two hours, per pass over all samples (3.14 / 3.11):
          small static quad, rejected by the bounding box                         0.08 / 0.06 s
          static quad that covers the picture                                     0.43 / 0.32 s
          static 24-gon covering the picture                                      1.4 / 0.9 s
          MOVING quad covering the picture, 3600 keyframes (nothing rejected)     3.1 / 3.7 s
          MOVING 24-gon covering the picture, 3600 keyframes (the worst case)    9.2 / 10.7 s
    In this test file (three runs on the dev PC, 3.14 / 3.11): ten areas over 30 minutes 1.4 to 2.4 s; one moving 24-gon over one hour 4.2 to 6.6 s (6 to 9 us per sample).
    The ceilings below are 10 to 20 times higher so that a slow or busy PC does not make the test flaky; a real slowdown of the hot path (an algorithm that
    stops using bisect or the bounding box, say) is far above them."""

    @classmethod
    def setUpClass(cls):
        cls.session = two_hour_session()
        started = time.perf_counter()
        cls.index = aoi.build_index(cls.session)
        cls.build_s = time.perf_counter() - started
        print(f"\n  build_index of a two-hour recording: {cls.build_s:.2f} s", flush=True)

    def test_the_index_is_small_and_quick_to_build(self):
        self.assertLess(self.build_s, 30.0, "dev PC: 0.7 s")
        self.assertEqual(len(self.index.vt), 1_440_000)
        self.assertEqual((self.index.cap_ms, self.index.nominal_ms), (20.0, 5.0))
        self.assertAlmostEqual(math.fsum(self.index.vw), 1_440_000 * 5.0, delta=1e-3)    # every sample stands for 5 ms: together the two hours

    def test_ten_areas_over_a_half_hour_window(self):
        # ten areas in view for all two hours: five small static quads, three small moving quads (a keyframe every 36 s), two static quads that cover most of the picture
        # and a big moving quad (a keyframe every 12 s). 30 minutes = 360,000 samples per area: 3.6 million tests, under the limit.
        T = 7_200_000.0
        areas = [still(f"s{i}", S(100 + 150 * i, 100, 200 + 150 * i, 300), 0.0, T) for i in range(5)]
        areas += [moving(f"m{i}", 4, 200, 300 + 400 * i, 400, 80, 0.1) for i in range(3)]
        areas += [still("b0", S(40, 40, 1560, 1160), 0.0, T), still("b1", S(100, 100, 1500, 1100), 0.0, T)]
        areas += [moving("mb", 4, 600, 800, 600, 700, 0.05)]
        t0, t1 = 2_700_000.0, 4_500_000.0
        self.assertLessEqual(aoi.work_estimate(self.index, areas, t0, t1), aoi.MAX_PRESENCE_SAMPLES)
        self.assertIsNone(aoi.refusal(self.index, areas, t0, t1))
        started = time.perf_counter()
        res = aoi.compute(self.session, areas, t0, t1, self.index)
        took = time.perf_counter() - started
        print(f"  ten areas, 30 minutes of a two-hour recording: {took:.2f} s", flush=True)
        self.assertLess(took, 60.0, "dev PC: about 3 s")
        self.assertEqual(res["gaze"]["samples"], 360_000)
        self.assertTrue(all(a["valid_samples_present"] == 360_000 for a in res["areas"]))
        self.assertEqual([a["hit_samples"] for a in res["areas"][-3:-1]][0] > 0, True)
        # a repeat gives the very same answer, and the index was not changed by it
        n_before, w_before = len(self.index.vt), math.fsum(self.index.vw)
        again = aoi.compute(self.session, areas, t0, t1, self.index)
        self.assertEqual(again, res)
        self.assertEqual((len(self.index.vt), math.fsum(self.index.vw)), (n_before, w_before))

    def test_the_worst_case_a_big_moving_24_gon_over_an_hour(self):
        a = moving("w", 24, 3600, 800, 600, 700, 0.05)
        t0, t1 = 1_800_000.0, 5_400_000.0                                                    # one hour: 720,000 samples, all tested
        self.assertEqual(aoi.work_estimate(self.index, [a], t0, t1), 720_000 * 3)            # corner weight 3
        started = time.perf_counter()
        res = aoi.compute(self.session, [a], t0, t1, self.index)
        took = time.perf_counter() - started
        r = res["areas"][0]
        print(f"  one moving 24-gon, one hour: {took:.2f} s ({took / 720_000 * 1e6:.1f} us per sample)", flush=True)
        self.assertLess(took, 120.0, "dev PC: about 5 s")
        self.assertEqual(r["valid_samples_present"], 720_000)
        self.assertGreater(r["hit_samples"], 100_000)

    def test_the_limit_refuses_before_any_testing_with_a_plain_sentence(self):
        T = 7_200_000.0
        quads = [still(f"q{i}", S(100, 100, 300, 300), 0.0, T) for i in range(5)]
        # one area over the whole two hours = 1,440,000 valid samples; four of them are 5,760,000 and pass, five are 7,200,000 and are refused (the limit is 6,000,000)
        self.assertEqual(aoi.MAX_PRESENCE_SAMPLES, 6_000_000)
        self.assertEqual(aoi.work_estimate(self.index, quads[:4], 0.0, T), 5_760_000)
        self.assertIsNone(aoi.refusal(self.index, quads[:4], 0.0, T))
        self.assertEqual(aoi.work_estimate(self.index, quads, 0.0, T), 7_200_000)
        started = time.perf_counter()
        sentence = aoi.refusal(self.index, quads, 0.0, T)
        with self.assertRaises(aoi.TooMuchWork) as cm:
            aoi.compute(self.session, quads, 0.0, T, self.index)
        with self.assertRaises(aoi.TooMuchWork):
            aoi.heat_map(self.session, quads[0], 0.0, T, (8, 8), self.index, max_work=1_000_000)
        self.assertLess(time.perf_counter() - started, 1.0, "the refusal uses bisect only")
        self.assertEqual(sentence, str(cm.exception))
        self.assertEqual(sentence, "This stretch is too long for the areas drawn: roughly 7,200,000 gaze-sample tests would be needed and the limit is 6,000,000. "
                                   "Choose a shorter stretch or use fewer areas.")
        self.assertIsInstance(cm.exception, ValueError)
        # a shorter stretch of the same areas passes: 40 minutes = 480,000 samples per area -> 2,400,000
        self.assertEqual(aoi.work_estimate(self.index, quads, 0.0, 2_400_000.0), 2_400_000)
        # many corners cost more: one 24-gon (weight 3) over two hours is 4,320,000; two of them are 8,640,000
        gon = moving("g", 24, 3, 800, 600, 300, 0.0)
        self.assertEqual(aoi.work_estimate(self.index, [gon], 0.0, T), 4_320_000)
        self.assertIsNotNone(aoi.refusal(self.index, [gon, gon], 0.0, T))
        self.assertIsNone(aoi.refusal(self.index, [gon, quads[0]], 0.0, T))                 # 4,320,000 + 1,440,000 = 5,760,000
        self.assertEqual(aoi.refusal(self.index, quads, 0.0, T, cap=10_000_000), None)    # a caller may choose another cap
        # an area that is in view for 10 minutes only costs only those samples: in view from 600,000 to 1,200,000 ms, closed at both ends, a sample every 5 ms:
        # (1,200,000 - 600,000) / 5 + 1 = 120,001 samples; from 900,000 on: (1,200,000 - 900,000) / 5 + 1 = 60,001
        short = still("short", S(0, 0, 100, 100), 600_000.0, 1_200_000.0)
        self.assertEqual(aoi.presence_samples(self.index, short, 0.0, T), 120_001)
        self.assertEqual(aoi.presence_samples(self.index, short, 900_000.0, T), 60_001)


# ---------------------------------------------------------------------------------------------------------------------------------
# 6. the words
# ---------------------------------------------------------------------------------------------------------------------------------
class Wording(unittest.TestCase):
    def test_the_lines_of_the_fields_are_complete_and_plain(self):
        self.assertEqual(set(aoi.DEFINITIONS), set(aoi.AREA_FIELDS) | {"keyframes"})
        self.assertEqual(len(aoi.AREA_FIELDS), len(set(aoi.AREA_FIELDS)))
        for key, text in aoi.DEFINITIONS.items():
            self.assertTrue(text.endswith(".") and 20 < len(text) < 400, key)
        # the table is keyed by the name of the CSV column: the JSON key `label` is the column `area_label`; every key is a column of gazewake_aoi.csv (whose header
        # tests/contract_aoi.py writes out on its own), so that the mapping table of the documentation never names a column the file does not have
        self.assertEqual(set(aoi.CLOUD_NAMES) - set(aoi.AREA_FIELDS), {"area_label"})
        self.assertLessEqual(set(aoi.CLOUD_NAMES), set(contract_aoi.CSV_HEAD))
        self.assertNotIn("label", aoi.CLOUD_NAMES)
        self.assertEqual(sorted(aoi.CLOUD_NAMES.values()), sorted(["aoi label", "total fixations", "total fixation duration [ms]", "average fixation duration [ms]",
                                                                  "time to first fixation [ms]"]))
        self.assertIn("ttff_zero_ms", aoi.DEFINITIONS["time_to_first_fixation_ms"])
        self.assertIn("in view", aoi.DEFINITIONS["ttff_zero_ms"])

    def test_every_sentence_the_module_writes_passes_the_wording_lint(self):
        s = TinySessions().session()
        texts = list(aoi.DEFINITIONS.values()) + list(aoi.HOW_COMPUTED.values()) + [aoi.BLINK_NOTE, aoi.FIXATION_NOTE]
        # the notes of different situations
        one = area("one", [(100, S(0, 0, 100, 100))], label="Sign")
        far = still("far", S(300, 300, 400, 400), 2000.0, 3000.0, label="Wall")
        cases = [aoi.compute(s, [one, far], 0.0, 1000.0), aoi.compute(s, [one], 800.0, 5000.0), aoi.compute(s, [one], 2000.0, 3000.0),
                 aoi.compute(make_session(gaze_table([]), duration_ms=1000.0), [one], 0.0, 1000.0),
                 aoi.compute(make_session(gaze_table(uniform_rows([10.0, 20.0], worn=0)), duration_ms=1000.0), [one], 0.0, 1000.0),
                 aoi.compute(make_session(gaze_table(uniform_rows([10.0, 20.0])), Fixations.FIX, duration_ms=1000.0), [still("R", Fixations.R, 0.0, 1000.0)], 0.0, 1000.0)]
        for res in cases:
            texts += res["notes"]
        idx = aoi.build_index(make_session(gaze_table(uniform_rows([10.0, 20.0])), duration_ms=1000.0))
        texts.append(aoi._too_big_sentence(7_200_000, 6_000_000))
        texts += [aoi.heat_map(make_session(gaze_table(uniform_rows([10.0, 20.0])), duration_ms=1000.0), still("R", S(0, 0, 100, 100), 0.0, 1000.0), t0, t1)["note"]
                  for t0, t1 in ((0.0, 1000.0), (2000.0, 3000.0))]
        texts.append(aoi.heat_map(make_session(gaze_table([]), duration_ms=1000.0), one, 0.0, 1000.0)["note"])
        texts.append(aoi.heat_map(make_session(gaze_table(uniform_rows([10.0])), duration_ms=1000.0), still("far", S(500, 400, 600, 450), 0.0, 1000.0), 0.0, 1000.0)["note"])
        self.assertIsNotNone(idx)
        contract.assert_ok(contract.check_banned_words(texts, where="aoi text"))
        contract.assert_ok(contract.check_hedged(texts, where="aoi text"))
        joined = " ".join(texts).lower()
        for word in ("looked at", "looking at", "stared", "interest", "attention", "uuid", "/users/", "\\users\\"):
            self.assertNotIn(word, joined, word)
        self.assertTrue(len(texts) > 30)
        self.assertIn("inside the outline", aoi.BLINK_NOTE)

    def test_a_computed_answer_is_json_safe(self):
        import json
        s = TinySessions().session()
        res = aoi.compute(s, [still("A", S(-50, -50, 200, 200), 0.0, 1000.0), area("one", [(100, S(0, 0, 100, 100))])], 0.0, 1000.0)
        text = json.dumps(res, allow_nan=False)                                          # raises for a NaN or an infinity
        self.assertEqual(json.loads(text), res)
        self.assertEqual(set(res), {"window", "scene_px", "gaze", "fixations_in_window", "areas", "notes"})
        self.assertEqual(set(res["areas"][0]), {"id", "label", "source", "keyframes"} | set(aoi.AREA_FIELDS))
        self.assertEqual(res["scene_px"], [640, 480])
        self.assertEqual(res["areas"][0]["source"], "drawn")


class Surface(unittest.TestCase):
    def test_the_public_names_exist(self):
        for name in aoi.__all__:
            self.assertTrue(hasattr(aoi, name), name)

    def test_the_module_keeps_no_state_between_calls(self):
        # nothing in the module is a cache: the only containers among its globals are the three constant tables of sentences, no function remembers its answers
        # (functools.cache / lru_cache), and a request leaves those tables as they were
        tables = ("DEFINITIONS", "HOW_COMPUTED", "CLOUD_NAMES")
        containers = (list, set, dict, collections.deque, collections.OrderedDict, bytearray, array.array)
        for name, value in vars(aoi).items():
            if name.startswith("__") or name in tables:
                continue
            self.assertFalse(isinstance(value, containers), f"{name} is a mutable module-level container")
            self.assertFalse(hasattr(value, "cache_info") or hasattr(value, "cache_clear"), f"{name} remembers its answers")
        before = copy.deepcopy({name: getattr(aoi, name) for name in tables})
        s = TinySessions().session()
        a = still("A", S(-50, -50, 200, 200), 0.0, 1000.0)
        first = aoi.compute(s, [a], 0.0, 1000.0)
        aoi.compute(s, [still("other", S(0, 0, 10, 10), 0.0, 500.0)], 100.0, 900.0)             # a different request in between
        self.assertEqual(aoi.compute(s, [a], 0.0, 1000.0), first)
        self.assertEqual(aoi.compute(s, [a], 0.0, 1000.0, aoi.build_index(s)), first)
        self.assertEqual({name: getattr(aoi, name) for name in tables}, before)

    def test_the_index_cannot_be_changed(self):
        idx = aoi.build_index(TinySessions().session())
        with self.assertRaises(Exception):
            idx.cap_ms = 1.0                                                              # frozen
        with self.assertRaises(Exception):
            idx.nonsense = 1
        self.assertEqual(hash(idx), hash(idx))                                           # hashed by identity (the arrays inside cannot be hashed), usable as a cache key
        self.assertEqual({idx: 1}[idx], 1)
        self.assertNotEqual(idx, aoi.build_index(TinySessions().session()))
        self.assertEqual(idx, idx)


# ---------------------------------------------------------------------------------------------------------------------------------
# 7. the source guard (exit criterion 7): the page never reads the picture's pixels
# ---------------------------------------------------------------------------------------------------------------------------------
JS_DIR = ROOT / "gazewake" / "web" / "js"
PIXEL_CALLS = re.compile(r"\b(getImageData|createImageBitmap|drawImage)\b")
GUARDED_BESIDES_AOI = ("video.js", "analysis.js", "features.js", "api.js")       # the files that stages 2 and 3 changed for the editor (video.js: the ctx.scene hook;
# analysis.js, features.js: the Areas tab; api.js: the routes of the areas). Extend this list if AOI code lands in another existing file. Not a pattern over all files:
# tracks.js composes canvases on purpose.


def pixel_reads(folder: Path) -> list[tuple[str, int, str]]:
    """(file, line, call) for every use of getImageData, createImageBitmap or drawImage in the guarded JS files of `folder`: every aoi*.js, and the files of
    GUARDED_BESIDES_AOI (video.js, analysis.js, features.js, api.js). The
    AOI layer draws outlines with path calls only and has no reason to read the picture of the video (a privacy and a speed rule: the gaze points are tested on
    the server); comments are not code and are skipped. Whoever adds AOI code to another file adds that file to GUARDED_BESIDES_AOI."""
    found = []
    files = sorted(set(Path(folder).glob("aoi*.js")) | {Path(folder) / name for name in GUARDED_BESIDES_AOI if (Path(folder) / name).is_file()})
    for path in files:
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)      # (a block comment keeps its line breaks, so line numbers hold)
        text = re.sub(r"//[^\n]*", "", text)
        for number, line in enumerate(text.split("\n"), 1):
            found += [(path.name, number, m.group(1)) for m in PIXEL_CALLS.finditer(line)]
    return found


class SourceGuard(unittest.TestCase):
    def test_the_guarded_files_of_the_program_never_read_or_copy_pixels(self):
        self.assertTrue((JS_DIR / "video.js").is_file())                                  # (the guard is not empty: video.js is always scanned)
        self.assertEqual(pixel_reads(JS_DIR), [])

    def test_the_guard_can_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "aoi_layer.js").write_text("const g = c.getContext('2d');\ng.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", encoding="utf-8")
            (folder / "aoi_ui.js").write_text("createImageBitmap(frame).then(() => 0);\n", encoding="utf-8")
            (folder / "aoi_ok.js").write_text("// never call getImageData here\n/* nor drawImage,\n   nor createImageBitmap */\ng.beginPath(); g.stroke();\n", encoding="utf-8")
            (folder / "other.js").write_text("g.drawImage(layer, 0, 0);\n", encoding="utf-8")         # not guarded: tracks.js legitimately composes its own layer
            (folder / "video.js").write_text("ok();\nconst d = ctx.getImageData(0, 0, 1, 1);\n", encoding="utf-8")
            (folder / "analysis.js").write_text("const b = createImageBitmap(v);\n", encoding="utf-8")        # the other files that the editor's stages changed are guarded too
            (folder / "features.js").write_text("g.drawImage(v, 0, 0);\n", encoding="utf-8")
            (folder / "api.js").write_text("const d = g.getImageData(0, 0, 1, 1);\n", encoding="utf-8")
            self.assertEqual(pixel_reads(folder), [("analysis.js", 1, "createImageBitmap"), ("aoi_layer.js", 2, "drawImage"), ("aoi_layer.js", 3, "getImageData"),
                                                   ("aoi_ui.js", 1, "createImageBitmap"), ("api.js", 1, "getImageData"), ("features.js", 1, "drawImage"),
                                                   ("video.js", 2, "getImageData")])
            for name in ("aoi_layer.js", "aoi_ui.js", "analysis.js", "features.js", "api.js"):
                (folder / name).unlink()
            (folder / "video.js").write_text("ok();\n", encoding="utf-8")
            self.assertEqual(pixel_reads(folder), [])                                       # comments and other files do not count


if __name__ == "__main__":
    unittest.main(verbosity=2)
