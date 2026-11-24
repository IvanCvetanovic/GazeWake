"""Tests of the map panel of the Qt prototype (gazewake_qt/map_panel.py, route_geometry.py, and the GPS route in data.py). Everything is made up: the export and the GPX
files come from tests/synthetic.py (made-up places, made-up walkers); the expected numbers come from the generator's own points or from a plain scan written in this
file, never from the code under test.

Which tests run depends on what is installed, so the normal standard-library suite stays green:
  * RouteGeometry (projection, fit, zoom, clean route, position at a time, nearest fix against a full scan, colours, scale bar, the study's folder layout) needs
    nothing outside the standard library;
  * GpxInData (data.load(gpx_path=...), data.attach_gpx: the same route as the web viewer's session, damaged files, saved shifts) needs nothing outside it either;
  * SourceRules (no network code, no web engine, plain ASCII, LF line ends) too;
  * MapPanelTests and the others after it need PySide6 and run on the offscreen platform: no window is ever shown on the real desktop, no real mouse or key input
    is sent to the system (QTest events go to the widgets of this process), no file dialog is opened (the dialog function is replaced).
Run (default Python, the Qt tests skip):   python -I -B -X utf8 tests/test_qt_map.py
Run (the virtual environment of the spike, everything):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_map.py
"""
import array
import ast
import builtins
import contextlib
import math
import os
import random
import re
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")             # before PySide6 is imported: no real screen is needed

try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False

import synthetic  # noqa: E402
from gazewake import alignment, annotations, library, metrics, server  # noqa: E402
from gazewake_qt import data, theme  # noqa: E402
from gazewake_qt import route_geometry as rg  # noqa: E402

NS = synthetic.NS
STATE: dict = {}
GPX_AFTER_S, GPX_SECONDS, EXPORT_SECONDS = 10, 60, 90            # the made-up walk starts 10 s into the recording and lasts a minute; the recording is 90 s


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw_map_")
    STATE["tmp"] = tmp
    root = Path(tmp.name)
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(root / "home")})       # nothing of these tests reaches the person's own folder
    STATE["env"].start()
    info = synthetic.build_export_zip(root / "walk.zip", seconds=EXPORT_SECONDS, deflate=False)
    STATE["info"] = info
    gpx = root / "walk.gpx"
    gpx.write_bytes(gpx_bytes(info))
    STATE["gpx"] = str(gpx)


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


def gpx_bytes(info, after_s=GPX_AFTER_S, seconds=GPX_SECONDS, **kw) -> bytes:
    return synthetic.build_gpx(start_ns=(info["start_ns"] // NS + after_s) * NS, seconds=seconds, **kw)


def generator_points(info, after_s=GPX_AFTER_S, seconds=GPX_SECONDS) -> list:
    return synthetic.gpx_points(start_ns=(info["start_ns"] // NS + after_s) * NS, seconds=seconds)


def tmp_path(name: str) -> Path:
    return Path(STATE["tmp"].name) / name


def a_route(n=40, step_ms=1000.0, t0=0.0, lat0=synthetic.LAT0, lon0=synthetic.LON0, seed=3, speed=True) -> "rg.RouteData":
    """A made-up route as the loader would hand it over (one fix per step, a walk of about 1.3 m/s)."""
    pts = synthetic.gpx_points(start_ns=0, seconds=int(n * step_ms / 1000.0), step_s=step_ms / 1000.0, seed=seed, lat0=lat0, lon0=lon0)[:n]
    return rg.RouteData(array.array("d", (t0 + i * step_ms for i in range(len(pts)))), array.array("d", (p["lat"] for p in pts)), array.array("d", (p["lon"] for p in pts)),
                        array.array("d", (p["speed"] if speed else math.nan for p in pts)), array.array("d", (p["hacc"] for p in pts)))


# ------------------------------------------------------------------------------------------------------------------------------ the numbers (standard library only)
class RouteGeometry(unittest.TestCase):
    def test_a_degree_of_longitude_is_shorter_by_the_cosine_of_the_mean_latitude(self):
        lat0, lon0 = synthetic.LAT0, synthetic.LON0
        proj = rg.make_projection([lat0, lat0], [lon0, lon0])
        east = math.radians(0.001) * rg.EARTH_RADIUS_M * math.cos(math.radians(lat0))
        north = math.radians(0.001) * rg.EARTH_RADIUS_M
        x, y = proj.project(lat0, lon0 + 0.001)
        self.assertAlmostEqual(x, east, delta=1e-6)
        self.assertAlmostEqual(y, 0.0, delta=1e-9)
        x, y = proj.project(lat0 + 0.001, lon0)
        self.assertAlmostEqual(y, north, delta=1e-6)
        self.assertAlmostEqual(x, 0.0, delta=1e-9)
        self.assertLess(east, 0.75 * north, "at 47 degrees north a degree of longitude is about two thirds of one of latitude")

    def test_projected_distances_agree_with_great_circle_distances_for_a_walk(self):
        pts = synthetic.gpx_points(seconds=600)
        proj = rg.make_projection([p["lat"] for p in pts], [p["lon"] for p in pts])
        rnd, worst = random.Random(5), 0.0
        for _ in range(300):
            a, b = rnd.choice(pts), rnd.choice(pts)
            truth = rg.haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            if truth < 30:
                continue
            (x1, y1), (x2, y2) = proj.project(a["lat"], a["lon"]), proj.project(b["lat"], b["lon"])
            worst = max(worst, abs(math.hypot(x2 - x1, y2 - y1) / truth - 1.0))
        self.assertLess(worst, 0.002, f"largest relative error {worst:.5f}")

    def test_projection_round_trips_and_one_haversine_degree_is_the_known_length(self):
        proj = rg.make_projection([synthetic.LAT0, synthetic.LAT0 + 0.01], [synthetic.LON0, synthetic.LON0 + 0.02])
        for lat, lon in ((synthetic.LAT0, synthetic.LON0), (synthetic.LAT0 + 0.004, synthetic.LON0 + 0.013)):
            self.assertEqual(tuple(round(v, 9) for v in proj.unproject(*proj.project(lat, lon))), (round(lat, 9), round(lon, 9)))
        self.assertAlmostEqual(rg.haversine_m(0.0, 10.0, 1.0, 10.0), 111_194.93, delta=0.5)         # synthetic-ok (a degree of latitude on the sphere of the Metrics)

    def test_a_route_across_the_date_line_is_one_piece(self):
        lats, lons = [10.0, 10.0, 10.0], [179.9999, -179.9999, -179.9990]                           # synthetic-ok
        proj = rg.make_projection(lats, lons)
        xs = [proj.project(la, lo)[0] for la, lo in zip(lats, lons)]
        self.assertAlmostEqual(xs[1] - xs[0], math.radians(0.0002) * rg.EARTH_RADIUS_M * math.cos(math.radians(10.0)), delta=0.01)
        self.assertLess(max(xs) - min(xs), 200.0)

    # ---- the view
    def test_fit_puts_every_point_inside_the_margins_with_one_scale_for_both_directions(self):
        xs, ys = [0.0, 300.0, 120.0], [0.0, 40.0, 150.0]
        for w, h in ((420, 420), (900, 300), (300, 900), (200, 150)):
            v = rg.fit_view(xs, ys, w, h)
            ml, mt, mr, mb = (min(m, 0.2 * (w if k % 2 == 0 else h)) for k, m in enumerate((30.0, 30.0, 30.0, 34.0)))
            for x, y in zip(xs, ys):
                px, py = v.to_px(x, y)
                self.assertTrue(ml - 1e-6 <= px <= w - mr + 1e-6 and mt - 1e-6 <= py <= h - mb + 1e-6, (w, h, px, py))
            (ax, ay), (bx, by), (cx, cy) = v.to_px(0, 0), v.to_px(1, 0), v.to_px(0, 1)
            self.assertAlmostEqual(bx - ax, v.scale)
            self.assertAlmostEqual(ay - cy, v.scale)                                                  # north is up: one metre north is one scale unit higher on screen
            self.assertAlmostEqual(by, ay)
            self.assertAlmostEqual(cx, ax)
            fills = max(max(v.to_px(x, y)[0] for x, y in zip(xs, ys)) - min(v.to_px(x, y)[0] for x, y in zip(xs, ys)) - (w - ml - mr),
                        max(v.to_px(x, y)[1] for x, y in zip(xs, ys)) - min(v.to_px(x, y)[1] for x, y in zip(xs, ys)) - (h - mt - mb))
            self.assertAlmostEqual(fills, 0.0, delta=1e-6, msg="the route fills the room that the margins leave, in one direction")

    def test_fit_does_not_divide_by_zero_for_one_place_a_straight_line_or_a_tiny_panel(self):
        cases = {"one fix": ([5.0], [7.0]), "all equal": ([5.0] * 4, [7.0] * 4), "north-south": ([0.0] * 5, [0.0, 10.0, 20.0, 30.0, 40.0]),
                 "east-west": ([0.0, 10.0, 20.0], [3.0] * 3)}
        for name, (xs, ys) in cases.items():
            for w, h in ((420, 420), (40, 40), (1, 1)):
                v = rg.fit_view(xs, ys, w, h)
                self.assertTrue(math.isfinite(v.scale) and 0 < v.scale <= rg.MAX_SCALE, (name, w, h, v.scale))
                self.assertTrue(all(math.isfinite(c) for c in v.to_px(xs[0], ys[0])), name)
        one = rg.fit_view([5.0], [7.0], 420, 420)
        self.assertAlmostEqual(one.to_px(5.0, 7.0)[0], 420 / 2 + (30 - 30) / 2.0, delta=1.0)

    def test_zoom_keeps_the_point_under_the_pointer_and_stays_within_its_limits(self):
        v = rg.fit_view([0.0, 200.0], [0.0, 120.0], 420, 420)
        lo = rg.min_scale_for(v.scale)
        before = v.to_world(100.0, 80.0)
        self.assertTrue(v.zoom_about(2.0, 100.0, 80.0, lo))
        after = v.to_world(100.0, 80.0)
        self.assertAlmostEqual(before[0], after[0], places=9)
        self.assertAlmostEqual(before[1], after[1], places=9)
        v.zoom_about(1e9, 100.0, 80.0, lo)
        self.assertEqual(v.scale, rg.MAX_SCALE)
        self.assertFalse(v.zoom_about(2.0, 100.0, 80.0, lo), "no change at the limit")
        v.zoom_about(1e-9, 100.0, 80.0, lo)
        self.assertEqual(v.scale, lo)

    def test_pan_moves_the_picture_with_the_pointer(self):
        v = rg.fit_view([0.0, 200.0], [0.0, 120.0], 420, 420)
        x0, y0 = v.to_px(50.0, 50.0)
        v.pan_px(30.0, -12.0)
        x1, y1 = v.to_px(50.0, 50.0)
        self.assertAlmostEqual(x1 - x0, 30.0)
        self.assertAlmostEqual(y1 - y0, -12.0)

    # ---- the fixes
    def test_clean_route_drops_what_has_no_time_or_position_and_sorts_by_time(self):
        nan, inf = math.nan, math.inf
        t = [3000.0, nan, 1000.0, 2000.0, 4000.0, 5000.0, 6000.0, 6000.0]
        lat = [synthetic.LAT0 + 0.0003, synthetic.LAT0, synthetic.LAT0 + 0.0001, synthetic.LAT0 + 0.0002, 0.0, 91.0, inf, synthetic.LAT0 + 0.0006]
        lon = [synthetic.LON0 + 0.0003, synthetic.LON0, synthetic.LON0 + 0.0001, synthetic.LON0 + 0.0002, 0.0, synthetic.LON0, synthetic.LON0, synthetic.LON0 + 0.0006]
        c = rg.clean_route(t, lat, lon)
        self.assertEqual(list(c.t), [1000.0, 2000.0, 3000.0, 6000.0])
        self.assertEqual(c.n, 4)
        self.assertEqual(c.dropped, 4, "a NaN time, a fix at (0, 0), a latitude of 91 and an infinite latitude")
        self.assertTrue(c.reordered)
        self.assertEqual(list(c.lat), [synthetic.LAT0 + 0.0001, synthetic.LAT0 + 0.0002, synthetic.LAT0 + 0.0003, synthetic.LAT0 + 0.0006])
        self.assertTrue(all(math.isnan(v) for v in c.speed), "a column that is missing is NaN")

    def test_clean_route_of_nothing_usable_is_none_and_of_a_clean_route_is_the_route_itself(self):
        self.assertIsNone(rg.clean_route([], [], []))
        self.assertIsNone(rg.clean_route([1.0, 2.0], [0.0, math.nan], [0.0, 1.0]))
        r = a_route(10)
        c = rg.clean_route(r.t_ms, r.lat, r.lon, r.speed_ms, r.hacc_m)
        self.assertIs(c.t, r.t_ms, "nothing is copied when every fix is usable and in order")
        self.assertEqual((c.dropped, c.reordered), (0, False))

    def test_equal_times_keep_their_order(self):
        c = rg.clean_route([2000.0, 1000.0, 1000.0], [10.5, 10.1, 10.2], [20.0, 20.0, 20.0])
        self.assertEqual(list(c.lat), [10.1, 10.2, 10.5])

    def _gappy(self):
        # fixes at 0, 1, 2 s; then a hole of 8 s; then 10, 11 s; each fix one step of 0.001 degrees of latitude further north
        t = [0.0, 1000.0, 2000.0, 10000.0, 11000.0]
        lat = [synthetic.LAT0 + 0.001 * k for k in range(5)]
        return rg.clean_route(t, lat, [synthetic.LON0] * 5)

    def test_position_between_fixes_is_interpolated_and_exactly_at_a_fix_it_is_that_fix(self):
        c = self._gappy()
        p = rg.position_at(c, 500.0)
        self.assertEqual((p.state, p.i), ("live", 0))
        self.assertAlmostEqual(p.lat, synthetic.LAT0 + 0.0005, places=12)
        p = rg.position_at(c, 1000.0)
        self.assertEqual((p.state, p.i, p.lat), ("live", 1, c.lat[1]))
        p = rg.position_at(c, 11000.0)
        self.assertEqual((p.state, p.i, p.lat), ("live", 4, c.lat[4]), "the last fix is live")

    def test_inside_a_hole_the_marker_is_held_at_the_last_fix_and_marked_stale(self):
        c = self._gappy()
        p = rg.position_at(c, 6000.0)
        self.assertEqual((p.state, p.i, p.lat, p.gap_ms), ("stale", 2, c.lat[2], 8000.0))
        self.assertEqual(rg.position_at(c, 2000.0).state, "live", "exactly at the fix before the hole the position is real")
        self.assertEqual(rg.position_at(c, 2000.001).state, "stale")
        self.assertEqual(rg.position_at(c, 10000.0).state, "live")

    def test_a_step_of_exactly_five_seconds_is_a_hole_and_one_a_little_shorter_is_not(self):
        lat = [synthetic.LAT0, synthetic.LAT0 + 0.001]
        lon = [synthetic.LON0, synthetic.LON0]
        self.assertEqual(rg.position_at(rg.clean_route([0.0, 5000.0], lat, lon), 2500.0).state, "stale")
        self.assertEqual(rg.position_at(rg.clean_route([0.0, 4999.0], lat, lon), 2500.0).state, "live")
        self.assertEqual(rg.GAP_MS, 5000.0)

    def test_before_the_first_fix_and_after_the_last_the_marker_waits_at_the_end(self):
        c = self._gappy()
        before, after = rg.position_at(c, -5.0), rg.position_at(c, 12000.0)
        self.assertEqual((before.state, before.lat), ("before", c.lat[0]))
        self.assertEqual((after.state, after.lat), ("after", c.lat[4]))
        self.assertEqual(rg.position_at(c, math.nan).state, "before")

    # ---- the nearest fix
    @staticmethod
    def _scan(xs, ys, x, y):
        """The plain answer: (nearest fix, its distance, distance to the route line) by looking at every fix and every segment."""
        best, bd = -1, math.inf
        for i in range(len(xs)):
            d = math.hypot(xs[i] - x, ys[i] - y)
            if d < bd:
                best, bd = i, d
        seg = bd
        for i in range(len(xs) - 1):
            ax, ay, bx, by = xs[i], ys[i], xs[i + 1], ys[i + 1]
            dx, dy = bx - ax, by - ay
            L = dx * dx + dy * dy
            u = 0.0 if L == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L))
            seg = min(seg, math.hypot(ax + u * dx - x, ay + u * dy - y))
        return best, bd, seg

    def _check_index(self, xs, ys, rnd, queries=300, reach=40.0):
        idx = rg.RouteIndex(xs, ys)
        near = 0
        for _ in range(queries):
            q = rnd.choice(range(len(xs)))
            x, y = xs[q] + rnd.uniform(-reach, reach), ys[q] + rnd.uniform(-reach, reach)
            tol = rnd.choice((0.5, 3.0, 14.0, 60.0))
            fix, fd, rd = self._scan(xs, ys, x, y)
            hit = idx.nearest(x, y, tol)
            if rd <= tol:
                near += 1
                self.assertIsNotNone(hit, (x, y, tol, rd))
                self.assertEqual(hit.index, fix)
                self.assertAlmostEqual(hit.fix_dist, fd, places=9)
                self.assertAlmostEqual(hit.route_dist, rd, places=9)
            else:
                self.assertIsNone(hit, (x, y, tol, rd))
        self.assertGreater(near, 20, "the queries must include many that hit")

    def test_nearest_fix_equals_a_scan_of_every_fix_on_random_routes(self):
        rnd = random.Random(11)
        for n in (2, 3, 25, 400):
            xs, ys, x, y = [], [], 0.0, 0.0
            for _ in range(n):
                step = rnd.choice((1.0, 1.4, 1.4, 1.4, 25.0)) if n > 3 else 12.0               # now and then a long step: a fast part, or a hole
                x, y = x + rnd.gauss(0, step), y + rnd.gauss(0, step)
                xs.append(x)
                ys.append(y)
            self._check_index(xs, ys, rnd)

    def test_nearest_fix_on_a_straight_north_south_line_a_loop_that_comes_back_and_repeated_fixes(self):
        rnd = random.Random(2)
        line_x, line_y = [0.0] * 60, [1.4 * k for k in range(60)]
        self._check_index(line_x, line_y, rnd)
        ring = [(30 * math.cos(a / 41 * 2 * math.pi), 30 * math.sin(a / 41 * 2 * math.pi)) for a in range(42)]            # the last fix lies just beside the first, not on it
        self._check_index([p[0] for p in ring], [p[1] for p in ring], rnd, reach=10.0)
        same = [5.0, 5.0, 5.0, 9.0, 9.0]
        self._check_index(same, [2.0, 2.0, 2.0, 2.0, 7.0], rnd, reach=6.0)

    def test_a_route_of_one_fix_has_a_nearest_fix(self):
        idx = rg.RouteIndex([3.0], [4.0])
        hit = idx.nearest(3.0, 7.0, 5.0)
        self.assertEqual((hit.index, hit.fix_dist, hit.route_dist), (0, 3.0, 3.0))
        self.assertIsNone(idx.nearest(3.0, 20.0, 5.0))

    def test_the_search_looks_at_a_few_segments_not_at_all_of_them(self):
        n = 20000
        xs = [0.7 * k for k in range(n)]
        ys = [8.0 * math.sin(k / 300.0) for k in range(n)]
        idx = rg.RouteIndex(xs, ys)
        calls = []
        real = rg._seg_d2

        def counting(*a):
            calls.append(1)
            return real(*a)
        rnd = random.Random(9)
        with mock.patch.object(rg, "_seg_d2", counting):
            for _ in range(60):
                k = rnd.randrange(n)
                hit = idx.nearest(xs[k] + 1.0, ys[k] + 2.0, 14.0 / 4.0)
                self.assertIsNotNone(hit)
                self.assertLess(abs(hit.index - k), 8)
        self.assertLess(len(calls) / 60, 60, f"{len(calls) / 60:.0f} segments per question for a route of {n} fixes")

    # ---- the colours
    def test_bins_of_the_values_span_the_whole_ramp(self):
        self.assertEqual((rg.bin_of(0.0), rg.bin_of(1.0), rg.bin_of(0.5), rg.bin_of(0.999999)), (0, 47, 24, 47))
        self.assertEqual(rg.bin_of(math.nan), -1)
        self.assertEqual(rg.scale_fraction(5.0, 5.0, 5.0), 0.5)
        self.assertTrue(math.isnan(rg.scale_fraction(math.nan, 0.0, 1.0)))
        self.assertEqual((rg.scale_fraction(-3.0, 0.0, 1.0), rg.scale_fraction(9.0, 0.0, 1.0)), (0.0, 1.0))
        bins = rg.segment_bins([1.0, 2.0, math.nan, 4.0, 3.0], 5)
        self.assertEqual(bins, [0, 16, -1, 47])
        self.assertEqual(rg.segment_bins([math.nan] * 4, 4), [-1, -1, -1], "no value anywhere: the whole route is grey")

    def test_the_ramp_has_48_steps_that_start_and_end_on_the_palette(self):
        for dark in (False, True):
            ramp = rg.PALETTE["dark" if dark else "light"]["ramp"]
            cols = rg.bin_colours(dark)
            self.assertEqual((len(cols), cols[0], cols[-1]), (48, ramp[0], ramp[-1]))
            self.assertGreaterEqual(len(set(cols)), 40)
            lum = [theme.relative_luminance(c) for c in cols]
            self.assertTrue(all(b >= a for a, b in zip(lum, lum[1:])) if dark else all(b <= a for a, b in zip(lum, lum[1:])),
                            "more is always more vivid: darker in the light theme, lighter in the dark one")
            self.assertEqual(rg.bin_colour(dark, -1), rg.PALETTE["dark" if dark else "light"]["novalue"])

    def test_the_colours_can_be_seen_on_the_panel_of_each_theme(self):
        for dark, tokens in ((False, theme.LIGHT), (True, theme.DARK)):
            P = rg.PALETTE["dark" if dark else "light"]
            for name in ("route", "start", "end", "live", "stale", "gap"):
                self.assertGreaterEqual(theme.contrast_ratio(P[name], tokens.panel), 3.0, (tokens.name, name))
            for c in (rg.bin_colours(dark)[0], rg.bin_colours(dark)[-1]):
                self.assertGreaterEqual(theme.contrast_ratio(c, tokens.panel), 2.0, (tokens.name, c, "the dull end of the ramp: the casing round the line carries it"))

    def test_runs_split_at_a_hole_at_a_change_of_colour_and_at_the_edge_of_the_recording(self):
        c = self._gappy()
        runs = rg.segment_runs(c)
        self.assertEqual([(r.first, r.last, r.kind) for r in runs], [(0, 2, "line"), (2, 3, "gap"), (3, 4, "line")])
        self.assertEqual(rg.casing_parts(c), [(0, 2), (3, 4)])
        coloured = rg.segment_runs(c, [3, 3, -1, 5])
        self.assertEqual([(r.first, r.last, r.bin) for r in coloured if r.kind == "line"], [(0, 2, 3), (3, 4, 5)])
        edge = rg.segment_runs(c, None, t_lo=0.0, t_hi=1400.0)
        self.assertEqual([(r.first, r.last, r.outside) for r in edge if r.kind == "line"], [(0, 1, False), (1, 2, True), (3, 4, True)])

    def test_thin_keeps_the_ends_and_leaves_out_points_that_share_a_pixel(self):
        xs = [0.0, 0.1, 0.2, 5.0, 5.1, 10.0]
        ys = [0.0] * 6
        self.assertEqual(rg.thin(xs, ys, 0, 5), [0, 3, 5])
        self.assertEqual(rg.thin(xs, ys, 2, 2), [2])
        self.assertEqual(rg.thin([0.0, 0.0], [0.0, 0.0], 0, 1), [0, 1])

    # ---- the scale bar, the grid and the sentences
    def test_the_scale_bar_and_the_grid_use_round_numbers(self):
        for scale in (0.003, 0.2, 1.0, 4.0, 20.0):
            metres, px = rg.scale_bar(scale)
            self.assertTrue(0 < px <= 110.0 + 1e-9 and px > 110.0 / 2.6, (scale, metres, px))
            mantissa = metres / 10 ** math.floor(math.log10(metres))
            self.assertIn(round(mantissa, 6), (1.0, 2.0, 5.0))
            step = rg.grid_step(scale)
            self.assertGreaterEqual(step * scale, 64.0 - 1e-6)
            self.assertLess(step * scale, 64.0 * 2.6)
        self.assertEqual([rg.format_length(v) for v in (0.5, 5, 50, 999, 1000, 1500, 2000)], ["0.5 m", "5 m", "50 m", "999 m", "1 km", "1.5 km", "2 km"])
        self.assertEqual(rg.nice_length(137.0), 100.0)
        self.assertEqual(rg.nice_length(0.0), 0.0)

    def test_the_length_of_the_route_counts_the_steps_of_the_metrics_and_leaves_the_holes_out(self):
        c = self._gappy()
        one_step = rg.haversine_m(c.lat[0], c.lon[0], c.lat[1], c.lon[1])
        self.assertAlmostEqual(one_step, 0.001 * 111_194.93, delta=0.2)
        self.assertAlmostEqual(rg.route_length_m(c), 3 * one_step, delta=1e-6, msg="steps 0-1, 1-2 and 3-4; the hole from 2 to 3 is not counted")
        self.assertEqual(rg.status_text(c), f"Route: 5 fixes, {3 * one_step / 1000.0:.1f} km, the phone clock is assumed right to about 1 second")
        self.assertEqual(rg.format_speed(1.3), "1.3 m/s (4.7 km/h)")
        self.assertEqual((rg.format_value(-0.04, -0.04, 2.0), rg.format_value(1.234, 0.0, 1.5)), ("0.0", "1.23"))

    def test_how_a_route_lies_to_the_recording(self):
        self.assertEqual([rg.overlap_state(a, b, 1000.0) for a, b in ((-500.0, -1.0), (1001.0, 2000.0), (-500.0, 10.0), (200.0, 300.0), (900.0, 5000.0))],
                         ["before", "after", "overlap", "overlap", "overlap"])


class FindSiblingGpx(unittest.TestCase):
    """The study's layout: .../P01/eyetracker/<zip> and .../P01/gps/route_<date>_<time>.gpx. Only the two folders are LISTED."""

    def layout(self, gps_files=("route_2026-01-02_10-00-00.gpx",), gps_dir="gps"):
        root = Path(tempfile.mkdtemp(dir=STATE["tmp"].name))
        zip_path = root / "P01" / "eyetracker" / "Timeseries Data + Scene Video (1).zip"
        zip_path.parent.mkdir(parents=True)
        zip_path.write_bytes(b"x")
        if gps_dir:
            (root / "P01" / gps_dir).mkdir()
            for name in gps_files:
                (root / "P01" / gps_dir / name).write_bytes(b"<gpx/>")
        return zip_path

    def test_exactly_one_gpx_file_is_found(self):
        z = self.layout()
        found = rg.find_sibling_gpx(z)
        self.assertEqual(os.path.basename(found), "route_2026-01-02_10-00-00.gpx")
        self.assertEqual(os.path.basename(os.path.dirname(found)), "gps")

    def test_none_or_two_or_no_gps_folder_is_no_offer(self):
        self.assertIsNone(rg.find_sibling_gpx(self.layout(gps_files=())))
        self.assertIsNone(rg.find_sibling_gpx(self.layout(gps_files=("a.gpx", "b.gpx"))))
        self.assertIsNone(rg.find_sibling_gpx(self.layout(gps_dir=None)))
        self.assertIsNone(rg.find_sibling_gpx(self.layout(gps_files=("notes.txt", "track.gpx.bak"))))
        self.assertIsNone(rg.find_sibling_gpx(Path(STATE["tmp"].name) / "missing" / "x" / "walk.zip"))
        self.assertIsNone(rg.find_sibling_gpx(Path(Path.cwd().anchor) / "walk.zip"))

    def test_the_name_may_be_in_any_letter_case_and_other_files_do_not_count(self):
        z = self.layout(gps_files=("ROUTE.GPX", "readme.txt"), gps_dir="GPS")
        self.assertEqual(os.path.basename(rg.find_sibling_gpx(z)), "ROUTE.GPX")
        z = self.layout(gps_files=("a.gpx",))
        (z.parent.parent / "gps" / "folder.gpx").mkdir()                                 # a folder with that name is not a GPS file
        self.assertEqual(os.path.basename(rg.find_sibling_gpx(z)), "a.gpx")

    def test_no_file_is_opened_and_no_file_is_read(self):
        z = self.layout()
        real_open = builtins.open

        def guarded(file, *a, **k):
            raise AssertionError(f"a file was opened: {file}")
        with mock.patch.object(builtins, "open", guarded), mock.patch.object(Path, "read_bytes", guarded), mock.patch.object(Path, "read_text", guarded):
            self.assertIsNotNone(rg.find_sibling_gpx(z))
        self.assertIs(builtins.open, real_open)


# ------------------------------------------------------------------------------------------------------------------------------ the route in the data layer (standard library only)
class GpxInData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info = STATE["info"]
        cls.expect = generator_points(cls.info)                                          # what the generator wrote: the truth of these tests

    def check_against_generator(self, route):
        """The route holds the generator's points (one per whole second here)."""
        info = self.info
        self.assertEqual(route.n, len(self.expect))
        for i, p in enumerate(self.expect):
            self.assertAlmostEqual(route.t_ms[i], (p["t_ns"] - info["start_ns"]) / 1e6, places=6)
            self.assertEqual(route.lat[i], p["lat"])
            self.assertEqual(route.lon[i], p["lon"])
            self.assertEqual(route.speed_ms[i], p["speed"])
            self.assertEqual(route.hacc_m[i], p["hacc"])

    def test_load_with_a_gpx_file_attaches_the_route_of_the_generator(self):
        rec = data.load(self.info["path"], gpx_path=STATE["gpx"])
        self.check_against_generator(rec.route)
        self.assertEqual(rec.route_note, "")
        self.assertTrue(any(t.id == "gps_speed_1hz" for t in rec.tracks), "the speed line of the phone GPS is a signal of the recording, as in the web viewer")

    def test_it_is_the_route_of_the_web_viewers_session_number_for_number(self):
        rec = data.load(self.info["path"], gpx_path=STATE["gpx"])
        session = server.default_session_factory("UTC", STATE["gpx"])(library.make_entry(self.info["path"]))
        web = session.route_json()
        route = rec.route
        self.assertEqual(len(web["t_ms"]), route.n)
        self.assertEqual(list(route.t_ms), web["t_ms"])
        self.assertEqual(list(route.lat), web["lat"])
        self.assertEqual(list(route.lon), web["lon"])
        self.assertEqual(list(route.speed_ms), web["speed_ms"])
        self.assertEqual(list(route.hacc_m), web["hacc_m"])

    def test_the_arrays_of_the_session_are_shared_not_copied(self):
        rec = data.load(self.info["path"], gpx_path=STATE["gpx"])
        self.assertIs(rec.route.lat, rec.session.route.lat)
        self.assertIs(rec.route.lon, rec.session.route.lon)
        self.assertIs(rec.route.speed_ms, rec.session.route.speed_ms)
        self.assertIs(rec.route.hacc_m, rec.session.route.hacc_m)

    def test_without_a_gpx_file_there_is_no_route_and_nothing_is_said(self):
        rec = data.load(self.info["path"])
        self.assertIsNone(rec.route)
        self.assertEqual(rec.route_note, "")

    def test_attaching_to_an_open_recording_gives_the_same_route_as_loading_with_it(self):
        rec = data.load(self.info["path"])
        result = data.attach_gpx(rec, STATE["gpx"])
        self.assertIsNotNone(result.route)
        self.assertEqual(result.sentence, "")
        self.assertIsNone(rec.route, "attach_gpx leaves the recording alone: the caller adopts the result on the thread that owns it")
        data.adopt_gpx(rec, result)
        loaded = data.load(self.info["path"], gpx_path=STATE["gpx"])
        self.assertEqual(list(rec.route.t_ms), list(loaded.route.t_ms))
        self.assertEqual(list(rec.route.lat), list(loaded.route.lat))
        self.assertEqual(list(rec.route.speed_ms), list(loaded.route.speed_ms))

    def test_the_distance_is_the_one_of_the_metrics_of_the_web_viewer(self):
        rec = data.load(self.info["path"], gpx_path=STATE["gpx"])
        clean = rg.clean_route(rec.route.t_ms, rec.route.lat, rec.route.lon)
        whole = metrics.compute(rec.session, 0.0, rec.duration_ms)
        self.assertAlmostEqual(rg.route_length_m(clean), whole["route"]["distance_m"], places=6)

    def test_points_in_the_same_second_are_averaged_and_points_out_of_order_are_put_in_order(self):
        raw = gpx_bytes(self.info, seconds=30, step_s=0.5)
        rec = data.load(self.info["path"], gpx_path=self._write("halves.gpx", raw))
        self.assertEqual(rec.route.n, 31, "two points per second become one fix per second (as the web viewer's session does)")
        lines = raw.decode("utf-8").split("\n")
        first = next(i for i, x in enumerate(lines) if "<trkpt" in x)
        pts = [x for x in lines if "<trkpt" in x]
        random.Random(4).shuffle(pts)
        self.assertNotEqual(pts, [x for x in lines if "<trkpt" in x], "the points are out of order in the file")
        shuffled = "\n".join(lines[:first] + pts + [x for x in lines[first:] if "<trkpt" not in x]) + "\n"
        rec2 = data.load(self.info["path"], gpx_path=self._write("shuffled.gpx", shuffled.encode("utf-8")))
        self.assertEqual(list(rec2.route.t_ms), list(rec.route.t_ms))
        self.assertEqual(list(rec2.route.lat), list(rec.route.lat))

    def test_points_without_a_time_or_a_position_are_skipped_and_said_in_the_notes(self):
        raw = gpx_bytes(self.info, seconds=30, bad_points=2, zero_fix_at=(5, 6))
        rec = data.load(self.info["path"], gpx_path=self._write("bad_points.gpx", raw))
        self.assertIsNotNone(rec.route)
        self.assertTrue(any("had no usable time or position" in n for n in rec.notes), rec.notes)
        clean = rg.clean_route(rec.route.t_ms, rec.route.lat, rec.route.lon)
        self.assertEqual(clean.dropped, 0, "the reader of the web viewer leaves the points without a position out before the route is made")
        self.assertEqual(clean.n, rec.route.n)

    def test_a_hole_in_the_track_stays_a_hole(self):
        lines = gpx_bytes(self.info, seconds=40).decode("utf-8").split("\n")
        trk = [i for i, x in enumerate(lines) if "<trkpt" in x]
        gapped = "\n".join(x for i, x in enumerate(lines) if not (trk[15] <= i < trk[27])) + "\n"
        rec = data.load(self.info["path"], gpx_path=self._write("hole.gpx", gapped.encode("utf-8")))
        clean = rg.clean_route(rec.route.t_ms, rec.route.lat, rec.route.lon)
        self.assertEqual(rec.route.n, 41 - 12)
        self.assertEqual([r.kind for r in rg.segment_runs(clean)], ["line", "gap", "line"])
        self.assertEqual(rg.position_at(clean, clean.t[14] + 5000.0).state, "stale")

    def _write(self, name, raw: bytes) -> str:
        p = tmp_path(name)
        p.write_bytes(raw)
        return str(p)

    def test_files_that_cannot_give_a_route_give_one_plain_sentence_and_no_exception(self):
        cases = {
            "empty": b"",
            "junk": b"this is not xml at all",
            "kml": b"<?xml version='1.0'?><kml></kml>",
            "doctype": b"<?xml version='1.0'?><!DOCTYPE gpx [<!ENTITY a 'b'>]><gpx/>",
            "utf16": "<gpx/>".encode("utf-16"),
            "no points": b"<?xml version='1.0'?><gpx version='1.1'><trk><trkseg></trkseg></trk></gpx>",
        }
        rec = data.load(self.info["path"])
        for name, raw in cases.items():
            result = data.attach_gpx(rec, self._write(name + ".gpx", raw))
            self.assertIsNone(result.route, name)
            self.assertTrue(result.sentence.endswith("."), (name, result.sentence))
            self.assertNotIn(str(STATE["tmp"].name), result.sentence, "a sentence never carries a path")
            loaded = data.load(self.info["path"], gpx_path=self._write(name + "2.gpx", raw))
            self.assertIsNone(loaded.route, name)
            self.assertEqual(loaded.route_note, result.sentence)
            self.assertTrue(loaded.route_note.endswith("."), name)
            self.assertIn(loaded.route_note, loaded.notes, "the sentence is part of the recording's notes too")

    def test_a_file_that_is_not_there_and_a_network_path_give_a_sentence(self):
        rec = data.load(self.info["path"])
        gone = data.attach_gpx(rec, str(tmp_path("nothing-here.gpx")))
        self.assertIsNone(gone.route)
        self.assertIn("could not be opened", gone.sentence)
        net = data.attach_gpx(rec, r"\\server\share\walk.gpx")
        self.assertEqual((net.route, net.sentence), (None, data.NETWORK_GPX_SENTENCE))
        self.assertIsNone(data.load(self.info["path"], gpx_path=r"\\server\share\walk.gpx").route)
        self.assertEqual(data.load(self.info["path"], gpx_path=r"\\server\share\walk.gpx").route_note, data.NETWORK_GPX_SENTENCE)

    def test_one_position_is_no_route(self):
        one = gpx_bytes(self.info, seconds=0)
        rec = data.load(self.info["path"])
        result = data.attach_gpx(rec, self._write("one.gpx", one))
        self.assertEqual((result.route, result.sentence), (None, data.ONE_POSITION_SENTENCE))
        loaded = data.load(self.info["path"], gpx_path=self._write("one2.gpx", one))
        self.assertEqual((loaded.route, loaded.route_note), (None, data.ONE_POSITION_SENTENCE))

    def test_a_track_that_does_not_overlap_the_recording_is_no_route_and_says_so_in_the_words_of_the_session(self):
        for name, after_s in (("later.gpx", EXPORT_SECONDS + 3600), ("earlier.gpx", -7200)):
            raw = gpx_bytes(self.info, after_s=after_s, seconds=30)
            loaded = data.load(self.info["path"], gpx_path=self._write(name, raw))
            self.assertIsNone(loaded.route, name)
            self.assertTrue(loaded.route_note.startswith("The GPS track does not overlap this recording"), loaded.route_note)
            self.assertEqual(sum(1 for n in loaded.notes if n.startswith("The GPS track does not overlap")), 1, "said once")
            result = data.attach_gpx(data.load(self.info["path"]), self._write(name + "2", raw))
            self.assertEqual((result.route, result.sentence), (None, loaded.route_note))

    def test_a_track_that_overlaps_only_partly_is_a_route(self):
        raw = gpx_bytes(self.info, after_s=EXPORT_SECONDS - 10, seconds=60)
        rec = data.load(self.info["path"], gpx_path=self._write("partly.gpx", raw))
        self.assertEqual(rec.route.n, 61)
        self.assertEqual(rec.route_note, "")

    def test_a_second_file_that_fails_leaves_the_first_route_and_the_session_as_they_were(self):
        rec = data.load(self.info["path"])
        first = data.attach_gpx(rec, STATE["gpx"])
        data.adopt_gpx(rec, first)
        route, session_route = rec.route, rec.session.route
        for name, raw in (("junk3.gpx", b"junk"), ("one3.gpx", gpx_bytes(self.info, seconds=0)), ("far3.gpx", gpx_bytes(self.info, after_s=9999, seconds=20))):
            bad = data.attach_gpx(rec, self._write(name, raw))
            self.assertIsNone(bad.route, name)
            data.adopt_gpx(rec, bad)
            self.assertIs(rec.route, route, name)
            self.assertIs(rec.session.route, session_route, f"{name}: the session shows what the recording shows")
            self.assertEqual(rec.route_note, "", "a route is there: no sentence about the file that failed is kept as the state of the map")
        self.assertTrue(any("could not be used" in n for n in rec.notes), "the sentences about the files that failed are in the notes")

    def test_a_second_good_file_replaces_the_route(self):
        rec = data.load(self.info["path"], gpx_path=STATE["gpx"])
        other = self._write("other.gpx", gpx_bytes(self.info, after_s=20, seconds=20, seed=7))
        result = data.attach_gpx(rec, other)
        data.adopt_gpx(rec, result)
        self.assertEqual(rec.route.n, 21)

    def test_saved_time_shifts_of_the_route_are_applied_as_the_web_viewer_applies_them(self):
        base = data.load(self.info["path"], gpx_path=STATE["gpx"])
        folder = tmp_path("shifts")
        key = annotations.store_key(server.store_key_source(base.session))
        alignment.AlignmentStore(folder, key).replace({"route": 2.5}, None)
        rec = data.load(self.info["path"], gpx_path=STATE["gpx"], annotations_dir=folder)
        self.assertEqual(rec.route.n, base.route.n)
        for i in (0, 7, rec.route.n - 1):
            self.assertAlmostEqual(rec.route.t_ms[i] - base.route.t_ms[i], 2500.0, places=6)
        self.assertEqual(list(rec.route.lat), list(base.route.lat))
        web = server.default_session_factory("UTC", STATE["gpx"], annotations_dir=folder)(library.make_entry(self.info["path"])).route_json()
        self.assertEqual(list(rec.route.t_ms), web["t_ms"])

    def shifted_folder(self, name, seconds):
        base = data.load(self.info["path"])
        folder = tmp_path(name)
        alignment.AlignmentStore(folder, annotations.store_key(server.store_key_source(base.session))).replace({"route": seconds}, None)
        return folder

    def test_a_saved_route_shift_is_applied_when_the_file_is_attached_after_the_recording_is_open(self):
        """The window never hands a GPS file to data.load (the loader does not know it): the menu, --gpx and the offered file all go through attach_gpx, so the
        saved shift has to count there too. A phone clock that is 20 minutes off, corrected by a saved shift of +1200 s, must give a route and not "does not overlap"."""
        folder = self.shifted_folder("shifts-attach", 1200.0)
        early = self._write("twenty-minutes-early.gpx", gpx_bytes(self.info, after_s=GPX_AFTER_S - 1200))
        web = server.default_session_factory("UTC", early, annotations_dir=folder)(library.make_entry(self.info["path"])).route_json()
        want = [(p["t_ns"] - self.info["start_ns"]) / 1e6 + 1_200_000.0 for p in generator_points(self.info, after_s=GPX_AFTER_S - 1200)]
        self.assertEqual(len(web["t_ms"]), len(want))
        loaded = data.load(self.info["path"], gpx_path=early, annotations_dir=folder)
        rec = data.load(self.info["path"], annotations_dir=folder)
        self.assertIsNone(rec.route)
        result = data.attach_gpx(rec, early, annotations_dir=folder)
        self.assertEqual(result.sentence, "")
        for name, route in (("load", loaded.route), ("attach", result.route)):
            self.assertIsNotNone(route, name)
            self.assertEqual(list(route.t_ms), web["t_ms"], name)
            self.assertEqual(list(route.lat), web["lat"], name)
            for got, expected in zip(route.t_ms, want):
                self.assertAlmostEqual(got, expected, places=6)
        self.assertTrue(any("is shifted by +1200 s" in n for n in result.notes), result.notes)
        data.adopt_gpx(rec, result)
        self.assertEqual(rec.session.offsets_s, {"route": 1200.0})
        without = data.attach_gpx(data.load(self.info["path"]), early, annotations_dir=tmp_path("no-shifts-in-this-folder"))
        self.assertIsNone(without.route, "the same file without the saved shift does not overlap the recording")
        self.assertTrue(without.sentence.startswith("The GPS track does not overlap this recording"))

    def test_a_file_that_is_refused_puts_the_route_and_the_saved_shifts_back_as_they_were(self):
        folder = self.shifted_folder("shifts-refuse", 1200.0)
        rec = data.load(self.info["path"], annotations_dir=folder)
        self.assertEqual((rec.route, rec.session.offsets_s), (None, {}), "no route yet: the saved shift has nothing to move")
        far = self._write("far-even-shifted.gpx", gpx_bytes(self.info, after_s=9999, seconds=20))
        refused = data.attach_gpx(rec, far, annotations_dir=folder)
        self.assertEqual((refused.route, refused.sentence), (None, data.NO_OVERLAP_SHIFTED_SENTENCE))
        self.assertEqual((rec.session.route, rec.session.offsets_s), (None, {}))
        early = self._write("early-again.gpx", gpx_bytes(self.info, after_s=GPX_AFTER_S - 1200))
        data.adopt_gpx(rec, data.attach_gpx(rec, early, annotations_dir=folder))
        route, session_route, revision = rec.route, rec.session.route, rec.session.alignment_revision
        self.assertEqual(rec.session.offsets_s, {"route": 1200.0})
        one = self._write("one-early.gpx", gpx_bytes(self.info, after_s=GPX_AFTER_S - 1200, seconds=0))
        for name in (one, far, self._write("junk-after-shift.gpx", b"junk")):
            bad = data.attach_gpx(rec, name, annotations_dir=folder)
            data.adopt_gpx(rec, bad)
            self.assertIsNone(bad.route)
            self.assertIs(rec.route, route)
            self.assertIs(rec.session.route, session_route)
            self.assertEqual((rec.session.offsets_s, rec.session.alignment_revision), ({"route": 1200.0}, revision), name)


# ------------------------------------------------------------------------------------------------------------------------------ no network, no web engine, plain files
class SourceRules(unittest.TestCase):
    FILES = ("gazewake_qt/map_panel.py", "gazewake_qt/route_geometry.py")
    FORBIDDEN = ("socket", "urllib", "http", "ssl", "ftplib", "requests", "asyncio", "subprocess", "webbrowser", "PySide6.QtNetwork", "PySide6.QtWebEngineCore",
                 "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebView", "PySide6.QtLocation", "PySide6.QtPositioning", "PySide6.QtQuick",
                 "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtMultimedia")

    def sources(self):
        return {f: (ROOT / f).read_text(encoding="utf-8") for f in self.FILES}

    def test_the_map_imports_no_network_web_or_location_module(self):
        for f, src in self.sources().items():
            for node in ast.walk(ast.parse(src)):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
                for name in names:
                    for bad in self.FORBIDDEN:
                        self.assertFalse(name == bad or name.startswith(bad + "."), f"{f} imports {name}")
            self.assertNotRegex(src, r"(?i)https?://|\bwww\.", f"{f} holds no web address")

    def test_the_files_are_plain_ascii_with_lf_line_ends_and_have_no_private_names(self):
        paths = [ROOT / f for f in self.FILES] + [Path(__file__)]
        for p in paths:
            raw = p.read_bytes()
            self.assertNotIn(b"\r", raw, f"{p.name} has CR characters")
            self.assertTrue(all(b < 128 for b in raw), f"{p.name} is not plain ASCII")
            text = raw.decode("ascii")
            for word in ("cl" + "aude", "anthro" + "pic"):
                self.assertNotIn(word, text.lower(), p.name)
            self.assertIsNone(re.search(r"[A-Za-z]:[\\/]+Users[\\/]+", text), f"{p.name} names a user folder")

    def test_nothing_in_the_map_or_in_this_file_sleeps_or_waits_by_the_clock(self):
        for p in [ROOT / f for f in self.FILES] + [Path(__file__)]:
            for node in ast.walk(ast.parse(p.read_bytes(), filename=str(p))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, ("sleep", "qWait", "msleep", "usleep"), f"{p.name}:{node.lineno}")


# ------------------------------------------------------------------------------------------------------------------------------ PySide6 needed: the panel
def qt_app():
    from gazewake_qt import appearance
    appearance.prepare_offscreen()
    return appearance.make_app()


def pump(app, condition=None, timeout=5.0):
    from gazewake_qt import selftest
    return selftest.pump(app, condition, timeout)


class QtRig:
    """A made-up recording with a route, a controller on a scripted player, and the panels that the tests look at."""

    def __init__(self, tm, with_route=True, path=None):
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        self.rec = data.load(path or STATE["info"]["path"], gpx_path=STATE["gpx"] if with_route else None)
        self.player = FakePlayer(self.rec.frame_ms, auto=True)
        self.ctl = Controller(self.rec, player=self.player)


@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class MapPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gazewake_qt import appearance, map_panel
        cls.app = qt_app()
        cls.tm = appearance.ThemeManager(cls.app, "light")
        cls.mp = map_panel
        cls.keep = []

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet("")
        theme.set_current(theme.LIGHT)

    def setUp(self):
        self.tm.set_choice("light")

    def panel(self, with_route=True, size=(420, 420), path=None):
        from PySide6.QtCore import Qt
        rig = QtRig(self.tm, with_route, path)
        p = self.mp.MapPanel(rig.ctl, self.tm)
        p.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)                      # laid out and painted, never put on a screen (the platform is offscreen anyway)
        p.resize(*size)
        p.show()
        pump(self.app)
        p.rig = rig
        self.keep.append(p)
        return p

    def pump(self, condition=None, timeout=5.0):
        return pump(self.app, condition, timeout)

    @staticmethod
    def image(widget):
        return widget.grab().toImage()

    @staticmethod
    def hover_to(widget, point):
        """The pointer moves to `point` of `widget` with no button down: a mouse move event sent to this widget, in this process (QTest.mouseMove sends nothing without a
        button on this platform)."""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
        local = QPointF(point)
        ev = QMouseEvent(QEvent.Type.MouseMove, local, QPointF(widget.mapToGlobal(local.toPoint())), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev)

    def px(self, img, p):
        from PySide6.QtGui import QColor
        return QColor(img.pixel(int(round(p.x())), int(round(p.y()))))

    @staticmethod
    def near(c, hexcolour, tol=6):
        from PySide6.QtGui import QColor
        e = QColor(hexcolour)
        return abs(c.red() - e.red()) <= tol and abs(c.green() - e.green()) <= tol and abs(c.blue() - e.blue()) <= tol

    # ---- painting, both themes
    def test_the_route_is_painted_in_both_themes_on_the_panel_colour(self):
        from PySide6.QtCore import QPointF
        pan = self.panel()
        pan.view.set_option(grid=False)
        images = {}
        for choice, tokens in (("light", theme.LIGHT), ("dark", theme.DARK)):
            self.tm.set_choice(choice)
            self.pump()
            img = self.image(pan.view)
            images[choice] = img
            P = rg.PALETTE[choice]
            self.assertTrue(self.near(self.px(img, QPointF(3, 40)), tokens.panel, 1), "the background is the panel colour")
            k = pan.view.clean.n // 2
            around = [self.px(img, pan.view.px_of_fix(k) + QPointF(dx, dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
            self.assertTrue(any(self.near(c, P["route"], 8) for c in around), f"{choice}: the route colour is under a fix")
            route_pixels = sum(1 for y in range(0, img.height(), 2) for x in range(0, img.width(), 2) if self.near(self.px(img, QPointF(x, y)), P["route"], 8))
            self.assertGreater(route_pixels, 100, f"{choice}: pixels of the route colour")
        self.assertNotEqual(images["light"], images["dark"])

    def test_the_route_can_be_coloured_by_speed_and_by_accuracy_with_a_legend_in_both_themes(self):
        from PySide6.QtCore import QPointF
        pan = self.panel()
        pan.view.set_option(grid=False)
        for choice in ("light", "dark"):
            self.tm.set_choice(choice)
            seen = {}
            for mode in ("plain", "speed", "accuracy"):
                pan.set_mode(mode)
                self.assertEqual(pan.view.mode, mode)
                self.pump()
                img = self.image(pan.view)
                colours = {self.px(img, pan.view.px_of_fix(k)).name() for k in range(2, pan.view.clean.n - 2, 3)}
                seen[mode] = len(colours)
                if mode != "plain":
                    cols = rg.bin_colours(choice == "dark")
                    for k in (3, 12, 24):
                        i = pan.view.clean.n // 2 + k - 12
                        want = cols[rg.segment_bins(pan.view.clean.speed if mode == "speed" else pan.view.clean.hacc, pan.view.clean.n)[i]]
                        around = [self.px(img, pan.view.px_of_fix(i) + QPointF(dx, dy)) for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)]
                        self.assertTrue(any(self.near(c, want, 10) for c in around), f"{choice} {mode}: step colour of the segment at fix {i}")
            self.assertGreater(seen["speed"], seen["plain"], "a coloured route has more than one colour on it")

    def test_a_marker_at_the_playhead_is_orange_in_the_live_state_and_grey_in_a_hole(self):
        from PySide6.QtCore import QPointF
        pan = self.panel()
        pan.view.set_option(grid=False)
        route = a_route(20, t0=10_000.0)
        pan.show_route(rg.RouteData(route.t_ms[:10] + array.array("d", (t + 20_000.0 for t in route.t_ms[10:])), route.lat, route.lon, route.speed_ms, route.hacc_m))
        for choice in ("light", "dark"):
            self.tm.set_choice(choice)
            P = rg.PALETTE[choice]
            for ms, state, colour in ((14_500.0, "live", P["live"]), (25_000.0, "stale", P["stale"])):
                pan.ctl.seek_time(ms)
                self.pump()
                self.assertEqual(pan.view.position_now().state, state)
                x, y = pan.view.marker_px()
                self.assertTrue(self.near(self.px(self.image(pan.view), QPointF(x, y)), colour, 3), f"{choice} {state}")

    def test_the_sentence_says_why_the_marker_is_grey(self):
        pan = self.panel()
        route = a_route(20, t0=10_000.0)
        pan.show_route(rg.RouteData(route.t_ms[:10] + array.array("d", (t + 20_000.0 for t in route.t_ms[10:])), route.lat, route.lon, route.speed_ms, route.hacc_m))
        for ms, start in ((5_000.0, "No GPS yet"), (25_000.0, "No GPS signal for 21 s"), (80_000.0, "The GPS record has ended"), (12_500.0, "")):
            pan.ctl.seek_time(ms)
            self.pump()
            self.assertEqual(pan.view.state_note()[:len(start)], start)
            self.assertEqual(bool(pan.view.state_note()), bool(start))

    def test_the_marker_is_between_two_fixes_half_way_between_them(self):
        pan = self.panel()
        c = pan.view.clean
        k = c.n // 2
        pan.ctl.seek_time((c.t[k] + c.t[k + 1]) / 2.0)
        self.pump()
        a, b, m = pan.view.px_of_fix(k), pan.view.px_of_fix(k + 1), pan.view.marker_px()
        self.assertAlmostEqual(m[0], (a.x() + b.x()) / 2.0, delta=1e-6)
        self.assertAlmostEqual(m[1], (a.y() + b.y()) / 2.0, delta=1e-6)

    def test_the_accuracy_circle_is_drawn_only_when_it_is_asked_for(self):
        from PySide6.QtCore import QPointF
        pan = self.panel()
        pan.view.set_option(grid=False)
        c = pan.view.clean
        k = max(range(c.n // 3, 2 * c.n // 3), key=lambda i: c.hacc[i])                   # a fix with a wide circle round it
        pan.ctl.seek_time(c.t[k])
        self.pump()
        x, y = pan.view.marker_px()
        acc = c.hacc[k] * pan.view.view.scale
        self.assertGreater(acc, 14.0)
        probe = QPointF(x + acc * 0.8, y)
        before = self.px(self.image(pan.view), probe).name()
        pan.act_circle.setChecked(True)
        self.pump()
        after = self.px(self.image(pan.view), probe).name()
        self.assertNotEqual(before, after, "the circle tints the ground inside the reported accuracy")
        pan.act_circle.setChecked(False)
        self.pump()
        self.assertEqual(self.px(self.image(pan.view), probe).name(), before)

    def test_the_picture_is_made_at_the_pixel_ratio_of_the_screen(self):
        from PySide6.QtCore import QPointF
        pan = self.panel()
        view = pan.view
        view.set_option(grid=False)
        with mock.patch.object(self.mp.MapView, "devicePixelRatioF", return_value=2.0):
            view._layer = None
            pm = view._ensure_layer()
            self.assertEqual(pm.devicePixelRatio(), 2.0)
            self.assertEqual((pm.width(), pm.height()), (2 * view.width(), 2 * view.height()))
            img = pm.toImage()
            k = view.clean.n // 2
            p = view.px_of_fix(k)
            colour = self.px(img, QPointF(2 * p.x(), 2 * p.y()))
            around = [self.px(img, QPointF(2 * p.x() + dx, 2 * p.y() + dy)) for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)]
            self.assertTrue(any(self.near(c, rg.PALETTE["light"]["route"], 8) for c in around), colour.name())
        view._layer = None

    def test_a_resize_refits_the_whole_route_and_a_zoomed_view_keeps_its_place(self):
        pan = self.panel()
        view = pan.view
        for size in ((600, 420), (260, 500)):
            pan.resize(*size)
            self.pump()
            v = view.view
            self.assertTrue(view.auto_fit)
            for k in (0, view.clean.n - 1):
                px, py = view.px_of_fix(k).x(), view.px_of_fix(k).y()
                self.assertTrue(0 <= px <= view.width() and 0 <= py <= view.height(), (size, px, py))
            self.assertEqual((v.width, v.height), (float(view.width()), float(view.height())))
        pan.resize(420, 420)
        self.pump()
        view.zoom(2.0, 100.0, 100.0)
        centre = view.view.to_world(view.width() / 2.0, view.height() / 2.0)
        scale = view.view.scale
        pan.resize(520, 380)
        self.pump()
        self.assertFalse(view.auto_fit)
        self.assertEqual(view.view.scale, scale)
        now = view.view.to_world(view.width() / 2.0, view.height() / 2.0)
        self.assertAlmostEqual(now[0], centre[0], places=9)
        self.assertAlmostEqual(now[1], centre[1], places=9)

    # ---- the empty state and the buttons
    def test_without_a_route_the_panel_says_so_and_offers_the_open_button(self):
        pan = self.panel(with_route=False, size=(320, 300))
        self.assertIs(pan.stack.currentWidget(), pan.empty)
        self.assertEqual(pan.empty.title.text(), "No GPS route for this recording")
        self.assertEqual(pan.empty.open_btn.text(), "Open GPS route (GPX)...")
        self.assertIn("needs no internet", pan.empty.hint.text())
        self.assertFalse(pan.bar.isVisibleTo(pan), "the colouring buttons mean nothing without a route")
        self.assertFalse(pan.foot.isVisibleTo(pan))
        self.assertEqual(pan.status.text(), "")
        for choice in ("light", "dark"):
            self.tm.set_choice(choice)
            self.pump()
            img = self.image(pan)
            self.assertFalse(img.isNull())

    def test_the_status_line_says_how_many_fixes_and_how_long_the_route_is(self):
        pan = self.panel()
        self.assertIs(pan.stack.currentWidget(), pan.view)
        self.assertEqual(pan.status.text(), rg.status_text(pan.view.clean))
        self.assertTrue(pan.status.text().startswith(f"Route: {pan.rec.route.n:,} fixes, "))
        self.assertTrue(pan.status.text().endswith("the phone clock is assumed right to about 1 second"))
        self.assertTrue(pan.bar.isVisibleTo(pan))

    def test_the_buttons_have_room_for_their_words_in_a_narrow_dock(self):
        pan = self.panel(size=(290, 400))
        for b in list(pan.mode_buttons.values()) + [pan.fit_btn, pan.more_btn]:
            self.assertTrue(b.isVisibleTo(pan), b.text())
            self.assertGreaterEqual(b.width(), b.sizeHint().width(), f"{b.text()!r} is not cut short")
        self.assertLessEqual(pan.minimumSizeHint().width(), 290, "the panel does not push its dock wider than the default side panels")

    def test_a_route_without_speed_values_has_no_speed_colouring(self):
        pan = self.panel()
        r = a_route(30, speed=False)
        pan.show_route(r)
        self.assertEqual(pan.view.available_modes(), ("plain", "accuracy"))
        self.assertFalse(pan.mode_buttons["speed"].isVisibleTo(pan))
        pan.set_mode("speed")
        self.assertEqual(pan.view.mode, "plain")

    # ---- the mouse
    def far_from_route(self, view, distance_px):
        """A point that is at least `distance_px` pixels from the route line by a plain scan (None when the panel has none)."""
        c = view.clean
        pts = [view.px_of_fix(i) for i in range(c.n)]
        xs, ys = [p.x() for p in pts], [p.y() for p in pts]
        for gx in range(8, view.width(), 20):
            for gy in range(8, view.height(), 20):
                if RouteGeometry._scan(xs, ys, gx, gy)[2] >= distance_px:
                    from PySide6.QtCore import QPoint
                    return QPoint(gx, gy)
        return None

    def test_a_click_on_the_route_seeks_to_the_time_of_the_nearest_fix(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        pan = self.panel()
        view, c = pan.view, pan.view.clean
        for k in (3, c.n // 2, c.n - 3):
            QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, view.px_of_fix(k).toPoint())
            self.assertEqual(pan.ctl.playhead_ms, c.t[k], k)
        self.assertEqual(pan.ctl.player.calls[-1], ("seekToTime", c.t[c.n - 3]), "the video is asked for the picture of that time")
        k = c.n // 2                                                                          # a click beside the route, within the tolerance, finds the nearest fix too
        p = view.px_of_fix(k)
        q = QPoint(int(round(p.x() + 9)), int(round(p.y() + 9)))
        xs, ys = [view.px_of_fix(i).x() for i in range(c.n)], [view.px_of_fix(i).y() for i in range(c.n)]
        fix, _fd, rd = RouteGeometry._scan(xs, ys, q.x(), q.y())
        self.assertLessEqual(rd, rg.PICK_TOLERANCE_PX)
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, q)
        self.assertEqual(pan.ctl.playhead_ms, c.t[fix])

    def test_a_click_far_from_the_route_does_nothing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        pan = self.panel()
        view = pan.view
        away = self.far_from_route(view, rg.PICK_TOLERANCE_PX + 6)
        self.assertIsNotNone(away)
        pan.ctl.seek_time(33_000.0)
        calls, centre = len(pan.ctl.player.calls), (view.view.cx, view.view.cy)
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, away)
        self.assertEqual(pan.ctl.playhead_ms, 33_000.0)
        self.assertEqual(len(pan.ctl.player.calls), calls)
        self.assertEqual((view.view.cx, view.view.cy), centre, "a click that does not move is no pan either")

    def test_dragging_along_the_route_scrubs_and_letting_go_seeks_nothing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        pan = self.panel()
        view, c = pan.view, pan.view.clean
        a, b = 5, c.n - 6
        QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, view.px_of_fix(a).toPoint())
        self.assertEqual(pan.ctl.playhead_ms, c.t[a])
        for k in range(a, b + 1):
            QTest.mouseMove(view, view.px_of_fix(k).toPoint())
            self.assertEqual(pan.ctl.playhead_ms, c.t[k], k)
        calls = len(pan.ctl.player.calls)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, view.px_of_fix(b).toPoint())
        self.assertEqual(len(pan.ctl.player.calls), calls, "the release is not a second seek")
        self.assertEqual(pan.ctl.playhead_ms, c.t[b])
        self.assertIsNone(view.drag)

    def test_dragging_from_far_away_pans_and_does_not_seek(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        pan = self.panel()
        view = pan.view
        away = self.far_from_route(view, rg.PICK_TOLERANCE_PX + 6)
        pan.ctl.seek_time(30_000.0)
        calls = len(pan.ctl.player.calls)
        before = view.px_of_fix(10)
        QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, away)
        for step in range(1, 6):
            QTest.mouseMove(view, away + QPoint(6 * step, -4 * step))
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, away + QPoint(30, -20))
        after = view.px_of_fix(10)
        self.assertAlmostEqual(after.x() - before.x(), 30.0, delta=1e-6)
        self.assertAlmostEqual(after.y() - before.y(), -20.0, delta=1e-6)
        self.assertEqual(len(pan.ctl.player.calls), calls)
        self.assertEqual(pan.ctl.playhead_ms, 30_000.0)
        self.assertFalse(view.auto_fit)

    def test_the_middle_button_the_right_button_and_shift_pan_even_on_the_route(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        pan = self.panel()
        view = pan.view
        on_route = view.px_of_fix(view.clean.n // 2).toPoint()
        pan.ctl.seek_time(30_000.0)
        calls = len(pan.ctl.player.calls)
        for button, mods in ((Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier), (Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier),
                             (Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)):
            view.fit()
            before = view.px_of_fix(4)
            QTest.mousePress(view, button, mods, on_route)
            QTest.mouseMove(view, on_route + QPoint(25, 10))
            QTest.mouseRelease(view, button, mods, on_route + QPoint(25, 10))
            after = view.px_of_fix(4)
            self.assertAlmostEqual(after.x() - before.x(), 25.0, delta=1e-6, msg=str(button))
            self.assertAlmostEqual(after.y() - before.y(), 10.0, delta=1e-6)
        self.assertEqual(len(pan.ctl.player.calls), calls)
        self.assertEqual(pan.ctl.playhead_ms, 30_000.0)

    def test_the_wheel_zooms_about_the_pointer_to_its_limits_and_a_double_click_shows_the_whole_route(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        pan = self.panel()
        view = pan.view

        def wheel(x, y, delta):
            ev = QWheelEvent(QPointF(x, y), QPointF(view.mapToGlobal(QPoint(x, y))), QPoint(0, 0), QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                             Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(view, ev)
        fit_scale = view.view.scale
        under = view.view.to_world(130.0, 90.0)
        wheel(130, 90, 120)
        self.assertAlmostEqual(view.view.scale, fit_scale * self.mp.WHEEL_STEP, places=9)
        again = view.view.to_world(130.0, 90.0)
        self.assertAlmostEqual(under[0], again[0], places=7)
        self.assertAlmostEqual(under[1], again[1], places=7)
        self.assertFalse(view.auto_fit)
        for _ in range(40):
            wheel(130, 90, 120)
        self.assertEqual(view.view.scale, rg.MAX_SCALE)
        for _ in range(80):
            wheel(130, 90, -120)
        self.assertAlmostEqual(view.view.scale, rg.min_scale_for(fit_scale), places=12)
        QTest.mouseDClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(3, 3))
        self.assertEqual(view.view.scale, fit_scale)
        self.assertTrue(view.auto_fit)

    def test_hovering_the_route_marks_the_fix_and_tells_its_time_and_speed(self):
        pan = self.panel()
        view, c = pan.view, pan.view.clean
        k = c.n // 3
        seen = []
        view.hoverChanged.connect(seen.append)
        self.hover_to(view, view.px_of_fix(k).toPoint())
        self.assertEqual(view.hover, k)
        text = view.tooltip_for(k)
        self.assertIn(f"{c.speed[k]:.1f} m/s ({c.speed[k] * 3.6:.1f} km/h)", text)
        self.assertIn("GPS +/-", text)
        self.assertTrue(text.startswith("0:"), text)
        self.assertIn("(UTC ", text)
        away = self.far_from_route(view, rg.PICK_TOLERANCE_PX + 6)
        self.hover_to(view, away)
        self.assertEqual(view.hover, -1)
        self.assertEqual(seen, [k, -1])
        self.hover_to(view, view.px_of_fix(k).toPoint())
        view.leaveEvent(None)
        self.assertEqual(view.hover, -1)

    def test_the_hover_ring_is_painted_on_the_fix(self):
        from PySide6.QtCore import QPointF
        pan = self.panel()
        pan.view.set_option(grid=False)
        view = pan.view
        k = view.clean.n // 3
        before = self.image(view)
        self.hover_to(view, view.px_of_fix(k).toPoint())
        after = self.image(view)
        p = view.px_of_fix(k)
        ring = QPointF(p.x() + 8, p.y())
        self.assertNotEqual(self.px(before, ring).name(), self.px(after, ring).name())

    # ---- the keys
    def test_the_keys_of_the_map_zoom_fit_pan_and_go_to_the_next_fix(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        pan = self.panel()
        view, c = pan.view, pan.view.clean
        fit_scale = view.view.scale
        QTest.keyClick(view, Qt.Key.Key_Plus)
        self.assertAlmostEqual(view.view.scale, fit_scale * self.mp.KEY_ZOOM)
        QTest.keyClick(view, Qt.Key.Key_Minus)
        self.assertAlmostEqual(view.view.scale, fit_scale, places=9)
        QTest.keyClick(view, Qt.Key.Key_Plus)
        before = view.px_of_fix(4)
        QTest.keyClick(view, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        after = view.px_of_fix(4)
        self.assertAlmostEqual(after.x() - before.x(), 0.2 * view.width(), delta=1e-6)
        QTest.keyClick(view, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.assertLess(view.px_of_fix(4).y(), after.y())
        QTest.keyClick(view, Qt.Key.Key_0)
        self.assertEqual(view.view.scale, fit_scale)
        self.assertTrue(view.auto_fit)
        pan.ctl.seek_time(c.t[10] + 100.0)
        QTest.keyClick(view, Qt.Key.Key_PageDown)
        self.assertEqual(pan.ctl.playhead_ms, c.t[11])
        QTest.keyClick(view, Qt.Key.Key_PageUp)
        self.assertEqual(pan.ctl.playhead_ms, c.t[10])
        pan.ctl.seek_time(c.t[0])
        QTest.keyClick(view, Qt.Key.Key_PageUp)
        self.assertEqual(pan.ctl.playhead_ms, c.t[0], "there is no fix before the first one")
        pan.ctl.seek_time(c.t[c.n - 1])
        QTest.keyClick(view, Qt.Key.Key_PageDown)
        self.assertEqual(pan.ctl.playhead_ms, c.t[c.n - 1])

    def test_keeping_the_position_in_view_moves_the_map_when_the_marker_leaves_it(self):
        pan = self.panel()
        view, c = pan.view, pan.view.clean
        view.zoom(6.0, 10.0, 10.0)
        pan.act_follow.setChecked(True)
        for k in (0, c.n // 2, c.n - 1):
            pan.ctl.seek_time(c.t[k])
            self.pump()
            x, y = view.marker_px()
            self.assertTrue(0.2 * view.width() <= x <= 0.8 * view.width() and 0.2 * view.height() <= y <= 0.8 * view.height(), (k, x, y))
        pan.act_follow.setChecked(False)

    # ---- reading a file
    def test_a_gpx_file_is_read_on_a_thread_of_its_own_and_then_shown(self):
        pan = self.panel(with_route=False)
        seen = {}
        real = data.attach_gpx

        def spy(rec, path):
            seen["thread"] = threading.get_ident()
            return real(rec, path)
        done = []
        pan.finished.connect(lambda: done.append(1))
        with mock.patch.object(data, "attach_gpx", spy):
            self.assertTrue(pan.load_gpx(STATE["gpx"]))
            self.assertTrue(pan.busy)
            self.assertIn("Reading the GPS file", pan.empty.note.text(), "the empty page says that the file is being read")
            self.assertTrue(self.pump(lambda: done, 10.0))
        self.assertNotEqual(seen["thread"], threading.get_ident())
        self.assertFalse(pan.busy)
        self.assertIs(pan.stack.currentWidget(), pan.view)
        self.assertEqual(pan.rec.route.n, GPX_SECONDS + 1)
        self.assertEqual(pan.view.clean.n, GPX_SECONDS + 1)

    def test_a_second_file_is_not_started_while_one_is_read(self):
        pan = self.panel(with_route=False)
        release, entered = threading.Event(), threading.Event()
        real = data.attach_gpx

        def slow(rec, path):
            entered.set()
            release.wait(10.0)
            return real(rec, path)
        with mock.patch.object(data, "attach_gpx", slow):
            self.assertTrue(pan.load_gpx(STATE["gpx"]))
            self.assertTrue(entered.wait(5.0))
            self.assertFalse(pan.load_gpx(STATE["gpx"]), "refused, not queued")
            self.assertFalse(pan.empty.open_btn.isEnabled(), "the buttons that start a read are off meanwhile")
            release.set()
            self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
        self.assertTrue(pan.empty.open_btn.isEnabled())
        self.assertIsNotNone(pan.rec.route)

    def test_a_file_that_cannot_be_used_is_said_and_a_route_that_was_there_stays(self):
        pan = self.panel(with_route=False)
        bad = tmp_path("not-a-track.gpx")
        bad.write_bytes(b"not xml")
        messages = []
        pan.message.connect(messages.append)
        pan.load_gpx(str(bad))
        self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
        self.assertIs(pan.stack.currentWidget(), pan.empty)
        self.assertIn("could not be used", pan.empty.note.text())
        self.assertTrue(pan.empty.note.isVisibleTo(pan))
        self.assertTrue(messages and messages[-1].endswith("."))
        pan.load_gpx(STATE["gpx"])
        self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
        route, clean = pan.rec.route, pan.view.clean
        self.assertIsNotNone(route)
        pan.load_gpx(str(bad))
        self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
        self.assertIs(pan.rec.route, route)
        self.assertIs(pan.view.clean, clean)
        self.assertIs(pan.stack.currentWidget(), pan.view)
        self.assertIn("could not be used", pan.status.text(), "the sentence about the file that failed is in the status line")
        self.assertEqual(messages[-1][:30], "The GPS file could not be used")

    def test_the_open_button_asks_for_a_file_and_a_closed_dialog_does_nothing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        pan = self.panel(with_route=False)
        asked = []
        with mock.patch.object(self.mp, "ask_for_gpx", lambda parent=None, folder="": asked.append(folder) or ""):
            QTest.mouseClick(pan.empty.open_btn, Qt.MouseButton.LeftButton)
            self.assertEqual(len(asked), 1)
            self.assertFalse(pan.busy)
            self.assertIsNone(pan.rec.route)
        with mock.patch.object(self.mp, "ask_for_gpx", lambda parent=None, folder="": STATE["gpx"]):
            QTest.mouseClick(pan.empty.open_btn, Qt.MouseButton.LeftButton)
            self.assertTrue(self.pump(lambda: pan.rec.route is not None, 10.0))

    # ---- the offer of the file next to the recording
    def study_layout(self, gpx_names=("route_01-02_10-00.gpx",)):
        root = Path(tempfile.mkdtemp(dir=STATE["tmp"].name))
        zip_path = root / "P01" / "eyetracker" / "export.zip"
        zip_path.parent.mkdir(parents=True)
        zip_path.write_bytes(Path(STATE["info"]["path"]).read_bytes())
        (root / "P01" / "gps").mkdir()
        files = []
        for name in gpx_names:
            f = root / "P01" / "gps" / name
            f.write_bytes(gpx_bytes(STATE["info"]))
            files.append(f)
        return zip_path, files

    @contextlib.contextmanager
    def no_gpx_may_be_read(self):
        """Any attempt to read a .gpx file, or to parse one, is refused and written down in the list that this gives: the test asserts that it stays empty (an exception
        alone would not do: the panel's worker thread catches whatever its reader raises)."""
        real_open, real_read = builtins.open, Path.read_bytes
        attempts = []

        def guarded_open(file, *a, **k):
            if str(file).lower().endswith(".gpx"):
                attempts.append(("open", str(file)))
                raise AssertionError(f"a GPS file was opened before the person agreed: {file}")
            return real_open(file, *a, **k)

        def guarded_read(self, *a, **k):
            if str(self).lower().endswith(".gpx"):
                attempts.append(("read_bytes", str(self)))
                raise AssertionError(f"a GPS file was read before the person agreed: {self}")
            return real_read(self, *a, **k)

        def refuse(*a, **k):
            attempts.append(("reader", a))
            raise AssertionError("a GPS file was read before the person agreed")
        with mock.patch.object(builtins, "open", guarded_open), mock.patch.object(Path, "read_bytes", guarded_read), mock.patch.object(data, "attach_gpx", refuse), \
                mock.patch("gazewake.gpx.parse_gpx_with_warnings", refuse), mock.patch("gazewake.gpx.parse_gpx", refuse):
            yield attempts

    def test_the_file_next_to_the_recording_is_offered_and_never_read_before_the_click(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        zip_path, files = self.study_layout()
        with self.no_gpx_may_be_read() as attempts:
            pan = self.panel(with_route=False, size=(320, 340), path=str(zip_path))
            self.pump()
            self.assertEqual(attempts, [], "no GPS file is opened, read or parsed while the person has not agreed")
            self.assertEqual(os.path.basename(pan.suggestion), files[0].name)
            self.assertTrue(pan.empty.use_btn.isVisibleTo(pan) and pan.empty.offer.isVisibleTo(pan))
            self.assertIn(files[0].name, pan.empty.use_btn.text())
            self.assertTrue(pan.empty.use_btn.text().startswith("Use ") and pan.empty.use_btn.text().endswith("?"))
            for text in (pan.empty.use_btn.text(), pan.empty.offer.text(), pan.empty.use_btn.toolTip()):
                self.assertNotIn("P01", text, "only the name of the file is shown, not the folders")
            self.assertIsNone(pan.rec.route)
            self.assertFalse(pan.busy)
            self.assertEqual(attempts, [])
        QTest.mouseClick(pan.empty.use_btn, Qt.MouseButton.LeftButton)
        self.assertTrue(pan.busy)
        self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
        self.assertEqual(pan.rec.route.n, GPX_SECONDS + 1)
        self.assertIsNone(pan.suggestion)
        self.assertFalse(pan.empty.use_btn.isVisibleTo(pan))

    def test_there_is_no_offer_for_no_file_or_two_and_none_again_for_a_file_that_failed(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        for names in ((), ("a.gpx", "b.gpx")):
            zip_path, _ = self.study_layout(names)
            pan = self.panel(with_route=False, path=str(zip_path))
            self.assertIsNone(pan.suggestion, names)
            self.assertFalse(pan.empty.use_btn.isVisibleTo(pan))
        zip_path, files = self.study_layout()
        files[0].write_bytes(b"broken")
        pan = self.panel(with_route=False, path=str(zip_path))
        self.assertEqual(os.path.basename(pan.suggestion), files[0].name)
        QTest.mouseClick(pan.empty.use_btn, Qt.MouseButton.LeftButton)
        self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
        self.assertIsNone(pan.suggestion, "a file that was tried is not offered again")
        self.assertIn("could not be used", pan.empty.note.text())

    def test_a_recording_that_has_a_route_makes_no_offer(self):
        zip_path, _ = self.study_layout()
        pan = self.panel(with_route=True, path=str(zip_path))
        self.assertIsNone(pan.suggestion)
        self.assertFalse(pan.empty.use_btn.isVisibleTo(pan))

    # ---- no network
    def test_no_socket_is_opened_when_a_route_is_read_painted_and_clicked(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        calls = []

        def forbidden(*a, **k):
            calls.append(a)
            raise AssertionError("a network call was made")
        with mock.patch.object(socket.socket, "connect", forbidden), mock.patch.object(socket.socket, "connect_ex", forbidden), mock.patch.object(socket, "create_connection", forbidden), \
                mock.patch.object(socket, "getaddrinfo", forbidden), mock.patch.object(socket, "gethostbyname", forbidden):
            pan = self.panel(with_route=False)
            pan.load_gpx(STATE["gpx"])
            self.assertTrue(self.pump(lambda: not pan.busy, 10.0))
            for choice in ("light", "dark"):
                self.tm.set_choice(choice)
                for mode in ("plain", "speed", "accuracy"):
                    pan.set_mode(mode)
                    self.image(pan)
            QTest.mouseClick(pan.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pan.view.px_of_fix(7).toPoint())
            pan.view.zoom(2.0)
            pan.view.fit()
        self.assertEqual(calls, [])


# ------------------------------------------------------------------------------------------------------------------------------ the panel inside the window
@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class MapInTheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gazewake_qt import appearance, map_panel
        cls.app = qt_app()
        cls.tm = appearance.ThemeManager(cls.app, "light")
        cls.mp = map_panel
        cls.windows = []

    @classmethod
    def tearDownClass(cls):
        for w in cls.windows:
            w.close()
        pump(cls.app, None, 0.1)
        cls.app.setStyleSheet("")
        theme.set_current(theme.LIGHT)

    def window(self, ini="map-window.ini", with_route=True, show=True):
        from gazewake_qt.window import MainWindow
        rig = QtRig(self.tm, with_route)
        win = MainWindow(rig.rec, self.tm, settings_path=tmp_path(ini), controller=rig.ctl)
        win.setAnimated(False)
        win.rig = rig
        self.windows.append(win)
        self.addCleanup(win.close)                                                       # one window at a time: only the newest one can become the active window
        if show:
            from PySide6.QtWidgets import QApplication
            win.show()
            win.activateWindow()
            pump(self.app, lambda: QApplication.activeWindow() is win, 2.0)                  # the keys of the window (Space, the arrows) need the active window
        return win

    def test_the_map_dock_holds_the_map_panel_and_keeps_its_name_in_the_layout(self):
        win = self.window()
        self.assertIsInstance(win.map_panel, self.mp.MapPanel)
        self.assertIs(win.docks["map"].widget(), win.map_panel)
        self.assertEqual(win.docks["map"].objectName(), "dock_map")
        self.assertIn("map", win.docks)
        self.assertIsNotNone(win.map_panel.view.clean)
        self.assertGreater(win.map_panel.view.width(), 100)

    def test_the_layout_with_the_map_dock_saves_and_restores(self):
        win = self.window("map-layout.ini")
        win.tabifyDockWidget(win.docks["signals"], win.docks["map"])
        win.docks["timeline"].setFloating(True)
        win.docks["timeline"].resize(700, 300)
        pump(self.app, None, 0.3)
        snap = win.layout_snapshot()
        self.assertIn("dock_signals", snap["map"]["tabbed_with"])
        state = bytes(win.save_layout())
        win.reset_layout()
        pump(self.app, None, 0.3)
        self.assertNotEqual(win.layout_snapshot(), snap)
        self.assertTrue(win.restore_layout())
        pump(self.app, None, 0.3)
        self.assertEqual(win.layout_snapshot(), snap)
        self.assertEqual(bytes(win.saveState(1)), state)
        self.assertIs(win.docks["map"].widget(), win.map_panel)
        win.docks["map"].raise_()
        pump(self.app, None, 0.2)
        view = win.map_panel.view
        self.assertIsNotNone(view.clean)
        img = win.map_panel.grab().toImage()
        self.assertFalse(img.isNull())
        win.reset_layout()
        pump(self.app, None, 0.3)

    def test_the_map_dock_can_float_be_closed_and_be_shown_again_and_still_follows_the_clock(self):
        win = self.window()
        d = win.docks["map"]
        d.setFloating(True)
        pump(self.app, lambda: d.isFloating())
        win.ctl.seek_time(30_000.0)
        pump(self.app, None, 0.1)
        self.assertEqual(win.map_panel.view.now_ms, 30_000.0)
        d.setFloating(False)
        d.close()
        pump(self.app, None, 0.1)
        self.assertFalse(d.isVisible())
        win.ctl.seek_time(40_000.0)
        self.assertEqual(win.map_panel.view.now_ms, 40_000.0, "a hidden map still follows the clock")
        win.reset_layout()
        pump(self.app, None, 0.2)
        self.assertTrue(d.isVisible())

    def test_file_open_gps_route_shows_a_closed_map_asks_for_a_file_and_loads_it(self):
        win = self.window(with_route=False)
        file_menu = win.menuBar().actions()[0].menu()
        self.assertIn("Open GPS route (GPX)...", [a.text() for a in file_menu.actions()])
        win.docks["map"].close()
        pump(self.app, None, 0.1)
        asked = []
        with mock.patch.object(self.mp, "ask_for_gpx", lambda parent=None, folder="": asked.append(1) or ""):
            win.act_open_gpx.trigger()
        self.assertEqual(asked, [1])
        self.assertTrue(win.docks["map"].isVisible(), "the map is shown for the dialog")
        self.assertIsNone(win.rec.route)
        messages = []
        win.map_panel.message.connect(messages.append)
        with mock.patch.object(self.mp, "ask_for_gpx", lambda parent=None, folder="": STATE["gpx"]):
            win.act_open_gpx.trigger()
        self.assertTrue(pump(self.app, lambda: win.rec.route is not None, 10.0))
        self.assertEqual(win.statusBar().currentMessage(), messages[-1])
        self.assertTrue(messages[-1].startswith("GPS route read"))
        pump(self.app, None, 0.1)
        self.assertEqual(win.rec.route.n, GPX_SECONDS + 1)

    def test_a_click_on_the_map_moves_the_video_the_timeline_and_the_playback_bar(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        win = self.window()
        view = win.map_panel.view
        k = view.clean.n // 2
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, view.px_of_fix(k).toPoint())
        pump(self.app, None, 0.1)
        t = view.clean.t[k]
        self.assertEqual(win.ctl.playhead_ms, t)
        self.assertEqual(win.ctl.target_index, win.rec.frame_index_at(t))
        self.assertIn(f"frame {win.rec.frame_index_at(t):,}", win.playback.frame_label.text())

    def test_space_on_the_open_button_presses_it_and_does_not_play_the_video(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton
        win = self.window(with_route=False)
        btn = win.map_panel.empty.open_btn
        asked = []
        with mock.patch.object(self.mp, "ask_for_gpx", lambda parent=None, folder="": asked.append(1) or ""):
            btn.setFocus()
            pump(self.app, None, 0.1)
            QTest.keyClick(btn, Qt.Key.Key_Space)
            self.assertEqual(asked, [1], "Space presses the focused button")
        self.assertNotIn(("play",), win.rig.player.calls, "Space did not start the video")
        control = QPushButton("plain", win)                                              # the same key on a button that does not keep Space: the window's play shortcut takes it
        control.setFocus()
        pump(self.app, None, 0.1)
        QTest.keyClick(control, Qt.Key.Key_Space)
        self.assertIn(("play",), win.rig.player.calls, "(control: without the override Space is the window's play key)")

    def test_plus_zooms_the_map_while_space_stays_the_play_key_of_the_window(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        win = self.window()
        view = win.map_panel.view
        view.setFocus()
        pump(self.app, None, 0.1)
        scale = view.view.scale
        QTest.keyClick(view, Qt.Key.Key_Plus)
        self.assertGreater(view.view.scale, scale)
        QTest.keyClick(view, Qt.Key.Key_Space)
        self.assertIn(("play",), win.rig.player.calls, "Space stays the play key of the window")

    def test_the_open_gps_route_option_works_from_the_command_line_start(self):
        from PySide6.QtCore import QTimer
        from gazewake_qt import __main__ as cli
        from gazewake_qt import player_factory
        from qt_long_helpers import FakePlayer
        for w in self.windows:                                                           # the program ends when the last window is closed: the ones of the other tests must be closed first
            w.close()
        pump(self.app, None, 0.1)
        self.app.setQuitOnLastWindowClosed(True)
        self.addCleanup(self.app.setQuitOnLastWindowClosed, False)
        self.addCleanup(self.app.setStyleSheet, "")
        seen = {}

        def make(kind, rec, parent=None):
            return FakePlayer(rec.frame_ms, parent, auto=True)

        def hook(launcher):
            def ready(win):
                seen["win"] = win
                win.map_panel.finished.connect(lambda: (seen.update(route=win.rec.route is not None, shown=win.map_panel.stack.currentWidget() is win.map_panel.view),
                                                        QTimer.singleShot(0, win.close)))
            launcher.ready.connect(ready)
            guard = QTimer()
            guard.setSingleShot(True)
            guard.timeout.connect(lambda: (seen.setdefault("timeout", True), self.app.quit()))
            guard.start(20_000)
            seen["guard"] = guard
            self.addCleanup(guard.stop)
        with mock.patch("gazewake_qt.controller.make_player", make), mock.patch.object(player_factory, "resolve_kind", lambda kind: kind):
            code = cli.main(["--zip", STATE["info"]["path"], "--gpx", STATE["gpx"], "--settings", str(tmp_path("main-gpx.ini")), "--theme", "light"], on_started=hook)
        self.assertEqual(code, 0)
        self.assertNotIn("timeout", seen)
        self.assertTrue(seen.get("route") and seen.get("shown"), "the window opened, then the GPS file was read and the map shows it")


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 and PyAV (av) are needed")
class SelfTestWithAGpxFile(unittest.TestCase):
    """`python -m gazewake_qt --zip FILE --gpx FILE --selftest`: the map section of the headless self test, on a made-up clip."""

    def test_the_map_checks_of_the_self_test_pass_with_a_gpx_file_and_with_none(self):
        import qt_long_helpers
        from gazewake_qt import selftest
        app = qt_app()
        info = qt_long_helpers.neon_like_export(tmp_path("selftest-clip.zip"), n_frames=300)
        gpx = tmp_path("selftest-walk.gpx")
        gpx.write_bytes(gpx_bytes(info, after_s=1, seconds=7))
        for gpx_path, expected in ((str(gpx), 7), (None, 1)):
            lines = []
            with tempfile.TemporaryDirectory(prefix="gw_map_selftest_") as out:
                selftest.run(info["path"], out, log=lines.append, app=app, player_kind="pyav", gpx_path=gpx_path, shots=False)
            start = next(i for i, line in enumerate(lines) if line.startswith("7m. the map"))
            section = []
            for line in lines[start + 1:]:
                if not line.startswith("  ["):
                    break
                section.append(line)
            self.assertEqual(len(section), expected, section)
            self.assertEqual([line for line in section if not line.startswith("  [ok")], [], section)
        app.setStyleSheet("")
        theme.set_current(theme.LIGHT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
