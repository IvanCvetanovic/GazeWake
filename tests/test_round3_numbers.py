"""Regression tests of the round-3 review for the numbers (findings D1, D3, D6, D7, D8, D10, D11, D12, D13, S1, S4, S7): each test reproduces the
scenario of the review on synthetic data and checks the new behaviour with numbers worked out independently of the code under test. Synthetic data only.
Run:  python -I -B -X utf8 tests/test_round3_numbers.py
"""
import csv
import importlib
import io
import json
import math
import random
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc
import types
import unittest
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_metrics  # noqa: E402
import synthetic  # noqa: E402
from test_routes import Env  # noqa: E402
from gazewake import compare, gpx, metrics, routes, signals, urbanheat  # noqa: E402
from gazewake.session import Session, Track, _fmt  # noqa: E402

NS = 1_000_000_000
START_NS = 1_786_000_000 * NS               # synthetic-ok (a made-up start: a whole second)
OUTSIDE = "The walk lies outside the recording (check the time shift of the phone GPS in the Alignment tab), so the whole recording is used."
CLIPPED = "The walk reaches outside the recording; only the part inside the recording is counted."
NOISE = "GPS noise can make the distance too long, as well as the top speed too high."
LON = 0.25                                  # synthetic-ok (a made-up longitude)


def arr(code, values):
    return array(code, values)


def haversine(lat1, lon1, lat2, lon2):
    """The test's own great-circle distance (written independently of gazewake.metrics)."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371008.8 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def fake_gaze(t, x, y, worn, blink=None, width=1600, height=1200):
    """A gaze table as a plain namespace (the code under test only reads attributes), with the optional blink flags."""
    g = types.SimpleNamespace(t_ms=arr("d", t), x=arr("f", x), y=arr("f", y), worn=arr("B", worn), width_px=width, height_px=height)
    if blink is not None:
        g.blink = arr("B", blink)
    return g


def empty_intervals(*names):
    return types.SimpleNamespace(t0_ms=arr("d", []), t1_ms=arr("d", []), extra={n: arr("d", []) for n in names})


def fake_session(*, duration_ms=60000.0, gz=None, pupil=None, route=None, walk=None, tracks=(), **more):
    tables = {"fixations": empty_intervals("x_px", "y_px", "duration_ms"), "saccades": empty_intervals("amplitude_deg", "peak_velocity_px_s"),
              "blinks": empty_intervals("duration_ms")}
    neon_ = types.SimpleNamespace(start_ns=START_NS, duration_ns=round(duration_ms * 1e6), gaze=lambda: gz or fake_gaze([], [], [], []),
                                  intervals=lambda kind: tables[kind], pupil=lambda: pupil)
    return types.SimpleNamespace(neon=neon_, tz="UTC", tracks=list(tracks), route=route, walk=walk, **more)


def fake_route(t_ms, lat, lon):
    n = len(t_ms)
    return types.SimpleNamespace(t_ms=arr("d", t_ms), lat=arr("d", lat), lon=arr("d", lon), speed_ms=arr("d", [math.nan] * n), hacc_m=arr("d", [math.nan] * n))


def table_rows(raw: bytes):
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    return rows[0], rows[1:]


# =====================================================================================================================
# D1 - a fix at (0, 0) is "no position"
# =====================================================================================================================
class ZeroZeroFix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.dir = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        cls.db = synthetic.build_urban_heat_db(d / "ok.sqlite", export=cls.exp)
        synthetic.build_urban_heat_db(d / "zero.sqlite", export=cls.exp)
        cls.removed = 40                                                 # the index of the fix that is turned into (0, 0)
        edit_database(d / "zero.sqlite", [("UPDATE gps_fix SET lat = 0, lon = 0 WHERE participant_id = ? AND t_utc = ?",
                                           (cls.db["participant"], cls.db["route"][cls.removed]["t_utc"]))])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def independent_distance(rows):
        total = 0.0
        for a, b in zip(rows, rows[1:]):
            if b["t_ns"] - a["t_ns"] < 5 * NS:                           # a hole of 5 s or more is not counted
                total += haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        return total

    def test_the_database_route_skips_the_fix_and_the_distance_stays_sane(self):
        rows = self.db["route"]
        without = rows[:self.removed] + rows[self.removed + 1:]
        s = Session.open(str(self.dir / "a.zip"), db_path=str(self.dir / "zero.sqlite"), tz="UTC")
        self.assertEqual(len(s.route.t_ns), len(rows) - 1)
        self.assertNotIn((0.0, 0.0), list(zip(s.route.lat, s.route.lon)))
        self.assertTrue(any("1 GPS fix in the Urban Heat database had no usable position and was skipped" in n for n in s.notes), s.notes)
        r = metrics.compute(s, *s.walk)["route"]
        self.assertAlmostEqual(r["distance_m"], self.independent_distance(without), places=6)
        baseline = self.independent_distance(rows)
        self.assertLess(abs(r["distance_m"] - baseline), 10.0)                     # about 264 m without the zero fix; it was 10,593,299 m before
        self.assertLess(r["max_speed_ms"], 10.0)
        self.assertLess(r["mean_speed_ms"], 10.0)

    def test_the_gpx_route_skips_the_fix_too(self):
        start = self.exp["start_ns"] + 30 * NS - self.exp["start_ns"] % NS
        path = self.dir / "w.gpx"
        path.write_bytes(synthetic.build_gpx(start_ns=start, seconds=60, zero_fix_at=(30,)))
        pts = synthetic.gpx_points(start_ns=start, seconds=60)
        points, warnings = gpx.parse_gpx_with_warnings(path.read_bytes())
        self.assertEqual(len(points), len(pts) - 1)
        self.assertEqual(warnings, ["1 GPS point had no usable time or position and was skipped."])
        s = Session.open(str(self.dir / "a.zip"), gpx_path=str(path), tz="UTC")
        self.assertEqual(len(s.route.t_ns), len(pts) - 1)
        r = metrics.compute(s, *s.walk)["route"]
        self.assertAlmostEqual(r["distance_m"], self.independent_distance([p for i, p in enumerate(pts) if i != 30]), delta=0.01)
        self.assertLess(r["distance_m"], 1000.0)

    def test_a_zero_fix_is_not_averaged_into_a_neighbour_of_the_same_second(self):
        # two points in one second, one of them at (0, 0): the second must keep the real point, not the mid-ocean average of the two
        start = self.exp["start_ns"] + 30 * NS - self.exp["start_ns"] % NS
        pts = synthetic.gpx_points(start_ns=start, seconds=3)
        raw = synthetic.build_gpx(start_ns=start, seconds=3, zero_fix_at=(1,)).decode("utf-8")
        point = next(line for line in raw.splitlines() if "<trkpt" in line and 'lat="0"' in line)
        twin = point.replace('lat="0" lon="0"', f'lat="{pts[1]["lat"]}" lon="{pts[1]["lon"]}"')
        path = self.dir / "twin.gpx"
        path.write_bytes(raw.replace(point, point + "\n" + twin).encode("utf-8"))
        s = Session.open(str(self.dir / "a.zip"), gpx_path=str(path), tz="UTC")
        i = [t // NS for t in s.route.t_ns].index(start // NS + 1)
        self.assertAlmostEqual(s.route.lat[i], pts[1]["lat"], places=9)
        self.assertAlmostEqual(s.route.lon[i], pts[1]["lon"], places=9)

    def test_metrics_alone_also_refuses_a_zero_pair_or_a_non_finite_position(self):
        # a route that does not come through the loaders (any other source): fixes 0..5, one per second, 1 unit = 0.00001 degree of latitude
        u = metrics.EARTH_RADIUS_M * math.pi / 180 * 1e-5
        lat = [k * 1e-5 for k in range(1, 7)]
        lon = [LON] * 6
        clean = metrics.compute(fake_session(route=fake_route([0.0, 1000, 2000, 3000, 4000, 5000], lat, lon)), 0.0, 5000.0)["route"]
        self.assertAlmostEqual(clean["distance_m"], 5 * u, places=9)
        for bad_lat, bad_lon in ((0.0, 0.0), (math.nan, LON), (math.inf, LON), (91.0, LON), (1e-5 * 3, 181.0), (-0.0, -0.0)):
            with self.subTest(position=(bad_lat, bad_lon)):
                la, lo = list(lat), list(lon)
                la[2], lo[2] = bad_lat, bad_lon
                r = metrics.compute(fake_session(route=fake_route([0.0, 1000, 2000, 3000, 4000, 5000], la, lo)), 0.0, 5000.0)["route"]
                # the steps 1 -> 2 and 2 -> 3 cannot be measured (holes); 0 -> 1, 3 -> 4 and 4 -> 5 can: 3 units in 3 seconds
                self.assertAlmostEqual(r["distance_m"], 3 * u, places=9)
                self.assertAlmostEqual(r["coverage_fraction"], 3 / 5)
                self.assertAlmostEqual(r["max_speed_ms"], u, places=9)

    def test_without_a_row_in_the_walk_table_the_walk_starts_at_the_first_fix_that_has_a_position(self):
        d = self.dir
        built = synthetic.build_urban_heat_db(d / "nowalk.sqlite", export=self.exp)
        first, second = built["route"][0], built["route"][1]
        edit_database(d / "nowalk.sqlite", [("DELETE FROM walk WHERE participant_id = ?", (built["participant"],)),
                                            ("UPDATE gps_fix SET lat = 0, lon = 0 WHERE participant_id = ? AND t_utc = ?", (built["participant"], first["t_utc"]))])
        db = urbanheat.UrbanHeatDb(str(d / "nowalk.sqlite"))
        self.assertEqual(db.walk_ns(built["participant"]), (second["t_ns"], built["route"][-1]["t_ns"]))
        self.assertEqual(db.route(built["participant"]).t_ns[0], second["t_ns"])

    def test_the_rule_is_the_same_as_the_one_the_map_and_the_comparison_use(self):
        probes = [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (91.0, 0.5), (-91.0, 0.5), (0.5, 181.0), (0.5, -181.0), (90.0, 180.0), (-90.0, -180.0), (math.nan, 1.0),
                  (1.0, math.nan), (math.inf, 1.0), (1.0, -math.inf), (-0.0, 0.0)]
        route = types.SimpleNamespace(t_ns=[START_NS + k * NS for k in range(len(probes))], lat=[p[0] for p in probes], lon=[p[1] for p in probes])
        kept = {(f[1], f[2]) for f in compare.route_fixes(route, START_NS)}
        for lat, lon in probes:
            self.assertEqual(metrics.usable_fix(lat, lon), (lat, lon) in kept, (lat, lon))


# =====================================================================================================================
# D3 - the walk rule: the counted walk
# =====================================================================================================================
class CountedWalk(unittest.TestCase):
    def test_walk_window_is_the_walk_cut_to_the_recording(self):
        cases = [((10000.0, 20000.0), (10000.0, 20000.0)), ((-5000.0, 15000.0), (0.0, 15000.0)), ((50000.0, 90000.0), (50000.0, 60000.0)),
                 ((-9000.0, 99000.0), (0.0, 60000.0)), ((70000.0, 80000.0), None), ((-9000.0, -1.0), None), ((60000.0, 61000.0), None),
                 ((5000.0, 5000.0), None), ((8000.0, 7000.0), None), ((math.nan, 9000.0), None), (None, None)]
        for walk, want in cases:
            with self.subTest(walk=walk):
                s = fake_session(walk=walk)
                self.assertEqual(metrics.walk_window(s), want)
                self.assertEqual(metrics.default_window(s), want or (0.0, 60000.0))

    def test_the_effective_walk_wins_over_the_raw_one(self):
        s = fake_session(walk=(0.0, 1.0), effective_walk=lambda: (100000.0, 110000.0), duration_ms=200000.0)
        self.assertEqual(metrics.walk_window(s), (100000.0, 110000.0))

    def test_the_sentences(self):
        self.assertIsNone(metrics.walk_note(fake_session()))                                       # no walk at all: nothing to explain
        self.assertIsNone(metrics.walk_note(fake_session(walk=(1000.0, 2000.0))))                  # all of it inside
        self.assertEqual(metrics.walk_note(fake_session(walk=(-1000.0, 2000.0))), CLIPPED)
        self.assertEqual(metrics.walk_note(fake_session(walk=(50000.0, 70000.0))), CLIPPED)
        self.assertEqual(metrics.walk_note(fake_session(walk=(70000.0, 80000.0))), OUTSIDE)
        self.assertIn("only one position", metrics.walk_note(fake_session(walk=(5000.0, 5000.0))))


class WalkOutsideTheRecording(unittest.TestCase):
    """The review's scenario: the phone GPS is shifted so that the walk lies wholly outside the recording; the three places must tell the same story."""

    @classmethod
    def setUpClass(cls):
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()
        cls.api = importlib.import_module("gazewake.api_metrics")
        importlib.reload(cls.api)
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        cls.db = synthetic.build_urban_heat_db(d / "u.sqlite", export=cls.exp)

        class Server(Env):
            def factory(self, entry):
                return Session.open(str(d / "a.zip"), db_path=str(d / "u.sqlite"), tz="UTC", label=entry.label, rid=entry.rid)
        cls.env = Server(n=1)
        cls.rid = cls.env.entries[0].rid
        cls.session = cls.env.srv.registry.session(cls.rid)
        cls.duration = cls.exp["duration_ns"] / 1e6

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.tmp.cleanup()
        routes.FEATURES.discard("metrics")
        cls.snapshot.__exit__(None, None, None)

    def tearDown(self):
        self.shift({})

    def shift(self, offsets):
        """Saves the shifts the way the page does (the saved file is the truth: every request brings the session up to date with it)."""
        revision = self.get("alignment").json()["revision"]
        r = self.env.request("PUT", f"api/rec/{self.rid}/alignment", body=json.dumps({"revision": revision, "offsets_s": offsets}),
                             headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.env.port}"})
        self.assertEqual(r.status, 200, r.body)

    def get(self, what):
        r = self.env.get(f"api/rec/{self.rid}/{what}")
        self.assertEqual(r.status, 200, r.body)
        return r

    def segments(self):
        header, rows = table_rows(self.get("export/segments.csv").body)
        return [dict(zip(header, row)) for row in rows]

    def test_a_walk_wholly_outside_is_replaced_by_the_whole_recording_and_says_so(self):
        self.shift({"route": 3600.0})
        raw = self.session.walk
        self.assertGreater(self.session.effective_walk()[0], self.duration)                          # (the raw walk window is not touched)
        m = self.get("metrics").json()
        contract.assert_ok(contract_metrics.check_metrics(m))
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), (0.0, self.duration))
        self.assertEqual(m["notes"][0], OUTSIDE)
        self.assertEqual(m["eye"]["gaze_samples"], self.exp["n_gaze"])
        self.assertEqual(self.session.walk, raw)
        # an explicit stretch is described as asked, without the sentence about the walk
        asked = self.get("metrics?t0=0&t1=20000").json()
        self.assertNotIn(OUTSIDE, asked["notes"])
        # the heat map says the same
        d = self.get("gazemap").json()
        contract.assert_ok(contract_metrics.check_gazemap(d))
        self.assertTrue(d["note"].startswith(OUTSIDE), d["note"])
        self.assertEqual(d["samples_total"], self.exp["n_gaze"])

    def test_the_csv_row_of_the_walk_is_the_same_stretch_with_the_same_sentence(self):
        self.shift({"route": 3600.0})
        walk = next(r for r in self.segments() if r["segment_id"] == "walk")
        metrics_answer = self.get("metrics").json()
        self.assertEqual(walk["window_note"], OUTSIDE)
        self.assertEqual((walk["start_video_s"], walk["end_video_s"]), ("0.000", f"{self.duration / 1000:.3f}"))
        self.assertEqual(int(walk["gaze_samples"]), metrics_answer["eye"]["gaze_samples"])
        self.assertEqual(int(walk["fixation_count"]), metrics_answer["eye"]["fixations"]["count"])

    def test_a_walk_partly_inside_counts_only_the_part_inside_and_says_so(self):
        self.shift({"route": 95.0})
        a, b = self.session.effective_walk()
        self.assertTrue(a < self.duration < b)
        m = self.get("metrics").json()
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), (a, self.duration))
        self.assertEqual(m["notes"][0], CLIPPED)
        walk = next(r for r in self.segments() if r["segment_id"] == "walk")
        self.assertEqual(walk["window_note"], CLIPPED)
        self.assertEqual((walk["start_video_s"], walk["end_video_s"]), (f"{a / 1000:.3f}", f"{self.duration / 1000:.3f}"))

    def test_a_walk_inside_the_recording_has_no_such_note(self):
        m = self.get("metrics").json()
        self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), tuple(self.session.walk))
        self.assertNotIn(OUTSIDE, m["notes"])
        self.assertNotIn(CLIPPED, m["notes"])
        self.assertEqual(next(r for r in self.segments() if r["segment_id"] == "walk")["window_note"], "")

    def test_a_walk_of_a_single_moment_has_its_own_sentence(self):
        s = fake_session(walk=(5000.0, 5000.0), route=fake_route([5000.0], [1e-5], [LON]))
        self.assertIn("only one position", metrics.walk_note(s))
        rows = self.api._segment_rows(s, [], [])
        walk = next(r for r in rows if r[0] == "walk")
        self.assertIn("only one position", walk[10])
        self.assertNotIn("no phone GPS route", walk[10])                                           # it was "no walk (no phone GPS route)" before
        self.assertEqual(walk[5:7], ["0.000", "60.000"])                                           # the whole recording is described, and the sentence says so


# =====================================================================================================================
# D6 - one pupil mean
# =====================================================================================================================
class PupilNumbers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=60, deflate=False)
        cls.session = Session.open(str(d / "a.zip"), tz="UTC")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_while_the_glasses_are_off_the_eye_and_signal_tables_no_longer_disagree(self):
        e = self.exp
        off = [i for i, w in enumerate(e["gaze_worn"]) if not w]
        self.assertTrue(off)
        t0 = (e["gaze_ns"][off[0]] - e["start_ns"]) / 1e6 + 100.0                    # a stretch well inside the second without glasses
        t1 = t0 + 500.0
        m = metrics.compute(self.session, t0, t1)
        self.assertIsNone(m["eye"]["pupil_mm"]["left"])                                            # the eye numbers say: no data
        self.assertEqual(m["eye"]["worn_fraction"], 0.0)
        ids = [s["id"] for s in m["signals"]]
        self.assertIn("gaze_pupil_left_mm", [t.id for t in self.session.tracks])                   # the viewer still draws the lines
        self.assertFalse([i for i in ids if i.startswith("gaze_pupil_")], ids)                     # but the numbers are only in eye.pupil_mm

    def test_how_computed_says_so(self):
        self.assertIn("pupil lines of the eye tracker are not listed here", metrics.HOW_COMPUTED["signals"])

    def test_only_the_eye_trackers_own_lines_are_left_out(self):
        mk = lambda tid, source: Track(id=tid, group="g", label=tid, unit="mm", kind="line", dt_ms=None, t_ms=arr("d", [0.0, 1000.0]), v=arr("d", [1.0, 2.0]),  # noqa: E731
                                       source=source, align="", description="")
        s = fake_session(tracks=[mk("gaze_pupil_left_mm", "eye tracker"), mk("neon_pupil_left_mm", "eye tracker"), mk("gaze_pupil_x", "wristband")])
        self.assertEqual([t.id for t in metrics.signal_tracks(s)], ["neon_pupil_left_mm", "gaze_pupil_x"])


# =====================================================================================================================
# D7 - the hedge about GPS noise
# =====================================================================================================================
class GpsNoise(unittest.TestCase):
    def test_one_displaced_fix_makes_the_distance_longer_and_the_note_says_so(self):
        n = 10
        lat = [47.0 + k * 1e-5 for k in range(n)]                                      # synthetic-ok (a made-up straight walk)
        clean = metrics.compute(fake_session(route=fake_route([1000.0 * k for k in range(n)], lat, [LON] * n)), 0.0, 9000.0)
        lat[5] += 0.0003                                                               # one fix 33 m away for one second
        noisy = metrics.compute(fake_session(route=fake_route([1000.0 * k for k in range(n)], lat, [LON] * n)), 0.0, 9000.0)
        self.assertGreater(noisy["route"]["distance_m"], clean["route"]["distance_m"] + 60.0)
        self.assertGreater(noisy["route"]["max_speed_ms"], 30.0)
        for m in (clean, noisy):
            self.assertIn(NOISE, m["notes"])

    def test_no_note_without_a_distance(self):
        m = metrics.compute(fake_session(route=fake_route([1000.0], [1e-5], [LON])), 0.0, 9000.0)
        self.assertNotIn(NOISE, m["notes"])
        self.assertNotIn(NOISE, metrics.compute(fake_session(), 0.0, 9000.0)["notes"])

    def test_the_sentence_is_in_the_text_of_the_route_group_and_no_speed_rule_is_invented(self):
        text = metrics.HOW_COMPUTED["route"]
        self.assertIn(NOISE, text)
        self.assertNotIn("4 m/s", text)
        self.assertNotIn("4 m/s", NOISE)


# =====================================================================================================================
# D8 - steps longer than a minute in the table; jitter in the time stamps
# =====================================================================================================================
def imported(session):
    """The first track that came from a signals file (the session sorts its tracks by group, the eye tracker's come first)."""
    return next(t for t in session.tracks if t.source.startswith("imported: "))


def edit_database(path, statements):
    """Run (sql, parameters) pairs on a synthetic database and close it again (a connection that stays open blocks the removal of the folder)."""
    con = sqlite3.connect(str(path))
    try:
        with con:
            for sql, params in statements:
                con.execute(sql, params)
    finally:
        con.close()


def write_signal_file(path: Path, header: str, rows):
    path.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")


class ImportedSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(cls.dir / "a.zip", seconds=480, deflate=False)             # 8 minutes
        cls.start_s = cls.exp["start_ns"] // NS

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def open(self, name, header, rows):
        p = self.dir / name
        write_signal_file(p, header, rows)
        return Session.open(str(self.dir / "a.zip"), signals=[p], tz="UTC")

    def test_a_ten_minute_step_fills_its_ten_rows(self):
        # one value every 10 minutes: -5 min, +5 min, +15 min after the start, values 100, 102, 104; each is in force for 10 minutes
        stamps = [self.start_s - 300, self.start_s + 300, self.start_s + 900]
        s = self.open("ten_min.csv", "unix_s,level", [f"{t},{v}" for t, v in zip(stamps, (100, 102, 104))])
        track = imported(s)
        self.assertEqual((track.kind, track.dt_ms), ("step", 600000.0))
        header, rows = table_rows(s.table_csv([]))
        self.assertIn("sig_ten_min_level", header)                                                   # named by the track id: one value per row, not a mean
        self.assertNotIn("sig_ten_min_level_minute_mean", header)
        col = header.index("sig_ten_min_level")
        self.assertGreaterEqual(len(rows), 8)
        for row in rows:
            minute_ns = synthetic_iso_to_ns(row[0])
            mid = minute_ns + 30 * NS                                                               # the value in force in the middle of the minute
            want = next((str(v) for t, v in zip(stamps, (100, 102, 104)) if t * NS <= mid < (t + 600) * NS), "")
            self.assertEqual(row[col], want, row[0])
        self.assertEqual(sum(1 for row in rows if row[col]), len(rows))                              # it was filled in 1 row of 8

    def test_a_per_minute_step_keeps_its_column_and_its_rule(self):
        stamps = [self.start_s - self.start_s % 60 + 60 * k for k in range(-2, 12)]
        s = self.open("per_minute.csv", "unix_s,hr", [f"{t},{k}" for k, t in enumerate(stamps)])
        self.assertEqual(imported(s).dt_ms, 60000.0)
        header, rows = table_rows(s.table_csv([]))
        col = header.index("sig_per_minute_hr")
        by_minute = {synthetic_iso_to_ns(r[0]): r[col] for r in rows}
        matched = [k for k, t in enumerate(stamps) if t * NS in by_minute]
        self.assertGreaterEqual(len(matched), 8)
        for k in matched:
            self.assertEqual(by_minute[stamps[k] * NS], str(k))

    def test_per_minute_data_with_wobbling_stamps_is_still_a_per_minute_step(self):
        rnd = random.Random(5)
        base = self.start_s - self.start_s % 60
        stamps = [base + 60 * k + rnd.uniform(-0.4, 0.4) for k in range(0, 40)]
        s = self.open("wobble.csv", "unix_s,hr", [f"{t:.3f},{k}" for k, t in enumerate(stamps)])
        track = imported(s)
        self.assertEqual((track.kind, track.dt_ms), ("step", 60000.0))
        self.assertFalse(any("shown as lines" in n for n in s.notes), s.notes)
        header, rows = table_rows(s.table_csv([]))
        self.assertIn("sig_wobble_hr", header)                                                       # a per-minute column, not a mean
        summary = compare.summarise(s)
        self.assertIn(track.id, [t["id"] for t in summary["tracks"]])                                # the comparison page gets it

    def test_a_file_that_becomes_a_line_gets_a_note(self):
        s = self.open("fast.csv", "unix_s,co2", [f"{self.start_s + k},{400 + k}" for k in range(120)])
        self.assertEqual(imported(s).kind, "line")
        notes = [n for n in s.notes if "shown as lines" in n]
        self.assertEqual(len(notes), 1, s.notes)
        self.assertIn('"fast"', notes[0])
        self.assertIn("comparison page shows only signals with regular steps", notes[0])
        self.assertNotIn("400", notes[0])
        self.assertEqual([t["id"] for t in compare.summarise(s)["tracks"]], [])                       # (what the note announces)

    def test_clearly_uneven_data_stay_lines(self):
        s = self.open("uneven.csv", "unix_s,x", [f"{self.start_s + t},1" for t in (0, 60, 150, 210)])
        self.assertEqual((imported(s).kind, imported(s).dt_ms), ("line", None))


def synthetic_iso_to_ns(text: str) -> int:
    from gazewake import timeutil
    return timeutil.iso_to_ns(text)


# =====================================================================================================================
# D10 - the comma that is a decimal comma or a thousands comma
# =====================================================================================================================
def parse_text(text: str, name="data"):
    return signals.parse_signals(text.encode("utf-8"), "UTC", name)


class AmbiguousComma(unittest.TestCase):
    ROWS = "2026-08-06T09:06:4{i}Z"

    def file(self, sep, cells, extra=None):
        lines = [f"time_utc{sep}co2{sep}other"]
        for i, c in enumerate(cells):
            lines.append(f"{self.ROWS.format(i=i)}{sep}{c}{sep}{extra[i] if extra else 5}")
        return "\n".join(lines) + "\n"

    def test_a_column_of_numbers_like_1_234_is_not_guessed(self):
        for sep in (";", "\t"):
            with self.subTest(sep=repr(sep)):
                f = parse_text(self.file(sep, ["1,234", "2,500", "987", "1,021"]))
                self.assertEqual([t.label for t in f], ["other"])                                    # the column is not used ...
                note = next(n for n in f.notes if '"co2"' in n)
                self.assertIn("could mean 1.234 or 1234", note)                                      # ... and the note says why and what to do
                self.assertIn("line 2", note)
                self.assertNotIn("2,500", note)                                                      # (no cell is repeated)

    def test_one_cell_that_can_only_be_a_decimal_comma_settles_it(self):
        for settle in ("12,5", "0,123", "3,14159", "1234,567", "7,25"):
            with self.subTest(settle=settle):
                f = parse_text(self.file(";", ["1,234", settle, "2,500"]))
                col = next(t for t in f if t.label == "co2")
                self.assertAlmostEqual(col.v[0], 1.234)
                self.assertAlmostEqual(col.v[1], float(settle.replace(",", ".")))
                self.assertEqual(f.notes, [])

    def test_a_thousands_comma_with_a_point_or_two_commas_is_text_with_its_own_note(self):
        for cell in ("5,678.9", "7,654,321"):
            with self.subTest(cell=cell):
                f = parse_text(self.file("\t", ["2,5", cell]))
                self.assertEqual([t.label for t in f], ["other"])
                note = next(n for n in f.notes if '"co2"' in n)
                self.assertIn("thousands comma", note)
                self.assertNotIn(cell, note)

    def test_a_quoted_1_234_in_a_comma_file_is_a_thousands_comma(self):
        f = parse_text('time_utc,co2,other\n2026-08-06T09:06:40Z,"1,234",5\n2026-08-06T09:06:41Z,"2,500",6\n')
        self.assertEqual([t.label for t in f], ["other"])
        self.assertIn("thousands comma", f.notes[0])

    def test_plain_decimal_commas_and_whole_numbers_still_work(self):
        f = parse_text(self.file(";", ["36,5", "37", "1,5", "250"]))
        col = next(t for t in f if t.label == "co2")
        self.assertEqual(list(col.v), [36.5, 37.0, 1.5, 250.0])
        self.assertEqual(f.notes, [])
        g = parse_text(self.file("\t", ["1000", "250", "999", "12"]))                              # no comma: a number is a number
        self.assertEqual(list(next(t for t in g if t.label == "co2").v), [1000.0, 250.0, 999.0, 12.0])


# =====================================================================================================================
# D11 - GPS fixes in time order
# =====================================================================================================================
class MixedTimeFormats(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        cls.db = synthetic.build_urban_heat_db(d / "u.sqlite", export=cls.exp)
        cls.mixed = synthetic.build_urban_heat_db(d / "mixed.sqlite", export=cls.exp)
        edit_database(d / "mixed.sqlite", [("UPDATE gps_fix SET t_utc = ? WHERE participant_id = ? AND t_utc = ?",       # every 20th fix: 'YYYY-MM-DD HH:MM:SS', not 'YYYY-MM-DDTHH:MM:SSZ'
                                            (row["t_utc"].replace("T", " ").rstrip("Z"), cls.mixed["participant"], row["t_utc"])) for row in cls.mixed["route"][::20]])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_route_is_in_time_order_and_the_numbers_do_not_change(self):
        a = Session.open(str(self.dir / "a.zip"), db_path=str(self.dir / "u.sqlite"), tz="UTC")
        b = Session.open(str(self.dir / "a.zip"), db_path=str(self.dir / "mixed.sqlite"), tz="UTC")
        self.assertEqual(list(b.route.t_ns), sorted(b.route.t_ns))
        self.assertEqual(list(b.route.t_ns), list(a.route.t_ns))
        self.assertEqual(list(b.route.lat), list(a.route.lat))
        ra, rb = metrics.compute(a, *a.walk)["route"], metrics.compute(b, *b.walk)["route"]
        self.assertEqual(rb, ra)                                                                     # it was 262.0 m and 0.962 instead of 264.6 m and 0.971

    def test_the_same_instant_written_twice_is_kept_once(self):
        d = self.dir
        two = synthetic.build_urban_heat_db(d / "twice.sqlite", export=self.exp)
        first = two["route"][10]
        edit_database(d / "twice.sqlite", [("INSERT INTO gps_fix VALUES (?,?,?,?,?,?,?,?,?,?)",
                                            (two["participant"], first["t_utc"].replace("T", " ").rstrip("Z"), first["lat"] + 0.01, first["lon"], None, None, None, None, None, 1))])
        db = urbanheat.UrbanHeatDb(str(d / "twice.sqlite"))
        route = db.route(two["participant"])
        self.assertEqual(len(route.t_ns), len(two["route"]))
        self.assertEqual(list(route.t_ns), sorted(set(route.t_ns)))
        self.assertTrue(any("repeats a time that is already there and was ignored" in w for w in db.warnings), db.warnings)


# =====================================================================================================================
# D12 - blink samples
# =====================================================================================================================
class BlinkSamples(unittest.TestCase):
    """Ten gaze samples, one per second. Samples 5 and 6 lie in a blink (the export still lists a wild position there), sample 4 is not worn.
         index   0    1    2    3    4     5     6    7    8    9
         x     100  200  300  400  500   800   800  700  800  900
         y      10   20   30   40   50  1100  1100   70   80   90
         worn    1    1    1    1    0     1     1    1    1    1
         blink   0    0    0    0    0     1     1    0    0    0
    The picture is 1600 x 1200; a 4 x 4 grid has cells of 400 x 300."""
    T = [1000.0 * i for i in range(10)]
    X = [100, 200, 300, 400, 500, 800, 800, 700, 800, 900]
    Y = [10, 20, 30, 40, 50, 1100, 1100, 70, 80, 90]
    WORN = [1, 1, 1, 1, 0, 1, 1, 1, 1, 1]
    BLINK = [0, 0, 0, 0, 0, 1, 1, 0, 0, 0]

    def session(self, blink="yes"):
        # pupil steps (middle of the step): 1050 -> nearest sample 1000 (counts), 4050 -> 4000 (not worn), 5050 -> 5000 (blink), 5950 -> 6000 (blink), 8050 -> 8000 (counts)
        pupil = (arr("d", [1050.0, 4050.0, 5050.0, 5950.0, 8050.0]), arr("d", [3.0, 7.0, 99.0, 99.0, 5.0]), arr("d", [2.0, 6.0, 98.0, 98.0, 4.0]))
        gz = fake_gaze(self.T, self.X, self.Y, self.WORN, self.BLINK if blink == "yes" else None)
        return fake_session(duration_ms=10000.0, gz=gz, pupil=pupil)

    def test_valid_fraction_position_statistics_and_pupil_leave_the_blink_out(self):
        eye = metrics.compute(self.session(), 0.0, 10000.0)["eye"]
        self.assertEqual(eye["gaze_samples"], 10)
        self.assertAlmostEqual(eye["worn_fraction"], 0.9)                                            # worn / all: the blink samples are worn
        self.assertAlmostEqual(eye["valid_fraction"], 0.7)                                           # samples 0, 1, 2, 3, 7, 8, 9: worn, a position, no blink
        xs = [100, 200, 300, 400, 700, 800, 900]
        ys = [10, 20, 30, 40, 70, 80, 90]
        self.assertAlmostEqual(eye["gaze_px"]["mean_x"], 3400 / 7)                                   # 485.714...
        self.assertAlmostEqual(eye["gaze_px"]["mean_y"], 340 / 7)
        self.assertAlmostEqual(eye["gaze_px"]["sd_x"], math.sqrt((2_240_000 - 3400 ** 2 / 7) / 6))   # sum of squares 2,240,000: (2,240,000 - 3400^2 / 7) / (7 - 1)
        self.assertAlmostEqual(eye["gaze_px"]["sd_x"], statistics.stdev(xs))
        self.assertAlmostEqual(eye["gaze_px"]["sd_y"], statistics.stdev(ys))
        self.assertAlmostEqual(eye["pupil_mm"]["left"], (3.0 + 5.0) / 2)                              # 4050 (not worn), 5050 and 5950 (blink) are out
        self.assertAlmostEqual(eye["pupil_mm"]["right"], (2.0 + 4.0) / 2)

    def test_the_heat_map_leaves_the_blink_out_and_counts_all_rows_in_samples_total(self):
        d = metrics.gaze_density(self.session(), 0.0, 10000.0, (4, 4))
        contract.assert_ok(contract_metrics.check_gazemap(d))
        self.assertEqual(d["counts"][0], [3, 2, 2, 0])                                               # (100,10) (200,20) (300,30) | (400,40) (700,70) | (800,80) (900,90)
        self.assertEqual(d["counts"][3], [0, 0, 0, 0])                                               # the blink samples at (800, 1100) would have landed here
        self.assertEqual((d["n"], d["samples_total"], d["max"]), (7, 10, 3))
        self.assertIn("Based on 7 gaze samples", d["note"])
        self.assertIn("2 further samples taken during blinks are left out", d["note"])

    def test_without_a_blink_column_nothing_is_left_out(self):
        m = metrics.compute(self.session(blink="no"), 0.0, 10000.0)["eye"]
        self.assertAlmostEqual(m["valid_fraction"], 0.9)                                             # worn and a position, as before round 3
        d = metrics.gaze_density(self.session(blink="no"), 0.0, 10000.0, (4, 4))
        self.assertEqual((d["n"], d["samples_total"]), (9, 10))

    def test_how_computed_says_it(self):
        self.assertIn("no blink was going on", metrics.HOW_COMPUTED["eye"])
        self.assertIn("no blink was going on", metrics.HOW_COMPUTED["gaze"])


class BlinkSamplesInAnExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.keep = synthetic.build_export_zip(d / "keep.zip", seconds=90, deflate=False)
        cls.blank = synthetic.build_export_zip(d / "blank.zip", seconds=90, deflate=False, blink_cells="blank")
        synthetic.replace_member(d / "keep.zip", d / "nocol.zip", "gaze.csv", cls.drop_blink_column(synthetic.read_member(d / "keep.zip", "gaze.csv")))
        cls.s_keep = Session.open(str(d / "keep.zip"), tz="UTC")
        cls.s_blank = Session.open(str(d / "blank.zip"), tz="UTC")
        cls.s_nocol = Session.open(str(d / "nocol.zip"), tz="UTC")

    @staticmethod
    def drop_blink_column(raw: bytes) -> bytes:
        rows = [line.split(",") for line in raw.decode("utf-8").splitlines()]
        k = rows[0].index("blink id")
        return ("\n".join(",".join(c for i, c in enumerate(r) if i != k) for r in rows) + "\n").encode("utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_generator_keeps_a_position_during_a_blink_unless_asked_not_to(self):
        e = self.keep
        blinking = [i for i, b in enumerate(e["gaze_blink"]) if b]
        self.assertTrue(blinking)
        self.assertTrue(all(e["gaze_x"][i] is not None and 0 <= e["gaze_x"][i] < 1600 and 0 <= e["gaze_y"][i] < 1200 for i in blinking))
        self.assertTrue(all(self.blank["gaze_x"][i] is None for i, b in enumerate(self.blank["gaze_blink"]) if b))
        self.assertEqual(self.blank["gaze_blink"], e["gaze_blink"])

    def test_the_numbers_do_not_depend_on_whether_the_export_blanks_the_position(self):
        a = metrics.compute(self.s_keep, 0.0, 90000.0)["eye"]
        b = metrics.compute(self.s_blank, 0.0, 90000.0)["eye"]
        for key in ("worn_fraction", "valid_fraction"):
            self.assertAlmostEqual(a[key], b[key])
        for key in ("mean_x", "mean_y", "sd_x", "sd_y"):
            self.assertAlmostEqual(a["gaze_px"][key], b["gaze_px"][key], places=6)
        self.assertEqual(metrics.gaze_density(self.s_keep, 0.0, 90000.0)["counts"], metrics.gaze_density(self.s_blank, 0.0, 90000.0)["counts"])

    def test_without_the_column_the_blink_samples_would_count_which_is_what_the_review_saw(self):
        e = self.keep
        usable = [i for i in range(e["n_gaze"]) if e["gaze_worn"][i] and not e["gaze_blink"][i]]
        worn = [i for i in range(e["n_gaze"]) if e["gaze_worn"][i]]
        self.assertAlmostEqual(metrics.compute(self.s_keep, 0.0, 90000.0)["eye"]["valid_fraction"], len(usable) / e["n_gaze"])
        self.assertAlmostEqual(metrics.compute(self.s_nocol, 0.0, 90000.0)["eye"]["valid_fraction"], len(worn) / e["n_gaze"])
        self.assertLess(len(usable), len(worn))

    def test_the_gaze_bin_has_the_same_columns_as_before(self):
        manifest, blob = self.s_keep.gaze_bin()
        self.assertEqual([(c["name"], c["dtype"]) for c in manifest["columns"]], [("t_ms", "float64"), ("x", "float32"), ("y", "float32"), ("worn", "uint8")])
        self.assertEqual(manifest["n"], self.keep["n_gaze"])
        self.assertEqual(len(blob) % 8, 0)


# =====================================================================================================================
# D13 - words and numbers
# =====================================================================================================================
class Wording(unittest.TestCase):
    def test_a_tiny_unworn_share_is_not_about_less_than_one_percent(self):
        n = 400
        gz = fake_gaze([5.0 * i for i in range(n)], [100] * n, [100] * n, [1] * (n - 1) + [0])        # 1 of 400 = 0.25 %
        notes = metrics.compute(fake_session(duration_ms=2000.0, gz=gz), 0.0, 2000.0)["notes"]
        self.assertIn("The eye tracker was not worn for less than 1 % of this stretch, so those moments are left out of the eye numbers.", notes)
        self.assertFalse(any("about less than" in n for n in notes))
        gz = fake_gaze([5.0 * i for i in range(n)], [100] * n, [100] * n, [1] * 320 + [0] * 80)       # 20 %
        self.assertTrue(any("not worn for about 20 % of this stretch" in n for n in metrics.compute(fake_session(duration_ms=2000.0, gz=gz), 0.0, 2000.0)["notes"]))

    def test_the_route_note_names_the_real_reason(self):
        # a route that covers 68 % of a whole recording because it starts late, not because of gaps
        t = [1000.0 * k for k in range(1, 21)]
        r = fake_route(t, [k * 1e-5 for k in range(1, 21)], [LON] * 20)
        m = metrics.compute(fake_session(duration_ms=30000.0, route=r), 0.0, 30000.0)
        note = next(n for n in m["notes"] if "GPS route covers" in n)
        self.assertIn("covers only about 63 %", note)
        self.assertIn("(the rest has no GPS position, or lies in gaps of 5 seconds or more)", note)
        self.assertNotIn("(gaps of 5 seconds or more are not counted)", note)
        r3 = fake_route([1000.0, 2000.0, 3000.0], [1e-5, 2e-5, 3e-5], [LON] * 3)                      # 2 s of a 1,000 s stretch: 0.2 %
        tiny = metrics.compute(fake_session(duration_ms=1000000.0, route=r3), 0.0, 1000000.0)
        self.assertTrue(any("covers less than 1 %" in n for n in tiny["notes"]), tiny["notes"])
        none = metrics.compute(fake_session(duration_ms=1000000.0, route=r), 500000.0, 600000.0)
        self.assertTrue(any("has no usable position in this stretch" in n for n in none["notes"]), none["notes"])

    def test_the_table_writes_small_values_without_an_exponent(self):
        self.assertEqual([_fmt(v) for v in (1e-05, 0.00001234, -3e-07, 1.5e-10, 2.5e20)],
                         ["0.00001", "0.00001234", "-0.0000003", "0.00000000015", "250000000000000000000"])
        # everything else is exactly what repr() gave: the table keeps the values as they are
        self.assertEqual([_fmt(v) for v in (0.1 + 0.2, 70.12, 0.0001, 123456.789, 5.0, -0.0, 1e15, 1234567890123456.0, math.nan, math.inf)],
                         ["0.30000000000000004", "70.12", "0.0001", "123456.789", "5", "0", "1000000000000000.0", "1234567890123456.0", "", ""])

    def test_the_segments_file_writes_small_values_in_plain_digits_too(self):
        number = importlib.import_module("gazewake.api_metrics")._number
        self.assertEqual([number(1e-05), number(0.000012345), number(2.5e-07), number(1e-07), number(0.5), number(36.0)], ["0.00001", "0.000012", "0", "0", "0.5", "36"])

    def test_a_table_cell_never_shows_an_exponent(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            d = Path(tmp.name)
            exp = synthetic.build_export_zip(d / "a.zip", seconds=60, deflate=False)
            start_s = exp["start_ns"] // NS - exp["start_ns"] // NS % 60
            write_signal_file(d / "small.csv", "unix_s,level", [f"{start_s + 60 * k},{v}" for k, v in enumerate(("1e-05", "2.5e-07", "0.5"))])
            s = Session.open(str(d / "a.zip"), signals=[d / "small.csv"], tz="UTC")
            header, rows = table_rows(s.table_csv([]))
            cells = [r[header.index("sig_small_level")] for r in rows]
            self.assertIn("0.00001", cells)
            self.assertFalse(any("e" in c.lower() for c in cells), cells)
        finally:
            tmp.cleanup()


# =====================================================================================================================
# S1 - a nudge must not export days of a person's data
# =====================================================================================================================
class ShiftedTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        cls.db = synthetic.build_urban_heat_db(d / "u.sqlite", export=cls.exp)
        base = cls.exp["start_ns"] // NS
        base -= base % 60
        cls.days = 3
        stamps = [base + 60 * k for k in range(-cls.days * 720, cls.days * 720)]                       # one value per minute, three days around the recording
        write_signal_file(d / "hr_days.csv", "unix_s,hr", [f"{t},{70 + k % 30}" for k, t in enumerate(stamps)])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def minutes(self, s):
        header, rows = table_rows(s.table_csv([]))
        return header, rows, [synthetic_iso_to_ns(r[0]) for r in rows]

    def test_a_one_second_nudge_of_a_file_with_days_of_values_adds_a_few_rows_at_most(self):
        s = Session.open(str(self.dir / "a.zip"), signals=[self.dir / "hr_days.csv"], tz="UTC")
        header, rows, before = self.minutes(s)
        self.assertLessEqual(len(rows), 6)                                                           # the minutes of the recording
        source = "imported: hr_days"
        for shift in (1.0, -1.0, 29.0, 31.0):
            with self.subTest(shift=shift):
                s.set_offsets({source: shift})
                _, shifted, after = self.minutes(s)
                self.assertLessEqual(len(shifted), len(rows) + 4, (shift, len(shifted)))            # it was 14,400 rows: every minute of the file
                self.assertTrue(set(before) <= set(after))
        s.set_offsets({source: 1.0})
        _, shifted, after = self.minutes(s)
        col = header.index("sig_hr_days_hr")
        old = {m: r[col] for m, r in zip(before, rows)}
        self.assertTrue(all(old[m] == r[col] for m, r in zip(after, shifted) if m in old))           # a nudge of 1 s moves nothing from one row to another
        s.set_offsets({})
        self.assertEqual(self.minutes(s)[2], before)

    def test_a_ninety_second_shift_of_a_database_track_adds_exactly_the_minutes_it_moved_into(self):
        s = Session.open(str(self.dir / "a.zip"), db_path=str(self.dir / "u.sqlite"), tz="UTC")
        header, rows, before = self.minutes(s)
        col = header.index("emp_hr_bpm")
        grid = list(self.db["minute_ns"])
        for shift, moved in ((90.0, 1), (-90.0, -2)):                                                # ceil((d - 30 s) / 60 s) rows: +1 and -2
            with self.subTest(shift=shift):
                s.set_offsets({"wristband": shift})
                _, shifted, after = self.minutes(s)
                self.assertEqual(set(after), set(before) | {g + moved * 60 * NS for g in grid})
                by_minute = {m: r[col] for m, r in zip(after, shifted)}
                values = self.db["values"]["emp_hr_bpm"]
                for g, v in zip(grid, values):
                    want = "" if v is None else (str(int(v)) if v == int(v) else repr(v))
                    self.assertEqual(by_minute[g + moved * 60 * NS], want)
        s.set_offsets({})
        self.assertEqual(self.minutes(s)[2], before)


# =====================================================================================================================
# S4 and S7 - the limits of a signals file
# =====================================================================================================================
class SignalLimits(unittest.TestCase):
    def test_the_limits_are_the_documented_ones(self):
        self.assertEqual((signals.MAX_CELLS, signals.MAX_HEADER_COLUMNS, signals.MAX_NUMERIC_COLUMNS, signals.MAX_ROWS), (4_000_000, 2000, 60, 2_000_000))

    def test_a_header_with_a_million_columns_is_refused_at_once(self):
        n = 1_000_000
        text = "unix_s," + ",".join(f"c{i}" for i in range(n)) + "\n" + "\n".join(f"{1_786_000_000 + r}," + ",".join("1" for _ in range(n)) for r in range(3)) + "\n"
        data = text.encode("utf-8")
        self.assertGreater(len(data), 10_000_000)
        started = time.process_time()                                                                # (CPU time of this process: other programs on the PC do not count)
        with self.assertRaises(signals.SignalError) as caught:
            signals.parse_signals(data, "UTC", "wide")
        took = time.process_time() - started
        self.assertLess(took, 1.0, took)                                                             # it took 8 s before
        self.assertIn("more than 2,000 columns", str(caught.exception))
        self.assertIn("reads at most 60 columns with numbers", str(caught.exception))
        tracemalloc.start()
        try:
            with self.assertRaises(signals.SignalError):
                signals.parse_signals(data, "UTC", "wide")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 100_000_000, peak)                                                      # it was 800 MB before

    def test_the_width_limit_is_two_thousand_columns(self):
        def file(n):                                                      # n columns in all: the time, one with numbers, the others empty
            head = "unix_s,v," + ",".join(f"e{i}" for i in range(n - 2))
            rows = [f"{1_786_000_000 + r},{r}," + ",".join([""] * (n - 2)) for r in range(3)]
            return (head + "\n" + "\n".join(rows) + "\n").encode()
        self.assertEqual([t.label for t in signals.parse_signals(file(2000), "UTC", "w2000")], ["v"])
        with self.assertRaisesRegex(signals.SignalError, "more than 2,000 columns"):
            signals.parse_signals(file(2001), "UTC", "w2001")

    def test_a_hundred_columns_with_numbers_are_refused_before_a_track_is_built(self):
        wide = "unix_s," + ",".join(f"c{i}" for i in range(100)) + "\n" + "\n".join(f"{1_786_000_000 + r}," + ",".join(["1"] * 100) for r in range(3)) + "\n"
        with self.assertRaisesRegex(signals.SignalError, "The file has 100 columns with numbers; GazeWake reads at most 60"):
            signals.parse_signals(wide.encode(), "UTC", "w")

    def test_a_file_with_too_many_numbers_is_refused_with_a_plain_sentence(self):
        with mock.patch.object(signals, "MAX_CELLS", 100):
            rows = "\n".join(f"{1_786_000_000 + r},{r},{r},{r},{r}" for r in range(40))
            with self.assertRaises(signals.SignalError) as caught:
                signals.parse_signals(("unix_s,a,b,c,d\n" + rows + "\n").encode(), "UTC", "big")      # 40 rows x 4 columns = 160 > 100 (it fails at row 26)
            text = str(caught.exception)
            self.assertIn("more numbers than GazeWake reads from one file", text)
            self.assertIn("4 such columns that is 25 rows", text)
            self.assertIn("Cut it into the part you need", text)
            ok = signals.parse_signals(("unix_s,a,b,c,d\n" + "\n".join(rows.splitlines()[:25]) + "\n").encode(), "UTC", "fits")             # exactly 100 cells
            self.assertEqual(ok.rows, 25)

    def test_text_columns_do_not_count_as_numbers(self):
        # one number column and 99 text columns over 50,000 rows: 5 million cells, 50,000 numbers
        rows = ["unix_s,v," + ",".join(f"t{i}" for i in range(99))]
        words = ",".join(["w"] * 99)
        rows += [f"{1_786_000_000 + r},{r},{words}" for r in range(50_000)]
        f = signals.parse_signals(("\n".join(rows) + "\n").encode(), "UTC", "texts")
        self.assertEqual(([t.label for t in f], f.rows), (["v"], 50_000))
        self.assertEqual(len([n for n in f.notes if "holds text" in n]), 99)

    def test_the_answer_for_the_tracks_shares_the_time_axis_of_one_file(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            d = Path(tmp.name)
            exp = synthetic.build_export_zip(d / "a.zip", seconds=60, deflate=False)
            start_s = exp["start_ns"] // NS
            write_signal_file(d / "multi.csv", "unix_s,a,b,c", [f"{start_s + k},{k},{2 * k},{3 * k}" for k in range(30)])
            s = Session.open(str(d / "a.zip"), signals=[d / "multi.csv"], tz="UTC")
            out = s.tracks_json()
            ids = [t.id for t in s.tracks if t.id.startswith("sig_multi_")]
            self.assertEqual(len(ids), 3)
            self.assertTrue(all(out[i]["t_ms"] is out[ids[0]]["t_ms"] for i in ids))                  # one list for the three columns (less memory, the same JSON)
            self.assertEqual([out[i]["v"][3] for i in ids], [3.0, 6.0, 9.0])
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
