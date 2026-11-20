"""Tests of the track snapshot of gazewake/session.py: Session.add_tracks / remove_tracks (copy-on-write), Track.restricted and the readers that must keep
restricted tracks out of every table. Synthetic data only; the tracks made here are made up (a few numbers from a seeded generator), no face file exists.

What is pinned, and how it is made to fail:
  * a read that STARTED before a writer swapped the snapshot gives the old answer, whole (TrapSession: a Session whose snapshot getter runs the writer right
    after the reader's first look; deterministic, no threads, no sleeps), for describe, tracks_json, table_csv, alignment_sources, notes, effective_tracks;
  * the same under real threads (a seeded stress run: readers loop while a writer alternates add and remove; every read is internally consistent);
  * a published track list is never modified; no answer of any route changes when tracks are attached (two servers, compared byte for byte);
  * a shift saved before the tracks were attached is applied by the next look at the shifts file;
  * every central check fails on a mutated scratch copy of the source (class Mutants; the anchor count is asserted OUTSIDE the try).
Run:  python -I -B -X utf8 tests/test_session_tracks.py"""
import array
import concurrent.futures
import csv
import dataclasses
import http.client
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import synthetic  # noqa: E402
from gazewake import alignment, annotations, compare, library, metrics, server  # noqa: E402
from gazewake import session as sess  # noqa: E402
from gazewake.session import FACE_SOURCE, Session, Track  # noqa: E402

NS = 1_000_000_000
MIN = 60 * NS
RID = "0123456789abcdef"
WRISTBAND = "Wristband (Empatica)"
FACE_GROUP = "Face camera (estimated)"
FACE_IDS = ("face_move_a_est", "face_move_b_est", "face_move_c_est")
STEP_ID = "face_move_minute_est"
NOTE = "Face analysis: these lines are estimates of facial movement from a separate face recording, made up for a test."
ANN = [{"label": "first", "t0_ms": 1000.0, "t1_ms": None}, {"label": "second", "t0_ms": 61000.0, "t1_ms": 130000.0}]
IN_MUTANT_COPY = bool(os.environ.get("GAZEWAKE_A2_MUTANT"))
_W: dict = {}


def wristband_csv(first_minute_ns: int, minutes: int = 3) -> bytes:
    import datetime as dt
    rows = ["time_utc,HR [bpm],EDA (uS),Note"]
    for i in range(60 * minutes):
        t = dt.datetime.fromtimestamp(first_minute_ns // NS + i, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(f"{t},{60 + 10 * (i // 60) + i % 10},{'' if i % 5 == 4 else '0.5'},ok")
    return ("\r\n".join(rows) + "\r\n").encode("utf-8")


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw tracks ü ")
    base = Path(tmp.name)
    zdir = base / "SampleWalks" / "270720" / "P01" / "eyetracker"
    (zdir / "signals").mkdir(parents=True)
    export = synthetic.build_export_zip(zdir / "export.zip", seconds=300, deflate=False, seed=1)
    synthetic.build_urban_heat_db(base / "urban_heat.sqlite", export=export, seed=1)
    (zdir / "signals" / "wristband.csv").write_bytes(wristband_csv(export["start_ns"] // MIN * MIN))
    _W.update(tmp=tmp, root=base / "SampleWalks", zip=zdir / "export.zip", db=base / "urban_heat.sqlite", signals=zdir / "signals" / "wristband.csv", export=export)


def tearDownModule():
    _W["tmp"].cleanup()


def open_session(cls=Session, *, signals=True, db=True, rid=RID):
    return cls.open(_W["zip"], db_path=_W["db"] if db else None, signals=[_W["signals"]] if signals else [], rid=rid)


def face_tracks(*, seed: int = 5, n: int = 40, step_ms: float = 200.0, mid: bool = False, with_step: bool = False) -> list[Track]:
    """Made-up estimates: three lines on one shared 200 ms time axis (some values missing), optionally one in the group that sorts FIRST (so it lands in the
    middle of the list) and optionally one step track of one value per minute. The source and the restricted flag are given wrong on purpose."""
    rnd = random.Random(seed)
    t_ms = array.array("d", (k * step_ms for k in range(n)))
    out = []
    for i, tid in enumerate(FACE_IDS):
        values = array.array("d", (math.nan if (k + i) % 7 == 3 else round(rnd.random() * 4, 3) for k in range(n)))
        out.append(Track(id=tid, group=WRISTBAND if (mid and i == 0) else FACE_GROUP, label=f"Face camera: estimated movement {'abc'[i]}", unit="score 0 to 5", kind="line",
                         dt_ms=None, t_ms=t_ms, v=values, source="not the right source", align="shifted in the Alignment tab; not measured",
                         description="An estimate of facial movement made up for a test.", restricted=False))
    if with_step:
        out.append(Track(id=STEP_ID, group=FACE_GROUP, label="Face camera: estimated movement, one value per minute", unit="score 0 to 5", kind="step", dt_ms=60000.0,
                         t_ms=array.array("d", (60000.0 * k for k in range(5))), v=array.array("d", [1.5, 2.5, math.nan, 3.5, 0.5]), source="wristband",
                         align="shifted in the Alignment tab; not measured", description="An estimate made up for a test.", restricted=False))
    return out


def ids_of(s) -> list[str]:
    return [t.id for t in s.tracks]


def csv_rows(data: bytes) -> list[list[str]]:
    assert data[:3] == b"\xef\xbb\xbf"
    return list(csv.reader(io.StringIO(data.decode("utf-8")[1:], newline="")))


def set_state(s, *, face: bool, shifts: dict | None = None, mid: bool = True, revision: int = 3) -> None:
    """Brings a session to ONE exact state (the same on every call): the face tracks there or not, and the saved shifts."""
    s.remove_tracks(FACE_SOURCE)
    if face:
        s.add_tracks(face_tracks(mid=mid), note=NOTE)
    s.set_offsets(shifts or {}, revision=revision)


class Base(unittest.TestCase):
    def snapshot_of(self, s):
        return (s._shift, list(s.tracks), json.dumps(s.describe(1), sort_keys=True), s.table_csv(ANN))

    def assertRefused(self, s, fragment, *args, **kw):
        """add_tracks refuses with a plain sentence that contains `fragment`, and the session is exactly as before (the same snapshot object)."""
        before = self.snapshot_of(s)
        with self.assertRaisesRegex(ValueError, fragment):
            s.add_tracks(*args, **kw)
        after = self.snapshot_of(s)
        self.assertIs(after[0], before[0], "a refused add_tracks must not swap the snapshot")
        self.assertEqual(after[1:], before[1:])


# =====================================================================================================================
# add_tracks
# =====================================================================================================================
class AddTracks(Base):
    def test_added_tracks_are_restricted_and_get_the_source_whatever_the_caller_built(self):
        s = open_session()
        mine = face_tracks()
        ids = s.add_tracks(mine, note=NOTE)
        self.assertEqual(ids, list(FACE_IDS))
        added = [t for t in s.tracks if t.id in FACE_IDS]
        self.assertEqual([t.id for t in added], list(FACE_IDS))
        self.assertTrue(all(t.restricted is True and t.source == FACE_SOURCE == "face camera" for t in added))
        self.assertTrue(all(t.restricted is False and t.source == "not the right source" for t in mine), "the caller's own objects stay as they were")
        self.assertTrue(all(t not in s.tracks for t in mine))

    def test_the_arrays_are_copied_and_the_shared_time_axis_stays_shared(self):
        s = open_session()
        mine = face_tracks()
        s.add_tracks(mine)
        a, b, c = (next(t for t in s.tracks if t.id == i) for i in FACE_IDS)
        self.assertIs(a.t_ms, b.t_ms)
        self.assertIs(b.t_ms, c.t_ms)
        self.assertIsNot(a.t_ms, mine[0].t_ms)
        self.assertIsNot(a.v, mine[0].v)
        before = list(a.v)
        mine[0].v[0] = 99.0
        mine[0].t_ms[0] = -5.0
        self.assertEqual([x for x in a.v if x == x], [x for x in before if x == x])
        self.assertEqual(a.t_ms[0], 0.0)

    def test_the_order_is_a_stable_sort_by_group_and_the_old_ones_do_not_move(self):
        s = open_session()
        base = ids_of(s)
        groups = {t.id: t.group for t in s.tracks}
        s.add_tracks(face_tracks(mid=True), note=NOTE)
        last_wristband = max(i for i, t in enumerate(base) if groups[t] == WRISTBAND)
        want = base[:last_wristband + 1] + ["face_move_a_est"] + base[last_wristband + 1:] + ["face_move_b_est", "face_move_c_est"]
        self.assertEqual(ids_of(s), want)
        s.remove_tracks(FACE_SOURCE)
        self.assertEqual(ids_of(s), base)

    def test_describe_marks_only_the_restricted_tracks_and_the_contract_holds(self):
        s = open_session()
        plain = s.describe()
        self.assertTrue(all("restricted" not in t for t in plain["tracks"]), "nothing is marked while nothing was added")
        s.add_tracks(face_tracks(), note=NOTE)
        d = json.loads(json.dumps(s.describe(), allow_nan=False))
        marked = {t["id"] for t in d["tracks"] if t.get("restricted") is True}
        self.assertEqual(marked, set(FACE_IDS))
        self.assertTrue(all("restricted" not in t for t in d["tracks"] if t["id"] not in FACE_IDS))
        self.assertEqual({t["id"]: t["n"] for t in d["tracks"] if t["id"] in FACE_IDS}, {i: 40 for i in FACE_IDS})
        contract.assert_ok(contract.check_session(d))
        contract.assert_ok(contract.check_tracks(json.loads(json.dumps(s.tracks_json(), allow_nan=False)), d))

    def test_tracks_json_serves_the_values_with_a_gap_as_null(self):
        s = open_session()
        s.add_tracks(face_tracks())
        got = s.tracks_json()["face_move_a_est"]
        self.assertEqual(got["t_ms"], [k * 200.0 for k in range(40)])
        want = [None if k % 7 == 3 else v for k, v in enumerate(face_tracks()[0].v)]
        self.assertEqual(got["v"], [None if x is None or x != x else x for x in want])
        self.assertEqual(sum(v is None for v in got["v"]), len([k for k in range(40) if k % 7 == 3]))

    def test_values_that_are_not_finite_are_kept_and_shown_as_null(self):
        s = open_session()
        t = face_tracks()[:1]
        t[0].v[1], t[0].v[2] = math.inf, -math.inf
        s.add_tracks(t)
        v = s.tracks_json()["face_move_a_est"]["v"]
        self.assertEqual((v[1], v[2]), (None, None))
        json.dumps(s.tracks_json(), allow_nan=False)

    def test_nothing_changes_while_nothing_was_added(self):
        s = open_session()
        self.assertIs(s.effective_tracks(), s.tracks)
        self.assertTrue(all("Face" not in n and "face" not in n for n in s.notes))
        with self.assertRaises(AttributeError):
            s.tracks = []
        self.assertEqual(s.remove_tracks(FACE_SOURCE), [])
        self.assertEqual(s.add_tracks([]), [])

    def test_the_published_list_is_never_modified(self):
        s = open_session()
        before = s.tracks
        copy_of_before = list(before)
        s.add_tracks(face_tracks(mid=True))
        self.assertEqual(before, copy_of_before, "add_tracks must build a new list")
        self.assertIsNot(s.tracks, before)
        after_add = s.tracks
        copy_after_add = list(after_add)
        s.remove_tracks(FACE_SOURCE)
        self.assertEqual(after_add, copy_after_add, "remove_tracks must build a new list")
        self.assertEqual(ids_of(s), [t.id for t in copy_of_before])

    def test_a_no_op_does_not_swap_the_snapshot(self):
        s = open_session()
        s.add_tracks(face_tracks(), note=NOTE)
        shift = s._shift
        self.assertEqual(s.add_tracks([]), [])
        for nothing in ("nobody", [], ["no_such_id"], ["gaze_pupil_left_mm"], "wristband", "eye tracker", None, [5, None, b"x"], iter(())):
            self.assertEqual(s.remove_tracks(nothing), [], nothing)
        self.assertIs(s._shift, shift, "a call that changes nothing must not build a new snapshot (the shifted copies stay cached)")

    def test_a_second_add_for_the_same_source_is_refused_until_it_is_removed(self):
        s = open_session()
        s.add_tracks(face_tracks()[:1])
        self.assertRefused(s, "Signals of this source are attached already. Remove them first.", face_tracks()[1:2])
        self.assertEqual(s.remove_tracks(FACE_SOURCE), ["face_move_a_est"])
        self.assertEqual(s.add_tracks(face_tracks()[1:2]), ["face_move_b_est"])

    def test_replace_swaps_the_old_lines_for_the_new_ones_in_one_snapshot_and_the_old_snapshot_stays_whole(self):
        s = open_session(TrapSession)
        s.add_tracks(face_tracks(seed=5), note=NOTE)
        s.set_offsets({"wristband": 5.0, "face camera": 2.0}, revision=4)
        old = s._shift
        old_values = {t.id: repr(list(t.v)) for t in old.base if t.id in FACE_IDS}          # (repr: a gap is nan, and nan is not equal to itself)
        swaps = []
        s._after_assign = lambda x: swaps.append(x.__dict__["_real_shift"])
        other = "Face analysis: the second note."
        self.assertEqual(s.add_tracks(face_tracks(seed=6, n=30), note=other, replace=True), list(FACE_IDS))
        self.assertEqual(len(swaps), 1, "the lines that went and the lines that came are ONE assignment of the snapshot")
        new = swaps[0]
        self.assertEqual(sorted(t.id for t in new.base).count("face_move_a_est"), 1, "no line twice")
        self.assertEqual({t.id for t in new.base}, {t.id for t in old.base})
        self.assertEqual({t.id: len(t.v) for t in new.base if t.id in FACE_IDS}, {i: 30 for i in FACE_IDS}, "the new numbers")
        self.assertEqual({t.id: repr(list(t.v)) for t in old.base if t.id in FACE_IDS}, old_values, "the old snapshot still holds the old numbers, whole")
        self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": 5.0, "face camera": 2.0}, 4), "without offsets_s the shifts stay as they are, the face one included")
        self.assertIn(other, s.notes)
        self.assertNotIn(NOTE, s.notes, "the note of the lines that went went with them")
        self.assertEqual(s.notes.count(other), 1)
        s._after_assign = None
        s.add_tracks(face_tracks(seed=11), replace=True)                                                       # (no note this time: the note of the lines that went does not stay)
        self.assertNotIn(other, s.notes)
        self.assertNotIn(NOTE, s.notes)
        s.add_tracks(face_tracks(seed=6), note=other, replace=True)
        self.assertRefused(s, "Nothing was added", face_tracks(seed=7))              # (without replace the refusal stays)
        before = s._shift
        with self.assertRaisesRegex(ValueError, "Track 1 is not a Track object"):
            s.add_tracks(["not a track"], replace=True)
        self.assertIs(s._shift, before, "a refused replace keeps the lines that were there")
        self.assertEqual(s.add_tracks([], replace=True), [])
        self.assertIs(s._shift, before, "an empty list is a no-op, with replace too")
        first = open_session()
        self.assertEqual(first.add_tracks(face_tracks(), note=NOTE, replace=True), list(FACE_IDS), "replace on a session that has none is an ordinary add")

    def test_the_shifts_of_the_file_land_in_the_same_snapshot_as_the_lines(self):
        s = open_session(TrapSession)
        s.set_offsets({"wristband": 5.0}, revision=2)
        swaps = []
        s._after_assign = lambda x: swaps.append((x.alignment_revision, x.offsets_s, [t.id for t in x.tracks if t.id in FACE_IDS], [round(t.t_ms[0], 3) for t in x.effective_tracks() if t.id in FACE_IDS]))
        names = {"face camera": 3.0, "wristband": 6.0, "a source this recording does not have": 1.0}
        s.add_tracks(face_tracks(), note=NOTE, offsets_s=names, revision=9)
        self.assertEqual(swaps, [(9, {"face camera": 3.0, "wristband": 6.0}, list(FACE_IDS), [3000.0] * 3)], "ONE assignment: the lines, their shift, the other shift and the revision; the unknown name is left out")
        s._after_assign = None
        s.add_tracks(face_tracks(seed=8), note=NOTE, replace=True, offsets_s={"wristband": 6.0})
        self.assertEqual((s.alignment_revision, s.offsets_s), (10, {"wristband": 6.0}), "offsets_s replaces the shifts as a whole; no revision given: the next one")
        self.assertEqual(s.add_tracks(face_tracks(seed=9), note=NOTE, replace=True, offsets_s={}, revision=0), list(FACE_IDS))
        self.assertEqual((s.alignment_revision, s.offsets_s), (0, {}))
        before = s._shift
        for bad in ({"wristband": float("nan")}, {"face camera": 4000.0}, {"face camera": True}, [("face camera", 1.0)], "face camera"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    s.add_tracks(face_tracks(seed=10), note=NOTE, replace=True, offsets_s=bad)
                self.assertIs(s._shift, before, "nothing changed")
        for bad_revision in (-1, True, 1.5, "3"):
            with self.subTest(revision=bad_revision):
                with self.assertRaises(ValueError):
                    s.add_tracks(face_tracks(seed=10), note=NOTE, replace=True, offsets_s={}, revision=bad_revision)
                self.assertIs(s._shift, before)
        s.add_tracks(face_tracks(seed=10), note=NOTE, replace=True, offsets_s={"eye tracker": 1.0, "face camera": 1.5}, revision=3)        # (like set_offsets(drop_unknown=True): a name the session does not have is left out, an eye clock too)
        self.assertEqual((s.alignment_revision, s.offsets_s), (3, {"face camera": 1.5}))

    def test_the_note_is_derived_present_while_the_tracks_are_there_and_gone_with_them(self):
        s = open_session()
        base_notes = list(s.notes)
        s.add_tracks(face_tracks(), note=NOTE)
        self.assertEqual(s.notes.count(NOTE), 1)
        self.assertEqual(s.notes, base_notes + [NOTE])
        self.assertEqual(s.describe()["notes"], base_notes + [NOTE])
        s.set_offsets({"wristband": 12.0, "face camera": 2.5})
        self.assertEqual(s.notes[:len(base_notes) + 1], base_notes + [NOTE], "the note sits before the sentences about the shifts and survives set_offsets")
        self.assertEqual(s.notes.count(NOTE), 1)
        s.remove_tracks(FACE_SOURCE)
        self.assertNotIn(NOTE, s.notes)
        self.assertNotIn(NOTE, s.describe()["notes"])
        self.assertTrue(all("face" not in n.lower() for n in s.notes))
        after_remove = list(s.notes)
        s.add_tracks(face_tracks())                                   # attached again WITHOUT a note: the old sentence must not come back
        self.assertEqual(s.notes, after_remove)

    def test_after_an_add_and_a_remove_every_answer_is_that_of_a_session_that_never_had_tracks(self):
        for shifts in ({}, {"wristband": WRIST_SHIFT, "imported: wristband": 5.0}):
            never, cycled = open_session(), open_session()
            for x in (never, cycled):
                x.set_offsets(shifts, revision=4)
            cycled.add_tracks(face_tracks(mid=True, with_step=True), note=NOTE)
            cycled.set_offsets({**shifts, "face camera": 2.0}, revision=5)
            cycled.remove_tracks(FACE_SOURCE)
            cycled.set_offsets(shifts, revision=4)
            for name, read in (("describe", lambda x: x.describe(2)), ("tracks_json", lambda x: x.tracks_json()), ("table_csv", lambda x: x.table_csv(ANN)),
                               ("alignment_sources", lambda x: x.alignment_sources()), ("notes", lambda x: x.notes), ("ids", ids_of),
                               ("effective", lambda x: [(t.id, tuple(t.t_ms)) for t in x.effective_tracks()]), ("offsets", lambda x: (x.offsets_s, x.alignment_revision))):
                self.assertEqual(read(cycled), read(never), f"{name}, shifts {shifts}")
            self.assertEqual(json.dumps(cycled.describe(2), sort_keys=True), json.dumps(never.describe(2), sort_keys=True))

    def test_a_note_stays_while_some_of_its_tracks_are_left(self):
        s = open_session()
        s.add_tracks(face_tracks(), note=NOTE)
        self.assertEqual(s.remove_tracks(["face_move_b_est"]), ["face_move_b_est"])
        self.assertEqual(s.notes.count(NOTE), 1)
        self.assertEqual(s.remove_tracks(["face_move_a_est", "face_move_c_est"]), ["face_move_a_est", "face_move_c_est"])
        self.assertNotIn(NOTE, s.notes)

    def test_hand_made_track_objects_without_the_field_still_work(self):
        s = open_session(signals=False)
        base = next(t for t in s.tracks if t.id == "emp_hr_bpm")
        old_style = types.SimpleNamespace(**{k: getattr(base, k) for k in ("id", "group", "label", "unit", "kind", "dt_ms", "t_ms", "v", "source", "align", "description")})
        old_style.id = "old_style_made_up"
        self.assertFalse(hasattr(old_style, "restricted"))
        s.tracks.append(old_style)                                       # in place, as older code and tests did
        d = s.describe()
        self.assertNotIn("restricted", next(t for t in d["tracks"] if t["id"] == "old_style_made_up"))
        self.assertIn("old_style_made_up", csv_rows(s.table_csv([]))[0], "a track without the field is an ordinary track: it is a column of the table")
        self.assertIn("old_style_made_up", [t.id for t in metrics.signal_tracks(s)])
        self.assertEqual(compare.tracks_part([old_style], 0.0, 600000.0, 0.0)[0]["id"], "old_style_made_up")
        s.tracks.remove(old_style)


class Refusals(Base):
    def test_ids(self):
        s = open_session()
        for bad in ("Bad", "", "a b", "a/b", "ä", "x" * 81, None, 5, "a\nb", "abc\n"):
            t = dataclasses.replace(face_tracks()[0], id=bad)
            self.assertRefused(s, "Track 1 has an id that is not allowed: lowercase letters, digits", [t])
        self.assertEqual(s.add_tracks([dataclasses.replace(face_tracks()[0], id="x" * 80)]), ["x" * 80])      # the limit itself is fine
        s.remove_tracks(FACE_SOURCE)
        self.assertEqual(s.add_tracks([dataclasses.replace(face_tracks()[0], id="a.b-c_9")]), ["a.b-c_9"])

    def test_an_id_twice_in_one_call_or_already_there(self):
        s = open_session()
        a = face_tracks()
        self.assertRefused(s, 'The id "face_move_a_est" is used twice in this call.', [a[0], dataclasses.replace(a[1], id="face_move_a_est")])
        self.assertRefused(s, 'GazeWake already has a signal with the id "gaze_pupil_left_mm". Nothing was added.', [a[0], dataclasses.replace(a[1], id="gaze_pupil_left_mm")])
        self.assertRefused(s, 'GazeWake already has a signal with the id "emp_hr_bpm"', [dataclasses.replace(a[0], id="emp_hr_bpm")])

    def test_the_id_of_the_route_speed_line_is_reserved_even_when_the_recording_has_no_route(self):
        bare = open_session(db=False, signals=False)
        self.assertNotIn("gps_speed_1hz", ids_of(bare))
        self.assertRefused(bare, 'The id "gps_speed_1hz" belongs to the phone GPS route and cannot be used for an added track.', [dataclasses.replace(face_tracks()[0], id="gps_speed_1hz")])

    def test_sources(self):
        s = open_session()
        for name in ("wristband", "air sensor", "weather station", "phone GPS", "database", "route", "imported: x", "imported: wristband"):
            self.assertRefused(s, "That source name belongs to the recording's own data or to an imported file", face_tracks(), source=name)
        for name in ("eye tracker", "video", "gaze", "pupil", "fixations", "saccades", "blinks", "events", " Eye Tracker "):
            self.assertRefused(s, "run on one clock", face_tracks(), source=name)
        for name in ("", "   ", "x" * 81, "a\x00b", "a\nb", 5, None, "a\ud800b"):
            self.assertRefused(s, "A source name is empty, too long or contains a", face_tracks(), source=name)
        self.assertEqual(s.add_tracks(face_tracks()[:1], source="x" * 80), ["face_move_a_est"])

    def test_the_note(self):
        s = open_session()
        for bad in ("", "a\nb", "a\x00", "a\ud800", 5, "x" * 1001, b"x"):
            self.assertRefused(s, "The note must be one plain sentence of at most 1000 characters", face_tracks(), note=bad)
        self.assertEqual(s.add_tracks(face_tracks()[:1], note="x" * 1000), ["face_move_a_est"])
        self.assertEqual(s.notes.count("x" * 1000), 1)

    def test_what_is_not_a_list_of_tracks(self):
        s = open_session()
        for bad in ("abc", b"abc", {"a": 1}, 5, 2.5, object()):
            self.assertRefused(s, "The tracks must come as a list of Track objects.", bad)
        self.assertRefused(s, "Track 2 is not a Track object.", [face_tracks()[0], object()])
        self.assertRefused(s, "Track 1 is not a Track object.", [types.SimpleNamespace(**dataclasses.asdict(face_tracks()[0]))])

    def test_the_number_of_tracks_at_each_limit(self):
        s = open_session()
        one = face_tracks()[0]
        many = [dataclasses.replace(one, id=f"face_n{i:03d}_est") for i in range(sess.MAX_ADDED_TRACKS + 1)]
        self.assertRefused(s, f"101 tracks at once are too many; GazeWake attaches at most {sess.MAX_ADDED_TRACKS} in one call.", many)
        self.assertEqual(len(s.add_tracks(many[:sess.MAX_ADDED_TRACKS])), sess.MAX_ADDED_TRACKS)
        self.assertEqual(s.remove_tracks(FACE_SOURCE), [t.id for t in many[:sess.MAX_ADDED_TRACKS]])

    def test_the_texts_at_each_limit(self):
        s = open_session()
        for field, limit in (("group", 120), ("label", 200), ("unit", 60), ("align", 400), ("description", 2000)):
            ok = dataclasses.replace(face_tracks()[0], **{field: "a" * limit})
            self.assertEqual(s.add_tracks([ok]), ["face_move_a_est"], field)
            s.remove_tracks(FACE_SOURCE)
            for bad in ("a" * (limit + 1), "a\nb", "a\x1fb", "a\x7fb", "a\ud800b", 5, None):
                too = dataclasses.replace(face_tracks()[0], **{field: bad})
                self.assertRefused(s, f'The {field} of track "face_move_a_est" must be plain text of at most {limit} characters, without a line break.', [too])
        for field in ("label", "group"):
            self.assertRefused(s, 'Track "face_move_a_est" needs a group and a label.', [dataclasses.replace(face_tracks()[0], **{field: ""})])

    def test_kind_and_step_width(self):
        s = open_session()
        self.assertRefused(s, 'Track "face_move_a_est" must be of the kind step or line.', [dataclasses.replace(face_tracks()[0], kind="area")])
        self.assertRefused(s, 'Track "face_move_a_est" is a step track and needs a step width.', [dataclasses.replace(face_tracks()[0], kind="step", dt_ms=None)])
        for bad in (0, -1, 0.0, math.nan, math.inf, True, "5", [1]):
            self.assertRefused(s, 'The step width of track "face_move_a_est" must be a positive number of milliseconds.', [dataclasses.replace(face_tracks()[0], dt_ms=bad)])
        self.assertEqual(s.add_tracks([dataclasses.replace(face_tracks()[0], dt_ms=200)]), ["face_move_a_est"])
        self.assertIs(type(next(t for t in s.tracks if t.id == "face_move_a_est").dt_ms), float)

    def test_arrays_and_samples(self):
        s = open_session()
        t = face_tracks()[0]
        for bad in (list(t.t_ms), array.array("f", t.t_ms), tuple(t.t_ms), None):
            self.assertRefused(s, 'The times of track "face_move_a_est" must be an array of decimal numbers.', [dataclasses.replace(t, t_ms=bad)])
        self.assertRefused(s, 'The values of track "face_move_a_est" must be an array of decimal numbers.', [dataclasses.replace(t, v=list(t.v))])
        self.assertRefused(s, "must have the same number of times and values, between 1 and", [dataclasses.replace(t, v=array.array("d", t.v[:-1]))])
        self.assertRefused(s, "must have the same number of times and values, between 1 and", [dataclasses.replace(t, t_ms=array.array("d"), v=array.array("d"))])
        with mock.patch.object(sess, "MAX_ADDED_SAMPLES", 5):
            five = dataclasses.replace(t, t_ms=array.array("d", range(5)), v=array.array("d", range(5)))
            six = dataclasses.replace(t, t_ms=array.array("d", range(6)), v=array.array("d", range(6)))
            self.assertRefused(s, "between 1 and 5", [six])
            self.assertEqual(s.add_tracks([five]), ["face_move_a_est"])
        s.remove_tracks(FACE_SOURCE)
        one = dataclasses.replace(t, t_ms=array.array("d", [0.0]), v=array.array("d", [math.nan]))
        self.assertEqual(s.add_tracks([one]), ["face_move_a_est"], "one value, and that one missing, is a track")

    def test_times_must_be_finite_and_never_go_back_but_may_repeat_and_be_negative(self):
        s = open_session()
        t = face_tracks()[0]
        for bad in ([0.0, math.nan, 2.0], [0.0, math.inf], [-math.inf, 0.0], [0.0, 2.0, 1.0], [5.0, 4.999999]):
            self.assertRefused(s, 'The times of track "face_move_a_est" must be finite numbers that never go back.',
                               [dataclasses.replace(t, t_ms=array.array("d", bad), v=array.array("d", [1.0] * len(bad)))])
        fine = [-300.0, -300.0, 0.0, 0.0, 1e12]
        self.assertEqual(s.add_tracks([dataclasses.replace(t, t_ms=array.array("d", fine), v=array.array("d", [1.0] * len(fine)))]), ["face_move_a_est"])

    def test_a_shared_axis_that_is_wrong_is_refused_once_for_everybody(self):
        s = open_session()
        bad_axis = array.array("d", [0.0, 2.0, 1.0])
        tracks = [dataclasses.replace(face_tracks()[i], t_ms=bad_axis, v=array.array("d", [1.0, 2.0, 3.0])) for i in range(3)]
        self.assertRefused(s, "never go back", tracks)

    def test_a_refusal_in_the_middle_adds_nothing(self):
        s = open_session()
        good = face_tracks()
        self.assertRefused(s, "Track 3 has an id that is not allowed", [good[0], good[1], dataclasses.replace(good[2], id="BAD")], note=NOTE)
        self.assertNotIn(NOTE, s.notes)
        self.assertEqual([i for i in ids_of(s) if i.startswith("face_")], [])


# =====================================================================================================================
# remove_tracks
# =====================================================================================================================
class RemoveTracks(Base):
    def test_by_source_by_ids_and_the_order_of_the_answer(self):
        s = open_session()
        base = ids_of(s)
        s.add_tracks(face_tracks(mid=True), note=NOTE)
        self.assertEqual(s.remove_tracks(["face_move_c_est", "face_move_a_est", "nothing"]), ["face_move_a_est", "face_move_c_est"], "display order, unknown ids ignored")
        self.assertEqual(s.remove_tracks(iter(["face_move_b_est"])), ["face_move_b_est"])
        self.assertEqual(ids_of(s), base)
        s.add_tracks(face_tracks(mid=True))
        self.assertEqual(s.remove_tracks(FACE_SOURCE), ["face_move_a_est", "face_move_b_est", "face_move_c_est"])
        self.assertEqual(ids_of(s), base)

    def test_only_what_was_attached_can_be_removed(self):
        s = open_session()
        base = ids_of(s)
        for wrong in (["gaze_pupil_left_mm", "emp_hr_bpm", "gps_speed_1hz"], "eye tracker", "wristband", "database", "phone GPS", "route", "imported: wristband", base):
            self.assertEqual(s.remove_tracks(wrong), [], wrong if isinstance(wrong, str) else "ids")
        self.assertEqual(ids_of(s), base)

    def test_the_shift_of_a_source_without_tracks_is_dropped_the_revision_stays(self):
        s = open_session()
        s.add_tracks(face_tracks(), note=NOTE)
        s.set_offsets({"wristband": 12.0, "face camera": 2.5}, revision=7)
        s.remove_tracks(FACE_SOURCE)
        self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": 12.0}, 7))
        self.assertEqual(s.describe()["alignment"], {"revision": 7, "offsets_s": {"wristband": 12.0}})
        s.add_tracks(face_tracks())
        self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": 12.0}, 7), "an attach does not bring a shift back by itself")

    def test_a_shift_stays_while_a_track_of_the_source_is_left(self):
        s = open_session()
        s.add_tracks(face_tracks())
        s.set_offsets({"face camera": 2.5})
        s.remove_tracks(["face_move_a_est"])
        self.assertEqual(s.offsets_s, {"face camera": 2.5})
        s.remove_tracks(["face_move_b_est", "face_move_c_est"])
        self.assertEqual(s.offsets_s, {})

    def test_a_removal_rebuilds_the_shifted_copies(self):
        s = open_session()
        s.add_tracks(face_tracks())
        s.set_offsets({"wristband": 12.0})
        with_face = s.effective_tracks()
        s.remove_tracks(FACE_SOURCE)
        without = s.effective_tracks()
        self.assertIsNot(with_face, without)
        self.assertEqual([t.id for t in without], [t.id for t in with_face if t.id not in FACE_IDS])
        self.assertEqual(len(s.table_csv(ANN)) > 0, True)


# =====================================================================================================================
# the Alignment tab: 'face camera' is a source that can be shifted (it is not an eye clock)
# =====================================================================================================================
class Alignment(Base):
    def test_the_source_is_listed_while_the_tracks_are_there(self):
        s = open_session()
        self.assertNotIn("face camera", [x["source"] for x in s.alignment_sources()])
        with self.assertRaisesRegex(ValueError, "GazeWake has no source called 'face camera' for this recording"):
            s.set_offsets({"face camera": 1.0})
        s.add_tracks(face_tracks(with_step=True))
        entry = next(x for x in s.alignment_sources() if x["source"] == "face camera")
        self.assertEqual(entry, {"source": "face camera", "label": "Face camera (estimated)", "tracks": 4, "note": "shifted in the Alignment tab; not measured"})
        self.assertEqual(s.alignment_sources()[-1]["source"], "face camera", "after the imported file")
        s.remove_tracks(FACE_SOURCE)
        self.assertNotIn("face camera", [x["source"] for x in s.alignment_sources()])
        with self.assertRaisesRegex(ValueError, "GazeWake has no source called 'face camera'"):
            s.set_offsets({"face camera": 1.0})

    def test_a_shift_moves_only_the_face_times_and_says_so(self):
        s = open_session()
        s.add_tracks(face_tracks(), note=NOTE)
        base = {t.id: list(t.t_ms) for t in s.tracks}
        self.assertEqual(s.set_offsets({"face camera": 2.5}, revision=4), 4)
        eff = {t.id: t for t in s.effective_tracks()}
        for tid, times in base.items():
            want = [x + 2500.0 for x in times] if tid in FACE_IDS else times
            self.assertEqual(list(eff[tid].t_ms), want, tid)
        self.assertTrue(all(eff[i].restricted for i in FACE_IDS), "a shifted copy is still restricted")
        self.assertEqual(s.tracks_json()["face_move_a_est"]["t_ms"][:3], [2500.0, 2700.0, 2900.0])
        self.assertIn("The face camera is shifted by +2.5 s by you (Alignment tab).", " ".join(s.notes))
        self.assertEqual(s.describe()["alignment"], {"revision": 4, "offsets_s": {"face camera": 2.5}})
        self.assertEqual(s.table_csv(ANN), open_session().table_csv(ANN), "the shift does not reach the table")

    def test_a_shift_saved_before_the_attach_is_applied_after_it(self):
        s = open_session()
        with tempfile.TemporaryDirectory(prefix="gw tracks shifts ") as d:
            key = annotations.store_key(server.store_key_source(s))
            store = alignment.shared_store(d, key)
            self.assertEqual(store.replace({"face camera": 3.0, "wristband": 5.0}, None), 1)
            notes = alignment.apply_saved_shifts(s, d, key)
            self.assertEqual(notes, [], "a shift for the lines that come later is not 'not loaded': it waits (its sentence is derived from the state)")
            self.assertIn(alignment.WAITING_SHIFT_TEXT, s.notes)
            self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": 5.0}, 1))
            s.add_tracks(face_tracks(), note=NOTE)
            self.assertNotIn(alignment.WAITING_SHIFT_TEXT, s.notes, "the lines are there now: the sentence that says they are not is gone")
            self.assertEqual(s.offsets_s, {"wristband": 5.0}, "until the next look at the file the face times are not shifted")
            self.assertTrue(alignment.follow_file(s, d, key))
            self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": 5.0, "face camera": 3.0}, 1))
            self.assertEqual(s.tracks_json()["face_move_a_est"]["t_ms"][:2], [3000.0, 3200.0])
            self.assertFalse(alignment.follow_file(s, d, key), "nothing changed: no new snapshot on every request")
            shift = s._shift
            self.assertFalse(alignment.follow_file(s, d, key))
            self.assertIs(s._shift, shift)
            s.remove_tracks(FACE_SOURCE)
            self.assertIn(alignment.WAITING_SHIFT_TEXT, s.notes, "removed again: the shift in the file waits once more")
            self.assertEqual(s.offsets_s, {"wristband": 5.0})
            self.assertFalse(alignment.follow_file(s, d, key), "the file keeps the shift, the session has no source for it: nothing to do")
            self.assertEqual(store.offsets(), {"face camera": 3.0, "wristband": 5.0})
            s.add_tracks(face_tracks())
            self.assertTrue(alignment.follow_file(s, d, key))
            self.assertEqual(s.offsets_s, {"wristband": 5.0, "face camera": 3.0})

    def test_only_a_shift_of_a_source_that_is_not_coming_is_counted_as_not_loaded(self):
        s = open_session()
        with tempfile.TemporaryDirectory(prefix="gw tracks unused ") as d:
            key = annotations.store_key(server.store_key_source(s))
            alignment.shared_store(d, key).replace({"face camera": 3.0, "an imported file": 2.0, "wristband": 5.0}, None)
            notes = alignment.apply_saved_shifts(s, d, key)
            self.assertEqual(len(notes), 1)
            self.assertIn("1 saved time shift belongs to signals that are not loaded now", notes[0])
            self.assertIn(alignment.WAITING_SHIFT_TEXT, s.notes)
        plain = types.SimpleNamespace(set_offsets=lambda *a, **k: 0, alignment_sources=lambda: [])           # a hand-made session that knows nothing of lines that come later: every unknown name is 'not loaded'
        with tempfile.TemporaryDirectory(prefix="gw tracks unused2 ") as d:
            alignment.shared_store(d, "0" * 16).replace({"face camera": 3.0}, None)
            self.assertEqual(len(alignment.apply_saved_shifts(plain, d, "0" * 16)), 1)

    def test_attach_tracks_puts_the_lines_and_the_saved_shifts_in_one_swap_and_a_second_attach_replaces_them_in_one_swap(self):
        s = open_session(TrapSession)
        with tempfile.TemporaryDirectory(prefix="gw tracks attach ") as d:
            key = annotations.store_key(server.store_key_source(s))
            alignment.shared_store(d, key).replace({"face camera": 3.0, "wristband": 5.0, "an imported file": 2.0}, None)
            alignment.apply_saved_shifts(s, d, key)
            swaps = []
            s._after_assign = lambda x: swaps.append((x.alignment_revision, x.offsets_s, [round(t.t_ms[0], 3) for t in x.effective_tracks() if t.id in FACE_IDS], shift_pair_problems(x, 3.0)))
            self.assertEqual(alignment.attach_tracks(s, d, key, face_tracks(), source=FACE_SOURCE, note=NOTE), list(FACE_IDS))
            self.assertEqual(swaps, [(1, {"face camera": 3.0, "wristband": 5.0}, [3000.0] * 3, [])], "ONE assignment: the lines are in with their saved shift (the name of a source that is not here is left out)")
            self.assertFalse(alignment.follow_file(s, d, key), "nothing is left for the catch-up")
            swaps.clear()
            self.assertEqual(alignment.attach_tracks(s, d, key, face_tracks(seed=6, n=25), source=FACE_SOURCE, note=NOTE), list(FACE_IDS))
            self.assertEqual(swaps, [(1, {"face camera": 3.0, "wristband": 5.0}, [3000.0] * 3, [])], "a second attach: still ONE assignment, never no lines, never lines without their shift")
            self.assertEqual({t.id: len(t.v) for t in s.tracks if t.id in FACE_IDS}, {i: 25 for i in FACE_IDS})
            # a file that cannot be read: the lines come, the shifts stay as they are (the next look at the file catches up)
            swaps.clear()
            with mock.patch.object(alignment, "shared_store", side_effect=alignment.StoreError("the file is in use")):
                alignment.attach_tracks(s, d, key, face_tracks(seed=7), source=FACE_SOURCE, note=NOTE)
            self.assertEqual(len(swaps), 1)
            self.assertEqual((s.alignment_revision, s.offsets_s), (1, {"face camera": 3.0, "wristband": 5.0}))
            # the old way (remove, add, then the catch-up) is three assignments, and the two in the middle are exactly what the checker is there to find
            swaps.clear()
            s.remove_tracks(FACE_SOURCE)
            s.add_tracks(face_tracks(seed=8), note=NOTE)
            alignment.follow_file(s, d, key)
            self.assertEqual([bool(x[3]) for x in swaps], [True, True, False], "the checker finds 'no lines' and 'lines without their shift' in the old way, and nothing at the end")

    def test_every_look_at_the_file_through_the_registry_applies_it(self):
        entries = list(library.scan(str(_W["root"]), db_path=str(_W["db"])))
        with tempfile.TemporaryDirectory(prefix="gw tracks reg ") as d:
            srv = server.GazeWakeServer(entries, annotations_dir=d, session_factory=lambda entry: open_session(rid=entry.rid))
            try:
                rid = entries[0].rid
                s = srv.registry.session(rid)
                key = annotations.store_key(server.store_key_source(s))
                alignment.shared_store(d, key).replace({"face camera": 3.0}, None)
                self.assertEqual(srv.registry.session(rid).offsets_s, {}, "no such source yet")
                s.add_tracks(face_tracks())
                self.assertEqual(srv.registry.session(rid).offsets_s, {"face camera": 3.0}, "the next answer follows the file")
            finally:
                srv.server_close()


# =====================================================================================================================
# restricted tracks never reach a table
# =====================================================================================================================
class RestrictedStaysOut(Base):
    """A track that WOULD be a column or a row if it were not restricted: a step of one value per minute, a step of ten minutes, a line of an imported file."""

    def leaky(self, s):
        base = next(t for t in s.tracks if t.id == "emp_hr_bpm")
        s._add_track("leak_minute", group="Other", label="x", unit="", kind="step", dt_ms=60000.0, t_ms=base.t_ms, v=base.v, source="database", align="a",
                     description="", restricted=True)
        s._add_track("leak_ten_minutes", group="Other", label="x", unit="", kind="step", dt_ms=600000.0, t_ms=array.array("d", [0.0, 600000.0]),
                     v=array.array("d", [1.0, 2.0]), source="imported: leak.csv", align="a", description="", restricted=True)
        s._add_track("leak_line", group="Other", label="x", unit="", kind="line", dt_ms=None, t_ms=array.array("d", [0.0, 1000.0, 2000.0]),
                     v=array.array("d", [1.0, 2.0, 3.0]), source="imported: leak.csv", align="a", description="", restricted=True)

    def test_table_csv_has_no_column_of_a_restricted_track_with_and_without_a_shift(self):
        plain, leaky = open_session(), open_session()
        self.leaky(leaky)
        self.assertEqual({t.id for t in leaky.tracks if t.restricted}, {"leak_minute", "leak_ten_minutes", "leak_line"})
        for shifts in ({}, {"database": 90.0, "imported: leak.csv": 40.0, "wristband": 12.0}):
            for s in (plain, leaky):
                known = {x["source"] for x in s.alignment_sources()}
                s.set_offsets({k: v for k, v in shifts.items() if k in known}, revision=2)
            a, b = plain.table_csv(ANN), leaky.table_csv(ANN)
            self.assertEqual(b, a, f"shifts {shifts}")
            self.assertFalse(any("leak" in c for c in csv_rows(b)[0]))
        self.assertTrue(all(t.restricted for t in leaky.effective_tracks() if t.id.startswith("leak_")), "the shifted copies are restricted too")

    def test_metrics_and_the_signal_tracks_leave_them_out(self):
        s = open_session()
        s.add_tracks(face_tracks(with_step=True), note=NOTE)
        self.leaky(s)
        plain = open_session()
        self.assertEqual([t.id for t in metrics.signal_tracks(s)], [t.id for t in metrics.signal_tracks(plain)])
        window = metrics.default_window(s)
        got = metrics.compute(s, *window)
        self.assertEqual(got, metrics.compute(plain, *window))
        self.assertFalse(any(str(row.get("id", "")).startswith(("face_", "leak_")) for row in got["signals"]))

    def test_the_comparison_leaves_them_out(self):
        s = open_session()
        s.add_tracks(face_tracks(with_step=True))
        self.leaky(s)
        got = compare.summarise(s)
        self.assertEqual(got, compare.summarise(open_session()))
        self.assertFalse(any(t["id"] in (STEP_ID, "leak_minute") for t in got["tracks"]))
        self.assertEqual([t["id"] for t in compare.tracks_part(s.effective_tracks(), 0.0, 300000.0, 0.0)], [t["id"] for t in compare.tracks_part(open_session().effective_tracks(), 0.0, 300000.0, 0.0)])

    def test_the_physio_and_clap_readers_do_not_offer_them(self):
        from gazewake import api_physio
        s = open_session()
        s.add_tracks(face_tracks(), note=NOTE)
        self.assertEqual([t.id for t in api_physio._lines(s)], [t.id for t in api_physio._lines(open_session())])
        self.assertNotIn("face_move_a_est", [t.id for t in api_physio._lines(s)])
        from gazewake import api_motion_match
        from gazewake.routes import HttpError
        with self.assertRaises(HttpError) as caught:
            api_motion_match._check_source("face camera", s)
        self.assertEqual((caught.exception.status, caught.exception.fields.get("code")), (400, "not_imported"))
        self.assertEqual(caught.exception.message, api_motion_match.NOT_IMPORTED_TEXT)


# =====================================================================================================================
# every route answers the same with tracks attached (the page and the alignment aside)
# =====================================================================================================================
REC_ROUTES = ["session", "world", "tracks", "lanes", "route", "annotations", "export/annotations.csv", "export/table.csv", "meta", "alignment", "compare", "metrics",
              "metrics?t0=1000&t1=60000", "gazemap", "export/segments.csv", "stats", "export/tidy_long.csv", "export/walks_wide.csv", "export/codebook.csv", "aoi",
              "physio/candidates", "clap/setup", "survey", "export/bundle.zip", "survey/answers.csv?survey=heat", "survey/table_with_survey.csv?survey=heat"]
TOP_ROUTES = ["api/library", "api/compare.csv", "api/stats/variables", "api/stats/labels", "api/stats/tidy_long.csv", "api/stats/walks_wide.csv", "api/stats/codebook.csv",
              "api/stats/bundle.zip"]
SURVEY = "\n".join(['id = "heat"', 'title = "Heat vote"', "[[question]]", 'id = "comfort"', 'text = "How warm?"', 'type = "scale"', 'when = "at"', "min = -3", "max = 3", ""])


def comparable(rel: str, body: bytes):
    """A zip is compared by its members (the zip itself carries file times); the answer ids of the survey are random, so they are masked."""
    if rel.endswith(".zip") and body[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            return {n: zf.read(n) for n in zf.namelist()}
    return re.sub(rb'"id":"[0-9a-f]{8}"', b'"id":"X"', body)
DIFFER = {"session", "tracks", "alignment", "clap/setup"}                   # the page, the Alignment tab and the clap tab's list of sources (it is the Alignment tab's list)


class Live:
    def __init__(self, face: bool, entries):
        self.entries = entries
        self.tmp = tempfile.TemporaryDirectory(prefix="gw tracks live ")

        def factory(entry):
            s = open_session(rid=entry.rid)
            if face:
                s.add_tracks(face_tracks(with_step=True), note=NOTE)
            return s

        self.srv = server.GazeWakeServer(self.entries, annotations_dir=self.tmp.name, session_factory=factory, token="tracks-test-token")
        self.thread = self.srv.start_in_thread()
        self.rid = self.entries[0].rid

    def call(self, method, rel, body=None):
        port = self.srv.server_address[1]
        headers = {"Host": f"127.0.0.1:{port}"}
        data = None
        if body is not None:
            data = json.dumps(body)
            headers.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        c.request(method, f"/t/{self.srv.token}/{rel}", body=data, headers=headers)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, raw

    def sweep(self) -> dict:
        out = {}
        for rel in REC_ROUTES:
            out[rel] = self.call("GET", f"api/rec/{self.rid}/{rel}")
        for rel in TOP_ROUTES:
            out[rel] = self.call("GET", rel)
        return out

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(30)
        self.tmp.cleanup()


class ExportsStayClean(Base):
    @classmethod
    def setUpClass(cls):
        entries = list(library.scan(str(_W["root"]), db_path=str(_W["db"])))          # ONE scan: the id of a recording is random per scan
        cls.plain, cls.face = Live(False, entries), Live(True, entries)
        item = {"id": "a1", "lane": "Annotation", "label": "one", "t0_ms": 1000.0, "t1_ms": 20500.0, "note": "", "created": "2026-05-28T20:30:00.000Z"}
        for live in (cls.plain, cls.face):
            assert live.call("PUT", f"api/rec/{live.rid}/annotations", {"revision": 0, "items": [item]})[0] == 200
            assert live.call("PUT", "api/survey/heat", {"etag": None, "text": SURVEY})[0] == 200
            answers = {"revision": 0, "survey": "heat", "set": [{"q": "comfort", "t_ms": 5000.0, "v": 1}, {"q": "comfort", "t_ms": 65000.0, "v": -2}]}
            assert live.call("PUT", f"api/rec/{live.rid}/survey", answers)[0] == 200

    @classmethod
    def tearDownClass(cls):
        cls.plain.close()
        cls.face.close()

    def test_the_servers_run_the_same_recording(self):
        self.assertEqual(self.plain.rid, self.face.rid)

    def clap_sources_differ_only_by_the_face_camera(self, a, b):
        ja, jb = json.loads(a["clap/setup"][1]), json.loads(b["clap/setup"][1])
        face = [x for x in jb["sources"] if x["source"] == "face camera"]
        self.assertEqual(face, [{"source": "face camera", "label": "Face camera (estimated)"}])
        self.assertEqual([x for x in jb["sources"] if x["source"] != "face camera"], ja["sources"])
        self.assertEqual({k: v for k, v in jb.items() if k != "sources"}, {k: v for k, v in ja.items() if k != "sources"})

    def compare_sweeps(self, tag):
        a, b = self.plain.sweep(), self.face.sweep()
        self.clap_sources_differ_only_by_the_face_camera(a, b)
        for rel in a:
            self.assertEqual(a[rel][0], b[rel][0], f"{tag}: {rel}: status")
            if rel.split("?")[0] in DIFFER:
                continue
            self.assertEqual(comparable(rel, b[rel][1]), comparable(rel, a[rel][1]), f"{tag}: {rel} changed when tracks were attached")
            body = b""
            if rel.endswith(".zip") and b[rel][1][:2] == b"PK":
                body = b"".join(comparable(rel, b[rel][1]).values())
            else:
                body = b[rel][1]
            self.assertNotIn(b"face_move_", body, f"{tag}: {rel}")
            self.assertNotIn(NOTE.encode(), body, f"{tag}: {rel}")
        return a, b

    def test_nothing_but_the_page_and_the_alignment_answers_changes(self):
        a, b = self.compare_sweeps("unshifted")
        for rel in ("export/table.csv", "export/segments.csv", "compare", "export/bundle.zip", "api/stats/bundle.zip", "survey/answers.csv?survey=heat",
                    "survey/table_with_survey.csv?survey=heat"):
            self.assertEqual(a[rel][0], 200, rel)
            self.assertEqual(b[rel][0], 200, rel)
        survey_table = csv_rows(b["survey/table_with_survey.csv?survey=heat"][1])
        self.assertTrue(any("comfort" in c for c in survey_table[0]) and not any("face" in c for c in survey_table[0]), survey_table[0])
        sess_a, sess_b = json.loads(a["session"][1]), json.loads(b["session"][1])
        self.assertEqual({t["id"] for t in sess_b["tracks"]} - {t["id"] for t in sess_a["tracks"]}, set(FACE_IDS) | {STEP_ID})
        self.assertIn(NOTE, sess_b["notes"])
        self.assertNotIn(NOTE, sess_a["notes"])
        tracks_b = json.loads(b["tracks"][1])
        self.assertTrue(set(FACE_IDS) | {STEP_ID} <= set(tracks_b))
        self.assertEqual(sorted(set(json.loads(a["tracks"][1]))), sorted(set(tracks_b) - set(FACE_IDS) - {STEP_ID}))
        al = json.loads(b["alignment"][1])
        self.assertEqual([x["source"] for x in al["sources"] if x["source"] == "face camera"], ["face camera"])
        self.assertNotIn("face camera", [x["source"] for x in json.loads(a["alignment"][1])["sources"]])

    def test_a_face_shift_through_the_alignment_route_moves_only_the_face_times(self):
        before = json.loads(self.face.call("GET", f"api/rec/{self.face.rid}/tracks")[1])
        status, raw = self.face.call("GET", f"api/rec/{self.face.rid}/alignment")
        revision = json.loads(raw)["revision"]
        status, raw = self.face.call("PUT", f"api/rec/{self.face.rid}/alignment", {"revision": revision, "offsets_s": {"face camera": 2.5}})
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["offsets_s"], {"face camera": 2.5})
        after = json.loads(self.face.call("GET", f"api/rec/{self.face.rid}/tracks")[1])
        for tid in before:
            if tid in FACE_IDS or tid == STEP_ID:
                self.assertEqual(after[tid]["t_ms"], [x + 2500.0 for x in before[tid]["t_ms"]], tid)
                self.assertEqual(after[tid]["v"], before[tid]["v"])
            else:
                self.assertEqual(after[tid], before[tid], tid)
        a, b = self.plain.sweep(), self.face.sweep()
        self.clap_sources_differ_only_by_the_face_camera(a, b)
        for rel in a:
            if rel.split("?")[0] not in DIFFER:
                self.assertEqual(comparable(rel, b[rel][1]), comparable(rel, a[rel][1]), f"{rel} changed by a shift of the face camera")
        status, raw = self.face.call("PUT", f"api/rec/{self.face.rid}/alignment", {"revision": json.loads(raw)["revision"], "offsets_s": {}})
        self.assertEqual(status, 200, raw)


# =====================================================================================================================
# one consistent snapshot per read, deterministic: a writer swaps the snapshot RIGHT AFTER the reader's first look
# =====================================================================================================================
class TrapSession(Session):
    """`_shift` is a property here: when a trap is armed, the first read runs the writer and still returns the snapshot as it was a moment ago. A reader that
    takes the snapshot once and uses only that gets the old answer, whole; a reader that looks at the live attributes again gets a mixture."""
    _trap = None
    _after_assign = None                                                   # called with the session after every assignment of the snapshot

    @property
    def _shift(self):
        snapshot = self.__dict__["_real_shift"]
        action, self._trap = self._trap, None
        if action is not None:
            action(self)
        return snapshot

    @_shift.setter
    def _shift(self, value):
        self.__dict__["_real_shift"] = value
        if self._after_assign is not None:
            self._after_assign(self)


READERS = {
    "describe": lambda s: s.describe(4),
    "tracks_json": lambda s: s.tracks_json(),
    "table_csv": lambda s: s.table_csv(ANN),
    "alignment_sources": lambda s: s.alignment_sources(),
    "notes": lambda s: s.notes,
    "effective_tracks": lambda s: [(t.id, tuple(t.t_ms), t.restricted) for t in s.effective_tracks()],
}
WRIST_SHIFT = 90.0                                                    # ceil((90 - 30) / 60) = one row later: the shifted copies matter for the table


class SnapshotReads(Base):
    def run_case(self, *, direction: str, shifted: bool):
        """For every reader: a session in state A (no face tracks when the writer ADDS, face tracks when it REMOVES), the writer fires inside the read, and the
        answer must be exactly what a quiet session in state A answers."""
        adding = direction == "add"
        wrist = {"wristband": WRIST_SHIFT} if shifted else {}
        state_a = dict(face=not adding, shifts=wrist if adding else ({**wrist, "face camera": 2.0} if shifted else {}))        # removing drops the shift of the face camera
        state_b = dict(face=adding, shifts=wrist)
        quiet_a, quiet_b = open_session(Session), open_session(Session)
        set_state(quiet_a, **state_a)
        set_state(quiet_b, **state_b)
        want_a = {name: read(quiet_a) for name, read in READERS.items()}
        want_b = {name: read(quiet_b) for name, read in READERS.items()}
        s = open_session(TrapSession)
        for name, read in READERS.items():
            if name != "table_csv":                                        # (the table is the same in both states: see the test below)
                self.assertNotEqual(want_a[name], want_b[name], f"premise: {name} differs between the two states, so a mixed read would show")
            set_state(s, **state_a)
            self.assertEqual(read(s), want_a[name], f"premise: {name} in state A")
            set_state(s, **state_a)
            s._trap = (lambda x: Session.add_tracks(x, face_tracks(mid=True), note=NOTE)) if adding else (lambda x: x.remove_tracks(FACE_SOURCE))
            got = read(s)
            self.assertIsNone(s._trap, f"{name}: the writer did not fire (the reader never looked at the snapshot)")
            self.assertEqual(got, want_a[name], f"{name}: a read that began before the {direction} must answer from state A, whole")
            self.assertEqual(read(s), want_b[name], f"{name}: the next read sees state B")

    def test_add_during_a_read_unshifted(self):
        self.run_case(direction="add", shifted=False)

    def test_add_during_a_read_shifted(self):
        self.run_case(direction="add", shifted=True)

    def test_remove_during_a_read_unshifted(self):
        self.run_case(direction="remove", shifted=False)

    def test_remove_during_a_read_shifted(self):
        self.run_case(direction="remove", shifted=True)

    def test_table_csv_is_the_same_in_both_states_and_a_misaligned_read_would_not_be(self):
        """The table never shows face tracks, so a reader that pairs the wrong lists shows up as a DIFFERENT table, not as a missing one; and the shift of the
        wristband really changes it (so the shifted copies are in play)."""
        s = open_session(TrapSession)
        base = s.table_csv(ANN)
        set_state(s, face=True, shifts={"wristband": WRIST_SHIFT})
        with_face = s.table_csv(ANN)
        set_state(s, face=False, shifts={"wristband": WRIST_SHIFT})
        self.assertEqual(with_face, s.table_csv(ANN))
        self.assertNotEqual(with_face, base)

    def test_the_trap_hands_out_the_old_snapshot_once_and_the_new_one_after_it(self):
        """The rig itself: the first look returns the snapshot as it was, a second look (what a careless reader would do) finds the writer's."""
        s = open_session(TrapSession)
        s._trap = lambda x: Session.add_tracks(x, face_tracks(mid=True), note=NOTE)
        first = s._shift
        second = s._shift
        self.assertIsNot(first, second)
        self.assertNotIn("face_move_a_est", [t.id for t in first.base])
        self.assertIn("face_move_a_est", [t.id for t in second.base])
        self.assertIsNone(s._trap)


# =====================================================================================================================
# the same under real threads, and a mutant that changes the list in place in two steps
# =====================================================================================================================
def consistency_problems(s, table: bytes | None = None) -> list[str]:
    """What must hold inside ONE answer, whatever a writer does at the same moment. [] = fine. `table`: the exact bytes table_csv must give (it never
    shows a face track, so they are the same in every state)."""
    out = []
    d = s.describe(2)
    ids = [t["id"] for t in d["tracks"]]
    face = {i for i in ids if i.startswith("face_")}
    if face not in (set(), set(FACE_IDS)):
        out.append(f"describe: half of the face tracks: {sorted(face)}")
    if len(ids) != len(set(ids)):
        out.append("describe: a track twice")
    if (NOTE in d["notes"]) != bool(face):
        out.append(f"describe: the note and the tracks disagree (note {NOTE in d['notes']}, tracks {sorted(face)})")
    if {t["id"] for t in d["tracks"] if t.get("restricted")} != face:
        out.append("describe: restricted is not the face tracks")
    if not ids or "emp_hr_bpm" not in ids:
        out.append("describe: an empty or broken track list")
    j = s.tracks_json()
    got = set(j) & set(FACE_IDS)
    if got not in (set(), set(FACE_IDS)):
        out.append(f"tracks_json: half of the face tracks: {sorted(got)}")
    if any(len(v["t_ms"]) != len(v["v"]) for v in j.values()):
        out.append("tracks_json: times and values differ in length")
    data = s.table_csv(ANN)
    rows = csv_rows(data)
    if table is not None and data != table:
        out.append("table_csv: not the table of the recording")
    if not rows or len({len(r) for r in rows}) != 1:
        out.append("table_csv: a header and rows of different widths, or an empty table")
    elif any(c.startswith("face_") for c in rows[0]):
        out.append("table_csv: a face column")
    sources = s.alignment_sources()
    names = [x["source"] for x in sources]
    if "wristband" not in names:
        out.append(f"alignment_sources: the wristband is missing ({names})")
    for x in sources:
        if x["source"] == "face camera" and x["tracks"] != 3:
            out.append(f"alignment_sources: {x['tracks']} face tracks")
    snap = s._shift
    if not set(snap.offsets) <= {x["source"] for x in s._sources_in(snap)}:
        out.append(f"a shift of a source the snapshot does not have: {dict(snap.offsets)}")
    eff = s.effective_tracks()
    if len({t.id for t in eff}) != len(eff):
        out.append("effective_tracks: a track twice")
    return out


def shift_pair_problems(s, want: float) -> list[str]:
    """ONE snapshot of a session whose face lines were attached with the saved shift `want`: all the lines are there, and the shift is in the same snapshot. [] = fine."""
    snap = s._shift
    face = [t for t in snap.base if t.source == FACE_SOURCE]
    if len(face) != len(FACE_IDS):
        return [f"{len(face)} face lines"]
    if snap.offsets.get(FACE_SOURCE) != want:
        return [f"face lines without their shift ({dict(snap.offsets)})"]
    return []


class InPlaceTwoSteps(Session):
    """The mistake the snapshot design avoids: the track list of the live snapshot is changed in place (step 1), the note comes with a second assignment
    (step 2). `between` runs in the middle; a reader there sees tracks without their note."""

    def add_tracks(self, tracks, *, source=FACE_SOURCE, note=None, between=None):
        new = self._checked_tracks(tracks, source, note)
        with self._shift_lock:
            old = self._shift
            old.base.extend(new)                                          # step 1
            if between is not None:
                between()
            self._shift = sess._Shift(old.revision, old.offsets, old.base, {**old.source_notes, source: note})       # step 2
        return [t.id for t in new]


class Concurrency(Base):
    def test_the_checker_finds_a_change_made_in_place_in_two_steps(self):
        s = open_session(InPlaceTwoSteps)
        self.assertEqual(consistency_problems(s), [])
        seen = []
        s.add_tracks(face_tracks(mid=True), note=NOTE, between=lambda: seen.extend(consistency_problems(s)))
        self.assertTrue(any("the note and the tracks disagree" in p for p in seen), seen)
        self.assertEqual(consistency_problems(s), [], "after both steps it is consistent again")

    def test_a_change_is_one_assignment_and_the_session_is_consistent_after_it(self):
        s = open_session(TrapSession)
        log = []
        s._after_assign = lambda x: log.append(consistency_problems(x))
        s.add_tracks(face_tracks(mid=True), note=NOTE)
        s.set_offsets({"wristband": WRIST_SHIFT, "face camera": 1.5}, revision=2)
        s.remove_tracks(FACE_SOURCE)
        s.add_tracks([])
        s.remove_tracks("nobody")
        s.remove_tracks(["no_such_id"])
        self.assertEqual(log, [[], [], []], "an add, a set_offsets and a remove make ONE assignment each, and nothing else makes one")

    def test_an_add_and_a_remove_keep_the_shifts_and_the_revision_of_the_other_sources(self):
        s = open_session()
        shifts = {"wristband": 90.0, "imported: wristband": 5.0}
        s.set_offsets(shifts, revision=6)
        s.add_tracks(face_tracks(), note=NOTE)
        self.assertEqual((s.offsets_s, s.alignment_revision), (shifts, 6))
        s.remove_tracks(FACE_SOURCE)
        self.assertEqual((s.offsets_s, s.alignment_revision), (shifts, 6))

    def test_lines_that_are_attached_again_and_again_are_never_seen_without_their_shift_or_without_lines(self):
        s = open_session()
        with tempfile.TemporaryDirectory(prefix="gw tracks reattach ") as d:
            key = annotations.store_key(server.store_key_source(s))
            alignment.shared_store(d, key).replace({"face camera": 4.0}, None)
            alignment.attach_tracks(s, d, key, face_tracks(), source=FACE_SOURCE, note=NOTE)
            done = threading.Event()
            problems: list[str] = []
            reads = [0, 0]

            def reader(which):
                while True:
                    problems.extend(shift_pair_problems(s, 4.0))
                    answer = s.describe(2)
                    if len([t for t in answer["tracks"] if t["id"] in FACE_IDS]) != len(FACE_IDS) or answer["alignment"]["offsets_s"].get("face camera") != 4.0:
                        problems.append(f"describe: {answer['alignment']}")
                    served = s.tracks_json()
                    if [served[i]["t_ms"][0] for i in FACE_IDS if i in served] != [4000.0] * len(FACE_IDS):
                        problems.append(f"tracks_json: {[served[i]['t_ms'][0] for i in FACE_IDS if i in served]}")
                    reads[which] += 1
                    if done.is_set():
                        break

            def writer():
                try:
                    for k in range(120):
                        alignment.attach_tracks(s, d, key, face_tracks(seed=k), source=FACE_SOURCE, note=NOTE)
                except Exception as e:                                         # noqa: BLE001
                    problems.append(f"writer: {e!r}")
                finally:
                    done.set()
            threads = [threading.Thread(target=reader, args=(0,), name="reader 0"), threading.Thread(target=reader, args=(1,), name="reader 1"), threading.Thread(target=writer, name="writer")]
            old_interval = sys.getswitchinterval()
            sys.setswitchinterval(1e-6)
            try:
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(180)
            finally:
                sys.setswitchinterval(old_interval)
            self.assertEqual([t.name for t in threads if t.is_alive()], [])
            self.assertEqual(problems, [])
            self.assertTrue(reads[0] >= 1 and reads[1] >= 1, reads)

    def test_the_real_session_is_consistent_at_every_step_of_an_add_and_a_remove(self):
        s = open_session()
        for step in (lambda: s.add_tracks(face_tracks(mid=True), note=NOTE), lambda: s.set_offsets({"wristband": 12.0}), lambda: s.remove_tracks(FACE_SOURCE)):
            step()
            self.assertEqual(consistency_problems(s), [])

    def test_readers_never_see_half_a_change(self):
        rounds = 150
        s = open_session()
        s.set_offsets({"wristband": WRIST_SHIFT}, revision=1)             # a shift is active: the shifted copies are built for every snapshot
        reference = open_session()
        reference.set_offsets({"wristband": WRIST_SHIFT}, revision=1)
        want_table = reference.table_csv(ANN)
        want_wristband = [t.t_ms[0] for t in reference.effective_tracks() if t.id == "emp_hr_bpm"][0]

        def read_table():
            return consistency_problems(s, want_table), any(t.id == "face_move_a_est" for t in s.tracks)

        def read_json():
            j = s.tracks_json()
            half = set(j) & set(FACE_IDS)
            return ([f"tracks_json: half of the face tracks {sorted(half)}"] if half not in (set(), set(FACE_IDS)) else []), bool(half)

        def read_describe():
            d = s.describe(1)
            ids = {t["id"] for t in d["tracks"]}
            return consistency_problems(s, want_table), "face_move_a_est" in ids

        def read_sources():
            sources = s.alignment_sources()
            names = [x["source"] for x in sources]
            bad = [] if "wristband" in names else [f"alignment_sources: no wristband in {names}"]
            bad += [f"alignment_sources: {x['tracks']} face tracks" for x in sources if x["source"] == "face camera" and x["tracks"] != 3]
            return bad, "face camera" in names

        def read_effective():
            eff = s.effective_tracks()
            ids = [t.id for t in eff]
            bad = [] if len(ids) == len(set(ids)) and "emp_hr_bpm" in ids else [f"effective_tracks: {ids}"]
            wrist = [t for t in eff if t.id == "emp_hr_bpm"]
            if wrist and wrist[0].t_ms[0] != want_wristband:
                bad.append("effective_tracks: the wristband is not shifted")
            half = set(ids) & set(FACE_IDS)
            if half not in (set(), set(FACE_IDS)):
                bad.append(f"effective_tracks: half of the face tracks {sorted(half)}")
            return bad, bool(half)

        def read_notes():
            n = s.notes
            return ([] if n.count(NOTE) <= 1 else ["notes: the face note twice"]), NOTE in n

        readers = {"table": read_table, "json": read_json, "describe": read_describe, "sources": read_sources, "effective": read_effective, "notes": read_notes}
        stop = threading.Event()
        present = {name: threading.Event() for name in readers}
        absent = {name: threading.Event() for name in readers}
        problems: list[str] = []
        errors: list[str] = []
        old_interval = sys.getswitchinterval()

        def reader(name):
            try:
                for _ in range(200_000):
                    if stop.is_set():
                        break
                    found, has_face = readers[name]()
                    problems.extend(found)
                    (present if has_face else absent)[name].set()
            except Exception as e:                                         # noqa: BLE001  (reported in the main thread)
                errors.append(f"{name}: {e!r}")

        def writer():
            try:
                s.add_tracks(face_tracks(mid=True), note=NOTE)
                for ev in present.values():                                # every reader has seen the tracks there ...
                    ev.wait(120)
                s.remove_tracks(FACE_SOURCE)
                for ev in absent.values():                                 # ... and gone, before the quick changes start
                    ev.wait(120)
                for _ in range(rounds):
                    s.add_tracks(face_tracks(mid=True), note=NOTE)
                    s.set_offsets({"wristband": WRIST_SHIFT, "face camera": 1.5}, revision=1)
                    s.remove_tracks(FACE_SOURCE)
            except Exception as e:                                         # noqa: BLE001
                errors.append(f"writer: {e!r}")
            finally:
                stop.set()

        threads = [threading.Thread(target=reader, args=(n,), name=f"reader-{n}") for n in readers] + [threading.Thread(target=writer, name="writer")]
        sys.setswitchinterval(1e-6)
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(300)
        finally:
            sys.setswitchinterval(old_interval)
            stop.set()
        self.assertEqual([t.name for t in threads if t.is_alive()], [], "a thread is still running")
        self.assertEqual(errors, [])
        self.assertEqual(problems[:5], [])
        self.assertEqual([n for n in readers if not (present[n].is_set() and absent[n].is_set())], [], "every reader must have seen both states")
        self.assertEqual(consistency_problems(s, want_table), [])
        self.assertEqual(ids_of(s), ids_of(open_session()))
        self.assertEqual((s.offsets_s, s.alignment_revision), ({"wristband": WRIST_SHIFT}, 1))
        self.assertNotIn(NOTE, s.notes)

    def test_set_offsets_and_add_and_remove_do_not_lose_each_others_work(self):
        s = open_session()
        stop = threading.Event()
        errors: list[str] = []
        old_interval = sys.getswitchinterval()

        def shifter():
            try:
                for k in range(300):
                    s.set_offsets({"wristband": float(k % 50)})
            except Exception as e:                                         # noqa: BLE001
                errors.append(f"shifter: {e!r}")

        def toggler():
            try:
                for _ in range(300):
                    s.add_tracks(face_tracks(mid=True), note=NOTE)
                    s.remove_tracks(FACE_SOURCE)
            except Exception as e:                                         # noqa: BLE001
                errors.append(f"toggler: {e!r}")

        threads = [threading.Thread(target=shifter, name="shifter"), threading.Thread(target=toggler, name="toggler")]
        sys.setswitchinterval(1e-6)
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(180)
        finally:
            sys.setswitchinterval(old_interval)
        self.assertEqual([t.name for t in threads if t.is_alive()], [])
        self.assertEqual(errors, [])
        self.assertEqual(ids_of(s), ids_of(open_session()), "set_offsets must carry the tracks of the snapshot it replaces")
        self.assertEqual(s.offsets_s, {"wristband": 49.0})
        self.assertNotIn(NOTE, s.notes)
        self.assertEqual(s.alignment_revision, 300)

    def test_a_face_remove_between_the_look_and_the_swap_of_a_catch_up_is_not_an_error(self):
        """alignment.bring_up_to_date reads the names of the sources, then swaps in the shifts: a remove of the face lines that lands in between used to make set_offsets raise (a 500 after the file was saved)."""
        s = open_session()
        s.add_tracks(face_tracks(), note=NOTE)
        doc = {"revision": 7, "offsets_s": {"wristband": 2.0, FACE_SOURCE: 4.0}}
        real = s.alignment_sources

        def look_then_remove():
            got = real()
            s.alignment_sources = real                                          # (once: the remove lands right after the look)
            s.remove_tracks(FACE_SOURCE)
            return got
        s.alignment_sources = look_then_remove
        self.assertTrue(alignment.bring_up_to_date(s, doc))
        self.assertEqual((s.alignment_revision, s.offsets_s), (7, {"wristband": 2.0}), "the name that is gone is left out, the rest is applied")
        with self.assertRaises(ValueError):                                     # (what a client sends stays strict)
            s.set_offsets({FACE_SOURCE: 1.0})
        self.assertEqual(s.set_offsets({"wristband": 3.0, FACE_SOURCE: 1.0}, revision=9, drop_unknown=True), 9)
        self.assertEqual(s.offsets_s, {"wristband": 3.0})
        with self.assertRaises(ValueError):                                     # (a bad value is still refused with the switch on)
            s.set_offsets({"wristband": float("nan")}, drop_unknown=True)
        with self.assertRaises(ValueError):
            s.set_offsets({"wristband": 1.0}, revision=-1, drop_unknown=True)

    def test_a_catch_up_and_a_toggle_of_the_face_lines_never_raise(self):
        s = open_session()
        stop = threading.Event()
        errors: list[str] = []
        old_interval = sys.getswitchinterval()

        def follower():
            try:
                for k in range(300):
                    alignment.bring_up_to_date(s, {"revision": k + 1, "offsets_s": {"wristband": float(k % 50), FACE_SOURCE: 4.0}})
            except Exception as e:                                         # noqa: BLE001
                errors.append(f"follower: {e!r}")

        def toggler():
            try:
                for _ in range(300):
                    s.add_tracks(face_tracks(mid=True), note=NOTE)
                    s.remove_tracks(FACE_SOURCE)
            except Exception as e:                                         # noqa: BLE001
                errors.append(f"toggler: {e!r}")

        threads = [threading.Thread(target=follower, name="follower"), threading.Thread(target=toggler, name="toggler")]
        sys.setswitchinterval(1e-6)
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(180)
        finally:
            sys.setswitchinterval(old_interval)
        stop.set()
        self.assertEqual([t.name for t in threads if t.is_alive()], [])
        self.assertEqual(errors, [])


# =====================================================================================================================
# odd tracks (one sample, nothing but gaps, repeated, negative and huge times, shifts of an hour) never break a reader
# =====================================================================================================================
def odd_tracks(rnd: random.Random) -> list[Track]:
    """A seeded set of one to three restricted-to-be tracks of a class that has broken numeric code before."""
    kind = rnd.choice(["one", "gaps", "repeat", "negative", "huge", "random", "step", "step_odd"])
    n = {"one": 1, "gaps": rnd.randint(2, 40), "repeat": rnd.randint(2, 40), "negative": rnd.randint(2, 40), "huge": rnd.randint(1, 5), "random": rnd.randint(1, 60),
         "step": rnd.randint(1, 6), "step_odd": rnd.randint(1, 6)}[kind]
    if kind == "repeat":
        times = sorted(rnd.choice([0.0, 200.0, 400.0]) for _ in range(n))
    elif kind == "negative":
        times = [-5000.0 + 200.0 * k for k in range(n)]
    elif kind == "huge":
        times = [1e12 + 1e9 * k for k in range(n)]
    elif kind in ("step", "step_odd"):
        times = [(-60000.0 if kind == "step_odd" else 0.0) + 60000.0 * k for k in range(n)]
    else:
        times = sorted(round(rnd.uniform(-1000, 400000), 3) for _ in range(n))
    out = []
    for i in range(rnd.randint(1, 3)):
        if kind == "gaps":
            values = [math.nan] * n
        else:
            values = [rnd.choice([math.nan, math.inf, -math.inf, 0.0, -0.0, 1e300, -1e-300, round(rnd.random() * 4, 3)]) for _ in range(n)]
        is_step = kind in ("step", "step_odd")
        out.append(Track(id=f"face_odd_{i}_est", group=FACE_GROUP, label=f"Face camera: odd {i}", unit="", kind="step" if is_step else "line", dt_ms=60000.0 if is_step else None,
                         t_ms=array.array("d", times), v=array.array("d", values), source="x", align="not measured", description=""))
    return out


class OddTracks(Base):
    def test_seeded_odd_tracks_never_break_a_reader_and_never_change_another_answer(self):
        rnd = random.Random(20260517)
        plain = open_session()
        want = {"table": plain.table_csv(ANN), "metrics": metrics.compute(plain, *metrics.default_window(plain)), "compare": compare.summarise(plain),
                "signals": [t.id for t in metrics.signal_tracks(plain)], "base_ids": ids_of(plain)}
        s = open_session()
        for case in range(60):
            tracks = odd_tracks(rnd)
            shift = rnd.choice([0.0, 3600.0, -3600.0, 0.5])
            with self.subTest(case=case):
                s.remove_tracks(FACE_SOURCE)
                s.set_offsets({})
                s.add_tracks(tracks, note=NOTE)
                if shift:
                    s.set_offsets({"face camera": shift})
                d = s.describe(1)
                json.dumps(d, allow_nan=False)
                j = s.tracks_json()
                json.dumps(j, allow_nan=False)
                self.assertEqual(sorted(set(j) - set(want["base_ids"])), sorted(t.id for t in tracks))
                self.assertEqual(s.table_csv(ANN), want["table"])
                self.assertEqual(metrics.compute(s, *metrics.default_window(s)), want["metrics"])
                self.assertEqual(compare.summarise(s), want["compare"])
                self.assertEqual([t.id for t in metrics.signal_tracks(s)], want["signals"])
                self.assertEqual([x["source"] for x in s.alignment_sources()][-1], "face camera")
                eff = {t.id: t for t in s.effective_tracks()}
                for t in tracks:
                    self.assertEqual(list(eff[t.id].t_ms), [x + shift * 1000.0 for x in t.t_ms])
                self.assertTrue(all(eff[t.id].restricted for t in tracks))
                self.assertEqual(s.remove_tracks(FACE_SOURCE), [t.id for t in tracks])
                self.assertEqual(s.offsets_s, {})
        self.assertEqual(ids_of(s), want["base_ids"])


# =====================================================================================================================
# set_offsets keeps what the snapshot holds
# =====================================================================================================================
class SetOffsetsCarries(Base):
    def test_the_tracks_and_the_note_survive_a_new_set_of_shifts(self):
        s = open_session()
        s.add_tracks(face_tracks(mid=True), note=NOTE)
        before = ids_of(s)
        s.set_offsets({"wristband": 3.0})
        self.assertEqual(ids_of(s), before)
        self.assertEqual(s.notes.count(NOTE), 1)
        self.assertEqual(s.set_offsets({}, revision=9), 9)
        self.assertEqual(ids_of(s), before)
        self.assertIs(s.effective_tracks(), s.tracks)

    def test_the_names_are_checked_against_the_snapshot_that_is_replaced(self):
        s = open_session()
        with self.assertRaisesRegex(ValueError, "no source called 'face camera'"):
            s.set_offsets({"wristband": 3.0, "face camera": 1.0})
        self.assertEqual((s.offsets_s, s.alignment_revision), ({}, 0))
        with self.assertRaisesRegex(ValueError, "The revision must be a whole number of at least 0."):
            s.set_offsets({"wristband": 3.0}, revision=-1)
        self.assertEqual((s.offsets_s, s.alignment_revision), ({}, 0))


# =====================================================================================================================
# the checks fail on a mutated copy of the source
# =====================================================================================================================
def run_in_copy(copy_root: Path, names: list[str], timeout: int = 600, keep: int = 1500) -> tuple[bool, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_")}
    env["GAZEWAKE_A2_MUTANT"] = "1"
    env["GAZEWAKE_HOME"] = str(copy_root / "gw_home")                         # nothing in the real home folder of GazeWake is read or written
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(copy_root / "tests" / "test_session_tracks.py"), *names], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, cwd=copy_root, env=env, timeout=timeout)
    return r.returncode == 0, (r.stderr + "\n" + r.stdout)[-keep:]


SESSION = "gazewake/session.py"
MUTANTS = {
    "table_csv reads the live list": (SESSION, "        for original, t in zip(shift.base, shifted):", "        for original, t in zip(self.tracks, shifted):",
                                     ["SnapshotReads.test_add_during_a_read_shifted", "SnapshotReads.test_remove_during_a_read_unshifted"]),
    "describe reads the live list": (SESSION, 'else {})} for t in shift.base],', 'else {})} for t in self.tracks],',
                                    ["SnapshotReads.test_add_during_a_read_unshifted", "SnapshotReads.test_remove_during_a_read_shifted"]),
    "the note follows the live tracks": (SESSION, "if any(t.source == src for t in shift.base)]", "if any(t.source == src for t in self.tracks)]",
                                         ["SnapshotReads.test_remove_during_a_read_unshifted"]),
    "alignment_sources reads the live list": (SESSION, "        for t in shift.base:\n            key = _shift_key(t)", "        for t in self.tracks:\n            key = _shift_key(t)",
                                              ["SnapshotReads.test_add_during_a_read_unshifted"]),
    "the unshifted data is the live list": (SESSION, "            return self.base, s.route, s.walk", "            return s.tracks, s.route, s.walk",
                                           ["SnapshotReads.test_add_during_a_read_unshifted"]),
    "the shifted copies are built from the live list": (SESSION, "        for t in self.base:\n            d = self.offsets.get(_shift_key(t), 0.0) * 1000.0",
                                                        "        for t in s.tracks:\n            d = self.offsets.get(_shift_key(t), 0.0) * 1000.0",
                                                        ["SnapshotReads.test_add_during_a_read_shifted"]),
    "add_tracks changes the published list": (SESSION, "            merged = list(kept)", "            merged = old.base", ["AddTracks.test_the_published_list_is_never_modified"]),
    "an added track keeps the flag the caller gave it": (SESSION, "dataclasses.replace(t, source=source, restricted=True,", "dataclasses.replace(t, source=source, restricted=t.restricted,",
                                                         ["AddTracks.test_added_tracks_are_restricted_and_get_the_source_whatever_the_caller_built"]),
    "describe does not mark the restricted tracks": (SESSION, '**({"restricted": True} if getattr(t, "restricted", False) else {})', "**({})",
                                                     ["AddTracks.test_describe_marks_only_the_restricted_tracks_and_the_contract_holds"]),
    "table_csv does not skip restricted tracks": (SESSION, '            if getattr(original, "restricted", False):\n                continue', "            if False:\n                continue",
                                                  ["RestrictedStaysOut.test_table_csv_has_no_column_of_a_restricted_track_with_and_without_a_shift", "ExportsStayClean.test_nothing_but_the_page_and_the_alignment_answers_changes"]),
    "the signal tracks include restricted ones": ("gazewake/metrics.py", " and not is_restricted(tr)]", "]",
                                                  ["RestrictedStaysOut.test_metrics_and_the_signal_tracks_leave_them_out", "ExportsStayClean.test_nothing_but_the_page_and_the_alignment_answers_changes"]),
    "the comparison includes restricted tracks": ("gazewake/compare.py", '        if getattr(t, "restricted", False):', "        if False:",
                                                  ["RestrictedStaysOut.test_the_comparison_leaves_them_out", "ExportsStayClean.test_nothing_but_the_page_and_the_alignment_answers_changes"]),
    "remove_tracks takes the recording's own tracks too": (SESSION, 'gone = [t for t in old.base if getattr(t, "restricted", False) and (', "gone = [t for t in old.base if (",
                                                           ["RemoveTracks.test_only_what_was_attached_can_be_removed"]),
    "remove_tracks keeps the shift of a source without tracks": (SESSION, "offsets = {k: v for k, v in old.offsets.items() if k not in lost_keys}", "offsets = dict(old.offsets)",
                                                                 ["RemoveTracks.test_the_shift_of_a_source_without_tracks_is_dropped_the_revision_stays"]),
    "add_tracks swaps in two steps": (SESSION, "            self._shift = _Shift(new_revision, offsets, merged, notes)",
                                      "            self._shift = _Shift(new_revision, offsets, merged, old.source_notes)\n            self._shift = _Shift(new_revision, offsets, merged, notes)",
                                      ["Concurrency.test_a_change_is_one_assignment_and_the_session_is_consistent_after_it"]),
    "remove_tracks swaps in two steps": (SESSION, "            self._shift = _Shift(old.revision, offsets, keep, notes)",
                                         "            self._shift = _Shift(old.revision, old.offsets, keep, notes)\n            self._shift = _Shift(old.revision, offsets, keep, notes)",
                                         ["Concurrency.test_a_change_is_one_assignment_and_the_session_is_consistent_after_it"]),
    "add_tracks forgets the shifts": (SESSION, "            self._shift = _Shift(new_revision, offsets, merged, notes)", "            self._shift = _Shift(new_revision, {}, merged, notes)",
                                      ["Concurrency.test_an_add_and_a_remove_keep_the_shifts_and_the_revision_of_the_other_sources"]),
    "remove_tracks changes the revision": (SESSION, "            self._shift = _Shift(old.revision, offsets, keep, notes)", "            self._shift = _Shift(old.revision + 1, offsets, keep, notes)",
                                           ["Concurrency.test_an_add_and_a_remove_keep_the_shifts_and_the_revision_of_the_other_sources", "RemoveTracks.test_the_shift_of_a_source_without_tracks_is_dropped_the_revision_stays"]),
    "the comparison counts the shift of a restricted source": ("gazewake/compare.py", "if k not in restricted_sources and _finite(v))", "if _finite(v))",
                                                               ["ExportsStayClean.test_a_face_shift_through_the_alignment_route_moves_only_the_face_times"]),
    "remove_tracks keeps the note of a source without tracks": (SESSION, "notes = {k: v for k, v in old.source_notes.items() if k in left_sources}", "notes = dict(old.source_notes)",
                                                                ["AddTracks.test_the_note_is_derived_present_while_the_tracks_are_there_and_gone_with_them"]),
    "remove_tracks swaps even when nothing was removed": (SESSION, "            if not gone:\n                return []\n", "", ["AddTracks.test_a_no_op_does_not_swap_the_snapshot"]),
    "add_tracks swaps an empty list": (SESSION, "        if not new:\n            return []\n", "", ["AddTracks.test_a_no_op_does_not_swap_the_snapshot"]),
    "set_offsets forgets the note": (SESSION, "self._shift = _Shift(new, clean, old.base, old.source_notes)", "self._shift = _Shift(new, clean, old.base)",
                                     ["SetOffsetsCarries.test_the_tracks_and_the_note_survive_a_new_set_of_shifts"]),
    "an id that is there already is accepted": (SESSION, "                if t.id in taken:", "                if False:", ["Refusals.test_an_id_twice_in_one_call_or_already_there"]),
    "the id of the route speed line can be used": (SESSION, "            if t.id == ROUTE_SPEED_ID:", "            if False:",
                                                   ["Refusals.test_the_id_of_the_route_speed_line_is_reserved_even_when_the_recording_has_no_route"]),
    "a source can be attached twice": (SESSION, "            if any(t.source == source for t in kept):", "            if False:", ["AddTracks.test_a_second_add_for_the_same_source_is_refused_until_it_is_removed"]),
    "times may go back": (SESSION, "                    if not (math.isfinite(x) and x >= prev):", "                    if not math.isfinite(x):",
                          ["Refusals.test_times_must_be_finite_and_never_go_back_but_may_repeat_and_be_negative"]),
    "a source of the recording's own can be used": (SESSION, "        if source.startswith(IMPORTED) or source in _RESERVED_SOURCES:", "        if source.startswith(IMPORTED):", ["Refusals.test_sources"]),
    "a lone surrogate is accepted": (SESSION, '        value.encode("utf-8")\n    except UnicodeEncodeError:', "        pass\n    except UnicodeEncodeError:",
                                     ["Refusals.test_the_texts_at_each_limit", "Refusals.test_the_note"]),
    "set_offsets raises for a name that went (drop_unknown ignored)": (SESSION, "            if drop_unknown and isinstance(offsets_s, dict):", "            if False:",
                                                                       ["Concurrency.test_a_face_remove_between_the_look_and_the_swap_of_a_catch_up_is_not_an_error"]),
    "the catch-up asks for the strict form": ("gazewake/alignment.py", 'session.set_offsets(wanted, revision=doc["revision"], drop_unknown=True)', 'session.set_offsets(wanted, revision=doc["revision"])',
                                              ["Concurrency.test_a_face_remove_between_the_look_and_the_swap_of_a_catch_up_is_not_an_error"]),
    "a shift that waits for its lines is counted as not loaded": ("gazewake/alignment.py", "            unused -= 1\n", "            pass\n",
                                                                  ["Alignment.test_a_shift_saved_before_the_attach_is_applied_after_it", "Alignment.test_only_a_shift_of_a_source_that_is_not_coming_is_counted_as_not_loaded"]),
    "the waiting sentence is not derived from the state": (SESSION, "        out += [text for src, text in self._until_attached.items() if not any(t.source == src for t in shift.base)]", "        out += list(self._until_attached.values())",
                                                           ["Alignment.test_a_shift_saved_before_the_attach_is_applied_after_it"]),
    "a replace keeps the note of the lines that went": (SESSION, "                notes.pop(source, None) ", "                pass ",
                                                        ["AddTracks.test_replace_swaps_the_old_lines_for_the_new_ones_in_one_snapshot_and_the_old_snapshot_stays_whole"]),
    "a replace keeps the old lines": (SESSION, '            kept = [t for t in old.base if not (replace and getattr(t, "restricted", False) and t.source == source)]', "            kept = list(old.base)",
                                      ["AddTracks.test_replace_swaps_the_old_lines_for_the_new_ones_in_one_snapshot_and_the_old_snapshot_stays_whole"]),
    "the shifts given with the lines are ignored": (SESSION, "            if offsets_s is not None:", "            if False:",
                                                    ["AddTracks.test_the_shifts_of_the_file_land_in_the_same_snapshot_as_the_lines"]),
    "a name that is not here raises when the shifts come with the lines": (SESSION, "offsets = alignment.validate_offsets({k: v for k, v in offsets_s.items() if k in allowed}, allowed=allowed)",
                                                                           "offsets = alignment.validate_offsets(offsets_s, allowed=allowed)",
                                                                           ["AddTracks.test_the_shifts_of_the_file_land_in_the_same_snapshot_as_the_lines"]),
    "the shifts come with the lines one swap later": (SESSION, "                new_revision = old.revision + 1 if revision is None else revision\n            self._shift = _Shift(new_revision, offsets, merged, notes)",
                                                      "                new_revision = old.revision + 1 if revision is None else revision\n            self._shift = _Shift(old.revision, old.offsets, merged, notes)\n            self._shift = _Shift(new_revision, offsets, merged, notes)",
                                                      ["Alignment.test_attach_tracks_puts_the_lines_and_the_saved_shifts_in_one_swap_and_a_second_attach_replaces_them_in_one_swap",
                                                       "AddTracks.test_replace_swaps_the_old_lines_for_the_new_ones_in_one_snapshot_and_the_old_snapshot_stays_whole"]),
    "attach_tracks does not carry the shifts of the file": ("gazewake/alignment.py", "        return session.add_tracks(tracks, source=source, note=note, replace=True, **carry)", "        return session.add_tracks(tracks, source=source, note=note, replace=True)",
                                                            ["Alignment.test_attach_tracks_puts_the_lines_and_the_saved_shifts_in_one_swap_and_a_second_attach_replaces_them_in_one_swap",
                                                             "Concurrency.test_lines_that_are_attached_again_and_again_are_never_seen_without_their_shift_or_without_lines"]),
    "the face camera is an eye clock": ("gazewake/alignment.py", 'EYE_CLOCK_NAMES = frozenset({"eye tracker",', 'EYE_CLOCK_NAMES = frozenset({"face camera", "eye tracker",',
                                        ["Alignment.test_the_source_is_listed_while_the_tracks_are_there"]),
}


@unittest.skipIf(IN_MUTANT_COPY, "inside a mutated copy: the harness does not run itself")
class Mutants(unittest.TestCase):
    """Each central check must FAIL on a copy of the source with that check broken. The copy goes to a temporary folder; the real files are never touched. The
    number of times each anchor occurs is asserted OUTSIDE the try (a stale anchor must be a failure of this test, not a mutant that counts as caught)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw a2 mutants ")
        cls.base = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def fresh_copy(self, name: str) -> Path:
        dest = self.base / name
        shutil.copytree(ROOT / "gazewake", dest / "gazewake", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "tests", dest / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        return dest

    def test_every_test_named_here_passes_on_an_unchanged_copy(self):
        names = sorted({n for *_, tests in MUTANTS.values() for n in tests})
        ok, tail = run_in_copy(self.fresh_copy("clean"), names)
        self.assertTrue(ok, tail)
        shutil.rmtree(self.base / "clean")

    def test_each_broken_rule_is_noticed(self):
        jobs = []
        for number, (what, (rel, old, new, tests)) in enumerate(MUTANTS.items()):
            source = (ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(source.count(old), 1, f"{what}: the anchor must occur exactly once in {rel}")              # OUTSIDE any try: a stale anchor is a failure
            mutated = source.replace(old, new)
            compile(mutated, rel, "exec")
            self.assertNotEqual(mutated, source, what)
            jobs.append((number, what, rel, mutated, tests))

        def run(job):
            number, what, rel, mutated, tests = job
            work = self.fresh_copy(f"m{number}")
            try:
                (work / rel).write_text(mutated, encoding="utf-8", newline="")
                return what, run_in_copy(work, tests)
            finally:
                shutil.rmtree(work, ignore_errors=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run, jobs))
        for what, (ok, tail) in results:
            with self.subTest(rule=what):
                self.assertFalse(ok, f"{what}: the tests did not notice\n{tail}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
