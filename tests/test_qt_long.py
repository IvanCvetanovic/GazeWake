"""Tests of the Qt prototype for LONG recordings and for the way the window is built (track B): the pyramid behind the timeline, loading on a worker thread, the
timeline's counts, the player factory. Everything here is made up (tests/synthetic.py through tests/qt_long_helpers.py); no real recording is involved.

What is counted, not timed: the pyramid tests compare every bin with a brute-force min, max and mean over the same samples; the timeline tests count the entries a
redraw reads (at most one per pixel column per track) and the drawings and builds that happen (a page flip draws nothing). Loading is checked by what arrives (rows,
tracks, pyramids) and by a heartbeat in the GUI thread (ticks during the load), never by a time limit; waits are on signals and conditions, with a timeout that only
bounds a failure. No test sleeps.

Which tests run depends on what is installed, so the normal standard-library suite stays green:
  * the pyramid, the loading of a made-up recording into `TrackData` and the package rules need nothing outside the standard library;
  * the loader, the loading window, the timeline and the factory need PySide6; a test that plays a video needs PyAV and (for the Qt Multimedia player) QtMultimedia.
Run (default Python, the Qt tests skip):   python -I -B -X utf8 tests/test_qt_long.py
Run (the virtual environment of the spike, everything):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_long.py
Longer, bigger runs for a session of work: set GAZEWAKE_QT_LONG_DIR to a folder; the 30 and 60 minute exports are kept there between runs.
"""
import array
import ast
import bisect
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False
try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import qt_long_helpers as helpers  # noqa: E402
from gazewake_qt import data, scale  # noqa: E402

STATE: dict = {}


def setUpModule():
    home = tempfile.TemporaryDirectory(prefix="gw_qt_long_home_")
    unittest.addModuleCleanup(home.cleanup)
    env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": home.name})             # nothing of these tests reaches the person's own folder (marks, time shifts, features.txt)
    env.start()
    unittest.addModuleCleanup(env.stop)
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_qt_long_")
    if not HAVE_QT:                                                # the long exports (minutes of work) are made only where the window can be tested too
        return
    folder = Path(STATE["tmp"].name)
    STATE["info30"] = helpers.cached_long_export(30, None if os.environ.get("GAZEWAKE_QT_LONG_DIR") else folder)
    STATE["zip30"] = STATE["info30"]["path"]
    STATE["loaded30"] = data.load_all(STATE["zip30"])


def tearDownModule():
    STATE["tmp"].cleanup()                                       # (a folder named by GAZEWAKE_QT_LONG_DIR is the person's and is left alone)


def qt_app():
    from gazewake_qt import appearance
    appearance.prepare_offscreen(screen=appearance.SELFTEST_SCREEN)         # the windows made here open at 1480 x 940: a big virtual screen, named here (the platform's own is 800 x 800)
    return appearance.make_app()


# ------------------------------------------------------------------------------------------------------------------------------ the pyramid: no extra packages
def brute(t, v, lo, hi):
    """(min, max, mean, count) of the samples with lo <= t < hi, or None: the samples are found by a search in the sorted times and then looked at one by one (the
    pyramid's own code is not used; `test_the_oracle_equals_a_scan_of_every_sample` checks this function against a scan of every sample)."""
    a, b = bisect.bisect_left(t, lo), bisect.bisect_left(t, hi)
    seg = [v[i] for i in range(a, b)]
    if not seg:
        return None
    return min(seg), max(seg), math.fsum(seg) / len(seg), len(seg)


def brute_scan(t, v, lo, hi):
    """The same by looking at every sample of the signal (slow)."""
    seg = [v[i] for i in range(len(t)) if lo <= t[i] < hi]
    return None if not seg else (min(seg), max(seg), math.fsum(seg) / len(seg), len(seg))


def signal(kind: str, seed: int = 1):
    """(t, v) as arrays: 'regular' 200 Hz with jitter, 'hole' the same with a hole of 10 s, 'irregular' random spacing, 'negative' times that start before 0."""
    rnd = random.Random(seed)
    t, v = [], []
    if kind in ("regular", "hole", "negative"):
        n = 12_000
        start = -4_000.0 if kind == "negative" else 0.0
        for i in range(n):
            ms = start + i * 5.0 + rnd.uniform(-0.1, 0.1)
            if kind == "hole" and 20_000.0 <= ms < 30_000.0:
                continue
            t.append(ms)
            v.append(math.sin(i / 90.0) * 3 + rnd.gauss(0, 0.4))
    else:
        ms = 0.0
        for i in range(8_000):
            ms += rnd.choice((1.0, 2.0, 5.0, 40.0, 0.25)) * rnd.uniform(0.5, 1.5)
            t.append(ms)
            v.append(rnd.uniform(-10, 10))
    return array.array("d", t), array.array("d", v)


class PyramidExactness(unittest.TestCase):
    """Every bin of the pyramid is what a loop over the same samples gives, for many windows, and no bin that has samples is missing."""

    def check_window(self, pyr, t, v, v0, v1, ncols, label):
        cols = pyr.columns(v0, v1, ncols)
        self.assertLessEqual(cols.touched, ncols, f"{label}: a redraw reads at most one bin per pixel column")
        w = cols.width_ms
        seen = {e[0]: e for e in cols.entries}
        self.assertEqual(len(seen), len(cols.entries), "no bin twice")
        for k in range(cols.k_lo, cols.k_hi + 1):                                 # the bins the window touches, empty ones too
            want = brute(t, v, k * w, (k + 1) * w)
            got = seen.get(k)
            if want is None:
                self.assertIsNone(got, f"{label}: bin {k} has no samples, so it is a gap, not an entry")
                continue
            self.assertIsNotNone(got, f"{label}: bin {k} has {want[3]} samples and must not be blank")
            self.assertEqual(got[1], want[0], f"{label}: minimum of bin {k}")
            self.assertEqual(got[2], want[1], f"{label}: maximum of bin {k}")
            self.assertAlmostEqual(got[3], want[2], delta=1e-9 * (1.0 + abs(want[2])), msg=f"{label}: mean of bin {k}")
            self.assertEqual(got[4], want[3], f"{label}: count of bin {k}")
        for i in range(bisect.bisect_left(t, v0), bisect.bisect_right(t, v1)):
            self.assertIn(math.floor(t[i] / w), seen, f"{label}: the sample at {t[i]} lies in a bin that is missing")

    def test_a_thousand_random_windows_equal_a_brute_force_over_the_same_bins(self):
        rnd = random.Random(20260122)
        signals = {kind: signal(kind) for kind in ("regular", "hole", "irregular", "negative")}
        pyramids = {kind: scale.Pyramid(*tv) for kind, tv in signals.items()}
        checked = 0
        for n in range(1000):
            kind = ("regular", "hole", "irregular", "negative")[n % 4]
            t, v = signals[kind]
            lo, hi = t[0] - 500.0, t[-1] + 500.0
            span = math.exp(rnd.uniform(math.log(40.0), math.log(hi - lo)))
            v0 = rnd.uniform(lo, hi - span)
            ncols = rnd.choice((50, 120, 333, 800, 1200))
            self.check_window(pyramids[kind], t, v, v0, v0 + span, ncols, f"{kind} window {n} [{v0:.1f}, {v0 + span:.1f}] x {ncols}")
            checked += 1
        self.assertEqual(checked, 1000)

    def test_the_oracle_equals_a_scan_of_every_sample(self):
        rnd = random.Random(8)
        for kind in ("regular", "hole", "irregular", "negative"):
            t, v = signal(kind)
            for _ in range(60):
                lo = rnd.uniform(t[0] - 100.0, t[-1])
                hi = lo + rnd.choice((0.3, 5.0, 64.0, 2000.0))
                self.assertEqual(brute(t, v, lo, hi), brute_scan(t, v, lo, hi))

    def test_the_whole_signal_the_edges_and_empty_windows(self):
        t, v = signal("regular")
        pyr = scale.Pyramid(t, v)
        self.check_window(pyr, t, v, t[0], t[-1], 1000, "whole")
        self.check_window(pyr, t, v, t[-1], t[-1] + 100.0, 100, "past the end")
        self.check_window(pyr, t, v, t[0] - 100.0, t[0], 100, "before the start")
        self.assertEqual(pyr.columns(t[-1] + 10.0, t[-1] + 500.0, 100).entries, [])
        self.assertEqual(scale.Pyramid(array.array("d"), array.array("d")).columns(0.0, 100.0, 50).entries, [])

    def test_a_ten_second_hole_stays_a_hole_at_every_zoom_where_it_spans_two_columns(self):
        t, v = signal("hole")
        pyr = scale.Pyramid(t, v)
        gap_ms = 4 * 5.0
        zoomed = 0
        for span in (60_000.0, 90_000.0, 20_000.0, 14_000.0, 12_000.0, 11_000.0, 30_000.0):
            for ncols in (200, 600, 1200):
                v0 = 25_000.0 - span / 2
                cols = pyr.columns(v0, v0 + span, ncols)
                w = cols.width_ms
                if 10_000.0 / w < 2.0:
                    continue
                zoomed += 1
                hole = [e for e in cols.entries if 20_000.0 + w <= e[0] * w and (e[0] + 1) * w <= 30_000.0 - w]
                self.assertEqual(hole, [], f"no bin inside the hole (span {span}, {ncols} columns)")
                runs = scale.break_runs(cols.entries, w, gap_ms)
                before = [r for r in runs if r[-1][0] * w < 20_000.0]
                after = [r for r in runs if r[0][0] * w >= 30_000.0 - w]
                self.assertTrue(before and after, "data on both sides of the hole")
                self.assertNotIn(runs[0][-1][0], [r[0][0] for r in runs[1:]])
                self.assertGreaterEqual(len(runs), 2, "the hole cuts the line in two")
                last_before = max(e[0] for r in before for e in r)
                first_after = min(e[0] for r in after for e in r)
                self.assertGreaterEqual(first_after - last_before - 1, 2, "at least two empty bins in a row")
        self.assertGreaterEqual(zoomed, 10)

    def test_an_empty_bin_of_a_fine_grid_does_not_cut_a_line_but_a_real_gap_does(self):
        entries = [(0, 1, 2, 1.5, 3), (2, 1, 2, 1.5, 3), (4, 1, 2, 1.5, 3), (40, 1, 2, 1.5, 3)]
        runs = scale.break_runs(entries, 1.0, 20.0)                              # one empty bin = 1 ms, three empty bins = 3 ms: below 20 ms; 35 empty bins: a gap
        self.assertEqual([[e[0] for e in r] for r in runs], [[0, 2, 4], [40]])
        self.assertEqual([[e[0] for e in r] for r in scale.break_runs(entries, 32.0, 20.0)], [[0], [2], [4], [40]], "bins wider than the gap: every empty bin is a gap")

    def test_a_level_is_the_merge_of_the_level_below_and_counts_add_up(self):
        t, v = signal("negative")
        pyr = scale.Pyramid(t, v)
        self.assertGreater(len(pyr.levels), 5)
        for low, high in zip(pyr.levels, pyr.levels[1:]):
            self.assertEqual(high.w, 2 * low.w)
            self.assertEqual(sum(high.cnt), sum(low.cnt))
            for k in range(high.k0, high.k0 + len(high)):
                kids = [x for x in (pyr.bin_stats(pyr.levels.index(low), 2 * k), pyr.bin_stats(pyr.levels.index(low), 2 * k + 1)) if x]
                got = pyr.bin_stats(pyr.levels.index(high), k)
                if not kids:
                    self.assertIsNone(got)
                    continue
                self.assertEqual(got[0], min(x[0] for x in kids))
                self.assertEqual(got[1], max(x[1] for x in kids))
                self.assertEqual(got[3], sum(x[3] for x in kids))
        self.assertEqual(sum(pyr.levels[0].cnt), len(t))
        self.assertTrue(pyr.nbytes < 28 * len(t), "the finest level has fewer bins than there are samples")

    def test_the_finest_level_follows_the_spacing_and_bin_edges_are_exact(self):
        for spacing, want in ((5.0, 16.0), (10.0, 32.0), (0.5, 1.0), (33.3, 128.0), (1000.0, 2048.0)):
            t = array.array("d", (i * spacing for i in range(500)))
            self.assertEqual(scale.Pyramid(t, t).w0, want, spacing)
        with self.assertRaises(ValueError):
            scale.Pyramid(array.array("d", [1.0, 2.0]), array.array("d", [1.0, 2.0]), w0=3.0)

    def test_the_level_choice_never_needs_more_bins_than_columns(self):
        t, v = signal("regular")
        pyr = scale.Pyramid(t, v)
        rnd = random.Random(5)
        for _ in range(500):
            span = math.exp(rnd.uniform(math.log(10.0), math.log(70_000.0)))
            v0 = rnd.uniform(-1000.0, 70_000.0)
            ncols = rnd.randint(20, 2000)
            j = pyr.level_for(v0, v0 + span, ncols)
            w = pyr.levels[j].w
            self.assertLessEqual(math.floor((v0 + span) / w) - math.floor(v0 / w) + 1, ncols)
            if j > 0:
                w = pyr.levels[j - 1].w
                self.assertGreater(math.floor((v0 + span) / w) - math.floor(v0 / w) + 1, ncols, "and it is the finest level that does")

    def test_a_cancel_check_stops_the_build_and_trackdata_sorts_and_drops_nan(self):
        t, v = signal("regular")
        calls = []

        def check():
            calls.append(1)
            raise RuntimeError("stop")
        with self.assertRaises(RuntimeError):
            scale.Pyramid(array.array("d", (i * 0.01 for i in range(60_000))), array.array("d", (0.0 for _ in range(60_000))), w0=0.015625, check=check)
        self.assertTrue(calls)
        td = scale.TrackData("x", "X", "u", "G", [3.0, 1.0, 2.0, 4.0], [30.0, 10.0, math.nan, 40.0])
        self.assertEqual(list(td.t), [1.0, 3.0, 4.0])
        self.assertEqual(list(td.v), [10.0, 30.0, 40.0])
        self.assertEqual(td.pyramid.columns(0.0, 5.0, 50).entries[0][1], 10.0)


# ------------------------------------------------------------------------------------------------------------------------------ loading: no extra packages
@unittest.skipUnless(HAVE_QT, "PySide6 is needed (the exports of 30 and 60 minutes take a minute to make and read; the pyramid tests above run everywhere)")
class LoadingLongRecordings(unittest.TestCase):
    """`data.load_all` on made-up exports of 30 and 60 minutes: the tables arrive in full, the tracks and their pyramids are built, progress and cancel work."""

    def test_thirty_minutes_arrive_in_full_with_every_track_and_pyramid(self):
        info, lr = STATE["info30"], STATE["loaded30"]
        rec = lr.rec
        self.assertEqual(len(rec.gaze.t_ms), info["n_gaze"])
        self.assertGreater(info["n_gaze"], 350_000)
        self.assertEqual(rec.n_frames, info["n_frames"])
        imu = [t for t in rec.tracks if t.group == "IMU"]
        self.assertEqual(len(imu), 13)
        self.assertTrue(all(len(t.t_ms) > 179_000 for t in imu), [len(t.t_ms) for t in imu][:3])
        self.assertEqual(len(lr.tracks), len(rec.tracks) + 1, "the tracks of the export and the speed of the gaze")
        self.assertEqual(lr.tracks[-1].id, "derived_gaze_speed")
        for td in lr.tracks:
            self.assertIsNotNone(td._pyramid, td.id)
            self.assertEqual(sum(td._pyramid.levels[0].cnt), len(td.t), td.id)
        self.assertGreater(lr.pyramid_bytes, 0)
        self.assertEqual([n for n in rec.notes if "IMU" in n and "not shown" in n], [])

    def test_sixty_minutes_arrive_in_full_including_an_imu_table_beyond_the_parsers_limit(self):
        from gazewake import signals as signal_files
        folder = Path(STATE["tmp"].name)
        info = helpers.long_export(folder / "made-up-60min.zip", 60)
        try:
            rss0 = helpers.rss_mb()
            lr = data.load_all(info["path"])
            rec = lr.rec
            self.assertEqual(len(rec.gaze.t_ms), info["n_gaze"])
            self.assertGreaterEqual(info["n_gaze"], 719_000, "200 Hz for an hour")
            imu = [t for t in rec.tracks if t.group == "IMU"]
            self.assertEqual(len(imu), 13)
            rows = len(imu[0].t_ms)
            self.assertGreater(rows * len(imu), signal_files.MAX_CELLS, "more numbers than the signals parser takes from one file: it was read in pieces")
            self.assertTrue(all(len(t.t_ms) == rows and len(t.v) == rows for t in imu))
            self.assertTrue(all(b > a for a, b in zip(imu[0].t_ms, list(imu[0].t_ms)[1:])), "the pieces join in time order")
            self.assertEqual([n for n in rec.notes if "IMU" in n and "not shown" in n], [])
            self.assertEqual(sum(imu[0].v[:3]), sum(array.array("d", [0.1, 0.1, 0.1])), "the values of the first piece are the table's")
            print(f"\n   60 minutes: {len(rec.gaze.t_ms):,} gaze rows, {rows:,} IMU rows x {len(imu)} columns, {len(lr.tracks)} tracks, pyramids {lr.pyramid_bytes / 1e6:.0f} MB, "
                  f"working set {rss0:.0f} -> {helpers.rss_mb():.0f} MB", file=sys.stderr)
        finally:
            (folder / "made-up-60min.zip").unlink(missing_ok=True)

    def test_progress_runs_from_zero_to_one_in_order_and_says_what_it_reads(self):
        calls = []
        lr = data.load_all(STATE["zip30"], progress=lambda f, text, rows, nbytes: calls.append((f, text, rows, nbytes)))
        fractions = [c[0] for c in calls]
        self.assertEqual(fractions, sorted(fractions))
        self.assertEqual(fractions[-1], 1.0)
        self.assertGreater(len(calls), len(lr.tracks), "one report per table and one per track at least")
        self.assertTrue(all(isinstance(c[1], str) and c[1] for c in calls))
        rows = [c[2] for c in calls]
        self.assertEqual(rows, sorted(rows), "rows read only grow")
        self.assertGreater(rows[-1], 350_000)
        self.assertGreater(max(c[3] for c in calls), 5_000_000, "bytes of the tables read")
        self.assertTrue(any("gaze" in c[1].lower() for c in calls))

    def test_a_cancel_between_the_steps_raises_and_leaves_nothing_behind(self):
        seen = []
        stop_after = 3

        def cancelled():
            seen.append(1)
            return len(seen) > stop_after
        with self.assertRaises(data.LoadCancelled):
            data.load_all(STATE["zip30"], cancelled=cancelled)
        self.assertGreater(len(seen), stop_after)

    def test_a_bad_file_gives_a_plain_sentence(self):
        bad = Path(STATE["tmp"].name) / "not-a-recording.zip"
        bad.write_bytes(b"this is not a zip file")
        with self.assertRaises(data.LoadError) as ctx:
            data.load_all(bad)
        self.assertTrue(str(ctx.exception).endswith("."))

    def test_the_imu_pieces_join_to_what_one_piece_gives(self):
        """A table cut into small pieces gives the same tracks as one piece (the pieces are only a way around the parser's limit)."""
        folder = Path(STATE["tmp"].name)
        info = helpers.long_export(folder / "short.zip", 1.5)
        a = data.load(info["path"])
        old = data.signal_files.MAX_CELLS
        data.signal_files.MAX_CELLS = 16 * 4_000                                  # about 4000 rows to a piece: the 9000 rows of 90 s are cut into three
        try:
            b = data.load(info["path"])
        finally:
            data.signal_files.MAX_CELLS = old
        ia, ib = [t for t in a.tracks if t.group == "IMU"], [t for t in b.tracks if t.group == "IMU"]
        self.assertEqual([t.id for t in ia], [t.id for t in ib])
        self.assertGreater(len(ia[0].t_ms), 4_500)
        for x, y in zip(ia, ib):
            self.assertEqual(list(x.t_ms), list(y.t_ms), x.id)
            self.assertEqual(list(x.v), list(y.v), x.id)

    def test_the_imu_table_of_30_minutes_is_read_in_pieces_and_every_piece_is_a_real_step_of_the_bar(self):
        """The bar's IMU phase is real progress: one report after each piece (data.IMU_PIECE_CELLS numbers), by the share of the table's bytes that is parsed; the loaded recording is
        the one that the whole table gives (nothing about the pieces shows in the result)."""
        prefix = "Reading the movement (IMU) table"
        reports, asks = [], []
        lr = data.load_all(STATE["zip30"], progress=lambda f, text, rows, nbytes: reports.append((f, text, rows, nbytes, len(asks))), cancelled=lambda: asks.append(1) and False)
        imu = [i for i, r in enumerate(reports) if r[1].startswith(prefix)]
        pieces = len(imu) - 1
        self.assertGreater(len(imu), 5, "more than five steps of the bar while the table is read (the stage's start and one per piece)")
        self.assertEqual(imu, list(range(imu[0], imu[0] + len(imu))))
        self.assertEqual(pieces, 6, "a 30 minute table (180,000 rows of 16 columns) in pieces of 500,000 numbers is six pieces")
        fractions = [reports[i][0] for i in imu]
        self.assertTrue(all(b > a for a, b in zip(fractions, fractions[1:])), fractions)
        shares = [int(reports[i][1].rsplit(" - ", 1)[1].rstrip(" %")) for i in imu[1:]]
        self.assertEqual(shares, sorted(set(shares)))
        self.assertEqual(shares[-1], 100)
        self.assertAlmostEqual(reports[imu[-1] + 1][0], fractions[-1], places=9, msg="the end of the table is where the next stage starts: no jump")
        self.assertEqual(reports[imu[-1] + 1][4] - reports[imu[0]][4], pieces + 1, "cancelled() is asked before each piece, and once before the next step")
        allf = [r[0] for r in reports]
        self.assertEqual(allf, sorted(allf))
        self.assertEqual(allf[-1], 1.0)
        first = STATE["loaded30"]
        self.assertEqual([t.id for t in lr.rec.tracks], [t.id for t in first.rec.tracks])
        for a, b in zip(lr.rec.tracks, first.rec.tracks):
            self.assertEqual(a.t_ms.tobytes(), b.t_ms.tobytes(), a.id)
            self.assertEqual(a.v.tobytes(), b.v.tobytes(), a.id)

    def test_the_imu_tracks_of_30_minutes_in_six_pieces_are_the_tracks_of_one_parse_of_the_whole_table(self):
        import zipfile
        from gazewake import signals as signal_files
        with zipfile.ZipFile(STATE["zip30"]) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith("imu.csv"))
            whole = signal_files.parse_signals(zf.read(name), "UTC", name="imu")
        start = STATE["loaded30"].rec.start_ns
        imu = [t for t in STATE["loaded30"].rec.tracks if t.group == "IMU"]
        self.assertEqual([t.id for t in imu], [t.id for t in whole])
        self.assertGreater(len(whole.t_ns), 170_000)
        t_ms = array.array("d", ((ns - start) / 1e6 for ns in whole.t_ns))
        for mine, theirs in zip(imu, whole):
            self.assertEqual(mine.t_ms.tobytes(), t_ms.tobytes(), mine.id)
            self.assertEqual(mine.v.tobytes(), theirs.v.tobytes(), mine.id)
            self.assertEqual((mine.kind, mine.dt_ms), (theirs.kind, theirs.dt_ms), mine.id)


# ------------------------------------------------------------------------------------------------------------------------------ the package rules
class PackageRulesForTheNewFiles(unittest.TestCase):
    def imports(self, path):
        out = []
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.ImportFrom):
                out.append(((node.module or ""), node.level, [a.name for a in node.names]))
            elif isinstance(node, ast.Import):
                out += [(a.name, 0, []) for a in node.names]
        return out

    def test_only_the_factory_knows_the_concrete_players(self):
        concrete = {"player_qt", "qt_player", "qt_device"}
        offenders = []
        for name in ("window", "controller", "timeline", "video_view", "panels", "loader", "data", "scale", "theme", "appearance", "icons", "selftest", "__main__"):
            path = ROOT / "gazewake_qt" / f"{name}.py"
            for module, level, names in self.imports(path):
                if level == 1 and (module in concrete or (module == "" and concrete & set(names))):
                    offenders.append(f"{path.name}: imports {module or names}")
                if module.startswith("gazewake_qt") and any(c in module for c in concrete):
                    offenders.append(f"{path.name}: imports {module}")
        self.assertEqual(offenders, [])

    def test_no_instance_check_on_a_player_anywhere_in_the_window_code(self):
        for name in ("window.py", "controller.py", "timeline.py", "video_view.py", "panels.py", "loader.py", "selftest.py"):
            tree = ast.parse((ROOT / "gazewake_qt" / name).read_bytes())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "isinstance":
                    arg = ast.unparse(node.args[1]) if len(node.args) > 1 else ""
                    self.assertNotRegex(arg, r"(?i)player", f"{name}:{node.lineno}: isinstance(..., {arg})")

    def test_the_new_modules_that_need_no_qt_do_not_import_it(self):
        for name in ("scale.py", "data.py", "player_factory.py"):
            tree = ast.parse((ROOT / "gazewake_qt" / name).read_bytes())                  # the top of the module: player_factory imports the players inside its functions
            tops = {a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names}
            tops |= {(n.module or "").split(".")[0] for n in tree.body if isinstance(n, ast.ImportFrom) and not n.level}
            self.assertFalse(tops & {"PySide6", "shiboken6", "av", "numpy"}, name)

    def test_the_new_files_are_ascii_with_lf_line_ends(self):
        for rel in ("gazewake_qt/player_factory.py", "gazewake_qt/loader.py", "tests/test_qt_long.py", "tests/qt_long_helpers.py", "gazewake_qt/requirements-qt.txt"):
            raw = (ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")                                                  # raises with the place of the first character that is not ASCII

    def test_the_dependencies_name_the_two_parts_of_pyside6_and_not_the_meta_package(self):
        lines = [x.strip() for x in (ROOT / "gazewake_qt" / "requirements-qt.txt").read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
        names = {l.split("==")[0].lower().replace("_", "-") for l in lines}
        self.assertTrue({"pyside6-essentials", "pyside6-addons", "shiboken6", "av"} <= names, names)
        self.assertNotIn("pyside6", names, "the meta package pulls QtWebEngine and Pdf (hundreds of MB) that the window never imports")
        self.assertFalse({"pyside6-webengine", "pyside6-pdf"} & names)
        used = set()
        for path in (ROOT / "gazewake_qt").glob("*.py"):
            for module, _level, _names in self.imports(path):
                if module.startswith("PySide6."):
                    used.add(module.split(".")[1])
        self.assertTrue(used <= {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtTest", "QtMultimedia", "QtNetwork"}, used)             # (QtNetwork: the street map, map_tiles.py only; it is part of PySide6-Essentials)


# ------------------------------------------------------------------------------------------------------------------------------ the player factory
@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class PlayerFactory(unittest.TestCase):
    def test_kinds_and_the_environment_variable(self):
        from unittest import mock
        from gazewake_qt import player_factory as pf
        self.assertEqual(pf.KINDS, ("pyav", "qtmm", "auto"))
        with self.assertRaises(ValueError):
            pf.resolve_kind("vlc")
        both = pf.available_kinds()
        self.assertEqual(sorted(both), ["pyav", "qtmm"])
        for platform in ("win32", "linux", "darwin"):
            self.assertEqual(pf.auto_order(platform), ("qtmm", "pyav"), f"auto prefers Qt Multimedia, the one that can ship, on {platform}")
        self.assertEqual(pf.AUTO_ORDER_OVERRIDES, {}, "no platform is an exception today")
        with mock.patch.dict(pf.AUTO_ORDER_OVERRIDES, {"win32": ("pyav", "qtmm")}):
            self.assertEqual(pf.auto_order("win32"), ("pyav", "qtmm"), "an override names the platform")
            self.assertEqual(pf.auto_order("linux"), ("qtmm", "pyav"))
        if both["qtmm"] is None and both["pyav"] is None:
            self.assertEqual(pf.resolve_kind("auto", env={}), pf.auto_order()[0], "auto takes the first player of the platform's order")
        if both["qtmm"] is None:
            self.assertEqual(pf.resolve_kind("auto", env={pf.ENV_VAR: "qtmm"}), "qtmm")
            self.assertEqual(pf.resolve_kind("qtmm", env={}), "qtmm")
        if both["pyav"] is None:
            self.assertEqual(pf.resolve_kind("auto", env={pf.ENV_VAR: "pyav"}), "pyav", "the variable replaces auto")
            self.assertEqual(pf.resolve_kind("auto", env={pf.ENV_VAR: " PyAV "}), "pyav")
            if both["qtmm"] is None:
                self.assertEqual(pf.resolve_kind("qtmm", env={pf.ENV_VAR: "pyav"}), "qtmm", "an explicit kind wins over the variable")
        with self.assertRaises(ValueError):
            pf.resolve_kind("auto", env={pf.ENV_VAR: "vlc"})
        self.assertEqual(pf.resolve_kind("pyav" if both["pyav"] is None else "qtmm", env={pf.ENV_VAR: ""}), "pyav" if both["pyav"] is None else "qtmm")

    def test_auto_falls_back_to_pyav_and_says_plainly_when_no_player_can_be_made(self):
        from unittest import mock
        from gazewake_qt import player_factory as pf
        for platform in ("win32", "linux"):
            with mock.patch.object(pf, "auto_order", new=lambda platform=None, _real=pf.auto_order, _as=platform: _real(_as)):
                with mock.patch.object(pf, "_qtmm_problem", return_value="Qt Multimedia has no FFmpeg plugin on this PC."):
                    if pf._pyav_problem() is None:
                        self.assertEqual(pf.resolve_kind("auto", env={}), "pyav", platform)
                    with self.assertRaises(pf.PlayerUnavailable) as ctx:
                        pf.resolve_kind("qtmm", env={})
                    self.assertIn("FFmpeg", str(ctx.exception))
                    with mock.patch.object(pf, "_pyav_problem", return_value="The PyAV player needs the 'av' package, which is not installed."):
                        with self.assertRaises(pf.PlayerUnavailable) as ctx:
                            pf.resolve_kind("auto", env={})
                        self.assertIn("No video player can be made", str(ctx.exception))
                        self.assertTrue(str(ctx.exception).endswith("."))
                with mock.patch.object(pf, "_pyav_problem", return_value="The PyAV player needs the 'av' package, which is not installed."):
                    if pf._qtmm_problem() is None:
                        self.assertEqual(pf.resolve_kind("auto", env={}), "qtmm", platform)

    def test_make_player_gives_players_with_the_same_surface(self):
        from gazewake_qt import player_factory as pf
        app = qt_app()
        info = helpers.neon_like_export(Path(STATE["tmp"].name) / "factory.zip", n_frames=60) if HAVE_AV else None
        if info is None:
            self.skipTest("PyAV is needed to make the clip")
        rec = data.load(info["path"])
        with self.assertRaises(ValueError):
            pf.make_player("auto")
        for kind, problem in pf.available_kinds().items():
            if problem:
                continue
            p = pf.make_player(kind, rec)
            try:
                self.assertEqual(pf.kind_of(p), kind)
                for sig in ("frameReady", "playingChanged", "finished", "errorOccurred"):
                    self.assertTrue(hasattr(getattr(p, sig), "connect"), f"{kind}.{sig}")
                for method in ("seekToFrame", "seekToTime", "step", "play", "pause", "setSpeed", "close", "refresh"):
                    self.assertTrue(callable(getattr(p, method)), f"{kind}.{method}")
                self.assertEqual(p.frameCount, rec.n_frames)
            finally:
                p.close()
        helpers.drain(app)

    def test_what_only_one_player_has_is_used_when_there_and_left_out_when_not(self):
        from gazewake_qt import player_factory as pf
        from gazewake_qt.controller import Controller
        from PySide6.QtCore import QObject, Signal
        app = qt_app()
        rec = STATE["loaded30"].rec

        class Bare(helpers.FakePlayer):
            pass

        class Rich(helpers.FakePlayer):
            settled = Signal(int)
            pictureUnavailable = Signal(int, str)

        bare = Controller(rec, player=Bare(rec.frame_ms), tracks=STATE["loaded30"].tracks)
        rich = Controller(rec, player=Rich(rec.frame_ms), tracks=STATE["loaded30"].tracks)
        self.assertIsNone(pf.optional_signal(bare.player, "settled", *pf.UNAVAILABLE_SIGNAL_NAMES))
        self.assertIsNotNone(pf.optional_signal(rich.player, "settled"))
        got = []
        rich.settled.connect(lambda i: got.append(("settled", i)))
        rich.pictureUnavailable.connect(lambda i, why: got.append(("unavailable", i, why)))
        rich.player.settled.emit(7)
        rich.seek_frame(31)
        rich.player.pictureUnavailable.emit(31, "The picture is not in the video.")
        helpers.drain(app)
        self.assertEqual(got, [("settled", 7), ("unavailable", 31, "The picture is not in the video.")])
        self.assertEqual(rich._pending, [], "a picture that cannot be shown is not waited for")
        self.assertEqual(bare.warning, "")
        rich.player.warning = "Software decoding: slow at this size."
        self.assertEqual(rich.warning, "Software decoding: slow at this size.")
        bare.close()
        rich.close()
        self.assertTrue(bare.player.closed and rich.player.closed)

    def test_a_player_that_only_gives_the_number_is_asked_for_its_reason(self):
        """The Qt Multimedia player's `unavailable` carries the picture's number only and has `unavailable_reason(index)`: the controller passes that reason on (made a sentence), so
        that the view says why instead of its generic text. A reason that comes with the signal is not replaced, and a player without the method gives the empty reason."""
        from gazewake_qt.controller import Controller
        from PySide6.QtCore import Signal
        app = qt_app()
        rec = STATE["loaded30"].rec

        class Numbered(helpers.FakePlayer):
            unavailable = Signal(int)

            def unavailable_reason(self, index):
                return {5: "the video file ends here: it was cut short", 6: "Already a sentence.", 7: None, 8: "   "}.get(index)

        class Raising(Numbered):
            def unavailable_reason(self, index):
                raise RuntimeError("Internal C++ object already deleted.")

        class Plain(helpers.FakePlayer):
            unavailable = Signal(int)

        for player_class, expected in ((Numbered, {5: "The video file ends here: it was cut short.", 6: "Already a sentence.", 7: "", 8: "", 9: ""}),
                                       (Raising, {5: "", 9: ""}), (Plain, {5: "", 9: ""})):
            ctl = Controller(rec, player=player_class(rec.frame_ms), tracks=STATE["loaded30"].tracks)
            got = []
            ctl.pictureUnavailable.connect(lambda i, why: got.append((i, why)))
            for index in expected:
                ctl.player.unavailable.emit(index)
            helpers.drain(app)
            self.assertEqual(dict(got), expected, player_class.__name__)
            ctl.close()


# ------------------------------------------------------------------------------------------------------------------------------ the worker thread
@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class WorkerThreadLoading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()
        cls.long_zip = None

    def test_the_load_runs_off_the_gui_thread_and_the_gui_thread_keeps_ticking(self):
        from gazewake_qt.loader import Loader
        loader = Loader(STATE["zip30"])
        slot_threads, got, progress = [], [], []
        loader.progress.connect(lambda f, text, rows, nbytes: (progress.append((f, text, rows, nbytes)), slot_threads.append(threading.get_ident())))
        loader.loaded.connect(lambda lr: (got.append(lr), slot_threads.append(threading.get_ident())))
        beat = helpers.Heartbeat(10)
        beat.start()
        loader.start()
        self.assertTrue(helpers.wait_until(self.app, lambda: bool(got), 180.0), "the recording arrives")
        seconds = beat.stop()
        self.assertTrue(loader.wait(30.0))
        self.assertNotEqual(loader.worker_thread_id, threading.get_ident(), "the tables were read on another thread")
        self.assertEqual(set(slot_threads), {threading.get_ident()}, "every report reached the GUI thread")
        self.assertGreaterEqual(beat.ticks, int(seconds / 0.2), f"the GUI thread ticked {beat.ticks} times in {seconds:.1f} s (longest gap {beat.max_gap_s * 1000:.0f} ms)")
        self.assertGreater(beat.ticks, 0)
        fractions = [p[0] for p in progress]
        self.assertEqual(fractions, sorted(fractions))
        self.assertEqual(fractions[-1], 1.0)
        self.assertEqual(len(got[0].tracks), len(got[0].rec.tracks) + 1)
        print(f"\n   30 minutes on a worker thread: {seconds:.1f} s, {beat.ticks} heartbeat ticks, longest gap {beat.max_gap_s * 1000:.0f} ms, {len(progress)} progress reports",
              file=sys.stderr)

    def test_a_bad_file_is_reported_not_raised(self):
        from gazewake_qt.loader import Loader
        bad = Path(STATE["tmp"].name) / "bad.zip"
        bad.write_bytes(b"this is not a zip file")
        loader = Loader(bad)
        errors, loaded = [], []
        loader.failed.connect(errors.append)
        loader.loaded.connect(loaded.append)
        loader.start()
        self.assertTrue(helpers.wait_until(self.app, lambda: bool(errors), 30.0))
        self.assertTrue(errors[0].endswith(".") and "Traceback" not in errors[0])
        self.assertEqual(loaded, [])
        self.assertTrue(loader.wait(10.0))

    def test_an_unexpected_error_in_the_worker_becomes_a_plain_message(self):
        from unittest import mock
        from gazewake_qt.loader import Loader
        loader = Loader(STATE["zip30"])
        errors = []
        loader.failed.connect(errors.append)
        with mock.patch.object(data, "load_all", side_effect=ZeroDivisionError("boom")):
            loader.start()
            self.assertTrue(helpers.wait_until(self.app, lambda: bool(errors), 30.0))
        self.assertNotIn("boom", errors[0])
        self.assertIn("ZeroDivisionError", loader.error_detail)
        self.assertTrue(loader.wait(10.0))

    def test_after_cancel_returns_nothing_more_is_emitted_and_the_worker_ends_by_itself(self):
        from gazewake_qt.loader import Loader
        loader = Loader(STATE["zip30"])
        events = []
        loader.progress.connect(lambda *a: events.append("progress"))
        loader.loaded.connect(lambda lr: events.append("loaded"))
        loader.failed.connect(lambda m: events.append("failed"))
        loader.start()
        self.assertTrue(helpers.wait_until(self.app, lambda: bool(events), 60.0), "the first report")
        loader.cancel()
        mark = len(events)
        self.assertTrue(loader.is_cancelled)
        self.assertTrue(loader.wait(120.0), "the worker ends at its next check")
        helpers.drain(self.app)
        self.assertEqual(len(events), mark, "after cancel() nothing arrives: no progress, no result, no error")
        self.assertIsNone(loader.result)
        loader.cancel()                                                             # twice, and after the end: harmless

    def test_a_cancel_inside_the_imu_table_of_30_minutes_is_answered_within_one_piece_and_the_table_is_not_read_to_its_end(self):
        """Counted, not timed, and not racing the worker: the SECOND piece of the table is held (an Event, not a sleep) while the cancel is made, then released; the worker must end
        after that piece without starting a third (of six)."""
        from unittest import mock
        from gazewake_qt.loader import Loader
        loader = Loader(STATE["zip30"])
        started, entered, gate = [], threading.Event(), threading.Event()
        real = data.signal_files.parse_signals

        def counting(*args, **kwargs):
            if kwargs.get("name") == "imu":
                started.append(1)
                if len(started) == 2:
                    entered.set()
                    if not gate.wait(60):
                        raise AssertionError("the test never released the second piece")
            return real(*args, **kwargs)
        try:
            with mock.patch.object(data.signal_files, "parse_signals", counting):
                loader.start()
                self.assertTrue(helpers.wait_until(self.app, entered.is_set, 120.0), "the second piece of the IMU table is being parsed (the first one is done)")
                loader.cancel()
                self.assertTrue(loader.is_cancelled)
                gate.set()
                self.assertTrue(loader.wait(60.0), "the worker ends at its next check (a bound for a failure, not a claim about time)")
        finally:
            gate.set()
        self.assertEqual(len(started), 2, "the cancel was answered within one piece: the held piece was finished, a third was never started (the table has six)")
        helpers.drain(self.app)
        self.assertIsNone(loader.result)
        self.assertIsNone(loader.error)

    def test_closing_the_loading_window_during_a_load_does_not_wait_and_does_not_crash(self):
        from gazewake_qt import appearance
        from gazewake_qt.window import LoadWindow
        tm = appearance.ThemeManager(self.app, "light")
        win = LoadWindow(STATE["zip30"], tm)
        gone, opened = [], []
        win.abandoned.connect(lambda: gone.append(1))
        win.opened.connect(opened.append)
        win.show()
        win.start()
        self.assertTrue(helpers.wait_until(self.app, lambda: win.loader.last_progress[1] != "", 60.0))
        loader = win.loader
        win.close()                                                                  # returns at once
        self.assertEqual(gone, [1])
        self.assertTrue(loader.is_cancelled)
        self.assertTrue(loader.wait(120.0))
        helpers.drain(self.app)
        self.assertEqual(opened, [])
        self.assertFalse(loader.is_running)

    def test_the_loading_window_shows_progress_stays_alive_and_hands_over_the_recording(self):
        from gazewake_qt import appearance
        from gazewake_qt.window import LoadWindow
        tm = appearance.ThemeManager(self.app, "light")
        win = LoadWindow(STATE["zip30"], tm)
        opened = []
        win.opened.connect(opened.append)
        win.show()
        win.start()
        self.assertTrue(helpers.wait_until(self.app, lambda: bool(opened), 180.0))
        self.assertEqual(win.bar.value(), 1000)
        self.assertTrue(win.finished_ok)
        self.assertGreater(win.ticks, 0, "the window's own timer ran during the load")
        self.assertIn("rows", win.detail.text())
        self.assertEqual(len(opened[0].tracks), len(opened[0].rec.tracks) + 1)
        win.close()

    def test_a_bad_file_shows_its_message_in_the_loading_window(self):
        from gazewake_qt import appearance
        from gazewake_qt.window import LoadWindow
        tm = appearance.ThemeManager(self.app, "light")
        bad = Path(STATE["tmp"].name) / "bad2.zip"
        bad.write_bytes(b"this is not a zip file")
        win = LoadWindow(bad, tm)
        errors = []
        win.failed.connect(errors.append)
        win.show()
        win.start()
        self.assertTrue(helpers.wait_until(self.app, lambda: bool(errors), 30.0))
        self.assertEqual(win.stage.text(), errors[0])
        self.assertEqual(win.cancel_btn.text(), "Close")
        win.close()

    def test_closing_during_a_long_load_and_leaving_the_process_ends_with_exit_code_0(self):
        """The part an in-process test cannot see: the process ends while the worker is still inside a table. No hang, no crash, nothing alarming on stderr."""
        folder = Path(STATE["tmp"].name)
        info = helpers.long_export(folder / "made-up-45min.zip", 45)
        script = folder / "close_during_load.py"
        script.write_text(
            "import os, sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
            "from gazewake_qt import appearance\n"
            "appearance.prepare_offscreen()\n"
            "from PySide6.QtCore import QEventLoop, QTimer\n"
            "from gazewake_qt.window import LoadWindow\n"
            "app = appearance.make_app()\n"
            "tm = appearance.ThemeManager(app, 'light')\n"
            f"win = LoadWindow({info['path']!r}, tm)\n"
            "win.show(); win.start()\n"
            "loop = QEventLoop()\n"
            "win.loader.progress.connect(lambda *a: loop.quit())\n"
            "QTimer.singleShot(60000, loop.quit)\n"
            "loop.exec()\n"
            "assert win.loader.last_progress[1], 'no report came'\n"
            "win.close()\n"
            "app.processEvents()\n"
            "print('closed during', win.loader.last_progress[1], 'worker running:', win.loader.is_running)\n"
            "sys.exit(0)\n", encoding="utf-8")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        try:
            done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(script)], capture_output=True, text=True, timeout=240, env=env)
        except subprocess.TimeoutExpired:
            self.fail("the process hung after the window was closed during a load")
        finally:
            (folder / "made-up-45min.zip").unlink(missing_ok=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("Destroyed while thread is still running", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn("worker running: True", done.stdout, "the worker was inside a table when the process left")


# ------------------------------------------------------------------------------------------------------------------------------ the real start path
@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class StartPath(unittest.TestCase):
    """`python -m gazewake_qt --zip FILE` in process (`__main__.main`): the loading window, the main window made from the result, the message when a file cannot be
    used, and closing during the load. The settings go to a file of the test (never the person's own)."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        self.app.setQuitOnLastWindowClosed(True)
        self.addCleanup(self.app.setStyleSheet, "")

    def tearDown(self):
        from gazewake_qt import theme
        theme.set_current(theme.LIGHT)

    def settings(self, name):
        return Path(STATE["tmp"].name) / name

    def test_a_good_export_opens_the_main_window_after_the_loading_window_and_exits_with_0(self):
        from PySide6.QtCore import QTimer
        from gazewake_qt import __main__ as cli
        if not HAVE_AV:
            self.skipTest("PyAV is needed to make the clip")
        info = helpers.neon_like_export(Path(STATE["tmp"].name) / "start.zip", n_frames=60)
        ini, seen = self.settings("start.ini"), {}

        def hook(launcher):
            seen["launcher"] = launcher
            seen["load_visible_at_start"] = launcher.load_window.isVisible()

            def ready(win):
                seen["win"], seen["load_visible_after"] = win, launcher.load_window.isVisible()
                seen["kind"], seen["tracks_are_the_loaders"] = win.ctl.player.kind, bool(win.ctl.tracks) and win.ctl.tracks[-1].id == "derived_gaze_speed"
                seen["pyramids"] = all(td._pyramid is not None for td in win.ctl.tracks)
                QTimer.singleShot(0, win.close)
            launcher.ready.connect(ready)
        code = cli.main(["--zip", info["path"], "--settings", str(ini), "--player", "pyav", "--theme", "light"], on_started=hook)
        self.assertEqual(code, 0)
        self.assertTrue(seen["load_visible_at_start"])
        self.assertFalse(seen["load_visible_after"], "the loading window is gone when the main window shows")
        self.assertEqual(seen["kind"], "pyav")
        self.assertTrue(seen["tracks_are_the_loaders"] and seen["pyramids"], "the main window uses the tracks and pyramids that the worker built")
        self.assertTrue(ini.exists())
        from gazewake_qt.window import LayoutSettings
        self.assertIsNotNone(LayoutSettings(ini).load_window(), "closing remembered the place of the window, in the file of the test")

    def test_a_file_that_cannot_be_used_is_said_in_the_window_which_stays_open_and_the_exit_code_is_2(self):
        import contextlib
        import io
        from PySide6.QtCore import QTimer
        from gazewake_qt import __main__ as cli
        bad = Path(STATE["tmp"].name) / "not-a-recording-either.zip"
        bad.write_bytes(b"this is not a zip file")
        seen = {}

        def hook(launcher):
            def failed(message):
                def later():
                    seen["message"], seen["stage_text"] = message, launcher.load_window.stage.text()
                    seen["visible"], seen["window"] = launcher.load_window.isVisible(), launcher.window
                    launcher.load_window.close()                       # the person reads it, then closes the window
                QTimer.singleShot(0, later)
            launcher.failed.connect(failed)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cli.main(["--zip", str(bad), "--settings", str(self.settings("bad.ini")), "--player", "auto", "--theme", "light"], on_started=hook)
        self.assertEqual(code, 2)
        self.assertEqual(seen["stage_text"], seen["message"], "the window says what is wrong")
        self.assertTrue(seen["visible"], "and stays open")
        self.assertIsNone(seen["window"])
        self.assertTrue(seen["message"].endswith(".") and "Traceback" not in seen["message"])
        self.assertIn("cannot be used", err.getvalue())

    def test_without_zip_a_file_dialog_asks_and_a_closed_dialog_opens_nothing(self):
        from unittest import mock
        from gazewake_qt import __main__ as cli
        with mock.patch.object(cli, "ask_for_zip", return_value="") as ask:
            code = cli.main(["--settings", str(self.settings("dialog.ini")), "--player", "pyav", "--theme", "light"], on_started=lambda launcher: self.fail("no window may open"))
        self.assertEqual(code, 0)
        ask.assert_called_once_with()

    def test_without_zip_the_file_the_dialog_gives_opens_like_the_zip_option(self):
        from unittest import mock
        from PySide6.QtCore import QTimer
        from gazewake_qt import __main__ as cli
        if not HAVE_AV:
            self.skipTest("PyAV is needed to make the clip")
        info = helpers.neon_like_export(Path(STATE["tmp"].name) / "dialog.zip", n_frames=60)
        seen = {}

        def hook(launcher):
            launcher.ready.connect(lambda win: (seen.setdefault("label", win.rec.label), QTimer.singleShot(0, win.close)))
        with mock.patch.object(cli, "ask_for_zip", return_value=info["path"]):
            code = cli.main(["--settings", str(self.settings("dialog2.ini")), "--player", "pyav", "--theme", "light"], on_started=hook)
        self.assertEqual(code, 0)
        self.assertIn("label", seen, "the window opened for the file that the dialog gave")

    def test_the_self_test_still_needs_a_zip(self):
        import contextlib
        import io
        from gazewake_qt import __main__ as cli
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            cli.main(["--selftest"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--zip", err.getvalue())

    def test_closing_the_loading_window_during_the_load_ends_the_program_with_0_and_opens_no_window(self):
        from gazewake_qt import __main__ as cli
        seen = {}

        def hook(launcher):
            seen["launcher"] = launcher
            launcher.abandoned.connect(lambda: seen.setdefault("abandoned", True))
            first = []
            launcher.load_window.loader.progress.connect(lambda *a: first or (first.append(1), launcher.load_window.close()))
        code = cli.main(["--zip", STATE["zip30"], "--settings", str(self.settings("abandon.ini")), "--player", "pyav", "--theme", "light"], on_started=hook)
        self.assertEqual(code, 0)
        self.assertTrue(seen.get("abandoned"))
        self.assertIsNone(seen["launcher"].window)
        self.assertTrue(seen["launcher"].load_window.loader.wait(120.0), "the worker ends by itself at its next check")


# ------------------------------------------------------------------------------------------------------------------------------ the timeline on a long recording
@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class LongTimeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gazewake_qt import appearance
        from gazewake_qt.controller import Controller
        from gazewake_qt.timeline import TimelineView
        cls.app = qt_app()
        cls.tm = appearance.ThemeManager(cls.app, "light")
        lr = STATE["loaded30"]
        cls.rec = lr.rec
        cls.ctl = Controller(lr.rec, player=helpers.FakePlayer(lr.rec.frame_ms, auto=True), tracks=lr.tracks)
        cls.tl = TimelineView(cls.ctl, cls.tm)
        cls.tl.resize(1400, 460)
        cls.tl.show()
        helpers.drain(cls.app)

    @classmethod
    def tearDownClass(cls):
        cls.tl.close()
        cls.ctl.close()
        cls.app.setStyleSheet("")
        from gazewake_qt import theme
        theme.set_current(theme.LIGHT)

    def setUp(self):
        self.ctl.pause()
        for key in ("fixations", "saccades", "blinks"):
            self.ctl.set_visible(key, True)
        self.tl.reset_view()
        self.tl.invalidate_layer()

    def test_a_redraw_reads_at_most_one_entry_per_pixel_column_per_track_at_any_zoom(self):
        tl = self.tl
        hi = self.ctl.duration_ms
        self.assertGreater(hi, 1_700_000.0, "a 30 minute recording")
        for track in ("sig_imu_gyro_x", "sig_imu_roll"):
            self.ctl.set_visible(track, True)
        shown = len(tl.shown_tracks())
        self.assertGreaterEqual(shown, 5)
        for span in (hi, 600_000.0, 120_000.0, 30_000.0, 8_000.0, 2_000.0, 400.0, 200.0):
            tl.set_view(hi / 2 - span / 2, hi / 2 + span / 2)
            tl.invalidate_layer()
            tl.grab()
            self.assertLessEqual(tl.last_touched, tl.last_columns, f"span {span:.0f} ms: {tl.last_touched} entries read for {tl.last_columns} columns")
            self.assertEqual(tl.last_columns, int(tl.plot_w() * 3) * shown, "columns of the wide picture, per track")
            self.assertGreater(tl.last_touched, 0)
        for track in ("sig_imu_gyro_x", "sig_imu_roll"):
            self.ctl.set_visible(track, False)

    def test_draw_track_reads_no_more_entries_than_columns_in_either_mode(self):
        from PySide6.QtGui import QColor, QPainter, QPixmap
        from gazewake_qt.timeline import draw_track
        td = STATE["loaded30"].tracks[-1]                                            # the speed of the gaze: 360,000 samples
        pm = QPixmap(1200, 140)
        pm.fill(QColor("#101820"))
        p = QPainter(pm)
        rnd = random.Random(3)
        seen = set()
        for _ in range(120):
            span = math.exp(rnd.uniform(math.log(150.0), math.log(1_800_000.0)))
            v0 = rnd.uniform(0.0, 1_800_000.0 - span)
            ncols = rnd.choice((300, 800, 1200))
            st = {}
            mode, n = draw_track(p, td, 0.0, 0.0, float(ncols), 140.0, v0, v0 + span, QColor("#3ccad6"), st)
            seen.add(mode)
            self.assertLessEqual(n, ncols, f"{mode}: {n} entries for {ncols} columns (span {span:.0f})")
            self.assertEqual(st["touched"], n)
        p.end()
        self.assertEqual(seen, {"line", "envelope"}, "both ways of drawing were met")

    def test_no_column_that_has_samples_is_blank_and_a_hole_stays_a_hole(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage, QPainter
        from gazewake_qt.timeline import draw_track
        t, v = signal("hole")
        td = scale.TrackData("hole", "Hole", "u", "Test", t, v)
        for span in (40_000.0, 62_000.0):
            img = QImage(1000, 100, QImage.Format.Format_RGB32)
            img.fill(QColor("#000000"))
            p = QPainter(img)
            v0 = 0.0 if span == 40_000.0 else -1000.0
            draw_track(p, td, 0.0, 0.0, 1000.0, 100.0, v0, v0 + span, QColor("#ffffff"))
            p.end()
            ink = [any(img.pixelColor(x, y).red() > 0 for y in range(100)) for x in range(1000)]
            per_px = span / 1000.0
            for x in range(1000):
                lo, hi = v0 + x * per_px, v0 + (x + 1) * per_px
                has_samples = any(lo <= s < hi for s in t) if per_px < 40 else True
                inside_hole = 20_000.0 + 2 * per_px < lo and hi < 30_000.0 - 2 * per_px
                if inside_hole:
                    self.assertFalse(ink[x], f"column {x} lies inside the hole and must stay empty (span {span})")
                elif has_samples and (hi < 20_000.0 - 2 * per_px or lo > 30_000.0 + 2 * per_px) and 0 <= lo and hi <= t[-1]:
                    self.assertTrue(ink[x], f"column {x} has samples and must not be blank (span {span})")

    def test_every_pixel_column_of_a_dense_track_has_ink_in_the_whole_recording_view(self):
        tl = self.tl
        tl.grab()
        image = tl.grab().toImage()
        rows = {key: (y, h) for kind, key, y, h in tl.rows() if kind == "track"}
        y, h = rows["derived_gaze_speed"]
        x0, w = int(tl.plot_x0()), int(tl.plot_w())
        from PySide6.QtGui import QColor
        from gazewake_qt import theme
        plain = {QColor(theme.current().sunken).rgb(), QColor(theme.current().grid).rgb()}              # the band and its grid lines are not data
        blank = []
        for x in range(x0 + 8, x0 + w - 3):
            inked = any(image.pixelColor(x, yy).rgb() not in plain for yy in range(int(y) + 3, int(y + h) - 3))
            if not inked:
                blank.append(x)
        self.assertEqual(blank, [], f"{len(blank)} columns of the gaze speed track are blank where the recording has data")

    def test_a_page_flip_while_playing_draws_nothing_and_the_next_page_is_built_in_the_next_turn(self):
        tl, ctl = self.tl, self.ctl
        span = 60_000.0
        tl.set_view(300_000.0, 300_000.0 + span)
        tl.grab()
        built, sync, drawn, blits, deferred = tl.layers_built, tl.sync_builds, tl.columns_drawn, tl.blits, tl.deferred_builds
        ctl.seek_time(300_000.0 + span + 500.0)                                      # the playhead leaves the window: the page turns to it
        self.assertGreater(tl.v0, 300_000.0 + 0.8 * span, "the page turned")
        tl.grab()
        self.assertEqual(tl.sync_builds, sync, "no build inside the paint of the flip")
        self.assertEqual(tl.layers_built, built, "nothing was drawn for the flip")
        self.assertEqual(tl.columns_drawn, drawn)
        self.assertGreater(tl.blits, blits, "the picture was shown from the wide one")
        helpers.drain(self.app)                                                      # the next turn of the event loop: the wide picture is built round the new place
        self.assertEqual(tl.layers_built, built + 1)
        self.assertEqual(tl.deferred_builds, deferred + 1)
        self.assertLessEqual(tl.last_touched, tl.last_columns)
        again = tl.layers_built
        tl.grab()
        ctl.seek_time(ctl.playhead_ms + 400.0)
        tl.grab()
        helpers.drain(self.app)
        self.assertEqual(tl.layers_built, again, "moving the playhead inside the page draws no tracks again")

    def test_panning_inside_the_wide_picture_is_a_blit_and_panning_out_of_it_is_one_build(self):
        tl = self.tl
        span = 120_000.0
        tl.set_view(600_000.0, 600_000.0 + span)
        tl.grab()
        built, sync = tl.layers_built, tl.sync_builds
        for shift in (10_000.0, 40_000.0, -30_000.0, 70_000.0):                      # all inside [view - span, view + span]
            tl.set_view(600_000.0 + shift, 600_000.0 + shift + span)
            tl.grab()
        self.assertEqual(tl.sync_builds, sync, "pans inside the wide picture build nothing in a paint")
        helpers.drain(self.app)
        tl.set_view(1_200_000.0, 1_200_000.0 + span)                                 # far outside: one build, and in the paint (the person is waiting for the picture)
        tl.grab()
        self.assertEqual(tl.sync_builds, sync + 1)
        self.assertGreater(tl.layers_built, built)

    def test_zooming_and_hiding_a_track_draw_again(self):
        tl = self.tl
        tl.grab()
        built = tl.layers_built
        tl.zoom(0.5)
        tl.grab()
        self.assertGreater(tl.layers_built, built)
        built = tl.layers_built
        self.ctl.set_visible("sig_imu_yaw", True)
        tl.grab()
        self.assertGreater(tl.layers_built, built)
        self.ctl.set_visible("sig_imu_yaw", False)

    def test_tiny_intervals_are_drawn_at_most_one_bar_per_column(self):
        from PySide6.QtGui import QColor, QPainter, QPixmap
        tl = self.tl
        rec = self.rec
        original = rec.saccades
        n = 100_000

        class Many:
            t0_ms = array.array("d", (i * 18.0 for i in range(n)))
            t1_ms = array.array("d", (i * 18.0 + 9.0 for i in range(n)))
        rec.saccades = Many
        try:
            pm = QPixmap(1400, 40)
            p = QPainter(pm)
            ppm = 4200.0 / 1_800_000.0
            bars = tl._paint_lane(p, "saccades", 0.0, 22.0, QColor("#f2b84b"), 0.0, 1_800_000.0, ppm)
            p.end()
        finally:
            rec.saccades = original
        self.assertLessEqual(bars, 4200 / 1.5 + 2, f"{bars} bars for {n} intervals in 4200 pixels")
        self.assertGreater(bars, 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
