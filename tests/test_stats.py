"""Tests of gazewake/stats.py (descriptive numbers, pooling, t and noncentral t, effect sizes, exact permutation tests, Holm, tiers). Synthetic numbers only.
Where a number was worked out by hand, the test writes the hand-computed value (and how it comes about); everything else is compared with tests/stats_oracle.py,
which lists every split, integrates numerically, or counts with a table, and shares no code with the program. Nothing is compared with a value that the
program itself computed.
Run:  python -I -B -X utf8 tests/test_stats.py"""
import ast
import math
import random
import re
import statistics
import sys
import time
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import stats_oracle as oracle  # noqa: E402
from gazewake import stats  # noqa: E402
from gazewake.stats import StatsError  # noqa: E402

# Hand-computed (textbook table) 97.5 % points of Student's t, to 7 decimals (docs/ROADMAP phase 3, exit criterion 1).
T975 = {1: 12.7062047, 2: 4.3026527, 3: 3.1824463, 4: 2.7764451, 9: 2.2621572, 10: 2.2281389, 30: 2.0422725}


def frac_of(result):
    return Fraction(result["p_exact"][0], result["p_exact"][1])


class Describe(unittest.TestCase):
    def test_hand_computed_numbers(self):
        d = stats.describe([1, 2, 3, 4, 5])
        self.assertEqual((d["n"], d["missing"], d["coverage"]), (5, 0, 1.0))
        self.assertEqual((d["mean"], d["median"], d["min"], d["max"]), (3.0, 3.0, 1.0, 5.0))
        self.assertAlmostEqual(d["sd"], math.sqrt(2.5), places=12)                  # squares 4+1+0+1+4 = 10, divided by n - 1 = 4
        self.assertEqual((d["q1"], d["q3"]), (2.0, 4.0))                              # inclusive quartiles

    def test_sd_divides_by_n_minus_one(self):
        self.assertAlmostEqual(stats.describe([2, 4])["sd"], math.sqrt(2.0), places=12)     # not 1.0 (n)

    def test_quartiles_are_r_type_7_and_excel_inc(self):
        d = stats.describe([1, 2, 3, 4])
        self.assertEqual((d["q1"], d["q3"]), (1.75, 3.25))                          # R: quantile(1:4, c(.25, .75)); Excel QUARTILE.INC
        ex = statistics.quantiles([1, 2, 3, 4, 5], n=4, method="exclusive")
        self.assertEqual((ex[0], ex[2]), (1.5, 4.5))                                 # the other rule, which is NOT what describe() gives
        self.assertNotEqual(stats.describe([1, 2, 3, 4, 5])["q1"], ex[0])

    def test_quartiles_against_the_oracle_and_the_standard_library(self):
        rng = random.Random(3)
        for n in range(2, 30):
            xs = [round(rng.uniform(-50, 50), 3) for _ in range(n)]
            d = stats.describe(xs)
            for key, p in (("q1", Fraction(1, 4)), ("median", Fraction(1, 2)), ("q3", Fraction(3, 4))):
                self.assertAlmostEqual(d[key], float(oracle.quantile7(xs, p)), places=9, msg=(n, key))
            q = statistics.quantiles(xs, n=4, method="inclusive")
            self.assertAlmostEqual(d["q1"], q[0], places=9)
            self.assertAlmostEqual(d["q3"], q[2], places=9)

    def test_missing_values_are_counted_and_left_out(self):
        d = stats.describe([1, None, float("nan"), float("inf"), True, "3", 2, -math.inf])
        self.assertEqual((d["n"], d["missing"], d["mean"]), (2, 6, 1.5))
        self.assertAlmostEqual(d["coverage"], 2 / 8)

    def test_expected_count(self):
        self.assertEqual(stats.describe([1, 2], expected=4)["coverage"], 0.5)
        self.assertEqual(stats.describe([1, 2], expected=1)["coverage"], 1.0)
        self.assertIsNone(stats.describe([1, 2], expected=0)["coverage"])
        for bad in (-1, True, 2.5):
            with self.assertRaises(StatsError):
                stats.describe([1], expected=bad)

    def test_no_value_and_one_value_are_defined(self):
        d = stats.describe([])
        self.assertEqual((d["n"], d["missing"]), (0, 0))
        self.assertTrue(all(d[k] is None for k in ("coverage", "mean", "sd", "median", "q1", "q3", "min", "max")))
        d = stats.describe([None, float("nan")])
        self.assertEqual((d["n"], d["missing"], d["mean"], d["coverage"]), (0, 2, None, 0.0))
        d = stats.describe([7.5])
        self.assertEqual((d["n"], d["mean"], d["median"], d["q1"], d["q3"], d["min"], d["max"]), (1, 7.5, 7.5, 7.5, 7.5, 7.5, 7.5))
        self.assertIsNone(d["sd"])
        self.assertIsNotNone(stats.describe([7.5, 7.5])["sd"])

    def test_results_are_always_finite_or_none(self):
        d = stats.describe([1e308, 1e308, -1e308])
        for key, v in d.items():
            self.assertTrue(v is None or math.isfinite(v), (key, v))
        d = stats.describe(x for x in (3, 1, 2))                                    # any iterable
        self.assertEqual((d["n"], d["median"]), (3, 2.0))


class Pooling(unittest.TestCase):
    def test_a_rate_is_total_count_over_total_minutes_not_the_mean_of_rates(self):
        r = stats.pool("rate", [{"count": 30, "minutes": 1}, {"count": 40, "minutes": 2}])      # 30 per min and 20 per min
        self.assertAlmostEqual(r["value"], 70 / 3, places=12)                       # 23.33
        self.assertGreater(abs(r["value"] - 25.0), 1.5)                              # NOT the mean of rates (25)
        self.assertEqual((r["total"], r["weight"], r["weight_unit"]), (70.0, 3.0, "minutes"))
        self.assertEqual((r["n_parts"], r["n_used"], r["n_skipped"]), (2, 2, 0))

    def test_a_stretch_without_numbers_is_left_out_of_both_sides_not_counted_as_zero(self):
        r = stats.pool("rate", [{"count": 30, "minutes": 1}, {"count": None, "minutes": 2}, {"count": float("nan"), "minutes": 5}])
        self.assertEqual(r["value"], 30.0)                                           # 30 / 1; counting the others as 0 would give 30 / 8
        self.assertEqual((r["n_used"], r["n_skipped"]), (1, 2))
        r = stats.pool("rate", [{"count": 0, "minutes": 1}, {"count": 30, "minutes": 1}])
        self.assertEqual(r["value"], 15.0)                                           # a stretch with 0 events does count

    def test_rates_over_less_than_five_seconds_and_empty_input_are_none_with_a_reason(self):
        r = stats.pool("rate", [{"count": 3, "minutes": 3 / 60}])
        self.assertIsNone(r["value"])
        self.assertTrue(r["note"])
        r = stats.pool("rate", [{"count": 3, "minutes": 5 / 60}])
        self.assertAlmostEqual(r["value"], 36.0)
        for parts in ([], [{"count": None, "minutes": None}], [{"count": 0, "minutes": 0}]):
            r = stats.pool("rate", parts)
            self.assertIsNone(r["value"])
            self.assertTrue(r["note"])

    def test_durations_are_weighted_by_their_number_of_events(self):
        r = stats.pool("count_weighted_mean", [{"value": 200.0, "count": 1}, {"value": 300.0, "count": 9}])
        self.assertAlmostEqual(r["value"], 290.0)                                    # the mean of all 10 events; the plain mean of the two is 250
        r = stats.pool("count_weighted_mean", [{"value": 200.0, "count": 0}, {"value": 300.0, "count": 0}])
        self.assertIsNone(r["value"])

    def test_signal_means_are_weighted_by_coverage_times_minutes(self):
        r = stats.pool("coverage_weighted_mean", [{"value": 10.0, "coverage": 1.0, "minutes": 3}, {"value": 20.0, "coverage": 0.5, "minutes": 2}])
        self.assertAlmostEqual(r["value"], (10 * 3 + 20 * 1) / (3 + 1))              # 12.5; the plain mean would be 15
        self.assertEqual(r["weight"], 4.0)
        with self.assertRaises(StatsError):
            stats.pool("coverage_weighted_mean", [{"value": 1.0, "coverage": 1.5, "minutes": 1}])
        self.assertIsNone(stats.pool("coverage_weighted_mean", [{"value": 1.0, "coverage": 0.0, "minutes": 1}])["value"])

    def test_sums(self):
        r = stats.pool("sum", [{"value": 100.5}, {"value": 20.0}, {"value": None}])
        self.assertEqual((r["value"], r["n_used"], r["n_skipped"]), (120.5, 2, 1))

    def test_variables_that_cannot_be_pooled_are_refused_in_plain_words(self):
        for kind in stats.NON_POOLABLE_KINDS:
            self.assertFalse(stats.poolable(kind))
            with self.assertRaises(stats.NotPoolable) as cm:
                stats.pool(kind, [{"value": 1.0}])
            self.assertIn(kind, str(cm.exception))
            self.assertTrue(str(cm.exception).endswith("."))
        for kind in stats.POOLABLE_KINDS:
            self.assertTrue(stats.poolable(kind))
        with self.assertRaises(StatsError) as cm:
            stats.pool("telepathy", [])
        self.assertNotIsInstance(cm.exception, stats.NotPoolable)

    def test_a_negative_count_or_time_is_a_bug_of_the_caller(self):
        with self.assertRaises(StatsError):
            stats.pool("rate", [{"count": -1, "minutes": 1}])
        with self.assertRaises(StatsError):
            stats.pool("rate", [{"count": 1, "minutes": -1}])


class StudentT(unittest.TestCase):
    def test_hand_computed_quantiles(self):
        for df, expected in T975.items():
            self.assertAlmostEqual(stats.t_ppf(0.975, df), expected, delta=1e-6, msg=df)
            self.assertAlmostEqual(stats.t_isf(0.025, df), expected, delta=1e-6, msg=df)
        self.assertAlmostEqual(stats.t_ppf(0.95, 10), 1.8124611, delta=1e-6)           # table values
        self.assertAlmostEqual(stats.t_ppf(0.995, 10), 3.1692727, delta=1e-6)
        self.assertAlmostEqual(stats.t_ppf(0.975, 6), 2.4469119, delta=1e-6)
        self.assertAlmostEqual(stats.t_ppf(0.975, 8), 2.3060041, delta=1e-6)

    def test_closed_forms_for_one_and_two_degrees_of_freedom(self):
        for t in (-30.0, -2.5, -0.1, 0.0, 0.3, 1.0, 12.7, 250.0):
            self.assertAlmostEqual(stats.t_cdf(t, 1), oracle.t_cdf_df1(t), places=13, msg=t)         # 1/2 + atan(t)/pi
            self.assertAlmostEqual(stats.t_cdf(t, 2), oracle.t_cdf_df2(t), places=13, msg=t)         # 1/2 + t / (2 sqrt(2 + t^2))

    def test_against_numerical_integration_of_the_density(self):
        for df in (3, 4, 9, 10, 30, 99):
            for t in (-6.0, -1.3, 0.4, 2.2, 5.5):
                self.assertAlmostEqual(stats.t_cdf(t, df), oracle.t_cdf(t, df), places=10, msg=(df, t))
        for df in (0.7, 5.88235294117647, 17.5):                                       # not whole numbers (Welch)
            self.assertAlmostEqual(stats.t_cdf(1.7, df), oracle.t_cdf(1.7, df), places=10, msg=df)

    def test_symmetry_round_trip_and_tails(self):
        for df in (1, 2, 4, 19, 99, 999, 5000):
            for p in (0.001, 0.025, 0.3, 0.5, 0.8, 0.975, 0.9999):
                t = stats.t_ppf(p, df)
                self.assertAlmostEqual(stats.t_cdf(t, df), p, places=12, msg=(df, p))
                self.assertAlmostEqual(stats.t_ppf(1 - p, df), -t, delta=1e-9 * (1 + abs(t)), msg=(df, p))
        self.assertEqual(stats.t_cdf(0, 7), 0.5)
        self.assertEqual(stats.t_ppf(0.5, 7), 0.0)
        # tiny tails keep their relative accuracy (closed forms written so that nothing is lost by subtraction)
        self.assertAlmostEqual(stats.t_isf(1e-10, 1) * math.pi * 1e-10, 1.0, places=9)             # one df: P(T > t) = atan(1 / t) / pi, about 1 / (pi t)
        for t in (10.0, 1e3, 1e6, 1e9):
            self.assertAlmostEqual(stats.t_sf(t, 1) / (math.atan(1 / t) / math.pi), 1.0, places=11, msg=t)
            root = math.sqrt(2 + t * t)
            self.assertAlmostEqual(stats.t_sf(t, 2) * root * (root + t), 1.0, places=11, msg=t)       # two df: P(T > t) = 1 / (sqrt(2 + t^2) (sqrt(2 + t^2) + t))

    def test_bad_input_is_refused(self):
        for bad in (0, -1, float("nan"), float("inf"), None, 2e7):
            with self.assertRaises(StatsError):
                stats.t_cdf(1.0, bad)
        for p in (0, 1, -0.1, 1.1, float("nan"), None):
            with self.assertRaises(StatsError):
                stats.t_ppf(p, 4)
        with self.assertRaises(StatsError):
            stats.t_cdf(float("nan"), 4)

    def test_very_large_degrees_of_freedom_do_not_overflow(self):
        z = 1.959963985                                                                  # the normal limit, plus the first correction (z^3 + z) / (4 df)
        self.assertAlmostEqual(stats.t_ppf(0.975, 1e6), z + (z ** 3 + z) / 4e6, delta=1e-8)
        self.assertTrue(math.isfinite(stats.t_cdf(5.0, 9999999)))


class HedgesJ(unittest.TestCase):
    def test_hand_computed(self):
        # J(4) = Gamma(2) / (sqrt(2) Gamma(1.5)) = 1 / (1.41421356 x 0.88622693) = 0.797885
        self.assertAlmostEqual(stats.hedges_j(4), 0.797885, delta=1e-6)
        self.assertAlmostEqual(stats.hedges_j(2), 1 / math.sqrt(math.pi), delta=1e-12)      # Gamma(1) / Gamma(1/2)
        self.assertAlmostEqual(stats.hedges_j(6), 2 / (math.sqrt(3) * 1.329340388179137), delta=1e-9)   # Gamma(3) / (sqrt(3) Gamma(5/2))

    def test_against_the_gamma_function_and_grows_towards_one(self):
        last = 0.0
        for df in range(2, 60):
            expected = math.gamma(df / 2) / (math.sqrt(df / 2) * math.gamma((df - 1) / 2))
            self.assertAlmostEqual(stats.hedges_j(df), expected, places=12, msg=df)
            self.assertGreater(stats.hedges_j(df), last)
            last = stats.hedges_j(df)
        self.assertLess(last, 1.0)
        self.assertAlmostEqual(stats.hedges_j(5000), 1 - 3 / (4 * 5000 - 1), delta=1e-7)      # the usual approximation, close for large df

    def test_one_degree_of_freedom_has_no_correction(self):
        for df in (1, 1.0, 0.5, 0, -3, float("nan")):
            with self.assertRaises(StatsError):
                stats.hedges_j(df)


class Summaries(unittest.TestCase):
    def test_paired_hand_example(self):
        # differences 2, 3, 1, 4, 5: mean 3, sd sqrt(10/4) = 1.5811, se 0.7071, t 4.2426, df 4, interval 3 -+ 2.7764451 x 0.7071068 = 1.037 to 4.963
        s = stats.paired_summary([12, 13, 11, 14, 15], [10, 10, 10, 10, 10])
        self.assertEqual((s["n"], s["df"], s["mean_diff"], s["mean_a"], s["mean_b"]), (5, 4, 3.0, 13.0, 10.0))
        self.assertAlmostEqual(s["sd_diff"], 1.5811388, places=6)
        self.assertAlmostEqual(s["se"], 0.7071068, places=6)
        self.assertAlmostEqual(s["t"], 4.2426407, places=6)
        self.assertAlmostEqual(s["ci"][0], 1.037, places=3)
        self.assertAlmostEqual(s["ci"][1], 4.963, places=3)
        e = s["effect"]
        self.assertAlmostEqual(e["d"], 1.897, places=3)                              # 3 / 1.5811
        self.assertAlmostEqual(e["j"], 0.797885, places=6)
        self.assertAlmostEqual(e["g"], 1.514, places=3)                              # 0.797885 x 1.897
        self.assertEqual(e["kind"], "hedges_g_z")
        self.assertFalse(s["zero_spread"])

    def test_paired_interval_of_d_by_the_oracle(self):
        s = stats.paired_summary([12, 13, 11, 14, 15], [10, 10, 10, 10, 10])
        t, df = s["t"], s["df"]
        lo, hi = (x * math.sqrt(5) for x in s["effect"]["d_ci"])                    # back to the noncentrality
        self.assertAlmostEqual(oracle.nct_cdf(t, df, lo), 0.975, places=7)         # the observed t is the 97.5 % point at the lower limit
        self.assertAlmostEqual(oracle.nct_cdf(t, df, hi), 0.025, places=7)
        j = s["effect"]["j"]
        self.assertAlmostEqual(s["effect"]["g_ci"][0], j * s["effect"]["d_ci"][0], places=12)    # the interval of g is the interval of d times J
        self.assertLess(s["effect"]["d_ci"][0], s["effect"]["d"])
        self.assertGreater(s["effect"]["d_ci"][1], s["effect"]["d"])

    def test_paired_with_two_pairs_has_no_g(self):
        s = stats.paired_summary([3, 5], [1, 1])                                      # differences 2 and 4, df 1
        self.assertEqual(s["df"], 1)
        self.assertAlmostEqual(s["ci"][0], 3 - 12.7062047 * math.sqrt(2) / math.sqrt(2), places=5)       # sd sqrt(2), se 1, t(0.975, 1) = 12.706
        self.assertIsNone(s["effect"]["g"])
        self.assertIsNone(s["effect"]["j"])
        self.assertIsNotNone(s["effect"]["d_ci"])                                     # d still has an interval (df = 1 needs the w = 0 guard)
        for key in ("d", "d_ci"):
            self.assertIsNotNone(s["effect"][key])

    def test_paired_zero_spread_and_bad_input(self):
        s = stats.paired_summary([5, 6, 7], [4, 5, 6])                                # every difference is 1
        self.assertTrue(s["zero_spread"])
        self.assertEqual((s["ci"], s["t"], s["effect"]["d"], s["effect"]["g"], s["effect"]["d_ci"]), (None, None, None, None, None))      # no "95 % interval" of width 0
        s = stats.paired_summary([0.1 + 0.2, 0.6 + 0.3, 1.5], [0.1, 0.6, 1.2])         # differences 0.2, 0.3 (up to rounding noise), 0.3: not flat
        self.assertFalse(s["zero_spread"])
        s = stats.paired_summary([0.3, 0.3, 0.3], [0.1 + 0.2, 0.1 + 0.2, 0.1 + 0.2])  # differences 0 up to 1 ulp
        self.assertTrue(s["zero_spread"])
        for a, b in (([1], [2]), ([], []), ([1, 2], [1]), ([1, float("nan")], [1, 2]), ([1, None], [1, 2])):
            with self.assertRaises(StatsError):
                stats.paired_summary(a, b)
        with self.assertRaises(StatsError):
            stats.paired_summary([1, 2], [3, 4], conf=1.0)

    def test_groups_are_pooled_equal_variance_student(self):
        # A = 2, 4, 6 (mean 4, variance 4), B = 1, 3, 5, 7, 9 (mean 5, variance 10).  Pooled: sp^2 = (2 x 4 + 4 x 10) / 6 = 8, se^2 = 8 x (1/3 + 1/5) = 64/15,
        # t = -1 / (8 / sqrt 15) = -0.4841229, df 6, interval -1 -+ 2.4469119 x 2.0655911 = (-6.0543, 4.0543), d = -1 / sqrt 8 = -0.3535534,
        # J(6) = 2 / (sqrt 3 x 1.3293404) = 0.8686267, g = -0.3071059.
        s = stats.group_summary([2, 4, 6], [1, 3, 5, 7, 9])
        self.assertEqual((s["n_a"], s["n_b"], s["df"], s["mean_diff"]), (3, 5, 6, -1.0))
        self.assertAlmostEqual(s["sd_a"], 2.0, places=12)
        self.assertAlmostEqual(s["sd_b"], math.sqrt(10), places=12)
        self.assertAlmostEqual(s["sd_pooled"], math.sqrt(8), places=12)
        self.assertAlmostEqual(s["se"], 8 / math.sqrt(15), places=12)
        self.assertAlmostEqual(s["t"], -math.sqrt(15) / 8, places=12)
        self.assertAlmostEqual(s["ci"][0], -1 - 2.4469119 * 2.0655911, places=4)
        self.assertAlmostEqual(s["ci"][1], -1 + 2.4469119 * 2.0655911, places=4)
        e = s["effect"]
        self.assertAlmostEqual(e["d"], -1 / math.sqrt(8), places=12)
        self.assertAlmostEqual(e["j"], 0.8686267, places=6)
        self.assertAlmostEqual(e["g"], -0.3071059, places=6)
        self.assertEqual(e["kind"], "hedges_g")
        n_eff = 3 * 5 / 8
        lo, hi = (x * math.sqrt(n_eff) for x in e["d_ci"])
        self.assertAlmostEqual(oracle.nct_cdf(s["t"], 6, lo), 0.975, places=7)
        self.assertAlmostEqual(oracle.nct_cdf(s["t"], 6, hi), 0.025, places=7)

    def test_welch_is_a_different_function_from_the_pooled_one(self):
        w = stats.welch_t([1, 2, 3], [4, 5, 6])                                      # equal sizes and variances: Welch df equals the pooled df
        self.assertEqual(w["mean_diff"], -3.0)
        self.assertAlmostEqual(w["se"], 0.8164966, places=6)
        self.assertAlmostEqual(w["t"], -3.6742346, places=6)
        self.assertAlmostEqual(w["df"], 4.0, places=9)
        self.assertAlmostEqual(w["ci"][0], -5.267, places=3)
        self.assertAlmostEqual(w["ci"][1], -0.733, places=3)
        # unequal sizes and variances, df worked out from raw sums: A = 2, 4, 6 (n 3, sum 12, sum of squares 56 -> variance (56 - 144/3) / 2 = 4),
        # B = 1, 3, 5, 7, 9 (n 5, sum 25, squares 165 -> (165 - 625/5) / 4 = 10); v = variance / n = 4/3 and 2;
        # df = (4/3 + 2)^2 / ((4/3)^2 / 2 + 2^2 / 4) = (100/9) / (17/9) = 100/17
        w = stats.welch_t([2, 4, 6], [1, 3, 5, 7, 9])
        self.assertAlmostEqual(w["df"], 100 / 17, places=9)
        self.assertAlmostEqual(w["se"], math.sqrt(10 / 3), places=12)
        self.assertAlmostEqual(w["t"], -1 / math.sqrt(10 / 3), places=12)
        crit = (w["ci"][1] - w["ci"][0]) / 2 / w["se"]
        self.assertAlmostEqual(oracle.t_cdf(crit, 100 / 17), 0.975, places=9)         # the 97.5 % point of t for df 5.88
        self.assertLess(2.4469119, crit)                                              # between the table values for 6 df (2.447) and 5 df (2.571)
        self.assertLess(crit, 2.5705818)
        pooled = stats.group_summary([2, 4, 6], [1, 3, 5, 7, 9])
        self.assertNotAlmostEqual(w["se"], pooled["se"], places=2)                    # 1.826 against 2.066: swapping the two would be noticed
        self.assertNotEqual(w["df"], pooled["df"])

    def test_group_input_checks_and_zero_spread(self):
        for a, b in (([1], [2, 3]), ([1, 2], []), ([1, float("inf")], [1, 2])):
            with self.assertRaises(StatsError):
                stats.group_summary(a, b)
            with self.assertRaises(StatsError):
                stats.welch_t(a, b)
        s = stats.group_summary([5, 5, 5], [3, 3])
        self.assertTrue(s["zero_spread"])
        self.assertEqual((s["ci"], s["t"], s["effect"]["d"]), (None, None, None))
        s = stats.group_summary([5, 5, 5], [3, 4])                                     # one group varies: fine
        self.assertFalse(s["zero_spread"])
        self.assertIsNotNone(s["effect"]["d"])
        w = stats.welch_t([5, 5], [3, 3, 3])
        self.assertEqual((w["se"], w["t"], w["df"], w["ci"]), (None, None, None, None))

    def test_results_hold_only_finite_numbers(self):
        def walk(x):
            if isinstance(x, float):
                self.assertTrue(math.isfinite(x))
            elif isinstance(x, dict):
                for v in x.values():
                    walk(v)
            elif isinstance(x, (list, tuple)):
                for v in x:
                    walk(v)
        walk(stats.paired_summary([1e-9, 2e-9, 4e-9], [0, 0, 0]))
        walk(stats.group_summary([1e300, 2e300, 3e300], [0.0, 1e-300]))
        walk(stats.compare_groups([1e-9, 2e-9], [1.0, 1.5]))


class Noncentral(unittest.TestCase):
    CASES = [(2.0, 4, 1.5), (-1.2, 4, 0.7), (4.2426407, 4, 3.0), (0.5, 1, 0.8), (3.0, 2, 2.0), (2.0, 19, 1.5), (5.0, 19, 4.0), (1.0, 99, 0.5),
             (0.3, 19, -1.0), (40.0, 4, 30.0), (3.0, 1, -2.0), (2.0, 999, 1.0)]

    def test_against_an_independent_integration(self):
        for t, df, delta in self.CASES:
            self.assertAlmostEqual(stats.nct_cdf(t, df, delta), oracle.nct_cdf(t, df, delta), delta=1e-8, msg=(t, df, delta))

    def test_at_zero_noncentrality_it_is_the_central_t(self):
        for df in (1, 2, 4, 19, 99, 999):
            for t in (-12.7, -3.0, -0.5, 0.0, 0.7, 2.5, 6.0, 12.7):
                self.assertAlmostEqual(stats.nct_cdf(t, df, 0.0), stats.t_cdf(t, df), delta=1e-8, msg=(df, t))     # central identity
                self.assertAlmostEqual(stats.nct_cdf(t, df, 0.0), oracle.t_cdf(t, df), delta=1e-8, msg=(df, t))
        # one degree of freedom, far out: 1/2 + atan(300)/pi (the w = 0 end of the integral carries real weight here)
        self.assertAlmostEqual(stats.nct_cdf(300.0, 1, 0.0), oracle.t_cdf_df1(300.0), delta=1e-8)

    def test_at_t_zero_it_does_not_depend_on_the_degrees_of_freedom(self):
        # P(T <= 0) = P(Z + delta <= 0) = Phi(-delta), whatever df is
        for df in (1, 2, 4, 99):
            for delta in (-1.5, 0.0, 0.7, 3.0):
                self.assertAlmostEqual(stats.nct_cdf(0.0, df, delta), 0.5 * math.erfc(delta / math.sqrt(2)), delta=1e-9)

    def test_symmetry_and_monotony(self):
        for t, df, delta in self.CASES:
            if abs(t) > 10:
                continue
            self.assertAlmostEqual(stats.nct_cdf(-t, df, -delta), 1.0 - stats.nct_cdf(t, df, delta), delta=1e-9, msg=(t, df, delta))
        for df in (1, 4, 99):
            values = [stats.nct_cdf(2.0, df, d / 2) for d in range(-6, 12)]
            self.assertTrue(all(x > y for x, y in zip(values, values[1:])), df)           # decreasing in delta
            values = [stats.nct_cdf(t / 2, df, 1.0) for t in range(-6, 12)]
            self.assertTrue(all(x < y for x, y in zip(values, values[1:])), df)           # increasing in t

    def test_no_overflow_at_large_degrees_of_freedom(self):
        for df in (999, 5000, 100000):
            for t, delta in ((0.0, 0.0), (3.0, 3.0), (-2.0, 1.0), (10.0, 8.0)):
                v = stats.nct_cdf(t, df, delta)
                self.assertTrue(0.0 <= v <= 1.0, (df, t, delta, v))
            # for many degrees of freedom T is close to normal with mean delta and spread sqrt(1 + delta^2 / (2 df)) (Abramowitz and Stegun 26.7.10)
            t, delta = 3.0, 3.0
            approx = 0.5 * math.erfc(-((t * (1 - 1 / (4 * df)) - delta) / math.sqrt(1 + t * t / (2 * df))) / math.sqrt(2))
            self.assertAlmostEqual(stats.nct_cdf(t, df, delta), approx, delta=2e-3)
            lo, hi = stats.nct_ci(3.0, df)
            self.assertTrue(math.isfinite(lo) and math.isfinite(hi) and lo < 3.0 < hi)
            self.assertAlmostEqual(hi - lo, 2 * 1.959964 * math.sqrt(1 + 9 / (2 * df)), delta=0.05)   # about 3.92

    def test_monte_carlo_sized_by_its_standard_error(self):
        for t, df, delta, seed in ((2.0, 4, 1.5, 11), (2.2, 19, 2.0, 12)):
            n = 200_000
            share, se = oracle.nct_monte_carlo(t, df, delta, n, seed)
            exact = stats.nct_cdf(t, df, delta)
            self.assertLess(0.2, exact)
            self.assertLess(exact, 0.9)
            self.assertLess(se, 0.0012)                                                  # the simulation is precise enough to mean something
            self.assertLess(abs(share - exact), 5 * se, (df, share, exact, se))          # five standard errors

    def test_the_interval_at_t_zero_is_the_normal_one_for_any_df(self):
        for df in (1, 2, 4, 19, 99):
            lo, hi = stats.nct_ci(0.0, df)
            self.assertAlmostEqual(lo, -1.959964, delta=1e-6)                            # Phi(-delta) = 0.025
            self.assertAlmostEqual(hi, 1.959964, delta=1e-6)

    def test_inversion_round_trip_against_the_oracle(self):
        for t, df in ((4.2426407, 4), (-2.0, 4), (1.0, 1), (2.5, 2), (3.0, 19), (6.0, 19), (2.0, 99), (-0.4841229, 6)):
            for conf in (0.95, 0.90, 0.99):
                lo, hi = stats.nct_ci(t, df, conf)
                self.assertLess(lo, hi)
                self.assertAlmostEqual(oracle.nct_cdf(t, df, lo), (1 + conf) / 2, delta=1e-7, msg=(t, df, conf))
                self.assertAlmostEqual(oracle.nct_cdf(t, df, hi), (1 - conf) / 2, delta=1e-7, msg=(t, df, conf))
                self.assertAlmostEqual(stats.nct_cdf(t, df, lo), (1 + conf) / 2, delta=1e-8)
                self.assertAlmostEqual(stats.nct_cdf(t, df, hi), (1 - conf) / 2, delta=1e-8)

    def test_a_large_t_still_brackets(self):
        for t, df in ((40.0, 4), (-40.0, 4), (25.0, 1), (300.0, 19), (60.0, 99)):
            lo, hi = stats.nct_ci(t, df)
            self.assertLess(lo, hi, (t, df))
            self.assertAlmostEqual(stats.nct_cdf(t, df, lo), 0.975, delta=1e-8, msg=(t, df))
            self.assertAlmostEqual(stats.nct_cdf(t, df, hi), 0.025, delta=1e-8, msg=(t, df))
        lo, hi = stats.nct_ci(40.0, 4)
        self.assertAlmostEqual(oracle.nct_cdf(40.0, 4, lo), 0.975, delta=1e-7)
        self.assertAlmostEqual(oracle.nct_cdf(40.0, 4, hi), 0.025, delta=1e-7)

    def test_a_t_beyond_the_limit_is_refused_at_once(self):
        started = time.perf_counter()
        for t in (1e6, -1e9):
            with self.assertRaises(StatsError):
                stats.nct_ci(t, 4)
        with self.assertRaises(StatsError):
            stats.nct_cdf(1e7, 4, 1.0)
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_one_interval_takes_far_less_than_half_a_second(self):
        for t, df in ((4.2426407, 4), (3.0, 99), (3.0, 999), (3.0, 5000), (40.0, 4), (1.0, 1)):
            started = time.perf_counter()
            stats.nct_ci(t, df)
            self.assertLess(time.perf_counter() - started, 0.5, (t, df))

    def test_bad_input_is_refused(self):
        for args in ((float("nan"), 4, 0.0), (1.0, 4, float("inf")), (1.0, 0.5, 0.0), (1.0, 0, 0.0), (1.0, None, 0.0)):
            with self.assertRaises(StatsError):
                stats.nct_cdf(*args)
        with self.assertRaises(StatsError):
            stats.nct_ci(1.0, 4, conf=0.0)
        with self.assertRaises(StatsError):
            stats.nct_ci(float("nan"), 4)


def separated(rng, n_a, n_b, high_first=True):
    """Two completely separated groups of random floats."""
    high = [rng.uniform(5.0, 6.0) for _ in range(n_a if high_first else n_b)]
    low = [rng.uniform(0.0, 1.0) for _ in range(n_b if high_first else n_a)]
    return (high, low) if high_first else (low, high)


class ExactPermutation(unittest.TestCase):
    SIZES = [(3, 2), (4, 5), (4, 6), (2, 2), (3, 3), (4, 4), (5, 5), (2, 7), (6, 3), (1, 5), (7, 2), (5, 6)]

    def test_floors_by_hand(self):
        # two groups: 2 / C(n_a + n_b, n_a);  pairs: 2 / 2^n.  3 v 2: 2/10; 3 v 3: 2/20; 4 v 4: 2/70; 5 v 5: 2/252; 4 v 5: 2/126; 4 v 6: 2/210
        for (a, b), expected in {(3, 2): 0.2, (3, 3): 0.1, (4, 4): 2 / 70, (5, 5): 2 / 252, (4, 5): 2 / 126, (4, 6): 2 / 210, (2, 2): 1 / 3, (1, 1): 1.0}.items():
            self.assertAlmostEqual(stats.permutation_floor_groups(a, b), expected, places=15, msg=(a, b))
        for n, expected in {0: 1.0, 1: 1.0, 2: 0.5, 3: 0.25, 4: 0.125, 5: 0.0625, 6: 0.03125, 7: 0.015625, 8: 0.0078125}.items():
            self.assertEqual(stats.permutation_floor_pairs(n), expected, n)

    def test_separated_groups_give_exactly_the_floor_whatever_the_sizes(self):
        rng = random.Random(1)
        for n_a, n_b in self.SIZES:
            floor = Fraction(2, math.comb(n_a + n_b, n_a))
            for high_first in (True, False):
                for _ in range(25):                                                   # seeded random floats: the critique found p below the floor in 41 of 200
                    a, b = separated(rng, n_a, n_b, high_first)
                    r = stats.permutation_test_groups(a, b)
                    self.assertTrue(r["feasible"])
                    self.assertEqual(frac_of(r), min(Fraction(1), floor), (n_a, n_b, a, b))
                    self.assertGreaterEqual(r["p"], r["floor"])
                    self.assertAlmostEqual(r["floor"], float(min(Fraction(1), floor)), places=15)
        # by hand: 3 v 2 completely separated, asymmetric: only 1 of the 10 splits is as extreme in the observed direction, so p = 2 x 1/10 = 0.2
        self.assertEqual(stats.permutation_test_groups([10.0, 11.0, 12.0], [1.0, 2.0])["p"], 0.2)
        self.assertEqual(stats.permutation_test_groups([100.0, 101, 102, 103], [1.0, 2, 3, 4, 5])["p_exact"], [1, 63])         # 2 / 126
        self.assertEqual(stats.permutation_test_groups([1.0, 2.0, 3.0], [4.0, 5.0, 6.0])["p"], 0.1)

    def test_groups_equal_the_list_of_every_split(self):
        rng = random.Random(2)
        for n_a, n_b in self.SIZES:
            for mode in range(6):
                if mode < 2:                                                          # overlapping random floats
                    a = [rng.uniform(0, 10) for _ in range(n_a)]
                    b = [rng.uniform(1, 11) for _ in range(n_b)]
                elif mode < 4:                                                        # whole numbers with many ties
                    a = [float(rng.randint(0, 4)) for _ in range(n_a)]
                    b = [float(rng.randint(0, 4)) for _ in range(n_b)]
                elif mode == 4:                                                       # decimals that tie only as decimals: 0.1 + 0.2 and 0.3
                    a = [round(rng.choice([0.1, 0.2, 0.3, 0.4, 0.7]), 1) for _ in range(n_a)]
                    b = [round(rng.choice([0.1, 0.2, 0.3, 0.6]), 1) for _ in range(n_b)]
                else:                                                                 # negatives, mixed sizes
                    a = [rng.gauss(0, 1) * 10 ** rng.randint(-3, 3) for _ in range(n_a)]
                    b = [rng.gauss(0, 1) * 10 ** rng.randint(-3, 3) for _ in range(n_b)]
                r = stats.permutation_test_groups(a, b)
                ge, le, splits, p = oracle.perm_groups(a, b)
                self.assertEqual((r["tail_ge"], r["tail_le"]), (ge, le), (n_a, n_b, mode, a, b))       # ge: mean of A minus mean of B at least the observed
                self.assertEqual(r["splits"], splits)
                self.assertEqual(frac_of(r), p, (n_a, n_b, mode))
                self.assertGreaterEqual(frac_of(r), Fraction(2, splits) if splits > 2 else Fraction(1))

    def test_the_tails_are_about_the_mean_of_a_minus_the_mean_of_b_for_either_group_size(self):
        # A larger than B: 10, 11, 12, 13 against 1, 2. Of the C(6, 4) = 15 splits only the observed one has a difference as large, 14 have a smaller one and
        # (with the observed one) all 15 have one at most as large: tail_ge 1, tail_le 15, p = 2 x 1 / 15
        r = stats.permutation_test_groups([10.0, 11.0, 12.0, 13.0], [1.0, 2.0])
        self.assertEqual((r["tail_ge"], r["tail_le"], r["splits"], r["p_exact"]), (1, 15, 15, [2, 15]))
        r = stats.permutation_test_groups([1.0, 2.0], [10.0, 11.0, 12.0, 13.0])       # the other way round: A is lowest
        self.assertEqual((r["tail_ge"], r["tail_le"], r["splits"], r["p_exact"]), (15, 1, 15, [2, 15]))

    def test_everything_tied_gives_p_one_not_two(self):
        r = stats.permutation_test_groups([1.0, 1.0, 1.0], [1.0, 1.0])
        self.assertEqual((r["p"], r["tail_ge"], r["tail_le"]), (1.0, 10, 10))        # 2 x 10 / 10 would be 2: the min(1, .) is needed
        r = stats.permutation_test_pairs([2.0, 3.0], [2.0, 3.0])
        self.assertEqual((r["p"], r["n_nonzero"], r["splits"]), (1.0, 0, 1))

    def test_pairs_equal_the_list_of_every_sign_pattern(self):
        rng = random.Random(4)
        for n in range(1, 13):
            for mode in range(5):
                b = [rng.uniform(0, 10) for _ in range(n)]
                if mode == 0:                                                         # all differences positive
                    a = [x + rng.uniform(0.01, 3) for x in b]
                elif mode == 1:                                                       # all negative
                    a = [x - rng.uniform(0.01, 3) for x in b]
                elif mode == 2:                                                       # mixed floats
                    a = [x + rng.gauss(0.5, 2) for x in b]
                elif mode == 3:                                                       # whole numbers: ties and zero differences
                    b = [float(rng.randint(0, 5)) for _ in range(n)]
                    a = [float(rng.randint(0, 5)) for _ in range(n)]
                else:                                                                 # decimals
                    b = [round(rng.choice([0.1, 0.2, 0.3]), 1) for _ in range(n)]
                    a = [round(rng.choice([0.1, 0.3, 0.6, 0.9]), 1) for _ in range(n)]
                r = stats.permutation_test_pairs(a, b)
                ge, le, splits, p, nonzero = oracle.perm_pairs(a, b)
                self.assertEqual((r["tail_ge"], r["tail_le"], r["splits"], r["n_nonzero"]), (ge, le, splits, nonzero), (n, mode, a, b))
                self.assertEqual(frac_of(r), p, (n, mode))
                floor = min(Fraction(1), Fraction(2, 2 ** nonzero))
                self.assertGreaterEqual(frac_of(r), floor)
                self.assertAlmostEqual(r["floor"], float(floor), places=15)
                if mode == 0 and n >= 1:
                    self.assertEqual(frac_of(r), floor, (n, a, b))                    # all differences positive: p is the floor itself
                    self.assertGreaterEqual(r["p"], r["floor"])
                if mode == 1:
                    self.assertEqual(frac_of(r), floor)

    def test_zero_differences_lower_the_number_of_nonzero_pairs(self):
        r = stats.permutation_test_pairs([5.0, 6.0, 7.0, 8.0], [4.0, 6.0, 6.0, 8.0])     # differences 1, 0, 1, 0
        self.assertEqual((r["n_nonzero"], r["splits"], r["floor"]), (2, 4, 0.5))
        self.assertEqual(r["p"], 0.5)                                                  # 2 x 1/4
        # differences 0.3, -0.1, -0.2 as decimals (their float differences are off by one rounding step): the observed total is exactly 0 and the 8 sign
        # patterns give 0, 0.4, 0.2, 0.6, -0.6, -0.2, -0.4, 0 -> 5 at least 0, 5 at most 0, p = min(1, 2 x 5 / 8) = 1
        r = stats.permutation_test_pairs([0.4, 0.2, 0.3], [0.1, 0.3, 0.5])
        self.assertEqual((r["n_nonzero"], r["tail_ge"], r["tail_le"], r["splits"], r["p"]), (3, 5, 5, 8, 1.0))
        self.assertEqual(oracle.perm_pairs([0.4, 0.2, 0.3], [0.1, 0.3, 0.5])[:4], (5, 5, 8, 1))

    def test_the_p_shown_is_never_below_the_floor_shown_in_the_results_of_compare(self):
        rng = random.Random(7)
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05):
            for n_a, n_b in ((3, 2), (4, 5), (4, 6), (5, 5), (3, 5), (2, 8), (6, 6)):
                for _ in range(15):
                    a = [rng.gauss(0, 1) for _ in range(n_a)]
                    b = [rng.gauss(rng.choice([0, 3]), 1) for _ in range(n_b)]
                    r = stats.compare_groups(a, b)
                    if r["p"] is not None:
                        self.assertGreaterEqual(r["p"], r["floor"])
                        self.assertLessEqual(r["floor"], 0.05)
                    a, b = separated(rng, n_a, n_b, rng.random() < 0.5)
                    r = stats.compare_groups(a, b)
                    if r["tier"] == "exploratory_p":
                        self.assertEqual(frac_of(r), Fraction(2, math.comb(n_a + n_b, n_a)))
                        self.assertGreaterEqual(r["p"], r["floor"])
            for n in range(1, 13):
                for _ in range(10):
                    b = [rng.uniform(0, 5) for _ in range(n)]
                    r = stats.compare_pairs([x + rng.gauss(1, 1) for x in b], b)
                    if r["p"] is not None:
                        self.assertGreaterEqual(r["p"], r["floor"])
                    r = stats.compare_pairs([x + rng.uniform(0.1, 1) for x in b], b)
                    if r["p"] is not None:
                        self.assertEqual(r["p"], r["floor"])

    def test_forty_walks_whole_number_data_against_a_table_count(self):
        rng = random.Random(40)
        for n_a, n_b in ((20, 20), (12, 28), (28, 12), (5, 35)):
            a = [float(rng.randint(0, 25)) for _ in range(n_a)]
            b = [float(rng.randint(2, 27)) for _ in range(n_b)]
            r = stats.permutation_test_groups(a, b)
            self.assertTrue(r["feasible"])
            ints = [int(x) for x in a + b]
            k, obs = (n_a, sum(int(x) for x in a)) if n_a <= n_b else (n_b, sum(int(x) for x in b))
            ge, le, total = oracle.dp_group_tails(ints, k, obs)
            if n_a > n_b:                                                             # the table counted the sums of group B: a large sum of B is a small difference
                ge, le = le, ge
            self.assertEqual((r["tail_ge"], r["tail_le"], r["splits"]), (ge, le, total), (n_a, n_b))
            self.assertEqual(total, math.comb(40, k))
        for n in (40, 37):
            b = [rng.randint(0, 20) for _ in range(n)]
            a = [x + rng.randint(-6, 12) for x in b]
            r = stats.permutation_test_pairs([float(x) for x in a], [float(x) for x in b])
            diffs = [x - y for x, y in zip(a, b) if x != y]
            ge, le, total = oracle.dp_sign_tails([abs(d) for d in diffs], sum(d for d in diffs if d > 0))
            self.assertEqual((r["tail_ge"], r["tail_le"], r["splits"], r["n_nonzero"]), (ge, le, total, len(diffs)), n)

    def test_forty_walks_of_unrounded_floats_finish_within_the_ceiling(self):
        rng = random.Random(41)
        a, b = [rng.gauss(10, 3) for _ in range(20)], [rng.gauss(10.5, 3) for _ in range(20)]
        started = time.perf_counter()
        r = stats.permutation_test_groups(a, b)
        self.assertTrue(r["feasible"])
        self.assertLess(time.perf_counter() - started, stats.EXACT_TIME_CEILING_S)     # the stated ceiling (10 s); measured about 0.5 s
        self.assertEqual(r["splits"], math.comb(40, 20))
        self.assertGreaterEqual(r["p"], r["floor"])
        pa = [rng.gauss(10, 3) for _ in range(40)]
        pb = [x - rng.gauss(0.5, 3) for x in pa]
        started = time.perf_counter()
        r = stats.permutation_test_pairs(pa, pb)
        self.assertTrue(r["feasible"])
        self.assertLess(time.perf_counter() - started, stats.EXACT_TIME_CEILING_S)
        self.assertEqual(r["splits"], 2 ** 40)

    def test_a_design_too_large_is_not_approximated_and_costs_nothing(self):
        started = time.perf_counter()
        r = stats.permutation_test_groups([float(i) for i in range(32)], [float(i) + 0.5 for i in range(32)])            # 32 v 32: 64 walks
        self.assertEqual((r["feasible"], r["p"], r["p_exact"], r["tail_ge"], r["tail_le"]), (False, None, None, None, None))
        self.assertEqual(r["note"], stats.NOT_FEASIBLE_NOTE)
        self.assertEqual(r["splits"], math.comb(64, 32))
        r = stats.permutation_test_pairs([float(i) for i in range(50)], [0.0] * 50)
        self.assertEqual((r["feasible"], r["p"]), (False, None))
        self.assertLess(time.perf_counter() - started, 0.5)                             # nothing is built before the check
        r = stats.permutation_test_groups([1.0, 2.0, 3.0], [4.0, 5.0], max_work=1)
        self.assertFalse(r["feasible"])
        self.assertTrue(stats.permutation_test_groups([1.0, 2.0, 3.0], [4.0, 5.0], max_work=stats.exact_work_groups(3, 2))["feasible"])
        # a few walks in one group keep the work small even when the other is large
        self.assertTrue(stats.permutation_test_groups([1.0, 2.0, 3.0], [float(i) for i in range(60)])["feasible"])
        self.assertLessEqual(stats.exact_work_groups(20, 20), stats.EXACT_MAX_WORK)
        self.assertLessEqual(stats.exact_work_pairs(40), stats.EXACT_MAX_WORK)
        self.assertGreater(stats.exact_work_pairs(42), stats.EXACT_MAX_WORK)

    def test_input_is_checked(self):
        for a, b in (([1.0, float("nan")], [2.0]), ([1.0], [None]), ([], [1.0])):
            with self.assertRaises(StatsError):
                stats.permutation_test_groups(a, b)
        with self.assertRaises(StatsError):
            stats.permutation_test_pairs([1.0, 2.0], [1.0])
        with self.assertRaises(StatsError):
            stats.permutation_test_pairs([1.0, float("inf")], [1.0, 2.0])
        with self.assertRaises(StatsError):                                            # values too far apart in size to scale to whole numbers
            stats.permutation_test_groups([1e-60, 2e-60], [1e60, 2e60])


class Tiers(unittest.TestCase):
    def test_default_has_no_p_values_at_all(self):
        self.assertEqual(stats.P_FLOOR_MAX, 0.0)
        self.assertEqual(stats.P_FLOOR_RECOMMENDED, 0.01)
        self.assertEqual(stats.P_FLOOR_CEILING, 0.05)
        for n in range(2, 41):
            self.assertEqual(stats.tier_pairs(n), "size_only", n)
        self.assertEqual(stats.tier_groups(20, 20), "size_only")
        self.assertEqual(stats.tier_pairs(1), "values_only")
        self.assertEqual(stats.tier_pairs(0), "values_only")
        self.assertEqual(stats.tier_groups(1, 9), "values_only")
        self.assertEqual(stats.tier_groups(9, 1), "values_only")
        self.assertEqual(stats.tier_groups(0, 0), "values_only")

    def test_boundaries_with_the_recommended_limit(self):
        limit = 0.01
        for n in range(1, 13):                                                         # 7 pairs: floor 0.0156, 8 pairs: 0.0078
            expected = "values_only" if n < 2 else ("size_only" if n <= 7 else "exploratory_p")
            self.assertEqual(stats.tier_pairs(n, p_floor_max=limit), expected, n)
        self.assertEqual(stats.tier_groups(4, 4, limit), "size_only")                  # 2 / 70 = 0.0286
        self.assertEqual(stats.tier_groups(5, 5, limit), "exploratory_p")              # 2 / 252 = 0.0079
        self.assertEqual(stats.tier_groups(3, 8, limit), "size_only")                  # 2 / 165 = 0.0121
        self.assertEqual(stats.tier_groups(3, 9, limit), "exploratory_p")              # 2 / 220 = 0.0091
        self.assertEqual(stats.tier_groups(2, 9, limit), "size_only")                  # 2 / 55
        self.assertEqual(stats.tier_groups(4, 6, limit), "exploratory_p")              # 2 / 210 = 0.0095
        self.assertEqual(stats.tier_groups(6, 4, limit), "exploratory_p")
        self.assertEqual(stats.tier_groups(4, 5, limit), "size_only")                  # 2 / 126 = 0.0159

    def test_the_comparison_with_the_limit_is_exact(self):
        self.assertEqual(stats.tier_pairs(6, p_floor_max=0.03125), "exploratory_p")    # floor exactly equal to the limit
        self.assertEqual(stats.tier_pairs(6, p_floor_max=0.0312), "size_only")
        self.assertEqual(stats.tier_pairs(8, p_floor_max=0.0078125), "exploratory_p")
        self.assertEqual(stats.tier_pairs(8, p_floor_max=0.0078124), "size_only")
        self.assertEqual(stats.tier_pairs(6, p_floor_max=0.05), "exploratory_p")       # 0.03125 <= 0.05
        self.assertEqual(stats.tier_pairs(5, p_floor_max=0.05), "size_only")           # 0.0625 > 0.05
        self.assertEqual(stats.tier_groups(4, 4, 0.05), "exploratory_p")               # 0.0286
        self.assertEqual(stats.tier_groups(3, 4, 0.05), "size_only")                   # 2 / 35 = 0.0571

    def test_pairs_that_are_equal_do_not_count_towards_the_floor(self):
        self.assertEqual(stats.tier_pairs(8, n_nonzero=8, p_floor_max=0.01), "exploratory_p")
        self.assertEqual(stats.tier_pairs(8, n_nonzero=7, p_floor_max=0.01), "size_only")
        self.assertEqual(stats.tier_pairs(8, n_nonzero=0, p_floor_max=0.05), "size_only")
        self.assertEqual(stats.tier_pairs(1, n_nonzero=1, p_floor_max=0.05), "values_only")      # fewer than 2 pairs wins

    def test_one_call_for_either_design(self):
        self.assertEqual(stats.tier(5, 5, 0.01), stats.tier_groups(5, 5, 0.01))
        self.assertEqual(stats.tier(4, 4, 0.01), "size_only")
        self.assertEqual(stats.tier(8, p_floor_max=0.01), "exploratory_p")              # n_b left out: 8 pairs
        self.assertEqual(stats.tier(7, p_floor_max=0.01), "size_only")
        self.assertEqual(stats.tier(8, n_nonzero=7, p_floor_max=0.01), "size_only")
        self.assertEqual(stats.tier(1), "values_only")
        self.assertEqual(stats.tier(5, 1), "values_only")
        self.assertEqual(stats.tier(5, 5), "size_only")                                  # default limit 0
        with self.assertRaises(StatsError):
            stats.tier(8, p_floor_max=0.2)

    def test_a_limit_above_0_05_or_nonsense_is_refused(self):
        for bad in (0.051, 0.06, 0.5, 1, -0.001, float("nan"), float("inf"), True, "0.01", [0.01]):
            with self.assertRaises(StatsError, msg=bad):
                stats.tier_pairs(8, p_floor_max=bad)
            with self.assertRaises(StatsError, msg=bad):
                stats.tier_groups(5, 5, bad)
            with self.assertRaises(StatsError, msg=bad):
                stats.compare_groups([1, 2, 3], [4, 5, 6], p_floor_max=bad)
            with self.assertRaises(StatsError, msg=bad):
                stats.compare_pairs([1, 2, 3], [4, 5, 7], p_floor_max=bad)
        for ok in (0, 0.0, 0.01, 0.05, 0.0078125):
            self.assertIsNotNone(stats.tier_pairs(8, p_floor_max=ok))
        self.assertEqual(stats.effective_p_floor_max(0.05), Fraction(1, 20))
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.06):                            # the module constant is checked on every call too
            with self.assertRaises(StatsError):
                stats.tier_groups(5, 5)
            with self.assertRaises(StatsError):
                stats.compare_pairs([1, 2, 3], [0, 0, 0])
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            self.assertEqual(stats.tier_pairs(8), "exploratory_p")                      # read at call time, not bound at import
            self.assertEqual(stats.tier_pairs(7), "size_only")


class Holm(unittest.TestCase):
    def test_hand_computed(self):
        # sorted 0.01, 0.03, 0.04 times 3, 2, 1 = 0.03, 0.06, 0.04 -> running maximum 0.03, 0.06, 0.06
        self.assertEqual(stats.holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])
        self.assertEqual(stats.holm([0.5]), [0.5])
        self.assertEqual(stats.holm([]), [])
        self.assertEqual(stats.holm([0.4, 0.45]), [0.8, 0.8])
        self.assertEqual(stats.holm([0.6, 0.7]), [1.0, 1.0])                            # at most 1
        # a test without p-value stays None but counts in the family (as p = 1, last): 0.01 x 4, 0.03 x 3, 0.04 x 2 -> 0.04, 0.09, max(0.09, 0.08)
        self.assertEqual(stats.holm([0.01, 0.04, 0.03, None]), [0.04, 0.09, 0.09, None])
        self.assertEqual(stats.holm([0.01, None]), [0.02, None])
        self.assertEqual(stats.holm([0.01, 0.04], m=4), [0.04, 0.12])                   # a family larger than the list
        for bad in (1, True, 2.5):
            with self.assertRaises(StatsError):
                stats.holm([0.01, 0.02, 0.03], m=bad)

    def test_against_the_definition(self):
        rng = random.Random(9)
        for _ in range(200):
            n = rng.randint(1, 8)
            ps = [round(rng.choice([rng.random() * 0.1, rng.random()]), 4) if rng.random() > 0.2 else None for _ in range(n)]
            m = n + rng.choice([0, 0, 3])
            got = stats.holm(ps, m)
            self.assertEqual(got, oracle.holm(ps, m), (ps, m))
            for p, adj in zip(ps, got):
                if p is None:
                    self.assertIsNone(adj)
                else:
                    self.assertGreaterEqual(adj, p)
                    self.assertLessEqual(adj, 1.0)

    def test_holm_adjust_on_results(self):
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05):
            rng = random.Random(10)
            results = [stats.compare_pairs([x + rng.uniform(0.2, 1.0) for x in range(8)], list(range(8))) for _ in range(2)]
            results.append(stats.compare_pairs([1, 2, 3], [0, 0, 0]))                    # size_only: no p, still in the family
            self.assertEqual([r["p"] is None for r in results], [False, False, True])
            adjusted = stats.holm_adjust(results)
            self.assertEqual(len(adjusted), 3)
            self.assertIsNone(adjusted[2]["p_adjusted"])
            self.assertIsNone(results[0]["p_adjusted"])                                  # the input is not changed
            for r in adjusted[:2]:
                self.assertGreaterEqual(r["p_adjusted"], r["p"])
                self.assertGreaterEqual(r["p"], r["floor"])
            self.assertAlmostEqual(adjusted[0]["p_adjusted"], 3 * results[0]["p"], places=12)       # family of 3: smallest p times 3


class Compare(unittest.TestCase):
    def test_default_shows_no_p_and_never_runs_the_permutation(self):
        def boom(*args, **kwargs):
            raise AssertionError("the exact test must not run while p-values are off")
        with mock.patch.object(stats, "permutation_test_groups", boom), mock.patch.object(stats, "permutation_test_pairs", boom):
            r = stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5])
            self.assertEqual((r["tier"], r["p"], r["p_exact"], r["splits"], r["p_floor_max"]), ("size_only", None, None, None, 0.0))
            self.assertAlmostEqual(r["floor"], 2 / 252)
            r = stats.compare_pairs([10, 12, 11, 15, 14, 13, 17, 16], [8, 9, 10, 11, 12, 10, 11, 9])
            self.assertEqual((r["tier"], r["p"]), ("size_only", None))
            self.assertEqual(r["floor"], 2 / 256)
            self.assertIsNotNone(r["difference"]["ci"])                                   # the size and its uncertainty are still there
            self.assertIsNotNone(r["effect"]["g"])

    def test_groups_result_shape_and_numbers(self):
        r = stats.compare_groups([2, 4, 6], [1, 3, 5, 7, 9, None, float("nan")])
        self.assertEqual((r["design"], r["unit"], r["n_a"], r["n_b"], r["left_out_a"], r["left_out_b"]), ("groups", "walk", 3, 5, 0, 2))
        self.assertEqual(r["a"]["mean"], 4.0)
        self.assertEqual(r["b"]["n"], 5)
        self.assertEqual(r["difference"]["value"], -1.0)
        self.assertEqual(r["difference"]["df"], 6)                                      # pooled, not Welch
        self.assertEqual(r["difference"]["label"], "A minus B")
        self.assertEqual(r["tier"], "size_only")
        self.assertAlmostEqual(r["floor"], 2 / 56, places=15)
        self.assertEqual(r["effect"]["kind"], "hedges_g")
        self.assertTrue(r["notes"][0].startswith("No p-value is shown"))
        self.assertIn(stats.VARIANCE_SENTENCE, r["notes"])                               # the variance assumption is stated
        self.assertIn(stats.INTERVALS_STATUS_SENTENCE, r["notes"])
        self.assertEqual(r["flags"], [])

    def test_exploratory_p_with_the_recommended_limit(self):
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            r = stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 4.5])
            self.assertEqual(r["tier"], "exploratory_p")
            self.assertEqual(r["p_exact"], [1, 126])
            self.assertEqual(r["splits"], 252)
            self.assertEqual(r["p"], 2 / 252)
            self.assertTrue(r["notes"][0].startswith("p (exploratory)"))
            r = stats.compare_groups([5, 6, 7, 8], [1, 2, 3, 4])
            self.assertEqual((r["tier"], r["p"]), ("size_only", None))                    # 4 v 4: floor 0.0286
            r = stats.compare_pairs([10, 12, 11, 15, 14, 13, 17, 16], [8, 9, 10, 11, 12, 10, 11, 9])
            self.assertEqual((r["tier"], r["p_exact"], r["splits"], r["floor"]), ("exploratory_p", [1, 128], 256, 2 / 256))
            r = stats.compare_pairs([10, 12, 11, 15, 14, 13, 17, 16], [8, 12, 10, 11, 12, 10, 11, 9])     # one pair equal: 7 nonzero, floor 2/128
            self.assertEqual((r["tier"], r["n_nonzero"], r["p"]), ("size_only", 7, None))
            self.assertIn(stats.TIES_NOTE, r["notes"])

    def test_values_only_gives_values_and_no_intervals(self):
        r = stats.compare_groups([1.0], [2.0, 3.0])
        self.assertEqual(r["tier"], "values_only")
        self.assertIsNone(r["floor"])
        self.assertIsNone(r["difference"]["value"])
        self.assertIsNone(r["difference"]["ci"])
        self.assertIsNone(r["effect"]["d"])
        self.assertEqual(r["a"]["mean"], 1.0)
        self.assertEqual(r["notes"], [stats.VALUES_ONLY_GROUPS_NOTE])
        r = stats.compare_pairs([1.0, None], [2.0, 3.0])
        self.assertEqual((r["tier"], r["n"], r["left_out"]), ("values_only", 1, 1))
        r = stats.compare_pairs([], [])
        self.assertEqual((r["tier"], r["n"]), ("values_only", 0))

    def test_pairs_use_only_walks_with_both_values(self):
        r = stats.compare_pairs([12, 13, 11, 14, 15, None, 3], [10, 10, 10, 10, 10, 4, float("nan")])
        self.assertEqual((r["n"], r["left_out"]), (5, 2))
        self.assertAlmostEqual(r["difference"]["ci"][0], 1.037, places=3)
        self.assertAlmostEqual(r["difference"]["ci"][1], 4.963, places=3)
        self.assertAlmostEqual(r["effect"]["d"], 1.897, places=3)
        self.assertEqual(r["effect"]["kind"], "hedges_g_z")
        with self.assertRaises(StatsError):
            stats.compare_pairs([1, 2, 3], [1, 2])

    def test_more_than_forty_walks_are_refused(self):
        with self.assertRaises(StatsError) as cm:
            stats.compare_groups([float(i) for i in range(21)], [float(i) for i in range(20)])
        self.assertIn("40", str(cm.exception))
        with self.assertRaises(StatsError):
            stats.compare_pairs([float(i) for i in range(41)], [0.0] * 41)
        stats.compare_groups([float(i) for i in range(20)], [float(i) + 0.5 for i in range(20)])           # exactly 40 is fine
        stats.compare_pairs([float(i) for i in range(40)], [0.0] * 40)

    def test_zero_spread_and_extreme_values_are_flagged_not_crashed(self):
        r = stats.compare_groups([5, 5, 5], [3, 3, 3])
        self.assertEqual(r["flags"], ["zero_spread"])
        self.assertIsNone(r["effect"]["d"])
        self.assertEqual((r["difference"]["value"], r["difference"]["ci"]), (2.0, None))              # a difference was measured; an interval of width 0 would claim certainty
        r = stats.compare_groups([100.0, 100.0000001, 100.0000002], [1.0, 1.0000001, 1.0000002])           # spread almost zero: t is astronomically large
        self.assertIn("interval_not_computed", r["flags"])
        self.assertIsNone(r["effect"]["d_ci"])
        self.assertIsNotNone(r["difference"]["ci"])
        r = stats.compare_pairs([3, 5], [1, 1])                                           # 2 pairs: d but no g
        self.assertIsNone(r["effect"]["g"])
        self.assertIn(stats.NO_G_NOTE, r["notes"])

    def test_a_test_too_large_to_count_becomes_size_only_with_a_note(self):
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05), mock.patch.object(stats, "exact_work_groups", return_value=10 ** 12):
            r = stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5])
        self.assertEqual((r["tier"], r["p"], r["p_exact"], r["splits"]), ("size_only", None, None, None))
        self.assertIn("p_not_feasible", r["flags"])
        self.assertIn(stats.NOT_FEASIBLE_NOTE, r["notes"])
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05), mock.patch.object(stats, "exact_work_pairs", return_value=10 ** 12):
            r = stats.compare_pairs(list(range(10, 18)), list(range(8)))
        self.assertEqual((r["tier"], r["p"]), ("size_only", None))
        self.assertIn("p_not_feasible", r["flags"])

    def test_values_that_cannot_be_scaled_to_whole_numbers_only_cost_the_p_value(self):
        a, b = [1e-60, 2e-60, 3e-60, 4e-60, 5e-60], [1e60, 2e60, 3e60, 4e60, 5e60]
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05):
            r = stats.compare_groups(a, b)
            self.assertEqual((r["tier"], r["p"]), ("size_only", None))
            self.assertIn("p_not_feasible", r["flags"])
            r = stats.compare_pairs([k * 1e-60 for k in range(1, 9)], [k * 1e60 for k in range(1, 9)])             # 8 pairs: the floor alone would allow a p
            self.assertEqual((r["tier"], r["p"]), ("size_only", None))
            self.assertIn("p_not_feasible", r["flags"])
        r = stats.compare_pairs(a, b)
        self.assertIsNotNone(r["difference"]["ci"])

    def test_a_spread_too_small_to_square_is_zero_spread_not_a_crash(self):
        s = stats.group_summary([1e-200, 2e-200, 3e-200], [4e-200, 5e-200])
        self.assertTrue(s["zero_spread"])
        s = stats.paired_summary([3e-200, 4e-200, 5e-200], [1e-200, 1e-200, 1e-200])
        self.assertTrue(s["zero_spread"])
        w = stats.welch_t([1e-200, 2e-200, 3e-200], [4e-200, 5e-200])
        self.assertIsNone(w["t"])

    def test_a_test_too_large_to_count_does_not_claim_the_floor_is_too_high(self):
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05), mock.patch.object(stats, "exact_work_groups", return_value=10 ** 12):
            r = stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 4.5])
        self.assertEqual(r["notes"][0], stats.NOT_FEASIBLE_NOTE)
        self.assertNotIn("above the limit", " ".join(r["notes"]))                       # the floor of 5 v 5 IS below the limit; the work is the problem

    def test_a_result_is_json_ready(self):
        import json
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            for r in (stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5]), stats.compare_pairs([1.0], [2.0]), stats.compare_groups([2, 2], [2, 2]),
                      stats.compare_pairs(list(range(10, 18)), list(range(8)))):
                json.dumps(r, allow_nan=False)


class ZeroSpread(unittest.TestCase):
    """'No spread' is three different facts with three true sentences, and in none of them is there a '95 % interval' of width 0 (triage of the Phase 3 review)."""

    def test_two_flat_groups_that_differ_say_so_and_give_no_interval(self):
        r = stats.compare_groups([1, 1, 1], [2, 2, 2])
        self.assertEqual((r["flags"], r["difference"]["value"], r["difference"]["ci"], r["effect"]["d"], r["effect"]["g"]), (["zero_spread"], -1.0, None, None, None))
        self.assertIn(stats.ZERO_SPREAD_GROUPS_SENTENCE, r["notes"])
        self.assertIn(stats.NO_INTERVAL_SPREAD_NOTE, r["notes"])
        self.assertNotIn(stats.ZERO_SPREAD_SENTENCE, r["notes"])                       # "Every walk gave the same value" would be false here: the walks differ by group
        self.assertIn("Within each group", stats.ZERO_SPREAD_GROUPS_SENTENCE)

    def test_all_walks_with_one_value_say_every_walk_gave_the_same_value(self):
        r = stats.compare_groups([4, 4], [4, 4, 4])
        self.assertEqual((r["flags"], r["difference"]["value"], r["difference"]["ci"]), (["zero_spread"], 0.0, None))
        self.assertIn(stats.ZERO_SPREAD_SENTENCE, r["notes"])
        self.assertNotIn(stats.ZERO_SPREAD_GROUPS_SENTENCE, r["notes"])

    def test_pairs_with_one_and_the_same_difference_do_not_claim_that_every_walk_gave_the_same_value(self):
        r = stats.compare_pairs([3, 4, 5, 6], [1, 2, 3, 4])                              # the walks are 3, 4, 5, 6 against 1, 2, 3, 4; every difference is 2
        self.assertEqual((r["flags"], r["difference"]["value"], r["difference"]["ci"], r["effect"]["d"], r["effect"]["g"]), (["zero_spread"], 2.0, None, None, None))
        self.assertIn(stats.ZERO_SPREAD_PAIRS_SENTENCE, r["notes"])
        self.assertIn(stats.NO_INTERVAL_SPREAD_NOTE, r["notes"])
        self.assertNotIn(stats.ZERO_SPREAD_SENTENCE, r["notes"])
        self.assertNotIn(stats.NO_G_NOTE, r["notes"])                                    # there is no g to explain: no spread
        r = stats.compare_pairs([3, 4, 5], [3, 4, 5])                                    # every pair the same in both conditions: the differences are all 0
        self.assertEqual((r["flags"], r["difference"]["value"], r["difference"]["ci"]), (["zero_spread"], 0.0, None))
        self.assertIn(stats.ZERO_SPREAD_PAIRS_SENTENCE, r["notes"])

    def test_a_p_value_beside_no_interval_is_still_the_exact_one(self):
        # 8 pairs, every difference +1: only the all-plus pattern is as extreme as the observed one, 1 of 256 on each side; p = 2 / 256 = 0.0078125 (the floor itself)
        a, b = [k + 1.0 for k in range(8)], [float(k) for k in range(8)]
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            r = stats.compare_pairs(a, b)
        self.assertEqual((r["tier"], r["p_exact"], r["difference"]["ci"], r["flags"]), ("exploratory_p", [1, 128], None, ["zero_spread"]))      # 2 / 256 in lowest terms
        self.assertEqual(r["p_text"], "0.00781")
        self.assertEqual(stats.permutation_test_pairs(a, b)["p_exact"], [1, 128])
        self.assertEqual(oracle.perm_pairs(a, b)[3], Fraction(2, 256))

    def test_a_spread_too_small_to_square_is_not_called_flat(self):
        r = stats.compare_groups([1e-200, 2e-200, 3e-200], [4e-200, 5e-200])
        self.assertEqual((r["flags"], r["difference"]["ci"]), (["zero_spread"], None))
        self.assertIn(stats.SPREAD_TOO_SMALL_NOTE, r["notes"])
        self.assertNotIn(stats.ZERO_SPREAD_GROUPS_SENTENCE, r["notes"])                  # the walks of a group DO differ here
        r = stats.compare_pairs([3e-200, 4e-200, 5e-200], [1e-200] * 3)
        self.assertEqual(r["flags"], ["zero_spread"])
        self.assertIn(stats.SPREAD_TOO_SMALL_NOTE, r["notes"])
        self.assertNotIn(stats.ZERO_SPREAD_PAIRS_SENTENCE, r["notes"])

    def test_the_tolerance_is_1e_minus_12_of_the_largest_value_and_rounding_noise_is_flat(self):
        # 0.1 + 0.2 and 0.3 differ in the last bit (5.55e-17): every difference is 0.3 "up to rounding noise" and the case is flat
        self.assertNotEqual(0.1 + 0.2, 0.3)
        s = stats.paired_summary([0.1 + 0.2, 0.3, 0.3], [0.0, 0.0, 0.0])
        self.assertEqual((s["zero_spread"], s["t"], s["effect"]["d"], s["ci"]), (True, None, None, None))
        r = stats.compare_pairs([0.1 + 0.2, 0.3, 0.3], [0, 0, 0])
        self.assertEqual((r["flags"], r["effect"]["d"], r["difference"]["t"]), (["zero_spread"], None, None))
        g = stats.group_summary([0.1 + 0.2, 0.3], [0.1, 0.1])
        self.assertEqual((g["zero_spread"], g["t"], g["effect"]["d"], g["ci"]), (True, None, None, None))
        r = stats.compare_groups([0.1 + 0.2, 0.3], [0.1, 0.1])
        self.assertEqual((r["flags"], r["effect"]["d"], r["difference"]["t"]), (["zero_spread"], None, None))
        # 1e-13 apart at a size of 1 is below 1e-12 of the largest value: flat. 1e-11 and 1e-10 apart are above it: a real (tiny) spread, with a t that is huge but finite
        self.assertTrue(stats.paired_summary([1.0, 1.0 + 1e-13, 1.0], [0.0, 0.0, 0.0])["zero_spread"])
        self.assertFalse(stats.paired_summary([1.0, 1.0 + 1e-11, 1.0], [0.0, 0.0, 0.0])["zero_spread"])
        self.assertFalse(stats.paired_summary([1.0, 1.0 + 1e-10, 1.0], [0.0, 0.0, 0.0])["zero_spread"])
        self.assertTrue(stats.group_summary([1.0, 1.0 + 1e-13], [3.0, 3.0])["zero_spread"])
        self.assertFalse(stats.group_summary([1.0, 1.0 + 1e-11], [3.0, 3.0])["zero_spread"])
        self.assertFalse(stats.group_summary([1.0, 1.0 + 1e-10], [3.0, 3.0])["zero_spread"])


class SmallDegreesOfFreedom(unittest.TestCase):
    """Hedges' g exists from 2 degrees of freedom (J(2) = 1 / sqrt(pi) = 0.5641896); with 1 degree of freedom there is only d."""

    J2 = 1.0 / math.sqrt(math.pi)

    def test_three_pairs_have_g(self):
        # differences 1, 2, 3: mean 2, sd 1, d_z = 2; df = 2, g = 2 / sqrt(pi) = 1.1283792
        r = stats.compare_pairs([1, 2, 4], [0, 0, 1])
        self.assertEqual(r["difference"]["df"], 2)
        self.assertAlmostEqual(r["effect"]["d"], 2.0, places=12)
        self.assertAlmostEqual(r["effect"]["j"], self.J2, places=12)
        self.assertAlmostEqual(r["effect"]["g"], 1.1283792, places=7)
        self.assertIsNotNone(r["effect"]["g_ci"])
        self.assertNotIn(stats.NO_G_NOTE, r["notes"])

    def test_two_against_two_walks_have_g(self):
        # A = 1, 2 (mean 1.5, var 0.5), B = 3, 5 (mean 4, var 2): pooled variance (0.5 + 2) / 2 = 1.25, d = -2.5 / sqrt(1.25) = -sqrt(5); df = 2, g = -sqrt(5) / sqrt(pi) = -1.2615663
        r = stats.compare_groups([1, 2], [3, 5])
        self.assertEqual(r["difference"]["df"], 2)
        self.assertAlmostEqual(r["effect"]["d"], -math.sqrt(5), places=12)
        self.assertAlmostEqual(r["effect"]["g"], -1.2615663, places=7)
        self.assertIsNotNone(r["effect"]["g_ci"])
        self.assertAlmostEqual(r["effect"]["g_ci"][0] / r["effect"]["d_ci"][0], self.J2, places=12)

    def test_two_pairs_have_d_only(self):
        r = stats.compare_pairs([3, 5], [1, 1])
        self.assertEqual(r["difference"]["df"], 1)
        self.assertIsNone(r["effect"]["g"])
        self.assertIsNotNone(r["effect"]["d"])
        self.assertIn(stats.NO_G_NOTE, r["notes"])


class TextOfNumbers(unittest.TestCase):
    """The p-value, the adjusted p-value and the floor are written by ONE function, so that the p shown is never below the floor shown."""

    def test_plain_decimal_three_significant_digits_never_an_e(self):
        for x, expected in ((0.0625, "0.0625"), (2 / 252, "0.00794"), (0.2, "0.2"), (1.0, "1"), (0.5, "0.5"), (2 / 2 ** 40, "0.00000000000182"),
                            (Fraction(1, 3), "0.333"), (0.05, "0.05"), (0.0078125, "0.00781"), (1 / 3000000, "0.000000333")):
            self.assertEqual(stats.format_p(x), expected)
        for k in range(1, 41):
            self.assertNotIn("e", stats.format_p(2 / 2 ** k).lower(), k)

    def test_rounding_never_reverses_the_order(self):
        rng = random.Random(12)
        values = sorted([rng.random() ** rng.randint(1, 12) for _ in range(5000)] + [2 / 252, 0.0079365, 0.00794, 0.00793, 0.0999, 0.09995, 0.1])
        texts = [Fraction(stats.format_p(v)) for v in values]
        self.assertTrue(all(x <= y for x, y in zip(texts, texts[1:])))
        # why ONE function is needed: four digits for p and three for the floor would show 0.007937 against a floor of 0.00794
        self.assertLess(Fraction(f"{2 / 252:.4g}"), Fraction(stats.format_p(2 / 252)))

    def test_the_text_of_p_is_never_below_the_text_of_the_floor_nor_above_the_adjusted_p(self):
        rng = random.Random(13)
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.05):
            for n_a, n_b in ((4, 4), (5, 5), (4, 6), (3, 9), (6, 7), (10, 10)):
                results = []
                for _ in range(8):
                    a = [rng.gauss(0, 1) for _ in range(n_a)]
                    b = [rng.gauss(rng.choice([0, 0.5, 4]), 1) for _ in range(n_b)]
                    results.append(stats.compare_groups(a, b))
                    a, b = separated(rng, n_a, n_b, rng.random() < 0.5)
                    results.append(stats.compare_groups(a, b))
                for n in (6, 8, 12, 20):
                    base = [rng.uniform(0, 5) for _ in range(n)]
                    results.append(stats.compare_pairs([x + rng.gauss(1, 1) for x in base], base))
                    results.append(stats.compare_pairs([x + rng.uniform(0.1, 1) for x in base], base))
                adjusted = stats.holm_adjust(results)
                self.assertGreater(sum(r["p"] is not None for r in adjusted), 8)              # the loop below really meets p-values
                for r in adjusted:
                    self.assertEqual(r["floor_text"], stats.format_p(r["floor"]))
                    if r["p"] is None:
                        self.assertEqual((r["p_text"], r["p_adjusted"], r["p_adjusted_text"]), (None, None, None))
                        continue
                    self.assertEqual(r["p_text"], stats.format_p(r["p"]))
                    self.assertGreaterEqual(Decimal(r["p_text"]), Decimal(r["floor_text"]), r)
                    self.assertGreaterEqual(Decimal(r["p_adjusted_text"]), Decimal(r["p_text"]), r)
                    self.assertLessEqual(Decimal(r["p_adjusted_text"]), 1)

    def test_texts_are_none_when_there_is_no_number(self):
        r = stats.compare_groups([1.0], [2.0, 3.0])
        self.assertEqual((r["floor_text"], r["p_text"], r["p_adjusted_text"]), (None, None, None))
        r = stats.compare_pairs([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20], [0] * 20)
        self.assertEqual((r["floor_text"], r["p_text"]), ("0.00000191", None))               # 2 / 2 ** 20 = 1.907e-6, p-values off


class IntervalStatusSentence(unittest.TestCase):
    def test_the_sentence_is_in_the_notes_until_a_person_sets_the_flag(self):
        self.assertIs(stats.INTERVALS_CROSS_CHECKED, False)
        for r in (stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5]), stats.compare_pairs([12, 13, 11, 14, 15], [10] * 5)):
            self.assertIn(stats.INTERVALS_STATUS_SENTENCE, r["notes"])
        with mock.patch.object(stats, "INTERVALS_CROSS_CHECKED", True):
            for r in (stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5]), stats.compare_pairs([12, 13, 11, 14, 15], [10] * 5)):
                self.assertNotIn(stats.INTERVALS_STATUS_SENTENCE, r["notes"])


class PseudoReplication(unittest.TestCase):
    """Why the unit is the walk. Walks have their own level and neighbouring minutes are alike (an autoregressive series). There is NO difference between the
    groups. Treating every minute as a separate case gives far too many 'differences'; one number per walk does not."""

    @staticmethod
    def walk(rng, minutes=40, phi=0.8):
        level = rng.gauss(0.0, 1.0)
        x = rng.gauss(0.0, 0.6 / math.sqrt(1 - phi * phi))
        out = []
        for _ in range(minutes):
            x = phi * x + rng.gauss(0.0, 0.6)
            out.append(level + x)
        return out

    def test_pooling_minutes_inflates_false_positives_and_the_walk_level_does_not(self):
        rng = random.Random(20260101)
        trials = 300
        pooled_hits = walk_hits = perm_hits = 0
        for _ in range(trials):
            walks_a = [self.walk(rng) for _ in range(5)]
            walks_b = [self.walk(rng) for _ in range(5)]
            minutes = stats.group_summary([m for w in walks_a for m in w], [m for w in walks_b for m in w])          # 200 v 200 'cases'
            pooled_hits += minutes["ci"][0] > 0 or minutes["ci"][1] < 0                  # the 95 % interval leaves 0: p < 0.05
            means_a, means_b = [sum(w) / len(w) for w in walks_a], [sum(w) / len(w) for w in walks_b]
            per_walk = stats.group_summary(means_a, means_b)                              # 5 v 5 numbers
            walk_hits += per_walk["ci"][0] > 0 or per_walk["ci"][1] < 0
            perm = stats.permutation_test_groups(means_a, means_b)
            self.assertGreaterEqual(perm["p"], 2 / 252)
            perm_hits += perm["p"] < 0.05
        self.assertGreater(pooled_hits / trials, 0.30)                                    # expected about 0.7 (the margin is wide on purpose)
        self.assertLess(walk_hits / trials, 0.12)                                         # expected about 0.05
        self.assertLess(perm_hits / trials, 0.10)                                         # the exact test never exceeds its level
        self.assertGreater(pooled_hits, 4 * walk_hits)


def banned_in(text):
    rules = [name for name, _ in contract.banned_hits(text)]
    if re.search(r"\b(significant(?:ly)?|prov(?:e|es|ed|en|ing)|proof|small|medium|large|tiny|huge|strong|weak|trend(?:s|ing)?|normality|conclusive)\b", text,
                 re.IGNORECASE):
        rules.append("effect-size or certainty word")
    return rules


class Wording(unittest.TestCase):
    def all_sentences(self):
        out = list(stats.ALL_SENTENCES)
        cases = []
        for limit in (None, 0.01, 0.05):
            for a, b in (([1.0], [2.0, 3.0]), ([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5]), ([5, 5, 5], [3, 3, 3]), ([5, 6, 7, 8], [1, 2, 3, 4]),
                         ([100.0, 100.0000001, 100.0000002], [1.0, 1.0000001, 1.0000002])):
                cases.append(stats.compare_groups(a, b, p_floor_max=limit))
            for a, b in (([1.0], [2.0]), ([3, 5], [1, 1]), (list(range(10, 18)), list(range(8))), ([10, 12, 11, 15, 14, 13, 17, 16], [8, 12, 10, 11, 12, 10, 11, 9]),
                         ([5, 6, 7], [4, 5, 6])):
                cases.append(stats.compare_pairs(a, b, p_floor_max=limit))
        with mock.patch.object(stats, "exact_work_groups", return_value=10 ** 12):
            cases.append(stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5], p_floor_max=0.05))
        for case in cases:
            out += case["notes"]
            out.append(case["p_label"])
        for kind in stats.NON_POOLABLE_KINDS:
            try:
                stats.pool(kind, [])
            except stats.NotPoolable as e:
                out.append(str(e))
        for parts in ([], [{"count": 1, "minutes": 1 / 60}]):
            out.append(stats.pool("rate", parts)["note"])
        out.append(stats.pool("count_weighted_mean", [{"value": 1.0, "count": 0}])["note"])
        out.append(stats.pool("coverage_weighted_mean", [{"value": 1.0, "coverage": 0.0, "minutes": 1.0}])["note"])
        for call in (lambda: stats.t_cdf(1, 0), lambda: stats.hedges_j(1), lambda: stats.effective_p_floor_max(0.5), lambda: stats.paired_summary([1], [1]),
                     lambda: stats.group_summary([1], [1]), lambda: stats.permutation_test_groups([], [1.0]), lambda: stats.nct_ci(1e9, 4),
                     lambda: stats.compare_groups(list(range(30)), list(range(30))), lambda: stats.describe([1], expected=-1), lambda: stats.holm([1], m=0),
                     lambda: stats.pool("rate", [{"count": -1, "minutes": 1}]), lambda: stats.pool("nonsense", []), lambda: stats.t_ppf(2, 3)):
            try:
                call()
            except StatsError as e:
                out.append(str(e))
        return [s for s in out if s]

    def test_no_banned_word_in_any_sentence_the_module_makes(self):
        texts = self.all_sentences()
        self.assertGreater(len(texts), 40)
        for text in texts:
            self.assertEqual(banned_in(text), [], text)

    def test_no_sentence_the_module_makes_interprets_the_data_without_a_hedge(self):
        """The hedge rule of tests/contract.py (a sentence with a cue such as 'means' needs a hedge word) holds for every sentence of the module without any
        exemption: the two sentences that say which way the difference runs are definitions, worded without a cue."""
        texts = self.all_sentences()
        self.assertEqual(contract.check_hedged(texts, where="stats"), [])
        self.assertTrue(contract.check_hedged("A positive difference means that group A is higher than group B."))      # the old wording: the check bites
        for text in (stats.PAIRS_MEANING_SENTENCE, stats.GROUPS_MEANING_SENTENCE):
            self.assertFalse(contract.is_interpreting(text), text)
            self.assertIn("A is higher than", text)

    def test_the_lint_bites(self):
        for text in ("This is significant.", "A large effect", "It proves nothing small", "The person felt calm and stress", "normality test passed"):
            self.assertNotEqual(banned_in(text), [], text)
        self.assertEqual(banned_in("smallest p-value, largely fine, the significance level"), [])         # whole words only

    def test_the_standing_sentences_say_what_they_must(self):
        self.assertIn("not cross-checked against R", stats.INTERVALS_STATUS_SENTENCE)
        self.assertIn("GazeWake", stats.INTERVALS_STATUS_SENTENCE)
        self.assertIs(stats.INTERVALS_CROSS_CHECKED, False)
        self.assertIn("not independent", stats.INDEPENDENCE_SENTENCE)
        self.assertIn("Holm", stats.MANY_MEASURES_SENTENCE)
        self.assertIn("pooled", stats.VARIANCE_SENTENCE)
        self.assertEqual(stats.P_LABEL, "p (exploratory)")
        r = stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5])
        self.assertIn("0.00794", " ".join(r["notes"]))                                      # the floor of 5 v 5, 3 digits
        for text in stats.ALL_SENTENCES:
            self.assertTrue(text and text[0].isupper() or text.startswith("p ("), text)


class Purity(unittest.TestCase):
    def test_no_io_no_other_gazewake_module_standard_library_only(self):
        tree = ast.parse((ROOT / "gazewake" / "stats.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, {"open", "print", "input", "exec", "eval", "__import__", "compile"}, node.lineno)
        self.assertEqual(imported - set(sys.stdlib_module_names), set())
        self.assertNotIn("gazewake", imported)
        self.assertEqual(imported, {"math", "bisect", "decimal", "fractions"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
