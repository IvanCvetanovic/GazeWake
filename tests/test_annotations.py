"""Tests of the annotation store (gazewake/annotations.py): validation, revisions, atomic saving, damaged files, CSV export, time zones.
Synthetic data only.   Run:  python -I -B -X utf8 tests/test_annotations.py"""
import calendar
import csv
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                                  # the isolated mode (-I) does not add the repository to the import path

from gazewake import annotations as an  # noqa: E402

KEY = an.store_key("made-up recording id")


def item(i=1, **kw):
    d = {"id": f"a{i}", "lane": "Annotation", "label": f"label {i}", "t0_ms": 1000.0 * i, "t1_ms": 1000.0 * i + 500, "note": "", "created": "2026-05-28T20:30:00.000Z"}
    d.update(kw)
    return d


def utc_ns(y, mo, d, h=0, mi=0, s=0):
    return calendar.timegm((y, mo, d, h, mi, s)) * 1_000_000_000


class Validation(unittest.TestCase):
    def test_good_items_come_back_clean_and_filled_in(self):
        out = an.validate_items([{"id": "x", "lane": "L", "label": "", "t0_ms": 5, "t1_ms": None}, item(2, note="two\nlines\tand a tab")])
        self.assertEqual(list(out[0]), list(an.FIELDS))
        self.assertEqual((out[0]["t0_ms"], out[0]["t1_ms"], out[0]["note"]), (5.0, None, ""))
        self.assertRegex(out[0]["created"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")        # missing 'created' is stamped
        self.assertEqual(out[1]["note"], "two\nlines\tand a tab")

    def test_a_point_and_a_span(self):
        out = an.validate_items([item(1, t1_ms=None), item(2, t0_ms=7.0, t1_ms=7.0)])
        self.assertIsNone(out[0]["t1_ms"])
        self.assertEqual(out[1]["t1_ms"], 7.0)                                                   # an empty span (end == start) is allowed

    def test_refused_with_a_plain_sentence_that_names_the_annotation(self):
        bad = {
            "not a list": {},
            "item is not an object": [item(1), "x"],
            "unknown field": [item(1, colour="red")],
            "id missing": [{k: v for k, v in item(1).items() if k != "id"}],
            "id empty": [item(1, id="")],
            "id too long": [item(1, id="x" * 41)],
            "id not text": [item(1, id=7)],
            "lane empty": [item(1, lane="")],
            "lane too long": [item(1, lane="x" * 61)],
            "label too long": [item(1, label="x" * 201)],
            "label not text": [item(1, label=None)],
            "note too long": [item(1, note="x" * 2001)],
            "note not text": [item(1, note=3)],
            "control character": [item(1, label="a\x00b")],
            "line break in a label": [item(1, label="a\nb")],
            "lone surrogate": [item(1, label="a\ud800b")],
            "t0 is text": [item(1, t0_ms="1")],
            "t0 is a bool": [item(1, t0_ms=True)],
            "t0 is NaN": [item(1, t0_ms=math.nan)],
            "t0 is infinite": [item(1, t0_ms=math.inf)],
            "t0 is absurd": [item(1, t0_ms=1e12)],
            "t0 is a huge integer": [item(1, t0_ms=10 ** 400)],
            "t1 is infinite": [item(1, t1_ms=-math.inf)],
            "t1 before t0": [item(1, t0_ms=10.0, t1_ms=9.0)],
            "t1 is text": [item(1, t1_ms="2")],
            "id used twice": [item(1), item(2, id="a1")],
            "created not text": [item(1, created=5)],
        }
        for name, items in bad.items():
            with self.subTest(name), self.assertRaises(ValueError) as cm:
                an.validate_items(items)
            self.assertTrue(str(cm.exception).endswith("."), str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            an.validate_items([item(1), item(2, label="x" * 201)])
        self.assertIn("Annotation 2", str(cm.exception))

    def test_at_most_5000_items(self):
        many = [item(i, t0_ms=float(i), t1_ms=None) for i in range(5000)]
        self.assertEqual(len(an.validate_items(many)), 5000)
        with self.assertRaises(ValueError) as cm:
            an.validate_items(many + [item(9999)])
        self.assertIn("5000", str(cm.exception))

    def test_strict_json_refuses_nan_and_infinity(self):
        for text in ('{"a": NaN}', '[Infinity]', '[-Infinity]'):
            with self.assertRaises(ValueError):
                an.loads_strict(text)
        self.assertEqual(an.loads_strict('{"a": 1.5}'), {"a": 1.5})


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "annotations"
        self.addCleanup(self.tmp.cleanup)

    def store(self):
        return an.AnnotationStore(self.folder, KEY)

    def test_a_new_store_is_empty_and_creates_nothing(self):
        s = self.store()
        self.assertEqual((s.revision, s.items(), s.load_note), (0, [], None))
        self.assertFalse(self.folder.exists())

    def test_replace_saves_and_a_new_store_reads_it_back(self):
        s = self.store()
        self.assertEqual(s.replace([item(1), item(2)], 0), 1)
        self.assertEqual(s.replace([item(1)], 1), 2)
        again = self.store()
        self.assertEqual((again.revision, [a["id"] for a in again.items()]), (2, ["a1"]))
        doc = json.loads((self.folder / f"annotations_{KEY}.json").read_text(encoding="utf-8"))
        self.assertEqual((doc["version"], doc["revision"], len(doc["items"])), (1, 2, 1))
        self.assertEqual(again.document(), doc)

    def test_the_file_name_hides_the_recording_id(self):
        s = an.AnnotationStore(self.folder, an.store_key("some-recording-id"))
        self.assertEqual(s.path.name, f"annotations_{an.store_key('some-recording-id')}.json")
        self.assertNotIn("some-recording-id", s.path.name)
        self.assertRegex(an.store_key("x"), r"^[0-9a-f]{16}$")
        with self.assertRaises(ValueError):
            an.AnnotationStore(self.folder, "../../evil")

    def test_conflict_carries_the_current_revision_and_none_overwrites(self):
        s = self.store()
        s.replace([item(1)], None)
        s.replace([item(1), item(2)], 1)
        with self.assertRaises(an.Conflict) as cm:
            s.replace([], 1)
        self.assertEqual(cm.exception.revision, 2)
        self.assertEqual(len(s.items()), 2)                                                      # a refused save changes nothing
        self.assertEqual(s.replace([], None), 3)                                                 # null = overwrite without checking
        for bad in ("2", 1.5, True):
            with self.assertRaises(ValueError):
                s.replace([], bad)

    def test_invalid_items_change_nothing(self):
        s = self.store()
        s.replace([item(1)], 0)
        with self.assertRaises(ValueError):
            s.replace([item(1, t0_ms=math.nan)], 1)
        self.assertEqual((s.revision, len(s.items())), (1, 1))

    def test_items_returns_copies(self):
        s = self.store()
        s.replace([item(1)], 0)
        s.items()[0]["label"] = "changed outside"
        s.document()["items"][0]["label"] = "changed outside"
        self.assertEqual(s.items()[0]["label"], "label 1")

    def test_a_failed_write_keeps_the_old_file_and_the_old_state(self):
        s = self.store()
        s.replace([item(1)], 0)
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(an.StoreError) as cm:
                s.replace([item(1), item(2)], 1)
        self.assertNotIn("disk full", str(cm.exception))
        self.assertEqual((s.revision, len(s.items())), (1, 1))
        self.assertEqual(self.store().revision, 1)
        self.assertEqual([p.name for p in self.folder.iterdir()], [f"annotations_{KEY}.json"])   # the temporary file was removed

    def test_replace_is_retried_when_windows_holds_the_file_for_a_moment(self):
        s = self.store()
        s.replace([item(1)], 0)
        real, calls = os.replace, []

        def flaky(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("in use")
            return real(a, b)
        with mock.patch("os.replace", flaky):
            self.assertEqual(s.replace([item(1), item(2)], 1), 2)
        self.assertEqual(len(calls), 3)

    def test_survives_a_crash_between_the_temporary_file_and_the_swap(self):
        s = self.store()
        s.replace([item(1)], 0)
        script = Path(self.tmp.name) / "crash.py"
        script.write_text("import os, sys\nsys.path.insert(0, sys.argv[1])\nfrom gazewake import annotations as an\n"
                          "s = an.AnnotationStore(sys.argv[2], sys.argv[3])\nos.replace = lambda *a, **k: os._exit(3)\n"
                          "s.replace([{'id': 'new', 'lane': 'L', 'label': 'x', 't0_ms': 1}], None)\n", encoding="utf-8")
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(script), str(ROOT), str(self.folder), KEY], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 3, r.stderr)                                              # the process died after writing the temporary file
        leftovers = list(self.folder.glob("*.tmp"))
        self.assertEqual(len(leftovers), 1)
        survivor = self.store()                                                                  # the old file is intact
        self.assertEqual((survivor.revision, [a["id"] for a in survivor.items()], survivor.load_note), (1, ["a1"], None))
        old = time.time() - 3600
        os.utime(leftovers[0], (old, old))
        survivor.replace([item(1), item(2)], 1)                                                  # the next save works and sweeps the old leftover
        self.assertEqual(list(self.folder.glob("*.tmp")), [])
        self.assertEqual(self.store().revision, 2)

    def test_a_fresh_temporary_file_of_another_window_is_left_alone(self):
        s = self.store()
        s.replace([item(1)], 0)
        other = self.folder / f"annotations_{KEY}.json.abc123.tmp"
        other.write_bytes(b"{}")
        s.replace([item(1)], 1)
        self.assertTrue(other.exists())

    def test_damaged_files_are_set_aside_and_the_store_starts_empty(self):
        self.folder.mkdir()
        path = self.folder / f"annotations_{KEY}.json"
        good = json.dumps({"version": 1, "revision": 4, "items": [item(1)]})
        damaged = {
            "not json": b"this is not json",
            "cut off": good[:30].encode(),
            "empty file": b"",
            "binary": bytes(range(256)),
            "wrong version": json.dumps({"version": 2, "revision": 1, "items": []}).encode(),
            "revision is text": json.dumps({"version": 1, "revision": "1", "items": []}).encode(),
            "negative revision": json.dumps({"version": 1, "revision": -1, "items": []}).encode(),
            "items is not a list": json.dumps({"version": 1, "revision": 1, "items": {}}).encode(),
            "item invalid": json.dumps({"version": 1, "revision": 1, "items": [{"id": "x"}]}).encode(),
            "NaN inside": good.replace('1000.0', 'NaN').encode(),
            "a list": b"[]",
        }
        for n, (name, content) in enumerate(damaged.items(), 1):
            with self.subTest(name):
                path.write_bytes(content)
                s = self.store()
                self.assertEqual((s.revision, s.items()), (0, []))
                self.assertIn("could not be read", s.load_note)
                self.assertNotIn(str(self.folder), s.load_note)
                self.assertFalse(path.exists())
                bads = sorted(p.name for p in self.folder.glob("*.bad*"))
                self.assertEqual(len(bads), n)                                                   # every damaged file is kept, none overwritten
                self.assertEqual(s.replace([item(1)], 0), 1)                                     # and saving works again
                path.unlink()

    def test_a_good_file_with_a_byte_order_mark_is_read(self):
        self.folder.mkdir()
        (self.folder / f"annotations_{KEY}.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"version": 1, "revision": 3, "items": [item(1)]}).encode())
        s = self.store()
        self.assertEqual((s.revision, len(s.items()), s.load_note), (3, 1, None))

    def test_the_folder_must_not_be_inside_the_program_folder(self):
        for bad in (ROOT / "annotations", ROOT, ROOT / "gazewake" / "x"):
            with self.subTest(bad=bad), self.assertRaises(an.StoreError):
                an.AnnotationStore(bad, KEY)
            with self.assertRaises(an.StoreError):
                an.prepare_folder(bad)
        self.assertFalse((ROOT / "annotations").exists())

    def test_prepare_folder_creates_it_and_says_when_it_cannot_write(self):
        self.assertEqual(an.prepare_folder(self.folder / "deeper" / "still"), self.folder / "deeper" / "still")
        self.assertTrue((self.folder / "deeper" / "still").is_dir())
        blocker = Path(self.tmp.name) / "a file"
        blocker.write_text("x")
        with self.assertRaises(an.StoreError) as cm:
            an.prepare_folder(blocker / "inside")
        self.assertIn("--annotations-dir", str(cm.exception))

    def test_where_gazewake_keeps_its_files(self):
        with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": self.tmp.name}):
            self.assertEqual(an.home_folder(), Path(self.tmp.name))
            self.assertEqual(an.default_folder(), Path(self.tmp.name) / "annotations")
        env = {k: v for k, v in os.environ.items() if k != "GAZEWAKE_HOME"}
        env["LOCALAPPDATA"] = self.tmp.name
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(an.default_folder(), Path(self.tmp.name) / "GazeWake" / "annotations")
        del env["LOCALAPPDATA"]
        with mock.patch.dict(os.environ, env, clear=True), self.assertRaises(an.StoreError):
            an.home_folder()

    def test_many_threads_saving_at_once_never_lose_a_revision(self):
        s = self.store()
        errors = []

        def work(i):
            try:
                s.replace([item(i, t0_ms=float(i), t1_ms=None)], None)
            except Exception as e:                                                               # noqa: BLE001 - collected and asserted below
                errors.append(e)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(1, 26)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((errors, s.revision), ([], 25))
        self.assertEqual(self.store().revision, 25)


class Csv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = an.AnnotationStore(Path(self.tmp.name), KEY)
        self.t0 = utc_ns(2027, 7, 20, 12, 0, 0)                                                  # made up: noon UTC = 14:00 in Vienna in summer

    def rows(self, data=None):
        data = data if data is not None else self.store.to_csv("Europe/Vienna", self.t0)
        return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))

    def test_bom_crlf_header_and_both_kinds_of_time(self):
        self.store.replace([item(2, t0_ms=65_250.0, t1_ms=70_000.0, label="second"), item(1, t0_ms=1500.0, t1_ms=None, label="first", note="a note")], 0)
        data = self.store.to_csv("Europe/Vienna", self.t0)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        text = data.decode("utf-8")
        self.assertEqual(text.count("\r\n"), 3)
        self.assertEqual(text.count("\n"), 3)                                                    # no bare LF anywhere
        rows = self.rows(data)
        self.assertEqual(rows[0], ["lane", "label", "start_video_s", "end_video_s", "start_local", "end_local", "note"])
        self.assertEqual(rows[1], ["Annotation", "first", "1.500", "", "2027-07-20T14:00:01.500+02:00", "", "a note"])      # sorted by start; a point has no end
        self.assertEqual(rows[2], ["Annotation", "second", "65.250", "70.000", "2027-07-20T14:01:05.250+02:00", "2027-07-20T14:01:10+02:00", ""])

    def test_an_empty_store_gives_just_the_header(self):
        self.assertEqual(len(self.rows()), 1)

    def test_commas_quotes_and_line_breaks_survive_a_round_trip(self):
        label, note = 'He said "stop", then walked on; \u00fcber \u00e4\u00f6', 'line one\nline two, "quoted"'
        self.store.replace([item(1, label=label, note=note)], 0)
        self.assertEqual(self.rows()[1][1], label)
        self.assertEqual(self.rows()[1][6], note)

    def test_a_cell_that_looks_like_a_formula_stays_text(self):
        self.store.replace([item(1, label="=1+1", note="@cmd"), item(2, label="-3 degrees", lane="+x"), item(3, label="plain - text")], 0)
        rows = self.rows()
        self.assertEqual((rows[1][1], rows[1][6]), ("'=1+1", "'@cmd"))
        self.assertEqual((rows[2][1], rows[2][0]), ("'-3 degrees", "'+x"))
        self.assertEqual(rows[3][1], "plain - text")

    def test_an_unknown_time_zone_is_a_plain_error(self):
        self.store.replace([item(1)], 0)
        with self.assertRaises(ValueError) as cm:
            self.store.to_csv("Mars/Olympus_Mons", self.t0)
        self.assertIn("Mars/Olympus_Mons", str(cm.exception))
        with self.assertRaises(ValueError):
            self.store.to_csv("../../etc", self.t0)

    def test_the_time_zone_is_used(self):
        self.store.replace([item(1, t0_ms=0.0, t1_ms=None)], 0)
        self.assertEqual(self.rows(self.store.to_csv("UTC", self.t0))[1][4], "2027-07-20T12:00:00+00:00")
        self.assertEqual(self.rows(self.store.to_csv("Europe/London", self.t0))[1][4], "2027-07-20T13:00:00+01:00")


class TimeZones(unittest.TestCase):
    """The time-zone arithmetic itself is tested in test_timeutil.py (one implementation for the whole program); here only the hand-over."""

    def local(self, ns, tz="Europe/Vienna"):
        return an.local_text(ns, tz)

    def test_the_offset_is_part_of_the_text_so_the_repeated_hour_is_unambiguous(self):      # 25 October 2026: 01:00 UTC, clocks go back
        self.assertEqual(self.local(utc_ns(2026, 10, 25, 0, 30)), "2026-10-25T02:30:00+02:00")
        self.assertEqual(self.local(utc_ns(2026, 10, 25, 1, 30)), "2026-10-25T02:30:00+01:00")

    def test_summer_winter_and_milliseconds(self):
        self.assertEqual(self.local(utc_ns(2027, 7, 20, 12)), "2027-07-20T14:00:00+02:00")
        self.assertEqual(self.local(utc_ns(2026, 1, 15, 12)), "2026-01-15T13:00:00+01:00")
        self.assertEqual(self.local(utc_ns(2027, 7, 20, 12) + 123_456_789, "UTC"), "2027-07-20T12:00:00.123+00:00")

    def test_unknown_or_dangerous_names_are_refused_in_plain_words(self):
        for tz in ("Nowhere/Land", "", "../x", "C:/Windows", "Europe/Vienna\x00"):
            with self.subTest(tz=tz), self.assertRaises(ValueError) as cm:
                an.local_text(0, tz)
            self.assertIn("not known", str(cm.exception))

    def test_an_absurd_time_is_a_plain_error(self):
        with self.assertRaises(ValueError):
            an.local_text(10 ** 30, "UTC")


if __name__ == "__main__":
    unittest.main(verbosity=2)
