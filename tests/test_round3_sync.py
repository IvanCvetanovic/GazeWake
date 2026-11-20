"""Regression tests for the findings of the round-3 review that belong to the comparison page, the shifts of two library entries of one export, the
self-test pages and the command line (ids D2, D3, D4, D9, S2, S3, S5, S6, U4, U17 of the review). The tests that show a defect failed on the code
before the fix (checked against a copy of the repository as it was); a few are GUARDS that hold before and after and keep something from breaking
(they say so in a comment). Synthetic data only; the real server and real sessions are used wherever the finding was about what comes out of a
running program.
Run:  python -I -B -X utf8 tests/test_round3_sync.py"""
import csv
import http.client
import io
import json
import math
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
import test_compare as tc  # noqa: E402
from test_cli import Base as CliBase  # noqa: E402
from test_routes import Env  # noqa: E402
from gazewake import alignment, annotations, compare, library, server  # noqa: E402  (importing server also loads the feature modules that register the routes)

NS = 1_000_000_000
BOM = b"\xef\xbb\xbf"


# ---------------------------------------------------------------------------------------------------- a world with a real session
def build_world(tmp: Path, seconds: float = 300) -> dict:
    """<tmp>/SampleWalks/<day>/<P01 | P02>/eyetracker/export.zip: the SAME export twice (two participant folders, identical bytes, so one recording id and
    one alignment file), and <tmp>/urban_heat.sqlite for it."""
    first = tmp / "SampleWalks" / "270720" / "P01" / "eyetracker"
    second = tmp / "SampleWalks" / "270721" / "P02" / "eyetracker"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    export = synthetic.build_export_zip(first / "export.zip", seconds=seconds, deflate=False)
    shutil.copyfile(first / "export.zip", second / "export.zip")
    db = synthetic.build_urban_heat_db(tmp / "urban_heat.sqlite", export=export)
    return {"root": tmp / "SampleWalks", "db": tmp / "urban_heat.sqlite", "export": export, "db_info": db}


class Live:
    """A running server (the real session factory) over the entries that library.scan finds below the synthetic data folder."""

    def __init__(self, root: Path, db: Path, ann_dir: Path, **kw):
        self.entries = list(library.scan(str(root), db_path=str(db)))
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=ann_dir, **kw)
        self.srv.start_in_thread()
        self.port, self.base = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.rids = [e.rid for e in self.entries]

    def call(self, method: str, rel: str, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, (json.loads(data) if data and r.getheader("Content-Type", "").startswith("application/json") else data)

    def get(self, rid: str, what: str):
        status, data = self.call("GET", f"api/rec/{rid}/{what}")
        assert status == 200, (what, status, data)
        return data

    def put(self, rid: str, revision, offsets):
        h = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        return self.call("PUT", f"api/rec/{rid}/alignment", body=json.dumps({"revision": revision, "offsets_s": offsets}), headers=h)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def without_identity(doc, rids=()):
    """The same JSON without what is meant to differ between two library entries: the id (also inside the video address) and the label."""
    text = json.dumps(doc)
    for rid in rids:
        text = text.replace(rid, "<rid>")
    doc = json.loads(text)
    for key in ("label",):
        doc.pop(key, None)
    return doc


def csv_rows(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data[3:].decode("utf-8"), newline="")))


# ====================================================================================================================
# D4 + S2: two library entries of one export share one alignment file; a shift saved through one shows in the other everywhere
# ====================================================================================================================
class TwoEntriesOfOneExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw sync r3 ")
        self.addCleanup(self.tmp.cleanup)
        self.world = build_world(Path(self.tmp.name))
        self.ann = Path(self.tmp.name) / "notes"
        self.live = Live(self.world["root"], self.world["db"], self.ann)
        self.addCleanup(self.live.close)
        self.a, self.b = self.live.rids
        self.assertEqual(len(self.live.rids), 2)

    def open_both(self):
        """Opens both sessions (the viewer's session JSON; this is how a person has both entries open) and returns the two answers."""
        return self.live.get(self.a, "session"), self.live.get(self.b, "session")

    def test_a_shift_saved_through_entry_a_shows_in_entry_b_in_every_answer(self):
        before_a, before_b = self.open_both()
        self.assertEqual((before_a["alignment"]["revision"], before_b["alignment"]["revision"]), (0, 0))
        status, saved = self.live.put(self.a, 0, {"route": 30.0, "wristband": 90.0})
        self.assertEqual((status, saved["revision"]), (200, 1))
        # nothing asks entry B's Alignment tab from here on: every other answer has to know the shifts by itself
        for what in ("session", "tracks", "route", "metrics", "compare"):
            with self.subTest(what):
                answer_a, answer_b = self.live.get(self.a, what), self.live.get(self.b, what)
                self.assertEqual(without_identity(answer_a, self.live.rids), without_identity(answer_b, self.live.rids))
        session_a, session_b = self.live.get(self.a, "session"), self.live.get(self.b, "session")
        self.assertEqual(session_b["alignment"], {"revision": 1, "offsets_s": {"route": 30.0, "wristband": 90.0}})
        self.assertEqual(session_b["walk"]["start_ms"], before_b["walk"]["start_ms"] + 30_000.0)        # the walk moved with the route
        self.assertEqual(session_a["walk"], session_b["walk"])

    def test_the_comparison_file_shows_one_recording_once_not_with_two_sets_of_shifts(self):
        self.open_both()
        self.live.put(self.a, 0, {"route": 20.0, "wristband": 600.0})
        status, data = self.live.call("GET", "api/compare.csv")
        self.assertEqual(status, 200)
        rows = csv_rows(data)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][1:], rows[2][1:])                      # the two entries are one recording: every number, time and note is the same
        self.assertNotEqual(rows[1][5], "")                             # (there is a distance to compare)

    def test_an_entry_opened_before_a_save_catches_up_when_it_is_next_used_not_only_when_its_alignment_tab_is_opened(self):
        self.open_both()
        self.live.put(self.a, 0, {"air sensor": 75.0})
        session_b = self.live.srv.registry.session(self.b)             # the program's own hand-out of a session
        self.assertEqual((session_b.alignment_revision, session_b.offsets_s), (1, {"air sensor": 75.0}))

    def test_a_file_changed_behind_the_programs_back_is_followed_too(self):
        self.open_both()
        key = annotations.store_key(self.world["export"]["recording_id"])
        other_window = alignment.AlignmentStore(self.ann, key)         # a second store object on the same file, as another window would have
        other_window.replace({"wristband": 45.0}, other_window.current_revision())
        for rid in (self.a, self.b):
            self.assertEqual(self.live.get(rid, "session")["alignment"], {"revision": 1, "offsets_s": {"wristband": 45.0}})

    def test_a_save_through_entry_b_shows_in_entry_a_and_a_stale_revision_is_still_refused(self):
        self.open_both()
        self.assertEqual(self.live.put(self.a, 0, {"route": 10.0})[0], 200)
        status, answer = self.live.put(self.b, 0, {"route": 99.0})      # B's page still believes revision 0
        self.assertEqual((status, answer["revision"]), (409, 1))
        self.assertEqual(self.live.put(self.b, 1, {"route": 12.0})[0], 200)
        for rid in (self.a, self.b):
            self.assertEqual(self.live.get(rid, "session")["alignment"], {"revision": 2, "offsets_s": {"route": 12.0}})

    def test_a_shifts_file_that_cannot_be_read_never_stops_an_answer(self):
        """GUARD (also true before the fix, which looked at no file): the new look at the shifts file on the way to every answer must not break one."""
        self.open_both()
        with mock.patch.object(alignment, "shared_store", side_effect=annotations.StoreError("secret detail")):
            for what in ("tracks", "route", "metrics", "compare", "session"):
                status, answer = self.live.call("GET", f"api/rec/{self.b}/{what}")
                self.assertEqual(status, 200, what)
                self.assertNotIn(b"secret", json.dumps(answer).encode())

    def test_the_video_route_does_not_look_at_the_shifts_file_but_the_data_routes_do(self):
        """GUARD for the cost of the fix: the video route asks for its session many times a second and must stay free of the file look."""
        self.open_both()
        with mock.patch.object(alignment, "follow_file", wraps=alignment.follow_file) as follow:
            status, _ = self.live.call("GET", f"video/{self.a}.mp4", headers={"Range": "bytes=0-9"})
            self.assertEqual(status, 206)
            follow.assert_not_called()
            self.assertEqual(self.live.call("GET", f"api/rec/{self.a}/tracks")[0], 200)
            follow.assert_called()

    def test_saves_and_reads_at_once_leave_both_sessions_with_the_newest_file(self):
        self.open_both()
        results, gate = [], threading.Barrier(6)

        def save(i):
            gate.wait()
            results.append(self.live.put(self.a, 0, {"route": float(i)})[0])

        def read(rid):
            gate.wait()
            for _ in range(6):
                self.live.get(rid, "tracks")
        threads = [threading.Thread(target=save, args=(i,)) for i in range(1, 4)] + [threading.Thread(target=read, args=(r,)) for r in (self.b, self.b, self.a)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [200, 409, 409])
        doc = self.live.get(self.a, "alignment")
        for rid in (self.a, self.b):
            self.assertEqual(self.live.get(rid, "session")["alignment"], {"revision": doc["revision"], "offsets_s": doc["offsets_s"]})


# ====================================================================================================================
# D2 + U4 + S3 + D3 (decisions 1 and 2): every number for "the walk" belongs to the walk cut to the recording; a walk wholly outside means the whole recording
# ====================================================================================================================
OUTSIDE_SENTENCE = "The walk lies outside the recording (check the time shift of the phone GPS in the Alignment tab), so the whole recording is used."
CUT_SENTENCE = "The walk reaches outside the recording; only the part inside the recording is counted."
CLOCKS_SENTENCE = "line up with the video only to about a minute"


def walk_at(first_s: float, last_s: float, **kw):
    """The standard 600 s test recording with a walk of one fix per second from `first_s` to `last_s` (recording seconds)."""
    n = int(last_s - first_s) + 1
    return tc.standard_walk(walk=(first_s * 1000.0, last_s * 1000.0), route=tc.make_route(tc.START_NS, [first_s * 1000.0 + 1000.0 * k for k in range(n)]), **kw)


class CountedWalkWithStubMetrics(unittest.TestCase):
    def summary(self, session, stub=None):
        stub = stub or tc.stub_metrics(tc.METRICS)
        with tc.patched(stub):
            return compare.summarise(session), stub

    def test_a_walk_that_ends_after_the_recording_is_counted_up_to_the_end(self):
        s, stub = self.summary(walk_at(500, 700))                                  # recording 600 s: the counted walk is 500 s .. 600 s
        self.assertEqual(s["walk"], {"start_ms": 500_000.0, "end_ms": 600_000.0, "start_local": "2026-08-06T09:15:00+02:00"})       # 09:06:40 + 500 s
        self.assertEqual(stub.calls, [("P01 - mock walk", 500_000.0, 600_000.0)])                    # the numbers are asked for the same stretch that is shown
        self.assertEqual(s["route"]["t_ms"][0], 0.0)
        self.assertEqual((s["route"]["t_ms"][-1], len(s["route"]["t_ms"])), (100_000.0, 101))     # no fix from beyond the recording is drawn, nor goes into the colour scale
        temp = next(t for t in s["tracks"] if t["id"] == "atmo_temp_c")
        self.assertLessEqual(temp["t_ms"][-1], 100_000.0 + 120_000.0)                            # the signals reach 120 s past the COUNTED walk, not past the uncut one
        self.assertEqual(s["notes"], [CUT_SENTENCE])
        self.assertEqual(tc.cc.check_summary(s), [])

    def test_the_csv_row_of_a_cut_walk_has_the_counted_start_and_duration_and_says_so(self):
        s, _ = self.summary(walk_at(500, 700))
        row = tc.parse_csv(compare.comparison_csv([("P01", s, "")]))[1]
        self.assertEqual(row[3:5], ["2026-08-06T09:15:00+02:00", "100"])                           # walk_start_local, walk_duration_s: 100 s, not the 200 s of the uncut walk
        self.assertIn(CUT_SENTENCE, row[-1])

    def test_a_walk_wholly_outside_the_recording_means_the_whole_recording_and_a_plain_sentence(self):
        for first, last in ((3600, 3900), (-4000, -3700), (601, 700)):             # an hour late, an hour early, starting a second after the recording ends
            with self.subTest(first=first):
                s, stub = self.summary(walk_at(first, last))
                self.assertIsNone(s["walk"])
                self.assertEqual(stub.calls, [("P01 - mock walk", 0.0, 600_000.0)])
                self.assertEqual(s["notes"][0], OUTSIDE_SENTENCE)
                self.assertNotIn(compare.NOTE_NO_VALUES, s["notes"])                   # the database is not to blame: the signals of the whole recording are there
                self.assertNotIn(compare.NOTE_NO_WALK, s["notes"])
                self.assertIn(compare.NOTE_ROUTE_OUTSIDE, s["notes"])                  # the route lies outside the compared stretch, so it is not drawn
                self.assertTrue(s["tracks"])
                self.assertEqual(tc.cc.check_summary(s), [])
                row = tc.parse_csv(compare.comparison_csv([("P01", s, "")]))[1]
                self.assertEqual(row[3:5], ["", ""])                                   # no counted walk: no walk start or duration under that name
                self.assertIn(OUTSIDE_SENTENCE, row[-1])
                self.assertNotIn("Urban Heat database", row[-1])

    def test_the_contract_validator_refuses_an_uncut_walk(self):
        s, _ = self.summary(walk_at(500, 700))
        self.assertEqual(tc.cc.check_summary(s), [])
        for name, walk in (("ends after the recording", {"start_ms": 500_000.0, "end_ms": 700_000.0}), ("starts before it", {"start_ms": -30_000.0, "end_ms": 100_000.0})):
            with self.subTest(name):
                problems = tc.cc.check_summary({**s, "walk": {**walk, "start_local": s["walk"]["start_local"]}})
                self.assertEqual(len(problems), 1)
                self.assertIn("COUNTED walk", problems[0])

    def test_no_walk_at_all_keeps_its_own_sentence(self):
        """GUARD (also true before the fix): a recording without any usable walk keeps its sentence; only a walk that lies outside gets the new one."""
        for walk in (None, (math.nan, 5.0), (9.0, 1.0)):
            with self.subTest(walk=walk):
                s, stub = self.summary(tc.standard_walk(walk=walk))
                self.assertEqual(s["notes"][0], compare.NOTE_NO_WALK)
                self.assertEqual(stub.calls, [("P01 - mock walk", 0.0, 600_000.0)])

    def test_the_window_in_the_page_data_is_the_window_the_metrics_are_asked_for(self):
        """GUARD (also true before the fix, when both were the uncut walk): whatever window the page shows, the numbers are worked out for that window."""
        for first, last in ((60, 360), (-30, 270), (500, 700), (3600, 3900)):
            with self.subTest(first=first):
                s, stub = self.summary(walk_at(first, last))
                (_, t0, t1), = stub.calls
                row = tc.parse_csv(compare.comparison_csv([("P01", s, "")]))[1]
                if s["walk"]:
                    self.assertEqual((s["walk"]["start_ms"], s["walk"]["end_ms"]), (t0, t1))
                    self.assertEqual(float(row[4]) * 1000.0, t1 - t0)
                else:
                    self.assertEqual((t0, t1, row[4]), (0.0, s["duration_ms"], ""))

    def test_the_csv_note_has_the_notes_of_the_numbers_but_not_the_sentence_about_the_clocks_on_every_row(self):
        clocks = "Wristband, air sensor and weather values line up with the video only to about a minute (inferred), so they cannot say what happened second by second."
        gps = "The phone GPS route covers only about 90 % of this stretch (gaps of 5 seconds or more are not counted), so the distance may be too short."
        s, _ = self.summary(walk_at(60, 360), stub=tc.stub_metrics({**tc.METRICS, "notes": [clocks, gps, gps]}))
        note = tc.parse_csv(compare.comparison_csv([("P01", s, "")]))[1][-1]
        self.assertEqual(note, gps)                                                  # said once; the clock sentence stays on the page, where it is said once for all walks


class CountedWalkOfARealSession(unittest.TestCase):
    """The review's own cases on a real recording: the route is shifted so that the walk reaches past the end, starts before the recording, or lies far away."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw sync r3 walk ")
        cls.world = build_world(Path(cls.tmp.name))
        info, start_ns = cls.world["db_info"], cls.world["export"]["start_ns"]
        cls.walk_s = ((info["walk_first_ns"] - start_ns) / NS, (info["walk_last_ns"] - start_ns) / NS)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.live = Live(self.world["root"], self.world["db"], Path(self.tmp.name) / f"notes {id(self)}")
        self.addCleanup(self.live.close)
        self.rid = self.live.rids[0]
        self.duration_ms = self.live.get(self.rid, "session")["duration_ms"]

    def shifted(self, route_s: float):
        if route_s:
            self.assertEqual(self.live.put(self.rid, 0, {"route": route_s})[0], 200)
        page = self.live.get(self.rid, "compare")
        metrics = self.live.get(self.rid, "metrics")                              # what the Metrics tab asks for "The walk": no t0 and no t1
        status, data = self.live.call("GET", "api/compare.csv")
        self.assertEqual(status, 200)
        rows = csv_rows(data)
        return page, metrics, dict(zip(rows[0], rows[1]))

    def test_a_walk_reaching_past_the_end_has_one_window_in_the_page_the_csv_and_the_metrics(self):
        shift = 90.0                                                              # the walk then ends 45 s after the 300 s recording
        page, metrics, row = self.shifted(shift)
        w0, w1 = (self.walk_s[0] + shift) * 1000.0, self.duration_ms
        self.assertGreater((self.walk_s[1] + shift) * 1000.0, self.duration_ms)
        self.assertAlmostEqual(page["walk"]["start_ms"], w0, places=2)
        self.assertAlmostEqual(page["walk"]["end_ms"], w1, places=2)
        self.assertAlmostEqual(metrics["window"]["t0_ms"], page["walk"]["start_ms"], places=2)
        self.assertAlmostEqual(metrics["window"]["t1_ms"], page["walk"]["end_ms"], places=2)
        self.assertAlmostEqual(page["metrics"]["window"]["duration_s"], (w1 - w0) / 1000.0, places=2)
        self.assertAlmostEqual(float(row["walk_duration_s"]), metrics["window"]["duration_s"], places=3)               # was the uncut duration next to numbers of the cut one
        self.assertEqual(row["walk_start_local"], page["walk"]["start_local"])
        self.assertLessEqual(page["route"]["t_ms"][-1], page["walk"]["end_ms"] - page["walk"]["start_ms"] + 1.0)         # nothing of the route beyond the recording is sent
        self.assertIn(CUT_SENTENCE, page["notes"])
        self.assertIn(CUT_SENTENCE, row["note"])
        self.assertTrue(any(CLOCKS_SENTENCE in n for n in page["metrics"]["notes"]), page["metrics"]["notes"])           # the numbers do say it ...
        self.assertNotIn(CLOCKS_SENTENCE, row["note"])                                                                   # ... and the page says it once for all walks, so the CSV row does not

    def test_a_walk_starting_before_the_recording_is_counted_from_its_start(self):
        shift = -60.0
        self.assertLess((self.walk_s[0] + shift), 0)
        page, metrics, row = self.shifted(shift)
        self.assertEqual(page["walk"]["start_ms"], 0.0)
        self.assertEqual(page["walk"]["start_local"], page["start_local"])           # the recording's own start, not a moment before it
        self.assertAlmostEqual(page["walk"]["end_ms"], (self.walk_s[1] + shift) * 1000.0, places=2)
        self.assertEqual((metrics["window"]["t0_ms"], row["walk_start_local"]), (0.0, page["start_local"]))
        self.assertAlmostEqual(float(row["walk_duration_s"]), metrics["window"]["duration_s"], places=3)
        self.assertIn(CUT_SENTENCE, row["note"])

    def test_a_walk_that_lies_wholly_outside_shows_the_same_window_everywhere_and_says_why(self):
        page, metrics, row = self.shifted(3600.0)                                 # the GPS clock is an hour off (or in the wrong zone)
        self.assertIsNone(page["walk"])
        self.assertEqual((metrics["window"]["t0_ms"], metrics["window"]["t1_ms"]), (0.0, page["metrics"]["window"]["t1_ms"]))        # the whole recording, as the compare page uses
        self.assertAlmostEqual(page["metrics"]["window"]["duration_s"], self.duration_ms / 1000.0, places=2)
        self.assertEqual(page["notes"][0], OUTSIDE_SENTENCE)
        self.assertNotIn(compare.NOTE_NO_VALUES, page["notes"])
        self.assertTrue(page["tracks"])                                           # the signals of the whole recording are there
        self.assertEqual((row["walk_start_local"], row["walk_duration_s"]), ("", ""))
        self.assertIn(OUTSIDE_SENTENCE, row["note"])
        self.assertNotIn("Urban Heat database", row["note"])
        self.assertGreater(page["metrics"]["eye"]["fixations"]["count"], 0)       # numbers of the whole recording, under a note that says so (not zeros)


# ====================================================================================================================
# S5: the developer self-test pages are served only by a server started in self-test mode
# ====================================================================================================================
class SelfTestPagesAreGated(unittest.TestCase):
    PAGES = ("static/selftest/alignment.html", "static/selftest/alignment.js", "static/selftest/compare.html", "static/selftest/e2e.js",
             "static/selftest/drawer_probe.js", "static/selftest/drawer_tabs.html", "static/selftest/drawer_tabs.js",
             # the self-test pages of the areas editor (tools/selftest_aoi.py, selftest_aoi_tab.py) and of the video hook (tools/selftest_scene.py)
             "static/selftest/aoi.html", "static/selftest/aoi.js", "static/selftest/aoi_geometry_cases.js", "static/selftest/aoi_overlay_cases.js",
             "static/selftest/aoi_tab.html", "static/selftest/aoi_tab.js", "static/selftest/aoi_tab_cases.js", "static/selftest/aoi_tab_wrapper.js",
             "static/selftest/video_scene.html", "static/selftest/video_scene.js",
             # the self-test pages of the Clap tab (tools/selftest_clap.py)
             "static/selftest/clap.html", "static/selftest/clap.js", "static/selftest/clap_sync_cases.js",
             # the self-test pages of the Statistics tab (tools/selftest_stats.py)
             "static/selftest/stats.html", "static/selftest/stats.js", "static/selftest/statistics_cases.js",
             # the self-test pages of the Survey tab (tools/selftest_survey.py)
             "static/selftest/survey.html", "static/selftest/survey.js", "static/selftest/survey_cases.js",
             # the self-test pages of the Stimulus tab (tools/selftest_stimulus.py) and of the presenter's scheduler (tools/selftest_stimulus_core.py)
             "static/selftest/stimulus.html", "static/selftest/stimulus.js", "static/selftest/stimulus_cases.js",
             "static/selftest/stimulus_core.html", "static/selftest/stimulus_core.js",
             # the self-test pages of the Live tab (tools/selftest_live.py)
             "static/selftest/live.html", "static/selftest/live.js", "static/selftest/live_cases.js",
             # the self-test pages of the Voice tab (tools/selftest_voice.py)
             "static/selftest/voice.html", "static/selftest/voice.js", "static/selftest/voice_cases.js",
             # the self-test pages of the Face tab (tools/selftest_face.py)
             "static/selftest/face.html", "static/selftest/face.js", "static/selftest/face_cases.js")

    def test_a_normal_server_does_not_serve_them_in_any_letter_case(self):
        env = Env(selftest=False)
        self.addCleanup(env.close)
        for rel in self.PAGES + ("static/SelfTest/alignment.html", "static/SELFTEST/e2e.js", "static/selftest/ALIGNMENT.HTML"):
            with self.subTest(rel):
                self.assertEqual(env.get(rel).status, 404)
                self.assertEqual(env.request("HEAD", rel).status, 404)
        self.assertEqual(env.get("static/selftest/alignment.html").json(), {"error": "Not found."})
        for rel in ("static/js/main.js", "static/js/compare.js", "static/css/compare.css", "compare", ""):
            with self.subTest(rel):
                self.assertEqual(env.get(rel).status, 200)                # the program itself is not affected

    def test_a_server_in_self_test_mode_serves_them(self):
        """GUARD (also true before the fix): the gate must not take the pages away from the developer's own drivers."""
        env = Env(selftest=True)
        self.addCleanup(env.close)
        for rel in self.PAGES:
            with self.subTest(rel):
                self.assertEqual(env.get(rel).status, 200)
        self.assertEqual(env.get("static/SelfTest/alignment.html").status, 200)        # NTFS ignores the letter case; the gate follows the mode, not the spelling

    def test_the_gate_holds_when_the_name_is_spelled_to_get_round_a_text_comparison(self):
        env = Env(selftest=False)
        self.addCleanup(env.close)
        for rel in ("static/selftest/./alignment.html", "static/selftest%2Falignment.html", "static//selftest/alignment.html", "static/selftest\\alignment.html",
                    "static/selftest/../selftest/alignment.html", "static/selftest./alignment.html", "static/selftest/alignment.html.", "static/selftest%20/alignment.html",
                    "static/SELFTE~1/alignment.html"):
            with self.subTest(rel):
                self.assertEqual(env.get(rel).status, 404)


# ====================================================================================================================
# S6: --annotations-dir may not be the folder of the database, the GPS file, a signals file or the database that is found by itself
# ====================================================================================================================
class NotesFolderMayNotBeAFolderOfData(CliBase):
    def zip_of_one(self):
        return str(self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip")

    def put_file(self, folder: Path, name: str) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"made up, never opened")
        return str(folder / name)

    def assert_refused(self, argv, folder: Path, **kw):
        code, out, err, calls = self.run_main(["--no-browser", *argv], **kw)
        self.assertEqual((code, calls["servers"]), (1, []), err)
        self.assertIn("The annotations folder must not be inside", err)
        self.assertIn("GazeWake does not write there", err)
        self.assertIn("--annotations-dir", err)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(self.before), "GazeWake created a file in that folder")

    def test_the_folder_of_the_database(self):
        folder = self.d / "db home"
        db = self.put_file(folder, "urban_heat.sqlite")
        self.before = ["urban_heat.sqlite"]
        self.assert_refused(["--zip", self.zip_of_one(), "--db", db, "--annotations-dir", str(folder)], folder)

    def test_a_folder_inside_the_folder_of_the_database(self):
        folder = self.d / "db home"
        db = self.put_file(folder, "urban_heat.sqlite")
        self.before = ["urban_heat.sqlite"]
        self.assert_refused(["--zip", self.zip_of_one(), "--db", db, "--annotations-dir", str(folder / "notes")], folder)
        self.assertFalse((folder / "notes").exists())

    def test_the_folder_of_the_gps_file(self):
        folder = self.d / "gps home"
        gpx = self.put_file(folder, "walk.gpx")
        self.before = ["walk.gpx"]
        self.assert_refused(["--zip", self.zip_of_one(), "--gpx", gpx, "--annotations-dir", str(folder)], folder)

    def test_the_folder_of_a_signals_file_also_the_second_one(self):
        folder, other = self.d / "signals home", self.d / "other signals"
        first, second = self.put_file(other, "one.csv"), self.put_file(folder, "two.csv")
        self.before = ["two.csv"]
        self.assert_refused(["--zip", self.zip_of_one(), "--signals", first, "--signals", second, "--annotations-dir", str(folder)], folder)

    def test_the_database_that_is_found_by_itself_next_to_the_data_folder(self):
        folder = self.d / "database" / "build"                         # <data folder>/../database/build/urban_heat.sqlite, as library.find_db looks for it
        self.put_file(folder, library.DB_NAME)
        self.before = [library.DB_NAME]
        self.assert_refused(["--data-root", str(self.data), "--annotations-dir", str(folder)], folder)

    def test_the_database_found_by_itself_when_the_data_folder_is_the_remembered_one(self):
        folder = self.d / "database" / "build"
        self.put_file(folder, library.DB_NAME)
        self.before = [library.DB_NAME]
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        self.settings.write_text(json.dumps({"version": 1, "data_root": str(self.data)}), encoding="utf-8")
        self.assert_refused(["--annotations-dir", str(folder)], folder)

    def test_the_database_found_by_itself_when_the_data_folder_is_chosen_in_the_window_leaves_no_file_behind_either(self):
        folder = self.d / "database" / "build"
        self.put_file(folder, library.DB_NAME)
        self.before = [library.DB_NAME]
        self.assert_refused(["--annotations-dir", str(folder)], folder, picker=str(self.data))
        self.assertFalse(self.settings.exists())                        # and the refused choice is not remembered

    def test_a_refusal_after_the_window_takes_back_only_what_this_start_made(self):
        # the notes folder is inside the data folder that is chosen in the window: the folder and its lock file were made a moment before the refusal ...
        code, out, err, calls = self.run_main(["--no-browser", "--annotations-dir", str(self.data / "notes")], picker=str(self.data))
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("must not be inside the folder with your recordings", err)
        self.assertFalse((self.data / "notes").exists())
        # ... but a lock file that an earlier start left in an existing folder is not ours to delete
        folder = self.d / "database" / "build"
        self.put_file(folder, library.DB_NAME)
        (folder / "gazewake.lock").write_bytes(b"x")
        self.before = [library.DB_NAME, "gazewake.lock"]
        self.assert_refused(["--annotations-dir", str(folder)], folder, picker=str(self.data))

    def test_the_data_folder_and_the_zip_folder_are_still_refused_and_a_separate_folder_still_works(self):
        """GUARD (also true before the fix): the older refusals stay, and a folder of its own still starts normally."""
        for folder in (self.data / "notes", self.data / "SampleWalks" / "270720" / "P01" / "eyetracker"):
            with self.subTest(folder.name):
                code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--annotations-dir", str(folder)])
                self.assertEqual((code, calls["servers"]), (1, []))
                self.assertIn("must not be inside the folder with your recordings", err)
        db_folder = self.d / "db home"
        db = self.put_file(db_folder, "urban_heat.sqlite")
        code, out, err, calls = self.run_main(["--no-browser", "--zip", self.zip_of_one(), "--db", db, "--annotations-dir", str(self.d / "my notes")])
        self.assertEqual((code, len(calls["servers"])), (0, 1), err)
        self.assertEqual(sorted(p.name for p in db_folder.iterdir()), ["urban_heat.sqlite"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
