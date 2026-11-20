"""The window enumeration of gazewake/metrics.py (`segment_windows`: the recording, the walk and every saved annotation, each with its window note) and the
proof that segments.csv did not change when that helper was made public (docs/FEATURES_SPEC.md section 1). Hand-made sessions only, synthetic data only.
Run:  python -I -B -X utf8 tests/test_metrics_windows.py

How the pin works. `GOLDEN` holds the SHA-256 of the bytes that the segments.csv route produced for each hand-made session BEFORE the helper existed (taken
from the code of 0.4.0). Every run builds the file again with the route (the code path the page uses) and again from the helper alone; both must equal the
stored digest, so a change of the order of the rows, of a window note, of the 5-second rule or of the rounding of the times fails at once. If the file is
changed on purpose, the new digests are written down here together with a line in docs/CHANGELOG.md that says what changed.
"""
import copy
import csv
import hashlib
import importlib
import io
import socket
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_metrics import arr, gaze, hand_session, intervals, make_session, route_ms, track  # noqa: E402
from gazewake import metrics, routes  # noqa: E402

NAN = float("nan")
LENGTH_MS = 60000.0

# the walks (milliseconds since the recording start) of the scenarios: inside the recording, reaching out of it at the start, wholly outside it, a single
# moment, and no walk at all; and a recording of length 0 (the odd corner: the recording row has no window and says "no walk")
WALKS = {"walk_inside": (10000.0, 40000.0), "walk_partly_outside": (-5000.0, 20000.0), "walk_wholly_outside": (70000.0, 90000.0),
         "walk_single_moment": (30000.0, 30000.0), "no_walk": None}

# saved annotations, as the store returns them (not in time order on purpose; two share a start and are ordered by id)
ITEMS = [
    {"id": "a5", "lane": "Annotation", "label": "after the end", "t0_ms": 500000.0, "t1_ms": 520000.0, "note": ""},
    {"id": "a1", "lane": "Annotation", "label": "crosses a square", "t0_ms": 20000.0, "t1_ms": 26000.0, "note": "made up"},
    {"id": "a2", "lane": "Annotation", "label": "looks at a thermometer", "t0_ms": 41000.0, "t1_ms": None, "note": ""},
    {"id": "a3", "lane": "Annotation", "label": "zero length", "t0_ms": 10000.0, "t1_ms": 10000.0, "note": ""},
    {"id": "a4", "lane": "Annotation", "label": "", "t0_ms": 50000.0, "t1_ms": 80000.0, "note": ""},
    {"id": "zz", "lane": "Other lane", "label": "same start, later id", "t0_ms": 12000.0, "t1_ms": 14000.0, "note": "second"},
    {"id": "yy", "lane": "Other lane", "label": "same start, earlier id", "t0_ms": 12000.0, "t1_ms": 15500.5, "note": "first"},
    {"id": "=1+1", "label": "=HYPERLINK(\"http://x\")", "t0_ms": -5000.0, "t1_ms": 3000.0, "note": "@note"},        # no lane key at all; starts before the recording
]


def pin_session(walk, duration_ms=LENGTH_MS):
    """The hand session of tests/test_metrics.py (gaze, fixations, saccades, blinks, pupil) with a route that has a hole, three signals and the given walk."""
    t = [1000.0 * i for i in range(31)] + [36000.0 + 1000.0 * i for i in range(24)]
    return hand_session(
        duration_ms=duration_ms, walk=walk, route=route_ms(t, [3 * i for i in range(len(t))]),
        tracks=[track("emp_hr_bpm", [0, 10000, 20000, 30000, 40000, 50000], [60, 62, 64, NAN, 70, 72], kind="step", dt=10000.0),
                track("gps_speed_1hz", [1000.0 * i for i in range(0, 60, 2)], [1.0 + 0.1 * i for i in range(30)], kind="line", source="phone GPS", unit="m/s"),
                track("gaze_pupil_left_mm", [0.0, 5000.0], [3.0, 3.5], kind="line", source="eye tracker", unit="mm")])


def scenarios():
    out = {name: pin_session(walk) for name, walk in WALKS.items()}
    out["zero_length_recording"] = make_session(duration_ms=0.0)
    return out


def api_module():
    api = importlib.import_module("gazewake.api_metrics")
    return api


def route_bytes(api, session, items):
    """The bytes the segments.csv route sends for this session and these saved annotations (the route handler itself, with a stand-in for the request)."""
    req = types.SimpleNamespace(session=lambda: session, store=lambda: types.SimpleNamespace(items=lambda: list(items)))
    return api.segments_route(req).body


def helper_bytes(api, session, items, windows=None):
    """The same file built from `metrics.segment_windows` alone, with only the formatting of the cells taken from api_metrics. `windows` replaces the helper's
    answer (used to prove that the comparison can fail)."""
    track_ids = [t.id for t in metrics.signal_tracks(session)]
    blank = [""] * (len(api.METRIC_COLUMNS) + len(api.SIGNAL_COLUMNS) * len(track_ids))
    rows = []
    for s in (metrics.segment_windows(session, copy.deepcopy(items)) if windows is None else windows):
        head = [api._cell(s.segment_id), api._cell(s.label), s.kind, api._cell(s.lane), api._cell(s.note)]
        if s.cut is None:
            rows.append(head + [""] * 5 + [api._cell(s.window_note)] + blank)
            continue
        m = metrics.compute(session, *s.window)
        t0, t1 = s.cut
        by_id = {x["id"]: x for x in m["signals"]}
        times = [api._seconds(t0), api._seconds(t1), metrics.local_iso(session, t0) or "", metrics.local_iso(session, t1) or "", api._number((t1 - t0) / 1000.0)]
        cells = [api._number(api._dig(m, path)) for _, path in api.METRIC_COLUMNS]
        for tid in track_ids:
            cells += [api._number(by_id.get(tid, {}).get(key)) for _, key in api.SIGNAL_COLUMNS]
        rows.append(head + times + [api._cell(s.window_note)] + cells)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(api.segments_header(track_ids))
    writer.writerows(rows)
    return ("﻿" + out.getvalue()).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# SHA-256 of the segments.csv bytes of each scenario, taken from the 0.4.0 code (before metrics.segment_windows existed). The sessions are built by hand_session,
# make_session, route_ms and track of tests/test_metrics.py: a change of those fixtures changes the digests for a reason that has nothing to do with segments.csv;
# then write the new digests down from the route (test_the_file_built_from_the_helper_alone_has_the_same_bytes keeps checking helper against route meanwhile).
GOLDEN = {
    "walk_inside": "629fc2bc9dabe580db52ef4164628e0f62b9e6383a71f081cbb639aa9ce54250",
    "walk_partly_outside": "b3608fa87649099aff1db639b9fc111caf29b006f5c692e925d33d3bab0709cf",
    "walk_wholly_outside": "7012bb1d7cc434890aeaae255beaa940cacf4cca1f11c5f279ff5b09e5c1dc31",
    "walk_single_moment": "8bc7ee8136773a0e5326438016c30a2640b03f30190a1ecc912bdf99251885d0",
    "no_walk": "b72321aca154b20dad0286326ad1c61d8629319eb977a9a1547f9be4446e86ca",
    "zero_length_recording": "18f1ffc8811e0a6697f32980a49227016d4402ed5a0b3ace5127d45bedc14c5b",
}

# (segment_id, start_video_s, end_video_s, duration_s, window_note) of every row, written out so that a difference can be read
POINT = "A mark without an end: the 5 seconds after it are used."
CLIPPED = "The stretch reaches outside the recording; only the part inside is counted."
OUTSIDE = "The stretch lies outside the recording, so there is nothing to count."
NO_WALK = "This recording has no walk (no phone GPS route), so there are no numbers for it."
ANNOTATION_ROWS = [
    ("annotation:=1+1", "0.000", "3.000", "3", CLIPPED),
    ("annotation:a3", "10.000", "15.000", "5", POINT),
    ("annotation:yy", "12.000", "15.501", "3.5005", ""),                  # 15500.5 ms: three decimals for the time, up to six for the length
    ("annotation:zz", "12.000", "14.000", "2", ""),
    ("annotation:a1", "20.000", "26.000", "6", ""),
    ("annotation:a2", "41.000", "46.000", "5", POINT),
    ("annotation:a4", "50.000", "60.000", "10", CLIPPED),
    ("annotation:a5", "60.000", "60.000", "0", OUTSIDE),
]
WINDOW_ROWS = {
    "walk_inside": [("recording", "0.000", "60.000", "60", ""), ("walk", "10.000", "40.000", "30", "")] + ANNOTATION_ROWS,
    "walk_partly_outside": [("recording", "0.000", "60.000", "60", ""), ("walk", "0.000", "20.000", "20", metrics.WALK_CLIPPED_NOTE)] + ANNOTATION_ROWS,
    "walk_wholly_outside": [("recording", "0.000", "60.000", "60", ""), ("walk", "0.000", "60.000", "60", metrics.WALK_OUTSIDE_NOTE)] + ANNOTATION_ROWS,
    "walk_single_moment": [("recording", "0.000", "60.000", "60", ""), ("walk", "0.000", "60.000", "60", metrics.WALK_POINT_NOTE)] + ANNOTATION_ROWS,
    "no_walk": [("recording", "0.000", "60.000", "60", ""), ("walk", "", "", "", NO_WALK)] + ANNOTATION_ROWS,
}


def read_rows(data: bytes):
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    return [dict(zip(rows[0], row)) for row in rows[1:]]


class SegmentsCsvIsUnchanged(unittest.TestCase):
    """Exit criterion 5 of Phase 0: segments.csv has the same bytes as before the helper was made public."""

    @classmethod
    def setUpClass(cls):
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()
        cls.api = api_module()
        cls.sessions = scenarios()

    @classmethod
    def tearDownClass(cls):
        routes.FEATURES.discard("metrics")
        cls.snapshot.__exit__(None, None, None)

    def test_the_route_still_sends_the_bytes_of_0_4_0(self):
        for name, session in self.sessions.items():
            with self.subTest(name):
                self.assertEqual(digest(route_bytes(self.api, session, ITEMS)), GOLDEN[name])

    def test_the_file_built_from_the_helper_alone_has_the_same_bytes(self):
        for name, session in self.sessions.items():
            with self.subTest(name):
                self.assertEqual(helper_bytes(self.api, session, ITEMS), route_bytes(self.api, session, ITEMS))
                self.assertEqual(digest(helper_bytes(self.api, session, ITEMS)), GOLDEN[name])

    def test_the_identity_and_window_columns_are_the_ones_written_out_here(self):
        for name, expected in WINDOW_ROWS.items():
            with self.subTest(name):
                got = [(r["segment_id"], r["start_video_s"], r["end_video_s"], r["duration_s"], r["window_note"]) for r in read_rows(route_bytes(self.api, self.sessions[name], ITEMS))]
                self.assertEqual(got, expected)

    def test_a_recording_of_length_zero_keeps_its_odd_corner(self):
        recs = read_rows(route_bytes(self.api, self.sessions["zero_length_recording"], ITEMS))
        self.assertEqual([(r["segment_id"], r["window_note"]) for r in recs[:2]], [("recording", NO_WALK), ("walk", NO_WALK)])
        self.assertTrue(all(r[c] == "" for r in recs[:2] for c in ("start_video_s", "end_video_s", "duration_s", "gaze_samples")))

    def test_the_comparison_can_fail(self):
        """A helper that changed the order, a note, the 5-second rule or the rounding would be caught: each of these changes gives other bytes."""
        session = self.sessions["walk_inside"]
        good = metrics.segment_windows(session, copy.deepcopy(ITEMS))
        want = route_bytes(self.api, session, ITEMS)
        self.assertEqual(helper_bytes(self.api, session, ITEMS, good), want)
        wrong_order = good[:2] + good[2:][::-1]
        wrong_note = [s._replace(window_note="") if s.point else s for s in good]
        wrong_five = [s._replace(cut=(s.cut[0], s.cut[0] + 4000.0)) if s.point else s for s in good]
        wrong_rounding = [s._replace(cut=(s.cut[0], round(s.cut[1] / 1000.0) * 1000.0)) if s.cut else s for s in good]        # (15500.5 ms would become 16 s)
        wrong_label = [s._replace(label="(no label)") if s.label == "zero length" else s for s in good]
        for what, windows in (("order", wrong_order), ("note", wrong_note), ("five seconds", wrong_five), ("rounding", wrong_rounding), ("label", wrong_label)):
            with self.subTest(what):
                self.assertNotEqual(windows, good)
                self.assertNotEqual(helper_bytes(self.api, session, ITEMS, windows), want)


class Enumeration(unittest.TestCase):
    """What `segment_windows` returns, row by row."""

    def windows(self, walk, items=None, **kw):
        """The helper's answer; the saved annotations are a copy of ITEMS unless given, so that no test sees what another one did to the shared fixture."""
        return metrics.segment_windows(pin_session(walk, **kw), copy.deepcopy(ITEMS) if items is None else items)

    def test_the_order_is_recording_walk_then_the_annotations_by_start_and_id(self):
        ids = [s.segment_id for s in self.windows(WALKS["walk_inside"])]
        self.assertEqual(ids, ["recording", "walk"] + [f"annotation:{i}" for i in ("=1+1", "a3", "yy", "zz", "a1", "a2", "a4", "a5")])
        self.assertEqual([s.kind for s in self.windows(WALKS["no_walk"])][:3], ["recording", "walk", "annotation"])

    def test_the_answer_is_a_new_list_and_the_items_are_left_alone(self):
        """The list is this test's own, deliberately not in time order, so that a helper which sorts the caller's list in place (the annotation store's own list,
        say) changes it and fails here whatever the other tests did before."""
        items = [{"id": "z", "lane": "L", "label": "late", "t0_ms": 30000.0, "t1_ms": 31000.0, "note": ""},
                 {"id": "b", "lane": "L", "label": "same start, later id", "t0_ms": 12000.0, "t1_ms": 13000.0, "note": ""},
                 {"id": "a", "lane": "L", "label": "same start, earlier id", "t0_ms": 12000.0, "t1_ms": 14000.0, "note": ""},
                 {"id": "c", "lane": "L", "label": "early", "t0_ms": 5000.0, "t1_ms": None, "note": ""}]
        before = copy.deepcopy(items)
        a, b = self.windows(WALKS["walk_inside"], items), self.windows(WALKS["walk_inside"], items)
        self.assertEqual([s.segment_id for s in a], ["recording", "walk", "annotation:c", "annotation:a", "annotation:b", "annotation:z"])
        self.assertEqual(a, b)
        self.assertIsNot(a, b)
        self.assertEqual(items, before)
        self.assertEqual([i["id"] for i in items], ["z", "b", "a", "c"], "the caller's list keeps its own order")

    def test_the_fields_of_one_annotation(self):
        by = {s.segment_id: s for s in self.windows(WALKS["walk_inside"])}
        a1 = by["annotation:a1"]
        self.assertEqual((a1.label, a1.kind, a1.lane, a1.note, a1.window, a1.cut, a1.point, a1.window_note),
                         ("crosses a square", "annotation", "Annotation", "made up", (20000.0, 26000.0), (20000.0, 26000.0), False, ""))
        a2 = by["annotation:a2"]
        self.assertEqual((a2.window, a2.cut, a2.point, a2.window_note), ((41000.0, 46000.0), (41000.0, 46000.0), True, POINT))
        self.assertEqual(by["annotation:a3"].window, (10000.0, 15000.0), "zero length counts as a point")

    def test_a_window_outside_the_recording_is_cut_to_an_empty_one_at_the_nearest_end(self):
        by = {s.segment_id: s for s in self.windows(WALKS["walk_inside"])}
        self.assertEqual((by["annotation:a5"].window, by["annotation:a5"].cut, by["annotation:a5"].window_note), ((500000.0, 520000.0), (60000.0, 60000.0), OUTSIDE))
        self.assertEqual((by["annotation:a4"].window, by["annotation:a4"].cut, by["annotation:a4"].window_note), ((50000.0, 80000.0), (50000.0, 60000.0), CLIPPED))
        first = by["annotation:=1+1"]
        self.assertEqual((first.window, first.cut, first.window_note), ((-5000.0, 3000.0), (0.0, 3000.0), CLIPPED))
        self.assertEqual((first.lane, first.label), ("", '=HYPERLINK("http://x")'), "the cell guard against formulas is the file's business, not the helper's")

    def test_an_empty_label_gets_the_words_no_label(self):
        by = {s.segment_id: s for s in self.windows(WALKS["walk_inside"])}
        self.assertEqual(by["annotation:a4"].label, "(no label)")

    def test_a_point_and_a_clipped_point_say_both(self):
        items = [{"id": "p", "lane": "L", "label": "late mark", "t0_ms": 58000.0, "t1_ms": None, "note": ""}]
        (_, _, p) = self.windows(WALKS["walk_inside"], items)
        self.assertEqual((p.window, p.cut, p.window_note), ((58000.0, 63000.0), (58000.0, 60000.0), POINT + " " + CLIPPED))

    def test_the_recording_and_the_walk_rows(self):
        rec, walk = self.windows(WALKS["walk_inside"], [])
        self.assertEqual((rec.segment_id, rec.label, rec.kind, rec.window, rec.cut, rec.point, rec.window_note), ("recording", "Whole recording", "recording", (0.0, 60000.0), (0.0, 60000.0), False, ""))
        self.assertEqual((walk.segment_id, walk.label, walk.kind, walk.window, walk.cut, walk.window_note), ("walk", "The walk", "walk", (10000.0, 40000.0), (10000.0, 40000.0), ""))
        for name, sentence in (("walk_partly_outside", metrics.WALK_CLIPPED_NOTE), ("walk_wholly_outside", metrics.WALK_OUTSIDE_NOTE), ("walk_single_moment", metrics.WALK_POINT_NOTE)):
            with self.subTest(name):
                walk = self.windows(WALKS[name], [])[1]
                self.assertEqual(walk.window_note, sentence)
                self.assertEqual(walk.window, metrics.walk_window(pin_session(WALKS[name])) or (0.0, LENGTH_MS))

    def test_without_a_walk_the_walk_row_has_no_window(self):
        walk = self.windows(None, [])[1]
        self.assertEqual((walk.segment_id, walk.window, walk.cut, walk.window_note), ("walk", None, None, NO_WALK))

    def test_the_walk_row_is_the_default_window_that_the_routes_use(self):
        for name, walk in WALKS.items():
            session = pin_session(walk)
            with self.subTest(name):
                row = metrics.segment_windows(session, [])[1]
                if walk is None:
                    self.assertIsNone(row.window)
                else:
                    self.assertEqual(row.window, metrics.default_window(session))

    def test_the_shifted_data_are_used_when_the_session_has_them(self):
        session = pin_session(WALKS["walk_inside"])
        session.effective_walk = lambda: (20000.0, 30000.0)
        self.assertEqual(metrics.segment_windows(session, [])[1].window, (20000.0, 30000.0))

    def test_a_start_that_is_not_a_number_is_refused_with_the_plain_sentence(self):
        with self.assertRaises(ValueError):
            self.windows(WALKS["walk_inside"], [{"id": "x", "t0_ms": "soon", "t1_ms": None}])

    def test_it_is_public_with_the_documented_fields(self):
        self.assertIn("segment_windows", metrics.__all__)
        self.assertIn("SegmentWindow", metrics.__all__)
        self.assertEqual(metrics.SegmentWindow._fields, ("segment_id", "label", "kind", "lane", "note", "window", "cut", "point", "window_note"))

    def test_it_opens_no_file_and_no_connection(self):
        session = pin_session(WALKS["walk_inside"])
        items = copy.deepcopy(ITEMS)
        with mock.patch("builtins.open", side_effect=AssertionError("a file was opened")), mock.patch("os.mkdir", side_effect=AssertionError("a folder was made")), \
                mock.patch.object(socket, "socket", side_effect=AssertionError("a connection was made")), \
                mock.patch.object(socket, "create_connection", side_effect=AssertionError("a connection was made")):
            self.assertEqual(len(metrics.segment_windows(session, items)), 2 + len(ITEMS))

    def test_a_cut_window_is_what_compute_reports(self):
        session = pin_session(WALKS["walk_inside"])
        for s in metrics.segment_windows(session, copy.deepcopy(ITEMS)):
            if s.cut is not None:
                w = metrics.compute(session, *s.window)["window"]
                with self.subTest(s.segment_id):
                    self.assertEqual((w["t0_ms"], w["t1_ms"], w["duration_s"]), (s.cut[0], s.cut[1], (s.cut[1] - s.cut[0]) / 1000.0))


class SentencesStayInStepWithApiMetrics(unittest.TestCase):
    """api_metrics.py takes the four sentences from metrics.py and keeps its old names for them (test_metrics.py compares POINT_NOTE with segments.js); they must stay the same words."""

    @classmethod
    def setUpClass(cls):
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()
        cls.api = api_module()

    @classmethod
    def tearDownClass(cls):
        routes.FEATURES.discard("metrics")
        cls.snapshot.__exit__(None, None, None)

    def test_the_four_sentences_are_the_same(self):
        self.assertEqual(metrics.SEGMENT_POINT_NOTE, self.api.POINT_NOTE)
        self.assertEqual(metrics.SEGMENT_CLIPPED_NOTE, self.api.CLIPPED_NOTE)
        self.assertEqual(metrics.SEGMENT_OUTSIDE_NOTE, self.api.OUTSIDE_NOTE)
        self.assertEqual(metrics.SEGMENT_NO_WALK_NOTE, self.api.NO_WALK_NOTE)

    def test_the_five_seconds_are_the_same_in_the_sentence_and_the_rule(self):
        self.assertIn(f"{int(metrics.POINT_WINDOW_MS // 1000)} seconds", metrics.SEGMENT_POINT_NOTE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
