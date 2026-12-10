"""Tests of the numbers behind "Compare values" (gazewake_qt/study_stats.py) and of the names it takes over from the viewer (study_db.track_names). All
data are made up while the tests run; the expected values are worked out by hand in the comments, or by a slow and simple reference written down here.

    python -I -B -X utf8 tests/test_study_stats.py
"""
from __future__ import annotations

import ast
import calendar
import contextlib
import math
import random
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _folder in (str(ROOT), str(ROOT / "tests")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import study_synthetic as ss  # noqa: E402
import synthetic  # noqa: E402

from gazewake import urbanheat  # noqa: E402
from gazewake_qt import study_db, study_stats, study_table  # noqa: E402
from gazewake_qt.study_model import Column, StudyTable  # noqa: E402
from gazewake_qt.study_stats import PairSummary, Selection  # noqa: E402

D1 = "2031-03-04"
T0 = calendar.timegm((2031, 3, 4, 9, 0, 0, 0, 0, 0))
NAMES = [column.name for column in study_table.COLUMNS]
EVERYONE = Selection(None)
X, Y, Z = "emp_hr_clean", "gps_speed_ms", "emp_steps"
AIR = "atmo_temp_c"
ONE_TO_TEN = list(range(1, 11))
SWAPPED = [2, 1, 4, 3, 6, 5, 8, 7, 10, 9]             # against 1..10 every rank is off by one: 1 - 6 * 10 / (10 * 99) = 31/33
FALLING = ONE_TO_TEN[::-1]
HUMP = [1, 2, 3, 4, 5, 5, 4, 3, 2, 1]                 # the same on both halves: against 1..10 exactly 0


def m(i: int) -> int:
    """The start of minute i of the made-up walk."""
    return T0 + 60 * i


def utc(t: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def rows_of(pid: str, phases=None, at=None, **values) -> list:
    """The rows of one participant, one for each entry of the value lists: row i lies in minute i (or at[i]) and is a walk minute (or phases[i])."""
    count = len(next(iter(values.values())))
    rows = []
    for i in range(count):
        row = dict.fromkeys(NAMES)
        row.update(participant=pid, date=D1, time_utc=utc(m(i if at is None else at[i])), phase="walk" if phases is None else phases[i])
        for name, column in values.items():
            assert len(column) == count, name
            row[name] = column[i]
        rows.append(row)
    return rows


def table_of(*groups) -> StudyTable:
    return StudyTable(columns=list(study_table.COLUMNS), rows=[row for group in groups for row in group])


def both(pid: str, xs, ys) -> list:
    return rows_of(pid, **{X: list(xs), Y: list(ys)})


# ------------------------------------------------------------------------------------------------------------------ a slow and simple reference
def slow_rho(xs, ys):
    """Rank = how many are smaller, plus the middle of the places of the equal ones; then the plain correlation of the ranks."""
    if len(xs) < 10 or len(set(xs)) == 1 or len(set(ys)) == 1:
        return None

    def centred(values):
        return [sum(o < v for o in values) + (sum(o == v for o in values) + 1) / 2 - (len(values) + 1) / 2 for v in values]
    a, b = centred(xs), centred(ys)
    return math.fsum(p * q for p, q in zip(a, b)) / math.sqrt(math.fsum(p * p for p in a) * math.fsum(q * q for q in b))


def slow_pairs(table, x, y, selection, lag):
    """Every row looked up by its participant and minute."""
    found = {(row["participant"], calendar.timegm(time.strptime(row["time_utc"], "%Y-%m-%dT%H:%M:%SZ"))): row for row in table.rows}

    def value(row, name):
        if selection.leave_out_warmup and name.startswith("atmo_") and row["atmo_warmup"] == 1:
            return None
        return row[name]
    out: dict = {}
    for (pid, minute), row in found.items():
        if selection.participants is not None and pid not in selection.participants:
            continue
        here = out.setdefault(pid, [])
        later = found.get((pid, minute + 60 * lag))
        if later is None or (selection.walk_only and (row["phase"], later["phase"]) != ("walk", "walk")):
            continue
        if value(row, x) is not None and value(later, y) is not None:
            here.append((minute, value(row, x), value(later, y)))
    return {pid: sorted(here) for pid, here in out.items()}


def random_table(seed: int, names=(X, Y, Z, AIR, "atmo_pm25"), people: int = 3, minutes: int = 60) -> StudyTable:
    """Small whole numbers (many equal ones), holes, minutes without a row, a warm-up at the start and a few minutes before and after the walk."""
    rnd = random.Random(seed)
    groups = []
    for number in range(1, people + 1):
        rows = []
        for i in range(minutes):
            if rnd.random() < 0.08:
                continue
            values = {name: [None if rnd.random() < 0.2 else rnd.randrange(7) + (i // 9 if name != Z else 0)] for name in names}
            values["atmo_warmup"] = [rnd.choice((1, 0, None)) if i < 25 else 0]
            rows += rows_of(f"P{number:02d}", phases=["pre" if i < 5 else "post" if i >= minutes - 5 else "walk"], at=[i], **values)
        groups.append(rows)
    return table_of(*groups)


# ================================================================================================================== ranks and their correlation
class Ranks(unittest.TestCase):
    def test_ranks_start_at_one_and_equal_values_share_the_average(self):
        self.assertEqual(study_stats.average_ranks([30, 10, 20]), [3.0, 1.0, 2.0])
        # 10 takes place 1, the three 20s the places 2, 3, 4 (average 3), 30 place 5
        self.assertEqual(study_stats.average_ranks([10, 20, 20, 30, 20]), [1.0, 3.0, 3.0, 5.0, 3.0])
        self.assertEqual(study_stats.average_ranks([7, 7, 7]), [2.0, 2.0, 2.0])
        self.assertEqual(study_stats.average_ranks([2, 1, 1.0]), [3.0, 1.5, 1.5])                  # 1 and 1.0 are equal
        self.assertEqual(study_stats.average_ranks([0.0, -0.0, -1.5, 8.25, 8.25]), [2.5, 2.5, 1.0, 4.5, 4.5])
        self.assertEqual(study_stats.average_ranks(v for v in (5,)), [1.0])
        self.assertEqual(study_stats.average_ranks([]), [])

    def test_without_equal_values(self):
        self.assertEqual(study_stats.spearman(ONE_TO_TEN, SWAPPED), 31 / 33)

    def test_the_order_alone_counts(self):
        self.assertEqual(study_stats.spearman(ONE_TO_TEN, [v ** 3 for v in ONE_TO_TEN]), 1.0)
        self.assertEqual(study_stats.spearman(ONE_TO_TEN, [-math.exp(v) for v in ONE_TO_TEN]), -1.0)
        self.assertEqual(study_stats.spearman([100 * v for v in SWAPPED], [v + 0.5 for v in ONE_TO_TEN]), 31 / 33)

    def test_equal_values_on_one_side(self):
        # ranks of x: 1, 2.5, 2.5, 4 .. 10. From the middle 5.5: -4.5 -3 -3 -1.5 -0.5 0.5 1.5 2.5 3.5 4.5, of y: -4.5 -3.5 -2.5 -1.5 -0.5 .. 4.5
        # sum of the products 82, sum of squares of x 82, of y 82.5
        found = study_stats.spearman([1, 2, 2, 3, 4, 5, 6, 7, 8, 9], ONE_TO_TEN)
        self.assertAlmostEqual(found, math.sqrt(82 / 82.5), places=14)

    def test_equal_values_on_both_sides(self):
        # ranks of both: twice 1.5, 3.5, 5.5, 7.5, 9.5, from the middle -4 -2 0 2 4. Sum of the products 64, of the squares 80 on each side
        xs = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
        ys = [2, 1, 1, 3, 2, 4, 3, 5, 5, 4]
        self.assertAlmostEqual(study_stats.spearman(xs, ys), 0.8, places=14)
        self.assertEqual(study_stats.spearman(xs, xs), 1.0)
        self.assertEqual(study_stats.spearman(xs, [-v for v in xs]), -1.0)

    def test_no_relation_is_exactly_zero(self):
        self.assertEqual(study_stats.spearman(ONE_TO_TEN, HUMP), 0.0)

    def test_ten_pairs_are_needed(self):
        self.assertEqual(study_stats.MIN_MINUTES, 10)
        self.assertIsNone(study_stats.spearman(ONE_TO_TEN[:9], ONE_TO_TEN[:9]))
        self.assertIsNone(study_stats.spearman([], []))
        self.assertEqual(study_stats.spearman(ONE_TO_TEN, ONE_TO_TEN), 1.0)

    def test_a_side_that_never_changes_gives_nothing(self):
        self.assertIsNone(study_stats.spearman([5] * 12, list(range(12))))
        self.assertIsNone(study_stats.spearman(list(range(12)), [0.1] * 12))
        self.assertIsNone(study_stats.spearman([1] * 12, [2] * 12))

    def test_sides_of_different_length(self):
        with self.assertRaises(ValueError):
            study_stats.spearman(ONE_TO_TEN, ONE_TO_TEN[:9])
        with self.assertRaises(ValueError):
            study_stats.spearman([1], [])                                                    # also below ten pairs

    def test_what_is_no_finite_number_is_refused_also_below_ten_pairs(self):
        for bad in (None, math.nan, math.inf, -math.inf, "3"):
            for xs in ([bad, 2, 3], [bad] + ONE_TO_TEN[1:]):
                with self.subTest(bad=bad, n=len(xs)):
                    for call in (lambda: study_stats.spearman(xs, ONE_TO_TEN[:len(xs)]), lambda: study_stats.spearman(ONE_TO_TEN[:len(xs)], xs),
                                 lambda: study_stats.average_ranks(xs)):
                        with self.assertRaises(ValueError):
                            call()

    def test_many_made_up_series_against_the_simple_reference(self):
        rnd = random.Random(7)
        for round_ in range(200):
            n = rnd.randrange(10, 60)
            many = rnd.choice((3, 8, 10 ** 6))                                           # many, some or no equal values
            xs = [rnd.randrange(many) / 4 for _ in range(n)]
            ys = [x * rnd.choice((0, 1, -1)) + rnd.randrange(many) for x in xs]
            with self.subTest(round_):
                expected, found = slow_rho(xs, ys), study_stats.spearman(xs, ys)
                if expected is None:
                    self.assertIsNone(found)
                else:
                    self.assertAlmostEqual(found, expected, places=12)
                    self.assertTrue(-1.0 <= found <= 1.0)


# ================================================================================================================== which measurements there are
EXPECTED_VARIABLES = """gps_speed_ms gps_dist_m gps_moving_frac gps_hacc_m emp_hr_bpm emp_hr_clean emp_steps emp_acc_std_g emp_met
    emp_skin_temp_c emp_wear_pct atmo_temp_c atmo_rh_pct atmo_pm1 atmo_pm25 atmo_pm10 atmo_co2_ppm atmo_tvoc_index atmo_pressure_hpa
    ref_tl_c ref_cglo_wm2 ref_so_s ref_ffam_ms neon_pupil_left_mm neon_pupil_right_mm neon_n_blinks neon_n_fixations neon_fixation_mean_ms gps_ele_mean_m
    gps_vacc_max_m gps_course_mean_deg emp_activity_counts emp_eda_scl_us emp_prv_rmssd_ms emp_resp_brpm emp_actigraphy_x emp_actigraphy_y
    emp_actigraphy_z emp_actigraphy_vm emp_acticounts_x emp_acticounts_y emp_acticounts_z atmo_aqs atmo_tvoc_ppm atmo_nox_index ref_rf_pct ref_p_hpa
    ref_ff_ms neon_n_saccades neon_saccade_amplitude_mean_deg neon_saccade_peak_velocity_mean_px_s neon_fixation_azimuth_mean_deg
    neon_fixation_elevation_mean_deg""".split()


class Variables(unittest.TestCase):
    def full_row(self) -> dict:
        return {c.name: "word" if c.kind == "text" else 1 for c in study_table.COLUMNS}

    def test_of_a_table_with_every_value(self):
        table = StudyTable(columns=list(study_table.COLUMNS), rows=[self.full_row()])
        found = study_stats.variables(table)
        self.assertEqual([c.name for c in found], EXPECTED_VARIABLES)
        self.assertEqual(found[0], next(c for c in study_table.COLUMNS if c.name == "gps_speed_ms"))

    def test_the_columns_left_out(self):
        left = {c.name for c in study_table.COLUMNS if c.kind != "text"} - set(EXPECTED_VARIABLES)
        self.assertEqual(left, {"walk_min", "gps_lat", "gps_lon", "gps_n_fix", "gps_cum_dist_m", "emp_min_worn", "atmo_lat", "atmo_lon", "atmo_alt_m",
                                "atmo_pos_err_m", "atmo_battery_pct", "atmo_status_flags", "atmo_f_pm_on", "atmo_f_charging", "atmo_f_recently_charged",
                                "atmo_warmup", "atmo_min_valid", "atmo_motion", "ref_tl_flag", "neon_n_seconds", "neon_n_worn_samples", "neon_n_events"})

    def test_the_two_running_totals_are_not_compared_and_stay_in_the_table(self):
        totals = ("gps_cum_dist_m", "emp_min_worn")
        table = table_of(rows_of("P01", gps_cum_dist_m=[10.0, 20.0], emp_min_worn=[0.0, 1.0], gps_dist_m=[10.0, 10.0]))
        self.assertTrue(set(totals) <= study_stats.LEFT_OUT)
        self.assertEqual([c.name for c in study_stats.variables(table)], ["gps_dist_m"])
        self.assertEqual(study_stats.default_overview(table), [])
        self.assertTrue(set(totals) <= {c.name for c in study_table.COLUMNS}, "the exported table and the study database keep them")
        self.assertEqual(len(study_table.COLUMNS), 90)
        self.assertEqual([study_stats.value_of(table.rows[1], name) for name in totals], [20.0, 1.0])

    def test_one_finite_number_is_needed(self):
        table = table_of(rows_of("P01", **{"emp_hr_clean": [None, None], "emp_steps": [None, 0], "gps_speed_ms": [math.nan, math.inf],
                                            "atmo_temp_c": ["warm", None], "emp_met": [-math.inf, 2.5], "neon_n_blinks": [0, None]}))
        self.assertEqual([c.name for c in study_stats.variables(table)], ["emp_steps", "emp_met", "neon_n_blinks"])

    def test_the_columns_come_from_the_table(self):
        own = [Column("b", "real", "", "B"), Column("a", "int", "", "A"), Column("t", "text", "", "T")]
        table = StudyTable(columns=own, rows=[{"a": 1, "b": 2.0, "t": "x"}])
        self.assertEqual(study_stats.variables(table), own[:2])

    def test_an_empty_table(self):
        self.assertEqual(study_stats.variables(StudyTable()), [])
        self.assertEqual(study_stats.variables(StudyTable(columns=list(study_table.COLUMNS))), [])
        self.assertEqual(study_stats.default_overview(StudyTable(columns=list(study_table.COLUMNS))), [])

    def test_the_first_overview(self):
        self.assertEqual(study_stats.DEFAULT_OVERVIEW, tuple("""emp_hr_clean emp_eda_scl_us emp_skin_temp_c emp_steps gps_speed_ms atmo_temp_c atmo_rh_pct
            atmo_pm25 atmo_co2_ppm ref_tl_c neon_pupil_left_mm neon_n_blinks neon_n_fixations""".split()))
        full = StudyTable(columns=list(study_table.COLUMNS), rows=[self.full_row()])
        self.assertEqual(study_stats.default_overview(full), list(study_stats.DEFAULT_OVERVIEW))
        some = table_of(rows_of("P01", neon_n_blinks=[0], emp_hr_clean=[60.0], emp_hr_bpm=[61.0], atmo_pm25=[None]))
        self.assertEqual(study_stats.default_overview(some), ["emp_hr_clean", "neon_n_blinks"])

    def test_one_value_of_one_row(self):
        row = {"emp_steps": 3, "atmo_temp_c": 21.5, "atmo_warmup": 1, "ref_tl_c": math.nan, "phase": "walk"}
        self.assertEqual(study_stats.value_of(row, "emp_steps"), 3)
        self.assertIs(type(study_stats.value_of(row, "emp_steps")), int)
        self.assertEqual(study_stats.value_of(row, "atmo_temp_c"), 21.5)
        self.assertIsNone(study_stats.value_of(row, "atmo_temp_c", True))
        self.assertEqual(study_stats.value_of(row, "emp_steps", True), 3)
        for name in ("ref_tl_c", "phase", "no_such_column"):
            self.assertIsNone(study_stats.value_of(row, name), name)

    def test_the_minute_of_a_row(self):
        self.assertEqual(study_stats.minute_of({"time_utc": "2031-03-04T09:00:00Z"}), T0)
        self.assertEqual(study_stats.minute_of({"time_utc": "2031-03-04T09:01:59Z"}), T0 + 60)
        for text in (None, "", "soon", "2031-02-30T09:00:00Z", 5):
            self.assertIsNone(study_stats.minute_of({"time_utc": text}), text)
        self.assertIsNone(study_stats.minute_of({}))


# ================================================================================================================== the pairs
class Pairing(unittest.TestCase):
    def six(self) -> StudyTable:
        return table_of(both("P01", range(10, 16), range(20, 26)))

    def minutes(self, found: dict, pid: str = "P01") -> list:
        return [(minute - T0) // 60 for minute, _, _ in found[pid]]

    def test_the_same_minute(self):
        self.assertEqual(study_stats.pairs(self.six(), X, Y, EVERYONE), {"P01": [(m(i), 10 + i, 20 + i) for i in range(6)]})

    def test_the_second_value_later(self):
        self.assertEqual(study_stats.pairs(self.six(), X, Y, EVERYONE, 2),
                         {"P01": [(m(0), 10, 22), (m(1), 11, 23), (m(2), 12, 24), (m(3), 13, 25)]})

    def test_the_second_value_earlier(self):
        self.assertEqual(study_stats.pairs(self.six(), X, Y, EVERYONE, lag_min=-2),
                         {"P01": [(m(2), 12, 20), (m(3), 13, 21), (m(4), 14, 22), (m(5), 15, 23)]})

    def test_a_minute_without_a_row_is_not_stepped_over(self):
        table = table_of(rows_of("P01", at=[0, 1, 3, 4, 5], **{X: [10, 11, 13, 14, 15], Y: [20, 21, 23, 24, 25]}))
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE, 1)["P01"], [(m(0), 10, 21), (m(3), 13, 24), (m(4), 14, 25)])
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE, 2)["P01"], [(m(1), 11, 23), (m(3), 13, 25)])

    def test_both_values_must_be_there(self):
        table = table_of(both("P01", [10, None, 12, 13, 14, 15], [20, 21, 22, None, 24, 25]))
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, EVERYONE)), [0, 2, 4, 5])
        # x of 0 with y of 1, x of 3 with y of 4, x of 4 with y of 5; x of 1 is missing and y of 3 too
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, EVERYONE, 1)), [0, 3, 4])

    def test_zero_is_a_value_and_what_is_no_finite_number_is_none(self):
        table = table_of(both("P01", [0, math.nan, math.inf, "7", 4.5, 5], [0.0, 1, 2, 3, -math.inf, 6]))
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE)["P01"], [(m(0), 0, 0.0), (m(5), 5, 6)])

    def test_never_across_two_people(self):
        table = table_of(rows_of("P01", at=[0, 1], **{X: [1, 2], Y: [3, 4]}), rows_of("P02", at=[2, 3], **{X: [5, 6], Y: [7, 8]}))
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE, 1), {"P01": [(m(0), 1, 4)], "P02": [(m(2), 5, 8)]})
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE, 2), {"P01": [], "P02": []})

    def test_the_people_chosen(self):
        table = table_of(both("P02", [1], [2]), both("P01", [3], [4]), both("P03", [None], [5]))
        found = study_stats.pairs(table, X, Y, EVERYONE)
        self.assertEqual(list(found), ["P02", "P01", "P03"])                                  # the order of the table
        self.assertEqual(found["P03"], [])
        self.assertEqual(study_stats.pairs(table, X, Y, Selection(frozenset({"P01", "P09"}))), {"P01": [(m(0), 3, 4)]})
        self.assertEqual(study_stats.pairs(table, X, Y, Selection(frozenset())), {})

    def test_walk_minutes_only(self):
        phases = ["pre", "pre", "walk", "walk", "walk", "post"]
        table = table_of(rows_of("P01", phases=phases, **{X: list(range(6)), Y: list(range(6))}))
        self.assertTrue(EVERYONE.walk_only)
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, EVERYONE)), [2, 3, 4])
        # 1 with 2 starts before the walk, 4 with 5 ends after it
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, EVERYONE, 1)), [2, 3])
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, EVERYONE, -1)), [3, 4])
        everything = Selection(None, walk_only=False)
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, everything)), [0, 1, 2, 3, 4, 5])
        self.assertEqual(self.minutes(study_stats.pairs(table, X, Y, everything, -1)), [1, 2, 3, 4, 5])

    def test_a_participant_without_a_walk_minute_is_still_named(self):
        table = table_of(rows_of("P01", phases=["pre"], **{X: [1], Y: [1]}))
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE), {"P01": []})

    def warm(self) -> StudyTable:
        return table_of(rows_of("P01", atmo_warmup=[1, 1, 0, None, 0], **{X: [10, 11, 12, 13, 14], AIR: [30, 31, 32, 33, 34], "atmo_pm25": [1, 2, 3, 4, 5]}))

    def test_the_warm_up_stays_unless_it_is_left_out(self):
        self.assertFalse(EVERYONE.leave_out_warmup)
        self.assertEqual(self.minutes(study_stats.pairs(self.warm(), AIR, X, EVERYONE)), [0, 1, 2, 3, 4])

    def test_the_warm_up_takes_the_air_value_from_its_own_minute(self):
        cold = Selection(None, leave_out_warmup=True)
        table = self.warm()
        self.assertEqual(self.minutes(study_stats.pairs(table, AIR, X, cold)), [2, 3, 4])
        self.assertEqual(self.minutes(study_stats.pairs(table, X, "atmo_pm25", cold)), [2, 3, 4])
        self.assertEqual(self.minutes(study_stats.pairs(table, AIR, "atmo_pm25", cold)), [2, 3, 4])
        self.assertEqual(self.minutes(study_stats.pairs(table, X, X, cold)), [0, 1, 2, 3, 4])           # other values of those minutes stay
        # the air value is x: minutes 0 and 1 of x are warm-up; x of 2, 3 with the heart rate one minute later
        self.assertEqual(study_stats.pairs(table, AIR, X, cold, 1)["P01"], [(m(2), 32, 13), (m(3), 33, 14)])
        # the air value is y: x of minute 0 would take y of the warm-up minute 1; x of minute 1 takes y of minute 2
        self.assertEqual(study_stats.pairs(table, X, AIR, cold, 1)["P01"], [(m(1), 11, 32), (m(2), 12, 33), (m(3), 13, 34)])
        self.assertEqual(study_stats.pairs(table, X, AIR, cold, -2)["P01"], [(m(4), 14, 32)])

    def test_rows_in_any_order_twice_or_without_a_time(self):
        rows = rows_of("P01", at=[2, 0, 1, 1], **{X: [12, 10, 11, 99], Y: [22, 20, 21, 99]})
        broken = dict(rows[0], time_utc="later")
        table = table_of(rows, [broken])
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE)["P01"], [(m(0), 10, 20), (m(1), 11, 21), (m(2), 12, 22)])

    def test_the_lag_has_limits(self):
        table = table_of(both("P01", range(40), range(40)))
        self.assertEqual(study_stats.MAX_LAG_MIN, 30)
        self.assertEqual(len(study_stats.pairs(table, X, Y, EVERYONE, 30)["P01"]), 10)
        self.assertEqual(study_stats.pairs(table, X, Y, EVERYONE, -30)["P01"][0], (m(30), 30, 0))
        for lag in (31, -31, 1.5, 1.0, True, "1", None):
            for call in (study_stats.pairs, study_stats.pair_summary):
                with self.subTest(lag=lag, call=call.__name__), self.assertRaises(ValueError):
                    call(table, X, Y, EVERYONE, lag)
            for names in ((X, Y), ()):
                with self.subTest(lag=lag, names=names), self.assertRaises(ValueError):
                    study_stats.overview(table, names, EVERYONE, lag)

    def test_an_empty_table_and_unknown_names(self):
        self.assertEqual(study_stats.pairs(StudyTable(), X, Y, EVERYONE), {})
        self.assertEqual(study_stats.pairs(self.six(), "no_such", Y, EVERYONE), {"P01": []})

    def test_made_up_tables_against_the_simple_reference(self):
        table = random_table(3)
        choices = (EVERYONE, Selection(None, walk_only=False), Selection(frozenset({"P02", "P03"}), leave_out_warmup=True),
                   Selection(None, walk_only=False, leave_out_warmup=True))
        for selection in choices:
            for lag in (-7, -1, 0, 1, 30):
                for x, y in ((X, Y), (AIR, X), (Y, AIR), (AIR, "atmo_pm25")):
                    with self.subTest(selection=selection, lag=lag, x=x, y=y):
                        self.assertEqual(study_stats.pairs(table, x, y, selection, lag), slow_pairs(table, x, y, selection, lag))


# ================================================================================================================== over the people
class Summaries(unittest.TestCase):
    def three(self, *more) -> StudyTable:
        return table_of(both("P01", ONE_TO_TEN, ONE_TO_TEN), both("P02", ONE_TO_TEN, SWAPPED), both("P03", ONE_TO_TEN, FALLING), *more)

    def test_the_median_of_the_people(self):
        found = study_stats.pair_summary(self.three(), X, Y, EVERYONE, 0)
        self.assertEqual(found, PairSummary({"P01": (1.0, 10), "P02": (31 / 33, 10), "P03": (-1.0, 10)}, 31 / 33, 3, 2, 30))

    def test_people_without_a_value_do_not_count(self):
        short = both("P04", ONE_TO_TEN[:9], ONE_TO_TEN[:9])
        flat = both("P05", ONE_TO_TEN, [4] * 10)
        empty = both("P06", [None] * 3, [1, 2, 3])
        found = study_stats.pair_summary(self.three(short, flat, empty), X, Y, EVERYONE, 0)
        self.assertEqual(list(found.per_person), ["P01", "P02", "P03", "P04", "P05", "P06"])
        self.assertEqual([found.per_person[p] for p in ("P04", "P05", "P06")], [(None, 9), (None, 10), (None, 0)])
        self.assertEqual((found.median, found.people, found.same_direction, found.minutes), (31 / 33, 3, 2, 30))

    def test_two_people_have_the_middle_between_them(self):
        found = study_stats.pair_summary(self.three(), X, Y, Selection(frozenset({"P01", "P02"})), 0)
        self.assertAlmostEqual(found.median, 32 / 33, places=14)                              # (1 + 31/33) / 2
        self.assertEqual((found.people, found.same_direction, found.minutes), (2, 2, 20))

    def test_a_negative_median(self):
        table = table_of(both("P01", ONE_TO_TEN, FALLING), both("P02", ONE_TO_TEN, HUMP), both("P03", ONE_TO_TEN, SWAPPED[::-1]))
        found = study_stats.pair_summary(table, X, Y, EVERYONE, 0)
        self.assertEqual((found.median, found.people, found.same_direction), (-31 / 33, 3, 2))

    def test_a_median_of_zero_points_neither_way(self):
        two = table_of(both("P01", ONE_TO_TEN, ONE_TO_TEN), both("P03", ONE_TO_TEN, FALLING))
        found = study_stats.pair_summary(two, X, Y, EVERYONE, 0)
        self.assertEqual((found.median, found.people, found.same_direction), (0.0, 2, 0))
        three = table_of(two.rows, both("P05", ONE_TO_TEN, HUMP))
        found = study_stats.pair_summary(three, X, Y, EVERYONE, 0)
        self.assertEqual(found.per_person["P05"], (0.0, 10))
        self.assertEqual((found.median, found.people, found.same_direction), (0.0, 3, 1))

    def test_nobody_has_a_value(self):
        table = table_of(both("P01", [1, 2], [1, 2]))
        self.assertEqual(study_stats.pair_summary(table, X, Y, EVERYONE, 0), PairSummary({"P01": (None, 2)}, None, 0, 0, 0))
        self.assertEqual(study_stats.pair_summary(table, X, Y, Selection(frozenset()), 0), PairSummary({}, None, 0, 0, 0))
        self.assertEqual(study_stats.pair_summary(StudyTable(), X, Y, EVERYONE, 0), PairSummary({}, None, 0, 0, 0))

    def test_differences_between_people_do_not_look_like_a_relation(self):
        # each of the two goes down: y falls while x rises. The second one has much higher values of both, so all minutes together would go up.
        first_x, first_y = ONE_TO_TEN, FALLING
        second_x, second_y = [v + 100 for v in ONE_TO_TEN], [v + 100 for v in FALLING]
        # all together: ranks of x 1..20, of y 10..1 and 20..11; the differences are 2i - 11 twice, their squares add up to 660
        pooled = study_stats.spearman(first_x + second_x, first_y + second_y)
        self.assertAlmostEqual(pooled, 1 - 6 * 660 / (20 * 399), places=14)                   # 67/133, about +0.50
        self.assertGreater(pooled, 0.5)
        table = table_of(both("P01", first_x, first_y), both("P02", second_x, second_y))
        found = study_stats.pair_summary(table, X, Y, EVERYONE, 0)
        self.assertEqual(found, PairSummary({"P01": (-1.0, 10), "P02": (-1.0, 10)}, -1.0, 2, 2, 20))

    def test_a_relation_that_shows_two_minutes_later(self):
        xs = [5, 1, 9, 3, 7, 2, 8, 4, 10, 6, 12, 11]
        table = table_of(both("P01", xs, [0, 13] + xs[:-2]))                                  # y of minute m + 2 is x of minute m
        self.assertEqual(study_stats.pair_summary(table, X, Y, EVERYONE, 2), PairSummary({"P01": (1.0, 10)}, 1.0, 1, 1, 10))
        self.assertEqual(study_stats.pair_summary(table, Y, X, EVERYONE, -2).median, 1.0)
        for lag in (0, 1, -2):
            self.assertLess(study_stats.pair_summary(table, X, Y, EVERYONE, lag).median, 0.9, lag)
        self.assertEqual(study_stats.pair_summary(table, X, Y, EVERYONE, 3).per_person, {"P01": (None, 9)})

    def test_the_warm_up_changes_the_summary(self):
        xs = list(range(14))
        air = [90, 80, 70, 60] + list(range(4, 14))                                           # the first four minutes read far too warm
        table = table_of(rows_of("P01", atmo_warmup=[1] * 4 + [0] * 10, **{X: xs, AIR: air}))
        self.assertLess(study_stats.pair_summary(table, X, AIR, EVERYONE, 0).median, 0.5)
        cold = Selection(None, leave_out_warmup=True)
        self.assertEqual(study_stats.pair_summary(table, X, AIR, cold, 0).per_person, {"P01": (1.0, 10)})


class Overview(unittest.TestCase):
    def test_every_ordered_pair_without_the_diagonal(self):
        table = random_table(11)
        found = study_stats.overview(table, [X, Y, Z], EVERYONE, 0)
        self.assertEqual(set(found), {(a, b) for a in (X, Y, Z) for b in (X, Y, Z) if a != b})
        for a, b in found:
            self.assertEqual(found[a, b], found[b, a])

    def test_with_a_lag_the_two_halves_differ(self):
        table = random_table(11)
        later = study_stats.overview(table, [X, Y, Z], EVERYONE, 3)
        earlier = study_stats.overview(table, [X, Y, Z], EVERYONE, -3)
        self.assertEqual(len(later), 6)
        self.assertNotEqual(later[X, Y], later[Y, X])
        for a, b in later:
            self.assertEqual(later[a, b], earlier[b, a], (a, b))                              # a before b is b after a

    def test_the_same_as_one_pair_at_a_time_and_as_the_simple_reference(self):
        names = [X, Y, Z, AIR, "atmo_pm25"]
        choices = (EVERYONE, Selection(None, walk_only=False, leave_out_warmup=True), Selection(frozenset({"P01", "P03"}), leave_out_warmup=True))
        compared = 0
        for seed in (1, 2):
            table = random_table(seed, minutes=50 if seed == 1 else 24)                       # the short one has people with too few minutes
            for selection in choices:
                for lag in (0, -3, 4):
                    found = study_stats.overview(table, names, selection, lag)
                    self.assertEqual(len(found), 20)
                    for (a, b), summary in found.items():
                        with self.subTest(seed=seed, selection=selection, lag=lag, a=a, b=b):
                            self.assertEqual(summary, study_stats.pair_summary(table, a, b, selection, lag))
                            slow = slow_pairs(table, a, b, selection, lag)
                            self.assertEqual(list(summary.per_person), list(slow))
                            rhos = []
                            for pid, here in slow.items():
                                rho, n = summary.per_person[pid]
                                expected = slow_rho([v for _, v, _ in here], [v for _, _, v in here])
                                self.assertEqual(n, len(here))
                                if expected is None:
                                    self.assertIsNone(rho)
                                else:
                                    self.assertAlmostEqual(rho, expected, places=12)
                                    rhos.append((rho, n))
                                    compared += 1
                            ordered = sorted(r for r, _ in rhos)
                            if ordered:
                                middle = (ordered[(len(ordered) - 1) // 2] + ordered[len(ordered) // 2]) / 2
                                self.assertAlmostEqual(summary.median, middle, places=12)
                            else:
                                self.assertIsNone(summary.median)
                            self.assertEqual((summary.people, summary.minutes), (len(rhos), sum(n for _, n in rhos)))
        self.assertGreater(compared, 300)

    def test_few_names(self):
        table = random_table(5)
        self.assertEqual(study_stats.overview(table, [], EVERYONE, 0), {})
        self.assertEqual(study_stats.overview(table, [X], EVERYONE, 0), {})
        self.assertEqual(study_stats.overview(table, [X, X], EVERYONE, 2), {})
        self.assertEqual(set(study_stats.overview(table, (n for n in (Y, X, Y)), EVERYONE, 0)), {(X, Y), (Y, X)})

    def test_nobody_and_nothing(self):
        empty = PairSummary({}, None, 0, 0, 0)
        for table, selection in ((StudyTable(), EVERYONE), (random_table(5), Selection(frozenset()))):
            for lag in (0, 1):
                self.assertEqual(study_stats.overview(table, [X, Y], selection, lag), {(X, Y): empty, (Y, X): empty})
        unknown = study_stats.overview(random_table(5), [X, "no_such"], EVERYONE, 0)[X, "no_such"]
        self.assertEqual((unknown.median, unknown.minutes, set(unknown.per_person.values())), (None, 0, {(None, 0)}))

    def speed(self, holes: str) -> list:
        """20 variables, 20 people, 5000 minutes together. "devices": a device misses the same minutes in all its values; "everywhere": each value has
        holes of its own, so no ranking can be used twice."""
        names = list(study_stats.DEFAULT_OVERVIEW) + ["emp_hr_bpm", "emp_met", "gps_dist_m", "atmo_pm10", "atmo_pm1", "ref_rf_pct", "neon_n_saccades"]
        self.assertEqual(len(set(names)), 20)
        rnd = random.Random(20)
        groups = []
        for number in range(1, 21):
            columns = {name: [round(rnd.gauss(50, 9), 1) for _ in range(250)] for name in names}
            for i in range(250):
                gone = {prefix for prefix in ("emp_", "atmo_", "gps_", "neon_", "ref_") if rnd.random() < 0.06}
                for name in names:
                    if (name.split("_")[0] + "_" in gone) if holes == "devices" else rnd.random() < 0.1:
                        columns[name][i] = None
            groups.append(rows_of(f"P{number:02d}", atmo_warmup=[int(i < 30) for i in range(250)], **columns))
        table = table_of(*groups)
        self.assertEqual(len(table.rows), 5000)
        times = []
        for lag, selection in ((0, EVERYONE), (5, Selection(None, leave_out_warmup=True))):
            best = math.inf
            for _ in range(3):                                                                # the best of three: other programs run on the PC too
                began = time.perf_counter()
                found = study_stats.overview(table, names, selection, lag)
                best = min(best, time.perf_counter() - began)
                if best < 1.0:
                    break
            self.assertEqual(len(found), 380)
            self.assertTrue(all(s.people == 20 for s in found.values()))
            times.append((lag, best))
        print(f"\n    overview of 20 values, 20 people, 5000 minutes, holes {holes}: " + ", ".join(f"lag {lag}: {t:.2f} s" for lag, t in times),
              file=sys.stderr)
        return times

    def test_fast_enough_when_a_device_misses_minutes(self):
        for lag, took in self.speed("devices"):
            self.assertLess(took, 5.0, lag)    # a guard against work that grows with the square of the minutes, not a benchmark: the limit is wide on purpose (a busy PC once took 1.1 s against the earlier limit of 1 s)

    def test_fast_enough_when_every_value_has_holes_of_its_own(self):
        for lag, took in self.speed("everywhere"):
            self.assertLess(took, 5.0, lag)    # the same wide limit as above


# ================================================================================================================== the names of the viewer
class Names(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gazewake-stats-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.path = self.tmp / "study.sqlite"

    def made(self) -> StudyTable:
        return table_of(rows_of("P01", emp_hr_clean=[60.0, 61.0], emp_hr_bpm=[None, 61.0], gps_speed_ms=[1.0, None], atmo_pm25=[3.0, 4.0],
                                gps_n_fix=[1, 0], walk_min=[0, 1], gps_lat=[10.5, 10.5], emp_hr_flag=["", "x"], emp_steps=[None, None]),
                        rows_of("P02", emp_steps=[0.0, 3.0], emp_eda_scl_us=[0.5, 0.7]))

    def viewer(self, pid: str, path=None) -> dict:
        return {t.column: (t.label, t.unit) for t in urbanheat.UrbanHeatDb(str(path or self.path)).minute_tracks(pid)}

    def database(self, sql: str) -> Path:
        path = self.tmp / "hand.sqlite"
        path.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as con:
            con.executescript(sql)
        return path

    def test_the_names_of_the_numbers_that_are_there(self):
        study_db.write_database(self.path, self.made(), None, "made-up")
        before = ss.snapshot(self.tmp)
        found = study_db.track_names(self.path)
        self.assertEqual(ss.snapshot(self.tmp), before)                                       # nothing is written, no file beside it
        # columns of everyone, with a number; no text, identifier, time, walk minute or position
        self.assertEqual(found, {"gps_speed_ms": ("Walking speed", "m/s"), "gps_n_fix": ("Seconds with a position", ""), "emp_hr_bpm": ("Heart rate", "bpm"),
                                 "emp_hr_clean": ("Heart rate after screening", "bpm"), "emp_steps": ("Steps", "steps/min"),
                                 "emp_eda_scl_us": ("Skin conductance level", "uS"), "atmo_pm25": ("Fine dust PM2.5", "ug/m3")})
        self.assertEqual(study_db.track_names(str(self.path)), found)

    def test_the_descriptions_of_the_database_count_not_those_of_the_program(self):
        study_db.write_database(self.path, self.made(), {"emp_hr_clean": ("1/min", "Pulse as an older program called it, more words"),
                                                         "atmo_pm25": ("", "1 = a code that explains itself")}, "made-up")
        found = study_db.track_names(self.path)
        self.assertEqual(found["emp_hr_clean"], ("Pulse as an older program called it", "1/min"))
        self.assertEqual(found["atmo_pm25"], ("Pm25", ""))                                    # a code makes a poor name: the column name instead
        for column, entry in self.viewer("P01").items():
            self.assertEqual(found[column], entry, column)

    def test_the_same_as_the_viewer_for_each_participant(self):
        study_db.write_database(self.path, self.made(), None, "made-up")
        found = study_db.track_names(self.path)
        first, second = self.viewer("P01"), self.viewer("P02")
        self.assertEqual(sorted(second), ["emp_eda_scl_us", "emp_steps"])
        self.assertEqual(found, {**first, **second})

    def test_two_columns_that_would_have_one_name(self):
        study_db.write_database(self.path, self.made(), {"emp_hr_bpm": ("bpm", "Heart rate (as sent)"), "emp_hr_clean": ("bpm", "Heart rate (screened)")},
                                "made-up")
        found = study_db.track_names(self.path)
        self.assertEqual((found["emp_hr_bpm"][0], found["emp_hr_clean"][0]), ("Heart rate (as sent)", "Heart rate (screened)"))
        for column, entry in self.viewer("P01").items():
            self.assertEqual(found[column], entry, column)

    def test_every_value_that_can_be_compared_has_a_name(self):
        full = {c.name: "word" if c.kind == "text" else 2 for c in study_table.COLUMNS}
        full.update(participant="P01", time_utc=utc(T0))
        study_db.write_database(self.path, StudyTable(columns=list(study_table.COLUMNS), rows=[full]), None, "made-up")
        found = study_db.track_names(self.path)
        table = study_db.load_table(self.path)
        names = [c.name for c in study_stats.variables(table)]
        self.assertEqual(names, EXPECTED_VARIABLES)
        self.assertLessEqual(set(names), set(found))
        self.assertEqual(found, self.viewer("P01"))
        for prefix in ("emp_", "atmo_", "ref_", "gps_", "neon_"):                             # the screens can tell them apart
            of_device = [name for column, (name, _) in found.items() if column.startswith(prefix)]
            self.assertEqual(len(of_device), len(set(of_device)), prefix)

    def test_an_older_database_and_one_in_log_file_mode(self):
        for wal in (False, True):
            with self.subTest(wal=wal):
                folder = self.tmp / f"older {wal} #%"
                folder.mkdir()
                synthetic.build_urban_heat_db(folder / "urban_heat.sqlite", wal=wal)
                before = ss.snapshot(folder)
                found = study_db.track_names(folder / "urban_heat.sqlite")
                self.assertEqual(ss.snapshot(folder), before)
                expected = self.viewer("P01", folder / "urban_heat.sqlite")
                self.assertGreater(len(expected), 5)
                self.assertEqual(found, expected)

    def test_which_columns_count(self):
        path = self.database("""
            CREATE TABLE analysis_minute (participant, time_utc, GPS_LAT, emp_a, emp_blank, emp_text, emp_blob, emp_inf, emp_empty, emp_mixed, other);
            INSERT INTO analysis_minute VALUES ('P01', '2031-03-04T09:00:00Z', 1, 1.5, '  ', 'walk', x'00', 9e999, NULL, 3, 1);
            INSERT INTO analysis_minute VALUES ('P02', '2031-03-04T09:00:00Z', 2, NULL, 4, '2', 7, NULL, '', 'x', NULL);
            CREATE TABLE data_dictionary (table_name, column_name, unit, description);
            INSERT INTO data_dictionary VALUES ('analysis_minute', 'emp_a', 'u', 'First, more words');
            INSERT INTO data_dictionary VALUES ('analysis_minute', 'emp_a', 'v', 'Second, more words');
            INSERT INTO data_dictionary VALUES ('analysis_minute', 'emp_blank', NULL, x'41');
            INSERT INTO data_dictionary VALUES ('gps_fix', 'other', 'x', 'Of another table');
        """)
        self.assertEqual(study_db.track_names(path), {"emp_a": ("Second", "v"), "emp_blank": ("Blank", ""), "other": ("Other", "")})

    def test_any_problem_gives_nothing(self):
        dictionary = "CREATE TABLE data_dictionary (table_name, column_name, unit, description);"
        minutes = "CREATE TABLE analysis_minute (participant, time_utc, a); INSERT INTO analysis_minute VALUES ('P01', 'x', 1);"
        self.assertEqual(study_db.track_names(self.database(minutes + dictionary)), {"a": ("A", "")})
        wrong = {"no dictionary": minutes, "no minutes": dictionary, "a dictionary without its columns": minutes + "CREATE TABLE data_dictionary (x);",
                 "a view": dictionary + "CREATE VIEW analysis_minute AS SELECT 'P01' AS participant, 1 AS a;",
                 "a view as dictionary": minutes + "CREATE VIEW data_dictionary AS SELECT 1 AS table_name, 2 AS column_name, 3 AS unit, 4 AS description;",
                 "nothing but identifiers": dictionary + "CREATE TABLE analysis_minute (participant, time_utc);"}
        for name, sql in wrong.items():
            with self.subTest(name):
                self.assertEqual(study_db.track_names(self.database(sql)), {})
        text = self.tmp / "text.sqlite"
        text.write_bytes(b"no database " * 100)
        before = ss.snapshot(self.tmp)
        for path in (text, self.tmp / "absent.sqlite", self.tmp, r"\\server\share\x.sqlite", "bad\0name", None):
            with self.subTest(path=path):
                self.assertEqual(study_db.track_names(path), {})
        self.assertEqual(ss.snapshot(self.tmp), before)

    def test_more_rows_than_a_study_can_have(self):
        study_db.write_database(self.path, self.made(), None, "made-up")
        with mock.patch.object(study_db, "MAX_ROWS", 4):
            self.assertTrue(study_db.track_names(self.path))
        with mock.patch.object(study_db, "MAX_ROWS", 3):
            self.assertEqual(study_db.track_names(self.path), {})


# ================================================================================================================== rules of the module
class ModuleRules(unittest.TestCase):
    def test_no_qt_no_network_standard_library_and_gazewake_only(self):
        names, relative = set(), set()
        for node in ast.walk(ast.parse((ROOT / "gazewake_qt" / "study_stats.py").read_bytes())):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level:
                relative.add(node.module)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module.split(".")[0])
        self.assertEqual({n for n in names if n not in sys.stdlib_module_names}, {"gazewake"})
        self.assertFalse(names & {"urllib", "http", "socket", "ssl", "subprocess", "sqlite3"})
        self.assertEqual(relative, {"study_model"})

    def test_plain_small_text_files(self):
        for name in ("gazewake_qt/study_stats.py", "gazewake_qt/study_db.py", "tests/test_study_stats.py"):
            data = (ROOT / name).read_bytes()
            self.assertTrue(data.isascii(), name)
            self.assertNotIn(b"\r", data, name)
            self.assertLess(len(data), 200_000, name)


if __name__ == "__main__":
    unittest.main()
