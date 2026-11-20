"""Tests of manual alignment: the AlignmentStore (gazewake/alignment.py), the shifts in the Session (set_offsets, effective_*, JSON, notes, the minute
table) and the routes api/rec/<rid>/alignment on a REAL server with a REAL session built from a synthetic export, a synthetic database and a synthetic
wristband-like CSV file. Every number has its arithmetic in a comment. No real data.
Run:  python -I -B -X utf8 tests/test_alignment.py"""
import csv
import datetime as dt
import http.client
import io
import json
import math
import os
import re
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

import contract  # noqa: E402
import contract_alignment  # noqa: E402
import synthetic  # noqa: E402
from gazewake import alignment, annotations, api_alignment, library, routes, server  # noqa: E402,F401  (api_alignment: importing it registers the routes)
from gazewake.alignment import AlignmentStore  # noqa: E402
from gazewake.session import Session  # noqa: E402

NS = 1_000_000_000
MIN = 60 * NS
KEY = "0123456789abcdef"                              # an arbitrary store key (16 hex characters)
_S: dict = {}


def wristband_csv(first_minute_ns: int, minutes: int = 3) -> bytes:
    """A wristband-like file at 1 Hz, made up: time_utc, HR [bpm] = 60 + 10 * (minute index) + (second index mod 10), EDA (uS) = 0.5 except every 5th
    second empty, a text column. It starts on a minute boundary and runs for `minutes` minutes."""
    rows = ["time_utc,HR [bpm],EDA (uS),Note"]
    for i in range(60 * minutes):
        t = dt.datetime.fromtimestamp(first_minute_ns // NS + i, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(f"{t},{60 + 10 * (i // 60) + i % 10},{'' if i % 5 == 4 else '0.5'},ok")
    return ("\r\n".join(rows) + "\r\n").encode("utf-8")


def build_world(tmp: Path, seconds: float = 300, seed: int = 1) -> dict:
    """<tmp>/SampleWalks/270720/P01/eyetracker/export.zip (+ signals/wristband.csv) and <tmp>/urban_heat.sqlite, as the library expects them."""
    zdir = tmp / "SampleWalks" / "270720" / "P01" / "eyetracker"
    (zdir / "signals").mkdir(parents=True)
    export = synthetic.build_export_zip(zdir / "export.zip", seconds=seconds, deflate=False, seed=seed)
    db_info = synthetic.build_urban_heat_db(tmp / "urban_heat.sqlite", export=export, seed=seed)
    first = export["start_ns"] // MIN * MIN
    (zdir / "signals" / "wristband.csv").write_bytes(wristband_csv(first))
    return {"root": tmp / "SampleWalks", "zip": zdir / "export.zip", "db": tmp / "urban_heat.sqlite", "signals": zdir / "signals" / "wristband.csv",
            "export": export, "db_info": db_info, "first_minute_ns": first}


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw align ü ")
    world = build_world(Path(tmp.name))
    _S.update(tmp=tmp, **world)
    _S["session"] = Session.open(world["zip"], db_path=world["db"], signals=[world["signals"]], tz="Europe/Vienna")
    _S["bare"] = Session.open(world["zip"])                               # no database, no route, no files


def tearDownModule():
    _S["tmp"].cleanup()


class Live:
    """A running server (the real session factory) over the entries that library.scan finds below the synthetic data folder."""

    def __init__(self, ann_dir: Path, root: Path | None = None, **kw):
        self.entries = list(library.scan(str(root or _S["root"]), db_path=str(_S["db"])))
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=ann_dir, **kw)
        self.srv.start_in_thread()
        self.port, self.base, self.rid = self.srv.server_address[1], f"/t/{self.srv.token}/", self.entries[0].rid

    def call(self, method: str, rel: str, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, (json.loads(data) if data and r.getheader("Content-Type", "").startswith("application/json") else data)

    def get(self, what: str):
        return self.call("GET", f"api/rec/{self.rid}/{what}")

    def put(self, revision, offsets, headers=None, raw=None):
        h = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps({"revision": revision, "offsets_s": offsets})
        return self.call("PUT", f"api/rec/{self.rid}/alignment", body=body, headers=h)

    def session(self):
        return self.srv.registry.session(self.rid)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# =====================================================================================================================
# the store
# =====================================================================================================================
class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "notes"
        self.store = AlignmentStore(self.dir, KEY)
        self.path = self.dir / f"alignment_{KEY}.json"

    def test_a_new_store_is_empty_and_writes_nothing(self):
        self.assertEqual((self.store.revision, self.store.offsets(), self.store.document()), (0, {}, {"version": 1, "revision": 0, "offsets_s": {}}))
        self.assertFalse(self.path.exists())
        self.assertIsNone(self.store.load_note)

    def test_replace_writes_the_documented_file(self):
        self.assertEqual(self.store.replace({"wristband": 12.5, "route": -3.0}, 0), 1)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"version": 1, "revision": 1, "offsets_s": {"wristband": 12.5, "route": -3.0}})
        self.assertEqual([p.name for p in self.dir.iterdir()], [f"alignment_{KEY}.json"])             # no temporary file is left
        self.assertEqual(self.store.replace({}, 1), 2)
        self.assertEqual(self.store.document(), {"version": 1, "revision": 2, "offsets_s": {}})

    def test_zero_shifts_are_not_stored_and_values_are_rounded_to_milliseconds(self):
        # round(1.23456, 3) = 1.235; round(-2.0004, 3) = -2.0; 0.0 and -0.0 mean "no shift" and are left out
        self.store.replace({"a": 0.0, "b": -0.0, "c": 1.23456, "d": -2.0004, "e": 0.0004}, None)
        self.assertEqual(self.store.offsets(), {"c": 1.235, "d": -2.0})
        self.assertEqual(alignment.validate_offsets({"x": -0.0}), {})

    def test_the_limits(self):
        self.assertEqual(alignment.validate_offsets({"a": 3600, "b": -3600.0}), {"a": 3600.0, "b": -3600.0})           # exactly an hour is fine
        for bad in (3600.001, -3600.0004, 1e308):                                       # the limit is checked before the rounding: 3600.0004 is already too much
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "between -3600 and 3600 seconds"):
                alignment.validate_offsets({"a": bad})
        with self.assertRaisesRegex(ValueError, "not a usable number"):                 # a whole number too large for a float
            alignment.validate_offsets({"a": 10 ** 400})
        self.assertEqual(len(alignment.validate_offsets({f"s{i}": 1.0 for i in range(40)})), 40)
        with self.assertRaisesRegex(ValueError, "at most 40"):
            alignment.validate_offsets({f"s{i}": 1.0 for i in range(41)})

    def test_bad_values_are_refused_in_plain_words_and_nothing_is_saved(self):
        for bad in (math.nan, math.inf, -math.inf, True, "5", None, [1], {"x": 1}):
            with self.subTest(repr(bad)):
                with self.assertRaises(ValueError) as cm:
                    self.store.replace({"wristband": bad}, 0)
                self.assertRegex(str(cm.exception), r"wristband.*(number|usable)")
        self.assertEqual((self.store.revision, self.path.exists()), (0, False))
        for not_a_dict in ([], "x", 5, None):
            with self.assertRaises(ValueError):
                alignment.validate_offsets(not_a_dict)

    def test_bad_names_are_refused(self):
        for bad in ("", "   ", "x" * 81, "a\nb", "a\x00b", 5, None):
            with self.subTest(repr(bad)):
                with self.assertRaises(ValueError):
                    alignment.validate_offsets({bad: 1.0})
        self.assertEqual(alignment.validate_offsets({"x" * 80: 1.0}), {"x" * 80: 1.0})

    def test_the_eye_trackers_clock_is_never_shiftable(self):
        for name in ("eye tracker", "Eye Tracker", "video", "VIDEO ", "gaze", "pupil", "fixations", "saccades", "blinks", "events"):
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, "one clock"):
                    alignment.validate_offsets({name: 1.0})
                with self.assertRaisesRegex(ValueError, "one clock"):
                    alignment.validate_offsets({name: 1.0}, allowed={name})            # even when somebody lists it as allowed

    def test_unknown_sources_are_refused_when_the_caller_knows_the_sources(self):
        with self.assertRaisesRegex(ValueError, "no source called 'nonsense'"):
            alignment.validate_offsets({"nonsense": 1.0}, allowed={"wristband"})
        self.assertEqual(alignment.validate_offsets({"wristband": 1.0}, allowed={"wristband"}), {"wristband": 1.0})
        with self.assertRaises(ValueError) as cm:                                      # a long name is shortened in the message
            alignment.validate_offsets({"y" * 70: 1.0}, allowed=set())
        self.assertIn("'" + "y" * 40 + "'", str(cm.exception))

    def test_conflicts(self):
        self.store.replace({"a": 1.0}, 0)
        with self.assertRaises(alignment.Conflict) as cm:
            self.store.replace({"a": 2.0}, 0)                                          # based on revision 0, the file is at 1
        self.assertEqual(cm.exception.revision, 1)
        self.assertEqual(self.store.offsets(), {"a": 1.0})                              # a refused save changes nothing
        self.assertEqual(self.store.replace({"a": 3.0}, None), 2)                       # None: overwrite, but build on the newest revision
        with self.assertRaises(ValueError):
            self.store.replace({}, True)                                                # a bool is not a revision
        with self.assertRaises(ValueError):
            self.store.replace({}, "1")

    def test_a_second_store_on_the_same_file_sees_saves_and_a_stale_save_is_refused_even_with_the_same_revision_number(self):
        other = AlignmentStore(self.dir, KEY)
        self.store.replace({"a": 1.0}, 0)
        self.assertEqual((other.current_revision(), other.offsets()), (1, {"a": 1.0}))
        other.replace({"a": 2.0}, 1)                                                    # revision 2 now; self.store still believes in 1
        with self.assertRaises(alignment.Conflict) as cm:
            self.store.replace({"a": 9.0}, 1)
        self.assertEqual(cm.exception.revision, 2)
        # the same revision number, different bytes (somebody edited the file by hand): also a conflict
        self.path.write_text(json.dumps({"version": 1, "revision": 2, "offsets_s": {"a": 7.0}}), encoding="utf-8")
        with self.assertRaises(alignment.Conflict):
            other.replace({"a": 1.0}, 2)
        self.assertEqual(other.offsets(), {"a": 7.0})

    def test_a_damaged_file_is_set_aside_with_a_plain_note(self):
        cases = {"not json": b"this is not json", "wrong version": b'{"version": 2, "revision": 1, "offsets_s": {}}',
                 "eye tracker shift": b'{"version": 1, "revision": 1, "offsets_s": {"video": 5}}', "NaN": b'{"version": 1, "revision": 1, "offsets_s": {"a": NaN}}',
                 "negative revision": b'{"version": 1, "revision": -1, "offsets_s": {}}', "list": b'{"version": 1, "revision": 1, "offsets_s": [1]}',
                 "not utf-8": b"\xff\xfe\x00"}
        self.dir.mkdir(parents=True, exist_ok=True)
        for n, (name, raw) in enumerate(cases.items(), 1):
            with self.subTest(name):
                self.path.write_bytes(raw)
                store = AlignmentStore(self.dir, KEY)
                self.assertEqual((store.revision, store.offsets()), (0, {}))
                self.assertIn(".bad", store.load_note)
                self.assertIn("every shift starts at zero", store.load_note)
                self.assertFalse(self.path.exists())
                self.assertEqual(len([p for p in self.dir.iterdir() if ".bad" in p.name]), n)    # .bad, .bad2, .bad3 ...: nothing is overwritten
                self.assertEqual(store.replace({"a": 1.0}, 0), 1)                                # saving works afterwards
                self.path.unlink()

    def test_a_file_that_vanishes_leaves_the_shifts_in_memory(self):
        self.store.replace({"a": 4.0}, 0)
        self.path.unlink()
        self.assertEqual((self.store.current_revision(), self.store.offsets()), (1, {"a": 4.0}))
        self.assertEqual(self.store.replace({"a": 5.0}, 1), 2)                          # and the next save writes the file out again
        self.assertTrue(self.path.exists())

    def test_a_failed_write_keeps_the_old_file_and_says_so_plainly(self):
        self.store.replace({"a": 1.0}, 0)
        before = self.path.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("secret disk detail")):
            with self.assertRaises(annotations.StoreError) as cm:
                self.store.replace({"a": 2.0}, 1)
        self.assertNotIn("secret", str(cm.exception))
        self.assertIn("could not save", str(cm.exception))
        self.assertEqual((self.path.read_bytes(), self.store.revision, self.store.offsets()), (before, 1, {"a": 1.0}))
        self.assertEqual([p.name for p in self.dir.iterdir()], [f"alignment_{KEY}.json"])             # the temporary file was removed again

    def test_old_temporary_files_of_a_crash_are_cleaned_but_fresh_ones_stay(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        old, fresh = self.dir / f"alignment_{KEY}.json.old1.tmp", self.dir / f"alignment_{KEY}.json.new1.tmp"
        old.write_bytes(b"x")
        fresh.write_bytes(b"x")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        self.store.replace({"a": 1.0}, 0)
        self.assertEqual((old.exists(), fresh.exists()), (False, True))

    def test_eight_saves_at_once_have_exactly_one_winner(self):
        """(The program keeps one store per file, see shared_store; two store objects on one file are protected by the instance lock of the program
        and by the fingerprint check, not by a lock they share.)"""
        results, gate = [], threading.Barrier(8)
        store = alignment.shared_store(self.dir, KEY)

        def go(i):
            gate.wait()
            try:
                results.append(("ok", store.replace({"a": float(i)}, 0)))
            except alignment.Conflict as c:
                results.append(("conflict", c.revision))
        threads = [threading.Thread(target=go, args=(i,)) for i in range(1, 9)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(r[0] for r in results), ["conflict"] * 7 + ["ok"])
        self.assertEqual([r[1] for r in results if r[0] == "conflict"], [1] * 7)
        self.assertEqual(AlignmentStore(self.dir, KEY).document()["revision"], 1)

    def test_one_shared_store_per_file(self):
        a = alignment.shared_store(self.dir, KEY)
        self.assertIs(alignment.shared_store(self.dir, KEY), a)
        self.assertIs(alignment.shared_store(str(self.dir) + os.sep, KEY), a)                          # the same folder, written another way
        self.assertIsNot(alignment.shared_store(self.dir, "fedcba9876543210"), a)

    def test_key_and_folder_are_checked(self):
        for bad in ("", "xyz", KEY.upper(), KEY + "0"):
            with self.assertRaises(ValueError):
                AlignmentStore(self.dir, bad)
        with self.assertRaisesRegex(annotations.StoreError, "program folder"):
            AlignmentStore(ROOT / "alignment_test_folder", KEY)
        self.assertFalse((ROOT / "alignment_test_folder").exists())


# =====================================================================================================================
# the shifts in the session
# =====================================================================================================================
def tracks_by_source(session) -> dict:
    out: dict = {}
    for t in session.tracks:
        out.setdefault(t.source, []).append(t)
    return out


class SessionShifts(unittest.TestCase):
    def setUp(self):
        self.s = _S["session"]
        self.s.set_offsets({}, revision=0)

    def tearDown(self):
        self.s.set_offsets({}, revision=0)

    # ---- the sources
    def test_the_sources_are_those_of_the_tracks_plus_the_route_and_never_the_eye_tracker(self):
        sources = self.s.alignment_sources()
        names = [x["source"] for x in sources]
        # the groups come in the documented order; "database" are the columns with a prefix nobody knows (the synthetic database has one: quality_index)
        self.assertEqual(names, ["wristband", "air sensor", "weather station", "phone GPS", "route", "database", "imported: wristband"])
        self.assertNotIn("eye tracker", names)
        by = {x["source"]: x for x in sources}
        self.assertEqual((by["database"]["label"], by["database"]["tracks"]), ("Other database columns", 1))
        counts = {k: len(v) for k, v in tracks_by_source(self.s).items()}
        self.assertEqual(by["wristband"]["tracks"], counts["wristband"])
        self.assertEqual(by["route"]["tracks"], 1)                                          # the 1 Hz speed line is part of the route ...
        self.assertEqual(by["phone GPS"]["tracks"], counts["phone GPS"] - 1)                # ... and not counted with the per-minute phone columns
        self.assertEqual(by["imported: wristband"]["tracks"], 2)                            # HR and EDA (the Note column is text and is left out)
        self.assertEqual(by["imported: wristband"]["label"], 'Imported file "wristband"')
        self.assertEqual(by["wristband"]["label"], "Wristband")
        self.assertEqual(by["wristband"]["note"], "one value per minute; aligned to about one minute (inferred)")
        self.assertEqual(by["route"]["note"], "about 1 second if the phone clock is right (not measured)")
        self.assertEqual(by["imported: wristband"]["note"], "imported file; times as given (use Alignment to shift)")
        d = json.loads(json.dumps({"version": 1, "revision": 0, "offsets_s": {}, "sources": sources}))
        contract.assert_ok(contract_alignment.check_alignment(d, json.loads(json.dumps(self.s.describe()))))

    def test_without_a_database_or_route_only_the_eye_tracker_remains_and_nothing_can_be_shifted(self):
        bare = _S["bare"]
        self.assertEqual(bare.alignment_sources(), [])
        with self.assertRaisesRegex(ValueError, "no source called 'route'"):
            bare.set_offsets({"route": 1.0})
        self.assertEqual(bare.set_offsets({}), 1)                                           # an empty set of shifts is always fine
        bare.set_offsets({}, revision=0)

    def test_a_route_alone_is_the_one_source_and_a_route_without_a_speed_line_still_has_a_clock_of_its_own(self):
        with_speed = Session.open(_S["zip"], gpx_path=self._gpx(speed=True))
        sources = with_speed.alignment_sources()
        self.assertEqual([(x["source"], x["tracks"]) for x in sources], [("route", 1)])             # the speed line is the route's track
        no_speed = Session.open(_S["zip"], gpx_path=self._gpx(speed=False), signals=[_S["signals"]])
        sources = no_speed.alignment_sources()
        self.assertEqual([(x["source"], x["tracks"]) for x in sources], [("route", 0), ("imported: wristband", 2)])   # the route comes before the imported files
        self.assertEqual(sources[0]["note"], "about 1 second if the phone clock is right (not measured)")
        no_speed.set_offsets({"route": 4.0})                                                       # and it can be shifted: the map route and the walk follow
        self.assertEqual(no_speed.effective_walk(), (no_speed.walk[0] + 4000.0, no_speed.walk[1] + 4000.0))

    def _gpx(self, speed: bool) -> Path:
        """A synthetic GPX file with or without the speed of its points (without: the session has no speed line)."""
        path = Path(_S["tmp"].name) / ("walk_speed.gpx" if speed else "walk_nospeed.gpx")
        data = synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=60)
        path.write_bytes(data if speed else re.sub(rb"<speed>[^<]*</speed>", b"", data))
        return path

    # ---- validation
    def test_set_offsets_validation(self):
        s = self.s
        for bad in ({"eye tracker": 1.0}, {"video": 1.0}, {"gaze": 1.0}, {"nonsense": 1.0}, {"wristband": math.nan}, {"wristband": math.inf}, {"wristband": True},
                    {"wristband": "5"}, {"wristband": 3600.001}, {"wristband": -3601}, {5: 1.0}, [("wristband", 1.0)], None):
            with self.subTest(repr(bad)):
                with self.assertRaises(ValueError):
                    s.set_offsets(bad)
        with self.assertRaisesRegex(ValueError, "one clock"):
            s.set_offsets({"eye tracker": 1.0})
        with self.assertRaisesRegex(ValueError, "whole number"):
            s.set_offsets({}, revision=True)
        with self.assertRaisesRegex(ValueError, "whole number"):
            s.set_offsets({}, revision=-1)
        self.assertEqual((s.offsets_s, s.alignment_revision), ({}, 0))                      # nothing was applied by any refused call

    def test_revisions_and_the_clean_copy(self):
        s = self.s
        self.assertEqual(s.set_offsets({"wristband": 1.0, "air sensor": 0.0, "route": -0.0}), 1)       # no revision given: the old one + 1
        self.assertEqual((s.alignment_revision, s.offsets_s), (1, {"wristband": 1.0}))                 # zero shifts are not listed
        self.assertEqual(s.set_offsets({"wristband": 1.23456}, revision=7), 7)
        self.assertEqual(s.offsets_s, {"wristband": 1.235})                                            # rounded to milliseconds
        got = s.offsets_s
        got["wristband"] = 99.0
        got["route"] = 5.0
        self.assertEqual(s.offsets_s, {"wristband": 1.235})                                            # the dictionary handed out is a copy
        self.assertEqual(s.set_offsets({}), 8)

    # ---- the data
    def test_without_shifts_the_effective_data_are_the_sessions_own(self):
        s = self.s
        self.assertIs(s.effective_tracks(), s.tracks)
        self.assertIs(s.effective_route(), s.route)
        self.assertEqual(s.effective_walk(), s.walk)
        self.assertEqual(s.describe()["alignment"], {"revision": 0, "offsets_s": {}})

    def test_a_shift_moves_the_data_of_that_source_later_and_nothing_else(self):
        s = self.s
        before = {t.id: t for t in s.tracks}
        s.set_offsets({"wristband": 12.5})                                                  # +12.5 s: every time stamp of the wristband + 12500 ms
        after = {t.id: t for t in s.effective_tracks()}
        self.assertEqual(list(after), list(before))                                          # same tracks in the same order
        for tid, t in before.items():
            if t.source == "wristband":
                self.assertEqual(list(after[tid].t_ms), [x + 12500.0 for x in t.t_ms], tid)
                self.assertIs(after[tid].v, t.v)                                             # the values are shared, not copied
                self.assertEqual((after[tid].kind, after[tid].dt_ms, after[tid].align, after[tid].label), (t.kind, t.dt_ms, t.align, t.label))
            else:
                self.assertIs(after[tid], t, tid)                                            # every other track is the very same object
        hr = [t for t in s.effective_tracks() if t.source == "wristband"]
        self.assertTrue(all(a.t_ms is hr[0].t_ms for a in hr))                               # the tracks of one source share one shifted time array
        self.assertIsNot(hr[0].t_ms, before[hr[0].id].t_ms)
        self.assertEqual(before["emp_hr_bpm"].t_ms[0], (_S["db_info"]["minute_ns"][0] - _S["export"]["start_ns"]) / 1e6)     # (the originals were not touched)
        self.assertEqual(s.effective_route().t_ns, s.route.t_ns)                              # route and walk did not move
        self.assertEqual(s.effective_walk(), s.walk)
        self.assertIs(s.effective_tracks(), s.effective_tracks())                            # built once per set of shifts ...
        first = s.effective_tracks()
        s.set_offsets({"wristband": 12.5})
        self.assertIsNot(s.effective_tracks(), first)                                         # ... and again for the next one

    def test_the_eye_tracker_stays_on_its_clock_whatever_is_shifted(self):
        s = self.s
        s.set_offsets({"wristband": 5.0, "air sensor": -5.0, "weather station": 7.0, "phone GPS": 3.0, "route": 9.0, "imported: wristband": 11.0})
        eye = [t for t in s.tracks if t.source == "eye tracker"]
        self.assertGreater(len(eye), 2)                                                      # the pupil lines and the per-minute eye tracker columns of the database
        mine = {t.id: t for t in s.effective_tracks()}
        for t in eye:
            self.assertIs(mine[t.id], t, t.id)                                               # not even a copy
        lanes = json.loads(json.dumps(s.lanes_json()))
        s.set_offsets({})
        self.assertEqual(json.loads(json.dumps(s.lanes_json())), lanes)                      # lanes, frame times and gaze do not depend on the shifts at all
        self.assertEqual(s.world_json()["start_ns"], str(_S["export"]["start_ns"]))

    def test_the_route_walk_and_speed_line_move_together(self):
        s = self.s
        ref = _S["db_info"]
        speed = next(t for t in s.tracks if t.id == "gps_speed_1hz")
        walk = s.walk
        s.set_offsets({"route": -5.0})                                                       # -5 s: the fix at time t is now at t - 5 s
        r = s.effective_route()
        self.assertEqual(list(r.t_ns), [g["t_ns"] - 5 * NS for g in ref["route"]])
        self.assertEqual((r.lat, r.lon, r.speed_ms, r.hacc_m), (s.route.lat, s.route.lon, s.route.speed_ms, s.route.hacc_m))      # positions are shared
        self.assertEqual(s.effective_walk(), (walk[0] - 5000.0, walk[1] - 5000.0))
        eff_speed = next(t for t in s.effective_tracks() if t.id == "gps_speed_1hz")
        self.assertEqual(list(eff_speed.t_ms), [x - 5000.0 for x in speed.t_ms])             # the speed line IS the route's data: it follows the route
        minute = next(t for t in s.effective_tracks() if t.id == "gps_dist_m")
        self.assertIs(minute, next(t for t in s.tracks if t.id == "gps_dist_m"))             # the per-minute phone columns follow "phone GPS", not "route"
        s.set_offsets({"phone GPS": 20.0})
        self.assertIs(s.effective_route(), s.route)
        self.assertEqual(list(next(t for t in s.effective_tracks() if t.id == "gps_dist_m").t_ms), [x + 20000.0 for x in minute.t_ms])
        self.assertIs(next(t for t in s.effective_tracks() if t.id == "gps_speed_1hz"), speed)

    def test_every_answer_uses_the_shifted_times_and_still_passes_the_contract(self):
        s = self.s
        base_tracks = json.loads(json.dumps(s.tracks_json()))
        base_route = json.loads(json.dumps(s.route_json()))
        base_session = json.loads(json.dumps(s.describe()))
        s.set_offsets({"wristband": 12.5, "route": -5.0, "imported: wristband": 2.0}, revision=4)
        d = json.loads(json.dumps(s.describe(), allow_nan=False))
        contract.assert_ok(contract.check_session(d))
        contract.assert_ok(contract_alignment.check_session_alignment(d))
        tracks = json.loads(json.dumps(s.tracks_json(), allow_nan=False))
        contract.assert_ok(contract.check_tracks(tracks, d))
        route = json.loads(json.dumps(s.route_json(), allow_nan=False))
        contract.assert_ok(contract.check_route(route, d))
        self.assertEqual(d["alignment"], {"revision": 4, "offsets_s": {"wristband": 12.5, "route": -5.0, "imported: wristband": 2.0}})
        for t in d["tracks"]:
            src = "route" if t["id"] == "gps_speed_1hz" else t["source"]
            shift = {"wristband": 12500.0, "route": -5000.0, "imported: wristband": 2000.0}.get(src, 0.0)
            self.assertEqual(tracks[t["id"]]["t_ms"], [None if x is None else x + shift for x in base_tracks[t["id"]]["t_ms"]], t["id"])
            self.assertEqual(tracks[t["id"]]["v"], base_tracks[t["id"]]["v"], t["id"])
        start = _S["export"]["start_ns"]
        self.assertEqual(route["t_ms"], [(g["t_ns"] - 5 * NS - start) / 1e6 for g in _S["db_info"]["route"]])
        self.assertEqual(route["lat"], base_route["lat"])
        self.assertEqual((d["walk"]["start_ms"], d["walk"]["end_ms"]), (base_session["walk"]["start_ms"] - 5000.0, base_session["walk"]["end_ms"] - 5000.0))
        self.assertEqual([t["n"] for t in d["tracks"]], [t["n"] for t in base_session["tracks"]])      # the track list itself does not change
        self.assertEqual(d["route"], base_session["route"])
        s.set_offsets({})
        self.assertEqual(json.loads(json.dumps(s.tracks_json())), base_tracks)              # and back to exactly what it was
        self.assertEqual(json.loads(json.dumps(s.route_json())), base_route)

    def test_a_shifted_source_gets_a_plain_note_and_the_rest_of_the_notes_stay(self):
        s = self.s
        base = list(s.notes)
        s.set_offsets({"air sensor": 12.0, "route": -1.5, "imported: wristband": 0.25})
        notes = s.notes
        self.assertEqual(notes[:len(base)], base)
        added = notes[len(base):]
        self.assertEqual(len(added), 3)
        tail = "(Alignment tab). The numbers and exports use the shifted times; a shift is a guess until it is confirmed."
        self.assertEqual(added[0], f"The air sensor is shifted by +12 s by you {tail}")
        self.assertEqual(added[1], f"The phone GPS route is shifted by -1.5 s by you {tail}")
        self.assertEqual(added[2], f'The imported file "wristband" is shifted by +0.25 s by you {tail}')
        self.assertEqual(s.describe()["notes"], notes)
        self.assertFalse(any(w in " ".join(added).lower() for w in ("path", "serial", "wearer", "recording_id")))   # (the contract forbids these words in the session JSON)
        s.set_offsets({})
        self.assertEqual(s.notes, base)

    def test_a_note_can_be_added_and_the_notes_attribute_can_be_replaced(self):
        s = Session.open(_S["zip"])
        n = len(s.notes)
        s.add_note("A made-up sentence.")
        self.assertEqual(s.notes[-1], "A made-up sentence.")
        self.assertEqual(len(s.notes), n + 1)
        s.notes = ["Only this."]
        self.assertEqual(s.notes, ["Only this."])

    # ---- the table
    def table(self):
        raw = self.s.table_csv([])
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
        head = rows[0]
        return head, {r[0]: dict(zip(head, r)) for r in rows[1:]}, [r[0] for r in rows[1:]]

    @staticmethod
    def iso(ns: int) -> str:
        return dt.datetime.fromtimestamp(ns // NS, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def cell(v) -> str:
        """How the table writes a value: whole numbers without a decimal point, no value as an empty cell."""
        return "" if v is None else str(int(v)) if float(v).is_integer() else repr(float(v))

    def test_the_minute_table_follows_the_shift_by_whole_rows(self):
        head, base, base_rows = self.table()
        hr = _S["db_info"]["values"]["emp_hr_bpm"]
        minutes = _S["db_info"]["minute_ns"]
        # A row shows the value in force at the MIDDLE of its minute, so a step shifted by d seconds lands ceil((d - 30) / 60) rows later:
        #   +90 s: (90 - 30) / 60 = 1.0 -> 1        +30 s: 0.0 -> 0        +30.001 s: 0.0000167 -> 1        +29.999 s: -0.0000167 -> 0
        #   -30 s: -60 / 60 = -1.0 -> -1             -29.999 s: -0.99998 -> 0                                  -90 s: -2.0 -> -2        +200 s: 2.83 -> 3
        for d, rows in ((90.0, 1), (30.0, 0), (30.001, 1), (29.999, 0), (-30.0, -1), (-29.999, 0), (-90.0, -2), (200.0, 3)):
            with self.subTest(shift=d):
                self.s.set_offsets({"wristband": d})
                head2, shifted, order = self.table()
                self.assertEqual(head2, head)
                for i, m in enumerate(minutes):
                    self.assertEqual(shifted[self.iso(m + rows * MIN)]["emp_hr_bpm"], self.cell(hr[i]), (i, rows))
                self.assertEqual(order, sorted(order))
                self.assertTrue(set(base_rows) <= set(order))                                    # rows are only ever added, never taken away
                for row in base_rows:                                                            # the air sensor did not move
                    self.assertEqual(shifted[row]["atmo_temp_c"], base[row]["atmo_temp_c"], row)
                if rows > 0:                                                                     # data shifted past the old end make new rows instead of being cut off
                    self.assertEqual(order[-1], self.iso(minutes[-1] + rows * MIN))
                    self.assertEqual(shifted[order[-1]]["atmo_temp_c"], "")
                self.s.set_offsets({})

    def test_an_unshifted_table_is_unchanged_by_the_new_machinery(self):
        head, rows, order = self.table()
        self.assertEqual(head[:2], ["time_utc", "time_local"])
        self.assertEqual(head[-1], "annotations")
        self.assertIn("emp_hr_bpm", head)
        self.assertEqual(order, sorted(order))
        self.s.set_offsets({"wristband": 5.0})
        self.s.set_offsets({})
        self.assertEqual(self.table()[1], rows)

    def test_the_imported_file_appears_in_the_table_as_minute_means_that_follow_its_shift(self):
        first = _S["first_minute_ns"]
        head, rows, _ = self.table()
        hr_col, eda_col = "sig_wristband_hr_minute_mean", "sig_wristband_eda_minute_mean"
        self.assertIn(hr_col, head)
        self.assertIn(eda_col, head)
        self.assertEqual(head.index(hr_col) < head.index("annotations"), True)
        # HR(i) = 60 + 10 * (i // 60) + (i % 10) for second i. Minute k holds i = 60k .. 60k+59: the digits 0..9 repeat six times (mean 4.5), so the mean is
        # 60 + 10k + 4.5 = 64.5, 74.5, 84.5; the file ends after 3 minutes, so minute 3 has no value.
        for k, want in enumerate((64.5, 74.5, 84.5)):
            self.assertAlmostEqual(float(rows[self.iso(first + k * MIN)][hr_col]), want, places=9)
        self.assertEqual(rows[self.iso(first + 3 * MIN)][hr_col], "")
        # EDA is 0.5 except every 5th second (i % 5 == 4), which is empty: the mean of the numbers that are there is 0.5
        self.assertAlmostEqual(float(rows[self.iso(first)][eda_col]), 0.5, places=12)
        # Shifted by +20 s, second i lies at i + 20, so minute k holds i = 60k - 20 .. 60k + 39:
        #   k = 0: i = 0..39 (four cycles of 0..9)            -> 60 + 4.5 = 64.5
        #   k = 1: i = 40..59 (20 values, mean 64.5) and i = 60..99 (40 values, 70 + 4.5 = 74.5)   -> (20 * 64.5 + 40 * 74.5) / 60 = 4270 / 60
        #   k = 2: i = 100..119 (20 values, 74.5) and i = 120..159 (40 values, 80 + 4.5 = 84.5)    -> (20 * 74.5 + 40 * 84.5) / 60 = 4870 / 60
        #   k = 3: i = 160..179 (20 values, 80 + 4.5)         -> 84.5
        self.s.set_offsets({"imported: wristband": 20.0})
        _, shifted, _ = self.table()
        for k, want in enumerate((64.5, 4270 / 60, 4870 / 60, 84.5)):
            self.assertAlmostEqual(float(shifted[self.iso(first + k * MIN)][hr_col]), want, places=9, msg=f"minute {k}")
        self.assertAlmostEqual(float(shifted[self.iso(first + 3 * MIN)][eda_col]), 0.5, places=12)

    def test_set_offsets_and_reads_from_many_threads_never_mix_two_sets_of_shifts(self):
        s = self.s
        errors, stop = [], threading.Event()
        shifts = [{"route": 10.0, "wristband": 10.0}, {"route": -10.0, "wristband": -10.0}, {}]
        walk0 = s.walk

        def writer():
            n = 0
            while not stop.is_set():
                s.set_offsets(shifts[n % 3])
                n += 1

        def reader():
            for _ in range(150):
                d = s.describe()
                off = d["alignment"]["offsets_s"].get("route", 0.0)
                # one answer = one snapshot: the walk and the notes must belong to the shifts reported in the same answer
                if d["walk"]["start_ms"] != walk0[0] + off * 1000.0:
                    errors.append(("walk", d["walk"], off))
                if len([n for n in d["notes"] if "is shifted by" in n]) != len(d["alignment"]["offsets_s"]):
                    errors.append(("notes", d["notes"], d["alignment"]))
                t = s.effective_tracks()
                r = s.effective_route()
                _ = (t, r, s.tracks_json())
        w = threading.Thread(target=writer)
        w.start()
        readers = [threading.Thread(target=reader) for _ in range(4)]
        for r in readers:
            r.start()
        for r in readers:
            r.join()
        stop.set()
        w.join()
        self.assertEqual(errors, [])


# =====================================================================================================================
# the routes, on a real server with a real session
# =====================================================================================================================
class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ann = Path(self.tmp.name) / "notes"
        self.live = Live(self.ann)
        self.addCleanup(self.live.close)
        self.L = self.live
        self.file = lambda: next(iter(self.ann.glob("alignment_*.json")), None)

    def test_the_feature_is_announced_and_get_answers_with_revision_0_and_the_sources(self):
        status, s = self.L.get("session")
        self.assertEqual(status, 200)
        self.assertIn("alignment", s["features"])
        status, d = self.L.get("alignment")
        self.assertEqual(status, 200)
        contract.assert_ok(contract_alignment.check_alignment(d, s))
        self.assertEqual((d["revision"], d["offsets_s"]), (0, {}))
        self.assertEqual(s["alignment"], {"revision": 0, "offsets_s": {}})
        by = {x["source"]: x for x in d["sources"]}
        counts: dict = {}
        for t in s["tracks"]:
            counts[t["source"]] = counts.get(t["source"], 0) + 1
        self.assertEqual(by["wristband"]["tracks"], counts["wristband"])
        self.assertEqual(by["imported: wristband"]["tracks"], 2)                       # found by library.scan in the folder 'signals' next to the zip
        self.assertEqual(by["route"]["tracks"], 1)
        self.assertNotIn("eye tracker", by)
        self.assertIsNone(self.file())                                                  # reading writes nothing

    def test_a_save_shifts_every_later_answer_and_is_kept_in_a_file_named_after_the_key(self):
        _, base_tracks = self.L.get("tracks")
        _, base_route = self.L.get("route")
        _, base_session = self.L.get("session")
        status, d = self.L.put(0, {"wristband": 12.5, "route": -5.0})
        self.assertEqual(status, 200)
        contract.assert_ok(contract_alignment.check_alignment(d))
        self.assertEqual((d["revision"], d["offsets_s"]), (1, {"wristband": 12.5, "route": -5.0}))
        self.assertEqual(self.L.get("alignment")[1], d)
        _, tracks = self.L.get("tracks")
        _, route = self.L.get("route")
        _, session = self.L.get("session")
        for t in session["tracks"]:
            shift = {"wristband": 12500.0}.get(t["source"], 0.0) + (-5000.0 if t["id"] == "gps_speed_1hz" else 0.0)
            self.assertEqual(tracks[t["id"]]["t_ms"], [x + shift for x in base_tracks[t["id"]]["t_ms"]], t["id"])
        self.assertEqual(route["t_ms"], [(g["t_ns"] - 5 * NS - _S["export"]["start_ns"]) / 1e6 for g in _S["db_info"]["route"]])
        self.assertEqual((route["lat"], route["lon"]), (base_route["lat"], base_route["lon"]))
        self.assertEqual(session["alignment"], {"revision": 1, "offsets_s": {"wristband": 12.5, "route": -5.0}})
        self.assertEqual(session["walk"], {"start_ms": base_session["walk"]["start_ms"] - 5000.0, "end_ms": base_session["walk"]["end_ms"] - 5000.0})
        self.assertTrue(any("The wristband is shifted by +12.5 s by you" in n for n in session["notes"]))
        contract.assert_ok(contract.check_tracks(tracks, session))
        contract.assert_ok(contract.check_route(route, session))
        f = self.file()
        self.assertEqual(f.name, f"alignment_{annotations.store_key(_S['export']['recording_id'])}.json")           # the hash of the recording id, like the annotations
        self.assertNotIn(_S["export"]["recording_id"], f.name)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"version": 1, "revision": 1, "offsets_s": {"wristband": 12.5, "route": -5.0}})
        self.assertNotIn(self.tmp.name.encode(), json.dumps([d, session]).encode())                                  # no path reaches the browser

    def test_a_shift_of_zero_and_an_empty_set_remove_the_shift_and_bring_the_data_back_exactly(self):
        _, base = self.L.get("tracks")
        self.L.put(0, {"wristband": 30.0})
        status, d = self.L.put(1, {"wristband": 0})
        self.assertEqual((status, d["revision"], d["offsets_s"]), (200, 2, {}))
        self.assertEqual(self.L.get("tracks")[1], base)
        self.assertEqual(self.L.put(2, {})[1]["revision"], 3)

    def test_a_stale_revision_is_409_with_the_revision_and_a_plain_sentence_and_changes_nothing(self):
        self.L.put(0, {"wristband": 1.0})
        status, d = self.L.put(0, {"wristband": 99.0})
        self.assertEqual(status, 409)
        self.assertEqual(d["revision"], 1)
        self.assertIn("time shifts", d["error"])
        self.assertNotIn("annotation", d["error"].lower())
        self.assertEqual(self.L.get("alignment")[1]["offsets_s"], {"wristband": 1.0})
        self.assertEqual(self.L.put(None, {"wristband": 2.0})[1]["revision"], 2)               # null: overwrite
        # the session follows the file also when the file was changed behind its back (another window, or a second library entry of one export)
        other = AlignmentStore(self.ann, annotations.store_key(_S["export"]["recording_id"]))
        other.replace({"air sensor": 4.0}, other.current_revision())
        status, d = self.L.get("alignment")
        self.assertEqual((d["revision"], d["offsets_s"]), (3, {"air sensor": 4.0}))
        self.assertEqual(self.L.session().offsets_s, {"air sensor": 4.0})
        self.assertEqual(self.L.get("session")[1]["alignment"]["revision"], 3)

    def test_bad_requests_are_400_with_a_plain_sentence_and_save_nothing(self):
        bad = {"unknown source": {"nonsense": 1.0}, "eye tracker": {"eye tracker": 1.0}, "video": {"video": 2.0}, "too far": {"wristband": 3600.5},
               "text": {"wristband": "5"}, "bool": {"wristband": True}, "null value": {"wristband": None}, "list": [1, 2], "string": "x"}
        for name, offsets in bad.items():
            with self.subTest(name):
                status, d = self.L.put(0, offsets)
                self.assertEqual(status, 400, d)
                self.assertRegex(d["error"], r"[.!]$")
                self.assertNotIn("Traceback", d["error"])
        for name, raw in (("not json", b"{nope"), ("NaN", b'{"revision": 0, "offsets_s": {"wristband": NaN}}'), ("no offsets", b'{"revision": 0}'),
                          ("no revision", b'{"offsets_s": {}}'), ("a list", b"[]"), ("revision text", b'{"revision": "0", "offsets_s": {}}'),
                          ("revision bool", b'{"revision": true, "offsets_s": {}}'), ("revision float", b'{"revision": 0.5, "offsets_s": {}}'),
                          ("huge number", b'{"revision": 0, "offsets_s": {"wristband": 1e999}}')):
            with self.subTest(name):
                status, d = self.L.put(0, None, raw=raw)
                self.assertEqual(status, 400, (name, d))
                self.assertIn("error", d)
        self.assertIn("one clock", self.L.put(0, {"video": 1.0})[1]["error"])
        self.assertIsNone(self.file())
        self.assertEqual(self.L.get("alignment")[1]["revision"], 0)

    def test_the_usual_write_checks_apply(self):
        h = {"Content-Type": "application/json"}
        self.assertEqual(self.L.put(0, {}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.L.put(0, {}, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.L.call("PUT", f"api/rec/{self.L.rid}/alignment", body="x" * 1_000_001, headers={**h, "Origin": f"http://127.0.0.1:{self.L.port}"})[0], 413)
        self.assertEqual(self.L.call("GET", "api/rec/0123456789abcdef/alignment")[0], 404)
        self.assertEqual(self.L.call("DELETE", f"api/rec/{self.L.rid}/alignment")[0], 405)
        self.assertEqual(self.L.call("POST", f"api/rec/{self.L.rid}/alignment", body="{}", headers=h)[0], 405)
        self.assertIsNone(self.file())

    def test_head_works_like_get(self):
        status, body = self.L.call("HEAD", f"api/rec/{self.L.rid}/alignment")
        self.assertEqual((status, body), (200, b""))

    def test_a_disk_problem_is_a_plain_500_and_the_session_is_not_shifted(self):
        with mock.patch("os.replace", side_effect=OSError("secret disk detail")):
            status, d = self.L.put(0, {"wristband": 5.0})
        self.assertEqual(status, 500)
        self.assertNotIn("secret", d["error"])
        self.assertEqual(self.L.session().offsets_s, {})
        self.assertEqual(self.L.get("alignment")[1]["revision"], 0)

    def test_eight_saves_at_once_have_one_winner_and_the_session_agrees_with_the_file(self):
        results, gate = [], threading.Barrier(8)

        def go(i):
            gate.wait()
            results.append(self.L.put(0, {"wristband": float(i), "route": float(-i)})[0])
        threads = [threading.Thread(target=go, args=(i,)) for i in range(1, 9)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [200] + [409] * 7)
        _, d = self.L.get("alignment")
        self.assertEqual(d["revision"], 1)
        self.assertEqual(self.L.session().offsets_s, d["offsets_s"])
        self.assertEqual(json.loads(self.file().read_text(encoding="utf-8"))["offsets_s"], d["offsets_s"])
        i = d["offsets_s"]["wristband"]
        self.assertEqual(d["offsets_s"]["route"], -i)                              # the two shifts of one request were applied together

    def test_the_saved_shifts_are_applied_when_a_recording_is_opened_the_first_time(self):
        self.L.put(0, {"wristband": 12.5, "route": -5.0, "imported: wristband": 3.0})
        _, tracks = self.L.get("tracks")
        _, route = self.L.get("route")
        again = Live(self.ann)                                                      # a new run of the program: new ids, same annotations folder
        self.addCleanup(again.close)
        self.assertNotEqual(again.rid, self.L.rid)
        s = again.session()
        self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": 12.5, "route": -5.0, "imported: wristband": 3.0}, 1))
        self.assertEqual(again.get("tracks")[1], tracks)
        self.assertEqual(again.get("route")[1], route)
        self.assertEqual(again.get("alignment")[1]["offsets_s"], {"wristband": 12.5, "route": -5.0, "imported: wristband": 3.0})
        self.assertEqual(again.put(1, {"wristband": 1.0, "route": -5.0, "imported: wristband": 3.0})[0], 200)       # the first save builds on the stored revision

    def test_shifts_of_sources_this_run_does_not_have_are_kept_in_the_file_not_shown_and_not_used(self):
        self.L.put(0, {"wristband": 2.0, "imported: wristband": 8.0})
        bare_root = Path(self.tmp.name) / "data2" / "SampleWalks" / "270720" / "P01" / "eyetracker"
        bare_root.mkdir(parents=True)
        (bare_root / "export.zip").write_bytes(Path(_S["zip"]).read_bytes())
        without = Live(self.ann, root=Path(self.tmp.name) / "data2" / "SampleWalks")                            # the same recording, no signals folder
        self.addCleanup(without.close)
        s = without.session()
        self.assertEqual(s.offsets_s, {"wristband": 2.0})
        self.assertTrue(any("1 saved time shift belongs to signals that are not loaded now" in n for n in s.notes), s.notes)
        status, d = without.get("alignment")
        self.assertEqual(d["offsets_s"], {"wristband": 2.0})
        self.assertNotIn("imported: wristband", [x["source"] for x in d["sources"]])
        self.assertEqual(without.put(1, {"wristband": 3.0})[0], 200)
        self.assertEqual(json.loads(self.file().read_text(encoding="utf-8"))["offsets_s"], {"wristband": 3.0, "imported: wristband": 8.0})
        self.assertEqual(self.L.get("alignment")[1]["offsets_s"], {"wristband": 3.0, "imported: wristband": 8.0})        # the first window sees both again

    def test_a_damaged_shifts_file_is_set_aside_the_recording_opens_and_the_page_is_told(self):
        self.ann.mkdir()
        (self.ann / f"alignment_{annotations.store_key(_S['export']['recording_id'])}.json").write_bytes(b"this is not json")
        live = Live(self.ann)
        self.addCleanup(live.close)
        status, s = live.get("session")
        self.assertEqual(status, 200)
        self.assertEqual(s["alignment"], {"revision": 0, "offsets_s": {}})
        self.assertTrue(any("time shifts" in n and "could not be read" in n for n in s["notes"]), s["notes"])
        self.assertTrue(any(p.name.endswith(".bad") for p in self.ann.iterdir()))
        self.assertNotIn(self.tmp.name, json.dumps(s))
        self.assertEqual(live.put(0, {"wristband": 1.0})[0], 200)

    def test_a_folder_that_cannot_hold_the_shifts_does_not_stop_the_recording_from_opening(self):
        with mock.patch.object(alignment, "shared_store", side_effect=annotations.StoreError("The annotations folder cannot be used.")):
            live = Live(self.ann)
            try:
                status, s = live.get("session")
                self.assertEqual(status, 200)
                self.assertTrue(any("saved time shifts could not be used" in n for n in s["notes"]), s["notes"])
            finally:
                live.close()


class Contract(unittest.TestCase):
    def test_the_validators_catch_bad_answers(self):
        good = {"version": 1, "revision": 0, "offsets_s": {}, "sources": [{"source": "wristband", "label": "Wristband", "tracks": 3, "note": "n"}]}
        self.assertEqual(contract_alignment.check_alignment(good), [])
        for bad in ({**good, "version": 2}, {**good, "revision": -1}, {**good, "offsets_s": {"wristband": math.nan}}, {**good, "offsets_s": {"eye tracker": 1}},
                    {**good, "offsets_s": {"wristband": 4000}}, {**good, "offsets_s": {"other": 1}}, {**good, "sources": [{"source": "eye tracker", "label": "Eye", "tracks": 1, "note": ""}]},
                    {**good, "sources": good["sources"] * 2}, {**good, "sources": [{"source": "wristband"}]}, [], None):
            with self.subTest(repr(bad)[:60]):
                self.assertTrue(contract_alignment.check_alignment(bad))
        self.assertTrue(contract_alignment.check_session_alignment({}))
        self.assertEqual(contract_alignment.check_session_alignment({"alignment": {"revision": 0, "offsets_s": {}}}), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
