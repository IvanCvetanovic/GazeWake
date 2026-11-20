"""Tests of gazewake/session.py: a Session built from a synthetic export + synthetic database + synthetic GPX must follow docs/INTERFACES.md
(validated with tests/contract.py). No real data.
Run:  python -I -B -X utf8 tests/test_session.py"""
import csv
import datetime as dt
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import synthetic  # noqa: E402
from gazewake import gpx, neon, session as sess, timeutil, urbanheat  # noqa: E402
from gazewake.session import Session  # noqa: E402

NS = 1_000_000_000
GROUP_ORDER = ["Wristband (Empatica)", "Air sensor (Atmotube)", "Weather station", "Phone GPS", "Eye tracker", "Other"]
# the sentences of docs/INTERFACES.md, written out again here on purpose. They follow the SOURCE and the RESOLUTION of the data (review finding D3): a per-minute
# column never carries the 'about 1 second' or 'exact' sentence, the weather station says it reports every 10 minutes, the phone GPS is hedged.
EYE = "exact (one clock)"
PHONE = "about 1 second if the phone clock is right (not measured)"
PHONE_MINUTE = "one value per minute (a 60-second summary of the phone GPS; aligned to about one minute, inferred; the phone clock was not measured)"
EYE_MINUTE = "one value per minute (a 60-second summary of the eye tracker data; aligned to about one minute, inferred)"
MINUTE = "one value per minute; aligned to about one minute (inferred)"
AIR = "logged in Vienna time, aligned to about one minute (inferred); needs time to settle to the outside temperature"
WEATHER = "the station reports every 10 minutes, so a value can be up to 10 minutes old (inferred)"
WEATHER_MEAN = ("the station reports every 10 minutes, so a value can be up to 10 minutes old (inferred; the data dictionary says this one is the 10-minute mean "
                "that contains the minute)")
_S = {}


def utc_ns(y, mo, d, h=0, mi=0, s=0) -> int:
    return int((dt.datetime(y, mo, d, h, mi, s, tzinfo=dt.timezone.utc) - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)).total_seconds()) * NS


def jsonable(x):
    """Round trip through JSON the way the server sends it; allow_nan=False refuses the bare word NaN that a browser cannot parse."""
    return json.loads(json.dumps(x, allow_nan=False))


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw session ü ")
    d = Path(tmp.name)
    export = synthetic.build_export_zip(d / "export.zip", seconds=300, markers=(("synthetic marker", 12.5),))
    db_info = synthetic.build_urban_heat_db(d / "urban heat.sqlite", export=export)
    (d / "walk.gpx").write_bytes(synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=200))
    _S.update(tmp=tmp, dir=d, export=export, db_info=db_info, zip=d / "export.zip", db=d / "urban heat.sqlite", gpx=d / "walk.gpx",
              full=Session.open(d / "export.zip", db_path=d / "urban heat.sqlite"), gpx_only=Session.open(d / "export.zip", gpx_path=d / "walk.gpx"),
              none=Session.open(d / "export.zip"))


def tearDownModule():
    _S["tmp"].cleanup()


class Base(unittest.TestCase):
    @property
    def export(self):
        return _S["export"]

    @property
    def db_info(self):
        return _S["db_info"]

    @property
    def dir(self):
        return _S["dir"]

    def check_all(self, s: Session):
        """Every shape of section 2 passes its validator, and survives JSON without NaN."""
        d = jsonable(s.describe())
        contract.assert_ok(contract.check_session(d))
        contract.assert_ok(contract.check_world(jsonable(s.world_json())))
        contract.assert_ok(contract.check_tracks(jsonable(s.tracks_json()), d))
        contract.assert_ok(contract.check_lanes(jsonable(s.lanes_json()), d))
        contract.assert_ok(contract.check_route(jsonable(s.route_json()), d))
        manifest, blob = s.gaze_bin()
        contract.assert_ok(contract.check_gaze_bin(manifest, blob))
        self.assertEqual(manifest, d["gaze"]["manifest"])
        return d


class Contract(Base):
    def test_full_session_passes_every_validator(self):
        d = self.check_all(_S["full"])
        self.assertGreater(len(d["tracks"]), 25)
        self.assertEqual([ln["id"] for ln in d["lanes"]], ["fixations", "saccades", "blinks", "events"])
        self.assertIsNotNone(d["route"])
        self.assertIsNotNone(d["walk"])

    def test_gpx_only_and_bare_sessions_pass_too(self):
        d = self.check_all(_S["gpx_only"])
        self.assertEqual({t["id"] for t in d["tracks"]}, {"gaze_pupil_left_mm", "gaze_pupil_right_mm", "gps_speed_1hz"})
        d = self.check_all(_S["none"])
        self.assertEqual({t["id"] for t in d["tracks"]}, {"gaze_pupil_left_mm", "gaze_pupil_right_mm"})
        self.assertIsNone(d["route"])
        self.assertIsNone(d["walk"])
        self.assertIsNone(_S["none"].route_json())

    def test_validators_would_catch_a_bad_session(self):
        d = jsonable(_S["full"].describe())
        d["tracks"][0]["id"] = "Bad Id"
        self.assertTrue(contract.check_session(d))

    def test_top_level_facts(self):
        s, e = _S["full"], self.export
        d = s.describe()
        self.assertEqual(d["t0_ns"], str(e["start_ns"]))
        self.assertEqual(d["t0_iso"], timeutil.ns_to_iso(e["start_ns"]))
        self.assertTrue(d["t0_iso"].endswith("Z"))
        self.assertEqual(d["duration_ms"], e["duration_ns"] / 1e6)
        self.assertEqual(d["tz"], "Europe/Vienna")
        self.assertEqual(d["video"]["frames"], e["n_frames"])
        self.assertAlmostEqual(d["video"]["fps"], 30.0, delta=0.1)
        self.assertEqual((d["video"]["width"], d["video"]["height"]), (1600, 1200))
        self.assertEqual((d["gaze"]["width_px"], d["gaze"]["height_px"]), (1600, 1200))
        self.assertEqual(d["gaze"]["manifest"]["n"], e["n_gaze"])
        self.assertEqual(d["gaze"]["first_ms"], (e["gaze_ns"][0] - e["start_ns"]) / 1e6)
        self.assertEqual(d["gaze"]["last_ms"], (e["gaze_ns"][-1] - e["start_ns"]) / 1e6)
        self.assertEqual(d["annotations"], {"revision": 0})
        self.assertEqual(s.describe(annotations_revision=7)["annotations"], {"revision": 7})
        self.assertIs(s.video, s.neon.video)

    def test_world_json_is_exact(self):
        w = _S["full"].world_json()
        self.assertEqual(w["start_ns"], str(self.export["start_ns"]))
        self.assertEqual(w["offsets_ns"], [t - self.export["start_ns"] for t in self.export["frame_ns"]])


def degraded_sessions(d: Path, export: dict) -> dict:
    """Sessions opened with a database or GPS file that cannot be used (built once)."""
    if "degraded" in _S:
        return _S["degraded"]
    (d / "notsqlite.sqlite").write_text("just text, no database " * 20, encoding="utf-8")
    (d / "evil.gpx").write_bytes(b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "b">]><gpx/>')
    other = synthetic.build_export_zip(d / "other.zip", seconds=20, seed=2, deflate=False)
    synthetic.build_urban_heat_db(d / "other.sqlite", export=other)
    synthetic.build_urban_heat_db(d / "notable.sqlite", export=export, omit_tables=("analysis_minute",))
    z = d / "export.zip"
    _S["degraded"] = {"missing_db": Session.open(z, db_path=d / "nothing.sqlite"), "text_db": Session.open(z, db_path=d / "notsqlite.sqlite"),
                      "table_missing": Session.open(z, db_path=d / "notable.sqlite"), "other_recording": Session.open(z, db_path=d / "other.sqlite"),
                      "missing_gpx": Session.open(z, gpx_path=d / "nothing.gpx"), "evil_gpx": Session.open(z, gpx_path=d / "evil.gpx")}
    return _S["degraded"]


class Privacy(Base):
    def test_no_identifier_path_or_name_in_any_json(self):
        s = _S["full"]
        text = json.dumps([s.describe(), s.world_json(), s.tracks_json(), s.lanes_json(), s.route_json()], allow_nan=False)
        for secret in self.export["secrets"] + [str(self.dir), self.dir.name, "export.zip", "urban heat", "walk.gpx", self.export["path"], self.export["folder"],
                                                self.export["video_name"], "sections.csv", "info.json"]:
            self.assertNotIn(secret, text, secret)
        low = text.lower()
        for word in ("recording_id", "wearer", "serial", "zip_path", "path"):
            self.assertNotIn(word, low, word)
        self.assertNotIn(self.db_info["recording_id"], text)

    def test_nothing_identifying_in_the_notes_of_any_degraded_session(self):
        for s in degraded_sessions(self.dir, self.export).values():
            text = json.dumps(s.describe())
            self.assertNotIn(str(self.dir), text)
            self.assertNotIn(self.dir.name, text)
            for secret in self.export["secrets"]:
                self.assertNotIn(secret, text)


class Alignment(Base):
    def test_every_track_has_the_sentence_of_its_source_and_its_resolution(self):
        # (old expectation, which was the defect: the sentence depended on the column prefix only, so per-minute GPS and eye tracker columns claimed
        # 'about 1 second' and 'exact', and the weather station was 'aligned to about one minute')
        want = {"emp_": ("wristband", MINUTE), "atmo_": ("air sensor", AIR), "ref_": ("weather station", WEATHER), "gps_": ("phone GPS", PHONE_MINUTE),
                "neon_": ("eye tracker", EYE_MINUTE), "gaze_": ("eye tracker", EYE)}
        seen = set()
        for t in _S["full"].tracks:
            if t.id == "quality_index":
                self.assertEqual((t.source, t.group), ("database", "Other"))
                continue
            if t.id == "gps_speed_1hz":                                           # the one-second route speed, not a database column
                self.assertEqual((t.source, t.align, t.dt_ms), ("phone GPS", PHONE, None))
                seen.add("gps_1hz")
                continue
            prefix = next(p for p in want if t.id.startswith(p))
            expected = (want[prefix][0], WEATHER_MEAN if t.id == "ref_cglo_wm2" else want[prefix][1])
            self.assertEqual((t.source, t.align), expected, t.id)
            seen.add(prefix)
        self.assertEqual(seen, set(want) | {"gps_1hz"})

    def test_notes_carry_the_same_sentences(self):
        notes = " ".join(_S["full"].notes)
        for sentence in (EYE, PHONE, MINUTE, AIR, WEATHER):
            self.assertIn(sentence, notes)
        self.assertIn("Wristband: " + MINUTE, notes)
        self.assertIn("Weather station: " + WEATHER, notes)
        self.assertNotIn("Wristband and weather station", notes)
        self.assertIn("Phone GPS and eye tracker columns from the database are one value per minute (a 60-second summary)", notes)
        self.assertEqual(_S["full"].describe()["notes"], _S["full"].notes)

    def test_notes_mention_only_what_is_there(self):
        bare = " ".join(_S["none"].notes)
        self.assertIn(EYE, bare)
        for sentence in (PHONE, MINUTE, AIR, WEATHER, "columns from the database"):
            self.assertNotIn(sentence, bare)
        self.assertIn("No Urban Heat database was given", bare)
        gps = " ".join(_S["gpx_only"].notes)
        self.assertIn(PHONE, gps)
        for sentence in (MINUTE, AIR, WEATHER, "columns from the database"):
            self.assertNotIn(sentence, gps)


class Tracks(Base):
    def setUp(self):
        self.s = _S["full"]
        self.by = {t.id: t for t in self.s.tracks}

    def test_ids_follow_the_rule_and_are_unique(self):
        ids = [t.id for t in self.s.tracks]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(re.fullmatch(r"[a-z0-9_.-]+", i) for i in ids))

    def test_every_database_track_is_a_one_minute_step_track(self):
        expected = [c for c in self.db_info["numeric_columns"] if c not in urbanheat.EXCLUDED_COLUMNS]
        for c in expected:
            t = self.by[c]
            self.assertEqual((t.kind, t.dt_ms), ("step", 60000.0), c)
            self.assertEqual(list(t.t_ms), [(m - self.export["start_ns"]) / 1e6 for m in self.db_info["minute_ns"]], c)
            want = self.db_info["values"][c]
            for got, w in zip(t.v, want):
                if w is None or w == "":
                    self.assertTrue(math.isnan(got))
                else:
                    self.assertAlmostEqual(got, w, places=9)
            self.assertTrue(t.label and t.group)
        step_ids = [t.id for t in self.s.tracks if t.kind == "step"]
        self.assertEqual(sorted(step_ids), sorted(expected))
        self.assertEqual(self.by["emp_hr_bpm"].unit, "bpm")
        self.assertEqual(self.by["emp_hr_bpm"].label, "Heart rate")
        self.assertEqual(self.by["emp_hr_bpm"].group, "Wristband (Empatica)")

    def test_groups_are_in_the_documented_order(self):
        ranks = [GROUP_ORDER.index(t.group) for t in self.s.tracks]
        self.assertEqual(ranks, sorted(ranks))

    def test_pupil_tracks_are_lines(self):
        for side in ("left", "right"):
            t = self.by[f"gaze_pupil_{side}_mm"]
            self.assertEqual((t.kind, t.dt_ms, t.unit, t.group), ("line", None, "mm", "Eye tracker"))
            self.assertEqual(t.label, f"Gaze: pupil diameter {side}")
            tt, left, right = self.s.neon.pupil(100.0)
            self.assertEqual(list(t.t_ms), list(tt))
            for got, want in zip(t.v, left if side == "left" else right):
                self.assertTrue(got == want or (math.isnan(got) and math.isnan(want)))
        self.assertTrue(any(math.isnan(v) for v in self.by["gaze_pupil_left_mm"].v))
        j = jsonable(self.s.tracks_json())["gaze_pupil_left_mm"]["v"]
        self.assertIn(None, j)

    def test_gps_speed_track_does_not_clash_with_the_database_column_of_the_same_name(self):
        self.assertIn("gps_speed_ms", self.by)
        self.assertEqual(self.by["gps_speed_ms"].kind, "step")
        t = self.by["gps_speed_1hz"]
        self.assertEqual((t.kind, t.dt_ms, t.unit, t.group), ("line", None, "m/s", "Phone GPS"))
        truth = self.db_info["route"]
        self.assertEqual(list(t.t_ms), [(g["t_ns"] - self.export["start_ns"]) / 1e6 for g in truth])
        for got, g in zip(t.v, truth):
            self.assertTrue(math.isnan(got) if g["speed_ms"] is None else got == g["speed_ms"])

    def test_a_clashing_id_gets_a_suffix(self):
        s = _S["none"]
        n = len(s.tracks)
        s._add_track("Gaze_Pupil_Left_MM", group="Other", label="x", unit="", kind="line", dt_ms=None, t_ms=s.tracks[0].t_ms, v=s.tracks[0].v, source="s",
                     align="a", description="")
        s._add_track("Odd Name/with*chars", group="Other", label="x", unit="", kind="line", dt_ms=None, t_ms=s.tracks[0].t_ms, v=s.tracks[0].v, source="s",
                     align="a", description="")
        try:
            self.assertEqual([t.id for t in s.tracks[n:]], ["gaze_pupil_left_mm_2", "odd_name_with_chars"])
        finally:
            del s.tracks[n:]


class Lanes(Base):
    def test_lanes_match_the_tables(self):
        s, e = _S["full"], self.export
        by = {ln.id: ln for ln in s.lanes}
        self.assertEqual(set(by), {"fixations", "saccades", "blinks", "events"})
        self.assertEqual(len(by["fixations"].t0_ms), len(e["fixations"]))
        self.assertEqual(len(by["saccades"].t0_ms), len(e["saccades"]))
        self.assertEqual(len(by["blinks"].t0_ms), len(e["blinks"]))
        self.assertEqual(set(by["fixations"].extra), {"x_px", "y_px", "duration_ms"})
        self.assertEqual(set(by["saccades"].extra), {"amplitude_deg", "peak_velocity_px_s"})
        self.assertEqual(set(by["blinks"].extra), {"duration_ms"})
        ev = by["events"]
        self.assertEqual(list(ev.t0_ms), list(ev.t1_ms))
        self.assertEqual(len(ev.t0_ms), 3)
        self.assertEqual(ev.extra, {})
        self.assertTrue(all(ln.group == "Eye tracker" for ln in by.values()))
        self.assertEqual(list(by["fixations"].t0_ms), [(f["start_ns"] - e["start_ns"]) / 1e6 for f in e["fixations"]])

    def test_a_lane_without_rows_is_left_out(self):
        p = self.dir / "slim.zip"
        synthetic.build_export_zip(p, seconds=10, faults=("no:fixations.csv", "no:saccades.csv", "no:blinks.csv", "no:events.csv", "no:3d_eye_states.csv"))
        s = Session.open(p)
        self.assertEqual((s.lanes, s.tracks), ([], []))
        self.assertTrue(any("no table of eye states" in n for n in s.notes))
        self.check_all(s)


class Route(Base):
    def test_route_from_the_database(self):
        s, e = _S["full"], self.export
        truth = self.db_info["route"]
        r = jsonable(s.route_json())
        self.assertEqual(len(r["t_ms"]), len(truth))
        self.assertEqual(r["t_ms"], [(g["t_ns"] - e["start_ns"]) / 1e6 for g in truth])
        self.assertEqual(r["lat"], [g["lat"] for g in truth])
        self.assertEqual(r["speed_ms"], [g["speed_ms"] for g in truth])
        self.assertIn(None, r["speed_ms"])
        self.assertEqual(s.describe()["route"], {"n": len(truth)})
        start, end = s.walk
        self.assertEqual((start, end), ((self.db_info["walk_first_ns"] - e["start_ns"]) / 1e6, (self.db_info["walk_last_ns"] - e["start_ns"]) / 1e6))
        self.assertTrue(0 < start < end < e["duration_ns"] / 1e6, "the walk lies inside the recording")

    def test_route_from_a_gpx_file_alone(self):
        s = _S["gpx_only"]
        truth = synthetic.gpx_points(seconds=200)
        r = jsonable(s.route_json())
        self.assertEqual(len(r["lat"]), len(truth))
        for got, g in zip(r["lat"], truth):
            self.assertAlmostEqual(got, g["lat"], places=9)
        self.assertEqual(r["speed_ms"], [g["speed"] for g in truth])
        self.assertEqual(r["hacc_m"], [g["hacc"] for g in truth])
        self.assertEqual(s.walk, ((truth[0]["t_ns"] - self.export["start_ns"]) / 1e6, (truth[-1]["t_ns"] - self.export["start_ns"]) / 1e6))
        self.assertEqual(s.describe()["walk"], {"start_ms": s.walk[0], "end_ms": s.walk[1]})

    def test_points_of_the_same_second_are_averaged_and_unsorted_input_is_sorted(self):
        d = self.dir / "dense.gpx"
        d.write_bytes(synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=20, step_s=0.5))
        s = Session.open(self.dir / "export.zip", gpx_path=d)
        truth = synthetic.gpx_points(seconds=20, step_s=0.5)
        self.assertEqual(len(s.route.t_ns), 21)                                    # one fix per second
        self.assertAlmostEqual(s.route.lat[3], (truth[6]["lat"] + truth[7]["lat"]) / 2, places=9)
        pts = [gpx.GpsPoint(t_ns=t, lat=float(t % 7), lon=1.0) for t in (5 * NS, 2 * NS, 9 * NS)]
        self.assertEqual(list(sess._route_from_points(pts).t_ns), [2 * NS, 5 * NS, 9 * NS])
        self.assertIsNone(sess._route_from_points([]))

    def test_database_wins_over_the_gpx_and_says_so(self):
        s = Session.open(self.dir / "export.zip", db_path=self.dir / "urban heat.sqlite", gpx_path=self.dir / "walk.gpx")
        self.assertEqual(len(s.route.t_ns), len(self.db_info["route"]))
        self.assertTrue(any("Both a database and a GPS file" in n for n in s.notes))

    def test_gpx_warnings_reach_the_notes_without_values(self):
        p = self.dir / "bad.gpx"
        p.write_bytes(synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=20, bad_points=2))
        s = Session.open(self.dir / "export.zip", gpx_path=p)
        self.assertTrue(any("4 GPS points had no usable time or position" in n for n in s.notes))
        self.check_all(s)


class Degrading(Base):
    @classmethod
    def setUpClass(cls):
        cls.sessions = degraded_sessions(_S["dir"], _S["export"])

    def test_each_failure_opens_a_session_with_the_eye_tracker_data_and_a_plain_note(self):
        want = {"missing_db": "could not be found", "text_db": "not a usable Urban Heat database", "table_missing": "missing the table 'analysis_minute'",
                "other_recording": "not listed in the Urban Heat database", "missing_gpx": "GPS file could not be opened", "evil_gpx": "DOCTYPE or ENTITY"}
        for name, needle in want.items():
            s = self.sessions[name]
            d = self.check_all(s)
            self.assertTrue(any(needle in n for n in s.notes), (name, s.notes))
            self.assertEqual({t["id"] for t in d["tracks"]}, {"gaze_pupil_left_mm", "gaze_pupil_right_mm"}, name)
            self.assertGreater(len(d["lanes"]), 0, name)
            self.assertIsNone(d["route"], name)

    def test_the_export_itself_must_be_usable(self):
        p = self.dir / "notazip.zip"
        p.write_text("text", encoding="utf-8")
        with self.assertRaises(neon.NeonError) as cm:
            Session.open(p, db_path=self.dir / "urban heat.sqlite")
        self.assertNotIn(str(self.dir), str(cm.exception))
        q = self.dir / "nogaze.zip"
        synthetic.build_export_zip(q, seconds=5, faults=("empty_gaze",))
        with self.assertRaises(neon.NeonError):
            Session.open(q)

    def test_unknown_time_zone(self):
        with self.assertRaises(timeutil.TimeZoneError) as cm:
            Session.open(self.dir / "export.zip", tz="Mars/Olympus")
        self.assertIn("Mars/Olympus", str(cm.exception))

    def test_a_damaged_optional_table_is_a_note_not_a_failure(self):
        q = self.dir / "badblinks.zip"
        synthetic.replace_member(self.dir / "export.zip", q, "blinks.csv", b"section id,recording id,blink id\ns,r,1\n")
        s = Session.open(q)
        self.assertTrue(any("blinks could not be read" in n and "start timestamp [ns]" in n for n in s.notes), s.notes)
        self.assertNotIn("blinks", [ln.id for ln in s.lanes])
        self.check_all(s)

    def test_skipped_gaze_rows_are_reported(self):
        header = ",".join(synthetic.GAZE_HEADER)
        start = self.export["start_ns"]
        body = header + "\n" + "\n".join(f"s,r,{start + 2 * NS + i * 5_000_000},{i},{i},,,,,1,,,," for i in range(5)) + "\ns,r,oops,1,2,,,,,1,,,,\n"
        q = self.dir / "skips.zip"
        synthetic.replace_member(self.dir / "export.zip", q, "gaze.csv", body.encode())
        s = Session.open(q)
        self.assertTrue(any("1 row of the gaze table had no readable time" in n for n in s.notes), s.notes)
        self.assertEqual(s.describe()["gaze"]["manifest"]["n"], 5)


class Identity(Base):
    def test_rid_is_random_hex_and_used_in_every_url(self):
        a, b = Session.open(self.dir / "export.zip"), Session.open(self.dir / "export.zip")
        self.assertRegex(a.rid, r"^[0-9a-f]{16}$")
        self.assertNotEqual(a.rid, b.rid)
        d = a.describe()
        self.assertEqual(d["video"]["url"], f"video/{a.rid}.mp4")
        self.assertEqual(d["gaze"]["url"], f"api/rec/{a.rid}/gaze.bin")
        self.assertEqual(d["rid"], a.rid)

    def test_the_rid_can_be_given_and_even_changed_later(self):
        s = Session.open(self.dir / "export.zip", rid="0123456789abcdef")
        self.assertEqual(s.describe()["rid"], "0123456789abcdef")
        s.rid = "fedcba9876543210"
        self.assertEqual(s.describe()["video"]["url"], "video/fedcba9876543210.mp4")
        for bad in ("short", "0123456789ABCDEF", "0123456789abcdeg", 5, ""):
            with self.assertRaises(ValueError, msg=repr(bad)):
                Session.open(self.dir / "export.zip", rid=bad)

    def test_labels(self):
        self.assertEqual(Session.open(self.dir / "export.zip", label="P01 - example").label, "P01 - example")
        default = _S["full"].label
        self.assertEqual(default, "Recording " + timeutil.local_text(self.export["start_ns"], "Europe/Vienna")[:16].replace("T", " "))
        self.assertEqual(default[:20], "Recording 2026-08-06")
        for s in (_S["full"], _S["none"]):
            self.assertNotIn(self.export["wearer_name"], s.label)


class GazeBin(Base):
    def test_columns_offsets_and_content(self):
        s = _S["full"]
        manifest, blob = s.gaze_bin()
        n = self.export["n_gaze"]
        self.assertEqual([c["name"] for c in manifest["columns"]], ["t_ms", "x", "y", "worn"])
        self.assertEqual([c["dtype"] for c in manifest["columns"]], ["float64", "float32", "float32", "uint8"])
        self.assertTrue(all(c["offset"] % 8 == 0 for c in manifest["columns"]))
        offs = [c["offset"] for c in manifest["columns"]]
        align8 = lambda v: (v + 7) // 8 * 8                                        # noqa: E731
        o1 = align8(8 * n)
        o2 = align8(o1 + 4 * n)
        o3 = align8(o2 + 4 * n)
        self.assertEqual(offs, [0, o1, o2, o3])
        t = struct.unpack_from(f"<{n}d", blob, offs[0])
        self.assertEqual(list(t), [(g - self.export["start_ns"]) / 1e6 for g in self.export["gaze_ns"]])
        x = struct.unpack_from(f"<{n}f", blob, offs[1])
        for i in range(0, n, 11):
            want = self.export["gaze_x"][i]
            self.assertTrue(math.isnan(x[i]) if want is None else abs(x[i] - want) < 2e-3)
        worn = struct.unpack_from(f"<{n}B", blob, offs[3])
        self.assertEqual(list(worn), self.export["gaze_worn"])

    def test_one_build_even_with_eight_threads(self):
        s = Session.open(self.dir / "export.zip")
        calls, results = [], []
        original = Session._manifest

        def counting(self_):
            calls.append(1)
            return original(self_)
        barrier = threading.Barrier(8)

        def work():
            barrier.wait()
            results.append(s.gaze_bin())
        with mock.patch.object(Session, "_manifest", autospec=True, side_effect=counting):
            threads = [threading.Thread(target=work) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(r is results[0] for r in results) and len(results) == 8)


def parse_table(data: bytes):
    """The rows of a table_csv result; checks the byte-order mark and that every row ends with CRLF (a newline inside a quoted label may be bare)."""
    assert data.startswith(b"\xef\xbb\xbf"), "a byte-order mark comes first"
    text = data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    assert text.endswith("\r\n") and text.count("\r\n") == len(rows), "CRLF line ends"
    return rows


class TableCsv(Base):
    def test_shape_encoding_and_values(self):
        s, e = _S["full"], self.export
        rows = parse_table(s.table_csv([]))
        step_ids = [t.id for t in s.tracks if t.kind == "step"]
        self.assertEqual(rows[0], ["time_utc", "time_local"] + step_ids + ["annotations"])
        start = e["start_ns"]
        first, last = start // (60 * NS) * (60 * NS), (start + e["duration_ns"] - 1) // (60 * NS) * (60 * NS)
        grid = sorted(set(range(first, last + 1, 60 * NS)) | set(self.db_info["minute_ns"]))
        self.assertEqual(len(rows) - 1, len(grid))
        self.assertEqual([r[0] for r in rows[1:]], [timeutil.ns_to_iso(m, precision="s") for m in grid])
        self.assertEqual(rows[1][0], "2026-08-06T07:05:00Z")
        self.assertEqual(rows[1][1], "2026-08-06T09:05:00+02:00")
        self.assertTrue(all(len(r) == len(rows[0]) for r in rows))
        minute = {m: i for i, m in enumerate(self.db_info["minute_ns"])}
        hr = rows[0].index("emp_hr_bpm")
        for r, m in zip(rows[1:], grid):
            want = self.db_info["values"]["emp_hr_bpm"][minute[m]] if m in minute else None
            self.assertEqual(r[hr] == "", want is None, (r[0], r[hr], want))
            if want is not None:
                self.assertAlmostEqual(float(r[hr]), want, places=9)
            self.assertEqual(r[-1], "")
        n_blank = rows[0].index("atmo_blank_gaps")
        self.assertTrue(any(r[n_blank] == "" for r in rows[1:]))
        self.assertTrue(any(r[rows[0].index("gps_n_fix")] == "0" for r in rows[1:]), "whole numbers are written without '.0'")

    def test_annotations_overlap_half_open_minutes(self):
        s, start = _S["full"], self.export["start_ns"]
        m0 = (start // (60 * NS) + 1) * (60 * NS)                                  # the second recorded minute
        at = (m0 - start) / 1e6                                                    # its start, ms since t0
        items = [{"label": "point at start", "t0_ms": at, "t1_ms": None}, {"label": "point at end", "t0_ms": at + 60000.0, "t1_ms": None},
                 {"label": "ends at start", "t0_ms": at - 5000.0, "t1_ms": at}, {"label": "starts at end", "t0_ms": at + 60000.0, "t1_ms": at + 90000.0},
                 {"label": "three minutes", "t0_ms": at + 30000.0, "t1_ms": at + 150000.0}, {"label": "zero length", "t0_ms": at + 10000.0, "t1_ms": at + 10000.0},
                 {"label": "bad", "t0_ms": "x"}, {"t1_ms": 1}, "nonsense"]
        rows = parse_table(s.table_csv(items))
        cell = {r[0]: r[-1] for r in rows[1:]}
        minute = lambda k: timeutil.ns_to_iso(m0 + k * 60 * NS, precision="s")      # noqa: E731
        self.assertEqual(cell[minute(-1)], "ends at start")
        self.assertEqual(cell[minute(0)], "point at start; zero length; three minutes")
        self.assertEqual(cell[minute(1)], "three minutes; point at end; starts at end")            # ordered by start time
        self.assertEqual(cell[minute(2)], "three minutes")
        self.assertEqual(cell[minute(3)], "")

    def test_labels_with_commas_quotes_semicolons_newlines_and_umlauts_survive(self):
        s, start = _S["full"], self.export["start_ns"]
        label = 'Café, "hot" square; 40 °C\nsecond line'
        raw = s.table_csv([{"label": label, "t0_ms": 1000.0, "t1_ms": None}])
        rows = parse_table(raw)
        self.assertEqual([r[-1] for r in rows[1:] if r[-1]], [label])
        text = raw.decode("utf-8-sig")
        self.assertIn('"Café, ""hot"" square; 40 °C\nsecond line"', text)

    def test_without_a_database_the_table_is_times_and_annotations(self):
        s = _S["none"]
        rows = parse_table(s.table_csv([{"label": "x", "t0_ms": 61000.0, "t1_ms": None}]))
        self.assertEqual(rows[0], ["time_utc", "time_local", "annotations"])
        self.assertEqual(len(rows) - 1, 6)
        self.assertEqual([r[2] for r in rows[1:]], ["", "x", "", "", "", ""])
        self.assertEqual(parse_table(s.table_csv([]))[1][2], "")
        self.assertEqual(parse_table(s.table_csv(None))[1][2], "")

    def test_another_zone(self):
        s = Session.open(self.dir / "export.zip", tz="America/New_York")
        rows = parse_table(s.table_csv([]))
        self.assertEqual(rows[1][1], "2026-08-06T03:06:00-04:00")
        self.assertEqual(Session.open(self.dir / "export.zip", tz="UTC").describe()["tz"], "UTC")

    def clock_change(self, start_utc: int, name: str):
        z, d = self.dir / f"{name}.zip", self.dir / f"{name}.sqlite"
        info = synthetic.build_export_zip(z, seconds=600, start_ns=start_utc, deflate=False, with_pupil=False)
        synthetic.build_urban_heat_db(d, export=info)
        return parse_table(Session.open(z, db_path=d).table_csv([]))

    def test_the_night_the_clocks_go_back_25_october_2026(self):
        rows = self.clock_change(utc_ns(2026, 10, 25, 0, 56), "autumn")
        local = {r[0]: r[1] for r in rows[1:]}
        self.assertEqual(local["2026-10-25T00:55:00Z"], "2026-10-25T02:55:00+02:00")
        self.assertEqual(local["2026-10-25T00:59:00Z"], "2026-10-25T02:59:00+02:00")
        self.assertEqual(local["2026-10-25T01:00:00Z"], "2026-10-25T02:00:00+01:00")                   # 02:00 happens a second time
        self.assertEqual(local["2026-10-25T01:05:00Z"], "2026-10-25T02:05:00+01:00")
        utc = [r[0] for r in rows[1:]]
        self.assertEqual(utc, sorted(utc))
        self.assertEqual(len(utc), len(set(utc)))
        repeated = [r[1] for r in rows[1:] if r[1].startswith("2026-10-25T02:")]
        self.assertEqual({t[-6:] for t in repeated}, {"+02:00", "+01:00"})
        self.assertEqual(len(set(repeated)), len(repeated), "the offset keeps the two equal wall-clock hours apart")

    def test_the_night_the_clocks_go_forward_29_march_2026(self):
        rows = self.clock_change(utc_ns(2026, 3, 29, 0, 56), "spring")
        local = {r[0]: r[1] for r in rows[1:]}
        self.assertEqual(local["2026-03-29T00:59:00Z"], "2026-03-29T01:59:00+01:00")
        self.assertEqual(local["2026-03-29T01:00:00Z"], "2026-03-29T03:00:00+02:00")
        self.assertFalse(any(v.startswith("2026-03-29T02:") for v in local.values()), "02:xx does not exist that night")


@unittest.skipUnless(synthetic.test_clip(), "set GAZEWAKE_TEST_CLIP to the synthetic clip to run this")
class RealClip(Base):
    def test_session_with_a_real_mp4_index(self):
        video, pts = synthetic.test_clip()
        with tempfile.TemporaryDirectory() as td:
            z, db = Path(td) / "clip.zip", Path(td) / "clip.sqlite"
            info = synthetic.build_export_zip(z, video_bytes=video)              # the sidecar's frame times come with the clip
            self.assertEqual(info["n_frames"], len(pts))
            synthetic.build_urban_heat_db(db, export=info)
            s = Session.open(z, db_path=db)
            d = self.check_all(s)
            self.assertEqual(d["video"]["frames"], len(pts))
            self.assertGreater(d["video"]["width"], 0)
            self.assertAlmostEqual(d["video"]["fps"], (len(pts) - 1) * 1000.0 / (pts[-1] - pts[0]), places=6)
            self.assertEqual(s.world_json()["offsets_ns"], [t - info["start_ns"] for t in info["frame_ns"]])


class TrackSnapshot(Base):
    """The track list is part of the snapshot of the shifts (add_tracks and remove_tracks are tested in tests/test_session_tracks.py). For a session that never had
    a track added nothing changes: no track is restricted, the JSON does not mention the flag, and the list is the same object whatever the reader asks."""

    def test_no_track_of_the_recording_is_restricted_and_the_json_has_no_such_key(self):
        for name in ("full", "gpx_only", "none"):
            s = _S[name]
            self.assertTrue(all(t.restricted is False for t in s.tracks), name)
            self.assertTrue(all("restricted" not in t for t in s.describe()["tracks"]), name)
            self.assertIs(s.effective_tracks(), s.tracks, name)

    def test_the_restricted_flag_is_the_last_field_with_a_default_so_every_old_way_of_making_a_track_works(self):
        import dataclasses
        fields = dataclasses.fields(sess.Track)
        self.assertEqual((fields[-1].name, fields[-1].default), ("restricted", False))
        t = _S["full"].tracks[0]
        self.assertFalse(dataclasses.replace(t, t_ms=t.t_ms).restricted)

    def test_the_track_list_cannot_be_replaced_by_assignment(self):
        with self.assertRaises(AttributeError):
            _S["none"].tracks = []

    def test_an_alignment_that_never_knew_the_face_camera_does_not_list_it(self):
        self.assertNotIn("face camera", [x["source"] for x in _S["full"].alignment_sources()])


@unittest.skipIf(os.environ.get("GAZEWAKE_SKIP_SLOW") == "1", "GAZEWAKE_SKIP_SLOW=1")
class Timing(Base):
    def test_opening_a_twenty_minute_session(self):
        import time
        with tempfile.TemporaryDirectory() as td:
            z, db = Path(td) / "long.zip", Path(td) / "long.sqlite"
            info = synthetic.build_export_zip(z, seconds=1200)
            synthetic.build_urban_heat_db(db, export=info)
            t = time.perf_counter()
            s = Session.open(z, db_path=db)
            opened = time.perf_counter() - t
            t = time.perf_counter()
            d = s.describe()
            manifest, blob = s.gaze_bin()
            tracks = json.dumps(s.tracks_json())
            lanes = json.dumps(s.lanes_json())
            built = time.perf_counter() - t
            print(f"\n  20-minute session: open {opened:.2f} s; describe + gaze.bin ({len(blob) / 1e6:.1f} MB) + tracks ({len(tracks) / 1e3:.0f} kB) + lanes "
                  f"({len(lanes) / 1e3:.0f} kB) {built:.2f} s")
            self.assertLess(opened, 10.0)
            contract.assert_ok(contract.check_session(jsonable(d)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
