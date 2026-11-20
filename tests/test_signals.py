"""Tests of the extra signals from CSV files: the parser (gazewake/signals.py), their place in the Session, the signals folder next to a recording
(library.scan) and --signals / --signals-tz on the command line. Every number has its arithmetic in a comment; every file is generated here, made up.
Run:  python -I -B -X utf8 tests/test_signals.py"""
import calendar
import contextlib
import csv
import datetime as dt
import io
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import synthetic  # noqa: E402
from test_alignment import build_world, wristband_csv  # noqa: E402  (only these names: importing the test classes would run them twice)
from test_library import make_zip  # noqa: E402
from gazewake import cli, library, signals, timeutil  # noqa: E402
from gazewake.session import Session  # noqa: E402
from gazewake.signals import SignalError, parse_signals  # noqa: E402

NS = 1_000_000_000
MIN = 60 * NS


def epoch_ns(y, mo, d, h, mi, s, frac_ns=0) -> int:
    """Nanoseconds since 1970 of a UTC date and time, from the calendar module (independent of the code under test)."""
    return calendar.timegm((y, mo, d, h, mi, s)) * NS + frac_ns


T0 = epoch_ns(2026, 8, 6, 9, 6, 40)                  # 2026-08-06 09:06:40 UTC
HAS_ICU = True
try:
    timeutil.utc_offset_s(T0, "Europe/Vienna")
except Exception:                                       # noqa: BLE001 - a PC without the Windows time-zone library
    HAS_ICU = False


def parse(text, tz="UTC", name="data"):
    return parse_signals(text.encode("utf-8") if isinstance(text, str) else text, tz, name=name)


def message(text, tz="UTC", name="data") -> str:
    """The plain sentence with which a file is refused (the test fails when it is accepted)."""
    try:
        parse(text, tz, name)
    except SignalError as e:
        return str(e)
    raise AssertionError("the file was accepted")


# =====================================================================================================================
# time columns
# =====================================================================================================================
class ParseTimes(unittest.TestCase):
    def times(self, header, cells, tz="UTC"):
        rows = "\n".join(f'"{c}",1' for c in cells)                                 # (in quotes: a comma may be part of the time)
        return list(parse(f"{header},x\n{rows}\n", tz)[0].t_ns)

    def test_time_utc_with_z_an_offset_fractions_and_without_a_zone(self):
        # 11:06:40 at +02:00 is 09:06:40 UTC; the fraction is exact to the nanosecond; a column named time_utc without a zone is UTC
        got = self.times("time_utc", ["2026-08-06T09:06:40Z", "2026-08-06T11:06:41.250+02:00", "2026-08-06 09:06:42.123456789", "2026-08-06T04:36:43-04:30",
                                       "2026-08-06T09:06:44,5Z", "2026-08-06t09:06:45z"])
        self.assertEqual(got, [T0, T0 + NS + 250_000_000, T0 + 2 * NS + 123_456_789, T0 + 3 * NS, T0 + 4 * NS + 500_000_000, T0 + 5 * NS])
        self.assertEqual(self.times("TIME_UTC", ["2026-08-06T09:06:40Z"]), [T0])                     # upper case is fine

    def test_timestamp_ns_and_timestamp_in_brackets(self):
        for header in ("timestamp_ns", "timestamp [ns]", "Timestamp  [NS]"):
            with self.subTest(header):
                self.assertEqual(self.times(header, [str(T0), str(T0 + 5)]), [T0, T0 + 5])
        self.assertEqual(self.times("timestamp_ns", ["-5"]), [-5])                                   # before 1970 is a time too
        for bad in ("1.786e18", "1786007200000000000.0", "12ab", "0x10", "١٢٣"):
            self.assertIn("whole number of nanoseconds", message(f"timestamp_ns,x\n{bad},1\n"), bad)

    def test_unix_ms_and_unix_s_with_decimals(self):
        # 1786007200 s = T0 / 1e9 (T0 is a whole second): 1786007200123 ms; 1786007200123.456 ms is exact to the nanosecond (123456 ns of fraction)
        self.assertEqual(T0, 1786007200 * NS)
        self.assertEqual(self.times("unix_ms", ["1786007200123", "1786007200123.456", "1.786007200124e12"]), [T0 + 123_000_000, T0 + 123_456_000, T0 + 124_000_000])
        # 1.7860072015e9 s is 1786007201.5 s: written with an exponent
        self.assertEqual(self.times("unix_s", ["1786007200", "1786007200.5", "1.7860072015e9", "1786007200.000000001"]),
                         [T0, T0 + 1, T0 + 500_000_000, T0 + NS + 500_000_000])
        for header in ("unix_ms", "unix_s"):
            for bad in ("abc", "1,5", "--5", "1e999999", "1e30", "NaN", "Infinity", "9" * 41, "0x5"):
                self.assertTrue(message(f'{header},x\n"{bad}",1\n').startswith("Line 2:"), (header, bad))

    def test_time_local_needs_its_offset(self):
        self.assertEqual(self.times("time_local", ["2026-08-06T11:06:40+02:00", "2026-08-06T09:06:41Z"]), [T0, T0 + NS])
        m = message("time_local,x\n2026-08-06T11:06:40,1\n")
        self.assertTrue(m.startswith("Line 2:") and "UTC offset" in m, m)

    def test_a_naive_time_column_is_read_in_the_given_zone(self):
        self.assertEqual(self.times("time", ["2026-08-06 09:06:40", "2026-08-06T09:06:40.5"], "UTC"), [T0, T0 + 500_000_000])
        self.assertEqual(self.times("time", ["2026-08-06 09:06:40Z", "2026-08-06 11:06:41+02:00"], "Mars/Olympus"), [T0, T0 + NS])      # a zone in the cell needs no time zone setting

    @unittest.skipUnless(HAS_ICU, "no time-zone rules on this PC")
    def test_a_naive_time_column_in_vienna_in_summer_and_winter(self):
        # summer time is UTC+2: 11:06:40 -> 09:06:40 UTC. Winter time is UTC+1: 2026-12-06 10:06:40 -> 09:06:40 UTC
        self.assertEqual(self.times("time", ["2026-08-06 11:06:40", "2026-12-06 10:06:40"], "Europe/Vienna"), [T0, epoch_ns(2026, 12, 6, 9, 6, 40)])
        # the minute before and after the clock change at 01:00 UTC on 2026-10-25 (02:00 CEST -> 03:00 CET ... 03:00 CEST -> 02:00 CET)
        self.assertEqual(self.times("time", ["2026-10-25 01:59:59", "2026-10-25 03:00:00"], "Europe/Vienna"),
                         [epoch_ns(2026, 10, 24, 23, 59, 59), epoch_ns(2026, 10, 25, 2, 0, 0)])
        self.assertEqual(self.times("time", ["2026-03-29 01:59:59", "2026-03-29 03:00:00"], "Europe/Vienna"),
                         [epoch_ns(2026, 3, 29, 0, 59, 59), epoch_ns(2026, 3, 29, 1, 0, 0)])

    @unittest.skipUnless(HAS_ICU, "no time-zone rules on this PC")
    def test_the_hour_that_happens_twice_and_the_hour_that_never_happens_are_refused(self):
        m = message("time,x\n2026-08-06 10:00:00,1\n2026-10-25 02:30:00,1\n", "Europe/Vienna")
        self.assertTrue(m.startswith("Line 3:") and "happens twice" in m and "time_utc" in m and "time_local" in m, m)
        m = message("time,x\n2026-03-29 02:30:00,1\n", "Europe/Vienna")
        self.assertTrue(m.startswith("Line 2:") and "does not exist" in m and "--signals-tz" in m, m)
        self.assertEqual(len(parse("time,x\n2026-10-25 02:30:00,1\n", "UTC")[0].t_ns), 1)             # in UTC there is no such hour
        self.assertIn("is not known", message("time,x\n2026-08-06 10:00:00,1\n", "Mars/Olympus"))

    def test_the_first_name_in_the_list_wins_whatever_the_order_of_the_columns(self):
        # time_utc comes before unix_s and time_local in the list; the other time columns are not signals
        t = parse("unix_s,time_local,time_utc,x\n1,2026-08-06T00:00:00Z,2026-08-06T09:06:40Z,5\n")
        self.assertEqual((list(t[0].t_ns), [x.label for x in t]), ([T0], ["x"]))
        self.assertEqual(list(parse("time,unix_s,x\n2026-08-06 00:00:00,1786007200,5\n")[0].t_ns), [T0])        # unix_s before a naive time

    def test_bad_time_cells_name_the_line(self):
        for cell, part in (("yesterday", "is not a date and time"), ("2026-02-30 10:00:00", "does not exist"), ("2026-08-06 25:00:00", "out of range"),
                           ("2026-08-06 10:61:00", "out of range"), ("2026-08-06T09:06:40+25:00", "not usable"), ("2026-08-06T09:06:40.1234567891Z", "is not a date and time"),
                           ("", "time is empty"), ("0000-01-01 00:00:00", "does not exist"), ("9999-12-31 23:59:59", "outside the years")):
            with self.subTest(cell):
                m = message(f"time_utc,x\n2026-08-06T09:06:40Z,1\n{cell},2\n")
                self.assertTrue(m.startswith("Line 3:") and part in m, m)


# =====================================================================================================================
# columns: units, ids, kinds, empty cells, text
# =====================================================================================================================
class ParseColumns(unittest.TestCase):
    def one(self, header, name="data"):
        t = parse(f"time_utc,{header}\n2026-08-06T09:06:40Z,1\n", name=name)
        return t[0].label, t[0].unit, t[0].id

    def test_units_come_from_a_trailing_bracket_or_parenthesis(self):
        for header, label, unit in (("Heart rate [bpm]", "Heart rate", "bpm"), ("Temp (°C)", "Temp", "°C"), ("Speed (m/s)", "Speed", "m/s"),
                                    ("EDA  (uS)  ", "EDA", "uS"), ("x [a] [b]", "x [a]", "b"), ("plain", "plain", ""), ("Temp (outdoor air)", "Temp (outdoor air)", ""),
                                    ("steps [steps per minute]", "steps", "steps per minute"), ("[bpm]", "column 2", "bpm"), ("(m/s)", "column 2", "m/s")):
            with self.subTest(header):
                got = self.one(header)
                self.assertEqual(got[:2], (label, unit))

    def test_ids_are_lower_case_and_safe_and_name_the_file_and_the_column(self):
        self.assertEqual(self.one("Heart rate [bpm]")[2], "sig_data_heart_rate")
        self.assertEqual(self.one("Temp (°C)")[2], "sig_data_temp")
        self.assertEqual(self.one("A/B:C")[2], "sig_data_a_b_c")
        self.assertEqual(self.one("°°")[2], "sig_data_column2")                                          # nothing usable left: the column number
        self.assertEqual(self.one("x", name="My File-1.2")[2], "sig_my_file-1.2_x")
        self.assertEqual(self.one("x", name="  ")[2], "sig_signals_x")

    def test_duplicate_column_names_get_numbered_ids_and_labels(self):
        t = parse("time_utc,hr,HR,hr\n2026-08-06T09:06:40Z,1,2,3\n")
        self.assertEqual([x.id for x in t], ["sig_data_hr", "sig_data_hr_2", "sig_data_hr_3"])
        self.assertEqual([x.label for x in t], ["hr", "HR (2)", "hr (3)"])
        self.assertEqual([list(x.v) for x in t], [[1.0], [2.0], [3.0]])

    def test_group_description_and_alignment_text(self):
        t = parse("time_utc,Heart rate [bpm]\n2026-08-06T09:06:40Z,1\n", name="wristband")[0]
        self.assertEqual(t.group, "Imported: wristband")
        self.assertEqual(t.align, "imported file; times as given (use Alignment to shift)")
        self.assertEqual(t.description, 'Column "Heart rate [bpm]" of the imported file "wristband".')

    def row_file(self, spacing_s, n=6, jitter=None):
        rows = []
        for i in range(n):
            ns = T0 + round(i * spacing_s * NS) + (jitter[i] if jitter else 0)
            rows.append(f"{ns},{i}")
        return "timestamp_ns,x\n" + "\n".join(rows) + "\n"

    def test_regular_data_spaced_five_seconds_or_more_are_steps_otherwise_lines(self):
        for spacing, kind, dt_ms in ((60, "step", 60000.0), (5, "step", 5000.0), (10, "step", 10000.0), (4.999, "line", None), (1, "line", None), (0.005, "line", None),
                                     (3600, "step", 3600000.0)):
            with self.subTest(spacing=spacing):
                t = parse(self.row_file(spacing))[0]
                self.assertEqual((t.kind, t.dt_ms), (kind, dt_ms))

    def test_a_missing_minute_does_not_make_a_per_minute_file_irregular_but_jitter_and_uneven_data_do(self):
        # gaps of 60, 60, 120, 60 s: every gap is a whole number of the typical 60 s -> still a step track of 60 s
        times = [0, 60, 120, 240, 300]
        t = parse("timestamp_ns,x\n" + "\n".join(f"{T0 + s * NS},{s}" for s in times) + "\n")[0]
        self.assertEqual((t.kind, t.dt_ms), ("step", 60000.0))
        # Round 3 (D8): the tolerance is 2 % of the typical gap, at least 1 s (it was 0.1 %), and a spacing within 1 % of a whole number of seconds is that
        # number. Jitter of +-10 ms makes gaps of 60.01, 59.98, 60.01, 60.01, 59.99 s: regular, and exactly 60 s (it was 60.01 s, which downstream code does not
        # know as 'one value per minute'). Jitter of +-50 ms (gaps 150 ms away from the typical one) and of +-0.3 s (gaps up to 0.9 s away) is regular as well.
        for jitter_ns in (10_000_000, 50_000_000, 300_000_000):
            with self.subTest(jitter_ns=jitter_ns):
                ok = parse(self.row_file(60, jitter=[0, jitter_ns, -jitter_ns, 0, jitter_ns, 0]))[0]
                self.assertEqual((ok.kind, ok.dt_ms), ("step", 60000.0))
        # +-2 s jitter makes gaps up to 4 s away from the typical one (more than 2 % of 60 s = 1.2 s): not regular, a line
        bad = parse(self.row_file(60, jitter=[0, 2_000_000_000, -2_000_000_000, 0, 2_000_000_000, 0]))[0]
        self.assertEqual((bad.kind, bad.dt_ms), ("line", None))
        # gaps 60, 90, 60: 90 is not a whole number of 60
        t = parse("timestamp_ns,x\n" + "\n".join(f"{T0 + s * NS},{s}" for s in (0, 60, 150, 210)) + "\n")[0]
        self.assertEqual(t.kind, "line")
        # one row, and two rows: a single row has no spacing; two rows 60 s apart are a step track
        self.assertEqual(parse(self.row_file(60, n=1))[0].kind, "line")
        self.assertEqual(parse(self.row_file(60, n=2))[0].kind, "step")

    def test_empty_cells_and_the_usual_words_for_no_value_are_missing_values(self):
        t = parse("time_utc,x\n2026-08-06T09:06:40Z,\n2026-08-06T09:06:41Z,nan\n2026-08-06T09:06:42Z,N/A\n2026-08-06T09:06:43Z,null\n2026-08-06T09:06:44Z,-\n"
                  "2026-08-06T09:06:45Z,  \n2026-08-06T09:06:46Z,inf\n2026-08-06T09:06:47Z,-Infinity\n2026-08-06T09:06:48Z,1e999\n2026-08-06T09:06:49Z,7\n")
        self.assertEqual([x for x in t[0].v if x == x], [7.0])                                              # NaN is the only thing that differs from itself
        self.assertEqual(len(t[0].v), 10)

    def test_number_forms(self):
        t = parse("time_utc,x\n" + "\n".join(f"2026-08-06T09:06:{i:02d}Z,{c}" for i, c in enumerate(["5", "-5", "+5", "5.", ".5", "1e3", "1E-3", "-0", "1234567890123456789012"])) + "\n")
        self.assertEqual(list(t[0].v), [5.0, -5.0, 5.0, 5.0, 0.5, 1000.0, 0.001, 0.0, float("1234567890123456789012")])
        huge = parse("time_utc,x\n2026-08-06T09:06:40Z,1e308\n")[0]
        self.assertEqual(huge.v[0], 1e308)

    def test_a_column_with_text_is_skipped_with_a_note_that_names_the_line_not_the_text(self):
        f = parse("time_utc,hr,Wearer name,mixed\n2026-08-06T09:06:40Z,70,secret person,1\n2026-08-06T09:06:41Z,71,secret person,2\n2026-08-06T09:06:42Z,72,x,oops\n")
        self.assertEqual([x.label for x in f], ["hr"])
        self.assertEqual(f.notes, ['The column "Wearer name" holds text, not numbers (for example on line 2), so it is not used.',
                                   'The column "mixed" holds text, not numbers (for example on line 4), so it is not used.'])
        self.assertNotIn("secret", " ".join(f.notes))                                                      # a cell that is not a time is never repeated
        self.assertNotIn("oops", " ".join(f.notes))

    def test_a_column_without_any_number_is_skipped_and_a_file_without_numbers_is_refused(self):
        f = parse("time_utc,empty,hr\n2026-08-06T09:06:40Z,,5\n2026-08-06T09:06:41Z,nan,6\n")
        self.assertEqual(([x.label for x in f], f.notes), (["hr"], ['The column "empty" has no numbers, so it is not used.']))
        m = message("time_utc,a,b\n2026-08-06T09:06:40Z,x,\n2026-08-06T09:06:41Z,y,\n")
        self.assertTrue(m.startswith("The file has no column with numbers.") and '"a" holds text' in m and '"b" has no numbers' in m, m)

    def test_a_trailing_separator_does_not_create_a_column_or_a_note(self):
        f = parse("time_utc,hr,\n2026-08-06T09:06:40Z,5,\n2026-08-06T09:06:41Z,6,\n")
        self.assertEqual(([x.label for x in f], f.notes), (["hr"], []))

    def test_decimal_comma_works_when_the_cells_are_separated_by_semicolons_or_tabs(self):
        for sep in (";", "\t"):
            with self.subTest(repr(sep)):
                f = parse(f"time_utc{sep}hr{sep}b\n2026-08-06T09:06:40Z{sep}36,5{sep}1.5\n2026-08-06T09:06:41Z{sep}37{sep}2,25\n")
                self.assertEqual([list(x.v) for x in f], [[36.5, 37.0], [1.5, 2.25]])
        self.assertIn("holds text", message('time_utc,hr\n2026-08-06T09:06:40Z,"36,5"\n'))                # with commas between the cells it is text, not a number


# =====================================================================================================================
# whole files
# =====================================================================================================================
class ParseFiles(unittest.TestCase):
    GOOD = "time_utc,hr [bpm],eda [uS]\n2026-08-06T09:06:40Z,70,0.5\n2026-08-06T09:07:40Z,71,0.6\n2026-08-06T09:08:40Z,72,0.7\n"

    def values(self, f):
        return [list(x.v) for x in f]

    def test_bom_line_ends_quotes_and_blank_lines(self):
        want = [[70.0, 71.0, 72.0], [0.5, 0.6, 0.7]]
        for name, data in (("LF", self.GOOD), ("CRLF", self.GOOD.replace("\n", "\r\n")), ("CR", self.GOOD.replace("\n", "\r")), ("BOM", "﻿" + self.GOOD),
                           ("BOM and CRLF", "﻿" + self.GOOD.replace("\n", "\r\n")), ("no final newline", self.GOOD.rstrip("\n")),
                           ("blank lines", "\n\n" + self.GOOD.replace("\n", "\n\n") + "\n  \n"), ("quoted", '"time_utc","hr [bpm]","eda [uS]"\n"2026-08-06T09:06:40Z","70","0.5"\n'
                                                                                                          '"2026-08-06T09:07:40Z","71","0.6"\n"2026-08-06T09:08:40Z","72","0.7"\n'),
                           ("spaces", " time_utc , hr [bpm] , eda [uS] \n 2026-08-06T09:06:40Z , 70 , 0.5 \n 2026-08-06T09:07:40Z , 71 , 0.6 \n 2026-08-06T09:08:40Z , 72 , 0.7 \n")):
            with self.subTest(name):
                f = parse(data.encode("utf-8"))
                self.assertEqual((self.values(f), f.rows, f.notes), (want, 3, []))

    def test_a_cell_with_the_separator_or_a_line_break_inside_quotes(self):
        f = parse('time_utc,hr,"note, with comma"\n2026-08-06T09:06:40Z,70,"first\nsecond"\n2026-08-06T09:06:41Z,71,"x"\n')
        self.assertEqual((self.values(f), len(f.t_ns)), ([[70.0, 71.0]], 2))
        m = message('time_utc,hr\n2026-08-06T09:06:40Z,70\n2026-08-06T09:06:41Z,"multi\nline",5\n')
        self.assertTrue(m.startswith("Line 4 has more cells than the header"), m)                       # the record ends on physical line 4

    def test_short_rows_are_filled_up_and_long_rows_with_content_are_refused(self):
        f = parse("time_utc,a,b\n2026-08-06T09:06:40Z,1\n2026-08-06T09:06:41Z,2,3\n2026-08-06T09:06:42Z,4,5,,\n")
        self.assertEqual([[x for x in col] for col in self.values(f)][0], [1.0, 2.0, 4.0])
        self.assertTrue(math.isnan(f[1].v[0]) and f[1].v[1] == 3.0 and f[1].v[2] == 5.0)
        m = message("time_utc,a\n2026-08-06T09:06:40Z,1\n2026-08-06T09:06:41Z,2,oops\n")
        self.assertTrue(m.startswith("Line 3 has more cells than the header (3 instead of 2)"), m)

    def test_rows_out_of_order_are_sorted_with_their_values_and_a_repeated_time_keeps_the_first_row(self):
        f = parse("time_utc,a,b\n2026-08-06T09:08:40Z,3,30\n2026-08-06T09:06:40Z,1,10\n2026-08-06T09:07:40Z,2,20\n")
        self.assertEqual((self.values(f), f.notes), ([[1.0, 2.0, 3.0], [10.0, 20.0, 30.0]], ["The rows of the file were not in time order. GazeWake put them in order."]))
        self.assertEqual(list(f.t_ns), [T0, T0 + MIN, T0 + 2 * MIN])
        f = parse("time_utc,a\n2026-08-06T09:06:40Z,1\n2026-08-06T09:06:40Z,2\n2026-08-06T09:07:40Z,3\n2026-08-06T09:07:40Z,4\n2026-08-06T09:07:40Z,5\n")
        self.assertEqual((self.values(f), f.notes), ([[1.0, 3.0]], ["3 rows had the same time as an earlier row; only the first row of each time was kept."]))
        f = parse("time_utc,a\n2026-08-06T09:07:40Z,3\n2026-08-06T09:06:40Z,1\n2026-08-06T09:07:40Z,9\n")             # both: sorted, and the first 09:07:40 row wins
        self.assertEqual((self.values(f), len(f.notes)), ([[1.0, 3.0]], 2))
        self.assertIn("1 row had the same time", f.notes[1])

    def test_the_same_second_in_two_spellings_is_a_repeated_time(self):
        f = parse("time_utc,a\n2026-08-06T09:06:40Z,1\n2026-08-06T11:06:40+02:00,2\n")
        self.assertEqual((self.values(f), len(f.t_ns)), ([[1.0]], 1))

    def test_all_tracks_of_a_file_share_one_time_array(self):
        f = parse(self.GOOD)
        self.assertIs(f[0].t_ns, f[1].t_ns)
        self.assertIs(f.t_ns, f[0].t_ns)

    def test_a_path_or_bytes_and_the_name_of_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "My Wristband.csv"
            p.write_text(self.GOOD, encoding="utf-8")
            f = parse_signals(p, "UTC")
            self.assertEqual((f.stem, f[0].id), ("My Wristband", "sig_my_wristband_hr"))
            self.assertEqual(parse_signals(str(p), "UTC").stem, "My Wristband")
            self.assertNotIn(d, json.dumps([f.stem, f.notes, [t.id + t.group + t.description for t in f]]))        # no folder anywhere
            self.assertEqual(parse_signals(self.GOOD.encode(), "UTC").stem, "signals")                       # bytes without a name
            self.assertEqual(parse_signals(self.GOOD.encode(), "UTC", name="given").stem, "given")

    def test_a_file_name_that_looks_like_an_identifier_never_reaches_the_tracks(self):
        recording_like = str(uuid.uuid4())                                                                  # made at run time; an id of a recording or wearer
        participant_like = "{:04d}-{}-{}-{:08d}".format(random.Random(1).randint(1000, 9999), 1, 2, 12345678)
        hex_like = "".join(random.Random(2).choice("0123456789abcdef") for _ in range(12))
        for stem in (recording_like, participant_like, hex_like, f"wristband_{recording_like}", "x" * 3 + hex_like):
            with self.subTest(stem[:12]):
                f = parse(self.GOOD, name=stem)
                self.assertEqual(f.stem, "signals")
                text = json.dumps([f.stem, [(t.id, t.group, t.description) for t in f]])
                self.assertNotIn(stem.lower(), text.lower())
        for fine in ("wristband", "wristband_20260806", "P01 hr", "empatica a1"):
            self.assertEqual(signals.display_stem(fine), fine)
        self.assertEqual(signals.display_stem("a\x00b\nc"), "a_b_c")
        self.assertEqual(len(signals.display_stem("w" * 100)), 40)


class ParseErrors(unittest.TestCase):
    def test_empty_and_header_only_and_nothing_to_use(self):
        self.assertEqual(message(""), "The file is empty.")
        self.assertEqual(message("  \r\n\r\n \n"), "The file is empty.")
        self.assertEqual(message("﻿"), "The file is empty.")
        self.assertEqual(message("time_utc,a\n"), "The file has a header row but no rows with data.")
        self.assertEqual(message("time_utc,a\n\n  \n"), "The file has a header row but no rows with data.")
        self.assertIn("No time column", message("a,b\n1,2\n"))
        self.assertIn("time_utc, timestamp_ns, unix_ms, unix_s, time_local or time", message("a,b\n1,2\n"))
        self.assertIn("needs a column with the time and at least one column with numbers", message("time_utc\n2026-08-06T09:06:40Z\n"))
        self.assertIn("no column with numbers", message("time_utc,a\n2026-08-06T09:06:40Z,\n"))
        self.assertIn("no column with numbers", message("time_utc\n2026-08-06T09:06:40Z\n".replace("\n", ",\n")))

    def test_not_a_csv_file(self):
        rnd = random.Random(7)
        self.assertIn("binary", message(bytes(rnd.randrange(256) for _ in range(500)) + b"\0"))
        self.assertIn("binary", message(b"time_utc,a\n2026-08-06T09:06:40Z,5\x00\n"))                      # a NUL anywhere (the csv module would let it pass)
        self.assertIn("binary", message(b"PK\x03\x04\x14\x00\x00\x00 a zip file starts like this"))
        self.assertIn("UTF-16", message("time_utc,a\n2026-08-06T09:06:40Z,5\n".encode("utf-16")))                 # Excel's 'Unicode text': named, with what to do
        self.assertIn("UTF-16", message("time_utc,a\n2026-08-06T09:06:40Z,5\n".encode("utf-16-be").join([b"\xfe\xff", b""])))
        self.assertIn("not UTF-8 text", message(b"time_utc,a\n2026-08-06T09:06:40Z,5\n# caf\xe9\n"))
        self.assertIn("needs a column with the time", message("just one line of words\nand another\n"))

    def test_a_cell_far_larger_than_any_value_is_not_readable_csv(self):
        m = message('time_utc,a\n2026-08-06T09:06:40Z,"' + "x" * 200_000 + '"\n')
        self.assertTrue(m.startswith("Line 2:") and "not a readable CSV file" in m, m)

    def test_the_limits_are_module_constants_and_say_so_plainly(self):
        rows = "".join(f"2026-08-06T09:06:{i:02d}Z,{i}\n" for i in range(6))
        with mock.patch.object(signals, "MAX_ROWS", 5):
            self.assertEqual(len(parse("time_utc,a\n" + rows[:rows.index("2026-08-06T09:06:05Z")])[0].v), 5)                 # exactly the limit is fine
            m = message("time_utc,a\n" + rows)
        self.assertEqual(m, "The file has more than 5 rows. Cut it into the part you need.")
        with mock.patch.object(signals, "MAX_NUMERIC_COLUMNS", 3):
            self.assertEqual(len(parse("time_utc,a,b,c\n2026-08-06T09:06:40Z,1,2,3\n")), 3)
            m = message("time_utc,a,b,c,d\n2026-08-06T09:06:40Z,1,2,3,4\n")
        self.assertEqual(m, "The file has 4 columns with numbers; GazeWake reads at most 3. Remove the columns you do not need and try again.")
        with mock.patch.object(signals, "MAX_BYTES", 60):
            self.assertEqual(len(parse("time_utc,a\n2026-08-06T09:06:40Z,1\n")), 1)                                         # 34 bytes
            self.assertIn("larger than", message("time_utc,a\n" + "2026-08-06T09:06:40Z,1\n" * 3))                          # 82 bytes
        self.assertEqual((signals.MAX_BYTES, signals.MAX_ROWS, signals.MAX_NUMERIC_COLUMNS), (50 * 1024 * 1024, 2_000_000, 60))     # what the specification says

    def test_a_file_that_is_not_there_or_not_a_file_or_on_a_network(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SignalError) as cm:
                parse_signals(Path(d) / "nope.csv", "UTC")
            self.assertEqual(str(cm.exception), "The file was not found. Check that it has not been moved or deleted.")
            with self.assertRaises(SignalError) as cm:
                parse_signals(Path(d), "UTC")                                                                              # a folder
            self.assertIn("could not be opened", str(cm.exception))
            self.assertNotIn(d, str(cm.exception))
        for path in ("\\\\server\\share\\data.csv", "//server/share/data.csv"):
            with mock.patch("builtins.open", side_effect=AssertionError("the network must not be touched")):
                with self.assertRaises(SignalError) as cm:
                    parse_signals(path, "UTC")
            self.assertIn("on a network", str(cm.exception))
        with self.assertRaises(SignalError):
            parse_signals(12345, "UTC")

    def test_only_the_given_file_is_ever_opened(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.csv"
            p.write_text("time_utc,a\n2026-08-06T09:06:40Z,1\n", encoding="utf-8")
            (Path(d) / "other.csv").write_text("time_utc,b\n2026-08-06T09:06:40Z,2\n", encoding="utf-8")
            opened = []
            real_open = open

            def spy(file, *a, **k):
                opened.append(os.fspath(file))
                return real_open(file, *a, **k)
            with mock.patch("builtins.open", spy), mock.patch.object(os, "listdir", side_effect=AssertionError("no folder listing")), \
                    mock.patch.object(os, "scandir", side_effect=AssertionError("no folder listing")):
                parse_signals(p, "UTC")
            self.assertEqual(opened, [str(p)])


class Fuzz(unittest.TestCase):
    """Nothing but SignalError may come out of the parser, whatever the bytes are: the same seeds on every run."""
    BASE = (b"time_utc,Heart rate [bpm],note,unix_s\r\n2026-08-06T09:06:40Z,70,hello,5\r\n2026-08-06T09:07:40Z,71.5,\"a,b\",6\r\n"
            b"2026-08-06T09:08:40+02:00,,x,\r\n")

    def cases(self):
        rnd = random.Random(20260806)
        for _ in range(250):
            yield bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 300)))
        for _ in range(450):
            data = bytearray(self.BASE)
            for _ in range(rnd.randrange(1, 6)):
                op = rnd.randrange(4)
                at = rnd.randrange(len(data) + 1)
                if op == 0 and data:
                    del data[at % len(data)]
                elif op == 1:
                    data.insert(at, rnd.randrange(256))
                elif op == 2 and data:
                    data[at % len(data)] = rnd.choice(b'",;\t\r\n0-eE.:TZ+ ')
                else:
                    data = data[:at]
            yield bytes(data)
        for header in ("time", "time_utc", "time_local", "timestamp_ns", "unix_ms", "unix_s"):          # every kind of time column against hostile cells
            for cell in ("", "-", "e", "1e", ".", "+", "2026-13-45T99:99:99Z", "9" * 30, "1e-400", "-0", "Z", "T", "2026", "2026-08-06T", "1,2,3", "﻿", "٣", "1" * 400):
                yield f"{header},x\n{cell},1\n".encode("utf-8")

    def test_nothing_but_signal_error_comes_out(self):
        n = 0
        for data in self.cases():
            n += 1
            for tz in ("UTC", "Europe/Vienna"):
                try:
                    signals._parse(data, tz, "fuzz")                                                       # the parser itself, without the catch-all of parse_signals
                except SignalError:
                    pass
                except Exception as e:                                                                     # noqa: BLE001
                    self.fail(f"{type(e).__name__}: {e} for {data[:80]!r}")
                try:
                    parse_signals(data, tz, name="fuzz")
                except SignalError:
                    pass
        self.assertGreater(n, 700)

    def test_a_failure_the_parser_did_not_foresee_still_ends_as_a_plain_signal_error(self):
        with mock.patch.object(signals, "_parse", side_effect=IndexError("internal detail")):
            with self.assertRaises(SignalError) as cm:
                parse_signals(b"x", "UTC")
        self.assertNotIn("internal", str(cm.exception))
        with mock.patch.object(signals, "_parse", side_effect=MemoryError()):
            with self.assertRaisesRegex(SignalError, "too big"):
                parse_signals(b"x", "UTC")


class BigFiles(unittest.TestCase):
    def make(self, n, header="time_utc", fmt="{:%Y-%m-%dT%H:%M:%SZ}"):
        t0 = dt.datetime(2026, 8, 6, 9, 0, 0)
        lines = [f"{header},a,b,c"]
        for i in range(n):
            lines.append(f"{fmt.format(t0 + dt.timedelta(seconds=i))},{i * 0.5},{i % 7},{i % 3}")
        return "\n".join(lines).encode("utf-8")

    def test_two_hundred_thousand_rows_read_in_a_few_seconds_also_with_a_clock_time_in_a_zone(self):
        data = self.make(200_000)
        t = time.perf_counter()
        f = parse_signals(data, "UTC", name="big")
        took = time.perf_counter() - t
        self.assertEqual((f.rows, len(f), f[0].kind), (200_000, 3, "line"))
        self.assertEqual((f[0].v[199_999], f[1].v[10], f[2].v[5]), (99_999.5, 3.0, 2.0))                    # 199999 * 0.5; 10 % 7; 5 % 3
        print(f"\n  200,000 rows x 3 columns, ISO time with Z: {took:.2f} s", flush=True)
        self.assertLess(took, 20)
        data = self.make(200_000, header="time", fmt="{:%Y-%m-%d %H:%M:%S}")
        t = time.perf_counter()
        f = parse_signals(data, "Europe/Vienna" if HAS_ICU else "UTC", name="big")
        took = time.perf_counter() - t
        print(f"  200,000 rows x 3 columns, clock time in a zone (3,334 distinct minutes): {took:.2f} s", flush=True)
        self.assertEqual(f.rows, 200_000)
        self.assertLess(took, 30)


# =====================================================================================================================
# in the session
# =====================================================================================================================
_S: dict = {}


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw signals ü ")
    _S.update(tmp=tmp, **build_world(Path(tmp.name), seconds=120))


def tearDownModule():
    _S["tmp"].cleanup()


class SessionSignals(unittest.TestCase):
    def open(self, *files, **kw):
        return Session.open(_S["zip"], signals=list(files), **kw)

    def write(self, name, text, folder="files") -> Path:
        p = Path(_S["tmp"].name) / folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return p

    def test_a_wristband_like_file_becomes_tracks_in_every_answer_and_passes_the_contract(self):
        s = self.open(_S["signals"])
        d = json.loads(json.dumps(s.describe(), allow_nan=False))
        contract.assert_ok(contract.check_session(d))
        tracks = json.loads(json.dumps(s.tracks_json(), allow_nan=False))
        contract.assert_ok(contract.check_tracks(tracks, d))
        by = {t["id"]: t for t in d["tracks"]}
        self.assertEqual(sorted(i for i in by if i.startswith("sig_")), ["sig_wristband_eda", "sig_wristband_hr"])
        hr = by["sig_wristband_hr"]
        self.assertEqual((hr["group"], hr["label"], hr["unit"], hr["kind"], hr["dt_ms"], hr["source"], hr["n"]),
                         ("Imported: wristband", "HR", "bpm", "line", None, "imported: wristband", 180))
        self.assertEqual(hr["align"], "imported file; times as given (use Alignment to shift)")
        # second i of the file is at first_minute + i seconds; the recording starts START_NS = 1786000000.123456789 s, the first minute begins at
        # 1785999960 s: 40.123456789 s earlier, so the first time stamp is -40123.456789 ms
        self.assertEqual(tracks["sig_wristband_hr"]["t_ms"][0], (_S["first_minute_ns"] - _S["export"]["start_ns"]) / 1e6)
        self.assertAlmostEqual(tracks["sig_wristband_hr"]["t_ms"][0], -40123.456789, places=6)
        self.assertAlmostEqual(tracks["sig_wristband_hr"]["t_ms"][60] - tracks["sig_wristband_hr"]["t_ms"][0], 60000.0, places=6)
        self.assertEqual(tracks["sig_wristband_hr"]["v"][:12], [60.0 + i % 10 for i in range(12)])           # HR(i) = 60 + 10 * (i // 60) + i % 10
        self.assertEqual(tracks["sig_wristband_eda"]["v"][3:6], [0.5, None, 0.5])                           # every 5th second (i % 5 == 4) is empty
        self.assertEqual(by["sig_wristband_eda"]["unit"], "uS")
        # they are listed after the other groups
        groups = [t["group"] for t in d["tracks"]]
        self.assertEqual(groups[-2:], ["Imported: wristband", "Imported: wristband"])

    def test_the_notes_list_the_file_by_its_stem_and_say_what_was_left_out_and_never_show_a_folder(self):
        s = self.open(_S["signals"], db_path=None)
        notes = s.notes
        self.assertIn('Signals imported from the file "wristband": 2 signals, 180 rows. Their times are used as given; use the Alignment tab to shift them.', notes)
        self.assertIn('In the file "wristband": The column "Note" holds text, not numbers (for example on line 2), so it is not used.', notes)
        self.assertEqual(s.describe()["notes"], notes)
        text = json.dumps(s.describe())
        self.assertNotIn(_S["tmp"].name, text)                                                              # no folder
        self.assertNotIn(os.path.basename(_S["tmp"].name), text)
        for word in ("path", "serial", "wearer", "recording_id"):                                           # (the words the session contract forbids)
            self.assertNotIn(word, text.lower())

    def test_a_file_that_cannot_be_used_becomes_a_note_and_the_session_opens_with_the_rest(self):
        bad_text = self.write("words.csv", "just words\nno table here\n")
        binary = self.write("binary.csv", bytes(range(256)))
        empty = self.write("empty.csv", "")
        s = self.open(bad_text, binary, Path(_S["tmp"].name) / "files" / "missing.csv", _S["signals"], empty, 12345)       # (12345: not even a file name)
        notes = s.notes
        mine = [n for n in notes if n.startswith("The signals file")]
        self.assertEqual(len(mine), 5)
        self.assertTrue(mine[0].startswith('The signals file "words" could not be used. The file needs a column with the time'), mine[0])
        self.assertTrue(mine[1].startswith('The signals file "binary" could not be used. This is not a text file'))
        self.assertTrue(mine[2].startswith('The signals file "missing" could not be used. The file was not found'))
        self.assertTrue(mine[3].startswith('The signals file "empty" could not be used. The file is empty.'))
        self.assertTrue(mine[4].startswith('The signals file "signals" could not be used. This is not the name of a file.'))
        self.assertTrue(any(t.id == "sig_wristband_hr" for t in s.tracks))                                  # the good one in the middle was read
        self.assertNotIn(_S["tmp"].name, json.dumps(s.describe()))
        contract.assert_ok(contract.check_session(json.loads(json.dumps(s.describe()))))

    def test_a_file_that_does_not_overlap_the_recording_gets_a_hedged_note(self):
        # the made-up recording is 120 s long and starts at START_NS (2026-08-06 ~09:06); this file is a day earlier, one a day later (+1 day = 86400 s)
        early = self.write("early.csv", "unix_s,x\n" + "".join(f"{1786000000 - 86400 + i},{i}\n" for i in range(5)))
        late = self.write("late.csv", "unix_s,x\n" + "".join(f"{1786000000 + 86400 + i},{i}\n" for i in range(5)))
        inside = self.write("inside.csv", "unix_s,x\n" + "".join(f"{1786000000 + i},{i}\n" for i in range(5)))
        s = self.open(early, late, inside)
        notes = [n for n in s.notes if "do not overlap" in n]
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0], 'The times in the file "early" do not overlap this recording: they end 24.0 hours before the recording starts. '
                                   'Check the time zone (--signals-tz) and the unit of the time column.')
        self.assertTrue(notes[1].startswith('The times in the file "late" do not overlap this recording: they start 24.0 hours after the recording ends.'))
        # (the early file ends at 1785913604 s; the recording starts at 1786000000.12 s: 86396.12 s = 24.0 hours)

    def test_two_files_with_the_same_name_stay_apart(self):
        a = self.write("data.csv", "unix_s,x\n1786000000,1\n1786000010,2\n", folder="one")
        b = self.write("data.csv", "unix_s,x\n1786000000,3\n1786000010,4\n", folder="two")
        s = self.open(a, b)
        ids = [t.id for t in s.tracks if t.id.startswith("sig_")]
        self.assertEqual(ids, ["sig_data_x", "sig_data_x_2"])
        self.assertEqual([t.source for t in s.tracks if t.id.startswith("sig_")], ["imported: data", "imported: data (2)"])
        self.assertEqual([x["source"] for x in s.alignment_sources()][-2:], ["imported: data", "imported: data (2)"])
        s.set_offsets({"imported: data (2)": 5.0})                                                         # each file can be shifted on its own
        eff = {t.id: t for t in s.effective_tracks()}
        self.assertIs(eff["sig_data_x"], next(t for t in s.tracks if t.id == "sig_data_x"))
        self.assertEqual(list(eff["sig_data_x_2"].t_ms), [x + 5000.0 for x in next(t for t in s.tracks if t.id == "sig_data_x_2").t_ms])

    def test_a_file_name_that_looks_like_an_id_is_not_shown(self):
        name = str(uuid.uuid4())
        p = self.write(f"{name}.csv", "unix_s,x\n1786000000,1\n1786000010,2\n")
        s = self.open(p)
        self.assertNotIn(name, json.dumps(s.describe()))
        self.assertNotIn(name, json.dumps(s.tracks_json()))
        self.assertEqual([t.id for t in s.tracks if t.id.startswith("sig_")], ["sig_signals_x"])
        self.assertEqual(s.alignment_sources()[-1]["label"], 'Imported file "signals"')

    def test_a_per_minute_file_is_a_step_track_and_a_column_of_the_minute_table(self):
        first = _S["first_minute_ns"]
        # minute steps that start 10 s after each minute boundary: 0, 1, 2 minutes -> values 20, 21, 22
        p = self.write("minutely.csv", "unix_ms,Temp [degC]\n" + "".join(f"{(first + 10 * NS + k * MIN) // 1_000_000},{20 + k}\n" for k in range(3)))
        s = self.open(p)
        t = next(t for t in s.tracks if t.id == "sig_minutely_temp")
        self.assertEqual((t.kind, t.dt_ms, t.unit), ("step", 60000.0, "degC"))
        def table(session):
            rows = list(csv.reader(io.StringIO(session.table_csv([]).decode("utf-8-sig"), newline="")))
            return rows[0], {r[0]: dict(zip(rows[0], r)) for r in rows[1:]}

        def iso(ns):
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ns // NS))
        head, rows = table(s)
        self.assertIn("sig_minutely_temp", head)
        self.assertNotIn("sig_minutely_temp_minute_mean", head)                                              # a per-minute file is a column of its own, not a mean
        # the step 10 s into minute k covers the middle of that minute (30 s) only if it starts at or before it: row k shows 20 + k
        self.assertEqual([rows[iso(first + k * MIN)]["sig_minutely_temp"] for k in range(3)], ["20", "21", "22"])
        s.set_offsets({"imported: minutely": 50.0})                                                         # starts at 60 s into the minute: (50 + 10 - 30) / 60 = 0.5 -> 1 row later
        head, rows = table(s)
        self.assertEqual([rows[iso(first + k * MIN)]["sig_minutely_temp"] for k in range(4)], ["", "20", "21", "22"])
        self.assertIn(iso(first + 3 * MIN), rows)

    def test_the_time_zone_for_clock_times_is_the_one_asked_for(self):
        if not HAS_ICU:
            self.skipTest("no time-zone rules on this PC")
        p = self.write("local.csv", "time,x\n2026-08-06 11:06:40,1\n2026-08-06 11:06:50,2\n")
        s = Session.open(_S["zip"], signals=[str(p)], tz="Europe/Vienna")                                    # signals_tz defaults to tz: 11:06:40 CEST is 09:06:40 UTC
        t = next(t for t in s.tracks if t.id == "sig_local_x")
        self.assertEqual(t.t_ms[0], (T0 - _S["export"]["start_ns"]) / 1e6)
        s = Session.open(_S["zip"], signals=[str(p)], tz="Europe/Vienna", signals_tz="UTC")                  # 11:06:40 UTC: two hours later
        t = next(t for t in s.tracks if t.id == "sig_local_x")
        self.assertEqual(t.t_ms[0], (T0 + 7200 * NS - _S["export"]["start_ns"]) / 1e6)

    def test_without_signals_nothing_changes(self):
        s = Session.open(_S["zip"])
        self.assertEqual([t for t in s.tracks if t.source.startswith("imported")], [])
        self.assertFalse(any("signals" in n.lower() for n in s.notes))


# =====================================================================================================================
# the signals folder next to a recording
# =====================================================================================================================
class LibraryScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "root"
        self.folder = self.root / "SampleWalks" / "270720" / "P01" / "eyetracker"
        make_zip(self.folder / "a.zip")

    def csv(self, name, folder="signals"):
        p = self.folder / folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("unix_s,x\n1,2\n", encoding="utf-8")
        return str(p)

    def scan(self):
        found = library.scan(self.root)
        return found, found[0].signals

    def test_no_folder_no_files(self):
        found, files = self.scan()
        self.assertEqual((len(found), files), (1, ()))

    def test_the_csv_files_of_a_folder_called_signals_are_attached_by_name(self):
        b, a, upper = self.csv("b.csv"), self.csv("a.csv"), self.csv("C.CSV")
        self.csv("notes.txt")
        self.csv("deep.csv", folder="signals/inner")                                  # a file in a folder below is not next to the recording
        (self.folder / "signals" / "dir.csv").mkdir()                                 # a folder that merely ends in .csv
        self.csv("other.csv", folder="more_signals")                                  # another folder name
        found, files = self.scan()
        self.assertEqual(files, (a, b, upper))                                        # sorted by name, upper case endings too
        self.assertIsInstance(files, tuple)
        self.assertEqual(found.skipped, [])
        self.assertEqual(hash(found[0]), hash(found[0]))                              # the frozen entry stays hashable

    def test_at_most_twenty_files(self):
        for i in range(22):
            self.csv(f"f{i:02d}.csv")
        found, files = self.scan()
        self.assertEqual(len(files), 20)
        self.assertEqual(files[0].endswith("f00.csv") and files[-1].endswith("f19.csv"), True)
        self.assertEqual(found.skipped, [os.path.join("SampleWalks", "270720", "P01", "eyetracker", "signals") + ": 22 signal files; only the first 20 are used"])

    def test_two_recordings_in_one_folder_share_the_signals_and_a_zip_elsewhere_has_none(self):
        make_zip(self.folder / "b.zip")
        make_zip(self.root / "elsewhere" / "c.zip")
        self.csv("a.csv")
        found = library.scan(self.root)
        self.assertEqual(sorted(len(e.signals) for e in found), [0, 1, 1])

    def make_junction(self, link, target):
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if r.returncode != 0:
            self.skipTest("a junction could not be created here")

    def test_a_signals_folder_that_leads_out_of_the_data_folder_is_not_followed(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "secret.csv").write_text("unix_s,x\n1,2\n", encoding="utf-8")
        self.make_junction(self.folder / "signals", outside)
        found, files = self.scan()
        self.assertEqual(files, ())
        self.assertEqual(len(found.skipped), 1)
        self.assertIn("a link that leads out of the chosen folder; not followed", found.skipped[0])
        self.assertNotIn(self.tmp.name, found.skipped[0])                              # relative to the chosen folder

    def test_a_link_to_a_file_outside_is_not_attached(self):
        outside = Path(self.tmp.name) / "outside.csv"
        outside.write_text("unix_s,x\n1,2\n", encoding="utf-8")
        (self.folder / "signals").mkdir()
        try:
            os.symlink(outside, self.folder / "signals" / "linked.csv")
        except (OSError, NotImplementedError):
            self.skipTest("a symbolic link could not be created here (Windows needs developer mode for that)")
        found, files = self.scan()
        self.assertEqual(files, ())
        self.assertIn("a link that leads out of the chosen folder; not followed", found.skipped[0])

    def test_a_network_link_is_never_followed(self):
        (self.folder / "signals").mkdir()
        skipped = []
        with mock.patch.object(library.localpath, "link_points_to_network", side_effect=lambda p, e=None: str(p).endswith("signals")):
            with mock.patch("os.path.isdir", side_effect=AssertionError("the network must not be asked")):
                files = library.signal_files(str(self.folder / "a.zip"), library._real(str(self.root)), self.root, skipped)
        self.assertEqual(files, ())
        self.assertIn("a link to a network folder; not followed", skipped[0])

    def test_make_entry_takes_signals(self):
        e = library.make_entry("x.zip", signals=["a.csv", "b.csv"])
        self.assertEqual(e.signals, ("a.csv", "b.csv"))
        self.assertEqual(library.make_entry("x.zip").signals, ())
        self.assertEqual(library.LibraryEntry("0123456789abcdef", "L", "z.zip", None).signals, ())          # the old four-argument form still works


# =====================================================================================================================
# the command line
# =====================================================================================================================
class CommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(self.d / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.data = self.d / "data"
        self.a = self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip"
        make_zip(self.a)
        make_zip(self.data / "SampleWalks" / "270720" / "P02" / "eyetracker" / "b.zip")
        self.f1, self.f2 = self.d / "one.csv", self.d / "two.csv"
        for f in (self.f1, self.f2):
            f.write_text("unix_s,x\n1,2\n", encoding="utf-8")

    def run_main(self, argv):
        calls = {"servers": []}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv, picker=lambda: self.fail("no folder window"), browser=lambda url: True, run=lambda srv: calls["servers"].append(srv))
        self.assertNotIn("Traceback", out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue(), calls

    def test_the_arguments_are_understood(self):
        args = cli.parse_args(["--signals", "a.csv", "--signals", "b.csv", "--signals-tz", "UTC", "--zip", "x.zip"])
        self.assertEqual((args.signals, args.signals_tz), (["a.csv", "b.csv"], "UTC"))
        args = cli.parse_args([])
        self.assertEqual((args.signals, args.signals_tz), ([], None))

    def test_the_files_are_given_to_every_recording_and_the_zone_to_the_server(self):
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--signals", str(self.f1), "--signals", str(self.f2), "--signals-tz", "UTC"])
        self.assertEqual(code, 0, err)
        entries = list(calls["servers"][0].registry.entries.values())
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(e.signals == (str(self.f1), str(self.f2)) for e in entries))
        self.assertIn("the signals files you gave are used for every recording", out)
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.a), "--signals", str(self.f1)])
        self.assertNotIn("used for every recording", out)                              # one recording: nothing to explain

    def test_files_found_next_to_the_recording_and_files_given_are_both_used_and_never_twice(self):
        folder = self.a.parent / "signals"
        folder.mkdir()
        auto = folder / "auto.csv"
        auto.write_text("unix_s,x\n1,2\n", encoding="utf-8")
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--signals", str(self.f1), "--signals", str(auto)])
        self.assertEqual(code, 0, err)
        by_zip = {os.path.basename(e.zip_path): e for e in calls["servers"][0].registry.entries.values()}
        self.assertEqual(by_zip["a.zip"].signals, (str(auto), str(self.f1)))           # the one found, then the one given (the given duplicate of `auto` is not added)
        self.assertEqual(by_zip["b.zip"].signals, (str(self.f1), str(auto)))

    def test_problems_end_with_a_plain_sentence(self):
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.a), "--signals", str(self.d / "nope.csv")])
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("The signals file was not found:", err)
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.a), "--signals-tz", "Mars/Olympus"])
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("Mars/Olympus", err)
        for path in ("\\\\server\\share\\x.csv", "//server/share/x.csv"):
            code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.a), "--signals", path])
            self.assertEqual((code, calls["servers"]), (1, []), path)
            self.assertIn("The signals file is on a network", err)

    def test_the_default_session_factory_hands_the_files_and_the_zone_to_the_session(self):
        opened = []

        class FakeSession:
            @classmethod
            def open(cls, zip_path, **kw):
                opened.append(kw)
                s = cls()
                s.rid = kw["rid"]
                return s
        fake = type(sys)("gazewake.session")
        fake.Session = FakeSession
        with mock.patch.dict(sys.modules, {"gazewake.session": fake}), mock.patch.object(sys.modules["gazewake"], "session", fake, create=True):
            code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.a), "--signals", str(self.f1), "--signals-tz", "Europe/London", "--tz", "UTC"])
            srv = calls["servers"][0]
            entry = next(iter(srv.registry.entries.values()))
            srv.registry.session(entry.rid)
            code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.a)])
            srv2 = calls["servers"][0]
            srv2.registry.session(next(iter(srv2.registry.entries)))
        self.assertEqual((opened[0]["signals"], opened[0]["signals_tz"]), ([str(self.f1)], "Europe/London"))
        self.assertNotIn("signals", opened[1])                                         # without signals the call is exactly what it was before
        self.assertNotIn("signals_tz", opened[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
