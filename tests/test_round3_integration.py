"""The parts of round 3 that were written by different hands must agree: the stretch the comparison page counts for "the walk" is the stretch the Metrics
tab counts (docs/INTERFACES.md section 8: the walk rule). Synthetic data only.

    python -I -B -X utf8 tests/test_round3_integration.py
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
from gazewake import compare, metrics  # noqa: E402
from gazewake.session import Session  # noqa: E402


class SameWalkEverywhere(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.exp = synthetic.build_export_zip(d / "a.zip", seconds=120, deflate=False)
        synthetic.build_urban_heat_db(d / "u.sqlite", export=cls.exp)
        cls.with_walk = Session.open(str(d / "a.zip"), db_path=str(d / "u.sqlite"), tz="UTC", label="walk")
        cls.without_db = Session.open(str(d / "a.zip"), tz="UTC", label="no database")
        cls.duration = cls.exp["duration_ns"] / 1e6

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def tearDown(self):
        self.with_walk.set_offsets({})

    def test_the_comparison_counts_the_stretch_the_metrics_tab_counts(self):
        for shift in (0.0, 20.0, 95.0, -95.0, 3600.0, -3600.0):
            with self.subTest(route_shift_s=shift):
                s = self.with_walk
                s.set_offsets({"route": shift} if shift else {})
                want = metrics.walk_window(s)
                self.assertEqual(compare._counted_window(s), want)
                summary = compare.summarise(s)
                w0, w1 = want if want else (0.0, self.duration)
                self.assertEqual(summary["walk"] is not None, want is not None)
                if want:
                    self.assertEqual((summary["walk"]["start_ms"], summary["walk"]["end_ms"]), (w0, w1))
                self.assertEqual(metrics.default_window(s), (w0, w1))
                # the numbers beside the window were worked out over that very stretch
                m = summary["metrics"]
                self.assertEqual((m["window"]["t0_ms"], m["window"]["t1_ms"]), (w0, w1))

    def test_a_recording_without_a_walk_is_counted_whole_by_both(self):
        s = self.without_db
        self.assertIsNone(metrics.walk_window(s))
        self.assertIsNone(compare._counted_window(s))
        summary = compare.summarise(s)
        self.assertEqual((summary["metrics"]["window"]["t0_ms"], summary["metrics"]["window"]["t1_ms"]), (0.0, self.duration))

    def test_the_csv_numbers_carry_no_exponent(self):
        for v, want in ((0.00001, "0.00001"), (-0.000002, "-0.000002"), (1.5, "1.5"), (3.0, "3"), (1e-7, "0")):
            self.assertEqual(compare._number(v), want)


if __name__ == "__main__":
    unittest.main(verbosity=2)
