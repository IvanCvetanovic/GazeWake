"""Tests of what the study folder is given back: the time corrections (gazewake_qt/study_corrections.py), the study database (study_db.py) and the export
(study_export.py), and the whole way from a study with a wrong clock to the viewer. All data are made up while the tests run, in temporary folders; the
expected values are written down here or worked out here.

    python -I -B -X utf8 tests/test_study_store.py
"""
from __future__ import annotations

import ast
import calendar
import contextlib
import csv
import dataclasses
import io
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _folder in (str(ROOT), str(ROOT / "tests")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import study_synthetic as ss  # noqa: E402
import synthetic  # noqa: E402

from gazewake import annotations as notes_store  # noqa: E402
from gazewake import session, urbanheat  # noqa: E402
from gazewake_qt import study_corrections, study_db, study_export, study_scan, study_table  # noqa: E402
from gazewake_qt.study_model import Column, Correction, StudyError, StudyInfo, StudySettings, StudyTable, TableParticipant  # noqa: E402

NS = 1_000_000_000
D1, D2 = "2031-03-04", "2031-03-05"
BASE = calendar.timegm((2031, 3, 4, 9, 0, 0, 0, 0, 0))          # 10:00 on the clock in Vienna
NOW = calendar.timegm((2031, 3, 6, 8, 0, 0, 0, 0, 0))
NOW_TEXT = "2031-03-06T08:00:00Z"
NAMES = [column.name for column in study_table.COLUMNS]
SQL_KIND = {"text": "TEXT", "int": "INTEGER", "real": "REAL"}


def utc(t: int) -> str:
    return ss.utc_text(t)


class Case(unittest.TestCase):
    """A temporary folder with the study some levels down (an older program's files are looked for a few folders upwards: that stays inside)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gazewake-store-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.root = self.tmp / "x" / "y" / "z" / "study"
        self.root.mkdir(parents=True)
        self.own = self.root / "_gazewake"

    def write(self, path: Path, data="x\n") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def junction(self, target: Path, link: Path) -> None:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, AttributeError, OSError) as e:
            self.skipTest(f"junctions cannot be made here ({type(e).__name__})")
        self.addCleanup(os.rmdir, link)                      # removes the junction only, before the temporary folder is cleared

    def refused(self, action, *words: str) -> str:
        with self.assertRaises(StudyError) as caught:
            action()
        text = str(caught.exception)
        for word in words:
            self.assertIn(word, text)
        self.assertNotIn(str(self.tmp), text)
        self.assertNotIn(self.tmp.name, text)
        return text


def outside_own(found: dict) -> dict:
    """A snapshot without the folder _gazewake and what is in it."""
    return {name: entry for name, entry in found.items() if name != "_gazewake" and not name.startswith("_gazewake" + os.sep)}


# ================================================================================================================== the time corrections
class CorrectionCase(Case):
    @property
    def file(self) -> Path:
        return self.own / "corrections.json"

    def add(self, source="gps", day=D1, pid="P01", shift_s=-7200, reason="The phone clock was ahead", now=NOW) -> Correction:
        return study_corrections.add(self.root, source, day, pid, shift_s, reason, now=now)

    def record(self, **changes) -> dict:
        value = {"id": "0123456789abcdef", "source": "gps", "day": D1, "pid": "P01", "shift_s": 60, "reason": "r", "made_utc": NOW_TEXT, "removed_utc": None}
        value.update(changes)
        return value


class AddingAndRemoving(CorrectionCase):
    def test_a_study_without_corrections(self):
        before = ss.snapshot(self.root)
        self.assertEqual(study_corrections.load(self.root), [])
        self.own.mkdir()
        self.assertEqual(study_corrections.load(str(self.root)), [])
        self.assertEqual(study_corrections.load(self.root / "nothing"), [])
        self.assertEqual(list(before), ["."])

    def test_the_place_of_the_file(self):
        self.assertEqual(study_corrections.path_of(self.root), os.path.join(str(self.root), "_gazewake", "corrections.json"))
        self.assertEqual(study_corrections.path_of("abc"), os.path.join("abc", "_gazewake", "corrections.json"))

    def test_an_added_correction_is_written_as_specified(self):
        made = self.add(reason="  The phone clock was ahead  ")
        self.assertRegex(made.id, r"\A[0-9a-f]{16}\Z")
        self.assertEqual(made, Correction(made.id, "gps", D1, "P01", -7200, "The phone clock was ahead", NOW_TEXT, None))
        data = self.file.read_bytes()
        self.assertEqual(json.loads(data.decode("utf-8")), {"version": 1, "corrections": [
            {"id": made.id, "source": "gps", "day": D1, "pid": "P01", "shift_s": -7200, "reason": "The phone clock was ahead", "made_utc": NOW_TEXT,
             "removed_utc": None}]})
        self.assertNotIn(b"\r", data)
        self.assertEqual(study_corrections.load(self.root), [made])
        self.assertEqual(os.listdir(self.own), ["corrections.json"])                          # no lock file and no temporary file stays

    def test_several_keep_their_order_and_have_their_own_numbers(self):
        first = self.add()
        second = self.add("air", pid=None, shift_s=90, reason="Uhr ging nach \u2013 \u00fcberpr\u00fcft")
        third = self.add("wrist", D2, "P100", 1, "again")
        self.assertEqual(study_corrections.load(self.root), [first, second, third])
        self.assertEqual(len({first.id, second.id, third.id}), 3)
        self.assertIsNone(second.pid)
        self.assertIn("\u00fcberpr\u00fcft".encode("utf-8"), self.file.read_bytes())           # the person's words as they are, in UTF-8

    def test_a_number_that_is_taken_is_not_used_again(self):
        first = self.add()
        with mock.patch.object(study_corrections.secrets, "token_hex", side_effect=[first.id, first.id, "00000000000000aa"]):
            self.assertEqual(self.add(shift_s=5).id, "00000000000000aa")

    def test_without_a_given_time_the_clock_of_the_pc_is_used(self):
        with mock.patch.object(study_corrections.time, "time", return_value=NOW + 0.9):
            made = self.add(now=None)
            self.assertEqual(made.made_utc, NOW_TEXT)
            self.assertEqual(study_corrections.remove(self.root, made.id).removed_utc, NOW_TEXT)

    def test_the_limits_that_are_allowed(self):
        self.assertEqual(self.add(shift_s=86400).shift_s, 86400)
        self.assertEqual(self.add(shift_s=-86400).shift_s, -86400)
        self.assertEqual(len(self.add(reason=" " + "r" * 500 + " ").reason), 500)
        self.assertEqual(self.add("air", "2032-02-29", None, 1, "a").day, "2032-02-29")
        self.assertEqual(len(study_corrections.load(self.root)), 4)

    def test_values_that_cannot_be_used_are_refused_and_nothing_is_made(self):
        bad = {"source": ["eye", "weather", "", "GPS", None, 1, ["gps"]],
               "day": ["2031-3-4", "20310304", "2031-02-30", "2031-13-01", "2031-W10-1", "", None, 20310304, D1 + " ", "\u0662031-03-04"],
               "pid": [None, "", "P1", "p01", "01", "P01 ", "P0x", 1, "P\u0660\u0661"],
               "shift_s": [0, True, False, 1.5, 60.0, "60", None, 86401, -86401],
               "reason": ["", "   ", None, 5, "r" * 501, "two\nlines", "a\tb", "a\x00b", "a\x7fb", "a\u2028b", "a\x85b", "half \udcff"]}
        for name, values in bad.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    self.refused(lambda: self.add(**{name: value}))
        self.refused(lambda: self.add("air", pid="P01"), "no participant number")
        self.refused(lambda: self.add("wrist", pid=None), "P01")
        self.assertEqual(list(ss.snapshot(self.root)), ["."])

    def test_the_sentences_about_wrong_values(self):
        self.refused(lambda: self.add("eye"), "phone GPS, the wristband and the air sensor")
        self.refused(lambda: self.add(shift_s=0), "changes nothing")
        self.refused(lambda: self.add(shift_s=90000), "at most 24 hours")
        self.refused(lambda: self.add(reason=" "), "why")
        self.refused(lambda: self.add(day="4.3.2031"), "year-month-day")

    def test_taking_a_correction_back_keeps_it_as_history(self):
        first, second = self.add(), self.add(shift_s=60)
        removed = study_corrections.remove(self.root, first.id, now=NOW + 60)
        self.assertEqual(removed, dataclasses.replace(first, removed_utc="2031-03-06T08:01:00Z"))
        records = study_corrections.load(self.root)
        self.assertEqual(records, [removed, second])
        self.assertEqual(study_corrections.active(records), [second])
        self.assertEqual(os.listdir(self.own), ["corrections.json"])

    def test_an_unknown_or_removed_correction_cannot_be_taken_back(self):
        self.refused(lambda: study_corrections.remove(self.root, "0123456789abcdef"), "not among")
        self.assertFalse(self.own.exists())                                       # nothing is made for a correction that is not there
        made = self.add()
        study_corrections.remove(self.root, made.id, now=NOW)
        data = self.file.read_bytes()
        self.refused(lambda: study_corrections.remove(self.root, made.id), "already taken back")
        self.refused(lambda: study_corrections.remove(self.root, "ffffffffffffffff"), "not among")
        self.refused(lambda: study_corrections.remove(self.root, None), "not among")
        self.assertEqual(self.file.read_bytes(), data)

    def test_the_shift_in_words(self):
        for seconds, words in ((7200, "2 hours later"), (-7200, "2 hours earlier"), (3600, "1 hour later"), (5400, "1 hour 30 minutes later"),
                               (-45, "45 seconds earlier"), (1, "1 second later"), (60, "1 minute later"), (-3661, "1 hour 1 minute 1 second earlier"),
                               (7205, "2 hours 5 seconds later"), (86400, "24 hours later"), (150, "2 minutes 30 seconds later")):
            self.assertEqual(study_corrections.shift_text(seconds), words)


class TheFileOfCorrections(CorrectionCase):
    def broken(self, data) -> str:
        """The file with this content: every function refuses it, and it stays as it is."""
        self.write(self.file, data)
        before = ss.snapshot(self.root)
        text = self.refused(lambda: study_corrections.load(self.root), "_gazewake/corrections.json", "left untouched")
        self.refused(self.add, "left untouched")
        self.refused(lambda: study_corrections.remove(self.root, "0123456789abcdef"), "left untouched")
        after = ss.snapshot(self.root)
        self.assertEqual(outside_own(after), outside_own(before))
        self.assertEqual(self.file.read_bytes(), data if isinstance(data, bytes) else data.encode("utf-8"))
        self.assertEqual(os.listdir(self.own), ["corrections.json"])
        return text

    def whole(self, *records, **other) -> str:
        return json.dumps({"version": 1, "corrections": list(records), **other})

    def test_a_good_file_written_by_hand_is_read(self):
        self.write(self.file, b"\xef\xbb\xbf" + self.whole(self.record(), self.record(id="a" * 16, source="air", pid=None, removed_utc=NOW_TEXT)).encode())
        records = study_corrections.load(self.root)
        self.assertEqual([(c.id, c.source, c.pid, c.removed_utc) for c in records], [("0123456789abcdef", "gps", "P01", None),
                                                                                     ("a" * 16, "air", None, NOW_TEXT)])
        self.assertEqual(study_corrections.active(records), records[:1])

    def test_files_that_cannot_be_used(self):
        good = self.record()
        cases = {"empty": "", "no JSON": "{", "bytes": b"\xff\xfe\x00\x00", "a list": "[]", "nothing": "null", "no version": '{"corrections": []}',
                 "version 2": '{"version": 2, "corrections": []}', "version true": '{"version": true, "corrections": []}',
                 "version text": '{"version": "1", "corrections": []}', "version 1.0": '{"version": 1.0, "corrections": []}',
                 "no list": '{"version": 1}', "not a list": '{"version": 1, "corrections": {}}', "more": self.whole(extra=1),
                 "twice the same name": '{"version": 1, "corrections": [], "corrections": []}', "too deep": "[" * 100000,
                 "a number that is none": self.whole(good).replace("60", "NaN"), "the same id twice": self.whole(good, self.record(shift_s=1)),
                 "too large": '{"version": 1, "corrections": []' + " " * (1 << 20) + "}"}
        for name, data in cases.items():
            with self.subTest(name):
                self.broken(data)

    def test_one_wrong_entry_spoils_the_file(self):
        missing = {key: value for key, value in self.record().items() if key != "removed_utc"}
        wrong = [None, "text", missing, dict(self.record(), note="x"), self.record(id="0123456789ABCDEF"), self.record(id="123"), self.record(id=None),
                 self.record(source="eye"), self.record(day="2031-02-30"), self.record(pid=None), self.record(source="air"), self.record(pid="p01"),
                 self.record(shift_s=0), self.record(shift_s=True), self.record(shift_s=60.0), self.record(shift_s="60"), self.record(shift_s=10 ** 30),
                 self.record(reason=""), self.record(reason="a\nb"), self.record(reason=None), self.record(made_utc="2031-03-06 08:00:00"),
                 self.record(made_utc=None), self.record(made_utc="2031-13-06T08:00:00Z"), self.record(removed_utc=""), self.record(removed_utc=5)]
        for entry in wrong:
            with self.subTest(entry=entry):
                text = self.broken(self.whole(self.record(id="f" * 16), entry))
                self.assertIn("entry number 2", text)

    def test_a_folder_in_the_place_of_the_file(self):
        self.file.mkdir(parents=True)
        self.refused(lambda: study_corrections.load(self.root), "not a file", "left untouched")
        self.refused(self.add, "not a file")

    def test_a_file_that_cannot_be_opened(self):
        self.add()
        with mock.patch("builtins.open", side_effect=PermissionError("secret")):
            text = self.refused(lambda: study_corrections.load(self.root), "could not be opened", "left untouched")
        self.assertNotIn("secret", text)

    def test_the_list_is_read_again_while_the_lock_is_held(self):
        """Another window saves between this one's look and its save: both corrections stay."""
        first = self.add()
        other = self.record(id="b" * 16, shift_s=5)
        acquire = notes_store.SaveLock.acquire

        def meanwhile(lock):
            data = json.loads(self.file.read_text(encoding="utf-8"))
            data["corrections"].append(other)
            self.file.write_text(json.dumps(data), encoding="utf-8")
            return acquire(lock)

        with mock.patch.object(notes_store.SaveLock, "acquire", meanwhile):
            mine = self.add(shift_s=7)
        self.assertEqual([c.id for c in study_corrections.load(self.root)], [first.id, "b" * 16, mine.id])

    def test_a_save_waits_for_another_one_and_gives_up_in_plain_words(self):
        self.add()
        data = self.file.read_bytes()
        other = notes_store.SaveLock(self.own / "corrections.json.lock")
        self.assertTrue(other.acquire())
        try:
            with mock.patch.object(notes_store, "SAVE_LOCK_WAIT_S", 0.05):
                self.refused(self.add, "Another GazeWake window", "correction")
        finally:
            other.release()
        self.assertEqual(self.file.read_bytes(), data)
        self.add()
        self.assertEqual(len(study_corrections.load(self.root)), 2)

    def test_a_save_that_fails_changes_nothing(self):
        made = self.add()
        before = ss.snapshot(self.root)
        with mock.patch.object(study_corrections, "atomic_write", side_effect=PermissionError("secret")):
            for action in (self.add, lambda: study_corrections.remove(self.root, made.id)):
                text = self.refused(action, "could not be saved", "Nothing was changed")
                self.assertNotIn("secret", text)
        with mock.patch("os.replace", side_effect=OSError("disk full")):             # the real writer: its temporary file goes away again
            self.refused(self.add, "could not be saved")
        self.assertEqual(outside_own(ss.snapshot(self.root)), outside_own(before))
        self.assertEqual(os.listdir(self.own), ["corrections.json"])
        self.assertEqual(study_corrections.load(self.root), [made])

    def test_a_list_that_would_become_too_large_is_not_saved(self):
        self.add()
        data = self.file.read_bytes()
        with mock.patch.object(study_corrections, "MAX_FILE_BYTES", len(data) + 20):
            self.refused(self.add, "is full", "Nothing was saved")
            self.assertEqual(len(study_corrections.load(self.root)), 1)
        self.assertEqual(self.file.read_bytes(), data)

    def test_a_study_folder_that_cannot_be_written_into(self):
        gone = self.tmp / "gone"
        for root in (gone, self.write(self.tmp / "a_file")):
            self.refused(lambda: study_corrections.add(root, "gps", D1, "P01", 5, "r"), "not found")
        self.assertFalse(gone.exists())
        for root in ("", "  ", None, 5, "bad\0name"):
            self.refused(lambda: study_corrections.add(root, "gps", D1, "P01", 5, "r"))
        self.write(self.own, "a file where the folder belongs")
        self.refused(self.add, "_gazewake")
        self.assertEqual(self.own.read_text(), "a file where the folder belongs")

    def test_a_network_folder_is_refused_before_the_file_system_is_asked(self):
        path = r"\\server\share\study"
        with mock.patch("os.lstat", side_effect=AssertionError), mock.patch("os.mkdir", side_effect=AssertionError), \
                mock.patch("os.path.isdir", side_effect=AssertionError):
            for action in (lambda: study_corrections.load(path), lambda: study_corrections.add(path, "gps", D1, "P01", 5, "r"),
                           lambda: study_corrections.remove(path, "0123456789abcdef")):
                self.assertNotIn("server", self.refused(action, "network"))

    def test_a_linked_folder_is_never_followed(self):
        outside = self.tmp / "outside"
        made = self.record()
        self.write(outside / "corrections.json", self.whole(made))
        self.junction(outside, self.own)
        before = ss.snapshot(outside)
        for action in (lambda: study_corrections.load(self.root), self.add, lambda: study_corrections.remove(self.root, made["id"]),
                       lambda: study_corrections.own_folder(self.root)):
            self.refused(action, "link")
        self.assertEqual(ss.snapshot(outside), before)

    def test_a_linked_file_is_never_followed(self):
        outside = self.write(self.tmp / "outside.json", self.whole())
        self.own.mkdir()
        try:
            os.symlink(outside, self.file)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"symbolic links cannot be made here ({type(e).__name__})")
        self.refused(lambda: study_corrections.load(self.root), "link")
        self.refused(self.add, "link")
        self.assertEqual(outside.read_text(), self.whole())


# ================================================================================================================== a table written down by hand
def made_row(**values) -> dict:
    row = dict.fromkeys(NAMES)
    row.update(values)
    return row


def fix(t: int, lat: float, lon: float, raw: int = 1, **values) -> dict:
    out = {"t_s": t, "lat": lat, "lon": lon, "ele_m": None, "speed_ms": None, "course_deg": None, "hacc_m": None, "vacc_m": None, "n_raw": raw}
    out.update(values)
    return out


def made_table() -> StudyTable:
    people = [
        TableParticipant("P01", D1, recording_id="made-up-recording-1", recording_start_ns=BASE * NS + 123_456_789, recording_duration_ns=600 * NS + 7,
                         first_gaze_ns=BASE * NS + 2 * NS + 1, last_gaze_ns=BASE * NS + 590 * NS + 999, n_gaze=117600, wrist_id="synthetic-band-1",
                         walk_first_s=BASE + 5, walk_last_s=BASE + 65, walk_n_fix=2,
                         gps=[fix(BASE + 5, 10.5, 20.25, ele_m=101.5, speed_ms=0.0, course_deg=359.5, hacc_m=4.0, vacc_m=3.0),
                              fix(BASE + 65, 10.75, 20.5, raw=2)]),
        # an export without a recording id, and a recording that two folders hold
        TableParticipant("P02", D1, recording_start_ns=BASE * NS, recording_duration_ns=60 * NS, n_gaze=0, walk_first_s=BASE + 100, walk_last_s=BASE + 200,
                         walk_n_fix=1, gps=[fix(BASE + 100, -10.5, -20.25)]),
        TableParticipant("P03", D2, walk_first_s=BASE + 86400, walk_last_s=BASE + 86500, walk_n_fix=0),             # no eye tracker
        TableParticipant("P04", D2, recording_id="made-up-recording-1", recording_start_ns=BASE * NS, recording_duration_ns=NS, first_gaze_ns=None,
                         walk_first_s=BASE + 86400, walk_last_s=BASE + 86500, walk_n_fix=0),
    ]
    rows = [
        made_row(participant="P01", date=D1, time_local="2031-03-04T10:00:00+01:00", time_utc="2031-03-04T09:00:00Z", phase="walk", walk_min=0,
                 gps_lat=10.5, gps_n_fix=1, gps_cum_dist_m=0.0, emp_hr_bpm=80.5, emp_hr_flag="", atmo_charging="", atmo_f_pm_on=1, ref_tl_c=-3.25,
                 neon_n_blinks=0),
        made_row(participant="P01", date=D1, time_local="2031-03-04T10:01:00+01:00", time_utc="2031-03-04T09:01:00Z", phase="post", walk_min=1,
                 gps_n_fix=0, emp_hr_flag="missing:no_empatica_row", emp_activity_class="=walking", atmo_motion_raw='a,"b";c', atmo_phone_gps="caf\u00e9",
                 atmo_status_flags=0, ref_cglo_wm2=0.1 + 0.2),
        made_row(participant="P02", date=D1, time_local="2031-03-04T09:55:00+01:00", time_utc="2031-03-04T08:55:00Z", phase="pre", walk_min=-5,
                 gps_n_fix=0),
    ]
    corrections = [Correction("0123456789abcdef", "gps", D1, "P01", -7200, "The phone clock was two hours ahead", NOW_TEXT),
                   Correction("fedcba9876543210", "air", D1, None, 90, "Its clock was behind", "2031-03-06T08:05:00Z")]
    return StudyTable(columns=list(study_table.COLUMNS), rows=rows, participants=people, corrections=corrections, weather_station=99999,
                      notes=["P05 (4 Mar 2031) is not in the table, because the walk is not known.", "A second note."], local_tz="Europe/Vienna", pad_min=5)


def query(path, sql: str, *values) -> list:
    with contextlib.closing(sqlite3.connect(path)) as con:
        return con.execute(sql, values).fetchall()


# ================================================================================================================== the database
class DatabaseCase(Case):
    def setUp(self):
        super().setUp()
        self.own.mkdir()
        self.path = self.own / "study.sqlite"

    def save(self, table: StudyTable | None = None, descriptions: dict | None = None, mark: str = "made-up-mark") -> StudyTable:
        table = made_table() if table is None else table
        study_db.write_database(self.path, table, descriptions, mark)
        return table


class WritingTheDatabase(DatabaseCase):
    def test_the_name_and_place(self):
        self.assertEqual(study_db.DATABASE_NAME, "study.sqlite")
        self.assertEqual(study_db.database_path(self.root), os.path.join(str(self.root), "_gazewake", "study.sqlite"))

    def test_the_tables_and_their_columns(self):
        self.save()
        found = {name: [(r[1], r[2]) for r in query(self.path, f"PRAGMA table_info({name})")]
                 for (name,) in query(self.path, "SELECT name FROM sqlite_master WHERE type = 'table'")}
        text = lambda *names: [(n, "TEXT") for n in names]                      # noqa: E731
        real = lambda *names: [(n, "REAL") for n in names]                      # noqa: E731
        whole = lambda *names: [(n, "INTEGER") for n in names]                  # noqa: E731
        self.assertEqual(found, {
            "participant": text("participant_id", "study_day", "empatica_id", "neon_recording_id", "wrist", "note"),
            "walk": text("participant_id", "first_fix_utc", "last_fix_utc") + whole("n_fix"),
            "gps_fix": text("participant_id", "t_utc") + real("lat", "lon", "ele_m", "speed_ms", "course_deg", "hacc_m", "vacc_m") + whole("n_raw"),
            "neon_recording": text("recording_id", "participant_id", "source_logical_id") + whole("start_ns") + text("start_utc") + whole("end_ns")
                              + text("end_utc") + whole("first_gaze_ns", "last_gaze_ns", "n_gaze") + real("duration_s")
                              + text("app_version", "data_format_version"),
            "data_dictionary": text("table_name", "column_name", "unit", "description", "rule"),
            "analysis_minute": [(c.name, SQL_KIND[c.kind]) for c in study_table.COLUMNS],
            "db_info": text("key", "value")})
        self.assertEqual(len(found["analysis_minute"]), 90)
        self.assertEqual(query(self.path, "SELECT type FROM sqlite_master WHERE type IN ('view', 'trigger')"), [])

    def test_the_keys_and_the_journal_mode(self):
        self.save()
        indexes = {tuple(r[2] for r in query(self.path, f"PRAGMA index_info({index[1]})")): index[2]
                   for table in ("analysis_minute", "participant", "walk", "gps_fix", "neon_recording", "db_info")
                   for index in query(self.path, f"PRAGMA index_list({table})")}
        self.assertEqual(indexes, {("participant", "time_utc"): 1, ("participant_id",): 1, ("participant_id", "t_utc"): 1, ("key",): 1})
        self.assertEqual(query(self.path, "PRAGMA index_list(neon_recording)"), [])             # a copied recording may be there twice
        self.assertEqual(query(self.path, "PRAGMA journal_mode"), [("delete",)])
        self.assertEqual(self.path.read_bytes()[18:20], b"\x01\x01")                            # 2 would be the log file mode (WAL)
        self.assertEqual(os.listdir(self.own), ["study.sqlite"])

    def test_the_people_walks_and_recordings(self):
        self.save()
        self.assertEqual(query(self.path, "SELECT * FROM participant"), [
            ("P01", D1, "synthetic-band-1", "made-up-recording-1", None, None), ("P02", D1, None, None, None, None), ("P03", D2, None, None, None, None),
            ("P04", D2, None, "made-up-recording-1", None, None)])
        self.assertEqual(query(self.path, "SELECT * FROM walk ORDER BY participant_id")[:2], [
            ("P01", "2031-03-04T09:00:05Z", "2031-03-04T09:01:05Z", 2), ("P02", "2031-03-04T09:01:40Z", "2031-03-04T09:03:20Z", 1)])
        self.assertEqual(query(self.path, "SELECT * FROM gps_fix ORDER BY participant_id, t_utc"), [
            ("P01", "2031-03-04T09:00:05Z", 10.5, 20.25, 101.5, 0.0, 359.5, 4.0, 3.0, 1),
            ("P01", "2031-03-04T09:01:05Z", 10.75, 20.5, None, None, None, None, None, 2),
            ("P02", "2031-03-04T09:01:40Z", -10.5, -20.25, None, None, None, None, None, 1)])
        start = BASE * NS + 123_456_789
        self.assertEqual(query(self.path, "SELECT * FROM neon_recording ORDER BY participant_id"), [
            ("made-up-recording-1", "P01", None, start, "2031-03-04T09:00:00Z", start + 600 * NS + 7, "2031-03-04T09:10:00Z", BASE * NS + 2 * NS + 1,
             BASE * NS + 590 * NS + 999, 117600, (600 * NS + 7) / NS, None, None),
            (None, "P02", None, BASE * NS, "2031-03-04T09:00:00Z", (BASE + 60) * NS, "2031-03-04T09:01:00Z", None, None, 0, 60.0, None, None),
            ("made-up-recording-1", "P04", None, BASE * NS, "2031-03-04T09:00:00Z", (BASE + 1) * NS, "2031-03-04T09:00:01Z", None, None, None, 1.0, None,
             None)])

    def test_the_minutes_keep_empty_apart_from_zero(self):
        self.save()
        rows = query(self.path, "SELECT participant, walk_min, gps_n_fix, gps_cum_dist_m, gps_dist_m, neon_n_blinks, emp_hr_flag, atmo_charging, "
                                "atmo_status_flags, ref_cglo_wm2, atmo_phone_gps, emp_activity_class FROM analysis_minute ORDER BY rowid")
        self.assertEqual(rows, [("P01", 0, 1, 0.0, None, 0, "", "", None, None, None, None),
                                ("P01", 1, 0, None, None, None, "missing:no_empatica_row", None, 0, 0.30000000000000004, "caf\u00e9", "=walking"),
                                ("P02", -5, 0, None, None, None, None, None, None, None, None, None)])
        kinds = query(self.path, "SELECT typeof(walk_min), typeof(gps_cum_dist_m), typeof(emp_hr_flag), typeof(gps_dist_m) FROM analysis_minute ORDER BY rowid")
        self.assertEqual(kinds[0], ("integer", "real", "text", "null"))

    def test_the_dictionary_takes_given_descriptions_first(self):
        self.save(descriptions={"ref_tl_c": ("K", "An older description"), "unknown_column": ("x", "not a column of the table")})
        rows = query(self.path, "SELECT table_name, column_name, unit, description, rule FROM data_dictionary ORDER BY rowid")
        self.assertEqual([r[1] for r in rows], NAMES)
        self.assertEqual({(r[0], r[4]) for r in rows}, {("analysis_minute", None)})
        by_name = {r[1]: (r[2], r[3]) for r in rows}
        self.assertEqual(by_name["ref_tl_c"], ("K", "An older description"))
        for column in study_table.COLUMNS:
            if column.name != "ref_tl_c":
                self.assertEqual(by_name[column.name], (column.unit, column.description))

    def test_what_the_database_says_about_itself(self):
        before = utc(NOW)
        with mock.patch.object(study_db.time, "time", return_value=NOW + 0.5):
            table = self.save(mark="abc123")
        about = dict(query(self.path, "SELECT key, value FROM db_info"))
        self.assertEqual(sorted(about), ["built_utc", "corrections", "fingerprint", "local_tz", "notes", "pad_min", "program", "weather_station"])
        self.assertEqual((about["fingerprint"], about["built_utc"], about["local_tz"], about["pad_min"], about["weather_station"]),
                         ("abc123", before, "Europe/Vienna", "5", "99999"))
        self.assertTrue(about["program"].startswith("GazeWake "))
        self.assertEqual(json.loads(about["notes"]), table.notes)
        self.assertEqual(json.loads(about["corrections"])[1], {"id": "fedcba9876543210", "source": "air", "day": D1, "pid": None, "shift_s": 90,
                                                               "reason": "Its clock was behind", "made_utc": "2031-03-06T08:05:00Z", "removed_utc": None})

    def test_a_character_that_cannot_be_saved_becomes_a_question_mark(self):
        table = made_table()
        table.participants[0].recording_id = "half\udcffid"
        table.notes = ["a file named x\udcff.gpx"]
        self.save(table)
        self.assertEqual(query(self.path, "SELECT neon_recording_id FROM participant WHERE participant_id = 'P01'"), [("half?id",)])
        self.assertEqual(study_db.load_table(self.path).notes, ["a file named x\udcff.gpx"])

    def test_a_failed_writing_leaves_the_old_database_and_nothing_else(self):
        self.save()
        old = self.path.read_bytes()
        twice = made_table()
        twice.participants.append(dataclasses.replace(twice.participants[0]))
        minute = made_table()
        minute.rows.append(dict(minute.rows[0]))
        huge = made_table()
        huge.rows[0]["walk_min"] = 10 ** 30
        for name, table in (("a participant twice", twice), ("a minute twice", minute), ("a number too large", huge)):
            with self.subTest(name):
                self.refused(lambda: self.save(table), "could not be saved", "study.sqlite")
                self.assertEqual((self.path.read_bytes(), os.listdir(self.own)), (old, ["study.sqlite"]))
        for failure, expected in ((PermissionError("secret"), StudyError), (MemoryError(), MemoryError), (KeyboardInterrupt(), KeyboardInterrupt)):
            with self.subTest(failure=type(failure).__name__):
                with mock.patch.object(study_db.study_corrections, "replace_file", side_effect=failure), self.assertRaises(expected):
                    self.save()
                self.assertEqual((self.path.read_bytes(), os.listdir(self.own)), (old, ["study.sqlite"]))
        self.refused(lambda: study_db.write_database(self.tmp / "nowhere" / "study.sqlite", made_table(), None, "m"), "could not be saved")

    @unittest.skipUnless(os.name == "nt", "only Windows keeps an open file from being replaced")
    def test_a_database_held_open_by_another_program(self):
        self.save()
        old = self.path.read_bytes()
        with open(self.path, "rb"):
            self.refused(self.save, "could not be saved", "no other program")
        self.assertEqual((self.path.read_bytes(), os.listdir(self.own)), (old, ["study.sqlite"]))


class ReadingTheDatabase(DatabaseCase):
    def test_the_table_comes_back_as_it_was(self):
        table = self.save()
        before = ss.snapshot(self.tmp)
        loaded = study_db.load_table(self.path)
        self.assertEqual(ss.snapshot(self.tmp), before)
        self.assertEqual(loaded.columns, list(study_table.COLUMNS))
        self.assertEqual(loaded.rows, table.rows)
        self.assertEqual([[type(v) for v in row.values()] for row in loaded.rows], [[type(row[n]) for n in NAMES] for row in table.rows])
        self.assertEqual(loaded.participants, table.participants)
        self.assertEqual(loaded.corrections, table.corrections)
        self.assertEqual((loaded.notes, loaded.weather_station, loaded.local_tz, loaded.pad_min), (table.notes, 99999, "Europe/Vienna", 5))
        self.assertEqual(loaded, table)

    def test_an_empty_table_without_a_station(self):
        table = self.save(StudyTable(columns=list(study_table.COLUMNS), local_tz="UTC", pad_min=0))
        self.assertEqual(study_db.load_table(str(self.path)), table)

    def test_files_that_are_no_study_database(self):
        older = self.tmp / "older.sqlite"
        synthetic.build_urban_heat_db(older)
        cases = {"text": self.write(self.tmp / "text.sqlite", "not a database " * 100), "empty": self.write(self.tmp / "empty.sqlite", b""),
                 "the older program's": older, "a folder": self.own}
        for name, path in cases.items():
            with self.subTest(name):
                before = ss.snapshot(self.tmp)
                self.refused(lambda: study_db.load_table(path), "study database")
                self.assertEqual(ss.snapshot(self.tmp), before)
        self.refused(lambda: study_db.load_table(self.tmp / "absent.sqlite"), "not found")
        self.assertFalse((self.tmp / "absent.sqlite").exists())
        self.refused(lambda: study_db.load_table(r"\\server\share\study.sqlite"), "study database")

    def test_a_database_that_was_changed(self):
        changes = {"a column gone": "ALTER TABLE analysis_minute DROP COLUMN ref_ff_ms",
                   "a column of another table gone": "ALTER TABLE walk DROP COLUMN n_fix",
                   "a table gone": "DROP TABLE data_dictionary",
                   "a view instead of a table": "DROP TABLE walk; CREATE VIEW walk AS SELECT 'P01' AS participant_id, '' AS first_fix_utc, '' AS "
                                                "last_fix_utc, 1 AS n_fix",
                   "text where a number belongs": "UPDATE analysis_minute SET emp_hr_bpm = 'fast'",
                   "a fraction where a whole number belongs": "UPDATE analysis_minute SET walk_min = 0.5",
                   "bytes where text belongs": "UPDATE analysis_minute SET phase = x'00'",
                   "a time that is none": "UPDATE gps_fix SET t_utc = 'soon' WHERE participant_id = 'P02'",
                   "notes that are no list": "UPDATE db_info SET value = '5' WHERE key = 'notes'",
                   "notes that cannot be read": "UPDATE db_info SET value = '[' WHERE key = 'notes'",
                   "a wrong correction": "UPDATE db_info SET value = '[{}]' WHERE key = 'corrections'",
                   "no time zone": "DELETE FROM db_info WHERE key = 'local_tz'",
                   "no padding": "DELETE FROM db_info WHERE key = 'pad_min'",
                   "no fingerprint": "DELETE FROM db_info WHERE key = 'fingerprint'"}
        for name, sql in changes.items():
            with self.subTest(name):
                self.save()
                with contextlib.closing(sqlite3.connect(self.path)) as con:
                    con.executescript(sql)
                self.refused(lambda: study_db.load_table(self.path), "study database")

    def test_more_rows_than_a_study_can_have(self):
        self.save()
        with mock.patch.object(study_db, "MAX_ROWS", 2):
            self.refused(lambda: study_db.load_table(self.path), "study database")


class OlderDescriptions(Case):
    def expected(self, made: dict) -> dict:
        return {column: (unit or "", text) for column, (unit, text) in made["dictionary"].items()}

    def test_the_descriptions_of_an_older_database_are_read_and_nothing_is_changed(self):
        for wal in (False, True):
            with self.subTest(wal=wal):
                folder = self.tmp / f"older {wal} #%"
                folder.mkdir()
                made = synthetic.build_urban_heat_db(folder / "urban_heat.sqlite", wal=wal)
                before = ss.snapshot(folder)
                found = study_db.existing_descriptions(folder / "urban_heat.sqlite")
                self.assertEqual(ss.snapshot(folder), before)                      # no -wal or -shm file, nothing touched
                self.assertEqual(found, self.expected(made))
                self.assertIn("ref_tl_c", found)
                self.assertNotIn("lat", found)                                    # the row of another table

    def test_long_texts_are_cut_and_empty_ones_left_out(self):
        path = self.tmp / "d.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as con:
            con.execute("CREATE TABLE data_dictionary (table_name, column_name, unit, description)")
            con.executemany("INSERT INTO data_dictionary VALUES ('analysis_minute', ?, ?, ?)", [
                ("a", "u" * 100, "d" * 5000), ("b", None, "no unit"), ("c", "m", ""), ("d", "m", None), ("e", 5, "unit that is a number"),
                ("f", "m", b"bytes"), (None, "m", "no name"), ("g" * 500, "m", "a name that is too long"), ("b", "x", "the second one of a name")])
            con.commit()
        self.assertEqual(study_db.existing_descriptions(path), {"a": ("u" * 40, "d" * 2000), "b": ("", "no unit"), "e": ("5", "unit that is a number")})

    def test_any_problem_gives_nothing(self):
        view = self.tmp / "view.sqlite"
        with contextlib.closing(sqlite3.connect(view)) as con:
            con.executescript("CREATE VIEW data_dictionary AS SELECT 'analysis_minute' AS table_name, 'a' AS column_name, '' AS unit, 'x' AS description")
        lacking = self.tmp / "lacking.sqlite"
        with contextlib.closing(sqlite3.connect(lacking)) as con:
            con.executescript("CREATE TABLE data_dictionary (table_name, column_name)")
        other = self.tmp / "other.sqlite"
        with contextlib.closing(sqlite3.connect(other)) as con:
            con.executescript("CREATE TABLE something (x)")
        text = self.write(self.tmp / "text.sqlite", "no database " * 100)
        before = ss.snapshot(self.tmp)
        for path in (view, lacking, other, text, self.tmp / "absent.sqlite", self.tmp, r"\\server\share\x.sqlite", "bad\0name", None):
            with self.subTest(path=path):
                self.assertEqual(study_db.existing_descriptions(path), {})
        self.assertEqual(ss.snapshot(self.tmp), before)


# ================================================================================================================== when it is built again
def small_days(**p01) -> list:
    return [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", walk_min=3, **p01), ss.Person("P02", "13:30", walk_min=3)])]


class ScannedCase(Case):
    def build(self, days=None, **options):
        self.built = ss.build_study(self.root, small_days() if days is None else days, **options)
        return self.built

    def scan(self):
        return study_scan.scan_study(self.root)

    @staticmethod
    def later(path: Path) -> None:
        """The same content, changed a second later."""
        found = os.stat(path)
        os.utime(path, ns=(found.st_atime_ns, found.st_mtime_ns + NS))


class Fingerprints(ScannedCase):
    def mark(self) -> str:
        return study_db.fingerprint(self.scan())

    def test_an_unchanged_study_keeps_its_fingerprint(self):
        self.build()
        first = self.mark()
        self.assertRegex(first, r"\A[0-9a-f]{64}\Z")
        self.assertEqual(self.mark(), first)

    def test_a_study_that_was_moved_keeps_it(self):
        self.build()
        first = self.mark()
        moved = self.tmp / "x" / "y" / "z" / "moved study"
        shutil.copytree(self.root, moved)
        self.assertEqual(study_db.fingerprint(study_scan.scan_study(moved)), first)

    def test_every_file_that_is_read_counts(self):
        built = self.build()
        truth = built.person("P01")
        files = {"eye": truth.zip_path, "gps": truth.gpx_path, "wrist": truth.wrist_files[1], "air": built.air[D1], "weather": built.weather}
        seen = [self.mark()]
        for name, path in files.items():
            with self.subTest(name, change="time"):
                self.later(path)
                seen.append(self.mark())
                self.assertEqual(len(set(seen)), len(seen))
        for name in ("gps", "wrist", "air", "weather"):
            with self.subTest(name, change="size"):
                found = os.stat(files[name])
                with open(files[name], "ab") as f:
                    f.write(b"\n")
                os.utime(files[name], ns=(found.st_atime_ns, found.st_mtime_ns))            # only the size differs
                seen.append(self.mark())
                self.assertEqual(len(set(seen)), len(seen))

    def test_a_file_that_is_gone_counts(self):
        built = self.build()
        info = self.scan()
        first = study_db.fingerprint(info)
        for path in (built.person("P02").gpx_path, built.weather):
            aside = path.with_name(path.name + ".aside")
            path.rename(aside)
            self.assertNotEqual(study_db.fingerprint(info), first)
            aside.rename(path)
        self.assertEqual(study_db.fingerprint(info), first)

    def test_settings_and_corrections_count(self):
        self.build()
        first = self.mark()
        self.write(self.own / "settings.json", json.dumps({"pad_min": 6}))
        padded = self.mark()
        self.assertNotEqual(padded, first)
        (self.own / "settings.json").unlink()
        self.assertEqual(self.mark(), first)
        made = study_corrections.add(self.root, "wrist", D1, "P01", 60, "a", now=NOW)
        corrected = self.mark()
        self.assertNotEqual(corrected, first)
        study_corrections.add(self.root, "gps", D2, "P09", 60, "concerns nobody", now=NOW)
        self.assertNotEqual(self.mark(), corrected)
        for c in study_corrections.active(study_corrections.load(self.root)):
            study_corrections.remove(self.root, c.id, now=NOW)
        self.assertEqual(self.mark(), first)                                      # removed corrections count for nothing
        info = self.scan()
        info.corrections = [dataclasses.replace(made, removed_utc=NOW_TEXT)]
        self.assertEqual(study_db.fingerprint(info), first)

    def test_the_people_and_why_a_file_is_not_used_count(self):
        built = self.build(small_days(eye=False))
        first = self.mark()
        truth = built.person("P01")
        for name in ("a.zip", "b.zip"):                                          # two exports: none is used, and the notes would say why
            ss.eye_zip(truth.folder / "Eyetracker" / name, "r", truth.start_s * NS, 60 * NS)
        two = self.mark()
        self.assertNotEqual(two, first)
        (built.data / ss.DAY1 / "P03").mkdir()
        self.assertNotEqual(self.mark(), two)

    def test_the_database_that_gives_the_descriptions_counts(self):
        built = self.build()
        first = self.mark()
        path = built.data / "database" / "build" / "urban_heat.sqlite"
        path.parent.mkdir(parents=True)
        synthetic.build_urban_heat_db(path)
        found = self.mark()
        self.assertNotEqual(found, first)
        self.later(path)
        self.assertNotEqual(self.mark(), found)

    def test_the_way_of_building_counts(self):
        self.build()
        first = self.mark()
        with mock.patch.object(study_db, "BUILD_VERSION", study_db.BUILD_VERSION + 1):
            self.assertNotEqual(self.mark(), first)


class Ensuring(ScannedCase):
    def ensure(self, info=None, **options):
        return study_db.ensure_database(self.scan() if info is None else info, **options)

    def test_it_is_built_once_and_then_reused(self):
        self.build()
        info = self.scan()
        before = ss.snapshot(self.root)
        path, rebuilt, table = self.ensure(info)
        self.assertEqual((path, rebuilt), (str(self.own / "study.sqlite"), True))
        self.assertEqual([p.pid for p in table.participants], ["P01", "P02"])
        self.assertEqual(study_db.load_table(path), table)
        self.assertEqual(outside_own(ss.snapshot(self.root)), outside_own(before))
        self.assertEqual(sorted(os.listdir(self.own)), ["study.sqlite", "weather"])
        stamp = os.stat(path).st_mtime_ns
        with mock.patch.object(study_db.study_table, "build_table", side_effect=AssertionError("built again")):
            self.assertEqual(self.ensure(info), (path, False, None))
            self.assertEqual(self.ensure(), (path, False, None))                     # a new reading of the same folder
        self.assertEqual(os.stat(path).st_mtime_ns, stamp)

    def test_it_is_built_again_when_asked_or_when_something_changed(self):
        built = self.build()
        self.ensure()
        self.assertTrue(self.ensure(force=True)[1])
        self.assertFalse(self.ensure()[1])
        self.later(built.person("P01").gpx_path)
        self.assertTrue(self.ensure()[1])
        self.assertFalse(self.ensure()[1])
        old = self.scan()
        made = study_corrections.add(self.root, "gps", D1, "P01", 60, "a", now=NOW)
        self.assertFalse(self.ensure(old)[1])                                        # what was read before the correction
        path, rebuilt, table = self.ensure()
        self.assertEqual((rebuilt, table.corrections, study_db.load_table(path).corrections), (True, [made], [made]))
        study_corrections.remove(self.root, made.id, now=NOW)
        self.assertEqual(self.ensure()[2].corrections, [])
        with mock.patch.object(study_db, "BUILD_VERSION", study_db.BUILD_VERSION + 1):
            self.assertTrue(self.ensure()[1])

    def test_a_damaged_database_is_built_again(self):
        self.build()
        info = self.scan()
        path = Path(self.ensure(info)[0])
        whole = path.read_bytes()
        for name, damage in (("cut off", whole[:len(whole) // 2]), ("text", b"nothing" * 100), ("empty", b"")):
            with self.subTest(name):
                path.write_bytes(damage)
                self.assertTrue(self.ensure(info)[1])
                self.assertEqual(len(study_db.load_table(path).participants), 2)
        with contextlib.closing(sqlite3.connect(path)) as con:
            con.executescript("DROP TABLE walk")                                    # the fingerprint is right, a table is not there
        self.assertTrue(self.ensure(info)[1])

    def test_progress_and_cancel(self):
        self.build()
        info = self.scan()
        told: list = []
        self.ensure(info, progress=lambda fraction, sentence: told.append((fraction, sentence)))
        fractions = [f for f, _ in told]
        self.assertEqual((fractions, fractions[0], fractions[-1]), (sorted(fractions), 0.0, 1.0))
        self.assertTrue(all(sentence and str(self.tmp) not in sentence for _, sentence in told))
        told.clear()
        self.ensure(info, progress=lambda fraction, sentence: told.append((fraction, sentence)))
        self.assertEqual([f for f, _ in told], [1.0])
        (self.own / "study.sqlite").unlink()
        asked = [0]

        def count():
            asked[0] += 1
            return False

        self.ensure(info, cancelled=count)
        total = asked[0]
        self.assertGreater(total, 8)
        (self.own / "study.sqlite").unlink()
        for stop_at in (1, 2, 5, total - 1, total):
            with self.subTest(stop_at=stop_at):
                asked[0] = 0

                def stop():
                    asked[0] += 1
                    return asked[0] >= stop_at

                with self.assertRaises(study_scan.StudyCancelled):
                    self.ensure(info, cancelled=stop)
                self.assertEqual(os.listdir(self.own), ["weather"])

    def test_the_folder_gazewake_is_made_when_needed(self):
        self.build(weather=False)
        info = self.scan()
        self.assertFalse(self.own.exists())
        before = ss.snapshot(self.root)
        self.ensure(info)
        after = ss.snapshot(self.root)
        self.assertEqual(sorted(set(after) - set(before)), ["_gazewake", os.path.join("_gazewake", "study.sqlite")])
        self.assertEqual({k: v for k, v in outside_own(after).items() if k != "."}, {k: v for k, v in before.items() if k != "."})

    def test_a_linked_folder_is_refused_and_nothing_is_written_there(self):
        self.build(weather=False)
        info = self.scan()                                                          # read before the link appears
        outside = self.tmp / "outside"
        outside.mkdir()
        self.junction(outside, self.own)
        with mock.patch.object(study_db.study_table, "build_table", side_effect=AssertionError("read")):
            self.refused(lambda: self.ensure(info), "link")
        self.assertEqual(os.listdir(outside), [])

    def test_a_database_that_cannot_be_saved(self):
        self.build()
        info = self.scan()
        path = Path(self.ensure(info)[0])
        old = path.read_bytes()
        with mock.patch.object(study_db.study_corrections, "replace_file", side_effect=PermissionError("secret")):
            self.assertNotIn("secret", self.refused(lambda: self.ensure(info, force=True), "could not be saved"))
        self.assertEqual((path.read_bytes(), sorted(os.listdir(self.own))), (old, ["study.sqlite", "weather"]))
        path.unlink()
        path.mkdir()                                                                # a folder in the place of the file
        self.refused(lambda: self.ensure(info), "could not be saved")
        self.assertEqual(sorted(os.listdir(self.own)), ["study.sqlite", "weather"])

    def test_an_older_database_gives_descriptions_and_is_never_written(self):
        built = self.build()
        folder = built.data / "database"
        (folder / "build").mkdir(parents=True)
        made = synthetic.build_urban_heat_db(folder / "build" / "urban_heat.sqlite", wal=True)
        info = self.scan()
        self.assertEqual(info.database_path, str(folder / "build" / "urban_heat.sqlite"))
        before = ss.snapshot(folder)
        path = self.ensure(info)[0]
        self.assertEqual(ss.snapshot(folder), before)
        rows = {r[0]: (r[1], r[2]) for r in query(path, "SELECT column_name, unit, description FROM data_dictionary")}
        self.assertEqual(rows["ref_tl_c"], (made["dictionary"]["ref_tl_c"][0], made["dictionary"]["ref_tl_c"][1]))
        own = {c.name: (c.unit, c.description) for c in study_table.COLUMNS}
        self.assertNotEqual(rows["ref_tl_c"], own["ref_tl_c"])
        self.assertEqual(rows["emp_hr_clean"], own["emp_hr_clean"])                  # the older one does not describe it
        self.assertNotIn("emp_mixed", rows)                                          # only the columns of this table
        self.assertEqual(len(rows), 90)


# ================================================================================================================== from a wrong clock to the viewer
class EndToEnd(Case):
    def test_a_gps_clock_two_hours_late_is_found_corrected_and_shown_at_the_true_times(self):
        days = [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", walk_min=6, gps_shift_s=7200), ss.Person("P02", "13:30", walk_min=6)])]
        built = ss.build_study(self.root, days, full_zip=True)
        truth = built.person("P01")
        before = ss.snapshot(self.root)

        # ---- the scan reports it
        info = study_scan.scan_study(self.root)
        found = {(p.pid, f.code, f.source, f.suggestion_s) for p in info.participants for f in p.findings}
        self.assertEqual(found, {("P01", "EYE_NO_OVERLAP", "eye", 7200), ("P01", "GPS_SHIFT", "gps", -7200), ("P01", "WRIST_LITTLE", "wrist", 7200),
                                 ("P01", "AIR_ELSEWHERE", "air", None)})

        # ---- the person corrects it, and the new scan no longer reports it
        made = study_corrections.add(self.root, "gps", D1, "P01", -7200, "The phone clock was two hours ahead", now=NOW)
        info = study_scan.scan_study(self.root)
        self.assertEqual({(p.pid, f.code, f.source, f.suggestion_s) for p in info.participants for f in p.findings}, {("P01", "CORRECTED", "gps", None)})
        self.assertEqual((info.findings, info.corrections), ([], [made]))
        p01 = info.participants[0]
        self.assertEqual((p01.walk.start_s, p01.walk.end_s, p01.status), (truth.start_s, truth.end_s, "ok"))

        # ---- the database
        path, rebuilt, table = study_db.ensure_database(info)
        self.assertEqual((rebuilt, table.corrections, table.notes), (True, [made], []))
        true_times = [point["t_ns"] for point in truth.points]
        viewer = urbanheat.UrbanHeatDb(path)
        self.assertEqual(viewer.walk_ns("P01"), (true_times[0], true_times[-1]))
        route = viewer.route("P01")
        self.assertEqual(list(route.t_ns), true_times)
        self.assertEqual((list(route.lat), list(route.lon)), ([p["lat"] for p in truth.points], [p["lon"] for p in truth.points]))
        self.assertEqual(viewer.warnings, [])
        first, last = truth.start_s - truth.start_s % 60, (truth.end_s - 1) - (truth.end_s - 1) % 60
        mine = [row for row in table.rows if row["participant"] == "P01"]
        self.assertEqual([row["time_utc"] for row in mine if row["gps_n_fix"] > 0], [utc(m) for m in range(first, last + 60, 60)])

        # ---- the viewer: the recording opens with its wristband and air-sensor lines and its route
        opened = session.Session.open(truth.zip_path, db_path=path, tz="Europe/Vienna")
        self.assertEqual(viewer.participant_for_recording(opened.neon.recording_id), "P01")
        start_ns = truth.eye[0] * NS
        self.assertEqual(opened.walk, ((true_times[0] - start_ns) / 1e6, (true_times[-1] - start_ns) / 1e6))
        self.assertEqual(list(opened.route.t_ns), true_times)
        tracks = {track.id: track for track in opened.tracks}
        for name, group in (("emp_hr_bpm", "Wristband (Empatica)"), ("emp_steps", "Wristband (Empatica)"), ("atmo_temp_c", "Air sensor (Atmotube)"),
                            ("atmo_pm25", "Air sensor (Atmotube)"), ("ref_tl_c", "Weather station"), ("neon_n_blinks", "Eye tracker")):
            self.assertEqual(tracks[name].group, group)
        band_from = truth.start_s - truth.start_s % 60 - 30 * 60                      # the made-up band: 80 + (minute number mod 7)
        heart = tracks["emp_hr_bpm"]
        seen = 0
        for t_ms, value in zip(heart.t_ms, heart.v):
            minute = truth.eye[0] + round(t_ms / 1000)
            self.assertEqual(minute % 60, 0)
            self.assertEqual(value, 80 + (minute - band_from) // 60 % 7)
            seen += 1
        self.assertEqual(seen, (last - first) // 60 + 1 + 10)                          # the walk and five minutes on either side
        self.assertEqual({v for v in tracks["atmo_temp_c"].v}, {8.5})
        del opened

        # ---- the export, and nothing outside _gazewake has changed
        out = self.tmp / "export"
        out.mkdir()
        csv_path, notes_path = study_export.export_csv(table, out / "study", "standard", info)
        with open(csv_path, encoding="utf-8", newline="") as f:
            exported = list(csv.DictReader(f))
        self.assertEqual([r["participant"] for r in exported], [r["participant"] for r in table.rows])
        self.assertIn("moved 2 hours earlier", Path(notes_path).read_text(encoding="utf-8"))
        after = ss.snapshot(self.root)
        self.assertEqual(outside_own(after), outside_own(before))
        new = sorted(set(after) - set(before))
        self.assertEqual(new, [os.path.join("_gazewake", "corrections.json"), os.path.join("_gazewake", "study.sqlite")])
        weather = os.path.join("_gazewake", "weather", "stations.csv")
        self.assertEqual(after[weather], before[weather])


    def test_a_wristband_and_an_air_sensor_an_hour_late_reach_the_viewer_and_a_correction_can_be_taken_back(self):
        days = [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", walk_min=6, wrist_shift_s=3600)], air_clock_error_s=3600)]
        built = ss.build_study(self.root, days, full_zip=True)
        truth = built.person("P01")

        def temperature(minute: int) -> float:                                  # a value of its own for every true minute of the day
            return (minute - BASE) // 60 % 97 + 0.25

        lines = built.air[D1].read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines[1:], 1):
            cells = line.split(",")
            written = calendar.timegm(tuple(int(x) for x in (cells[0][:4], cells[0][5:7], cells[0][8:10], cells[0][11:13], cells[0][14:16], 0)) + (0, 0, 0))
            cells[5] = str(temperature(written - 3600 - 3600))                  # the clock of the file: one hour ahead of UTC, and one hour wrong
            lines[i] = ",".join(cells)
        built.air[D1].write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

        def codes(info) -> set:
            return {(f.code, f.source, f.suggestion_s) for p in info.participants for f in p.findings}

        before = ss.snapshot(self.root)
        found = codes(study_scan.scan_study(self.root))
        self.assertEqual({(source, shift) for _, source, shift in found}, {("wrist", -3600), ("air", -3600)}, found)
        band = study_corrections.add(self.root, "wrist", D1, "P01", -3600, "The wristband was an hour ahead", now=NOW)
        study_corrections.add(self.root, "air", D1, None, -3600, "The air sensor was an hour ahead", now=NOW)
        info = study_scan.scan_study(self.root)
        self.assertEqual(codes(info), {("CORRECTED", "wrist", None), ("CORRECTED", "air", None)})
        path = study_db.ensure_database(info)[0]
        first, last = truth.start_s - truth.start_s % 60, (truth.end_s - 1) - (truth.end_s - 1) % 60
        grid = list(range(first - 300, last + 301, 60))
        band_from = first - 30 * 60

        def tracks() -> dict:
            opened = session.Session.open(truth.zip_path, db_path=path, tz="Europe/Vienna")
            start = truth.eye[0]
            return {track.id: {start + round(t / 1000): v for t, v in zip(track.t_ms, track.v) if v == v} for track in opened.tracks
                    if track.id in ("emp_hr_bpm", "atmo_temp_c")}

        self.assertEqual(tracks(), {"emp_hr_bpm": {m: 80 + (m - band_from) // 60 % 7 for m in grid}, "atmo_temp_c": {m: temperature(m) for m in grid}})

        # ---- taken back: the database is built again and the viewer shows the band where its file says
        study_corrections.remove(self.root, band.id, now=NOW)
        info = study_scan.scan_study(self.root)
        self.assertEqual({(source, shift) for _, source, shift in codes(info)}, {("wrist", -3600), ("air", None)})
        again, rebuilt, table = study_db.ensure_database(info)
        self.assertEqual((again, rebuilt, [c.source for c in table.corrections]), (path, True, ["air"]))
        self.assertEqual(tracks(), {"atmo_temp_c": {m: temperature(m) for m in grid}})         # an hour later the band is outside the walk's minutes
        self.assertEqual(outside_own(ss.snapshot(self.root)), outside_own(before))


# ================================================================================================================== the export
SMALL =[Column("name", "text", "", "Name"), Column("count", "int", "", "Count"), Column("value", "real", "m", "Value")]


def small_table(rows: list) -> StudyTable:
    return StudyTable(columns=list(SMALL), rows=[dict(zip(("name", "count", "value"), row)) for row in rows])


class ExportCase(Case):
    def setUp(self):
        super().setUp()
        self.out = self.tmp / "out"
        self.out.mkdir()

    def export(self, table=None, name="t.csv", style="standard", info=None, replace=()) -> tuple:
        return study_export.export_csv(made_table() if table is None else table, self.out / name, style, info, replace)

    def both(self, name: str = "t") -> tuple:
        """The names of the two files of an export, as the agreement to replace them."""
        return str(self.out / f"{name}.csv"), str(self.out / f"{name}_notes.txt")

    def contents(self) -> dict:
        """{name: bytes} of the files in the folder of the exports (a folder in it: None)."""
        return {name: (self.out / name).read_bytes() if (self.out / name).is_file() else None for name in sorted(os.listdir(self.out))}


class TheExportedTable(ExportCase):
    ROWS = [("plain", 0, 0.1 + 0.2), (None, None, None), ("", -3, -1.5), ("a,b", 12, 1e-07), ('say "x"', 1, 1e22), ("c;d", 2, 100.0),
            ("two\nlines", 3, 2.5), ("caf\u00e9", True, 7)]

    def test_the_standard_kind(self):
        path, _ = self.export(small_table(self.ROWS))
        expected = ('name,count,value\nplain,0,0.30000000000000004\n,,\n,-3,-1.5\n"a,b",12,1e-07\n"say ""x""",1,1e+22\nc;d,2,100.0\n'
                    '"two\nlines",3,2.5\ncaf\u00e9,1,7.0\n')
        self.assertEqual(Path(path).read_bytes(), expected.encode("utf-8"))

    def test_the_kind_for_excel(self):
        path, _ = self.export(small_table(self.ROWS), style="excel")
        expected = ('name;count;value\r\nplain;0;0,30000000000000004\r\n;;\r\n;-3;-1,5\r\na,b;12;1e-07\r\n"say ""x""";1;1e+22\r\n"c;d";2;100,0\r\n'
                    '"two\nlines";3;2,5\r\ncaf\u00e9;1;7,0\r\n')
        self.assertEqual(Path(path).read_bytes(), b"\xef\xbb\xbf" + expected.encode("utf-8"))

    def test_text_that_a_spreadsheet_would_run_gets_an_apostrophe(self):
        written = ["=1+1", "+x", "@y", "\tz", "\rw", "-5", "a=b", " =x", "'=y", "=a;b", "-1+1", "-", "a-b", " -x", "'-y", "-a,b;c"]
        guarded = ["'=1+1", "'+x", "'@y", "'\tz", "'\rw", "'-5", "a=b", " =x", "'=y", "'=a;b", "'-1+1", "'-", "a-b", " -x", "'-y", "'-a,b;c"]
        for style, between, encoding in (("standard", ",", "utf-8"), ("excel", ";", "utf-8-sig")):
            with self.subTest(style):
                path, _ = self.export(small_table([(text, -1, -2.0) for text in written]), name=f"{style}.csv", style=style)
                with open(path, encoding=encoding, newline="") as f:
                    cells = list(csv.reader(f, delimiter=between))[1:]
                self.assertEqual([c[0] for c in cells], guarded)
                self.assertEqual({(c[1], c[2]) for c in cells}, {("-1", "-2,0" if style == "excel" else "-2.0")})     # numbers stay numbers

    def test_a_negative_number_is_never_given_an_apostrophe(self):
        columns = [Column("rho", "real", "", "Correlation"), Column("delay", "int", "min", "Delay"), Column("lat", "real", "deg", "Latitude"),
                   Column("temp", "real", "degC", "Temperature"), Column("note", "text", "", "Note")]
        rows = [{"rho": -0.4, "delay": -30, "lat": -12.5, "temp": -1e-07, "note": "-0.4"},
                {"rho": -1.0, "delay": -1, "lat": -0.0, "temp": -273.15, "note": "-1+1"}]
        table = StudyTable(columns=columns, rows=rows)
        for style, expected in (("standard", b"rho,delay,lat,temp,note\n-0.4,-30,-12.5,-1e-07,'-0.4\n-1.0,-1,-0.0,-273.15,'-1+1\n"),
                                ("excel", b"\xef\xbb\xbfrho;delay;lat;temp;note\r\n-0,4;-30;-12,5;-1e-07;'-0.4\r\n-1,0;-1;-0,0;-273,15;'-1+1\r\n")):
            with self.subTest(style):
                path, _ = self.export(table, name=f"{style}.csv", style=style)
                self.assertEqual(Path(path).read_bytes(), expected)

    def test_the_whole_table_reads_back(self):
        table = made_table()
        for style, between, encoding, point in (("standard", ",", "utf-8", "."), ("excel", ";", "utf-8-sig", ",")):
            with self.subTest(style):
                path, _ = self.export(table, name=f"{style}.csv", style=style)
                with open(path, encoding=encoding, newline="") as f:
                    lines = list(csv.reader(f, delimiter=between))
                self.assertEqual(lines[0], NAMES)
                self.assertEqual(len(lines), len(table.rows) + 1)
                for row, cells in zip(table.rows, lines[1:]):
                    for column, cell in zip(study_table.COLUMNS, cells):
                        value = row[column.name]
                        if value is None:
                            self.assertEqual(cell, "")
                        elif column.kind == "real":
                            self.assertEqual(float(cell.replace(point, ".")), value)
                        elif column.kind == "int":
                            self.assertEqual(cell, str(value))
                        else:
                            self.assertEqual(cell, "'" + value if value.startswith("=") else value)

    def test_the_name_of_the_files(self):
        for given, made in (("plain", "plain.csv"), ("with.dot", "with.dot.csv"), ("upper.CSV", "upper.CSV"), ("a.csv", "a.csv"), ("a.txt", "a.txt.csv")):
            with self.subTest(given):
                paths = study_export.export_csv(small_table([]), str(self.out / given), "standard")
                self.assertEqual(paths, (str(self.out / made), str(self.out / (made[:-4] + "_notes.txt"))))
                self.assertTrue(all(os.path.isfile(p) for p in paths))

    def test_an_earlier_export_is_replaced_when_that_was_agreed_to_and_nothing_else_stays(self):
        self.export(small_table([("old", 1, 1.0)]))
        path, notes = self.export(small_table([("new", 2, 2.0)]), replace=self.both())
        self.assertEqual(Path(path).read_bytes(), b"name,count,value\nnew,2,2.0\n")
        self.assertEqual(sorted(os.listdir(self.out)), ["t.csv", "t_notes.txt"])
        self.assertIn("Rows: 1", Path(notes).read_text(encoding="utf-8"))


class FilesThatAreThereAlready(ExportCase):
    """None of them is replaced unless the caller names it in `replace`."""

    NEW = [("new", 2, 2.0)]

    def put(self, *names) -> dict:
        for name in names:
            (self.out / name).write_bytes(f"made up: {name}\n".encode("ascii"))
        return self.contents()

    def kept(self, replace=(), name: str = "t.csv") -> str:
        """The export is refused and nothing at all is changed in the folder; what was said."""
        before = self.contents()
        text = self.refused(lambda: self.export(small_table(self.NEW), name=name, replace=replace), "already there", "not agreed to", "Nothing was changed")
        self.assertEqual(self.contents(), before)
        self.assertNotIn(str(self.out), text)
        return text

    def test_by_default_no_file_is_replaced_and_the_files_are_named(self):
        for there, named, not_named in ((("t_notes.txt",), ("t_notes.txt",), "t.csv "), (("t.csv",), ("t.csv",), "t_notes.txt"),
                                        (("t.csv", "t_notes.txt"), ("t.csv", "t_notes.txt"), ".tmp")):
            with self.subTest(there=there):
                self.put(*there)
                text = self.kept()
                for name in named:
                    self.assertIn(name, text)
                self.assertNotIn(not_named, text)
                for name in there:
                    (self.out / name).unlink()

    def test_the_ending_is_added_before_the_files_are_looked_at(self):
        self.put("t.csv")
        for name in ("t", "T"):
            if name == "T" and os.name != "nt":
                continue
            with self.subTest(name):
                self.assertIn(".csv", self.kept(name=name))
                self.assertIn(".csv", self.kept(replace=(str(self.out / name),), name=name))     # a yes to the shorter name is none to this file

    def test_only_the_files_that_were_agreed_to_are_replaced(self):
        table, notes = self.both()
        self.put("t.csv", "t_notes.txt", "other.csv")
        self.assertIn("t_notes.txt", self.kept(replace=(table,)))
        self.assertIn("t.csv", self.kept(replace=(notes,)))
        self.kept(replace=(str(self.out / "other.csv"), str(self.out / "t"), str(self.tmp / "t.csv"), str(self.tmp / "t_notes.txt")))
        self.export(small_table(self.NEW), replace=(table, notes, str(self.out / "other.csv")))
        self.assertEqual(self.contents()["t.csv"], b"name,count,value\nnew,2,2.0\n")
        self.assertEqual(self.contents()["other.csv"], b"made up: other.csv\n")
        self.assertEqual(sorted(os.listdir(self.out)), ["other.csv", "t.csv", "t_notes.txt"])

    def test_an_agreed_file_and_a_new_one(self):
        self.put("t_notes.txt")
        self.export(small_table(self.NEW), replace=(self.both()[1],))
        self.assertEqual(sorted(os.listdir(self.out)), ["t.csv", "t_notes.txt"])
        self.assertIn("Rows: 1", (self.out / "t_notes.txt").read_text(encoding="utf-8"))

    def test_the_agreement_names_a_file_as_the_system_compares_names(self):
        self.put("t.csv", "t_notes.txt")
        table, notes = self.both()
        spellings = [(os.path.relpath(table), os.path.relpath(notes))] if os.path.splitdrive(str(self.out))[0] == os.path.splitdrive(os.getcwd())[0] else []
        spellings.append((str(self.out / ".." / "out" / "t.csv"), Path(notes)))
        if os.name == "nt":
            spellings.append((table.upper(), notes.replace("\\", "/")))
        for replace in spellings:
            with self.subTest(replace=replace):
                self.export(small_table(self.NEW), replace=replace)
        self.assertTrue(study_export.same_file_name(table, Path(table)))
        self.assertFalse(study_export.same_file_name(table, notes) or study_export.same_file_name(table, table[:-4]))
        self.assertEqual(study_export.same_file_name(table.upper(), table.replace(os.sep, "/")), os.name == "nt")

    def appears(self, name: str):
        """A file of this name is made after export_csv has looked (while it prepares the notes), by somebody else."""
        real = study_export._notes_bytes

        def meanwhile(*args):
            (self.out / name).write_bytes(b"appeared meanwhile\n")
            return real(*args)
        return mock.patch.object(study_export, "_notes_bytes", meanwhile)

    def test_a_file_that_appears_while_the_export_is_saved_is_not_replaced(self):
        for name in ("t.csv", "t_notes.txt"):
            with self.subTest(name):
                with self.appears(name):
                    self.refused(lambda: self.export(small_table(self.NEW)), name, "already there", "Nothing was changed")
                self.assertEqual(self.contents(), {name: b"appeared meanwhile\n"})             # and the other file is not left behind
                (self.out / name).unlink()

    def test_the_table_that_was_agreed_to_is_put_back_when_the_notes_appear_meanwhile(self):
        old = self.put("t.csv")
        with self.appears("t_notes.txt"):
            self.refused(lambda: self.export(small_table(self.NEW), replace=(self.both()[0],)), "t_notes.txt", "already there")
        self.assertEqual(self.contents(), {**old, "t_notes.txt": b"appeared meanwhile\n"})

    def test_giving_a_new_file_its_name_replaces_nothing(self):
        self.put("source.tmp", "target.csv")
        before = self.contents()
        with self.assertRaises(FileExistsError):
            study_export._give_name(str(self.out / "source.tmp"), str(self.out / "target.csv"))
        self.assertEqual(self.contents(), before)

    def test_what_is_in_the_way_is_told_before_anything_is_saved(self):
        info = StudyInfo(str(self.root), str(self.root / "Study_Data"), StudySettings())
        (self.root / "Study_Data").mkdir(parents=True)
        table, notes = self.both()
        way = study_export.files_in_the_way
        self.assertEqual(way(self.out / "t"), [])
        self.put("t_notes.txt")
        self.assertEqual(way(self.out / "t", info), [notes])
        self.put("t.csv")
        self.assertEqual((way(self.out / "t", info), way(table), way(self.out / "t_notes.txt")), ([table, notes], [table, notes], []))
        self.write(self.root / "Study_Data" / "t.csv")                                             # a place that is refused: nothing to ask about
        self.assertEqual(way(self.root / "Study_Data" / "t.csv", info), [])
        (self.out / "f.csv").mkdir()                                                               # nor where a folder is in the way
        self.put("f_notes.txt")
        self.assertEqual(way(self.out / "f"), [])
        for unusable in ("", None, "bad\0name", self.tmp / "missing" / "t.csv"):
            self.assertEqual(way(unusable, info), [], unusable)
        with mock.patch("os.path.lexists", side_effect=AssertionError), mock.patch("os.path.isdir", side_effect=AssertionError):
            self.assertEqual(way(r"\\server\share\t.csv", info), [])                                  # a network path is not even looked at


class TheNotes(ExportCase):
    def test_what_the_notes_say(self):
        self.write(self.root / ss.DAY1 / "P01" / "readme.txt")
        info = study_scan.scan_study(self.root)
        with mock.patch.object(study_export, "_now", return_value=NOW):
            _, notes = self.export(info=info)
        data = Path(notes).read_bytes()
        text = data.decode("utf-8")
        self.assertNotIn(b"\r", data)
        self.assertNotIn(str(self.tmp), text)
        self.assertNotIn(self.tmp.name, text)
        self.assertEqual(text.splitlines(), [
            "Notes on an exported study table", "",
            "Table file: t.csv",
            "Study folder: study",
            "Exported: 2031-03-06T08:00:00Z (world time, UTC)",
            "Time zone of the column time_local: Europe/Vienna",
            "Weather station: 99999",
            "Rows: 3 (one for each participant and minute)", "",
            "Participants and days in the table:", "- P01, 4 Mar 2031", "- P02, 4 Mar 2031", "- P03, 5 Mar 2031", "- P04, 5 Mar 2031", "",
            "Notes about the table:", "- P05 (4 Mar 2031) is not in the table, because the walk is not known.", "- A second note.", "",
            "Time corrections that were applied:",
            "- Phone GPS of P01 on 4 Mar 2031: moved 2 hours earlier. Reason given: The phone clock was two hours ahead (made 2031-03-06T08:00:00Z)",
            "- Air sensor file of 4 Mar 2031 (used for everyone of that day): moved 1 minute 30 seconds later. Reason given: Its clock was behind "
            "(made 2031-03-06T08:05:00Z)", "",
            "The data files of the study were not changed: time corrections are applied while the files are read."])

    def test_a_table_without_anything_to_say(self):
        _, notes = self.export(small_table([]))
        text = Path(notes).read_text(encoding="utf-8")
        self.assertIn("Study folder: (not recorded)", text)
        self.assertIn("Weather station: none", text)
        self.assertEqual(text.count("- none"), 3)


class WhereAnExportMayGo(ExportCase):
    def setUp(self):
        super().setUp()
        self.built = ss.build_study(self.root, small_days(), weather=False)
        self.older = self.write(self.root.parent / "database" / "work" / "reference" / "klima_a.csv", ss.weather_csv([ss.DAY1]))
        self.write(self.root / "database" / "notes.txt")
        self.info = study_scan.scan_study(self.root)

    def no(self, path, *words: str) -> str:
        before = ss.snapshot(self.tmp)
        text = self.refused(lambda: study_export.export_csv(made_table(), path, "standard", self.info), *words)
        self.assertEqual(ss.snapshot(self.tmp), before)
        return text

    def test_nothing_goes_among_the_files_of_the_study(self):
        data = self.built.data
        self.assertEqual(self.info.participants[0].sources["weather"].files, [str(self.older)])
        for path in (data / "t.csv", data / ss.DAY1 / "t", data / ss.DAY1 / "P01" / "GPS" / "t.csv", str(data).upper() + "\\T.CSV",
                     self.out / ".." / "x" / "y" / "z" / "study" / "Study_Data" / "t.csv"):
            with self.subTest(path=str(path)):
                self.no(path, "study data")
        if os.name == "nt":                                                     # the long way of writing a Windows path
            self.no("\\\\?\\" + str(data / ss.DAY1 / "t.csv"), "study data")
        self.no(self.root / "database" / "t.csv", "database folder")
        self.no(self.older, "weather files")
        self.no(self.older.parent / "new.csv", "weather files")
        (self.root / "_gazewake" / "weather").mkdir(parents=True)
        self.no(self.root / "_gazewake" / "weather" / "t.csv", "weather files")

    def test_a_link_into_the_study_data_is_seen_through(self):
        link = self.out / "shortcut"
        self.junction(self.built.data / ss.DAY1, link)
        self.no(link / "t.csv", "study data")

    def test_a_file_that_the_study_reads_is_never_replaced(self):
        outside = self.write(self.tmp / "elsewhere" / "band.csv", "x\n")
        self.info.participants[0].sources["wrist"].files.append(str(outside))
        self.no(outside, "one of the files")
        self.no(str(outside)[:-4].upper(), "one of the files")
        second = self.out / "second name.csv"
        try:
            os.link(outside, second)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"a second name for a file cannot be made here ({type(e).__name__})")
        self.no(second, "one of the files")

    def test_beside_the_study_is_allowed(self):
        for folder in (self.root, self.root / "_gazewake", self.out):
            folder.mkdir(exist_ok=True)
            path, notes = study_export.export_csv(made_table(), folder / "table.csv", "excel", self.info)
            self.assertTrue(os.path.isfile(path) and os.path.isfile(notes))

    def test_when_the_study_folder_is_the_data_folder_nothing_goes_into_it(self):
        root = self.tmp / "flat" / "study"
        ss.build_study(root, small_days(), data_folder="")
        info = study_scan.scan_study(root)
        self.refused(lambda: study_export.export_csv(made_table(), root / "t.csv", "standard", info), "study data")
        self.assertFalse((root / "t.csv").exists())

    def test_the_older_database_folder_above_the_study_is_protected_too(self):
        """A person may choose the data folder itself; the older program's database folder then lies beside it, not inside it."""
        parent = self.tmp / "p" / "q" / "r" / "older study"
        root = parent / "Study_Data"
        ss.build_study(root, small_days(), data_folder="", weather=False)
        (parent / "database" / "build").mkdir(parents=True)
        synthetic.build_urban_heat_db(parent / "database" / "build" / "urban_heat.sqlite")
        self.write(parent / "database" / "work" / "results.csv", "kept\n")
        info = study_scan.scan_study(root)
        self.assertEqual(info.database_path, str(parent / "database" / "build" / "urban_heat.sqlite"))
        before = ss.snapshot(parent)
        for path in (parent / "database" / "work" / "results.csv", parent / "database" / "new.csv", parent / "database" / "build" / "t.csv"):
            with self.subTest(path=str(path.relative_to(parent))):
                self.refused(lambda: study_export.export_csv(made_table(), path, "standard", info), "database folder")
        self.assertEqual(ss.snapshot(parent), before)
        paths = study_export.export_csv(made_table(), parent / "table.csv", "standard", info)       # beside it is the person's choice
        self.assertTrue(all(os.path.isfile(p) for p in paths))

    def test_names_and_folders_that_cannot_be_used(self):
        self.no(self.tmp / "missing" / "t.csv", "does not exist")
        self.no(str(self.out) + os.sep, "file name")
        self.no("", "No file name")
        self.no(None, "No file name")
        self.no("bad\0name", "No file name")
        (self.out / "folder.csv").mkdir()
        self.no(self.out / "folder.csv", "is a folder")
        (self.out / "other_notes.txt").mkdir()
        self.no(self.out / "other.csv", "is a folder")
        self.refused(lambda: study_export.export_csv(made_table(), self.out / "t.csv", "xlsx", self.info), "standard", "excel")
        with mock.patch("os.path.realpath", side_effect=AssertionError), mock.patch("os.path.isdir", side_effect=AssertionError):
            text = self.refused(lambda: study_export.export_csv(made_table(), r"\\server\share\t.csv", "standard", self.info), "network")
        self.assertNotIn("server", text)
        self.assertEqual(sorted(os.listdir(self.out)), ["folder.csv", "other_notes.txt"])


class AnExportThatFails(ExportCase):
    @unittest.skipUnless(os.name == "nt", "only Windows keeps an open file from being replaced")
    def test_a_file_that_is_open_in_another_program(self):
        self.export(small_table([("old", 1, 1.0)]))
        old = self.contents()
        for name in ("t.csv", "t_notes.txt"):
            with self.subTest(open=name):
                with open(self.out / name, "rb"):
                    text = self.refused(lambda: self.export(small_table([("new", 2, 2.0)]), replace=self.both()), "open in another program", name,
                                        "Nothing was changed")
                self.assertNotIn("Error", text)
                self.assertEqual(self.contents(), old)                               # neither file changed, no temporary file left

    @unittest.skipUnless(os.name == "nt", "only Windows keeps a protected file from being replaced")
    def test_a_protected_file_is_not_replaced(self):
        self.export(small_table([("old", 1, 1.0)]))
        old = self.contents()
        for name in ("t.csv", "t_notes.txt"):
            with self.subTest(protected=name):
                os.chmod(self.out / name, stat.S_IREAD)
                try:
                    self.refused(lambda: self.export(small_table([("new", 2, 2.0)]), replace=self.both()), "protected", name)
                    self.assertEqual(self.contents(), old)
                finally:
                    os.chmod(self.out / name, stat.S_IREAD | stat.S_IWRITE)

    def test_a_file_that_may_not_even_be_read(self):
        self.export(small_table([("old", 1, 1.0)]))
        old = self.contents()
        with mock.patch.object(study_export.shutil, "copyfile", side_effect=PermissionError("secret")):
            text = self.refused(lambda: self.export(small_table([("new", 2, 2.0)]), replace=self.both()), "open in another program", "t.csv",
                                "Nothing was changed")
        self.assertNotIn("secret", text)
        self.assertEqual(self.contents(), old)

    def notes_fail(self, where, name: str):
        real = getattr(where, name)

        def fail_for_notes(source, target):
            if target.endswith("_notes.txt"):
                raise PermissionError("secret")
            real(source, target)
        return mock.patch.object(where, name, fail_for_notes)

    def test_the_second_file_cannot_be_put_in_place(self):
        with self.notes_fail(study_export, "_give_name"):                            # two new files
            self.refused(self.export, "open in another program", "t_notes.txt")
        self.assertEqual(self.contents(), {})                                        # the table of the first step is taken away again
        self.export(small_table([("old", 1, 1.0)]))
        old = self.contents()
        with self.notes_fail(study_export.study_corrections, "replace_file"):        # two files that are to be replaced
            self.refused(lambda: self.export(replace=self.both()), "open in another program", "t_notes.txt")
        self.assertEqual(self.contents(), old)                                       # the table of the first step is put back
        os.remove(self.out / "t.csv")
        with self.notes_fail(study_export.study_corrections, "replace_file"):        # a new table beside notes that are to be replaced
            self.refused(lambda: self.export(replace=self.both()), "open in another program", "t_notes.txt")
        self.assertEqual(self.contents(), {"t_notes.txt": old["t_notes.txt"]})

    def test_a_disk_that_is_full(self):
        self.export(small_table([("old", 1, 1.0)]))
        old = self.contents()

        def again():
            return self.export(replace=self.both())
        for target in ("os.fsync", "os.replace"):
            with self.subTest(target), mock.patch(target, side_effect=OSError(28, "secret")):
                text = self.refused(again, "could not be saved", "Nothing was changed")
                self.assertNotIn("secret", text)
                self.assertEqual(self.contents(), old)
        with mock.patch.object(study_export.tempfile, "mkstemp", side_effect=PermissionError("secret")):
            self.refused(again, "could not be saved")
        with mock.patch("os.fsync", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            again()
        self.assertEqual(self.contents(), old)
        for where, name in ((study_export.os, "fsync"), (study_export, "_give_name")):    # the same for files that are new
            with self.subTest(new=name), mock.patch.object(where, name, side_effect=OSError(28, "secret")):
                self.refused(lambda: self.export(name="n.csv"), "could not be saved", "Nothing was changed")
                self.assertEqual(self.contents(), old)


# ================================================================================================================== rules of the modules
class ModuleRules(unittest.TestCase):
    MODULES = ("gazewake_qt/study_corrections.py", "gazewake_qt/study_db.py", "gazewake_qt/study_export.py")

    def test_no_qt_no_network_standard_library_and_gazewake_only(self):
        for name in self.MODULES:
            with self.subTest(name=name):
                names = set()
                for node in ast.walk(ast.parse((ROOT / name).read_bytes())):
                    if isinstance(node, ast.Import):
                        names |= {a.name.split(".")[0] for a in node.names}
                    elif isinstance(node, ast.ImportFrom) and not node.level:
                        names.add(node.module.split(".")[0])
                self.assertEqual({n for n in names if n not in sys.stdlib_module_names} - {"gazewake"}, set())
                self.assertFalse(names & {"urllib", "http", "socket", "ssl", "subprocess"})

    def test_plain_small_text_files(self):
        for name in (*self.MODULES, "tests/test_study_store.py"):
            data = (ROOT / name).read_bytes()
            self.assertTrue(data.isascii(), name)
            self.assertNotIn(b"\r", data, name)
            self.assertLess(len(data), 200_000, name)

    def test_the_scan_does_not_pull_in_the_table_or_the_database(self):
        """study_eye and study_table import study_scan, so it must not import them (or what imports them) when it is loaded."""
        for name in ("gazewake_qt/study_scan.py", "gazewake_qt/study_corrections.py"):
            tree = ast.parse((ROOT / name).read_bytes())
            relative = {a.name for n in tree.body if isinstance(n, ast.ImportFrom) and n.level for a in n.names}
            relative |= {n.module for n in tree.body if isinstance(n, ast.ImportFrom) and n.level}
            self.assertFalse(relative & {"study_eye", "study_table", "study_db", "study_export"}, name)


if __name__ == "__main__":
    unittest.main()
