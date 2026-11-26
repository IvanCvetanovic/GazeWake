"""Tests of gazewake_qt/study_eye.py (the tables of an eye-tracker export, second by second) and gazewake_qt/study_table.py (the combined table of a study,
one row per participant and minute). All data are made up while the test runs, in a temporary folder. The expected values are written down or worked out
here by hand (calendar.timegm, plain trigonometry, a slow and obvious matching rule), never by calling the code under test.

    python -I -B -X utf8 tests/test_study_table.py
"""
from __future__ import annotations

import ast
import calendar
import datetime as dt
import io
import json
import math
import random
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for entry in (str(ROOT), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import study_synthetic as ss  # noqa: E402
import synthetic  # noqa: E402

from gazewake import urbanheat  # noqa: E402
from gazewake_qt import study_eye, study_readers, study_scan, study_table  # noqa: E402
from gazewake_qt.study_model import (SOURCES, Column, Correction, EyeInfo, EyeTables, Finding, ParticipantInfo, ReaderError, SourceInfo,  # noqa: E402
                                     StudyError, StudyInfo, StudySettings, StudyTable, TableParticipant)

NS = 1_000_000_000
MS = 1_000_000
EARTH_M = 6371000.0


def utc(year, month, day, hour=0, minute=0, second=0) -> int:
    return calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0))


DAY = "2031-06-03"
BASE = utc(2031, 6, 3, 8, 0)                             # a made-up summer morning: 10:00 on the clock in Vienna
T0 = BASE * NS


def arc_m(degrees: float) -> float:
    """The length of a piece of a great circle."""
    return EARTH_M * degrees * math.pi / 180


def iso(t: int) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Folder(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def write(self, name: str, content) -> Path:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path


# ================================================================================================================== the eye tracker
GAZE = ["section id", "recording id", "timestamp [ns]", "gaze x [px]", "worn"]
STATES = ["section id", "timestamp [ns]", "pupil diameter left [mm]", "pupil diameter right [mm]", "eyelid aperture left [mm]"]
FIXATIONS = ["fixation id", "start timestamp [ns]", "end timestamp [ns]", "duration [ms]", "azimuth [deg]", "elevation [deg]"]
BLINKS = ["blink id", "start timestamp [ns]", "duration [ms]"]
SACCADES = ["start timestamp [ns]", "amplitude [px]", "amplitude [deg]", "mean velocity [px/s]", "peak velocity [px/s]"]
EVENTS = ["recording id", "timestamp [ns]", "name", "type"]


def csv_table(header: list, rows: list) -> str:
    return "".join(",".join("" if v is None else str(v) for v in row) + "\n" for row in [header, *rows])


def gaze_table(rows: list) -> str:
    """rows of (time in ns, worn cell)."""
    return csv_table(GAZE, [("s", "r", t, 1.5, worn) for t, worn in rows])


def states_table(rows: list) -> str:
    """rows of (time in ns, left, right)."""
    return csv_table(STATES, [("s", t, left, right, 9.0) for t, left, right in rows])


class EyeFolder(Folder):
    def export(self, tables: dict, name: str = "export.zip", info: dict | None = None, folder: str = "inner-folder/", deflate: bool = False) -> Path:
        """A zip with info.json and the tables given as {member name: text or bytes}."""
        values = {"recording_id": "made-up-eye", "start_time": T0 - 5 * NS, "duration": 400 * NS} if info is None else info
        path = self.dir / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED) as zf:
            zf.writestr(folder + "info.json", json.dumps(values))
            for member, content in tables.items():
                zf.writestr(member if member.startswith("__MACOSX/") else folder + member, content)
        return path

    def refused(self, path: Path, *words: str) -> str:
        with self.assertRaises(ReaderError) as caught:
            study_eye.read_eye_tables(path)
        text = str(caught.exception)
        self.assertIn(path.name, text)
        for hidden in (str(self.dir), self.dir.name, "inner-folder", "other/", "\\"):
            self.assertNotIn(hidden, text)
        self.assertTrue(text.endswith("."), text)
        for word in words:
            self.assertIn(word, text)
        return text


def slow_seconds(gaze: list, states: list) -> dict:
    """The rules for the seconds, written the slow and obvious way. gaze: (time, worn int); states: (time, left or None, right or None)."""
    gaze = sorted(gaze, key=lambda r: r[0])                              # Python's sort is stable
    states = sorted(states, key=lambda r: r[0])
    grouped: dict = {}
    for t, worn in gaze:
        before = [s for s in states if s[0] <= t]
        after = [s for s in states if s[0] >= t]
        best = None
        if before:
            best = before[-1]
        if after and (best is None or after[0][0] - t < t - best[0]):
            best = after[0]
        if best is not None and abs(best[0] - t) > 3_000_000:
            best = None
        grouped.setdefault(t // NS, []).append((worn, best))
    out = {}
    for second, rows in grouped.items():
        value = {"n_gaze": len(rows), "n_worn": sum(w for w, _ in rows)}
        for index, key in ((1, "pupil_left_mm"), (2, "pupil_right_mm")):
            found = [s[index] for w, s in rows if w == 1 and s is not None and s[index] is not None]
            value[key] = sum(found) / len(found) if found else None
        out[second] = value
    return out


class MatchingTests(EyeFolder):
    def one_gaze_per_second(self, cases: list) -> None:
        """cases of (name, [(offset of an eye-state row to the gaze time in ns, left, right)], expected left, expected right)."""
        gaze, states = [], []
        for k, (_, rows, _, _) in enumerate(cases):
            t = T0 + k * NS + 500 * MS
            gaze.append((t, 1))
            states += [(t + offset, left, right) for offset, left, right in rows]
        found = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table(gaze), "3d_eye_states.csv": states_table(states)}))
        self.assertEqual(sorted(found.seconds), [BASE + k for k in range(len(cases))])
        for k, (name, _, left, right) in enumerate(cases):
            with self.subTest(name):
                self.assertEqual((found.seconds[BASE + k]["pupil_left_mm"], found.seconds[BASE + k]["pupil_right_mm"]), (left, right))

    def test_the_nearest_row_within_three_milliseconds_and_the_earlier_one_on_a_tie(self):
        self.one_gaze_per_second([
            ("the same time", [(0, 2.0, 2.5)], 2.0, 2.5),
            ("3 ms before", [(-3_000_000, 2.1, 2.6)], 2.1, 2.6),
            ("just over 3 ms before", [(-3_000_001, 2.2, 2.7)], None, None),
            ("3 ms after", [(3_000_000, 2.3, 2.8)], 2.3, 2.8),
            ("just over 3 ms after", [(3_000_001, 2.4, 2.9)], None, None),
            ("the later one is nearer", [(-2_000_000, 1.0, 1.0), (1_999_999, 3.0, 3.1)], 3.0, 3.1),
            ("the earlier one is nearer", [(-1_000_000, 3.2, 3.3), (1_000_001, 1.0, 1.0)], 3.2, 3.3),
            ("a tie", [(-1_500_000, 5.0, 5.1), (1_500_000, 6.0, 6.1)], 5.0, 5.1),
            ("a tie at 3 ms", [(-3_000_000, 5.2, 5.3), (3_000_000, 6.0, 6.1)], 5.2, 5.3),
            ("an empty value of the nearest row stays empty", [(-1_000, None, 3.4), (2_000_000, 9.0, 9.0)], None, 3.4),
            ("an empty later row that is nearest", [(-2_000_000, 9.0, 9.0), (1_000, 3.5, None)], 3.5, None),
            ("two rows at the same time: the last at or before", [(0, 7.0, 7.1), (0, 8.0, 8.1)], 8.0, 8.1),
            ("two rows at the same earlier time: the last", [(-5_000, 7.0, 7.1), (-5_000, 8.0, 8.1)], 8.0, 8.1),
            ("two rows at the same later time: the first", [(5_000, 7.0, 7.1), (5_000, 8.0, 8.1)], 7.0, 7.1),
            ("only one side within reach", [(-9_000_000, 1.0, 1.0), (2_500_000, 3.6, 3.7)], 3.6, 3.7),
            ("nan and infinite are no value", [(0, "nan", "inf")], None, None),
        ])

    def test_random_tables_in_any_order_against_the_slow_rule(self):
        rnd = random.Random(7)
        gaze, states = [], []
        for _ in range(1500):
            gaze.append((T0 + rnd.randrange(0, 6 * NS, 250_000), rnd.choice((0, 1, 1, 1, 2))))
            states.append((T0 + rnd.randrange(0, 6 * NS, 250_000), rnd.choice((None, round(rnd.uniform(2, 5), 3))),
                           rnd.choice((None, round(rnd.uniform(2, 5), 3)))))
        for order in ("as drawn", "in time order"):
            if order == "in time order":
                gaze.sort(key=lambda r: r[0])
                states.sort(key=lambda r: r[0])
            found = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table(gaze), "3d_eye_states.csv": states_table(states)}, deflate=True))
            expected = slow_seconds(gaze, states)
            self.assertEqual(set(found.seconds), set(expected))
            for second, value in expected.items():
                got = found.seconds[second]
                self.assertEqual((got["n_gaze"], got["n_worn"]), (value["n_gaze"], value["n_worn"]), (order, second))
                for key in ("pupil_left_mm", "pupil_right_mm"):
                    if value[key] is None:
                        self.assertIsNone(got[key])
                    else:
                        self.assertAlmostEqual(got[key], value[key], places=12)
            self.assertEqual((found.first_gaze_ns, found.last_gaze_ns, found.n_gaze), (min(g[0] for g in gaze), max(g[0] for g in gaze), 1500))


class EyeTableTests(EyeFolder):
    def test_worn_values_and_the_pupil_mean_over_the_worn_rows(self):
        cells = [(0, "1"), (1, "1.0"), (2, "0"), (3, ""), (4, "2"), (5, " 1 "), (6, "nan"), (7, "1.9")]
        gaze = [(T0 + i * 10 * MS, cell) for i, cell in cells]
        states = [(T0 + i * 10 * MS, 2.0 + i, "" if i == 1 else 3.0 + i) for i, _ in cells]
        found = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table(gaze), "3d_eye_states.csv": states_table(states)}))
        # worn: 1, 1, 0, 0 (empty), 2, 1, 0 (nan), 1 (the whole number of 1.9)
        value = found.seconds[BASE]
        self.assertEqual((value["n_gaze"], value["n_worn"]), (8, 6))
        self.assertIs(type(value["n_worn"]), int)
        self.assertAlmostEqual(value["pupil_left_mm"], (2.0 + 3.0 + 7.0 + 9.0) / 4)             # the rows with worn = 1: 0, 1, 5 and 7
        self.assertAlmostEqual(value["pupil_right_mm"], (3.0 + 8.0 + 10.0) / 3)                 # row 1 has no right value

    def test_worn_written_as_true_or_false_counts_as_1_or_0(self):
        """The viewer reads such an export too (gazewake/neon.py), so the study's table must not lose every eye column over it."""
        cells = ["True", "true", " TRUE ", "False", "false", "FALSE", "1.0"]
        gaze = [(T0 + i * 10 * MS, cell) for i, cell in enumerate(cells)]
        states = [(T0 + i * 10 * MS, 2.0 + i, 2.0 + i) for i in range(len(cells))]
        value = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table(gaze), "3d_eye_states.csv": states_table(states)})).seconds[BASE]
        self.assertEqual((value["n_gaze"], value["n_worn"]), (7, 4))
        self.assertAlmostEqual(value["pupil_left_mm"], (2.0 + 3.0 + 4.0 + 8.0) / 4)               # the rows 0, 1, 2 and 6
        for cell in ("yes", "no", "truely", "T"):                                             # other words are still not numbers
            with self.subTest(cell=cell):
                self.refused(self.export({"gaze.csv": gaze_table([(T0, cell)])}), "gaze.csv", "worn", "not a number")
        self.refused(self.export({"gaze.csv": gaze_table([(T0, 1)]), "blinks.csv": csv_table(BLINKS, [(1, "True", 1)])}), "blinks.csv", "time")
        self.refused(self.export({"gaze.csv": gaze_table([(T0, 1)]), "fixations.csv": csv_table(FIXATIONS, [(1, T0, T0, "True", 1, 1)])}), "fixations.csv",
                     "not a number")                                                           # only the worn column knows these words

    def test_times_are_whole_nanoseconds_and_seconds_are_cut_not_rounded(self):
        times = [T0 + 1, T0 + 999_999_999, T0 + NS, T0 + 2 * NS - 1, T0 + 2 * NS + 123_456_789]
        self.assertNotEqual(int(float(times[0])), times[0])                     # a floating-point number would lose the nanoseconds
        found = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table([(t, 1) for t in times])}))
        self.assertEqual({s: v["n_gaze"] for s, v in found.seconds.items()}, {BASE: 2, BASE + 1: 2, BASE + 2: 1})
        self.assertEqual((found.first_gaze_ns, found.last_gaze_ns, found.n_gaze), (T0 + 1, T0 + 2 * NS + 123_456_789, 5))
        self.assertIs(type(found.first_gaze_ns), int)

    def test_every_table_with_its_values(self):
        tables = {"gaze.csv": gaze_table([(T0, 1)]), "3d_eye_states.csv": states_table([(T0, 3.0, 3.5)]),
                  "fixations.csv": csv_table(FIXATIONS, [(1, T0 + 5, T0 + 9, 120.5, -3.25, 4.5), (2, T0 + 3, T0 + 4, "", "nan", "-inf")]),
                  "blinks.csv": csv_table(BLINKS, [(1, T0 + 7, 100), (2, T0 + 6, "x")]),
                  "saccades.csv": csv_table(SACCADES, [(T0 + 8, 999, 2.5, 888, 1234.5), (T0 + 9, 999, "", 888, "")]),
                  "events.csv": csv_table(EVENTS, [("r", T0 + 2, "recording.begin", "recording"), ("r", T0 + 1, '"a, b"', "marker")])}
        found = study_eye.read_eye_tables(self.export(tables))
        self.assertIsInstance(found, EyeTables)
        self.assertEqual(found.info, EyeInfo("made-up-eye", T0 - 5 * NS, 400 * NS))
        self.assertEqual(found.fixations, [{"start_ns": T0 + 5, "duration_ms": 120.5, "azimuth_deg": -3.25, "elevation_deg": 4.5},
                                           {"start_ns": T0 + 3, "duration_ms": None, "azimuth_deg": None, "elevation_deg": None}])
        self.assertEqual(found.blinks, [{"start_ns": T0 + 7}, {"start_ns": T0 + 6}])                     # other columns are not read
        self.assertEqual(found.saccades, [{"start_ns": T0 + 8, "amplitude_deg": 2.5, "peak_velocity_px_s": 1234.5},
                                          {"start_ns": T0 + 9, "amplitude_deg": None, "peak_velocity_px_s": None}])
        self.assertEqual(found.events, [{"t_ns": T0 + 2}, {"t_ns": T0 + 1}])
        self.assertEqual(found.missing, [])
        self.assertEqual(found.seconds, {BASE: {"n_gaze": 1, "n_worn": 1, "pupil_left_mm": 3.0, "pupil_right_mm": 3.5}})

    def test_missing_tables_are_named_and_are_none(self):
        found = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table([(T0, 1), (T0 + MS, 1)])}))
        self.assertEqual(found.missing, ["3d_eye_states.csv", "fixations.csv", "blinks.csv", "saccades.csv", "events.csv"])
        self.assertEqual((found.fixations, found.blinks, found.saccades, found.events), (None, None, None, None))
        self.assertEqual(found.seconds, {BASE: {"n_gaze": 2, "n_worn": 2, "pupil_left_mm": None, "pupil_right_mm": None}})
        some = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table([(T0, 1)]), "blinks.csv": csv_table(BLINKS, [])}))
        self.assertEqual((some.blinks, some.fixations, some.missing),
                         ([], None, ["3d_eye_states.csv", "fixations.csv", "saccades.csv", "events.csv"]))

    def test_a_gaze_table_with_only_a_heading(self):
        found = study_eye.read_eye_tables(self.export({"gaze.csv": gaze_table([]), "3d_eye_states.csv": states_table([(T0, 3.0, 3.0)])}))
        self.assertEqual((found.n_gaze, found.seconds, found.first_gaze_ns, found.last_gaze_ns), (0, {}, None, None))

    def test_names_in_any_capitals_columns_in_any_order_a_byte_order_mark_and_mac_junk(self):
        gaze = "\ufeff" + csv_table(["Worn", "extra", "Timestamp [ns]"], [(1, "x", T0)]) + "\n"
        path = self.export({"GAZE.CSV": gaze.replace("\n", "\r\n"), "__MACOSX/gaze.csv": "junk", "sub/._gaze.csv": "junk",
                            "sub/._blinks.csv": "junk"})
        found = study_eye.read_eye_tables(str(path))
        self.assertEqual((found.n_gaze, found.first_gaze_ns, found.blinks), (1, T0, None))

    def test_only_the_needed_members_are_opened(self):
        path = self.export({"gaze.csv": gaze_table([(T0, 1)]), "scene.mp4": b"v" * 5000, "imu.csv": "x\n", "world_timestamps.csv": "x\n"})
        opened = []
        original = zipfile.ZipFile.open

        def spy(zf, member, *args, **kwargs):
            opened.append(getattr(member, "filename", member).rsplit("/", 1)[-1])
            return original(zf, member, *args, **kwargs)

        before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.dir.iterdir()}
        with mock.patch.object(zipfile.ZipFile, "open", spy):
            study_eye.read_eye_tables(path)
        self.assertEqual(opened, ["info.json", "gaze.csv"])
        self.assertEqual({p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.dir.iterdir()}, before)     # nothing was written

    def test_a_needed_table_twice_or_no_gaze_table(self):
        self.refused(self.export({"3d_eye_states.csv": states_table([])}), "gaze.csv")
        for base in ("gaze.csv", "3d_eye_states.csv", "fixations.csv", "blinks.csv", "saccades.csv", "events.csv"):
            with self.subTest(base=base):
                tables = {"gaze.csv": gaze_table([(T0, 1)]), base: "x\n", "other/" + base.upper(): "x\n"}
                self.refused(self.export(tables), base, "twice")

    def test_a_missing_column_names_the_table_and_the_column(self):
        needed = {"gaze.csv": (GAZE, ["timestamp [ns]", "worn"]),
                  "3d_eye_states.csv": (STATES, ["timestamp [ns]", "pupil diameter left [mm]", "pupil diameter right [mm]"]),
                  "fixations.csv": (FIXATIONS, ["start timestamp [ns]", "duration [ms]", "azimuth [deg]", "elevation [deg]"]),
                  "blinks.csv": (BLINKS, ["start timestamp [ns]"]),
                  "saccades.csv": (SACCADES, ["start timestamp [ns]", "amplitude [deg]", "peak velocity [px/s]"]),
                  "events.csv": (EVENTS, ["timestamp [ns]"])}
        for base, (header, columns) in needed.items():
            for column in columns:
                with self.subTest(base=base, column=column):
                    tables = {"gaze.csv": gaze_table([(T0, 1)])}
                    tables[base] = csv_table([c for c in header if c != column], [])
                    self.refused(self.export(tables), base, column)
        self.refused(self.export({"gaze.csv": csv_table(["timestamp [ns]", "worn", "worn"], [])}), "gaze.csv", "worn", "twice")
        self.refused(self.export({"gaze.csv": ""}), "gaze.csv", "empty")

    def test_a_row_without_a_readable_time_names_its_line(self):
        for cell in ("", "abc", "1.5", "1.786e18", "-5", "0", "12 34", "4102444800000000000", "9" * 25):
            with self.subTest(cell=cell):
                self.refused(self.export({"gaze.csv": gaze_table([(T0, 1), (cell, 1)])}), "gaze.csv", "line 3", "time")
        for base, text in (("3d_eye_states.csv", states_table([("x", 1, 1)])), ("fixations.csv", csv_table(FIXATIONS, [(1, "", 2, 3, 4, 5)])),
                           ("blinks.csv", csv_table(BLINKS, [(1, "x", 3)])), ("saccades.csv", csv_table(SACCADES, [("", 1, 2, 3, 4)])),
                           ("events.csv", csv_table(EVENTS, [("r", "soon", "a", "b")]))):
            with self.subTest(base=base):
                self.refused(self.export({"gaze.csv": gaze_table([(T0, 1)]), base: text}), base, "line 2", "time")

    def test_a_cell_that_is_not_a_number(self):
        cases = {"gaze.csv": (gaze_table([(T0, "yes")]), "worn"),
                 "3d_eye_states.csv": (states_table([(T0, 3, "wide")]), "pupil diameter right [mm]"),
                 "fixations.csv": (csv_table(FIXATIONS, [(1, T0, T0, "long", 1, 1)]), "duration [ms]"),
                 "saccades.csv": (csv_table(SACCADES, [(T0, 1, "3;5", 1, 1)]), "amplitude [deg]")}
        for base, (text, column) in cases.items():
            with self.subTest(base=base):
                tables = {"gaze.csv": gaze_table([(T0, 1)]), base: text}
                self.refused(self.export(tables), base, "not a number", "line 2", column)
        self.refused(self.export({"gaze.csv": gaze_table([(T0, "1e11")])}), "gaze.csv", "line 2", "worn")

    def test_cut_off_rows_and_text_that_is_no_table(self):
        good = gaze_table([(T0, 1)])
        self.refused(self.export({"gaze.csv": good + f"s,r,{T0}\n"}), "gaze.csv", "line 3")
        self.refused(self.export({"gaze.csv": good + f"s,r,{T0},1,1,1\n"}), "gaze.csv", "line 3")
        self.refused(self.export({"gaze.csv": good.encode() + b"\xff\xfe\x80\n"}), "gaze.csv", "UTF-8")
        self.refused(self.export({"gaze.csv": good + 's,r,"1,1,1\n'}), "gaze.csv", "damaged")

    def test_a_damaged_zip_member_or_file(self):
        rows = [(T0 + i * 5 * MS, 1) for i in range(3000)]
        for deflate in (False, True):
            with self.subTest(deflate=deflate):
                path = self.export({"gaze.csv": gaze_table(rows)}, f"damaged{int(deflate)}.zip", deflate=deflate)
                with zipfile.ZipFile(path) as zf:
                    member = zf.getinfo("inner-folder/gaze.csv")
                data = bytearray(path.read_bytes())
                start = member.header_offset + 30 + len(member.filename)
                for at in range(start + 20, start + 40):
                    data[at] ^= 0x5A
                path.write_bytes(bytes(data))
                self.refused(path, "gaze.csv")
        self.refused(self.write("not_a_zip.zip", b"this is not a zip"))
        with self.assertRaises(ReaderError):
            study_eye.read_eye_tables(self.dir / "absent.zip")

    def test_a_password_is_refused(self):
        path = self.export({"gaze.csv": gaze_table([(T0, 1)])})
        data = bytearray(path.read_bytes())
        at = data.index(b"PK\x01\x02", data.index(b"PK\x01\x02") + 4)             # the second entry of the index: gaze.csv
        data[at + 8] |= 0x01
        path.write_bytes(bytes(data))
        self.refused(path, "password")

    def test_a_table_over_the_size_limit_is_refused_from_the_index_and_while_reading(self):
        self.assertEqual(study_eye.MAX_MEMBER_BYTES, 1_500_000_000)
        path = self.export({"gaze.csv": gaze_table([(T0 + i, 1) for i in range(200)])})
        with mock.patch.object(study_eye, "MAX_MEMBER_BYTES", 1000):
            self.refused(path, "gaze.csv", "larger")
        limited = study_eye._Limited(io.BytesIO(b"x" * 5000), 1000, "a.zip", "gaze.csv")
        got = 0
        with self.assertRaises(ReaderError):
            while True:
                piece = limited.read1(64)
                if not piece:
                    break
                got += len(piece)
        self.assertLessEqual(got, 1000)
        self.assertLessEqual(limited.count, 1001)
        self.assertEqual(study_eye._Limited(io.BytesIO(b"x" * 1000), 1000, "a.zip", "gaze.csv").read(), b"x" * 1000)

    def test_far_too_many_rows(self):
        path = self.export({"gaze.csv": gaze_table([(T0 + i, 1) for i in range(20)]), "blinks.csv": csv_table(BLINKS, [(i, T0 + i, 1) for i in range(9)])})
        with mock.patch.object(study_eye, "MAX_SAMPLE_ROWS", 19):
            self.refused(path, "gaze.csv", "rows")
        with mock.patch.object(study_eye, "MAX_EVENT_ROWS", 8):
            self.refused(path, "blinks.csv", "rows")
        with mock.patch.object(study_eye, "MAX_SAMPLE_ROWS", 20), mock.patch.object(study_eye, "MAX_EVENT_ROWS", 9):
            self.assertEqual(study_eye.read_eye_tables(path).n_gaze, 20)

    def test_progress_and_stopping(self):
        self.assertLessEqual(study_eye.CHECK_ROWS, 50_000)
        rows = [(T0 + i * 5 * MS, 1) for i in range(900)]
        path = self.export({"gaze.csv": gaze_table(rows), "3d_eye_states.csv": states_table([(t, 3, 3) for t, _ in rows]),
                            "blinks.csv": csv_table(BLINKS, [(i, T0 + i, 1) for i in range(250)])})
        told, asked = [], []
        with mock.patch.object(study_eye, "CHECK_ROWS", 100):
            study_eye.read_eye_tables(path, lambda f, s: told.append((f, s)), lambda: asked.append(1) is not None and False)
        fractions = [f for f, _ in told]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(0.0 <= fractions[0] and fractions[-1] == 1.0)
        self.assertTrue(all(s and "\\" not in s and str(self.dir) not in s for _, s in told))
        self.assertGreaterEqual(len(asked), 9 + 9 + 2 + 9)                      # every 100 rows of each table and of the matching
        for stop_at in (1, 2, 5, 12, len(asked)):
            with self.subTest(stop_at=stop_at):
                count = []

                def cancelled():
                    count.append(1)
                    return len(count) >= stop_at

                with mock.patch.object(study_eye, "CHECK_ROWS", 100), self.assertRaises(study_scan.StudyCancelled):
                    study_eye.read_eye_tables(path, None, cancelled)
                self.assertEqual(len(count), stop_at)

    def test_the_export_of_the_synthetic_builder(self):
        made = synthetic.build_export_zip(self.dir / "full.zip", seconds=22, fps=5.0)
        found = study_eye.read_eye_tables(made["path"])
        pupils = made["pupil"]
        expected = slow_seconds(list(zip(made["gaze_ns"], made["gaze_worn"])), list(zip(pupils["ns"], pupils["left"], pupils["right"])))
        self.assertEqual(set(found.seconds), set(expected))
        self.assertIn(0, made["gaze_worn"])                                     # the glasses were off for a second
        for second, value in expected.items():
            self.assertEqual((found.seconds[second]["n_gaze"], found.seconds[second]["n_worn"]), (value["n_gaze"], value["n_worn"]))
            for key in ("pupil_left_mm", "pupil_right_mm"):
                if value[key] is None:
                    self.assertIsNone(found.seconds[second][key])
                else:
                    self.assertAlmostEqual(found.seconds[second][key], value[key], places=12)
        self.assertEqual((found.n_gaze, found.first_gaze_ns, found.last_gaze_ns), (made["n_gaze"], made["gaze_ns"][0], made["gaze_ns"][-1]))
        self.assertEqual([f["start_ns"] for f in found.fixations], [f["start_ns"] for f in made["fixations"]])
        self.assertEqual([f["duration_ms"] for f in found.fixations], [f["duration_ms"] for f in made["fixations"]])
        self.assertEqual([f["azimuth_deg"] for f in found.fixations], [round((f["x_px"] - 800) / 800 * 45, 3) for f in made["fixations"]])
        self.assertEqual([f["elevation_deg"] for f in found.fixations], [round((600 - f["y_px"]) / 600 * 35, 3) for f in made["fixations"]])
        self.assertEqual([b["start_ns"] for b in found.blinks], [b["start_ns"] for b in made["blinks"]])
        self.assertEqual([(s["start_ns"], s["amplitude_deg"], s["peak_velocity_px_s"]) for s in found.saccades],
                         [(s["start_ns"], s["amplitude_deg"], s["peak_velocity_px_s"]) for s in made["saccades"]])
        self.assertEqual([e["t_ns"] for e in found.events], [e["t_ns"] for e in made["events"]])
        self.assertEqual(found.missing, [])

    def test_two_hundred_thousand_rows_take_a_few_seconds(self):
        times = [T0 + i * 5 * MS for i in range(200_000)]
        path = self.export({"gaze.csv": gaze_table([(t, 1) for t in times]),
                            "3d_eye_states.csv": states_table([(t + 40_000, 3.125, 3.25) for t in times])}, deflate=True)
        started = time.perf_counter()
        found = study_eye.read_eye_tables(path)
        used = time.perf_counter() - started
        print(f"\n    200,000 gaze rows and 200,000 eye-state rows read in {used:.2f} s")
        self.assertLess(used, 20.0)                                             # generous: the test PC may be busy
        self.assertEqual((found.n_gaze, len(found.seconds)), (200_000, 1000))
        self.assertEqual(found.seconds[BASE + 999], {"n_gaze": 200, "n_worn": 200, "pupil_left_mm": 3.125, "pupil_right_mm": 3.25})


# ================================================================================================================== the columns
# name, kind, unit ("-": none), in the order of the study database
EXPECTED_COLUMNS = """
participant text -; date text -; time_local text local; time_utc text UTC; phase text -; walk_min int min
gps_lat real deg; gps_lon real deg; gps_speed_ms real m/s; gps_dist_m real m; gps_cum_dist_m real m; gps_n_fix int -; gps_moving_frac real -
gps_hacc_m real m
emp_hr_bpm real bpm; emp_hr_clean real bpm; emp_hr_flag text -; emp_steps real steps/min; emp_acc_std_g real g; emp_met real MET
emp_activity_class text -; emp_skin_temp_c real degC; emp_wear_pct real %; emp_min_worn real min
atmo_temp_c real degC; atmo_rh_pct real %; atmo_pm1 real ug/m3; atmo_pm25 real ug/m3; atmo_pm10 real ug/m3; atmo_co2_ppm real ppm
atmo_tvoc_index real index; atmo_pressure_hpa real hPa; atmo_warmup int -; atmo_min_valid real min; atmo_motion int -
ref_tl_c real degC; ref_cglo_wm2 real W/m2; ref_so_s real s; ref_ffam_ms real m/s
neon_n_seconds int -; neon_n_worn_samples int -; neon_pupil_left_mm real mm; neon_pupil_right_mm real mm; neon_n_blinks int -
neon_n_fixations int -; neon_fixation_mean_ms real ms
gps_ele_mean_m real m; gps_vacc_max_m real m; gps_course_mean_deg real deg
emp_hr_reason text -; emp_state_reason text -; emp_activity_counts real counts; emp_intensity text -; emp_eda_scl_us real uS
emp_prv_rmssd_ms real ms; emp_resp_brpm real breaths/min; emp_actigraphy_x real counts; emp_actigraphy_y real counts
emp_actigraphy_z real counts; emp_actigraphy_vm real counts; emp_acticounts_x real counts; emp_acticounts_y real counts
emp_acticounts_z real counts; emp_bodypos_left text -; emp_bodypos_right text -
atmo_aqs real 0-100; atmo_tvoc_ppm real ppm; atmo_nox_index real index; atmo_lat real deg; atmo_lon real deg; atmo_alt_m real m
atmo_pos_err_m real m; atmo_battery_pct real %; atmo_charging text -; atmo_motion_raw text -; atmo_phone_gps text -
atmo_status_flags int -; atmo_f_pm_on int -; atmo_f_charging int -; atmo_f_recently_charged int -
ref_tl_flag int -; ref_rf_pct real %; ref_p_hpa real hPa; ref_ff_ms real m/s
neon_n_saccades int -; neon_saccade_amplitude_mean_deg real deg; neon_saccade_peak_velocity_mean_px_s real px/s
neon_fixation_azimuth_mean_deg real deg; neon_fixation_elevation_mean_deg real deg; neon_n_events int -
"""
EXPECTED = [tuple(item.split()) for item in EXPECTED_COLUMNS.replace("\n", ";").split(";") if item.strip()]
NAMES = [name for name, _, _ in EXPECTED]


class ColumnTests(unittest.TestCase):
    def test_ninety_columns_in_the_order_of_the_study_database(self):
        self.assertEqual(len(EXPECTED), 90)
        self.assertEqual(len(set(NAMES)), 90)
        self.assertEqual([(c.name, c.kind, c.unit or "-") for c in study_table.COLUMNS], EXPECTED)
        self.assertTrue(all(isinstance(c, Column) for c in study_table.COLUMNS))

    def test_the_first_part_of_each_description_is_a_short_name_of_its_own(self):
        descriptions = {c.name: c.description for c in study_table.COLUMNS}
        labels = urbanheat.make_labels(list(descriptions), descriptions)           # what the viewer shows as the name of a track
        seen = set()
        for name, text in descriptions.items():
            with self.subTest(name=name):
                self.assertTrue(text.isascii() and text == text.strip() and text)
                first = text.split(",")[0].split(";")[0].split("(")[0].strip()
                self.assertEqual(labels[name], first)                              # no clash made the viewer pick something else
                self.assertLess(len(first), 50)
                self.assertNotIn("[", text)
                key = (urbanheat.group_of(name), first.lower())
                self.assertNotIn(key, seen)
                seen.add(key)


# ================================================================================================================== the combined table
def gpx_text(points: list) -> str:
    """points: dicts with t (seconds), lat, lon and optionally ele, speed, course, hAcc, vAcc."""
    out = ['<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>']
    for p in points:
        ele = f"<ele>{p['ele']}</ele>" if "ele" in p else ""
        extra = "".join(f"<{k}>{p[k]}</{k}>" for k in ("speed", "course", "hAcc", "vAcc") if k in p)
        out.append(f'<trkpt lat="{p["lat"]}" lon="{p["lon"]}">{ele}<time>{iso(p["t"])}</time><extensions>{extra}</extensions></trkpt>')
    return "\n".join(out) + "</trkseg></trk></gpx>"


def walk_points(start: int = BASE + 30, length: int = 61) -> list:
    """One position a second from `start` on."""
    return [{"t": start + i, "lat": round(10.0 + 0.00001 * i, 6), "lon": 20.0, "speed": 1.0} for i in range(length)]


# the wristband: (stream, column of the file, column of the table)
WRIST_MAP = (("pulse-rate", "pulse_rate_bpm", "emp_hr_bpm"), ("temperature", "temperature_celsius", "emp_skin_temp_c"),
             ("step-counts", "step_counts", "emp_steps"), ("accelerometers-std", "accelerometers_std_g", "emp_acc_std_g"),
             ("activity-counts", "activity_counts", "emp_activity_counts"), ("activity-classification", "activity_class", "emp_activity_class"),
             ("activity-intensity", "activity_intensity", "emp_intensity"), ("met", "met", "emp_met"),
             ("wearing-detection", "wearing_detection_percentage", "emp_wear_pct"), ("eda", "eda_scl_usiemens", "emp_eda_scl_us"),
             ("prv", "prv_rmssd_ms", "emp_prv_rmssd_ms"), ("respiratory-rate", "respiratory_rate_brpm", "emp_resp_brpm"),
             ("actigraphy-counts", "counts_x_axis", "emp_actigraphy_x"), ("actigraphy-counts", "counts_y_axis", "emp_actigraphy_y"),
             ("actigraphy-counts", "counts_z_axis", "emp_actigraphy_z"), ("actigraphy-counts", "vector_magnitude", "emp_actigraphy_vm"),
             ("acticounts", "acticounts_x_axis", "emp_acticounts_x"), ("acticounts", "acticounts_y_axis", "emp_acticounts_y"),
             ("acticounts", "acticounts_z_axis", "emp_acticounts_z"), ("body-position", "body_position_left", "emp_bodypos_left"),
             ("body-position", "body_position_right", "emp_bodypos_right"))
WRIST_TEXTS = {"emp_activity_class", "emp_intensity", "emp_bodypos_left", "emp_bodypos_right"}
BAND = " ".join(("made", "up", "band"))
# the air sensor: heading cell of the file -> column of the table
AIR_MAP = (("AQS", "atmo_aqs"), ("PM1.0 (ug/m3)", "atmo_pm1"), ("PM2.5 (ug/m3)", "atmo_pm25"), ("PM10 (ug/m3)", "atmo_pm10"),
           ("Temperature (C)", "atmo_temp_c"), ("Humidity (%)", "atmo_rh_pct"), ("Pressure (hPa)", "atmo_pressure_hpa"), ("CO2 (ppm)", "atmo_co2_ppm"),
           ("TVOC Index", "atmo_tvoc_index"), ("TVOC (ppm)", "atmo_tvoc_ppm"), ("NOx Index", "atmo_nox_index"), ("Latitude", "atmo_lat"),
           ("Longitude", "atmo_lon"), ("Altitude (m)", "atmo_alt_m"), ("Position Error (m)", "atmo_pos_err_m"), ("Battery (%)", "atmo_battery_pct"),
           ("Charging", "atmo_charging"), ("Motion", "atmo_motion_raw"), ("Phone GPS", "atmo_phone_gps"), ("Status Flags", "atmo_status_flags"))
AIR_HEADER = "Date (UTC+02:00)," + ",".join(cell for cell, _ in AIR_MAP)
WEATHER_MAP = ("tl", "tl_flag", "rf", "cglo", "so", "ffam", "ff", "p")


class TableCase(EyeFolder):
    """Builds the files of a small study and the StudyInfo that the study scan would give for it."""

    def gps(self, name: str = "walk.gpx", points: list | None = None) -> Path:
        return self.write(name, gpx_text(walk_points() if points is None else points))

    def band(self, minutes: dict, folder: str = "band") -> list:
        """minutes: minute start -> {table column: value, "hr_reason": text, "state_reason": text}. A row is stamped with the end of its minute."""
        files = []
        for stream in dict.fromkeys(s for s, _, _ in WRIST_MAP):
            columns = [(file_column, column) for s, file_column, column in WRIST_MAP if s == stream]
            lines = ["timestamp_unix,participant_full_id," + ",".join(c for c, _ in columns) + ",missing_value_reason"]
            for minute, values in sorted(minutes.items()):
                reason = values.get({"pulse-rate": "hr_reason", "accelerometers-std": "state_reason"}.get(stream, ""), "")
                cells = ["" if values.get(column) is None else str(values[column]) for _, column in columns]
                lines.append(f"{(minute + 60) * 1000},{BAND}," + ",".join(cells) + f",{reason}")
            files.append(self.write(f"{folder}/x_{DAY}_{stream}.csv", "\n".join(lines) + "\n"))
        return files

    def air(self, rows: list, name: str = "air.csv") -> Path:
        """rows of (instant, {table column: cell})."""
        lines = [AIR_HEADER]
        for t, cells in rows:
            local = dt.datetime.fromtimestamp(t + 7200, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            lines.append(local + "," + ",".join(str(cells.get(column, "")) for _, column in AIR_MAP))
        return self.write(name, "\n".join(lines) + "\n")

    def weather(self, rows: list, name: str = "weather.csv") -> Path:
        """rows of (label instant, station, {file column: value})."""
        lines = ["time,station," + ",".join(WEATHER_MAP)]
        for t, station, values in rows:
            lines.append(f"{iso(t)[:16]}+00:00,{station}," + ",".join(str(values.get(c, "")) for c in WEATHER_MAP))
        return self.write(name, "\n".join(lines) + "\n")

    def person(self, pid: str = "P01", day: str = DAY, *, gps=None, eye=None, wrist=(), air=None, weather=(), findings=(), problems: dict | None = None):
        p = ParticipantInfo(pid, day, str(self.dir))
        files = {"eye": [eye] if eye else [], "gps": [gps] if gps else [], "wrist": list(wrist), "air": [air] if air else [], "weather": list(weather)}
        for source in SOURCES:
            names = [str(f) for f in files[source]]
            detail = (problems or {}).get(source, "")
            p.sources[source] = SourceInfo(source, "problem" if detail else "ok" if names else "missing", names, [], detail)
        p.gpx_path = str(gps) if gps else None
        p.zip_path = str(eye) if eye else None
        p.findings = list(findings)
        return p

    def info(self, *participants, corrections=(), **settings) -> StudyInfo:
        values = {"pad_min": 2, **settings}
        return StudyInfo(str(self.dir), str(self.dir), StudySettings(**values), list(participants), corrections=list(corrections))

    def table(self, info: StudyInfo) -> StudyTable:
        table = study_table.build_table(info)
        for row in table.rows:                                                  # holds for every table that is ever built
            self.assertEqual(list(row), NAMES)
            for (name, kind, _), value in zip(EXPECTED, row.values()):
                if value is not None:
                    self.assertIs(type(value), {"int": int, "real": float, "text": str}[kind], (name, value))
        for note in table.notes:
            self.assertTrue(note.endswith("."), note)
            self.assertNotIn(str(self.dir), note)
            self.assertNotIn(self.dir.name, note)
        return table

    @staticmethod
    def column(table: StudyTable, name: str, pid: str | None = None) -> list:
        return [row[name] for row in table.rows if pid is None or row["participant"] == pid]

    @staticmethod
    def row(table: StudyTable, minute: int, pid: str = "P01") -> dict:
        found = [r for r in table.rows if r["participant"] == pid and r["time_utc"] == iso(minute)]
        assert len(found) == 1, (pid, iso(minute), len(found))
        return found[0]


class WholeTableTests(TableCase):
    """One participant with every source, every value written down by hand."""

    def setUp(self):
        super().setUp()
        # GPS: positions from 08:00:30 to 08:00:40, nothing for two minutes, again from 08:03:00 to 08:03:10; a lone "no position" (0, 0) much later
        first = [{"t": BASE + 30 + k, "lat": round(10.0 + 0.00001 * k, 6), "lon": 20.0, "ele": 100 + k, "speed": 1.0, "course": 90, "hAcc": 3 + k % 3,
                  "vAcc": 2 + k % 2} for k in range(11)]
        second = [{"t": BASE + 180 + k, "lat": round(10.001 + 0.00001 * k, 6), "lon": 20.002, "speed": 0.25} for k in range(11)]
        gps = self.gps(points=first + second + [{"t": BASE + 3600, "lat": 0, "lon": 0}])
        # wristband: rows for 07:59, 08:00 and 08:03
        self.wrist = {}
        for index, minute in enumerate((BASE - 60, BASE, BASE + 180)):
            values = {}
            for number, (_, _, column) in enumerate(WRIST_MAP):
                values[column] = f"{column[4:]}-{index}" if column in WRIST_TEXTS else number + index / 8 + 0.25
            values.update(emp_hr_bpm=80.0 + index, emp_steps=20.0 + index, emp_wear_pct=40.0 + index)
            self.wrist[minute] = values
        self.wrist[BASE + 180].update(emp_hr_bpm=None, hr_reason="low_signal_quality", state_reason="band_off", emp_wear_pct=100.0)
        band = self.band(self.wrist)
        # air sensor: a row for 07:59, 08:00, a placeholder at 08:01, 08:03 on the charger, and two rows within 08:04
        self.air_cells = {}
        rows = []
        for index, (t, flags) in enumerate(((BASE - 60, 12288), (BASE, 49152), (BASE + 60, None), (BASE + 180, 0), (BASE + 250, 4096),
                                            (BASE + 290, 8192))):
            cells = {column: round(100 * index + number + 0.5, 1) for number, (_, column) in enumerate(AIR_MAP)}
            cells.update(atmo_charging="yes" if index == 3 else "", atmo_motion_raw="" if index == 1 else f"moving-{index}",
                         atmo_phone_gps=f"phone-{index}", atmo_status_flags=flags)
            if index == 2:
                cells = {"atmo_aqs": 100}
            self.air_cells[t] = cells
            rows.append((t, cells))
        air = self.air(rows)
        # weather: labels 07:50 and 08:00 only (nothing at 08:10)
        weather = self.weather([(BASE - 600, 7, dict(zip(WEATHER_MAP, (11, 21, 31, 41, 51, 61, 71, 901)))),
                                (BASE, 7, dict(zip(WEATHER_MAP, (12, 22, 32, 42, 52, 62, 72, 902))))])
        # eye tracker: two seconds of gaze in 08:00 and one (glasses off) in 08:01; things also start in 08:03, where there is no gaze
        gaze = [(T0 + 5 * NS, 1), (T0 + 5 * NS + 10 * MS, 1), (T0 + 5 * NS + 20 * MS, 1), (T0 + 6 * NS, 1), (T0 + 70 * NS, 0), (T0 + 70 * NS + MS, 0)]
        states = [(T0 + 5 * NS, 3.0, 4.0), (T0 + 5 * NS + 10 * MS, 3.2, ""), (T0 + 6 * NS + MS, 5.0, ""), (T0 + 70 * NS, 3.0, 3.0)]
        eye = self.export({
            "gaze.csv": gaze_table(gaze), "3d_eye_states.csv": states_table(states),
            "fixations.csv": csv_table(FIXATIONS, [(1, T0 + 1 * NS, 0, 100.0, 2.0, -1.0), (2, T0 + 59_999_999_999, 0, "", 4.0, ""),
                                                   (3, T0 + 181 * NS, 0, 500, 9, 9), (4, T0 - NS // 2 - 120 * NS, 0, 7, 7, 7)]),
            "blinks.csv": csv_table(BLINKS, [(1, T0 + 59 * NS, 1), (2, T0 + 180 * NS, 1)]),
            "saccades.csv": csv_table(SACCADES, [(T0 + 2 * NS, 1, 1.0, 1, 100.0), (T0 + 3 * NS, 1, 2.0, 1, 300.0)]),
            "events.csv": csv_table(EVENTS, [("r", T0, "begin", "x"), ("r", T0 + 200 * NS, "end", "x")])}, name="eye.zip")
        self.paths = (gps, band, air, weather, eye)
        self.study = self.info(self.person(gps=gps, wrist=band, air=air, weather=[weather], eye=eye))
        self.before = ss.snapshot(self.dir)
        self.result = self.table(self.study)

    def minutes(self) -> list:
        return [BASE + 60 * k for k in range(-2, 6)]

    def values(self, name: str) -> list:
        return self.column(self.result, name)

    def near(self, found: list, expected: list, places: int = 9) -> None:
        self.assertEqual([v is None for v in found], [v is None for v in expected], found)
        for a, b in zip(found, expected):
            if b is not None:
                self.assertAlmostEqual(a, b, places=places, msg=found)

    def test_the_grid_and_the_time_columns(self):
        table = self.result
        self.assertIsInstance(table, StudyTable)
        self.assertEqual(list(table.columns), list(study_table.COLUMNS))
        self.assertEqual((table.local_tz, table.pad_min, table.weather_station, table.corrections, table.notes), ("Europe/Vienna", 2, 7, [], []))
        self.assertEqual(self.values("participant"), ["P01"] * 8)
        self.assertEqual(self.values("date"), [DAY] * 8)
        self.assertEqual(self.values("time_utc"), [f"2031-06-03T{t}:00Z" for t in ("07:58", "07:59", "08:00", "08:01", "08:02", "08:03", "08:04", "08:05")])
        self.assertEqual(self.values("time_local"),
                         [f"2031-06-03T{t}:00+02:00" for t in ("09:58", "09:59", "10:00", "10:01", "10:02", "10:03", "10:04", "10:05")])
        self.assertEqual(self.values("phase"), ["pre", "pre", "walk", "walk", "walk", "walk", "post", "post"])
        self.assertEqual(self.values("walk_min"), [-2, -1, 0, 1, 2, 3, 4, 5])

    def test_gps_values_and_the_cumulative_distance(self):
        self.assertEqual(self.values("gps_n_fix"), [0, 0, 11, 0, 0, 11, 0, 0])                      # 0, not empty, without a position
        a, b = arc_m(0.0001), None
        # the step into 08:03 goes from (10.0001, 20.0) to (10.001, 20.002): 240 m in 140 s counts; then ten small steps north
        p1, p2 = math.radians(10.0001), math.radians(10.001)
        h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(0.002) / 2) ** 2
        b = 2 * EARTH_M * math.asin(math.sqrt(h)) + arc_m(0.0001)
        self.near(self.values("gps_dist_m"), [None, None, a, None, None, b, None, None], places=5)
        self.near(self.values("gps_cum_dist_m"), [None, None, a, None, None, a + b, None, None], places=5)
        self.near(self.values("gps_lat"), [None, None, 10.00005, None, None, 10.00105, None, None])        # synthetic-ok
        self.near(self.values("gps_lon"), [None, None, 20.0, None, None, 20.002, None, None])
        self.near(self.values("gps_speed_ms"), [None, None, 1.0, None, None, 0.25, None, None])
        self.near(self.values("gps_moving_frac"), [None, None, 1.0, None, None, 0.0, None, None])
        self.near(self.values("gps_hacc_m"), [None, None, 5.0, None, None, None, None, None])
        self.near(self.values("gps_ele_mean_m"), [None, None, 105.0, None, None, None, None, None])
        self.near(self.values("gps_vacc_max_m"), [None, None, 3.0, None, None, None, None, None])
        self.near(self.values("gps_course_mean_deg"), [None, None, 90.0, None, None, None, None, None])

    def test_the_distance_walked_goes_on_over_minutes_without_one(self):
        # a single position in a minute that no step reaches (too fast a jump) has a count but no distance: the sum stays
        points = walk_points(BASE, 70) + [{"t": BASE + 130, "lat": 10.5, "lon": 20.0}] + walk_points(BASE + 200, 11)
        table = self.table(self.info(self.person(gps=self.gps("jump.gpx", points))))
        whole = arc_m(0.00059) + arc_m(0.0001)
        row = self.row(table, BASE + 120)
        self.assertEqual((row["gps_n_fix"], row["gps_dist_m"]), (1, None))
        self.assertAlmostEqual(row["gps_cum_dist_m"], whole, places=5)
        self.assertAlmostEqual(self.row(table, BASE + 180)["gps_cum_dist_m"], whole + arc_m(0.0001), places=5)

    def test_wristband_values_by_their_minute(self):
        for minute in self.minutes():
            row = self.row(self.result, minute)
            written = self.wrist.get(minute)
            with self.subTest(minute=iso(minute)):
                if written is None:
                    self.assertEqual(row["emp_hr_flag"], "missing:no_empatica_row")
                    self.assertTrue(all(v is None for k, v in row.items() if k.startswith("emp_") and k != "emp_hr_flag"))
                    continue
                for _, _, column in WRIST_MAP:
                    self.assertEqual(row[column], written[column], column)
        at = lambda name: [self.row(self.result, m)[name] for m in (BASE - 60, BASE, BASE + 180)]      # noqa: E731
        self.assertEqual(at("emp_hr_flag"), ["", "", "missing:low_signal_quality"])
        self.assertEqual(at("emp_hr_clean"), [80.0, 81.0, None])
        self.assertEqual(at("emp_min_worn"), [None, None, 0.0])                                      # 0 minutes is not "empty"
        self.assertEqual(at("emp_hr_reason"), [None, None, "low_signal_quality"])
        self.assertEqual(at("emp_state_reason"), [None, None, "band_off"])

    def test_air_sensor_values_by_their_minute(self):
        columns = [c for c in NAMES if c.startswith("atmo_")]
        for minute, written in ((BASE - 60, BASE - 60), (BASE, BASE), (BASE + 180, BASE + 180), (BASE + 240, BASE + 250)):     # the first of two counts
            row = self.row(self.result, minute)
            with self.subTest(minute=iso(minute)):
                for _, column in AIR_MAP:
                    cell = self.air_cells[written][column]
                    expected = None if cell == "" and column != "atmo_charging" else cell             # a blank "charging" cell stays a blank text
                    self.assertEqual(row[column], expected, column)
        for minute in (BASE - 120, BASE + 60, BASE + 120, BASE + 300):                                # nothing, or a placeholder row
            self.assertTrue(all(self.row(self.result, minute)[c] is None for c in columns), iso(minute))
        at = lambda name: [self.row(self.result, m)[name] for m in (BASE - 60, BASE, BASE + 180, BASE + 240)]      # noqa: E731
        self.assertEqual(at("atmo_motion"), [1, 0, 0, 1])
        self.assertEqual(at("atmo_f_pm_on"), [1, 0, 0, 0])
        self.assertEqual(at("atmo_f_charging"), [0, 1, 0, 0])
        self.assertEqual(at("atmo_f_recently_charged"), [0, 1, 0, 0])
        self.assertEqual(at("atmo_warmup"), [1, 1, None, 1])
        self.assertEqual(at("atmo_min_valid"), [0.0, 1.0, None, 0.0])
        self.assertEqual(at("atmo_charging"), ["", "", "yes", ""])

    def test_weather_values_come_from_the_label_before_and_the_label_after(self):
        late = [None] * 6
        # 07:58 and 07:59: start label 07:50, end label 08:00.  08:00 to 08:05: start label 08:00, end label 08:10 (not there)
        expected = {"ref_tl_c": [11.0] * 2 + [12.0] * 6, "ref_tl_flag": [21] * 2 + [22] * 6, "ref_rf_pct": [31.0] * 2 + [32.0] * 6,
                    "ref_p_hpa": [901.0] * 2 + [902.0] * 6, "ref_cglo_wm2": [42.0] * 2 + late, "ref_so_s": [52.0] * 2 + late,
                    "ref_ffam_ms": [62.0] * 2 + late, "ref_ff_ms": [72.0] * 2 + late}
        for name, values in expected.items():
            with self.subTest(name=name):
                self.assertEqual(self.values(name), values)

    def test_eye_values_only_for_minutes_with_gaze(self):
        columns = [c for c in NAMES if c.startswith("neon_")]
        for minute in (BASE - 120, BASE - 60, BASE + 120, BASE + 180, BASE + 240, BASE + 300):        # no gaze: empty, whatever else starts there
            self.assertEqual({self.row(self.result, minute)[c] for c in columns}, {None}, iso(minute))
        first = self.row(self.result, BASE)
        self.assertEqual((first["neon_n_seconds"], first["neon_n_worn_samples"]), (2, 4))
        # second 08:00:05: three worn samples, left (3.0 + 3.2) / 2, right 4.0; second 08:00:06: one worn sample, left 5.0, no right value
        self.assertAlmostEqual(first["neon_pupil_left_mm"], (3.1 * 3 + 5.0 * 1) / 4, places=12)
        self.assertAlmostEqual(first["neon_pupil_right_mm"], 4.0, places=12)
        self.assertEqual((first["neon_n_blinks"], first["neon_n_fixations"], first["neon_n_saccades"], first["neon_n_events"]), (1, 2, 2, 1))
        self.assertEqual((first["neon_fixation_mean_ms"], first["neon_fixation_azimuth_mean_deg"], first["neon_fixation_elevation_mean_deg"]),
                         (100.0, 3.0, -1.0))
        self.assertEqual((first["neon_saccade_amplitude_mean_deg"], first["neon_saccade_peak_velocity_mean_px_s"]), (1.5, 200.0))
        second = self.row(self.result, BASE + 60)
        self.assertEqual((second["neon_n_seconds"], second["neon_n_worn_samples"]), (1, 0))
        for name in ("neon_n_blinks", "neon_n_fixations", "neon_n_saccades", "neon_n_events"):
            self.assertEqual(second[name], 0, name)                                                   # 0: the eye tracker ran and nothing started
        for name in ("neon_pupil_left_mm", "neon_pupil_right_mm", "neon_fixation_mean_ms", "neon_saccade_amplitude_mean_deg",
                     "neon_saccade_peak_velocity_mean_px_s", "neon_fixation_azimuth_mean_deg", "neon_fixation_elevation_mean_deg"):
            self.assertIsNone(second[name], name)

    def test_the_participant_of_the_table(self):
        (p,) = self.result.participants
        self.assertIsInstance(p, TableParticipant)
        self.assertEqual((p.pid, p.day, p.recording_id, p.recording_start_ns, p.recording_duration_ns), ("P01", DAY, "made-up-eye", T0 - 5 * NS, 400 * NS))
        self.assertEqual((p.first_gaze_ns, p.last_gaze_ns, p.n_gaze, p.wrist_id), (T0 + 5 * NS, T0 + 70 * NS + MS, 6, BAND))
        self.assertEqual((p.walk_first_s, p.walk_last_s, p.walk_n_fix), (BASE + 30, BASE + 190, 22))
        self.assertEqual([s["t_s"] for s in p.gps], [BASE + 30 + k for k in range(11)] + [BASE + 180 + k for k in range(11)])      # without 0, 0
        self.assertEqual(set(p.gps[0]), {"t_s", "lat", "lon", "ele_m", "speed_ms", "course_deg", "hacc_m", "vacc_m", "n_raw"})

    def test_nothing_is_written_and_a_second_building_gives_the_same(self):
        self.assertEqual(ss.snapshot(self.dir), self.before)
        again = self.table(self.study)
        self.assertEqual((again.rows, again.participants, again.notes), (self.result.rows, self.result.participants, self.result.notes))


class WhoIsInTheTableTests(TableCase):
    def test_who_is_left_out_and_why(self):
        good = self.gps("good.gpx")
        two = "There are 2 files of the kind GPS file (.gpx): a.gpx, b.gpx. It is not clear which one counts: keep only one of them."
        people = [
            self.person("P02", gps=good),
            self.person("P01", gps=good),
            self.person("P03", findings=[Finding("problem", "GPS_MISSING", "No GPS file (.gpx) was found for this participant.", "gps")]),
            self.person("P04", problems={"gps": two}, findings=[Finding("problem", "GPS_TWO_FILES", two, "gps")]),
            self.person("P05", gps=self.write("broken.gpx", "<gpx")),
            self.person("P06", gps=self.gps("short.gpx", walk_points(BASE, 9))),
            self.person("P07", gps=self.gps("brief.gpx", walk_points(BASE, 60))),
            self.person("P08", gps=self.gps("years.gpx", walk_points(BASE, 70) + [{"t": BASE + 3 * 86400, "lat": 10.0, "lon": 20.0}])),
            self.person("P09"),
        ]
        corrections = [correction("gps", DAY, "P05", 60), correction("gps", DAY, "P01", 60)]
        table = self.table(self.info(*people, corrections=corrections))
        self.assertEqual([p.pid for p in table.participants], ["P02", "P01"])                         # the order of the study
        self.assertEqual(self.column(table, "participant"), ["P02"] * 6 + ["P01"] * 6)
        self.assertEqual(table.corrections, [corrections[1]])                                         # nothing for someone who is not in the table
        about = {pid: [n for n in table.notes if n.startswith(pid)] for pid in ("P03", "P04", "P05", "P06", "P07", "P08", "P09")}
        for pid, notes in about.items():
            self.assertEqual(len(notes), 1, (pid, table.notes))
            self.assertIn("3 Jun 2031", notes[0])
            self.assertIn("not in the table", notes[0])
        self.assertIn("No GPS file", about["P03"][0])
        self.assertIn(two, about["P04"][0])
        self.assertIn("broken.gpx", about["P05"][0])
        self.assertIn("short.gpx", about["P06"][0])
        self.assertIn("brief.gpx", about["P07"][0])                                                   # 59 seconds are too short
        self.assertIn("years.gpx", about["P08"][0])
        self.assertIn("No GPS file", about["P09"][0])
        self.assertEqual(len([n for n in table.notes if n.startswith("P0")]), 7)

    def test_a_number_used_twice_counts_once(self):
        first = self.person("P01", "2031-06-03", gps=self.gps("a.gpx"))
        second = self.person("P01", "2031-06-04", gps=self.gps("b.gpx", walk_points(BASE + 86400)))
        third = self.person("P01", "2031-06-03", gps=self.gps("c.gpx"))
        table = self.table(self.info(first, second, third, corrections=[correction("gps", "2031-06-04", "P01", 60)]))
        self.assertEqual([(p.pid, p.day) for p in table.participants], [("P01", "2031-06-03")])
        self.assertEqual(set(self.column(table, "date")), {"2031-06-03"})
        self.assertEqual(table.corrections, [])
        notes = [n for n in table.notes if "P01" in n]
        self.assertEqual(len(notes), 2)
        self.assertIn("4 Jun 2031", notes[0])
        self.assertIn("3 Jun 2031", notes[0])
        self.assertIn("same day", notes[1])

    def test_the_first_of_a_number_counts_even_when_it_cannot_be_in_the_table(self):
        table = self.table(self.info(self.person("P01"), self.person("P01", "2031-06-04", gps=self.gps())))
        self.assertEqual((table.rows, table.participants), ([], []))
        self.assertEqual(len([n for n in table.notes if "P01" in n]), 2)

    def test_a_source_that_cannot_be_read_gives_a_note_and_empty_columns(self):
        wrist = [self.write(f"bad/x_{DAY}_pulse-rate.csv", "timestamp_unix;participant_full_id\n")]
        air = self.write("bad_air.csv", "Date;AQS\n")
        eye = self.write("bad_eye.zip", b"not a zip")
        table = self.table(self.info(self.person(gps=self.gps(), wrist=wrist, air=air, eye=eye),
                                     self.person("P02", gps=self.gps(), wrist=wrist, air=air)))
        self.assertEqual([p.pid for p in table.participants], ["P01", "P02"])
        for row in table.rows:
            self.assertEqual({v for k, v in row.items() if k.split("_")[0] in ("emp", "atmo", "neon", "ref")}, {None})       # the flag too
        for pid in ("P01", "P02"):
            mine = " ".join(n for n in table.notes if n.startswith(pid))
            self.assertIn(f"x_{DAY}_pulse-rate.csv", mine)
            self.assertIn("bad_air.csv", mine)
        self.assertEqual(len([n for n in table.notes if "bad_eye.zip" in n]), 1)
        p = table.participants[0]
        self.assertEqual((p.recording_id, p.recording_start_ns, p.recording_duration_ns, p.first_gaze_ns, p.last_gaze_ns, p.n_gaze, p.wrist_id),
                         (None,) * 7)

    def test_tables_that_cannot_be_read_keep_the_recording_that_info_json_names(self):
        """Without the recording id the study database could not say whose recording it is, and the viewer would show none of the other devices."""
        eye = self.export({"gaze.csv": csv_table(["timestamp [ns]", "no worn column"], [(T0, 1)])})
        table = self.table(self.info(self.person(gps=self.gps(), eye=eye)))
        (p,) = table.participants
        self.assertEqual((p.recording_id, p.recording_start_ns, p.recording_duration_ns, p.first_gaze_ns, p.last_gaze_ns, p.n_gaze),
                         ("made-up-eye", T0 - 5 * NS, 400 * NS, None, None, None))
        self.assertEqual({v for row in table.rows for k, v in row.items() if k.startswith("neon_")}, {None})
        (note,) = [n for n in table.notes if n.startswith("P01")]
        for word in ("eye-tracker columns are empty", "gaze.csv", "worn"):
            self.assertIn(word, note)

    def test_a_source_with_two_files_and_a_source_that_is_simply_not_there(self):
        two = {"wrist": "There are 2 wristband files for the data \"met\".", "air": "There are 2 air sensor files for this day.",
               "eye": "There are 2 files of the kind eye-tracker export (.zip file)."}
        table = self.table(self.info(self.person("P01", gps=self.gps(), problems=two), self.person("P02", gps=self.gps())))
        self.assertEqual(set(self.column(table, "emp_hr_flag", "P01")), {None})
        self.assertEqual(set(self.column(table, "emp_hr_flag", "P02")), {"missing:no_empatica_row"})
        for source, sentence in two.items():
            self.assertEqual(len([n for n in table.notes if n.startswith("P01") and sentence in n]), 1, source)
        self.assertEqual([n for n in table.notes if n.startswith("P02")], [])

    def test_tables_that_the_export_does_not_hold(self):
        eye = self.export({"gaze.csv": gaze_table([(T0 + 40 * NS, 1)]), "fixations.csv": csv_table(FIXATIONS, [])})
        table = self.table(self.info(self.person(gps=self.gps(), eye=eye)))
        row = self.row(table, BASE)
        self.assertEqual((row["neon_n_seconds"], row["neon_n_fixations"], row["neon_n_blinks"], row["neon_n_saccades"], row["neon_n_events"]),
                         (1, 0, None, None, None))
        self.assertEqual((row["neon_pupil_left_mm"], row["neon_fixation_mean_ms"], row["neon_saccade_amplitude_mean_deg"]), (None, None, None))
        (note,) = [n for n in table.notes if n.startswith("P01")]
        for word in ("3d_eye_states.csv", "blinks.csv", "saccades.csv", "events.csv", "blinks"):
            self.assertIn(word, note)
        self.assertNotIn("fixations.csv", note)

    def test_the_minutes_of_the_walk_and_the_setting_pad_min(self):
        gps = self.gps(points=walk_points(BASE + 59, 62))                  # from 08:00:59 to 08:02:00: three minutes of the walk
        for pad, count in ((0, 3), (1, 5), (5, 13), (-3, 3)):
            with self.subTest(pad=pad):
                table = self.table(self.info(self.person(gps=gps), pad_min=pad))
                self.assertEqual(len(table.rows), count)
                self.assertEqual(table.pad_min, max(0, pad))
                self.assertEqual([r["walk_min"] for r in table.rows if r["phase"] == "walk"], [0, 1, 2])
        self.assertEqual(self.table(self.info(self.person(gps=gps), pad_min=10 ** 9)).pad_min, 1440)

    def test_local_time_over_the_change_of_the_clocks_and_in_utc(self):
        start = utc(2031, 3, 30, 0, 59)                                    # the clocks in Vienna jump from 02:00 to 03:00 at 01:00 UTC
        gps = self.gps(points=walk_points(start, 121))
        table = self.table(self.info(self.person(day="2031-03-30", gps=gps), pad_min=0))
        self.assertEqual(self.column(table, "time_local"),
                         ["2031-03-30T01:59:00+01:00", "2031-03-30T03:00:00+02:00", "2031-03-30T03:01:00+02:00"])
        table = self.table(self.info(self.person(day="2031-03-30", gps=gps), pad_min=0, local_tz="UTC"))
        self.assertEqual(self.column(table, "time_local"), [f"2031-03-30T{t}:00+00:00" for t in ("00:59", "01:00", "01:01")])
        self.assertEqual(table.local_tz, "UTC")
        table = self.table(self.info(self.person(day="2031-03-30", gps=gps), pad_min=0, local_tz="America/St_Johns"))
        self.assertEqual(self.column(table, "time_local")[0], "2031-03-29T22:29:00-02:30")
        with self.assertRaises(StudyError):
            study_table.build_table(self.info(self.person(gps=gps), local_tz="Nowhere/Town"))

    def test_a_wristband_time_that_is_not_on_a_whole_minute(self):
        # a correction of 30 s: the rows stamped 08:01:50 and 08:02:10 then both start in the minute 08:01, and the first of them counts
        lines = ["timestamp_unix,participant_full_id,pulse_rate_bpm", f"{(BASE + 110) * 1000},{BAND},70", f"{(BASE + 130) * 1000},{BAND},99"]
        wrist = [self.write(f"odd/x_{DAY}_pulse-rate.csv", "\n".join(lines) + "\n")]
        table = self.table(self.info(self.person(gps=self.gps(), wrist=wrist), corrections=[correction("wrist", DAY, "P01", 30)]))
        self.assertEqual(self.row(table, BASE + 60)["emp_hr_bpm"], 70.0)
        for minute in (BASE, BASE + 120):
            self.assertEqual(self.row(table, minute)["emp_hr_flag"], "missing:no_empatica_row")


def correction(source: str, day: str, pid: str | None, shift_s: int, removed: str | None = None, number: int = 0) -> Correction:
    return Correction(f"{abs(hash((source, day, pid, shift_s, number))):016x}"[:16], source, day, None if source == "air" else pid, shift_s,
                      "a made-up reason", "2031-06-05T10:00:00Z", removed)


class CorrectionTests(TableCase):
    def test_the_shifts_move_gps_wristband_and_air_but_never_the_eye_tracker(self):
        late_gps = self.gps("late.gpx", walk_points(BASE + 30 + 7200))                       # the phone wrote two hours too late
        wrist = self.band({BASE + 60: {"emp_hr_bpm": 77.0}})                                 # the band one minute too late
        air = self.air([(BASE + 3600, {"atmo_temp_c": 21.5}), (BASE + 3660, {"atmo_temp_c": 22.5})])     # the air sensor an hour too late
        weather = self.weather([(BASE, 7, {"tl": 15})])
        eye = self.export({"gaze.csv": gaze_table([(T0 + 40 * NS, 1)])})
        one = self.person("P01", gps=late_gps, wrist=wrist, air=air, weather=[weather], eye=eye)
        two = self.person("P02", gps=self.gps("on_time.gpx"), air=air, weather=[weather])
        used = [correction("gps", DAY, "P01", -3600), correction("gps", DAY, "P01", -3600, number=1), correction("wrist", DAY, "P01", -60),
                correction("air", DAY, None, -3600)]
        unused = [correction("gps", DAY, "P09", 60), correction("gps", "2031-06-04", "P01", 60), correction("air", "2031-06-04", None, 60),
                  correction("wrist", DAY, "P01", 600, removed="2031-06-06T08:00:00Z"), correction("eye", DAY, "P01", 3600)]
        info = self.info(one, two, corrections=used + unused)
        with mock.patch.object(study_readers, "read_air", wraps=study_readers.read_air) as read_air, \
                mock.patch.object(study_readers, "read_weather", wraps=study_readers.read_weather) as read_weather:
            table = self.table(info)
        self.assertEqual((read_air.call_count, read_weather.call_count), (1, 1))             # one file for everyone: read once
        self.assertEqual(table.corrections, used)
        self.assertEqual([(p.walk_first_s, p.walk_last_s) for p in table.participants], [(BASE + 30, BASE + 90)] * 2)
        self.assertEqual(table.participants[0].gps[0]["t_s"], BASE + 30)
        row = self.row(table, BASE)
        self.assertEqual((row["phase"], row["gps_n_fix"], row["emp_hr_bpm"], row["atmo_temp_c"], row["ref_tl_c"], row["neon_n_seconds"]),
                         ("walk", 30, 77.0, 21.5, 15.0, 1))
        self.assertEqual(self.row(table, BASE + 60)["atmo_temp_c"], 22.5)
        self.assertEqual(self.row(table, BASE, "P02")["atmo_temp_c"], 21.5)
        self.assertEqual(table.participants[0].first_gaze_ns, T0 + 40 * NS)
        self.assertEqual(table.participants[0].recording_start_ns, T0 - 5 * NS)

    def test_without_the_corrections_the_times_stay_as_written(self):
        table = self.table(self.info(self.person(gps=self.gps("late.gpx", walk_points(BASE + 7230)))))
        self.assertEqual(table.rows[2]["time_utc"], iso(BASE + 7200))

    def test_a_shift_by_seconds(self):
        air = self.air([(BASE, {"atmo_temp_c": 1.0}), (BASE + 60, {"atmo_temp_c": 2.0})])
        table = self.table(self.info(self.person(gps=self.gps(), air=air), corrections=[correction("air", DAY, None, 45)]))
        self.assertEqual([self.row(table, BASE + 60 * k)["atmo_temp_c"] for k in (-1, 0, 1)], [None, 1.0, 2.0])


class WeatherChoiceTests(TableCase):
    def chosen(self, stations: tuple = (), primary: int | None = None, rows: list | None = None):
        if rows is None:
            # station 5 has no value at all, 7 and 9 have a temperature
            rows = [(BASE, 5, {}), (BASE, 7, {"tl": 7}), (BASE, 9, {"tl": 9})]
        weather = [self.weather(rows)] if rows else []
        table = self.table(self.info(self.person(gps=self.gps(), weather=weather), weather_stations=stations, weather_primary=primary))
        notes = [n for n in table.notes if "weather" in n.lower()]
        return table.weather_station, self.row(table, BASE)["ref_tl_c"], notes

    def test_the_main_station_when_it_has_values(self):
        self.assertEqual(self.chosen((7, 9), 9), (9, 9.0, []))

    def test_the_first_listed_station_with_values_when_the_main_one_has_none(self):
        for primary in (5, 4):
            station, value, notes = self.chosen((5, 9, 7), primary)
            self.assertEqual((station, value), (9, 9.0))
            self.assertEqual(len(notes), 1)
            self.assertIn("9", notes[0])
            self.assertIn(str(primary), notes[0])

    def test_the_lowest_station_with_values_when_nothing_is_set(self):
        for stations, primary in (((), None), ((), 4), ((3, 5), None)):
            station, value, notes = self.chosen(stations, primary)
            self.assertEqual((station, value, len(notes)), (7, 7.0, 1))
            self.assertIn("7", notes[0])

    def test_listed_stations_without_a_main_one(self):
        station, value, notes = self.chosen((9, 7))
        self.assertEqual((station, value, len(notes)), (9, 9.0, 1))

    def test_one_station_and_nothing_set_needs_no_note(self):
        self.assertEqual(self.chosen(rows=[(BASE, 7, {"tl": 7})]), (7, 7.0, []))

    def test_any_value_counts(self):
        rows = [(BASE, 3, {"p": 960}), (BASE, 7, {"tl": 7})]
        self.assertEqual(self.chosen((3, 7), 3, rows)[:2], (3, None))

    def test_no_weather_at_all(self):
        station, value, notes = self.chosen((7,), 7, rows=[])
        self.assertEqual((station, value, len(notes)), (None, None, 1))

    def test_a_bad_weather_file_and_the_files_of_all_participants(self):
        first = self.weather([(BASE, 7, {"tl": 1})], "one.csv")
        second = self.weather([(BASE, 7, {"tl": 2}), (BASE + 600, 7, {"tl": 3, "so": 600})], "two.csv")
        bad = self.write("bad_weather.csv", "time;station\n")
        people = [self.person("P01", gps=self.gps(), weather=[first, bad]), self.person("P02", weather=[second]),         # P02 is not in the table
                  self.person("P03", gps=self.gps(), weather=[first])]
        with mock.patch.object(study_readers, "read_weather", wraps=study_readers.read_weather) as read:
            table = self.table(self.info(*people))
        self.assertEqual(read.call_count, 3)                                                          # each file once
        self.assertEqual(len([n for n in table.notes if "bad_weather.csv" in n]), 1)
        row = self.row(table, BASE, "P03")
        self.assertEqual((row["ref_tl_c"], row["ref_so_s"]), (1.0, 600.0))                           # a repeated station and time keeps the first


class RunningTests(TableCase):
    def study(self) -> StudyInfo:
        eye = self.export({"gaze.csv": gaze_table([(T0 + i * 5 * MS, 1) for i in range(500)])})
        wrist = self.band({BASE: {"emp_hr_bpm": 70}})
        air = self.air([(BASE, {"atmo_temp_c": 1.0})])
        weather = [self.weather([(BASE, 7, {"tl": 7})])]
        return self.info(self.person("P01", gps=self.gps(), eye=eye, wrist=wrist, air=air, weather=weather),
                         self.person("P02", gps=self.gps(), air=air, weather=weather))

    def test_progress_goes_up_to_everything(self):
        told: list = []
        with mock.patch.object(study_eye, "CHECK_ROWS", 100):
            study_table.build_table(self.study(), progress=lambda f, s: told.append((f, s)))
        fractions = [f for f, _ in told]
        self.assertEqual(fractions, sorted(fractions))
        self.assertEqual((fractions[0], fractions[-1]), (0.0, 1.0))
        self.assertTrue(all(s and str(self.dir) not in s for _, s in told))
        self.assertGreater(len(told), 10)

    def test_it_stops_when_asked_at_any_moment(self):
        info = self.study()
        asked: list = []
        with mock.patch.object(study_eye, "CHECK_ROWS", 100):
            study_table.build_table(info, cancelled=lambda: asked.append(1) is not None and False)
        self.assertGreater(len(asked), 10)
        for stop_at in range(1, len(asked) + 1):
            count: list = []

            def cancelled():
                count.append(1)
                return len(count) >= stop_at

            with mock.patch.object(study_eye, "CHECK_ROWS", 100), self.assertRaises(study_scan.StudyCancelled):
                study_table.build_table(info, cancelled=cancelled)
            self.assertEqual(len(count), stop_at)

    def test_an_unforeseen_error_of_a_reader_leaves_the_participant_in(self):
        with mock.patch.object(study_readers, "read_wrist", side_effect=KeyError("x")):
            table = self.table(self.study())
        self.assertEqual([p.pid for p in table.participants], ["P01", "P02"])
        self.assertEqual(len([n for n in table.notes if "unexpected error (KeyError)" in n]), 1)
        with mock.patch.object(study_readers, "read_gps", side_effect=MemoryError), self.assertRaises(MemoryError):
            study_table.build_table(self.study())

    def test_an_empty_study(self):
        table = self.table(self.info())
        self.assertEqual((table.rows, table.participants, table.weather_station, len(table.columns)), ([], [], None, 90))
        self.assertEqual(len(table.notes), 1)


class ScannedStudyTests(Folder):
    """The table of a made-up study folder as the study scan reads it."""

    def test_a_scanned_study_with_a_full_export(self):
        built = ss.build_study(self.dir, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", walk_min=3)])], full_zip=True)
        truth = built.person("P01")
        # the same export written again, to have what is in it
        made = synthetic.build_export_zip(truth.zip_path, seconds=truth.eye[1] - truth.eye[0], fps=5.0, start_ns=truth.eye[0] * NS, seed=1, deflate=False)
        info = study_scan.scan_study(self.dir)
        before = ss.snapshot(self.dir)
        table = study_table.build_table(info)
        self.assertEqual(ss.snapshot(self.dir), before)
        self.assertEqual(table.notes, [])
        self.assertEqual(table.weather_station, ss.STATION)
        first, last = truth.start_s // 60 * 60, (truth.end_s - 1) // 60 * 60
        self.assertEqual([r["time_utc"] for r in table.rows], [iso(m) for m in range(first - 300, last + 301, 60)])
        (p,) = table.participants
        self.assertEqual((p.recording_id, p.n_gaze, p.walk_first_s, p.walk_last_s, p.walk_n_fix),
                         (made["recording_id"], made["n_gaze"], truth.start_s, truth.end_s - 1, len(truth.points)))
        seconds: dict = {}                                                       # minute -> the seconds with gaze
        for t in made["gaze_ns"]:
            seconds.setdefault(t // NS // 60 * 60, set()).add(t // NS)
        for row in table.rows:
            minute = calendar.timegm(time.strptime(row["time_utc"], "%Y-%m-%dT%H:%M:%SZ"))
            if minute not in seconds:
                self.assertIsNone(row["neon_n_seconds"])
                continue
            self.assertEqual(row["neon_n_seconds"], len(seconds[minute]))
            self.assertEqual(row["neon_n_worn_samples"], sum(w for t, w in zip(made["gaze_ns"], made["gaze_worn"]) if t // NS // 60 * 60 == minute))
            for name, events, key in (("neon_n_blinks", made["blinks"], "start_ns"), ("neon_n_fixations", made["fixations"], "start_ns"),
                                      ("neon_n_saccades", made["saccades"], "start_ns"), ("neon_n_events", made["events"], "t_ns")):
                self.assertEqual(row[name], sum(1 for e in events if e[key] // NS // 60 * 60 == minute), name)
        walking = [r for r in table.rows if r["phase"] == "walk"]
        self.assertTrue(all(r["emp_hr_bpm"] is not None and r["atmo_temp_c"] == 8.5 and r["ref_tl_c"] == 7.5 and r["gps_n_fix"] > 0 for r in walking))
        self.assertEqual(sum(r["gps_n_fix"] for r in table.rows), len(truth.points))


# ================================================================================================================== rules of the modules
class ModuleRules(unittest.TestCase):
    def test_no_qt_no_numpy_plain_text_and_small(self):
        for name in ("study_eye.py", "study_table.py"):
            with self.subTest(name=name):
                source = (ROOT / "gazewake_qt" / name).read_bytes()
                self.assertTrue(source.isascii())
                self.assertNotIn(b"\r", source)
                self.assertLess(len(source), 200_000)
                names = set()
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Import):
                        names |= {a.name.split(".")[0] for a in node.names}
                    elif isinstance(node, ast.ImportFrom) and not node.level:
                        names.add(node.module.split(".")[0])
                self.assertEqual({n for n in names if n not in sys.stdlib_module_names} - {"gazewake"}, set())
                self.assertFalse(names & {"urllib", "http", "socket", "ssl", "subprocess"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
